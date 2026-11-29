import argparse
import asyncio
import csv
import json
from datetime import datetime, timedelta, timezone
import math
import os
from pathlib import Path
import ssl
import time
import urllib.parse
import urllib.request

FIELDS = ("timestamp_utc", "elapsed_s", "source", "label", "truth", "signal", "value")
ALIASES = {
    "presence": {"person_information", "people_exist"},
    "fall": {"falling_information", "falling_detected", "fall_detected"},
}


def normalize(name):
    return name.strip().lower().replace(" ", "_")


class Recorder:
    def __init__(self, stream, args):
        self.stream = stream
        self.writer = csv.writer(stream)
        self.writer.writerow(FIELDS)
        self.args = args
        self.start = time.monotonic()
        self.utc_start = datetime.now(timezone.utc)
        self.states = {}
        self.listener = None

    def record(self, signal, value=None, elapsed=None):
        if signal in ALIASES:
            first_report = signal not in self.states
            if not first_report and self.states[signal] == value:
                return
            self.states[signal] = value
            # The first report is the radar's state when we connected, which can be
            # an old fall flag, so only tell the alerter about changes after that.
            if self.listener and not first_report:
                self.listener(signal, value)
        if elapsed is None:
            elapsed = time.monotonic() - self.start
        stamp = self.utc_start + timedelta(seconds=elapsed)
        encoded = "" if value is None else int(value)
        self.writer.writerow((stamp.isoformat(timespec="milliseconds"), f"{elapsed:.6f}",
                              self.args.command, self.args.label, self.args.truth, signal, encoded))
        self.stream.flush()


def secure_context():
    """Trust the same certificates your Mac or PC trusts (needs: pip install truststore)."""
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return ssl.create_default_context()


def send_telegram(text):
    """Send a Telegram message. Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID set in the shell."""
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    with urllib.request.urlopen(url, data=data, timeout=15, context=secure_context()) as response:
        return json.load(response).get("ok", False)


class FallAlerter:
    """When the radar reports a fall, wait, then alert if someone is still in the room."""

    def __init__(self, recorder, confirm_seconds):
        self.recorder = recorder
        self.confirm_seconds = confirm_seconds
        self.pending = None

    def on_change(self, signal, value):
        if signal == "fall" and value is True and self.pending is None:
            print(f"Fall reported. Checking again in {self.confirm_seconds:.0f} s...", flush=True)
            loop = asyncio.get_running_loop()
            self.pending = loop.call_later(self.confirm_seconds, lambda: loop.create_task(self.confirm()))

    async def confirm(self):
        self.pending = None
        states = self.recorder.states
        if states.get("presence") is not True and states.get("fall") is not True:
            print("Person no longer detected and fall flag cleared: no alert sent.", flush=True)
            self.recorder.record("alert_cancelled")
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        text = (f"Possible fall detected at {stamp} ({self.recorder.args.label}). "
                f"Person still detected after {self.confirm_seconds:.0f} seconds.")
        try:
            ok = await asyncio.get_running_loop().run_in_executor(None, send_telegram, text)
        except Exception as exc:  # keep logging even if the alert fails
            print(f"Alert FAILED: {exc}", flush=True)
            self.recorder.record("alert_failed")
            return
        print("Alert sent." if ok else "Telegram refused the alert.", flush=True)
        self.recorder.record("alert_sent" if ok else "alert_failed")


def simulate(recorder):
    # One duplicate ON report, one unknown gap, and two observed OFF-to-ON transitions.
    for elapsed, signal, value in (
        (0, "start", None), (0, "presence", False), (0, "fall", False),
        (120, "presence", True), (300, "fall", True), (301, "fall", True),
        (330, "fall", False), (700, "fall", None), (710, "fall", True),
        (720, "fall", False), (1200, "fall", True), (1230, "fall", False),
        (1700, "presence", False), (1800, "end", None),
    ):
        recorder.record(signal, value, elapsed)


def analyse(paths):
    for path in paths:
        with path.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        if not rows or rows[0]["signal"] != "start":
            raise ValueError(f"{path}: expected a logger CSV starting with a start row")
        first = rows[0]
        alerts = 0
        known_seconds = 0.0
        previous_time = 0.0
        previous_state = ""
        for row in rows[1:]:
            elapsed = float(row["elapsed_s"])
            if previous_state in ("0", "1"):
                known_seconds += elapsed - previous_time
            previous_time = elapsed
            if row["signal"] == "fall":
                if previous_state == "0" and row["value"] == "1":
                    alerts += 1
                previous_state = row["value"]
        print(f'{path} [{first["source"]}, {first["label"]}, {first["truth"]}]')
        print(f"  Fall alerts: {alerts} | Known fall-state time: {known_seconds:.1f} s")
        if first["truth"] == "no-fall":
            rate = f"{alerts * 3600 / known_seconds:.2f}/hour" if known_seconds else "unavailable"
            print(f"  False alerts: {alerts} | False-alert rate: {rate}")
        else:
            print("  False-alert rate requires a confirmed no-fall run.")
        if rows[-1]["signal"] != "end":
            print(f'  Run ended with {rows[-1]["signal"]}; observation stops at the last logged timestamp.')


async def esphome(args, recorder=None):
    try:
        from aioesphomeapi import APIClient, BinarySensorInfo, BinarySensorState
    except ImportError as exc:
        raise ValueError("Install the live dependency with: python -m pip install aioesphomeapi") from exc

    stopped = asyncio.Event()

    async def on_stop(expected_disconnect):
        stopped.set()

    client = APIClient(args.host, args.port,
                       password=os.getenv("ESPHOME_API_PASSWORD"),
                       noise_psk=os.getenv("ESPHOME_NOISE_PSK"))
    try:
        async with asyncio.timeout(30):
            await client.connect(login=True, on_stop=on_stop)
            entities, _ = await client.list_entities_services()
        binary = [entity for entity in entities if isinstance(entity, BinarySensorInfo)]
        for entity in binary:
            print(f"{entity.object_id:32} {entity.name}  [key {entity.key}]", flush=True)
        if recorder is None:
            if not binary:
                raise ValueError("Device exposes no binary sensors.")
            return

        keys = {}
        for signal, aliases in ALIASES.items():
            selected = getattr(args, signal)
            matches = [entity for entity in binary if (
                entity.object_id == selected if selected else
                normalize(entity.object_id) in aliases or normalize(entity.name) in aliases
            )]
            if len(matches) != 1:
                raise ValueError(f"Cannot uniquely identify {signal}; select an object ID with --{signal}.")
            keys[matches[0].key] = signal
        if len(keys) != 2:
            raise ValueError("Choose two distinct binary sensors.")

        callback_error = None

        def on_state(state):
            nonlocal callback_error
            if callback_error is None and isinstance(state, BinarySensorState) and state.key in keys:
                try:
                    recorder.record(keys[state.key], None if state.missing_state else state.state)
                except OSError as exc:
                    callback_error = exc
                    stopped.set()

        if args.alert:
            for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
                if not os.getenv(name):
                    raise ValueError(f"--alert needs {name} set in your shell.")
            recorder.listener = FallAlerter(recorder, args.confirm_seconds).on_change
            print(f"Telegram alerts ON (confirm after {args.confirm_seconds:.0f} s).", flush=True)
        recorder.record("start")
        client.subscribe_states(on_state)
        print("Recording. Ctrl+C ends the run.", flush=True)
        try:
            async with asyncio.timeout(args.seconds):
                await stopped.wait()
        except (TimeoutError, asyncio.CancelledError):
            recorder.record("end")
        else:
            if callback_error:
                raise callback_error
            recorder.record("disconnect")
            raise ValueError("ESPHome disconnected. Start a new CSV after connectivity returns.")
    finally:
        await client.disconnect()


def positive_seconds(value):
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("duration must be finite and greater than zero")
    return seconds


def main():
    parser = argparse.ArgumentParser(description="MR60FDA2 experiment logger")
    commands = parser.add_subparsers(dest="command", required=True)
    sim = commands.add_parser("simulate", help="write a fixed simulated no-fall session")
    sim.set_defaults(truth="no-fall")
    live = commands.add_parser("live", help="record ESPHome binary sensor state changes")
    discover = commands.add_parser("discover", help="list the kit's binary sensor object IDs")
    analysis = commands.add_parser("analyse", help="summarise one or more CSV files")
    analysis.add_argument("csv", type=Path, nargs="+")
    for command in (sim, live):
        command.add_argument("--label", required=True)
        command.add_argument("--output", type=Path, required=True)
    for command in (live, discover):
        command.add_argument("host", help="kit IP address or .local hostname")
        command.add_argument("--port", type=int, default=6053)
    live.add_argument("--truth", choices=("no-fall", "unknown"), default="unknown")
    live.add_argument("--presence", metavar="OBJECT_ID")
    live.add_argument("--fall", metavar="OBJECT_ID")
    live.add_argument("--seconds", type=positive_seconds)
    live.add_argument("--alert", action="store_true", help="send a Telegram message on a confirmed fall")
    live.add_argument("--confirm-seconds", type=positive_seconds, default=30,
                      help="seconds to wait after a fall report before alerting (default 30)")
    test = commands.add_parser("test-alert", help="send one Telegram test message")
    args = parser.parse_args()
    try:
        if args.command == "analyse":
            analyse(args.csv)
        elif args.command == "test-alert":
            print("Test message sent." if send_telegram("Fall detector test message.") else "Telegram refused it.")
        elif args.command == "discover":
            asyncio.run(esphome(args))
        else:
            with args.output.open("x", newline="", encoding="utf-8") as stream:
                recorder = Recorder(stream, args)
                if args.command == "simulate":
                    simulate(recorder)
                else:
                    asyncio.run(esphome(args, recorder))
            print(f"Saved {args.output}")
    except (OSError, ValueError, KeyError, RuntimeError, TimeoutError) as exc:
        parser.exit(1, f"{type(exc).__name__}: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Interrupted.\n")


if __name__ == "__main__":
    main()
