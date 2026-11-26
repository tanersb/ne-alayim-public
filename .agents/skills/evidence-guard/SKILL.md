---
name: evidence-guard
description: >-
  scores.json ve tüm kaynak JSON dosyalarını kategori profiline göre denetler (guard-agent). required_specs eksiksizliğini, resmi/yetkili satıcı ayrımını, taksit ve gizli ek masraf (kutu içeriği) kontrolünü, "veri yok" dürüstlüğünü ve veri ömrünü denetler. Eksik/uydurma görürse itiraz edip akışı geri döndürür (audit.json).
---

# Evidence Guard (`guard-agent` — Kanıt, Kutu İçeriği ve Tutarlılık Denetçisi)

> **Bağımsızlık ve Veto Kuralı:** `evidence-guard`, rapor kullanıcıya sunulmadan önceki **son güvenlik kapısıdır**. Eksik veya kaynaksız veri görürse en fazla **2 tur** geri döndürür.

## Denetim Kontrol Listesi

1. **v2 Şema ve Görsel Ön Kontrolü (Zorunlu):**
   - `python .agents/tools/urun_dogrula.py <dosya.json>` çalıştırıldığında **`hata = 0`** olmalı (`fiyat_gozlemleri.jsonl` yanındaysa otomatik birlikte doğrulanır).
   - `panel_builder.py` ön kontrolünde (`preflight_check`) **`görselsiz = 0`**, **`fiyatsız = 0`**, **`url_eksik = 0`** doğrulanmalı.
2. **Zorunlu Kategori Özellikleri (`required_specs`) ve Kutu İçeriği:** Profildeki tüm özellikler ve **kutu dışı gizli ek masraf** kontrol edilmiş mi?
3. **Satıcı Güvenilirlik & Taksit Kontrolü:** `fiyat_gozlemleri.jsonl` (veya eski akışta `prices.json`) içinde **En Ucuz Satıcı** ile **En Ucuz Yetkili/Resmi Satıcı** ayrımı ve **karta göre vade farksız taksit** bilgisi var mı? (`seller_min_score: 9.0` altı satıcıda uyarı etiketi konmuş mu, 50–100 TL farkta resmi satıcı öne çıkarılmış mı?)
4. **2–3 Yıllık Sarf Maliyeti (TCO):** Ürünün yıllık filtre/keçe/pil/elektrik gibi ek kullanım maliyeti hesaplanmış veya `"Ek sarf masrafı yok"` diye netleştirilmiş mi?
5. **Aynı Kategori & `"Veri Yok"` Dürüstlüğü:** Farklı kategoriler aynı tabloda mı? Bulunamayan veriye uydurma yerine `{value: null, note: "veri yok ...", dogrulama: "tahmin-yok"}` yazılmış mı?
6. **Puanlama ve Dinamik Ağırlık Tutarlılığı:** Her üründe `puan_kirilimi` içindeki `maks` değerlerinin toplamı `100` ve `sum(puan) == puan` mı? Kullanıcı talebiyle ağırlıklar dinamik değiştirildiyse `puanlama_notu` alanında gerekçesi açıkça yazılmış mı?

## Veto (Red) Kuralları

Aşağıdaki ihlallerden herhangi biri tespit edilirse rapor **kesinlikle REDDEDİLİR** (`audit.json` içinde itiraz gerekçesiyle geri döndürülür):

- **v2 Doğrulama veya Görsel Hatası:** `urun_dogrula.py` hata döndürüyorsa, `preflight_check` içinde `görselsiz > 0` / `fiyatsız > 0` ise, `puan_kirilimi` toplamı `100`'e uymuyorsa veya dinamik ağırlık değişiminde `puanlama_notu` eksikse **REDDET**.
- **Arama Linki İhlali:** `*_urunler.json`, `fiyat_gozlemleri.jsonl` veya `prices.json` içinde doğrudan ürün URL'si yerine arama linki (`?q=`, `/ara?`, `/sr?`, `/search?`) varsa **REDDET**.
- **Kargo & Satıcı Puanı Eksikliği:** Kargo ücreti / ücretsiz kargo eşiği (`kargo` / `shipping_try`, `free_shipping_threshold_note`) ve satıcı puanı (`satici_puani` / `seller_score`) kontrol edilmemişse **REDDET**.
- **Doğrulanmamış Geçmiş Fiyat Tahmini (`MIN_SERI_GUN = 14`):** Fiyat gözlem serisi `14` günden kısa olduğu halde `"DÜŞÜK"` / `"NORMAL"` / `"YÜKSEK"` tahmini veya 90 günlük sahte indirim onayı yapılmışsa **REDDET**.
- **Atlanmış Veri Katmanı (v2 vs Eski Akış):** v2 dosyaları (`*_urunler.json`, `fiyat_gozlemleri.jsonl`, `panel_config.json`) mevcut ve geçerliyse eski `history.csv` / `prices.json` dosyalarının yokluğu gerekçesiyle **REDDETME**. Ancak hem v2 dosyaları hem de eski ara dosyalar (`raw_data.json`, `prices.json`, `complaints.json`, `warranty.json`, `conflicts.json`, `scores.json`, `audit.json`) atlanmışsa **REDDET**.
