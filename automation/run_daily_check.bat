@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_EXE="
for /f "delims=" %%P in ('where python 2^>nul') do (
    echo "%%P" | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        set "PY_EXE=%%P"
        goto :found_py
    )
)

echo [HATA] Sistemde gecerli Python bulunamadi!
exit /b 1

:found_py
echo [SatinAlirken] Gunluk fiyat taramasi baslatiliyor...
"%PY_EXE%" scripts\price_fetcher.py
if errorlevel 1 (
    echo [HATA] price_fetcher.py basarisiz oldu.
    exit /b 1
)
"%PY_EXE%" scripts\alert_evaluator.py
if errorlevel 1 (
    echo [HATA] alert_evaluator.py basarisiz oldu.
    exit /b 1
)
echo [SatinAlirken] Tamamlandi.
