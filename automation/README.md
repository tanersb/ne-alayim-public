# SatınAlırken — 7/24 Telegram Fiyat Takip Botu

Bu modül; Akakçe, Amazon TR, Hepsiburada, Trendyol ve diğer e-ticaret sitelerindeki ürün fiyatlarını **7/24** takip eder, sahte indirimleri eler, gerçek fiyat düşüşü veya 12 aylık dip dilim (`%20` altı) yakalandığında **tıklanabilir mağaza butonlu** Telegram bildirimi gönderir.

## 1. Telegram Token ve Chat ID Alma

1. **Bot Token:** Telegram'da `@BotFather` botunu açın, `/newbot` yazıp yönergeleri izleyin ve size verilen `TELEGRAM_BOT_TOKEN` değerini kopyalayın.
2. **Chat ID:** Telegram'da `@userinfobot` (veya `@raw_data_bot`) bota `/start` yazarak kendi sayısal `Id` bilginizi (`TELEGRAM_CHAT_ID`) alın.
   > **Güvenlik:** `TELEGRAM_CHAT_ID` girildiğinde bot yalnızca sizin hesabınızdan gelen komutlara yanıt verir; başkaları botunuzu kullanamaz.

## 2. `.env` Dosyasını Hazırlama

`automation/` klasörü içinde `.env.example` dosyasını `.env` adıyla kopyalayın ve bilgilerinizi girin:

```bash
cp .env.example .env
```

`.env` içeriği:

```env
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrsTUVwxyz
TELEGRAM_CHAT_ID=987654321
CHECK_INTERVAL_HOURS=6
COOLDOWN_HOURS=24
NOTIFY_SCAN_SUMMARY=true
QUIET_HOURS=23:00-08:00
PROXY_URL=
```

- `CHECK_INTERVAL_HOURS=6`: Varsayılan tarama aralığı (saat).
- `QUIET_HOURS`: Sessiz saat aralığı (`Europe/Istanbul`); bu saatlerde oluşan alarmlar `data/pending_alerts.json` içinde bekletilir ve sessiz saat bitince toplu gönderilir (boş bırakılırsa kapalıdır).
- `PROXY_URL`: Veri merkezi (VPS) IP engellerine karşı opsiyonel HTTP/SOCKS5 proxy adresi.
- `API_ANYTHING_ENABLED` *(opsiyonel)*: `true` yapıldığında veya Playwright bot koruması/hata verdiğinde `npx -y api-anything call` üzerinden yedek/hızlı fiyat çekmeyi dener (15 sn zaman aşımı; `npx` kurulu değilse sessizce atlanır, domain bazlı özel komut için `API_ANYTHING_COMMANDS` JSON haritası tanımlanabilir).
- `TELEGRAM_PUBLIC_ANALIZ` *(varsayılan `false`)*: `true` yapıldığında `TELEGRAM_CHAT_ID` dışındaki Telegram kullanıcıları da **yalnızca** `/start`, `/yardim`, `/analiz`, `/apikey`, `/apikey_sil` ve `/iptal` komutlarını kendi `user_id`'lerine özel Gemini API anahtarıyla (BYOK — Bring Your Own Key) kullanabilir. Takip/admin komutları (`/ekle`, `/durum`, `/tara` vb.) her zaman yalnızca `TELEGRAM_CHAT_ID` sahibine açıktır.
- `GEMINI_MODEL` *(varsayılan `gemini-2.5-flash`)*: `/analiz` komutu için kullanılacak Gemini model adı.
- `SERPER_API_KEY` *(opsiyonel)*: `/analiz` sırasında canlı ürün/şikayet web araması için global Serper.dev API anahtarı (2.500 ücretsiz sorgu).
- `GOOGLE_SEARCH_API_KEY` ve `GOOGLE_SEARCH_CX` *(opsiyonel)*: Serper alternatifi olarak global Google Custom Search API anahtarı ve Search Engine ID (günde 100 ücretsiz sorgu). Kullanıcılar dilerse `/searchkey` ile kendi anahtarlarını da tanımlayabilir.

## 3. Sunucuda Çalıştırma

### Seçenek A: Docker Compose ile 7/24 (Önerilen)

Sunucuda Docker ve Docker Compose kuruluysa tek komut yeterlidir:

```bash
cd automation
docker compose up -d --build
```

Yararlı Docker komutları:
- Logları canlı izlemek için: `docker compose logs -f`
- Botu durdurmak için: `docker compose down`
- Güncelleme sonrası yeniden başlatmak için: `docker compose up -d --build`

> **Veri Kalıcılığı ve İzin Notu:** `docker-compose.yml` varsayılan olarak Docker tarafından yönetilen named volume (`satinalirken_data:/app/data`) kullanır. Bunun yerine doğrudan host üzerindeki bir klasörü (`./data:/app/data`) bind mount olarak bağlamak isterseniz, konteyner içindeki `botuser` (UID `10001`) için yazma izni hatası almamak adına önce `chown -R 10001:10001 ./data` komutunu çalıştırın.

### Seçenek B: Doğrudan Python ile (Yerel / VPS)

Python 3.10+ ortamında bağımlılıkları ve Playwright Chromium tarayıcısını kurup çalıştırın:

```bash
cd automation
pip install -r requirements.txt
playwright install chromium
python bot.py
```

## 4. Telegram Bot Komutları

| Komut | Açıklama |
| :--- | :--- |
| `/start` veya `/yardim` | Kısa kullanım rehberini ve ana menüyü gösterir |
| `/ekle <link> <hedef_fiyat> [ürün adı]` | İzleme listesine yeni ürün ekler (argümansız yazılırsa Akıllı Ekleme Sihirbazı başlar) |
| `/hedef <id_veya_no> <yeni_fiyat>` | Ürünün hedef fiyatını günceller (`/hedef 1 2200`) |
| `/grafik <id_veya_no>` | Ürünün fiyat geçmişi grafiğini (`price_chart_<id>.png`) çizip gönderir |
| `/sil <id_veya_no>` | Ürünü ID veya sıra numarasıyla siler (`/sil 1`) |
| `/durum` | Tüm ürünlerin güncel fiyat, hedef farkı ve durumunu listeler |
| `/tara` | Anında fiyat taraması başlatır ve fırsatları bildirir |
| `/analiz [sorgu]` | Kullanıcının kendi Gemini API anahtarıyla (BYOK) akıllı satın alma analizi yapar ve HTML rapor gönderir |
| `/apikey [anahtar]` | Kullanıcıya özel Gemini API anahtarını kaydeder (güvenlik için ham mesajı silmeyi dener) |
| `/apikey_sil` | Kullanıcının kayıtlı Gemini API anahtarını siler |
| `/searchkey <key> [cx]` | İsteğe bağlı web arama API anahtarını kaydeder (`/searchkey <serper_key>` veya `/searchkey <google_key> <cx_id>`) |
| `/searchkey_sil` | Kullanıcının kayıtlı web arama API yapılandırmasını siler |
| `/iptal` | Devam eden sihirbaz veya hedef düzenleme akışını iptal eder |

### BYOK (Kendi Gemini API Anahtarınla Analiz) ve `TELEGRAM_PUBLIC_ANALIZ`
- `/ekle`, `/sil`, `/hedef`, `/grafik`, `/durum`, `/tara` ve sistem durumu komutları hiçbir zaman Gemini API anahtarı istemez ve her zaman yalnızca `TELEGRAM_CHAT_ID` sahibine açıktır.
- `/analiz` komutu her kullanıcının kendi Gemini API anahtarıyla (`/apikey`) çalışır; anahtarlar kullanıcı (`user_id`) bazında izole saklanır ve loglarda (`AIza***`) maskelenir.
- `TELEGRAM_PUBLIC_ANALIZ=false` iken tüm bot yalnızca `TELEGRAM_CHAT_ID` sahibine açıktır; `true` yapıldığında diğer kullanıcılar da kendi anahtarlarıyla `/analiz` kullanabilir.

### Ana Menü Butonları, 2 Katmanlı Butonlar ve 30 Dk Acil Alarm
- **Ana Menü Butonları:** Alt klavyede tek dokunuşla erişilen **Listem** (`📋 Takip Listem`), **Şimdi Tara** (`🔄 Şimdi Tara`), **Ürün Ekle** (`➕ Ürün Ekle`) ve **Sistem Durumu** (`⚙️ Sistem Durumu`) butonları bulunur.
- **2 Katmanlı Satır İçi Butonlar:** `/durum` ve alarm bildirimlerinde ürün bazlı satır içi (inline) butonlar üzerinden grafik çizme, hedef güncelleme, duraklatma/devam ettirme, erteleme (snooze) ve 30 dk / 6 saat tarama sıklığı seçimi yapılabilir.
- **30 Dk Acil Alarm:** Seçili ürünler için tarama sıklığı `30 dk` (`check_interval_minutes: 30`) olarak ayarlanabilir; böylece kritik ürünlerde varsayılan 6 saatlik döngü beklenmeden 30 dakikada bir acil fiyat kontrolü yapılır.

## 5. Klasör Yapısı

```text
automation/
├── bot.py                        # Telegram botu + JobQueue otomatik zamanlayıcı
├── Dockerfile                    # Playwright + Python sunucu imajı (non-root botuser)
├── docker-compose.yml            # 7/24 kalıcı servis tanımı (.env, data volume)
├── .dockerignore                 # Docker build bağlamından hariç tutulan dosyalar
├── requirements.txt              # Python bağımlılıkları
├── .env.example                  # Ortam değişkenleri şablonu
├── install_windows_task.bat      # Windows Görev Zamanlayıcı arka plan kurulumu
├── uninstall_windows_task.bat    # Windows Görev Zamanlayıcı kaldırma betiği
├── run_daily_check.bat           # Tek seferlik manuel/zamanlanmış tarama betiği
├── data/
│   ├── watchlist.json            # Takip edilen ürünler ve son alarm/fiyat durumları
│   ├── pending_alerts.json       # QUIET_HOURS sırasında bekletilen alarmlar
│   ├── history.csv               # Günlük fiyat geçmişi (12 aylık dip dilim hesabı için)
│   ├── external_history.csv      # Dış kaynaklardan içe aktarılan geçmiş fiyat serileri
│   └── charts/                   # /grafik komutuyla üretilen PNG fiyat grafikleri
├── scripts/
│   ├── storage.py                # Thread-safe watchlist, history & external_history yönetimi
│   ├── price_fetcher.py          # Playwright + JSON-LD + OpenGraph + CSS fiyat çekici
│   ├── alert_evaluator.py        # Hedef fiyat, %5+ düşüş, 12 aylık dip & sahte indirim filtresi
│   ├── chart_generator.py        # Matplotlib OOP API ile fiyat geçmişi grafiği üretici
│   └── telegram_notifier.py      # HTML bildirim formatlayıcı ve InlineKeyboard buton gönderici
└── tests/
    └── test_bot_core.py          # Çekirdek bot, depolama, grafik ve alarm birim testleri
```
