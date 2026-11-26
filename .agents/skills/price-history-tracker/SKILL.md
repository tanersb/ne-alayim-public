---
name: price-history-tracker
description: >-
  Ürünlerin son 365 gündeki fiyat gözlemlerini kategori profilindeki (.agents/profiles/<kategori>.yaml) price_history ayarlarına göre v2 fiyat_gozlemleri.jsonl katmanına kaydeder (fiyat_gozlem.py), MIN_SERI_GUN = 14 kuralıyla istatistik/dönem analizi çıkarır, gerektiğinde yıllık grafik üretir ve sahte indirimleri yakalar (price-history-agent).
---

# Price History Tracker (`price-history-agent` — Fiyat Geçmişi, Yıllık Grafik ve Sahte İndirim Analisti)

> **Temel İlke:** "Bugünkü fiyat tek başına yalan söyler; yıllık grafik ise sahte indirimi ele verir." `price-history-tracker` seçilen kategori profilindeki (`.agents/profiles/<kategori>.yaml`) `price_history` ayarlarını (`window_days`, `snapshot_per_day`) okur; v2 veri katmanında `fiyat_gozlemleri.jsonl` (`python .agents/tools/fiyat_gozlem.py`) ile çalışır ve yalnızca tarihsel fiyat serisi, sahte indirim doğrulaması ve en uygun mağaza linkleri ile ilgilenir.

## Profilden Okuduğu Alanlar (`profiles/<kategori>.yaml`)

- **`price_history.window_days`:** Tarihsel analiz penceresi (varsayılan `365` gün).
- **`price_history.snapshot_per_day`:** Kategorinin fiyat oynaklığına göre günlük kayıt sıklığı (ör. ütü masasında `1`, fiyatın hızlı oynadığı ekran kartı ve monitörde `2`).

## Kurallar

1. **v2 Fiyat Gözlem Kaydı (`fiyat_gozlemleri.jsonl`):** Her ürün için satıcı bazında güncel fiyatı (`fiyat`), varsa liste fiyatını (`liste_fiyat`), kargo tutarını (`kargo`) ve doğrudan ürün sayfası linkini (`kaynak_url`) `python .agents/tools/fiyat_gozlem.py ekle` ile `fiyat_gozlemleri.jsonl` dosyasına ekle (isteğe bağlı geriye dönük uyumlulukta `history.csv` kullanılıyorsa aynı gün `date + product + store` tekrarını engelle).
2. **`MIN_SERI_GUN = 14` ve Geçmiş Veri Yoksa Tahmin Yapmama Kuralı (`fiyat_gozlem.py` & AGENTS.md Kural 9 & 15):**
   - Karşılaştırma sitesinin (Akakçe/Cimri) geçmiş fiyat grafiğine canlı erişilemeyen veya doğrulanmış gözlem serisi **`14` günden (`MIN_SERI_GUN = 14`) kısa** olan ürünlerde seriyi **asla uydurma**.
   - `n < 14` gün olduğunda `"DÜŞÜK"`, `"NORMAL"` veya `"YÜKSEK"` fiyat dönemi tahmini yapmak **kesinlikle yasaktır**; `fiyat_gozlem.ozet()` çıktısına paralel olarak `"Geçmiş Veri: Bugün Başladı (1 Günlük)"` veya `"Yetersiz Seri (N Günlük < 14 Gün)"` notu düş ve ürünü `takip_koprusu.py` ile `automation/data/watchlist.json` takibine al.
3. **Eksik Gün Başlığı (Grafik Üretiliyorsa):** 365 günden kısa veri varsa (`days_of_data < 330`) grafiğin (`price_chart_<ürün>.png`) başlığına otomatik olarak `"(yalnızca N günlük veri)"` yaz.
4. **Boşlukları Birleştirme:** Veri alınamayan günleri (`NaN`) çizgiyle birleştirme; grafikte kesik bırak.
5. **Zorunlu İstatistik Metrikleri (`fiyat_gozlem.ozet()` / `history_stats.json`):** Güncel fiyat, pencere içi en düşük, en yüksek, medyan, medyana göre fark (`%`), yüzdelik dilim (`percentile`) ve **yalnızca `>= 14` günlük gerçek seri varsa** fiyat dönemi etiketi (`düşük` / `normal` / `yüksek`).
6. **Sahte İndirim Doğrulaması (`MIN_SERI_GUN = 14` & 90 Gün Kuralı):** Yalnızca `>= 14` günlük seri varsa son 90 günde gerçek satış fiyatının `liste_fiyat` seviyesinde olup olmadığını kontrol et; değilse `"sahte indirim"` uyarısı üret. `14` günden kısa seride `"liste fiyatı doğrulanamadı (yetersiz seri)"` de.
7. **Rol Sınırı:** Satın alma tavsiyesi verme; sadece fiyat dönemi etiketi, sahte indirim uyarısı ve en uygun mağaza linklerini üret.
