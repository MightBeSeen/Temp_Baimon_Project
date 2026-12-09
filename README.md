
# Body Temperature Monitor

A local Flask dashboard that stores body-temperature readings from an ESP8266,
displays seven-day averages, classifies temperature status with deterministic server
rules, and optionally uses OpenRouter for a short action and one-question Q&A.

> Prototype only: skin-sensor readings and AI conclusions are not medical diagnoses.

## Requirements

- Python 3
- PowerShell
- An OpenRouter API key and model ID for the optional AI features
- A NodeMCU ESP8266 development board with an ESP-12E module
- A four-pin MAX30205 `VCC`/`GND`/`SCL`/`SDA` module
- Arduino IDE 2 and a data-capable USB cable

## 1. Install the project

Open PowerShell in the project folder:

```powershell
cd D:\Code\Baimon_Project
python -m pip install -r requirements.txt
```

## 2. Configure OpenRouter and start the server

Run the setup launcher:

```powershell
.\setup.ps1
```

On the first run, it will:

1. Ask privately for `OPENROUTER_API_KEY`.
2. Ask for the exact `OPENROUTER_MODEL` ID.
3. Validate both with a small real OpenRouter request.
4. Save the working configuration in the local `.env` file.
5. Start the Flask server.

The validation request may incur a very small OpenRouter charge. The `.env` file is
ignored by Git and must not be shared or committed.

If PowerShell blocks the launcher, allow it for the current terminal only:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\setup.ps1
```

Later runs reuse and validate the saved configuration automatically.

## 3. Open the dashboard

Open this address in a browser on the server computer:

<http://localhost:5000>

The dashboard refreshes its temperature data every five seconds.

## 4. Send a temperature reading

The USB bridge sends ESP8266 Celsius readings to:

```text
POST http://SERVER_IP:5000/api/reading
Content-Type: application/json
```

JSON body:

```json
{
  "celsius": 36.7
}
```

To test the API without an ESP8266, open another PowerShell terminal:

```powershell
Invoke-RestMethod `
  -Uri http://localhost:5000/api/reading `
  -Method Post `
  -ContentType "application/json" `
  -Body '{"celsius":36.7}'
```

An optional ISO timestamp can also be provided:

```json
{
  "celsius": 38.0,
  "recorded_at": "2026-07-14T10:00:00"
}
```

The bridge uses `localhost` because it runs on the same PC as Flask. Flask supplies
`recorded_at` when it stores each reading.

## 5. Connect a NodeMCU ESP8266 ESP-12E and MAX30205 by USB

The included sketch and bridge implement this path without using ESP8266 Wi-Fi:

```text
MAX30205 → ESP8266 → USB/COM port → serial_bridge.py → Flask/SQLite → webpage
```

Each press of RST starts one measurement. The ESP8266 waits three seconds, takes five
valid samples three seconds apart, then stops until RST is pressed again. The bridge
uploads only the five-sample average. It can remain connected to a PC that uses Ethernet,
2.4 GHz Wi-Fi, 5 GHz Wi-Fi, or no network at all. No SSID, Wi-Fi password, PC IP address,
or ESP8266 firewall rule is required.

### Wire the sensor

Disconnect USB and all other power before wiring the components:

| MAX30205 | NodeMCU ESP8266 ESP-12E |
|---|---|
| `VCC` | `3V3` |
| `GND` | `GND` |
| `SDA` | `D2` (`GPIO4`) |
| `SCL` | `D1` (`GPIO5`) |

Do **not** connect this four-pin module's `VCC` to 5 V. The bare MAX30205 supply range
is 2.7-3.3 V. On a NodeMCU board, D2 maps to ESP8266 GPIO4 and D1 maps to GPIO5.
Leave any `OS` or alarm pin disconnected. See the
[MAX30205 datasheet](https://www.analog.com/media/en/technical-documentation/data-sheets/MAX30205.pdf)
and [ESP8266 board documentation](https://arduino-esp8266.readthedocs.io/en/stable/boards.html#nodemcu-1-0-esp-12e-module).

### Prepare Arduino IDE 2

1. In **File > Preferences**, add
   `https://arduino.esp8266.com/stable/package_esp8266com_index.json` under
   **Additional Boards Manager URLs**. Then open **Boards Manager**, search for
   `esp8266`, and install **esp8266 by ESP8266 Community**. See the
   [official installation guide](https://arduino-esp8266.readthedocs.io/en/latest/installing.html).
2. Select **NodeMCU 1.0 (ESP-12E Module)**.
3. Select the CP2102 COM port for the connected board.
4. Open **Library Manager**, search for `Protocentral MAX30205`, and install it. The
   [ProtoCentral library](https://github.com/Protocentral/Protocentral_MAX30205) supports
   ESP8266. The project firmware extends detection across the MAX30205's full
   `0x40`-`0x5F` address range, including `0x4C` modules.
5. If no COM port appears, install the official
   [Silicon Labs CP210x driver](https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers).

### Upload and run

1. Disconnect the MAX30205, connect only the ESP8266 by USB, and select its COM port.
2. Open `firmware/max30205_esp8266/max30205_esp8266.ino` in Arduino IDE and upload it.
3. Unplug USB power. Wire the MAX30205 using the table above, then reconnect USB.
4. Close Arduino Serial Monitor; only one program can use the COM port at a time.
5. Install the Python packages if needed:

   ```powershell
   python -m pip install -r requirements.txt
   ```

6. In the first PowerShell window, start Flask:

   ```powershell
   cd D:\Code\Baimon_Project
   python app.py
   ```

   Wait until Flask prints that it is running on `http://127.0.0.1:5000` before
   starting a measurement.

7. In a second PowerShell window, start the USB bridge. COM4 is the default:

   ```powershell
   cd D:\Code\Baimon_Project
   python serial_bridge.py
   ```

   For a different port, use `python serial_bridge.py --port COM3` with the port shown
   in Arduino IDE.
8. Press RST on the ESP8266. Keep the sensor in position while it waits three seconds
   and collects five samples at three-second intervals. The full cycle takes about
   15 seconds. The bridge reports each `TEMP_C` sample, the average, and
   `[Flask] Stored average ... (HTTP 201)`.
9. The ESP8266 now stops sampling and the bridge waits. Press RST whenever you want a
   new measurement.
10. Open <http://localhost:5000> and confirm the averaged temperature appears within
    five seconds after the measurement finishes.

### Hardware validation

With the hardware connected, a complete check should show all of the following:

- The bridge reports the MAX30205 address between `0x40` and `0x5F` and receives a finite `TEMP_C`
  value in the sensor's 0-50 °C operating range.
- The bridge collects exactly five valid values and reports their two-decimal average.
- An incomplete I2C read is reported as `READ_ERROR` and retried after three seconds;
  it is not included in the average.
- The bridge reports `[Flask] Stored average ... (HTTP 201)` once per RST cycle.
- The new value remains after a Flask restart, confirming SQLite persistence.
- The dashboard service light is green and the displayed latest reading refreshes
  within five seconds.

The sensor measures its own thermal path; it is not automatically a validated medical
thermometer. Thermally isolate it from the ESP8266, allow skin contact to stabilize, and
compare readings with a clinical reference before relying on them.

### Temperature calibration

The firmware currently applies **no temperature offset**. Do not automatically add
`+1.0 °C` based on one comparison: skin contact, measurement location, stabilization
time, and heat from the ESP8266 can all affect the result. The MAX30205 itself is
specified for up to ±0.1 °C error from 37-39 °C when correctly integrated into the final
hardware; a repeatable 1 °C difference should first be treated as a setup or thermal-path
issue.

Before adding an offset, keep the sensor firmly at the same measurement location for
2-3 minutes and collect at least 5-10 paired readings with a reliable clinical reference.
Only consider a configurable offset if the difference remains consistent across those
tests. Do not assume that a fixed offset converts skin-surface temperature into oral or
core body temperature.

## 6. Use AI Overview

A reading today is required. A normal daily average can be classified from that day
alone; an outside-range average also requires an earlier available daily average.

1. Scroll to **AI Overview** below the history chart.
2. Select **Analyze readings**.
3. Review the seven dated averages, missing days, and reading counts.
4. Select **Analyze now**.

Only daily averages, dates, missing-day markers, reading counts, and the server-locked
status are sent to OpenRouter. Individual readings and identifying information are not
sent. OpenRouter generates only the action text and cannot change the status.

The result displays:

- **Status:** Normal, Normal — Improved, Improving, Stable, Worsening, or Not enough
  data.
- **Current state:** Whether today's average is within, above, or below the prototype
  range of 36.0-37.0 °C, inclusive.
- **Action:** One short, direct suggestion from the AI.

Today is always **Normal** when its rounded daily average is in range. Returning to the
range from outside is **Normal — Improved**. Improving, Stable, and Worsening are used
only while today remains outside the range, based on the most recent earlier available
daily average and a 0.2 °C tolerance.

The latest successful conclusion remains visible after refreshing. New readings mark
it as outdated. If the data has not changed, the saved result is reused without making
another paid request.

## 7. Use Ask AI

The **Ask AI** card appears below AI Overview. Enter a question and select **Ask**, or
press Enter. The browser sends only the question; the server reads the current seven-day
aggregates from SQLite, calculates the locked deterministic status, and supplies both as
context to the configured OpenRouter model.

The AI answers in the question's language. For temperature-concern questions, it
briefly explains what the available readings and locked status show, suggests a practical
next step, and flags severe symptoms that warrant urgent local help. Skin-sensor averages
are never presented as a diagnosis or a substitute for a clinical thermometer.

The feature has no live web access, conversation history, or persistence. Each successful
answer replaces the previous answer, and refreshing clears it. Every request may incur
OpenRouter cost.

The API accepts `POST /api/ask` with a JSON body such as:

```json
{
  "question": "What does this week's dashboard show?"
}
```

Questions are trimmed, required, and limited to 500 characters. Successful responses
contain one plain-text `answer` limited to 1,200 characters.

## Run without the setup launcher

If `.env` has already been configured, the server can also be started directly:

```powershell
python app.py
```

## Troubleshooting

### No ESP8266 COM port

Use a data-capable USB cable rather than a charge-only cable. Install the official
CP210x driver, reconnect the board, and select its COM port in Arduino IDE.

### MAX30205 is missing

Verify 3.3 V power, a common ground, and that SDA/SCL are not reversed. Confirm SDA is
on D2 (GPIO4) and SCL is on D1 (GPIO5). The I2C lines also need pull-up resistors; most
breakout modules include them, but a bare or unusual module might not.

### Bridge cannot open the COM port

Close Arduino Serial Monitor and any other serial program, confirm the port in Arduino
IDE, then run `python serial_bridge.py --port COM4` with the correct port number.

### Bridge cannot reach Flask

Start `python app.py` in a separate PowerShell window and leave it running. The bridge
uses `http://localhost:5000/api/reading` by default.

### Sketch upload fails

Disconnect the MAX30205 before uploading. NodeMCU boards normally enter upload mode
automatically. If yours does not, hold **FLASH**, start the upload, and release **FLASH**
when Arduino IDE begins connecting.

### Readings are unrealistic

Thermally isolate the MAX30205 from heat produced by the ESP8266 and allow skin contact to
stabilize. Compare it with a clinical reference; do not treat this prototype as a
diagnostic device.

### `AI unavailable — check server side`

Read the Flask terminal for the sanitized error. Common causes include an invalid API
key, an incorrect model ID, insufficient OpenRouter credit, or a network failure.

To replace an invalid saved configuration, run:

```powershell
.\setup.ps1
```

The previous `.env` remains unchanged until the replacement key and model validate.

### Dashboard cannot reach the server

Confirm that Flask is running and that <http://localhost:5000> opens on the server
computer. Confirm `serial_bridge.py` is running and reporting HTTP 201.

### Not enough data

Collect a reading today. If today's rounded average is outside 36.0-37.0 °C, also
collect a reading on an earlier calendar day.

## Project files

| File | Purpose |
|---|---|
| `app.py` | Flask API, SQLite storage, saved conclusions, and dashboard server |
| `ai_assessment.py` | Deterministic status rules and separate OpenRouter action/Q&A contracts |
| `index.html` | Dashboard, AI Overview, and Ask AI interfaces |
| `assets/fonts/` | Self-hosted Kanit Bold font and SIL Open Font License |
| `setup.ps1` | Local OpenRouter setup, validation, and server launcher |
| `firmware/max30205_esp8266/` | Ready-to-flash MAX30205 USB Serial firmware |
| `serial_bridge.py` | Reads ESP8266 COM-port temperatures and posts them to local Flask |
| `body_temperature.db` | Local SQLite measurement database |
| `docs/ai-conclusion.md` | AI Conclusion design and safety boundaries |
| `logs/` | Rolling implementation logs (newest three retained) |

## Data flow

```text
MAX30205 ──I2C──> ESP8266 ──USB──> serial_bridge.py ──POST──> Flask ──> SQLite
                                                                  │
Browser <────────────────────── /api/data ────────────────────────┘
   │
   ├── Analyze now ──────> Flask ──aggregates + locked status──> OpenRouter
   └── Ask question ──────> Flask ──question + aggregates + locked status──> OpenRouter
```
