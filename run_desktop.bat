@echo off
chcp 65001 >nul
title Smart Media Archive Manager - Desktop Mode
if not exist ".venv\Scripts\pythonw.exe" (
    echo لطفاً ابتدا فایل install.bat را یک بار اجرا کنید.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" main.py --mode desktop
