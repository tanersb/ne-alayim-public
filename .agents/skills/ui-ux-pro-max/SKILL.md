---
name: ui-ux-pro-max
description: >-
  Web arayüzü, yönetim paneli ve aydınlık/karanlık tema uyumlu (kullanım sahnesine göre) HTML/CSS bileşenleri tasarlar; report-formatter'ın onaylı satın alma karşılaştırma sonuçlarını "3'lü Net Öneri" + "Tüm İncelenen Modeller & Puanlar" + "Kategori Kalite & Sepet Rehberi" içeren interaktif görsel panele dönüştürür. Her üründe Kopyala butonu, Resmi Satıcı, Taksit, 2-3 Yıllık TCO ve Gizli Ek Masraf Uyarısı SVG rozetleriyle yer alır.
---

# UI/UX Pro Max (Arayüz Tasarımcısı ve Görsel Raporlama Alt Aracı)

> **Rol:** Satın alma iş akışında **`report-formatter` (`report-agent`) alt aracı** olarak onaylı sonuçları `.agents/tools/panel_builder.py` ve `AGENTS.md` Kural 14 standardına uygun, tek dosya taşınabilir HTML arayüzlerine dönüştürür.

## Zorunlu Satın Alma Arayüzü Kuralları

1. **3 Ana Sekme:**
   - **Sekme 1 (`3'lü Net Öneri`):** `1. Seçim`, `Ekonomik F/P`, `Üst Sınıf (Stretch)` + alt `Alırken Dikkat` bandı.
   - **Sekme 2 (`Tüm İncelenen Modeller & Puanlar`):** Elenenler dahil tüm modellerin alt kriter puanları (`puan_kirilimi`), **Kargo Durumu & Ücretsiz Kargo Eşiği**, **Satıcı Puanı**, **Banka Bazlı Taksit**, **Geçmiş Veri Durumu**, **`Gizli Ek Masraf`**, **`2-3 Yıllık TCO`** ve **`Resmi Satıcı`** sütunları/rozetleri.
   - **Sekme 3 (`Kategori Kalite & Sepet Rehberi`):** Toplam peşin + aylık taksit + gizli ek masraf özeti (`sepet_kampanya.py`) ve kategori seçim kontrol listesi.
2. **Görsel Kurallar (Kural 14):**
   - Emoji yerine çizilmiş **SVG ikonlar** kullanılır; `border-left` renkli şerit, gradient metin, kart içinde kart ve aşırı kullanılan fontlar (`Inter`, `Roboto`) yasaktır.
   - Aydınlık/karanlık tema kullanım sahnesine göre seçilir; kontrast en az `4.5:1`, sayılar `tabular-nums`, `prefers-reduced-motion` ve `:focus-visible` zorunludur.
   - Harici Tailwind CDN yerine tek dosya gömülü CSS (`.agents/tools/panel_builder.py` motoru) kullanılır.
3. **Zorunlu Bilgi Rozetleri (Her Kartta ve Tüm Modeller Tablosunda):**
   - **Kargo Durumu & Ücretsiz Kargo Eşiği**
   - **Satıcı Puanı** (`>= 9.0` veya `Resmi Satıcı`)
   - **En Ucuz vs Yetkili/Resmi Satıcı**
   - **Banka Bazlı Taksit** (karta/bankaya göre peşin fiyatına taksit özeti)
   - **Geçmiş Veri Durumu** (yüzdelik dilim veya `"Geçmiş Veri: Bugün Başladı (1 Günlük)"`)
   - **2–3 Yıllık Toplam Maliyet (TCO)**
   - **Gizli Ek Masraf Uyarısı**
4. **Zorunlu Kopyala Butonu:**
   - Her `Mağaza` butonunun yanında mutlaka iframe uyumlu 3 katmanlı `Kopyala` butonu yer alır ve `Kopyala` butonuna **yalnızca doğrudan ürün URL'si** bağlanır (arama linki bağlanamaz).
5. **Sıfır Veri Manipülasyonu:** `scores.json` ve `conflicts.json` içindeki hiçbir puan veya `"veri yok"` etiketi gizlenmez; bulunamayan veri sönük `.na` stiliyle gösterilir.
