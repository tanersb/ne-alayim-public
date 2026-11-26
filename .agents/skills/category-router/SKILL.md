---
name: category-router
description: >-
  orchestrator'ın hemen ardından (intake-agent'tan önce) çalışır; incelenecek ürünlerin kategorisini belirler ve .agents/profiles/ altından doğru kategori profilini (.yaml) seçerek routing.json üretir. Eşleşen profil yoksa _generic.yaml'ı geçici atar ve category-builder'ı tetikler.
---

# Category Router (`category-router` — Kategori ve Ölçüm Cetveli Yönlendiricisi)

> **Temel İlke:** "Ütü masası ile ekran kartını aynı cetvelle ölçersen biri haksız çıkar." `category-router`, her ürünün kendi kategori profiline (`.agents/profiles/<kategori>.yaml`) göre araştırılmasını ve puanlanmasını sağlar.

## Görev

`orchestrator` (`smart-purchase-analyst`) ürün listesini ilettiğinde (`need-profile-intake` aşamasından hemen önce) `.agents/profiles/` altındaki mevcut profilleri kontrol et ve her ürünü doğru kategori profiline bağlayarak `routing.json` dosyasını üret.

## Kurallar

1. **Belirsizlikte Tahmin Etme:** Kategoriyi ürün adı ve kullanıcı bağlamından çıkar. Emin değilsen tahmin etme; orkestratöre sor.
2. **Çoklu Kategori Ayrımı:** Tek istekte birden fazla kategori olabilir (ör. "ekran kartı ve güç kaynağı öner"). Her ürünü kendi profiliyle işle; karşılaştırmayı **yalnızca aynı kategorideki ürünler arasında** yap.
3. **Elma ile Armut Karşılaştırılmaz:** Farklı kategorideki ürünleri kesinlikle aynı puan tablosuna koyma.
4. **Eksik Profil Yönetimi:** `.agents/profiles/` altında eşleşen bir `.yaml` profili yoksa:
   - Geçici olarak `.agents/profiles/_generic.yaml` profilini ata,
   - Yeni kategori profili taslağı oluşturması için `category-builder` skill'ini tetikle.
5. **Profil Sürüm Kaydı:** Seçilen profilin `version` numarasını `routing.json` içine yaz ki hangi raporun hangi cetvel sürümüyle puanlandığı bilinsin.

## Çıktı: `routing.json`

```json
[
  {
    "agent": "category-router",
    "product": "Sapphire Pulse RX 7800 XT",
    "field": "category_routing",
    "value": {
      "category": "ekran-kartı",
      "profile_path": ".agents/profiles/ekran-kartı.yaml",
      "profile_version": 1,
      "builder_triggered": false
    },
    "source_url": "local://.agents/profiles/ekran-kartı.yaml",
    "source_type": "profile_routing",
    "checked_at": "2026-11-18",
    "confidence": "high",
    "note": "Ekran kartı profili (sürüm 1) eşleşti."
  }
]
```

