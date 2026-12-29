@echo off
chcp 65001 >nul
title Smart Media Archive Manager - نصب اولیه
echo ========================================================
echo   نصب اولیه Smart Media Archive Manager روی ویندوز
echo ========================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [خطا] Python روی سیستم شما پیدا نشد.
    echo لطفاً Python 3.11 یا 3.12 را از python.org دانلود و هنگام نصب
    echo گزینه "Add Python to PATH" را تیک بزنید.
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/3] در حال ساخت محیط مجزای برنامه...
    python -m venv .venv
)

echo [2/3] در حال نصب کتابخانه‌های اصلی...
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\pip.exe install -r requirements.txt

echo [3/3] در حال نصب ابزار پنجره دسکتاپ (pywebview)...
.venv\Scripts\pip.exe install pywebview

echo.
echo ========================================================
echo   نصب با موفقیت تمام شد!
echo   برای اجرا می‌توانید روی یکی از این فایل‌ها دوبار کلیک کنید:
echo     - run_desktop.bat  (نسخه دسکتاپ ویندوز)
echo     - run_browser.bat  (نسخه مرورگر محلی)
echo     - build_exe.bat    (ساخت فایل اجرایی EXE)
echo ========================================================
pause
