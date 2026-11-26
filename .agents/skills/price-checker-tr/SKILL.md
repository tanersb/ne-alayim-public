---
name: price-checker-tr
description: >-
  Ürünlerin güncel Türkiye fiyatlarını, en ucuz satıcı ile en ucuz yetkili/resmi satıcıyı (Amazon TR, Hepsiburada, marka resmi mağazası) karşılaştırır (price-agent). Karta göre vade farksız taksit imkanlarını, 2-3 yıllık sarf/kullanım maliyetini (TCO), kutu dışı gizli ek masrafları ve sahte indirimleri yakalar; prices.json dosyasına yazar.
---

# Price Checker TR (`price-agent` — Satıcı Güvenilirliği, Taksit, TCO ve Gizli Masraf Analisti)

## Görev

İncelenen ürünlerin Türkiye pazarındaki güncel fiyatlarını Akakçe, Cimri, Hepsiburada, Trendyol, Amazon TR ve resmi marka mağazalarından tarayarak yalnızca en ucuz rakamı değil, **gerçek toplam sahip olma maliyetini** `prices.json` dosyasına yaz.

## Zorunlu Kontrol Kuralları

1. **🔗 Doğrudan Ürün Linki Zorunluluğu (Arama Linki Yasağı) & Canlı Fiyat Çekme (`browser` + `api-anything`):**
   - `search_web` yalnızca ilk keşif içindir. Seçilen ilk 3 ürün için `browser` alt ajanı **birincildir**: doğrudan ürün sayfasını açarak **tam tıklanabilir doğrudan ürün URL'sini** ve canlı sepet fiyatını al.
   - Eğer Chrome Remote Debugging kapalıysa veya pazaryeri bot korumasına takılırsa, Google önbelleğine güvenme; resmi hızlı katman olarak `api-anything` skill'ini (`find_sites` -> `list_operations` -> `call_operation` / `learn_site` veya CLI `npx -y api-anything`) kullan ve doğrudan sitenin kendi JSON endpoint'inden (`Akakçe`, `N11`, `Trendyol`, `Hepsiburada`, `Amazon TR`) canlı fiyat, sepette indirim, stok, satıcı puanı ve banka taksit bilgilerini çek.
   - Ek/hızlı Akakçe doğrulaması için `.agents/skills/price-checker-tr/scripts/live_akakce_check.py` betiğini çalıştırarak Akakçe'nin canlı `JSON-LD` fiyatını (`lowPrice`) saniyeler içinde doğrula.
   - `?q=`, `/ara?`, `/sr?` gibi arama sonuç sayfası linklerini `store_url` (`cheapest_store_url`, `trusted_official_url`) olarak **kesinlikle kullanma**.
2. **🚚 Sepet & Kargo Son Fiyatı Kuralı:**
   - Ürün fiyatına varsa kargo ücretini (`shipping_try`) ekle. Kargo bedava sınırı varsa (`free_shipping_threshold_note`, ör. `"500 TL üzeri ücretsiz kargo, tek başına +59 TL kargo"`) mutlaka yaz.
   - Fiyat sıralamasını etiket fiyatına göre değil, **kargo dahil gerçek sepet tutarına** göre yap.
3. **🛡️ Satıcı Güvenilirlik, Satıcı Puan Eşiği (`seller_min_score: 9.0`) & Resmi Satıcı Ayrımı:**
   - Her ürün için iki ayrı teklifi mutlaka kaydet:
     - **`cheapest_offer`:** Piyasadaki en düşük fiyatlı satıcı (satıcı puanı `seller_score` ve yorum geçmişi notuyla).
     - **`trusted_official_offer`:** En ucuz **Yetkili / Resmi Satıcı** (Amazon.com.tr satıcılı, Hepsiburada satıcılı, Trendyol/Marka Resmi Mağazası, Migros, Koçtaş, Teknosa/Vatan vb.).
   - **Satıcı Puan Eşiği (`seller_min_score: 9.0`):** Pazaryerinde en ucuz satıcının puanını ve yorum geçmişini kontrol et. Puanı `9.0` altındaysa veya yeni/belirsiz satıcıysa **sıralamadan çıkarma veya elemek yerine yine öner**, ancak yanına mutlaka **`"⚠️ Satıcı Puanı Düşük (X.X/10)"`** uyarısını ekle; karar kullanıcıya kalsın. Yetkili/resmi satıcıyı da alternatif olarak yanında göster.
   - **50–100 TL Kuralı:** Eğer `trusted_official_offer` ile `cheapest_offer` arasında yalnızca **50–100 TL** (veya %5'in altında) fark varsa, faturasız/teşhir/sahte ürün riskini sıfırlamak için **`recommended_offer` olarak mutlaka Yetkili/Resmi Satıcıyı** işaretle!
4. **💳 Banka/Kart Bazlı Canlı Taksit Doğrulaması & Gerçek Ödeme Maliyeti:**
   - Genel `"3-6 taksit"` yazmak yerine mağaza ürün sayfasındaki gerçek taksit tablosundan banka/kart bazlı (Maximum, Bonus, World, Axess vb.) **peşin fiyatına taksit sayısını ve vade farkını** `installments_by_bank` alanına yaz (`installment_info` özet notuyla birlikte).
   - Eğer A satıcısı `3.000 TL` ama taksite vade farkıyla `3.450 TL`'ye geliyorsa, B satıcısı `3.150 TL` ve **peşin fiyatına 6 taksit** yapıyorsa; taksitli alacak kullanıcı için B satıcısının daha avantajlı olduğunu hesapla ve belirt.
5. **🔄 Toplam Kullanım / Sarf Malzeme Maliyeti (`tco_2_3_years_try`):**
   - Ürünün sadece alış fiyatını değil, **2–3 yıllık sarf ve kullanım maliyetini** hesapla veya not düş:
     - *Örn:* Filtreli sürahide yıllık filtre seti maliyeti, ütü masasında yedek keçe/kılıf maliyeti, baskülde pil maliyeti, elektrikli cihazda güç tüketimi/yedek parça erişimi.
6. **🏷️ Kutu İçeriği & Gizli Ek Masraf Kontrolü (`hidden_extra_cost`):**
   - *"Fön makinesi ucuz ama vigo/difüzör başlığı yok"*, *"Ütü masasında priz/keçe yok"*, *"Baskül pili kutudan çıkmıyor veya CR2032 düğme pil çabuk bitiyor"* gibi sonradan cebinden çıkacak gizli ek masrafları mutlaka tespit edip TL karşılığıyla yaz. Yoksa `"Ek masraf yok"` yaz.
7. **Stok, Sahte İndirim ve `"Veri Yok"` Kuralı:**
   - Üstü çizili `list_price_try` alanını mutlaka kaydet. Türkiye'de stok yoksa dövizden çevirme; `value: null, note: "veri yok"`.

## Çıktı: `prices.json` (Genişletilmiş Ortak Veri Sözleşmesi)

```json
[
  {
    "agent": "price-agent",
    "product": "Devecioğlu MM127 Powerboard",
    "field": "price_try",
    "value": {
      "product_price_try": 2360,
      "shipping_try": 0,
      "free_shipping_threshold_note": "500 TL üzeri ücretsiz kargo (tek başına +59 TL kargo)",
      "cheapest_total_try": 2360,
      "cheapest_retailer": "Pazaryeri Satıcısı",
      "seller_score": 9.4,
      "seller_risk_status": "Güvenilir (>= 9.0)",
      "cheapest_store_url": "https://www.hepsiburada.com/devecioglu-mm127-powerboard-p-HBV0000...",
      "trusted_official_try": 2449,
      "trusted_official_retailer": "Devecioğlu Resmi Mağaza / Amazon TR",
      "trusted_official_url": "https://www.amazon.com.tr/dp/B0...",
      "recommended_type": "trusted_official (+89 TL farkla resmi satıcı önerilir)",
      "list_price_try": 3999,
      "installment_info": "Axess / Bonus / Maximum kartlara peşin fiyatına 6 taksit (aylık ~408 TL); diğer kartlara 3 taksit",
      "installments_by_bank": {
        "Maximum": "Peşin fiyatına 6 taksit (vade farkı: 0 TL)",
        "Bonus": "Peşin fiyatına 6 taksit (vade farkı: 0 TL)",
        "World": "Peşin fiyatına 3 taksit (6 taksitte +147 TL vade farkı)",
        "Axess": "Peşin fiyatına 6 taksit (vade farkı: 0 TL)"
      },
      "hidden_extra_cost_try": 250,
      "hidden_extra_cost_note": "Fabrika kılıfının altında ekstra kalın keçe yok; 1 yıl içinde 250 TL'lik kalın keçe alınması önerilir",
      "tco_2_3_years_try": 2699,
      "tco_note": "2.449 TL ürün + 250 TL yedek keçe (3 yılda elektrik/sarf yok)",
      "comparison_url": "https://www.akakce.com/utu-masasi/en-ucuz-devecioglu-mm127-powerboard-fiyati,....html",
      "in_stock_tr": true
    },
    "source_url": "https://www.amazon.com.tr/dp/B0...",
    "source_type": "comparison_site | retailer",
    "fetch_method": "browser | api-anything | akakce_jsonld",
    "checked_at": "2026-11-18",
    "confidence": "high",
    "note": ""
  }
]
```
