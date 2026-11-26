@echo off
chcp 65001 >nul
echo === SatinAlirken PC Ortam Kurulumu ===
cd /d "%~dp0"

python --version
if errorlevel 1 (
    echo [HATA] Python bulunamadi. Lutfen Python 3.11+ kurup PATH'e ekleyin.
    pause
    exit /b 1
)
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
    echo [HATA] Python 3.11+ gereklidir. Lutfen surumu guncelleyin.
    pause
    exit /b 1
)

node --version >nul 2>&1
if errorlevel 1 (
    echo [UYARI] Node.js bulunamadi. Panel JS dogrulamasi ve api-anything icin Node.js 18+ onerilir.
) else (
    for /f "delims=" %%v in ('node --version') do echo Node.js: %%v
)

echo.
echo [1/4] Bagimliliklar kuruluyor (automation\requirements.txt)...
python -m pip install -r automation\requirements.txt
if errorlevel 1 (
    echo [HATA] pip install basarisiz oldu.
    pause
    exit /b 1
)

echo.
echo [2/4] Playwright Chromium kontrol ediliyor...
python -c "import os; from playwright.sync_api import sync_playwright; p = sync_playwright().start(); ok = os.path.exists(p.chromium.executable_path); p.stop(); raise SystemExit(0 if ok else 1)" >nul 2>&1
if errorlevel 1 (
    echo [UYARI] Playwright Chromium kurulu degil. Canli tarama icin su komutu calistirin:
    echo         python -m playwright install chromium
) else (
    echo [TAMAM] Playwright Chromium hazir.
)

echo.
echo [3/4] v2 panel araclari dogrulaniyor...
python .agents\tools\panel_builder.py --help >nul
if errorlevel 1 (
    echo [HATA] panel_builder.py calismadi.
    pause
    exit /b 1
)

echo.
echo [4/4] Otomasyon birim testleri calistiriliyor...
pushd automation
python -m unittest discover -s tests -v
set TEST_ERR=%errorlevel%
popd

if not "%TEST_ERR%"=="0" (
    echo [UYARI] Bazi testler basarisiz oldu.
    pause
    exit /b %TEST_ERR%
)

echo.
echo [TAMAM] Bu PC calismaya hazir.
echo Not: automation\.env dosyanizi (API/Telegram anahtarlari) el ile kopyalamayi unutmayin.
pause
