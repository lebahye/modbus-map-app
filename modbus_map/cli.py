"""Launch the local survey app."""

from __future__ import annotations

import argparse
import threading
import webbrowser

import uvicorn

from modbus_map import __version__
from modbus_map.paths import default_data_dir
from modbus_map.server import create_app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="modbus-map",
        description="Modbus MAP — local, read-only Modbus survey and PDF point reports.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="UI bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="UI port (default 8765)")
    parser.add_argument("--sim-port", type=int, default=1502, help="Built-in simulator Modbus port")
    parser.add_argument("--no-simulator", action="store_true", help="Do not start the built-in simulator")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser")
    parser.add_argument("--data-dir", default=None, help="Where the database, logo, and scans are stored")
    args = parser.parse_args(argv)
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        print(
            "Warning: the UI has no login. Binding to "
            f"{args.host} exposes the survey to anyone who can reach this port."
        )
    data_dir = default_data_dir() if not args.data_dir else __import__("pathlib").Path(args.data_dir)
    app = create_app(
        data_dir=data_dir,
        sim_port=args.sim_port,
        start_simulator=not args.no_simulator,
    )
    url = f"http://{args.host}:{args.port}"
    print(f"Modbus MAP {__version__}")
    print(f"Open {url}")
    print("Read-only. The app never sends Modbus writes.")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
