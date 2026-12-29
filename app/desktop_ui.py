"""Native Windows desktop window launcher sharing the FastAPI core and SQLite DB.

Uses pywebview when installed (for standalone EXE native window). Falls back cleanly
to Chrome/Edge app-mode or default browser if pywebview isn't installed yet.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
import webbrowser

import uvicorn

from . import __app_name__
from .api import create_app
from .config import DEFAULT_HOST, DEFAULT_PORT


def _run_server(host: str, port: int) -> None:
    import sys

    app = create_app()
    log_cfg = None if (sys.stdout is None or getattr(sys, "frozen", False)) else uvicorn.config.LOGGING_CONFIG
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", log_config=log_cfg)
    server = uvicorn.Server(config)
    server.run()


def _wait_for_port(url: str, timeout: float = 10.0) -> None:
    import httpx

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{url}/api/health", timeout=1.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.2)


def _open_chromeless_browser(url: str) -> bool:
    for binary in ("msedge", "chrome", "google-chrome", "chromium"):
        exe = shutil.which(binary)
        if exe:
            subprocess.Popen([exe, f"--app={url}", "--window-size=1360,860"])
            return True
    return False


def launch_desktop(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    url = f"http://{host}:{port}"
    server_thread = threading.Thread(target=_run_server, args=(host, port), daemon=True, name="SMAM-API")
    server_thread.start()
    _wait_for_port(url)

    try:
        import webview  # type: ignore

        webview.create_window(
            title=f"{__app_name__} — مدیریت هوشمند آرشیو رسانه‌ای",
            url=url,
            width=1380,
            height=880,
            min_size=(1024, 680),
            text_select=True,
        )
        webview.start()
        return
    except ImportError:
        pass

    if not _open_chromeless_browser(url):
        webbrowser.open(url)

    print(f"{__app_name__} در حال اجرا است: {url}")
    print("برای بستن برنامه این پنجره را ببندید یا Ctrl+C بزنید.")
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
