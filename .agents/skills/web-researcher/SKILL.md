---
name: web-researcher
description: >-
  Ürünlerin teknik özelliklerini, ölçülerini, kutu içeriğini (eksik parça/başlık olup olmadığını), sarf malzeme ihtiyacını ve birincil kaynak verilerini toplar (research-agent). Seçilen kategori profilindeki required_specs, source_priority ve compatibility_checks alanlarını okur; ayrıca bütçe içi ve +%15-20 üst bütçedeki (stretch_budget_pct) güçlü F/P rakiplerini ham veriye (raw_data.json) dahil eder.
---

# Web Researcher (`research-agent` — Ham Veri, Teknik Özellik ve Kutu İçeriği Toplayıcı)

> **Görev Ayrımı Kuralı:** `web-researcher` **yalnızca veri toplar**, puanlama yapmaz. Kullanıcının gönderdiği ürün(ler)in yanında, aynı kategorideki en güçlü bütçe içi ve `+%15–20` üst (`stretch_upgrade`) adayları da araştırıp `raw_data.json` listesine ekler.

## Profilden Okuduğu Alanlar (`profiles/<kategori>.yaml`)

1. **`required_specs`:** O ürün kategorisinde mutlaka aranması gereken teknik alanlar.
2. **`source_priority`:** Kategoriye göre güvenilir kaynak sıralaması.
3. **`compatibility_checks`:** Fiziksel/teknik uyumluluk verileri.
4. **`stretch_budget_pct`:** Bütçenin yüzde kaç üstüne kadar seviye atlatan alternatif aranacağı.

## Kurallar

1. **Eksiksiz `required_specs` Taraması:** Profildeki tüm zorunlu teknik alanları ara.
2. **🏷️ Kutu İçeriği, Gizli Eksik & Kutu İçi Artı Değer Kontrolü (`box_contents` & `box_value_bonus`):**
   - Her ürün için kutunun içinden nelerin çıktığını ve nelerin **çıkmadığını** (ör. fön makinesinde difüzör/dar başlık, baskülde pil, ütü masasında priz/kol aparatı, SSD'de soğutucu blok, sürahide yedek filtre) mutlaka kaydet ki `price-agent` gizli ek masrafı hesaplayabilsin.
   - **Rakibe Göre Artı Değer (`box_value_bonus`):** Rakiplerin ekstra parayla sattığı yüksek değerli aksesuarları (ör. ayaklı şarj/park standı, evcil hayvan tüy/tarama başlığı, 180° katlanır esnek dirsek, çift ana rulo başlık, yedek filtre/pil) kutuda **ücretsiz** veren ürünleri özellikle işaretle ve rakip eşdeğer aksesuar fiyatını not düş.
   - **Yerel Okuma & YouTube Kutu Açılımı Doğrulaması (Önce Yerel Araçlar, Sonra `agent-reach`):**
     - `box_contents` (eksik parça) ve `box_value_bonus` (kutudan ücretsiz çıkan ekstra stand/aparat/başlık) bilgisini yalnızca satıcı/üretici ilanına bırakma.
     - İnceleme ve teknik forum sayfalarını `automation/scripts/page_reader.py` (`fetch_clean_markdown`), YouTube kutu açılım (unboxing) ve uzun kullanım videolarının altyazılarını **önce** `automation/scripts/youtube_reader.py` (`fetch_youtube_transcript`), arama yedeğini ise `automation/scripts/web_search.py` (`search_with_free_fallback`) ile çek.
     - Yerel araçlarla erişilemeyen video yorumları, Reddit/X detayları için gerekirse kuruluysa salt-okuma `agent-reach` katmanını kullan. Bölge/versiyon farkından kaynaklanan eksik parça veya ekstra aksesuar uyarılarını teyit et; kanıt bulunamazsa tahmin etme.
3. **Ekstra Öneri / F/P Sıçraması Adayı Bulma:**
   - Aynı bütçede (`in_budget_alternative`) ve bütçenin `%15–20` üstünde (`stretch_upgrade`) bariz üstün 1'er rakip adayı listeye ekle.
4. **"Veri Yok" ve v2 Şema Kuralı:** Bulunamayan hiçbir özelliği tahmin etme; `{value: null, note: "veri yok", dogrulama: "tahmin-yok"}` yaz. Kalıcı v2 dosyası (`*_urunler.json`) üretiliyorsa tüm `specs` hücrelerini `.agents/schema/urun.schema.json` formatında (`value, note, source_url, confidence, dogrulama, cekilme_tarihi`) doldur.
5. **Çoklu Kaynak Kaydı:** Çelişkili ölçü/özellik görürsen her iki kaynağı da `raw_data.json` veya notlara kaydet.
