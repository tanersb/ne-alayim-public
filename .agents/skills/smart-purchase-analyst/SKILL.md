---
name: smart-purchase-analyst
description: >-
  Ürün karşılaştırma, "hangisini almalıyım", "fiyat/performans (F/P) kararı", "en uygun nerede / linklerini bul" ve satın alma analizi taleplerinde ana orkestratör (orchestrator) olarak çalışır. Kullanıcı ürün attığında önce kategoriye özel soruları (bütçe, kesin limit mi esner mi, öncelikler) sorar; cevap gelirse ona göre, gelmezse genel profille değerlendirir ve bütçe üstü seviye atlatan ekstra önerileri de sunar.
---

# Smart Purchase Analyst (`orchestrator` — Satın Alma Orkestratörü)

> **Temel Kural:** Bir skill bir ajandır; ajanlar birbirinin işini yapmaz. Her ürün kendi kategori cetveliyle (`.agents/profiles/<kategori>.yaml`) ölçülür.

## Orkestrasyon Akışı

```text
Kullanıcı (Ürün veya Kategori Atar)
   ↓
smart-purchase-analyst (orchestrator)
   ↓
category-router ──┬─ profil var ──► .agents/profiles/<kategori>.yaml (routing.json)
                  └─ profil yok ──► _generic.yaml + category-builder ──► _draft/<kategori>.yaml ──► (Onay)
   ↓
need-profile-intake (intake-agent)
   ├─ Kategori profilindeki (intake_questions) ürüne özel 3-4 soruyu sorar:
   │    1. Bütçe nedir? Kesin limit mi (ör. 10.000 TL), yoksa %15-20 üstüne (12.000 TL) çok daha iyisi varsa önerilsin mi?
   │    2. En önemli öncelik nedir?
   │    3. Ürüne özel sorular ("şu olsun mu, bu olsun mu?")
   ├─ Kullanıcı cevap verirse ──► Kişiselleştirilmiş profile.json (strict_budget: true/false)
   └─ Kullanıcı cevap vermezse ("genel bak") ──► Varsayılan genel profile.json (default_profile: true)
   ↓
┌──────────────────┬──────────────────┬──────────────────┬────────────┬────────────────┬───────────────────────┬──────────────────────────┬───────────────────────┐
│ web-researcher   │ complaint-miner  │ price-checker-tr │ lens-agent │ campaign-agent │ abroad-price-analyzer │ warranty-service-checker │ price-history-tracker │ ← Paralel
│ (+Ekstra Öneri)  │ (complaints.json)│ (prices/gozlem)  │(ek_riskler)│(kampanyalar)   │ (abroad_applicable?)  │ (warranty.json)          │ (fiyat_gozlemleri)    │
└────────┬─────────┴────────┬─────────┴────────┬─────────┴─────┬──────┴───────┬────────┴───────────┬───────────┴────────────┬─────────────┴───────────┬───────────┘
         └──────────────────┴──────────────────┴───────────────┴──────────────┴─────────────────────┴────────────────────────┴─────────────────────────┘
                                                       ↓
                                source-verifier (verifier-agent) ──► conflicts.json
                                                       ↓
                                weighted-scorecard (scoring-agent) ──► scores.json + *_urunler.json (puan_kirilimi + puanlama_notu)
                                                       ↓
                                evidence-guard (guard-agent) ──► audit.json (urun_dogrula.py + preflight_check, maks. 2 tur)
                                                       ↓
                                report-formatter (report-agent) ──► panel_builder.py (+ --paylasilabilir) + impeccable + Sohbet Özeti
```

## Orkestratör Kuralları

1. **Ürüne Göre Değişen Sorular (`intake_questions`):**
   - Kullanıcı bir ürün attığında önce ürünün kategorisini belirle (`category-router`) ve o kategorinin `.yaml` profilindeki soruları (`need-profile-intake`) sor.
   - Kullanıcı cevap verirse ağırlıkları ve bütçe limitini ona göre kur (`puanlama_notu` ile kaydet); kullanıcı cevap vermezse veya *"direkt genel değerlendir"* derse bekletmeden kategori varsayılanlarıyla genel değerlendirme yap.
2. **Ekstra Öneri ve Bütçe Esnekliği Kuralı (`10.000 TL vs 12.000 TL`):**
   - Kullanıcının attığı ürünlerin dışında, aynı bütçede veya bütçenin `%15–20` üstünde (ör. bütçe `10.000 TL` iken `12.000 TL`'ye) **çok daha performanslı / sorunsuz / üst sınıf** bir ürün varsa bunu önermekten asla çekinme!
   - Ancak kullanıcı **"Limitim kesin 10.000 TL"** dediyse (`strict_budget: true`), ana kararda `10.000 TL` limitine sadık kal; `12.000 TL`'lik ürünü yalnızca **"Bütçe Esnerse Seviye Atlatan Ekstra Öneri"** başlığı altında ayrıca göster.
3. **Aynı Kategori & `abroad_applicable` Kuralı:**
   - Farklı kategorideki ürünleri asla aynı puan tablosunda kıyaslama.
   - Seçilen profilde `abroad_applicable: false` tanımlıysa (ör. hacimli mobilya, ev eşyası, hazır masaüstü kasa) `abroad-agent` atlanır.
   - `product-lens` (`lens-agent`) ve `campaign-checker` (`campaign-agent`) paralel zenginleştirme aşamasında çalıştırılır.
4. **`deep-code-debugger` Hariç Tutma:** Ürün ve satın alma akışına `deep-code-debugger` asla dahil edilmez.
5. **v2 Veri Sözleşmesi, Çift HTML Çıktı & `browser` Canlı Doğrulama Zorunluluğu:**
   - Kalıcı veriler v2 şemasına göre `*_urunler.json` (`python .agents/tools/urun_dogrula.py <dosya.json>` ile `hata=0`), `fiyat_gozlemleri.jsonl` (`python .agents/tools/fiyat_gozlem.py`), `panel_config.json` ve `data/kampanyalar.json` olarak tutulur; ara ajan çıktıları (`complaints.json`, `warranty.json`, `conflicts.json`, `scores.json`, `audit.json`) atlanmaz.
   - Seçilen ilk 3 ürün için `browser` alt ajanı (veya bot korumasında `api-anything` / `live_akakce_check.py`) ile doğrudan ürün sayfası URL'si, kargo durumu, satıcı puanı ve banka taksit tablosu canlı olarak doğrulanır.
   - Çıktı olarak `panel_builder.py <klasör>` + `--paylasilabilir` ile çift HTML (`*_paneli.html` ve `*_paylasilabilir.html`) üretilir, `.agents/skills/impeccable/scripts/impeccable.cmd detect --json <dosya>` ve `node --check` ile doğrulanır, tarayıcıda açılır ve sohbet içinde net karar özeti (Kural 11) sunulur; `<agent-embed>` / `generative_ui` yalnızca kullanıcı açıkça isterse üretilir.
6. **Yerel Araştırma Zinciri & Salt-Okuma `agent-reach`:** Paralel araştırma aşamasında `complaint-miner`, `web-researcher` (ve `category-builder`) önce yerel araçları kullanır: forum/makale için `automation/scripts/page_reader.py` (`fetch_clean_markdown`), YouTube uzun kullanım/kutu açılımı altyazısı için `automation/scripts/youtube_reader.py` (`fetch_youtube_transcript`), ücretsiz arama yedeği için `automation/scripts/web_search.py` (`search_with_free_fallback`); ardından gerekirse kuruluysa salt-okuma `agent-reach` katmanı kullanılır.
