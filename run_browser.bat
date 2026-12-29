@echo off
chcp 65001 >nul
title Smart Media Archive Manager - Browser Mode
if not exist ".venv\Scripts\python.exe" (
    echo لطفاً ابتدا فایل install.bat را یک بار اجرا کنید.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" main.py --mode browser
pause
