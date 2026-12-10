"""Launch the local survey app."""

from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import threading
import webbrowser

import uvicorn

from modbus_map import __version__
from modbus_map.paths import prepare_data_dir
from modbus_map.server import create_app

QUIT_MESSAGE = (
    "Modbus MAP is running.\n\n"
    "Your web browser should have opened the survey.\n\n"
    "Leave this message open while you work.\n"
    "Click OK or Quit when you want to quit."
)


def should_show_quit_window(*, frozen: bool, no_ui: bool) -> bool:
    """Packaged launches show a Quit message instead of a console window."""
    return bool(frozen) and not no_ui


def wait_until_quit() -> bool:
    """Block until the person asks to quit.

    Returns False when no message could be shown, so a headless check can
    keep the server up until the process is stopped.
    """
    if sys.platform == "win32":
        message_box = ctypes.windll.user32.MessageBoxW
        message_box.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        message_box.restype = ctypes.c_int
        # OK button, information icon, bring the window forward.
        shown = message_box(None, QUIT_MESSAGE, "Modbus MAP", 0x50040)
        return shown == 1
    if sys.platform == "darwin":
        body = QUIT_MESSAGE.replace("\\", "\\\\").replace('"', "'").replace("\n", '" & return & "')
        script = (
            f'display dialog "{body}" buttons {{"Quit"}} '
            'default button "Quit" with title "Modbus MAP"'
        )
        completed = subprocess.run(["osascript", "-e", script], check=False)
        return completed.returncode == 0
    return False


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
    parser.add_argument(
        "--headless",
        action="store_true",
        help="No browser and no quit window. Used by install checks.",
    )
    parser.add_argument("--data-dir", default=None, help="Where the database, logo, and scans are stored")
    args = parser.parse_args(argv)
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        print(
            "Warning: the UI has no login. Binding to "
            f"{args.host} exposes the survey to anyone who can reach this port."
        )
    data_dir = prepare_data_dir(args.data_dir)
    app = create_app(
        data_dir=data_dir,
        sim_port=args.sim_port,
        start_simulator=not args.no_simulator,
    )
    url = f"http://{args.host}:{args.port}"
    print(f"Modbus MAP {__version__}")
    print(f"Open {url}")
    print("Read-only. The app never sends Modbus writes.")
    no_ui = args.no_browser or args.headless
    if not no_ui:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    def serve() -> None:
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")

    frozen = bool(getattr(sys, "frozen", False))
    if should_show_quit_window(frozen=frozen, no_ui=no_ui):
        worker = threading.Thread(target=serve, name="modbus-map-http", daemon=True)
        worker.start()
        if wait_until_quit():
            os._exit(0)
        worker.join()
        return
    serve()


if __name__ == "__main__":
    main()
