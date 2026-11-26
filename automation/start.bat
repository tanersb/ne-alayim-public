@echo off
chcp 65001 >nul
title Satinalirken Telegram Bot v2 - 7/24 [CANLI]
cd /d "%~dp0"

echo ==================================================
echo   Satinalirken Telegram Bot v2 - 7/24 Baslatiliyor
echo ==================================================
echo Klasor: %CD%
echo.

REM Arka plan Gorev Zamanlayici gorevi aciksa 409 Conflict olmasin diye durdur
schtasks /End /TN "SatinAlirkenTelegramBot" >nul 2>&1

REM Playwright tarayici yolunu otomatik ayarla
if exist "%CD%\data\ms-playwright" (
    set "PLAYWRIGHT_BROWSERS_PATH=%CD%\data\ms-playwright"
) else if exist "%LOCALAPPDATA%\ms-playwright" (
    set "PLAYWRIGHT_BROWSERS_PATH=%LOCALAPPDATA%\ms-playwright"
)

:loop
echo [%DATE% %TIME%] Bot baslatiliyor...
python bot.py
if errorlevel 1 (
    py bot.py
)
echo.
echo [%DATE% %TIME%] Bot kapandi. 5 saniye sonra otomatik yeniden baslatilacak... (Durdurmak icin Ctrl+C)
timeout /t 5 /nobreak >nul
goto :loop
