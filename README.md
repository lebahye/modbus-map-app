# Modbus MAP

A local survey tool for facilities engineers. It finds Modbus devices on a building network, reads as much of each device as the device will actually give up, lets you pick the points you care about, and prints a PDF.

It runs on the PC that can see the building LAN. A cloud server cannot reach that network, so Modbus MAP is a local web app: a Python process and a browser tab on `127.0.0.1`.

## Devices do not publish a register map

This is the constraint the whole app is built around.

A Modbus device does not describe its own points. It will not tell you that holding register 0 is supply-air temperature in tenths of a degree. Modbus MAP therefore combines four things, and it never pretends the first three are a manual:

1. **Discovery.** TCP port scan (502 or another port) and a unit-ID sweep, including gateways that hide many unit IDs behind one address. Or RTU on a serial port, slave IDs 1–247.
2. **What the device does expose.** Function 43/14 (Read Device Identification): vendor, product code, revision, product name, model, when the device implements it. Many field modules do not.
3. **A probe.** Chunked reads of coils, discrete inputs, input registers, and holding registers. Addresses that answer are kept. Addresses that exception are recorded as empty. An unsupported function is not binary-searched.
4. **A template.** A CSV or Excel sheet from the vendor manual: name, address, data type, word order, scale, offset, units. If the device ID matches a template, it is applied. Otherwise you assign one, or you name the raw addresses yourself and save that as a new template.

Until a template (or a label you type) is attached, a responding address is just a number and a raw value.

## Safety

**The app is read-only.** It cannot write a coil, a register, or a diagnostic setting, and it cannot broadcast.

That is enforced in one place, `modbus_map/guard.py`, not by remembering to leave write buttons out. After the Modbus client is created, its send path is wrapped. Every outgoing request passes through that wrapper before a frame is built and before any byte is written to the socket or the serial port. The allowlist is the reads the survey actually uses: function 01 (coils), 02 (discrete inputs), 03 (holding registers), 04 (input registers), and 43/14 (Read Device Identification). Anything else is logged and raised as an error, and nothing is transmitted. That includes function codes 05, 06, 15, 16, 22, and 23, file writes, and function 08 diagnostics (restart, listen-only, clear counters, and the rest). Unit 0 is the broadcast address and is refused even for a read. There is no button, API route, or template field that asks for a write. Auto-detect and register scans use the same guarded client. A header badge on every page says **Read-only**.

The built-in simulator also rejects write function codes, which is a second check on the demo device, not the one the field path relies on.
- **Paced.** Every scan and discovery takes a delay between requests (default 100 ms on a real subnet, lower on the simulator). Retries apply to timeouts, not to a successful exception.
- **Timeouts are not split.** If a block times out, it is retried a few times and then marked as an error. Splitting a timeout into dozens of single-address reads is how a survey tool floods a live controller.
- **Illegal function is not split.** If the device says the function is unsupported, the rest of that table is skipped.
- **Illegal address is split.** A block that contains a hole is cut in half until the responding addresses are found. That is the usual way a real device reports "that register does not exist."
- **The UI binds to this PC.** `python run.py` listens on `127.0.0.1` only. There is no login. Do not pass `--host 0.0.0.0` on a shared network unless you trust everyone who can open the port.
- **Values are one read.** The PDF is not a trend and not a commanded setpoint.

## Run it

Python 3.11 or newer. The same tree runs on Windows and macOS (and Linux). There is no platform-specific dependency: serial ports go through pyserial, paths use `pathlib`, and the UI is a local browser.

Double-click a launcher if you do not want to type the venv commands. It creates `.venv`, installs `requirements.txt`, and opens the browser at `http://127.0.0.1:8765`.

- Windows: `start.bat`
- macOS: `start.command` (Finder) or `./start.sh` (Terminal)

The database, uploaded logo, and scans are not in the program folder. They are stored in `%APPDATA%\ModbusMAP` on Windows and `~/Library/Application Support/ModbusMAP` on macOS (on Linux, `$XDG_DATA_HOME/ModbusMAP` or `~/.local/share/ModbusMAP`).

```text
python run.py --no-browser --port 8765 --sim-port 1502
python run.py --no-simulator
```

Flags: `--data-dir`, `--no-browser`, `--no-simulator`, `--sim-port`, `--port`, `--host`.

### Windows

1. Install Python from [python.org](https://www.python.org/downloads/windows/). On the first installer page, check **Add python.exe to PATH**. The `py` launcher is enough if you prefer not to put Python on PATH.
2. Unzip or clone this folder. Double-click `start.bat`, or in Command Prompt:

```bat
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python run.py
```

Serial ports show up as `COM3`, `COM4`, and so on. If the list is empty, the USB serial driver is not installed. Install the driver for the chip in the adapter (FTDI, CH340/CH341, or Silicon Labs CP210x). Those are chipset drivers, not a particular brand of cable. After the driver is in, unplug and replug the adapter and refresh the port list. If Test connection says the port is busy, close any other terminal that has that COM port open.

### macOS

1. Install Python 3.11 or newer from [python.org](https://www.python.org/downloads/macos/) or with Homebrew (`brew install python`). Do not use the old Python that used to ship with macOS; current macOS does not include a usable one.
2. In Terminal, from this folder:

```bash
chmod +x start.command start.sh   # only the first time, if Finder will not run it
./start.sh
```

Or double-click `start.command`. macOS may ask you to confirm the file in System Settings → Privacy & Security the first time.

Serial ports have two names for one adapter. **Open the `/dev/cu.*` device** (callout). `/dev/tty.*` is the dial-in device and often sits there waiting for a modem signal that a USB adapter never raises. A typical callout name is `/dev/cu.usbserial-…` or `/dev/cu.usbmodem…`. `/dev/tty.usbserial-…` is the same hardware; prefer `cu`.

USB serial chips need a driver before any `/dev/cu.*` node appears:

- **FTDI** — macOS has an Apple driver for many FTDI chips. If the port never shows up, install the current FTDI VCP driver from FTDI.
- **CH340 / CH341** — this chip is not covered by the built-in driver. Install the manufacturer's CH34x VCP driver, then replug the adapter. On recent macOS you may also have to allow the driver under Privacy & Security.
- **CP210x** (Silicon Labs) — install the Silicon Labs VCP driver for macOS if the port is missing.

The port list in the app is whatever the operating system is advertising, with the adapter's description next to the name. No port in the list means the driver or the cable, not the unit ID.

## Try it without hardware

The app starts a Modbus TCP simulator on `127.0.0.1:1502` unless you pass `--no-simulator`. It is a small gateway with six units:

| Unit | What it is | Identification |
| --- | --- | --- |
| 1 | AHU-1 East, air handler | Northline Controls AHU-100 |
| 2 | Chiller-1 | Northline Controls CH-400 |
| 3 | Main switchboard meter | Helio Metering PM-800 |
| 4 | Roof IO, coils and discrete inputs with a gap in the coil map | none — FC 43 is refused |
| 7 | VAV, open office | Northline Controls VAV-20 |
| 8 | VAV, conference room | Northline Controls VAV-20 |

On the Overview page, **Scan the simulator** discovers `127.0.0.1`, sweeps units 1–16, scans the default ranges, and auto-matches the built-in templates. Unit 4 stays unlabeled on purpose. Holding register 15 on the air handler responds and is left unnamed, so you can see a raw address next to a labeled map.

Temperatures, kilowatts, and airflow move a little with time, so a second live read is obviously a new read.

## How to connect

On Discover, pick one connection type. **Test connection** does a single read and says what went wrong in plain language: port busy, nothing listening, no response, a CRC that does not match (usually baud, parity, or noise), an illegal address (the link is up; that register is not), or a unit ID the gateway does not have. Discovery and scans stay paced. Nothing in this list writes to a device.

| Type | What it is |
| --- | --- |
| Modbus TCP | Ethernet. Standard MBAP framing, usually port 502. Use a host, `10.20.1.10-10.20.1.40`, or a small CIDR. |
| RTU over TCP | Raw Modbus RTU frames on a TCP socket, **not** Modbus TCP. This is how many Ethernet-to-serial gateways expose an RS-485 trunk. The port is whatever the gateway was given (often not 502). |
| RS-232 | One serial cable, point to point. Choose Modbus RTU or Modbus ASCII. RTU is almost always 8 data bits, no parity, 1 stop bit. ASCII is often 7E1. |
| RS-485 2-wire | One twisted pair, half duplex. The app can toggle RTS while it transmits, which is how a lot of USB adapters turn the driver on. Turn echo suppression on if the adapter copies every transmitted byte back onto the receive line. |
| RS-485 4-wire | Separate transmit and receive pairs, full duplex. Leave RTS alone unless the adapter's manual says the driver-enable pin is still required. |

Between RTU frames the app waits the Modbus serial-line gap: 3.5 character times, or 1.75 ms when the baud rate is above 19200. The Discover page shows the gap for the settings you picked. Your extra delay is added on top so a live controller is not flooded.

### RS-232 wiring

Three conductors are the usual minimum: the PC's TX to the device's RX, the PC's RX to the device's TX, and signal ground. A missing ground looks like a timeout or a CRC error even when the baud rate is right. Do not connect RS-232 (±5 to ±15 V) to an RS-485 terminal.

### RS-485 wiring

- **A and B.** The two data lines are a differential pair. Names vary (A/B, D+/D−, +/−). If a trunk is silent and the baud rate is already right, swap A and B at one end and test again.
- **2-wire vs 4-wire.** 2-wire is one pair shared by transmit and receive. 4-wire is a transmit pair and a receive pair. Do not mix them on one trunk.
- **Termination.** A 120 ohm resistor across the pair at each **end** of the trunk. Two resistors on a bus, not one per device. Skip them only on a very short bench lead.
- **Biasing.** Idle fail-safe bias (a pull-up on one line and a pull-down on the other, usually at one place on the trunk) keeps the line in a known state when nobody is transmitting. Many gateways already have this. Adding a second bias network fights the first.
- **Shield and ground.** Ground the cable shield at one end only, typically the panel that already has a solid ground. Connect signal common as the device manual shows. The shield is not a substitute for signal common.
- **Direction.** On 2-wire, only one device drives the pair at a time. For adapters that need a driver-enable pin, choose **Toggle RTS while transmitting**.

### USB adapters

Buy for the chipset, not the logo on the housing. FTDI, CH340/CH341, and CP210x are the ones these steps cover. An adapter that does not show a COM port or a `/dev/cu.*` node needs that chipset's driver, then a replug. RS-485 adapters that use RTS as driver enable need the RTS toggle. Adapters that wire TX to RX locally need echo suppression.

## Direct connect

Use **Direct connect** when the laptop is plugged into one device, with no building network in between.

**Serial.** Pick RS-232, RS-485 2-wire, or RS-485 4-wire, then the COM port or `/dev/cu.*` port. The description next to the name is the adapter the operating system reports. A port that appears after you plug the adapter in is marked as just plugged in. **Auto-detect** tries 9600, 19200, 38400, 57600, 115200, 4800, and 2400; the line settings 8N1, 8E1, 8O1, and 8N2; Modbus RTU and then ASCII; and slave IDs 1, 2, and 247 before the rest. It stops at the first valid answer, logs what it is trying, and **Cancel** stops it. It does not send slave ID 0, which is broadcast. The settings that worked are remembered for that port. **Connect with these settings** skips the sweep when you already know the baud and the slave ID.

**Ethernet.** The page reads the wired adapter. A 169.254 address means the computer made up a link-local address because nothing offered DHCP; a device at 192.168.1.1 is on a different subnet until you give the laptop a static address on the device's subnet. The page has the Windows and macOS steps. It does not change the operating system's network settings. When the laptop has a normal address on a /24 (or smaller), **Scan this subnet** probes only that subnet on port 502. **Factory addresses** tries a short list (192.168.1.1, 192.168.0.1, 10.0.0.1, and a few like them) that actually sit on the current subnet. **Connect to this IP** checks the address you type. Each open port is asked as slave 1, then 2, then 247.

A modern Ethernet port does not need a crossover cable. RS-232 needs TX, RX, and ground, and many devices need TX and RX swapped (a null-modem). On a PC DB9, pin 2 is receive, pin 3 is transmit, and pin 5 is ground. RS-485 A/B naming is not consistent; if the baud rate is right and the line is silent, swap the pair. The same notes are on the Direct connect page.

Once the device is in the list, scan it, apply a template, pick points, read them live, and export the PDF or CSV. That path is the same as a device found by a network sweep.

## What you do with it

1. **Discover** a host, a dash range (`10.20.1.10-10.20.1.40`), a short list, or a small CIDR. Or an RTU port (`COM3`, baud, parity, stop bits). For a gateway, set "stop after timeouts" to 0 so a gap in the unit IDs does not end the sweep. A run of timeouts means a silent bus; the early stop is there so a wrong baud rate does not sit on slave 247.
2. **Scan** each device, or every device in order (never in parallel). Ranges and chunk size are yours. The default is a polite window, not the entire 65536-address space.
3. **Label.** Auto-match uses vendor + product code, and prefers a template whose model matches. Import a CSV or Excel manual, edit it in the table, or type names on the register map and save that as a template. Matching is case-insensitive.
4. **Select** points, filter them, read them live, and save the selection as a named report profile.
5. **Export** a PDF (title page, device summary, per-device tables, page numbers) or the same rows as CSV. Optional logo on the title page.

Decoding covers `bool`, `bit` (0 = least significant bit), `int16`, `uint16`, `int32`, `uint32`, and `float32`, with word orders `ABCD`, `CDAB`, `BADC`, and `DCBA`, plus scale and offset. The address column shows the Modicon reference (`40001` is holding register protocol address 0) and the protocol address that is actually read.

### Template file

CSV (comments are optional) or an Excel workbook with a `Points` sheet and an optional `Meta` sheet:

```csv
# vendor: Northline Controls
# product_code: AHU-100
# model: AHU-100
# name: AHU-100 Air Handler
name,function,address,data_type,word_order,scale,offset,units,bit,description
Supply Air Temp,holding,0,int16,ABCD,0.1,0,°F,,Discharge air temperature
Fan Command,holding,6,bit,ABCD,1,0,,0,1 = fan commanded on
Supply Airflow,holding,10,float32,ABCD,1,0,CFM,,
```

`function` accepts `coil`, `discrete`, `input`, `holding`, or `fc01`–`fc04`, plus Modicon `0x` / `1x` / `3x` / `4x`. See `examples/ahu-100.csv` and `examples/io-16.csv`.

## Updating

The version in the sidebar is the version of the code you are running. Notes for each version are in `CHANGELOG.md`.

Surveys, templates, report profiles, settings, and logos are not in the program folder. They are in `%APPDATA%\ModbusMAP` on Windows and `~/Library/Application Support/ModbusMAP` on macOS (on Linux, `$XDG_DATA_HOME/ModbusMAP` or `~/.local/share/ModbusMAP`). The first launch after this change copies an old `data` folder next to the app into that place and leaves the original where it was. Later updates do not copy again if a database is already there.

The app will not update itself during a discovery or a scan. Check for updates only looks. **Update now** is refused until that work finishes.

### Source install (git checkout)

On Windows run `update.bat`. On macOS double-click `update.command`, or run `./update.sh`. The script fast-forwards this folder, reinstalls `requirements.txt`, and starts the app again. If you have local edits in the checkout, commit them or set them aside first; the update only fast-forwards. If the new code does not import, it resets to the commit you had and reinstalls that version's requirements. Your surveys are not in the folder being reset.

The in-app check, for a git checkout, uses `git fetch` on the remote you already cloned. A private Origin or GitHub remote works when your own git login works. No token is built into the app. If the new code does not start, the script restores the previous commit and stops. Open the app again with `start.bat` or `start.command`; the survey folder is untouched.

### Packaged .exe or .app

A packaged build has no git checkout. With no manifest URL it reads the latest public GitHub Release for this repository (`lebahye/modbus-map-app`) and compares that tag with the running version. No GitHub account is required. The app shows the release notes and a download link for the computer it is running on. It does not replace itself: quit, unzip the new build, and open it. Surveys stay in the user folder.

A version-manifest URL under Updates still overrides that check. An optional token is stored only in your user data folder and is sent as a bearer token to that URL. It is not written into the log and it is not shown back in the page.

The file looks like this:

```json
{
  "version": "1.2.0",
  "notes": "Fixed the register map scroll.",
  "downloads": {
    "windows": "https://example.invalid/ModbusMAP-1.2.0.exe",
    "macos": "https://example.invalid/ModbusMAP-1.2.0.app.zip"
  }
}
```

A packaged app does not replace itself while it is open (Windows locks the exe). It shows the notes and the download link. Quit, replace the build, and open it again. The user data folder is left in place.

The tradeoff: a public manifest URL is easy and needs no login, but anyone who can open the URL can see version numbers and download links. A token keeps the manifest as private as the repo, and each installed computer needs that token once. Shipping a token inside the app would publish it, so that is not the default.

## Tests

```bat
python -m pytest
```

They cover register decoding (including the four 32-bit word orders), scan fallback, template matching, PDF text, and the full discover → scan → match → live read → PDF and CSV path over Modbus TCP, RTU-over-TCP, and (on macOS and Linux) serial RTU and ASCII through a virtual serial pair. Windows has no pseudo-terminal, so that serial pair is skipped there; every other test still runs.

`.github/workflows/tests.yml` is a GitHub Actions workflow for `ubuntu-latest`, `windows-latest`, and `macos-latest`. It installs from `requirements.txt` in a clean venv, runs the suite, starts the app the way the launchers do (with `--no-browser`), exports a PDF and CSV from the simulator, builds the packaged app, and smoke-tests that binary. Pushing a tag named `v*` (for example `v1.2.2`) runs `.github/workflows/release.yml`. That builds a Windows setup program and a universal macOS disk image, checks that each one installs or mounts and that the app answers on `127.0.0.1`, and attaches them to a GitHub Release. Zips of the same programs are attached too. Physical serial adapters are not part of either workflow.

## Packaged app

Build on the operating system you are packaging for. PyInstaller does not cross-compile a Windows `.exe` from a Mac, or a Mac `.app` from Windows.

From the repository root, with the venv active and `pip install pyinstaller`:

```bat
pyinstaller packaging\ModbusMAP.spec
```

```bash
pyinstaller packaging/ModbusMAP.spec
```

- **On Windows** the spec writes a one-file program, `dist\ModbusMAP.exe`, with no console window. A `v*` tag wraps it in `ModbusMAP-Setup-<version>.exe`, which installs for the current user, adds a desktop icon, and does not remove `%APPDATA%\ModbusMAP` on uninstall.
- **On macOS** the spec writes `dist/ModbusMAP.app`. The release disk image is universal (Apple Silicon and Intel). Drag the app onto Applications. The first launch may need a right-click → Open because the app is not notarized. Surveys are stored in `~/Library/Application Support/ModbusMAP`.

The spec collects the `pymodbus` submodules and the UI files. If a frozen build reports a missing module, add it to `hiddenimports` in `packaging/ModbusMAP.spec`.

## Screenshots

The shots below are the simulator walkthrough: discover, scan, auto-match, point selection, live read.

![Overview, with the register-map caveat and the simulator](docs/screenshots/01-overview.png)

![Connection types: Ethernet, RTU-over-TCP, RS-232, and RS-485](docs/screenshots/02-discover.png)

![RS-485 2-wire: port, baud, framing, RTS toggle, and the RTU frame gap](docs/screenshots/02-rs485.png)

![Devices after a simulator scan. Five templates matched; the IO module has no device ID](docs/screenshots/03-devices.png)

![Air-handler map: Modicon address, scale, raw register, engineering value](docs/screenshots/04-register-map.png)

![Template library](docs/screenshots/05-templates.png)

![Point selection filtered to temperatures](docs/screenshots/06-points.png)

![Report profile with a live read](docs/screenshots/07-report.png)

A sample PDF from that same simulator is [`docs/sample-report.pdf`](docs/sample-report.pdf). Regenerate it with `python scripts/generate_sample_report.py`.

## Layout

`modbus_map/client.py` is the read-only client. `scan.py` and `discover.py` do the paced I/O. `simulator.py` is the TCP gateway. `library.py` imports and matches templates. `reports.py` builds the PDF and CSV. `server.py` is the local API and serves the browser UI in `static/`. Nothing in that path writes to a device.

The UI fonts are IBM Plex, under the SIL Open Font License (`modbus_map/static/fonts/OFL.txt`).
