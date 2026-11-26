@echo off
chcp 65001 >nul
setlocal EnableExtensions

set "BOT_DIR=%~dp0"
if "%BOT_DIR:~-1%"=="\" set "BOT_DIR=%BOT_DIR:~0,-1%"
set "TASK_NAME=SatinAlirkenTelegramBot"

echo ==================================================
echo  SatinAlirken Telegram Bot - Windows VDS Kurulumu
echo ==================================================
echo Klasor: %BOT_DIR%
echo.

cd /d "%BOT_DIR%"

if not exist "%BOT_DIR%\.env" (
    if exist "%BOT_DIR%\.env.example" (
        copy "%BOT_DIR%\.env.example" "%BOT_DIR%\.env" >nul
        echo [UYARI] .env bulunamadi, .env.example kopyalandi!
        echo Lutfen "%BOT_DIR%\.env" dosyasini acip TELEGRAM_BOT_TOKEN ve TELEGRAM_CHAT_ID girin.
        notepad "%BOT_DIR%\.env"
    ) else (
        echo [HATA] .env ve .env.example bulunamadi!
        pause
        exit /b 1
    )
)

set "PYW_EXE="
set "PY_EXE="
for /f "delims=" %%P in ('where pythonw 2^>nul') do (
    echo "%%P" | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        set "PYW_EXE=%%P"
        goto :found_pyw
    )
)
for /f "delims=" %%P in ('where python 2^>nul') do (
    echo "%%P" | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        set "PYW_EXE=%%P"
        echo [UYARI] pythonw.exe bulunamadi, python.exe fallback kullaniliyor ^(arka planda konsol penceresi gorunebilir^).
        goto :found_pyw
    )
)

echo [HATA] Sistemde Python bulunamadi! Python 3.11+ kurup PATH'e ekleyin.
pause
exit /b 1

:found_pyw
for %%I in ("%PYW_EXE%") do set "PY_EXE=%%~dpIpython.exe"
if not exist "%PY_EXE%" set "PY_EXE=%PYW_EXE%"
echo [OK] Calistirici: %PYW_EXE%
echo [OK] Python CLI : %PY_EXE%

set "PLAYWRIGHT_BROWSERS_PATH=%BOT_DIR%\data\ms-playwright"
if not exist "%PLAYWRIGHT_BROWSERS_PATH%" mkdir "%PLAYWRIGHT_BROWSERS_PATH%"

set /p INSTALL_DEPS="Gerekli Python paketleri ve Chromium kurulsun mu? (E/H) [E]: "
if /i "%INSTALL_DEPS%"=="" set "INSTALL_DEPS=E"
if /i "%INSTALL_DEPS%"=="E" (
    echo [*] Paketler kuruluyor...
    "%PY_EXE%" -m pip install -r "%BOT_DIR%\requirements.txt"
    if errorlevel 1 (
        echo [HATA] pip install basarisiz oldu.
        pause
        exit /b 1
    )
    echo [*] Chromium tarayicisi kuruluyor ^(%PLAYWRIGHT_BROWSERS_PATH%^)...
    "%PY_EXE%" -m playwright install chromium
    if errorlevel 1 (
        echo [HATA] playwright install chromium basarisiz oldu.
        pause
        exit /b 1
    )
)

echo [*] Windows Gorev Zamanlayici kaydi olusturuluyor (%TASK_NAME%)...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop';" ^
  "$q = [char]34;" ^
  "$action = New-ScheduledTaskAction -Execute $env:PYW_EXE -Argument ($q + $env:BOT_DIR + '\bot.py' + $q) -WorkingDirectory $env:BOT_DIR;" ^
  "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1);" ^
  "$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator);" ^
  "if ($isAdmin) { $trigger = New-ScheduledTaskTrigger -AtStartup; Register-ScheduledTask -TaskName $env:TASK_NAME -Action $action -Trigger $trigger -Settings $settings -User 'SYSTEM' -RunLevel Highest -Force | Out-Null; Write-Host '[OK] Sistem acilisinda (SYSTEM) arka planda calisacak sekilde kuruldu.' }" ^
  "else { $trigger = New-ScheduledTaskTrigger -AtLogOn; Register-ScheduledTask -TaskName $env:TASK_NAME -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null; Write-Host '[OK] Oturum acilisinda arka planda calisacak sekilde kuruldu (AtStartup icin Yonetici olarak calistirin).' }"

if errorlevel 1 (
    echo [HATA] Zamanlanmis gorev olusturulamadi!
    pause
    exit /b 1
)

echo [*] Bot simdi arka planda baslatiliyor...
schtasks /Run /TN "%TASK_NAME%" >nul
if errorlevel 1 (
    echo [HATA] Zamanlanmis gorev baslatilamadi!
    pause
    exit /b 1
)
echo.
echo [BASARILI] Bot artik CMD penceresi olmadan arka planda calisiyor!
echo - Log dosyasi: "%BOT_DIR%\data\bot.log"
echo - Durdurmak/Kaldirmak icin: uninstall_windows_task.bat
pause
