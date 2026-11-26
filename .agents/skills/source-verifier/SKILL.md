---
name: source-verifier
description: >-
  research-agent çıktısındaki ölçü, fiyat ve özellik çelişkilerini bulur (verifier-agent). Seçilen kategori profilindeki (.agents/profiles/<kategori>.yaml) red_flags ve data_shelf_life_months kurallarını uygular; süresi geçmiş kaynakları "eski" olarak işaretler ve uyuşmazlıkları conflicts.json dosyasına yazar. Sadece doğrulama yapar, puan vermez.
---

# Source Verifier (`verifier-agent` — Kaynak, Çelişki ve Veri Ömrü Doğrulayıcı)

> **Bağımsızlık Kuralı:** `source-verifier` yalnızca `raw_data.json` ve ilgili kategori profilini (`.agents/profiles/<kategori>.yaml`) okur; `scoring-agent` çalışmadan **önce** devreye girer. Puanlama, sıralama veya tavsiye üretmez.

## Profilden Okuduğu Alanlar (`profiles/<kategori>.yaml`)

1. **`red_flags`:** Kategoriye özgü kırmızı bayrakları kontrol eder (ör. SSD'de *"üretici aynı model adıyla sonradan farklı NAND veya kontrolcü kullanmış"*, ütü masasında *"editör sitesi ölçüsü satıcı sayfasıyla uyuşmuyor"*, monitörde *"1ms MPRT pazarlama değerini gerçek GtG gibi sunuyor"*).
2. **`data_shelf_life_months`:** Bilginin geçerlilik ömrü (ör. ekran kartında `6 ay`, SSD/monitörde `9 ay`, ütü masasında `24 ay`). Kaynağın tarihi bu süreyi aşmışsa kaynağı **`"eski"` (`stale: true`)** olarak işaretler.

## Kurallar

1. **Kaynak Önceliği:** Üretici resmi sayfası / bağımsız laboratuvar testi / yetkili satıcı (`high`), karşılaştırma sitesinden (`medium`) ve editör/liste sitesinden (`low`) önceliklidir.
2. **Çelişki Kaydı:** Aynı ürünün aynı alanı için farklı kaynaklarda farklı değer varsa her iki değeri ve kaynağını `conflicts.json`'a yaz.
3. **Veri Ömrü (`data_shelf_life_months`) Kontrolü:** Hızlı değişen kategorilerde (ör. ekran kartı için 6 aydan eski sürücü/performans testi) kaynağı `"eski"` olarak işaretle ve `confidence` seviyesini düşür.
4. **Tek Kaynak ve Affiliate Filtresi:** Tek kaynaklı veriyi `low` olarak işaretle; affiliate linkli siteleri `medium` altında tut.
5. **Rol Sınırı:** Puan, sıralama veya tavsiye üretme.

## Çıktı: `conflicts.json`

```json
[
  {
    "agent": "verifier-agent",
    "product": "Gazzella Squad",
    "category": "ütü-masası",
    "field": "ölçü_cm",
    "value": "42x120",
    "source_url": "https://...",
    "source_type": "retailer",
    "checked_at": "2026-11-18",
    "confidence": "high",
    "stale": false,
    "red_flags_triggered": ["editör sitesi ölçüsü satıcı sayfasıyla uyuşmuyor"],
    "note": "ÇELİŞKİ: Editör sitesinde 110x35 yazıyor (low), resmi satıcıda 42x120 doğrulandı."
  }
]
```
