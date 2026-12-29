@echo off
chcp 65001 >nul
title Smart Media Archive Manager - Build EXE
echo ========================================================
echo   ساخت فایل اجرایی ویندوز (EXE)
echo ========================================================
if not exist ".venv\Scripts\python.exe" (
    echo لطفاً ابتدا فایل install.bat را اجرا کنید.
    pause
    exit /b 1
)
echo [1/2] نصب PyInstaller...
".venv\Scripts\pip.exe" install -r requirements-desktop.txt

echo [2/2] ساخت فایل اجرایی...
".venv\Scripts\pyinstaller.exe" --noconfirm --clean SmartMediaArchiveManager.spec

echo.
echo ========================================================
echo   فایل اجرایی آماده است در پوشه:
echo   dist\SmartMediaArchiveManager\SmartMediaArchiveManager.exe
echo   می‌توانید از این فایل یک Shortcut روی دسکتاپ بسازید.
echo ========================================================
pause
