"""Safe cross-platform File Explorer opener (no shell=True)."""

from __future__ import annotations

import os
import platform
import subprocess


def open_in_file_manager(target_path: str) -> dict[str, str]:
    """Open a real folder (or select a file) in Windows File Explorer or OS file manager."""
    cleaned = os.path.normpath(target_path.strip())
    if not cleaned or not os.path.exists(cleaned):
        raise FileNotFoundError(f"مسیر در کامپیوتر پیدا نشد: {cleaned}")

    folder = cleaned if os.path.isdir(cleaned) else os.path.dirname(cleaned)
    system = platform.system()

    if system == "Windows":
        if os.path.isfile(cleaned):
            subprocess.Popen(["explorer", "/select,", cleaned])
        else:
            os.startfile(folder)  # type: ignore[attr-defined]
        return {"status": "opened", "path": cleaned, "platform": "Windows"}
    elif system == "Darwin":
        if os.path.isfile(cleaned):
            subprocess.Popen(["open", "-R", cleaned])
        else:
            subprocess.Popen(["open", folder])
        return {"status": "opened", "path": cleaned, "platform": "macOS"}
    else:
        # In headless Linux environments xdg-open may not have a display
        try:
            subprocess.Popen(["xdg-open", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"status": "opened", "path": folder, "platform": "Linux"}
        except FileNotFoundError:
            return {"status": "unsupported_headless", "path": folder, "platform": "Linux"}
