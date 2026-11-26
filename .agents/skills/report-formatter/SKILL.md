---
name: report-formatter
description: >-
  evidence-guard tarafından onaylanan satın alma analiz sonuçlarını 3 sekmeli şeffaf yapıda sunar (report-agent): 1) 3'lü Net Öneri, 2) Tüm İncelenen Modeller & Alt Puanlar, 3) Sepet Simülatörü. Her üründe "En Ucuz vs Yetkili Satıcı", "Karta Göre Taksit", "2-3 Yıllık Toplam Maliyet (TCO)" ve "Gizli Ek Masraf Uyarısı" mutlaka gösterilir.
---

# Report Formatter (`report-agent` — Standart Kanıtlı Rapor ve Görsel Sunum Uzmanı)

> **Ön Koşul:** `report-formatter` yalnızca `evidence-guard` (`audit.json` -> `status: "approved"`) onayından geçmiş verileri sunar.

## Zorunlu Çift Katmanlı Sunum Yapısı (3'lü Özet + Tüm Modeller Sekmesi)

### Sekme 1: 3'lü Net Öneri Kartları (Varsayılan Görünüm)
1. **1. Seçim (Ana Kazanan)**
2. **Ekonomik Sağlam (Bütçe İçi F/P)**
3. **Bütçe Esnerse Seviye Atlatan (`Stretch`)**
*(Varsa elenen/tuzak modeller alt "Alırken Dikkat" bandında gösterilir; ayrı 4. ana kart açılmaz.)*

Her öneride şu maliyet/güven alanları ve rozetler (emoji yerine çizilmiş SVG ikonlarla) mutlaka yer alır:
- **Doğrudan Ürün URL'si:** Arama sonucu linki değil, doğrulanmış doğrudan ürün sayfası URL'si (`parça linkleri` varsa açılır liste).
- **Kargo Durumu:** `Ücretsiz Kargo` / `+XX TL Kargo` / `X TL üzeri ücretsiz`.
- **Satıcı Güvenliği & Puanı:** En ucuz satıcı vs **Yetkili/Resmi Satıcı** (50–100 TL fark varsa doğrudan resmi satıcı önerilir) ve satıcı puanı (`>= 9.0` veya `Resmi Satıcı`).
- **Banka/Kart Bazlı Peşin Taksit Özeti:** Karta/bankaya göre peşin fiyatına taksit sayısı ve aylık taksit tutarı.
- **Fiyat Geçmişi Durumu (`MIN_SERI_GUN = 14`):** `fiyat_gozlem.ozet()` ile doğrulanan gerçek fiyat serisi `>= 14` gün ise yüzdelik dilim (`percentile`) ve fiyat dönemi gösterilir; `< 14` gün ise dönem tahmini yapılmaz, `"Geçmiş Veri: Bugün Başladı (1 Günlük)"` veya `"Yetersiz Seri (N Günlük < 14 Gün)"` yazılır.
- **2–3 Yıllık Toplam Maliyet (TCO):** Alış fiyatı + yıllık sarf/filtre/keçe/pil maliyeti.
- **Gizli Ek Masraf Uyarısı:** Kutudan çıkmayan başlık/kılıf/pil/priz gibi ekstra masraf varsa tutarıyla uyarı, yoksa `"Ek masraf yok"`.

### Sekme 2: İncelenen Tüm Modeller ve Kriter Bazlı Puanlar (`*_urunler.json` / `scores.json` Tam Liste)
- Elenenler dahil **incelenen tüm modellerin** 100 üzerinden toplam puanını, alt kriter puanlarını (`puan_kirilimi` SVG halkası / dökümü), varsa dinamik ağırlık gerekçesini (`puanlama_notu`) ve yukarıdaki tüm maliyet/satıcı/link alanlarını gösterir.

### Sekme 3: Kategori Kalite, Sepet & Bütçe Rehberi (ve varsa Yurt Dışı Karşılaştırması)
- Seçili ürünlerin toplam peşin/taksitli maliyetini, gizli ek masraflar dahil gerçek toplamını (`sepet_kampanya.py` eşik analiziyle), kategori kontrol listesini ve `abroad_prices.json` varsa (`abroad_applicable: true` kategorilerde) Vizesiz/Vizeli yurt dışı + 430 € gümrük kıyasını sunar.

## Sadeleştirilmiş Tek Çıktı Standardı ve Zorunlu HTML Kuralları (AGENTS.md Kural 11, 12, 14, 16)
- **Çift HTML + Sohbet Özeti (Kural 11 & 12):** Sonuçlar tek bir standartla sunulur:
  1. **Tarayıcıda Açılan Çift HTML Panel:** `.agents/tools/panel_builder.py <klasör>` (hafif sürüm, `*_paneli.html`) ve `python .agents/tools/panel_builder.py <klasör> --paylasilabilir` (base64 gömülü tek dosya, `*_paylasilabilir.html`) üretilip varsayılan tarayıcıda (`Start-Process`) açılır.
  2. **Sohbet İçi Net Karar Özeti:** 3'lü Net Öneri (`1. Seçim F/P`, `Muadil/Ekonomik`, `Üst Segment Stretch`) + hangi alışveriş siteleri ve forumların tarandığını gösteren şeffaf kaynak tablosu + en kritik `Alırken Dikkat` uyarıları + her iki HTML dosyasının tıklanabilir `file://` bağlantısı verilir.
- **Sohbet İçi `<agent-embed>` / `generative_ui` Kuralı:** Sohbet içi `<agent-embed>` widget'ı **yalnızca kullanıcı açıkça isterse** ayrıca üretilir; normal akışta gereksiz çifte HTML tekrarı yapılmaz. İstenirse aynı sade CSS + SVG + 3 sekme standardı uygulanır.
- **Görsel Standart & Çevrimdışı Taşınabilirlik:** Harici CDN Tailwind (`tailwindcss.min.js`) kullanılmaz; tüm CSS dosya içinde gömülüdür. Emoji yerine çizilmiş SVG ikonlar, `tabular-nums`, `prefers-reduced-motion`, `:focus-visible`, en az 4.5:1 kontrast ve ürün görseli altyazısı (`<figcaption>`) zorunludur (`border-left` renkli şerit, gradient metin ve kart içinde kart yasaktır).
- **Zorunlu 3 Katmanlı Kopyala Fallback Kuralı:** `file:///` ve korumalı webview/iframe ortamlarında kopyala butonlarında **asla tek başına `navigator.clipboard` kullanılmaz**; her zaman 3 katmanlı fallback (`navigator.clipboard.writeText` → gizli `<textarea>` + `document.execCommand('copy')` → son çare `window.prompt`) uygulanır.
- **Doğrulama:** Üretilen her HTML `.agents/skills/impeccable/scripts/impeccable.cmd detect --json <dosya>` (`[]`) ve `node --check` ile denetlenir.
- **Excel / CSV Tablosu:** `excel-data-automator` ile.
