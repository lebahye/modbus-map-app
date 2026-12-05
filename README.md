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

- **Read only.** The client has no write methods. Function codes 5, 6, 15, 16, 22, and 23 are never sent. The built-in simulator rejects them.
- **Paced.** Every scan and discovery takes a delay between requests (default 100 ms on a real subnet, lower on the simulator). Retries apply to timeouts, not to a successful exception.
- **Timeouts are not split.** If a block times out, it is retried a few times and then marked as an error. Splitting a timeout into dozens of single-address reads is how a survey tool floods a live controller.
- **Illegal function is not split.** If the device says the function is unsupported, the rest of that table is skipped.
- **Illegal address is split.** A block that contains a hole is cut in half until the responding addresses are found. That is the usual way a real device reports "that register does not exist."
- **The UI binds to this PC.** `python run.py` listens on `127.0.0.1` only. There is no login. Do not pass `--host 0.0.0.0` on a shared network unless you trust everyone who can open the port.
- **Values are one read.** The PDF is not a trend and not a commanded setpoint.

## Run it

Python 3.11 or newer. Windows is the target; macOS and Linux work the same way.

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

On macOS or Linux, activate with `source .venv/bin/activate` instead. The browser opens to `http://127.0.0.1:8765`. The database, uploaded logo, and scan results live in a `data` folder next to where you launched it (next to the `.exe` if you package it).

```bat
python run.py --no-browser --port 8765 --sim-port 1502
python run.py --no-simulator
```

Useful flags: `--data-dir`, `--no-browser`, `--no-simulator`, `--sim-port`, `--port`, `--host`.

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

## Tests

```bat
python -m pytest
```

They cover register decoding (including the four 32-bit word orders), scan fallback (split on illegal address or an oversized count, do not split on illegal function, do not binary-search a timeout), template import/export and device-ID matching, PDF text and page numbers, and the full discover → scan → match → live read → PDF path against the simulator.

## Windows executable

The supported way to run it is the virtualenv above. To hand someone a single file, [PyInstaller](https://pyinstaller.org/) can bundle it. From the repository root, with the venv active:

```bat
pip install pyinstaller
pyinstaller packaging\ModbusMAP.spec
```

`dist\ModbusMAP.exe` is a console program so you can see the URL and any serial-port error. It still opens the browser. The `data` folder is created beside the exe. The spec collects the `pymodbus` submodules and the static files (UI and fonts). If a frozen build complains about a missing module, add it to `hiddenimports` in `packaging/ModbusMAP.spec`.

Serial discovery needs an actual COM port. The TCP simulator does not.

## Screenshots

The shots below are the simulator walkthrough: discover, scan, auto-match, point selection, live read.

![Overview, with the register-map caveat and the simulator](docs/screenshots/01-overview.png)

![TCP and RTU discovery](docs/screenshots/02-discover.png)

![Devices after a simulator scan. Five templates matched; the IO module has no device ID](docs/screenshots/03-devices.png)

![Air-handler map: Modicon address, scale, raw register, engineering value](docs/screenshots/04-register-map.png)

![Template library](docs/screenshots/05-templates.png)

![Point selection filtered to temperatures](docs/screenshots/06-points.png)

![Report profile with a live read](docs/screenshots/07-report.png)

A sample PDF from that same simulator is [`docs/sample-report.pdf`](docs/sample-report.pdf). Regenerate it with `python scripts/generate_sample_report.py`.

## Layout

`modbus_map/client.py` is the read-only client. `scan.py` and `discover.py` do the paced I/O. `simulator.py` is the TCP gateway. `library.py` imports and matches templates. `reports.py` builds the PDF and CSV. `server.py` is the local API and serves the browser UI in `static/`. Nothing in that path writes to a device.

The UI fonts are IBM Plex, under the SIL Open Font License (`modbus_map/static/fonts/OFL.txt`).
