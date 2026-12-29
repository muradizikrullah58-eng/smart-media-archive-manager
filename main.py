"""Unified entrypoint for Smart Media Archive Manager (desktop EXE & local browser)."""

from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser

import uvicorn

from app import __app_name__, __version__
from app.api import create_app
from app.config import DEFAULT_HOST, DEFAULT_PORT
from app.desktop_ui import launch_desktop


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{__app_name__} v{__version__}")
    parser.add_argument(
        "--mode",
        choices=["desktop", "browser"],
        default="desktop" if getattr(sys, "frozen", False) else "browser",
        help="Run as native desktop window or local browser server.",
    )
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open browser tab.")
    args = parser.parse_args()

    if args.mode == "desktop":
        launch_desktop(host=args.host, port=args.port)
        return

    url = f"http://{args.host}:{args.port}"
    app = create_app()
    if not args.no_open:
        def _open_later() -> None:
            time.sleep(0.9)
            webbrowser.open(url)
        threading.Thread(target=_open_later, daemon=True).start()

    print("=" * 56)
    print(f"  {__app_name__} v{__version__}")
    print(f"  آدرس محلی برنامه در مرورگر: {url}")
    print("  برای خروج، کلیدهای Ctrl+C را فشار دهید.")
    print("=" * 56)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
