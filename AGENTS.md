# SatınAlırken — Çok Ajanlı Satın Alma, Kategori Profili, Fiyat Geçmişi ve Doğrulama Mimarisi

## Temel Kural: Bir Skill Bir Ajan, Her Ürün Kendi Cetveliyle Ölçülür

Her ajanın kendi talimatı, kendi araçları ve sabit bir çıktı formatı vardır. Ajanların kendisi değişmez; yalnızca `category-router`'ın seçtiği kategori profiline (`.agents/profiles/<kategori>.yaml`) göre hangi soruları soracaklarını (`intake_questions`), hangi kriterleri (`required_specs`), hangi şikayet sınıflarını (`complaint_taxonomy`) ve hangi kaynak önceliğini (`source_priority`) kullanacaklarını değiştirirler.

### Ajan – Skill – Profilden Okuduğu Alan – Çıktı Tablosu

| Ajan | Skill | Profilden Okuduğu Alan (`.yaml`) | Çıktı |
| :--- | :--- | :--- | :--- |
| `orchestrator` | `smart-purchase-analyst` | Tüm akış koordinasyonu | Nihai rapor / hızlı link akışı |
| `category-router` | `category-router` | `.agents/profiles/*.yaml` | `routing.json` |
| `category-builder` | `category-builder` | Yeni kategori araştırması | `.agents/profiles/_draft/<kategori>.yaml` |
| `intake-agent` | `need-profile-intake` | `intake_questions`, `weights`, `stretch_budget_pct` | `profile.json` (Bütçe, kesin limit mi, öncelikler) |
| `research-agent` | `web-researcher` | `required_specs`, `source_priority`, `compatibility_checks`, `stretch_budget_pct` | `raw_data.json` (+ Kutu içeriği + Ekstra Öneri adayları) |
| `complaint-agent` | `complaint-miner` | `complaint_taxonomy` | `complaints.json` |
| `price-agent` | `price-checker-tr` | — (En ucuz vs Resmi Satıcı + Taksit + 2-3 Yıllık TCO + Gizli Ek Masraf) | `prices.json` |
| `lens-agent` | `product-lens` | — (Yan Teknoloji Gerçek Faydası + Sürpriz Maliyet + Gizli Risk/Darboğaz) | `ek_riskler` / `Alırken dikkat` |
| `campaign-agent` | `campaign-checker` | — (Marka/Satıcı Kademeli Sepet + Havale + Peşin Taksit + Bitiş Tarihi) | `data/kampanyalar.json` |
| `abroad-agent` | `abroad-price-analyzer` | — (Vizesiz/Vizeli Ülke + Tax-Free + 430 € Gümrük + Risk/Avantaj/Dezavantaj) | `abroad_prices.json` |
| `warranty-agent` | `warranty-service-checker` | `required_specs` (garanti) | `warranty.json` |
| `price-history-agent` | `price-history-tracker` | `price_history` (`window_days`, `snapshot_per_day`) | `history.csv`, `history_stats.json`, `price_chart_<ürün>.png` |
| `verifier-agent` | `source-verifier` | `red_flags`, `data_shelf_life_months` | `conflicts.json` |
| `scoring-agent` | `weighted-scorecard` | `weights`, `version`, `compatibility_checks` | `scores.json` (+ TCO/Taksit/Masraf + Uyumluluk + Stretch) |
| `guard-agent` | `evidence-guard` | `required_specs`, `compatibility_checks`, `red_flags` | `audit.json` (onay veya itiraz, maks. 2 tur) |
| `report-agent` | `report-formatter` | `category`, `version` | 3'lü Öneri + Tüm Modeller Sekmesi + Kopyala Butonlu Görsel Panel |

---

## İş Akışı: Kategori Seç -> Ürüne Özel Sor -> Paralel Topla -> Doğrula ve Puanla

```text
Kullanıcı (Ürün veya Kategori Gönderir)
   ↓
orchestrator (smart-purchase-analyst)
   ↓
category-router ──┬─ profil var ──► .agents/profiles/<kategori>.yaml (routing.json)
                  └─ profil yok ──► _generic.yaml + category-builder ──► _draft/<kategori>.yaml ──► (Onay)
   ↓
intake-agent (need-profile-intake)
   ├─ Kategori profilindeki ürüne özel soruları (intake_questions) sorar
   ├─ Cevap gelirse ──► Kişiselleştirilmiş profile.json (strict_budget: true/false)
   └─ Cevap gelmezse ("genel değerlendir") ──► Varsayılan genel profile.json (default_profile: true)
   ↓
┌──────────────────┬──────────────────┬──────────────────┬───────────────────────┬──────────────────────────┬───────────────────────┐
│ research-agent   │ complaint-agent  │ price-agent      │ abroad-agent          │ warranty-agent           │ price-history-agent   │ ← Paralel
│ (+Kutu İçeriği)  │ (complaint-miner)│(+Resmi+Taksit+TCO)│(abroad-price-analyzer)│(warranty-service-checker)│(price-history-tracker)│
└────────┬─────────┴────────┬─────────┴────────┬─────────┴───────────┬───────────┴────────────┬─────────────┴───────────┬───────────┘
         └──────────────────┴──────────────────┴─────────────────────┴────────────────────────┴─────────────────────────┘
                                                       ↓
                                verifier-agent (source-verifier) ──► conflicts.json (eski veri & red_flags)
                                                       ↓
                                scoring-agent (weighted-scorecard) ──► scores.json (TCO + Taksit + Limit + Stretch)
                                                       ↓
                                guard-agent (evidence-guard) ──► onay / itiraz (maks. 2 tur)
                                                       ↓
                                report-agent (report-formatter) ──► Görsel Panel (3'lü Öneri + Tüm Modeller + Kopyala)
```

---

## Zorunlu Mimari ve Veri Kuralları

1. **Ürüne Göre Değişen Sorular, Dinamik Ağırlık ve Cevapsız (Genel) Mod:** Kullanıcı cevap verirse analiz yanıtlara göre, vermezse kategori varsayılanlarıyla (`default_profile: true`) yapılır. Kullanıcı belirli bir kriter için *"önemsiz / gerek yok"* (ör. orijinal marka, tasarım) veya *"en önemli önceliğim bu"* dediğinde, profildeki `weights` ağırlıkları o oturum için dinamik olarak yeniden dağıtılır (toplam yine `100` kalır; düşürülen kriterin puanı F/P veya kullanıcının öne çıkardığı kritere aktarılır ve `puanlama_notu` içinde açıkça yazılır).
2. **Ekstra Öneri ve Bütçe Esnekliği (`10.000 TL vs 12.000 TL`):** Bütçenin `%15–20` üstünde seviye atlatan ürün varsa asla boş geçilmez; kesin limit verilmişse ana kazanan limit içinden seçilir, üst model ayrıca gösterilir.
3. **🛡️ Satıcı Güvenilirlik, `seller_min_score: 9.0` & Resmi Satıcı Kuralı:** `price-checker-tr` her üründe **En Ucuz Satıcı** ile **En Ucuz Yetkili/Resmi Satıcı**yı ayırır; pazaryerinde en ucuz satıcının puanı `9.0` altındaysa (`seller_min_score: 9.0`) veya yeni/belirsiz satıcıysa **sıralamadan çıkarılmaz, yine önerilir** ama yanına **`"⚠️ Satıcı Puanı Düşük (X.X/10)"`** uyarısı konur. Yetkili/resmi satıcıyla arada 50–100 TL fark varsa sahte/teşhir riskine karşı resmi satıcı da öne çıkarılır.
4. **🔗 `browser` Canlı Doğrulama, Opsiyonel `api-anything` & Arama Linki Yasağı:** `search_web` yalnızca ilk keşif içindir; seçilen ilk 3 ürün için `browser` alt ajanı ile Akakçe / Amazon TR / Hepsiburada / Trendyol / resmi mağaza ürün sayfası canlı olarak açılıp tam tıklanabilir doğrudan ürün URL'si alınır. Chrome Remote Debugging kapalıysa veya pazaryeri bot korumasına takılırsa harici `api-anything` CLI/MCP katmanı (`npx -y api-anything`) veya `live_akakce_check.py` ile Akakçe `JSON-LD` doğrulanır. `?q=`, `/ara?`, `/sr?` gibi arama linkleri `store_url` olarak kullanılamaz.
5. **🚚 Sepet & Kargo Son Fiyatı / Ücretsiz Kargo Eşiği:** Ürün fiyatına varsa kargo ücreti (`shipping_try`) eklenir ve ücretsiz kargo sınırı (`free_shipping_threshold_note`) belirtilir; fiyat sıralaması kargo dahil gerçek sepet tutarına göre yapılır.
6. **💳 Banka Bazlı Canlı Taksit & Gerçek Ödeme Maliyeti:** Genel taksit ifadeleri yerine mağaza ürün sayfasındaki gerçek taksit tablosundan banka/kart bazlı (Maximum, Bonus, World, Axess vb.) peşin fiyatına taksit sayısı ve vade farkı (`installments_by_bank`) doğrulanıp fiyata oranlanır.
7. **🔄 2–3 Yıllık Toplam Kullanım Maliyeti (TCO) & 🏷️ Gizli Ek Masraf:** Yıllık filtre/keçe/pil/elektrik gibi sarf giderleri ve kutudan çıkmayan parça/ek masraf uyarıları (`Ek Masraf Uyarısı`) her ürün için zorunlu olarak hesaplanır.
8. **Aynı Tabloda Sadece Aynı Kategori & Ayrı Uyumluluk Etiketi:** Farklı kategoriler aynı puan tablosuna girmez; uyumluluk `Uyumlu` / `Uyumsuz` / `Belirsiz` etiketiyle gösterilir.
9. **`"veri yok"` Dürüstlüğü, Sahte İndirim & Fiyat Geçmişi Kuralı:** Bulunamayan veri tahmin edilmez (`value: null, note: "veri yok"`); `list_price_try` son 90 günlük gerçek satışla doğrulanır. Geçmiş fiyat serisi doğrulanamıyorsa `"DÜŞÜK"` / `"NORMAL"` tahmini yapılmaz, seri **`"Bugün Başladı (1 Günlük)"`** olarak işaretlenir.
10. **📡 Sosyal Medya, Forum ve Video İnceleme Okumaları (Zorunlu Zincir):** `complaint-agent` (`complaint-miner`) ve `research-agent` (`web-researcher`); forum/makale okumalarında `automation/scripts/page_reader.py` (`trafilatura` + SSRF/injection kalkanı), YouTube uzun kullanım inceleme altyazılarında `automation/scripts/youtube_reader.py` (`youtube-transcript-api` + SQLite `sayfa_onbellegi`), ücretsiz arama yedeğinde `automation/scripts/web_search.py` (`search_with_free_fallback`) ve kuruluysa salt-okuma `agent-reach` katmanını kullanır.
11. **📊 Sadeleştirilmiş Tek Çıktı Standardı (Çift HTML Panel + Sohbet İçi Net Özet):** Her ürün, oda veya paket araştırmasında sonuç **tek bir standartla** sunulur:
    - **Tarayıcıda Otomatik Açılan Çift HTML Panel (`panel_builder.py`):** Hem hafif (`*_paneli.html`) hem de base64 gömülü paylaşılabilir (`*_paylasilabilir.html`) HTML üretilir, `impeccable` (`[]`) ile doğrulanır ve tarayıcıda açılır.
    - **Sohbet İçi Net Karar Özeti:** 3'lü Net Öneri (`1. Seçim F/P`, `Muadil/Ekonomik`, `Üst Segment Stretch`) + hangi alışveriş siteleri ve forumların tarandığını gösteren şeffaf kaynak tablosu + en kritik `Alırken Dikkat` uyarıları + her iki HTML dosyasının tıklanabilir `file://` bağlantısı verilir.
    - *(Sohbet içi `<agent-embed>` / `generative_ui` gömülü widget'ı yalnızca kullanıcı açıkça isterse ayrıca üretilir; gereksiz çifte HTML tekrarı yapılmaz.)*
12. **🔗 Zorunlu Tıklanabilir Çift HTML Çıktısı (`file://` Kartı + Tarayıcıda Otomatik Açma):** Her ürün veya paket araştırması tamamlandığında üretilen HTML panelleri (`localhost` sunucusu kurma zorunluluğu olmadan) doğrudan kullanıcının varsayılan tarayıcısında açılır (`Start-Process`) ve yanıtın sonunda hem normal hem `--paylasilabilir` `[dosya_adi.html](file:///...)` bağlantıları verilir.
13. **⚡ Ana Model Neon / Pro İken Alt Ajan Model Kuralı:** Ana ajan **Neon** (veya üst sınıf bir model) üzerinde çalışırken, paralel araştırma/tarama alt ajanları (`invoke_subagent`) `inherit` ile ağır modelden çağrılmaz; kota ve hız optimizasyonu için alt seviye hızlı modelle (`Model: "flash"`) çağrılır. Aktif `/swarm` oturumlarında ise (model listesinde mevcutsa) doğrudan **Hydrogen** modeli seçilir.

14. **🎨 Tasarım Standardı (Zorunlu Skill'ler + Referans Panel):** Bundan sonra üretilen her HTML panel, rapor veya arayüz (ürün karşılaştırma, ev dizaynı, mobilya paneli vb.) şu şekilde yapılır:
    - **Skill'ler:** `.agents/skills/` altındaki `impeccable` (tasarım kalitesi ve denetim), `design-taste-frontend` + `taste-skill` (sıradan "yapay zeka işi" görünümden kaçınma), `ui-ux-pro-max` (satın alma paneli yapısı) ve metinler için `humanizer` okunup uygulanır. Skill'in kendi kurallarıyla çelişen bir istek gelirse kullanıcıya sorulur.
    - **Referans:** Kalite çıtası `.agents/tools/panel_builder.py` ile üretilen `koltuk_karsilastirma_paneli.html` ve `masa_karsilastirma_paneli.html`'dir. Yeni paneller bu ortak motoru kullanır: sıralı satırlar ve açılır detay, puan/fiyat/ölçü çubukları, net öneri kartları, ürün görselleri, filtre ve sıralama, kontrol listesi.
    - **Görsel kurallar:** Emoji yerine çizilmiş SVG ikon; renkli `border-left` yok; gradient metin yok; kart içinde kart yok; kicker/eyebrow başlık yok; aşırı kullanılan fontlar (Inter, Roboto vb.) ve krem/bej zemin yok; aydınlık/karanlık tema kullanım sahnesine göre seçilir; kontrast en az 4.5:1; sayılar `tabular-nums`; `prefers-reduced-motion` desteği; klavye odağı görünür.
    - **İçerik dürüstlüğü:** Bulunamayan veri `veri yok` olarak sönük gösterilir; puanın nasıl verildiği sayfada belirtilir; ürün görseli resmi sayfadan veya kullanıcının kendi fotoğrafından gelir ve kaynağı altyazıda yazılır.
    - **Doğrulama:** HTML yazıldıktan sonra tek seferde `.agents/skills/impeccable/scripts/impeccable.cmd detect --json <dosya>` çalıştırılır, çıkan uyarılar giderilir, gömülü JavaScript `node --check` ile denetlenir. Tarayıcıda görsel kontrol mümkünse yapılır, mümkün değilse kullanıcıya açıkça söylenir.
    - **Taşınabilirlik:** Bu skill'ler proje klasöründe durur; klasör başka PC'ye taşınınca kural ve skill'ler birlikte gelir.

15. **🧱 Ortak Ürün Şeması, Fiyat Gözlemi & Kanıt Etiketi (Zorunlu):** Kategori araştırmalarının kalıcı verisi `.agents/schema/urun.schema.json` şemasına uyar: ortak çekirdek alanlar `id`, `kategori`, `marka`, `model`, `url`, `gorsel`; kategoriye özel ölçü/özellikler `specs` içinde, anahtarları `.agents/profiles/<profil>.yaml` dosyasındaki `required_specs` ile birebir bağlıdır. Her `specs` hücresi `{value, note?, source_url?, confidence?, dogrulama?, cekilme_tarihi?}` biçimindedir (`dogrulama`: `canli | katalog | kullanici | tahmin-yok`; bulunamayan veri `value: null`, `note: "veri yok ..."`, `dogrulama: "tahmin-yok"`). `data_shelf_life_months` süresini aşan veriler bayat uyarısı alır. **Fiyatlar ürün kaydında tutulmaz:** her kategori klasöründeki `fiyat_gozlemleri.jsonl` dosyasına (`.agents/schema/fiyat_gozlemi.schema.json`) yalnızca satır eklenir (`python .agents/tools/fiyat_gozlem.py ekle ...`). Paneldeki güncel fiyat, geçmiş serisi (14 gün altı tahminsiz) ve sahte indirim kontrolü `fiyat_gozlem.ozet()` ile hesaplanır. HTML üretiminden önce `python .agents/tools/urun_dogrula.py <dosya.json>` çalıştırılır.

16. **🖥️ Tek Ortak HTML Motoru, Zorunlu Görsel & Çift HTML Çıktısı (`panel_builder.py` + `--paylasilabilir`):** Kategori başına ayrı `build_*.py` scripti yazılmaz. **Her ürün, oda veya paket araştırmasında yalnızca metin/Markdown özetle yetinmek yasaktır:** klasöre `panel_config.json` + şemaya uygun `*_urunler.json` + `fiyat_gozlemleri.jsonl` konur, **her kalem/ürün için resmi katalog (`og:image`/üretici/Akakçe) veya kullanıcı görseli ZORUNLU olarak eklenir (`preflight_check` `görselsiz=0`)** ve **hem normal hafif sürüm (`python .agents/tools/panel_builder.py <klasör>`, görseller `images/<id>.jpg` göreli yoluyla `~120–170 KB`) hem de telefona/dışa gönderimde görsellerin kaybolmaması için base64 gömülü tek dosya (`python .agents/tools/panel_builder.py <klasör> --paylasilabilir` -> `*_paylasilabilir.html`) ZORUNLU olarak birlikte üretilip tarayıcıda açılır** ve iki dosya da kullanıcıya sunulur. Şeffaf PNG ürün görselleri JPEG'e çevrilirken siyah arka plana düşmemesi için beyaz (`#FFFFFF`) zeminle birleştirilir ve kart/küçük resimlerde kesilmeden `object-fit: contain` ile sunulur; başlık üzerine gelince açılan ekstra hover görsel büyütme (`.img-pop`) kullanılmaz (görseller zaten kart ve satırlarda doğrudan görünür). Fiyat geçmişi penceresindeki istatistik kartları (`.ph-stats > div`) genel `<dl>` kurallarından izole dikey yapıda (`overflow-wrap: anywhere`) ve açıklama noktaları (`.ph-dot`) sabit `10×10px` olarak hizalanır. Birden fazla parçadan oluşan paket/kombinasyon ürünlerde tek `url` ile yetinilmez; her parçanın doğrudan ürün sayfası ve fiyatı `linkler: [{etiket, url}]` dizisine yazılır ve motor bunu **`Parça linkleri (N) ▾`** açılır butonu olarak sunar. Her üründe profil ağırlıklarına uygun `puan_kirilimi` (`kriter, puan, maks, renk, neden`) doldurulur; motor bunu çok renkli SVG puan halkası ve tıklanınca büyüyen detaylı puan dökümü penceresi olarak sunar. Üretim öncesi `preflight_check` (eksik fiyat, URL/arama linki, eksik görsel) otomatik çalışır (`--strict` modda eksikte durdurur).

17. **🗄️ Ortak SQLite Katmanı & Oturum Durumu (`satinalirken.db` & `STATE.json`):** Kategoriler arası sorgulama ve CSV aktarımı için `.agents/tools/satinalirken_db.py` (`data/satinalirken.db`) kullanılır; `automation/scripts/storage.py` canlı bot fiyatlarını buraya aynalar. Oturum kaldığı yer notu olarak elle `*_DEVAM_NOTU.md` yazılmaz; her kategori klasöründe `STATE.json` (`.agents/tools/durum_yonet.py`) durumunu (`intake | arastirma | dogrulama | panel | tamam`) ve son çıktıyı otomatik tutar.

18. **🛒 Takip Köprüsü & Toplu Sepet Kampanyaları (`takip_koprusu.py` & `sepet_kampanya.py`):** Araştırmada seçilen ilk 3 öneri `python .agents/tools/takip_koprusu.py <klasör>` ile Telegram `automation/data/watchlist.json` takibine alınır. Marka/satıcı bazlı kademeli sepet indirimleri, havale ve peşin taksit avantajları `.agents/schema/kampanya.schema.json` uyumlu `data/kampanyalar.json` içinde tutulur (tarama ve tazeleme: `campaign-checker` skill'i; şema ve bitiş tarihi kontrolü: `python .agents/tools/sepet_kampanya.py dogrula`); farklı kategorilerden toplu alımlarda `sepet_kampanya.py` ile tekli vs toplu net fiyat ve bir sonraki eşiğe kalan tutar hesaplanır.

19. **🌿 Git Versiyonlama & `.gitignore` Disiplini:** Büyük üretilen HTML panelleri (`data/**/*_paneli.html`, `data/**/*_paylasilabilir.html`), `data/**/images/`, `data/satinalirken.db*`, `__pycache__/` ve `.env` / bot logları `.gitignore` ile hariç tutulur; şemalar, araçlar, profiller ve veri JSON/JSONL dosyaları commit edilir.
20. **🔄 İki PC Senkronizasyonu, Taşınabilirlik & Ortam Eşitleme (Zorunlu):** Farklı PC'ler arasında klasör kopyalanmaz; tek kaynak olarak **kendi GitHub reposu (tercihen Private)** (`git pull` / `git add -A && git commit && git push`) kullanılır. Kodlarda `C:\Users\...\brain\...` veya makineye özel mutlak yollar yazılamaz; tüm yollar `Path(__file__).resolve()` ile dinamik çözülür, görseller `data/<kategori>/images/` içinde tutulur ve dışa paylaşımda `*_paylasilabilir.html` kullanılır. Yeni PC'de ortam eşitlemek için kökteki `setup_pc.bat` (`automation/requirements.txt` dahil) çalıştırılır. `automation/bot.py` aynı anda iki PC'den çalıştırılmaz (tek ana PC veya VDS).
