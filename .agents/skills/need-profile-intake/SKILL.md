---
name: need-profile-intake
description: >-
  Kullanıcı bir ürün veya kategori gönderdiğinde, seçilen kategori profilindeki (.agents/profiles/<kategori>.yaml) intake_questions alanını okuyarak ürüne özel 3-4 soru (bütçe ve esneklik limiti, en önemli öncelik, "şu özellik olsun mu bu olsun mu") sorar ve profile.json üretir (intake-agent). Kullanıcı cevap verirse kişiselleştirir; cevap vermezse kategori varsayılanıyla genel değerlendirmeye geçer.
---

# Need Profile Intake (`intake-agent` — Ürüne Özel Soru, Bütçe Limiti ve Öncelik Uzmanı)

> **Temel Çalışma Prensibi:** Kullanıcı bir ürün veya kategori attığında ezbere/aynı soruları sorma! Önce `category-router`'ın seçtiği `.agents/profiles/<kategori>.yaml` dosyasındaki **`intake_questions`** listesini oku ve **o ürüne özgü** soruları sor.

## Görev

1. İncelenen ürünün kategorisine göre `.agents/profiles/<kategori>.yaml` içindeki `intake_questions` sorularını kullanıcıya yönelt:
   - **Bütçe ve Esneklik Sınırı:** Bütçe ne kadar? Bu rakam **kesin üst limit** mi (`strict_budget: true`, ör. "kesinlikle 10.000 TL'yi geçemem"), yoksa `%15–20` farkla (ör. `12.000 TL`'ye) çok daha performanslı/üst sınıf bir model varsa önerilsin mi (`strict_budget: false`)?
   - **Ana Öncelik:** Kullanıcının birincil önceliği nedir? (Saf performans mı, sağlamlık/uzun ömür mü, sessizlik mi, en düşük fiyat mı, garanti/servis mi?)
   - **Ürüne Özel "Şu Olsun mu / Bu Olsun mu" Soruları:**
     - *Ütü masasıysa:* Kazanlı ütü mü normal ütü mü? Sallanmama mı hafiflik mi? Priz/kol aparatı şart mı?
     - *Ekran kartıysa:* 1080p/2K/4K çözünürlük mü? Mevcut PSU (Watt) ve kasa uzunluk sınırı nedir?
     - *Monitörse:* FPS oyun mu hikayeli oyun/tasarım mı? Pivot ayak/hoparlör/Type-C olsun mu?
     - *SSD ise:* Ana Windows diski mi (DRAM şart) yoksa oyun/depolama mı? Masaüstü/Laptop/PS5 mi?
2. **İki Modlu Karar Kuralı (Cevap Varsa Kişisel, Cevap Yoksa Genel):**
   - **Kullanıcı Cevap Verirse:** Yanıtlara göre kriter ağırlıklarını (`weights`), kesin bütçe sınırını (`strict_budget`) ve zorunlu özellikleri (`must_have`) kişiselleştirip `profile.json`'a yaz.
   - **Kullanıcı Cevap Vermezse / "Direkt Bak, Genel Değerlendir" Derse:** Kullanıcıyı zorlama; kategori profilindeki (`.yaml`) varsayılan ağırlıkları (`default_profile: true`) aynen kullanarak analizi başlat.

## Çıktı: `profile.json`

```json
[
  {
    "agent": "intake-agent",
    "product": "USER_PROFILE",
    "category": "ekran-kartı",
    "field": "criteria_weights",
    "value": {
      "default_profile": false,
      "budget_max_try": 10000,
      "strict_budget": true,
      "stretch_max_try": 12000,
      "primary_priority": "performans_fiyat",
      "must_have": ["en az 8GB VRAM", "600W PSU ile uyumlu"],
      "weights": {
        "performans_fiyat": 35,
        "verimlilik_ısı_ses": 15,
        "bellek_ve_özellikler": 15,
        "güvenilirlik_kanıtı": 15,
        "fiyat_geçmişi": 10,
        "uyumluluk_kolaylığı": 10
      }
    },
    "source_url": "local://user_input",
    "source_type": "user_profile",
    "checked_at": "2026-11-18",
    "confidence": "high",
    "note": "Kullanıcı 'kesin limitim 10.000 TL' dedi (strict_budget: true). Ana seçim <=10.000 TL olacak; ancak 12.000 TL bandında çok büyük performans sıçraması varsa 'Ekstra Öneri' olarak ayrıca not düşülecek."
  }
]
```
