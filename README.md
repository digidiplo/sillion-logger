# MR60FDA2 bedroom experiment logger

Part of an open build log for a non-wearable fall detector. This script
records what a Seeed MR60FDA2 60 GHz radar kit reports (someone present,
fall detected) to a CSV file, summarises false alarms, and can send a phone
alert through Telegram when a fall is confirmed.

Requires Python 3.11 or later. Run these commands from the extracted folder.
Use `python3` on systems where `python` points elsewhere, or `py -3` on Windows.

## Quick commands (my setup)

Put your kit's hostname (shown in `discover`, ending in `.local`) or its IP
address in `.env` as `RADAR_HOST`. It stays on your computer, not on GitHub.

**0. First time only: make a virtual environment** (a private box of Python
packages just for this project, so it can't clash with the system's Python):

```sh
python3 -m venv .venv
source .venv/bin/activate          # your prompt now starts with (.venv)
python -m pip install -r requirements.txt
```

In every new terminal window after that, just run `source .venv/bin/activate`.
`.venv/` is in `.gitignore`, so it never goes to GitHub.

**1. Load your settings** (once per terminal window). Copy
`.env.example` to `.env`, fill in your real values, then:

```sh
set -a; source .env; set +a      # macOS/Linux: loads everything in .env
python logger.py test-alert      # should buzz your phone
```

`.env` is listed in `.gitignore`, so your real token never reaches GitHub.

**2. Check the connection** before every test session:

```sh
ping "$RADAR_HOST"                      # is the kit on the network?
python logger.py discover "$RADAR_HOST" # can we talk to it?
python logger.py live "$RADAR_HOST" --label check --seconds 60 --output check-01.csv
```

**2b. See or change the radar's settings** (such as how high it's mounted):

```sh
python settings.py "$RADAR_HOST"                        # list every setting and its value
python settings.py "$RADAR_HOST" "Install Height" 2.1   # change one (metres)
```

**3. Ten-minute activity run with phone alerts:**

```sh
python logger.py live "$RADAR_HOST" --label activity-01 --seconds 600 --alert --output activity-01.csv
```

On a Mac, put `caffeinate -i` in front of the command to stop the laptop
sleeping mid-run: `caffeinate -i python logger.py live ...`

**4. Summarise the results:**

```sh
python logger.py analyse activity-01.csv
```

Use a new filename for every run (the logger refuses to overwrite one).

## Try it now

```sh
python logger.py simulate --label bedroom-demo --output demo.csv
python logger.py analyse demo.csv
```

The simulation runs instantly and represents 30 minutes of activity with
no actual falls. Expect **2 false alerts in 1,790 seconds of known fall state
(4.02 per hour)**. It exercises duplicate reports and an unknown-state gap.
Simulation requires only the Python standard library.

## Connect the kit when it arrives

1. Power the assembled kit through the XIAO ESP32C6's external USB-C port
   with a 5 V supply rated for at least 1 A. The included XIAO already
   communicates with the radar over the kit's internal UART. The Pico 2 W
   can stay in its box.
2. On first boot, look for the kit's Wi-Fi hotspot
   (`seeedstudio-mr60fda2` in Seeed's guide). Join it and open
   `http://192.168.4.1` to supply credentials for your 2.4 GHz Wi-Fi.
   If the kit is already on your network, use its current address.
   Put your computer on the same LAN and find the kit's IP in your router's
   connected-device list. If a guest network isolates clients, use your
   regular LAN.
3. Install the Python client, preferably in a virtual environment, and
   discover the device's native ESPHome API entities. Replace the example
   IP with the kit's IP. Home Assistant is optional.

   ```sh
   python -m pip install aioesphomeapi
   python logger.py discover 192.168.1.42
   ```

   The default API port is TCP 6053. Seeed's example enables the API with
   no credentials. If your unit already has API encryption configured,
   set `ESPHOME_NOISE_PSK` in your shell to the existing base64 key. For
   older password-protected configurations, use `ESPHOME_API_PASSWORD`.
   These are API credentials, distinct from the Wi-Fi password.
4. Check that discovery lists presence and fall binary sensors. The
   logger recognises Seeed's `Person Information` and
   `Falling Information` names and ESPHome's `Falling Detected`
   example. If your names differ, pass the exact first-column object
   IDs using `--presence OBJECT_ID --fall OBJECT_ID`.

   ```sh
   python logger.py live 192.168.1.42 --label bedroom-bed-entry --truth no-fall --seconds 300 --output bed-entry-01.csv
   python logger.py analyse bed-entry-01.csv
   ```

   Omit `--seconds` to record until Ctrl+C. Use a new filename each time.
   Record an empty room and routine activities such as sitting on the bed
   or getting in and out as separate labelled runs. Use `--truth no-fall`
   only when you can confirm there were no falls during that run.
   Otherwise use the default `unknown`. An interrupted network
   connection ends the run and writes a disconnect marker. Start a new
   file once the connection returns.

If discovery fails, first check the kit IP, same-LAN connectivity, port
and any configured API credentials. If discovery succeeds with unrelated
entities, check the object names and board variant. The retailer specifies
pre-flashed ESPHome, while Seeed's Home Assistant guide contains an
inconsistent reference to breathing and heart-rate firmware. Entity discovery
checks what's actually running. Only if the XIAO is confirmed to lack a
working MR60FDA2 ESPHome build should you consider Seeed's matching XIAO
firmware recovery procedure. The radar board has its own firmware. This
logger requires no radar firmware update or USB serial feed.

## Phone alerts with Telegram

1. In Telegram, message **@BotFather**, send `/newbot`, and follow the prompts.
   It gives you a bot token. Keep it private and never commit it to GitHub.
2. Send any message to your new bot, then open
   `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in a browser and copy
   the number after `"chat":{"id":`. That is your chat ID.
3. Set both in your shell (macOS/Linux shown; on Windows use `set NAME=value`):

   ```sh
   export TELEGRAM_BOT_TOKEN=123456:ABC...
   export TELEGRAM_CHAT_ID=987654321
   python logger.py test-alert
   ```

4. Record with alerts on:

   ```sh
   python logger.py live 192.168.1.42 --label fall-test-01 --alert --output fall-test-01.csv
   ```

When the radar reports a fall, the logger waits 30 seconds (change with
`--confirm-seconds`). If the person is still detected or the fall flag is
still on, it sends a Telegram message. If the room is empty and the flag has
cleared, it cancels the alert. Each outcome is written to the CSV as
`alert_sent`, `alert_failed` or `alert_cancelled`.

## What the CSV records

- UTC timestamps estimate host receipt time using the host's wall clock at
  run start and a monotonic elapsed clock. Simulator timestamps represent
  the simulated timeline.
- Each row carries the source, run label, independent truth label, signal
  and value. Presence and fall are separate binary outputs, with `1` for
  on, `0` for off and an empty value for missing state or run markers.
- The radar's onboard algorithm produces those flags. Seeed's Arduino
  library exposes them as `getHuman()` and `getFall()`. That library's
  serial-print demonstration uses an Arduino sketch on the XIAO. The
  logger uses the stock ESPHome network interface instead. The CSV contains
  processed flags. Raw chirps, ADC samples, range–Doppler maps and point
  clouds are outside this interface. The kit's ambient light reading is
  a separate sensor and is outside this experiment.
- The analysis counts observed OFF-to-ON fall transitions once each.
  Initial ON and ON after a missing state do not supply an observed
  transition. The false-alert rate divides that count by hours with a
  known reported fall state in confirmed no-fall runs. Connection loss
  can only be timestamped once the API notices it. If a file has no
  closing marker, analysis stops at its last row. These results measure
  alert burden in the labelled run. Measuring missed falls would require
  independently labelled fall events.

## References

- [The Pi Hut kit listing](https://thepihut.com/products/mmwave-human-fall-detection-sensor-mr60fda2-60ghz)
- [Seeed MR60FDA2 hardware and Arduino documentation](https://wiki.seeedstudio.com/getting_started_with_mr60fda2_mmwave_kit/)
- [Seeed Wi-Fi onboarding and ESPHome configuration](https://wiki.seeedstudio.com/ha_with_mr60fda2/)
- [ESPHome MR60FDA2 component](https://esphome.io/components/seeed_mr60fda2/)
- [ESPHome native Python client](https://github.com/esphome/aioesphomeapi)
