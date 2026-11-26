@echo off
chcp 65001 >nul
setlocal

set "TASK_NAME=SatinAlirkenTelegramBot"
echo [*] %TASK_NAME% durduruluyor ve kaldiriliyor...

schtasks /End /TN "%TASK_NAME%" >nul 2>&1
schtasks /Delete /TN "%TASK_NAME%" /F >nul 2>&1

if errorlevel 1 (
    echo [BILGI] Gorev bulunamadi veya yonetici yetkisi gerekiyor.
) else (
    echo [OK] Gorev basariyla durduruldu ve kaldirildi.
)
pause
