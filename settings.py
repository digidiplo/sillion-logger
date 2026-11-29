"""See and change the MR60FDA2's settings over ESPHome.

  python settings.py 192.168.1.42                      # list every setting and its current value
  python settings.py 192.168.1.42 "Install Height" 2.1  # change one setting (name or object ID)

Uses the same ESPHOME_NOISE_PSK / ESPHOME_API_PASSWORD variables as logger.py.
Buttons (such as a factory reset) are listed but never pressed by this script.
"""
import argparse
import asyncio
import os

from aioesphomeapi import (APIClient, ButtonInfo, NumberInfo, SelectInfo, SensorInfo,
                           SwitchInfo, TextSensorInfo)

KINDS = {NumberInfo: "number", SelectInfo: "select", SwitchInfo: "switch",
         ButtonInfo: "button", SensorInfo: "sensor", TextSensorInfo: "text"}


def norm(s):
    return s.strip().lower().replace(" ", "_")


async def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("host")
    p.add_argument("setting", nargs="?", help="setting name or object ID to change")
    p.add_argument("value", nargs="?", help="new value")
    p.add_argument("--port", type=int, default=6053)
    a = p.parse_args()

    client = APIClient(a.host, a.port, password=os.getenv("ESPHOME_API_PASSWORD"),
                       noise_psk=os.getenv("ESPHOME_NOISE_PSK"))
    await asyncio.wait_for(client.connect(login=True), 30)
    try:
        entities, _ = await client.list_entities_services()
        ents = [e for e in entities if type(e) in KINDS]
        states = {}
        client.subscribe_states(lambda s: states.__setitem__(s.key, s))
        await asyncio.sleep(3)  # let the device send its current values

        def show():
            print(f"{'kind':7} {'name':32} {'current':>10}  options / range")
            for e in sorted(ents, key=lambda e: (KINDS[type(e)], e.name)):
                s = states.get(e.key)
                cur = "" if s is None or getattr(s, "missing_state", False) else getattr(s, "state", "")
                if isinstance(cur, float):
                    cur = f"{cur:g}"
                extra = ""
                if isinstance(e, NumberInfo):
                    extra = f"{e.min_value:g} to {e.max_value:g}, step {e.step:g} {e.unit_of_measurement}"
                elif isinstance(e, SelectInfo):
                    extra = " | ".join(e.options)
                print(f"{KINDS[type(e)]:7} {e.name:32} {str(cur):>10}  {extra}")

        if not a.setting:
            show()
            return
        if a.value is None:
            raise SystemExit("Give a value as well, e.g.  python settings.py IP \"Install Height\" 2.1")
        match = [e for e in ents if norm(a.setting) in (norm(e.name), norm(e.object_id))]
        if len(match) != 1:
            raise SystemExit(f"No single setting called {a.setting!r}. Run without a setting to list them.")
        e = match[0]
        if isinstance(e, NumberInfo):
            v = float(a.value)
            if not e.min_value <= v <= e.max_value:
                raise SystemExit(f"{e.name} must be between {e.min_value:g} and {e.max_value:g}.")
            client.number_command(e.key, v)
        elif isinstance(e, SelectInfo):
            opt = next((o for o in e.options if norm(o) == norm(a.value)), None)
            if opt is None:
                raise SystemExit(f"{e.name} options are: {', '.join(e.options)}")
            client.select_command(e.key, opt)
        elif isinstance(e, SwitchInfo):
            client.switch_command(e.key, a.value.lower() in ("1", "on", "true", "yes"))
        else:
            raise SystemExit(f"{e.name} is a {KINDS[type(e)]}, which can't be set here.")
        await asyncio.sleep(3)
        print(f"Sent {e.name} = {a.value}. Values now:\n")
        show()
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
