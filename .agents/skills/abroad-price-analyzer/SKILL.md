---
name: abroad-price-analyzer
description: >-
  İncelenen her ürün için yurt dışı fiyatlarını Vizesiz (Gürcistan/Batum, Sırbistan/Belgrad vb.) ve Vizeli (Almanya/AB, ABD vb.) ülke ayrımıyla araştırır (abroad-agent). Tax-Free net iadesini, 430 Euro yolcu beraberi muafiyet sınırını (AB %30 / Diğer %60 + ÖTV IV %20), lityum pil ve garanti risklerini hesaplayarak risk/avantaj/dezavantaj analiziyle abroad_prices.json üretir.
---

# Abroad Price Analyzer (`abroad-agent` — Yurt Dışı Fiyat, Vizesiz/Vizeli Ülke ve Gümrük Risk Analisti)

## Görev

`price-agent` ile paralel çalışarak incelenen her ürünün yurt dışından getirilmesi halinde gerçek Türkiye giriş maliyetini, **Vizesiz vs Vizeli** ülke ayrımıyla hesaplamak; **Risk, Avantaj ve Dezavantaj** kırılımını şeffaf biçimde `abroad_prices.json` dosyasına yazmak.

## Zorunlu Analiz Kuralları

1. **Vizesiz vs Vizeli Ülke Ayrımı (Zorunlu İki Grup):**
   - **Vizesiz Ülkeler:** En az 1–2 güncel örnek (ör. Gürcistan/Batum `GEL`, Sırbistan/Belgrad `RSD` vb. yetkili elektronik mağazalar).
   - **Vizeli Ülkeler:** En az 1–2 güncel örnek (ör. Almanya `Amazon.de` / `MediaMarkt.de` / `Idealo.de` `EUR` vb.).
   - Fiyat bulunamazsa uydurma; `value: null, note: "veri yok"` yaz.

2. **Tax-Free & Gümrük Hesaplama Kuralı (4458 Sayılı Gümrük Kanunu):**
   - Güncel döviz kurunu (`EUR`, `GEL`, `RSD`, `USD`) canlı doğrula.
   - **Net Tax-Free İadesi:** Aracı kurum komisyonu düşüldükten sonraki gerçek net iade oranını kullan (genellikle AB/Gürcistan/Sırbistan için `%10–14` aralığı; tam KDV oranı olan `%18–19`'u doğrudan düşme).
   - **430 € Yolcu Beraberi Muafiyet Sınırı (18 yaş üstü):**
     - Tax-Free sonrası tutar `<= 430 €` ise gümrük vergisi **0 TL** (ticari olmayan şahsi kullanım, 1 adet).
     - `430 € – 1.500 €` arasındaysa `430 €` düşülür; kalan tutar üzerinden **AB'den direkt gelişte `%30`**, **AB dışı (Gürcistan, Sırbistan vb.) gelişte `%60`** maktu vergi hesaplanır. Ürün **ÖTV (IV) sayılı listede** (elektrikli süpürge, küçük ev aleti, elektronik vb.) ise **ilave `%20`** eklenir.
     - `> 1.500 €` ise maktu vergi uygulanmaz; ticari ithalat rejimine girer.
   - **Cep Telefonu İstisnası:** Telefonlar 430 € muafiyetine girmez; 3 yılda 1 adet ve IMEI kayıt harcı gerektirir.

3. **Zorunlu Risk / Avantaj / Dezavantaj Kırılımı (Her Ürün İçin):**
   - **Avantajlar:** Net fiyat farkı (varsa), özel/global model veya aksesuar farkı.
   - **Dezavantajlar:** Peşin ödeme (taksit yokluğu), fiziksel taşıma/kutu hacmi, priz/voltaj adaptörü ihtiyacı (ABD/İngiltere ise).
   - **Riskler:** Türkiye'de **resmi garanti geçersizliği** riski, havayolu lityum-iyon pil kuralı (`<100 Wh` kabin bagajı şartı, `>160 Wh` yasak), 430 € üzeri Kırmızı Hat beyanı / ticari şüphe riski, kur/kart komisyonu.

4. **Canlı Yurt Dışı Fiyat & Stok Doğrulama (`api-anything` Entegrasyonu):**
   - `Idealo.de`, `Amazon.de`, `MediaMarkt.de` (Vizeli/AB) ve `Alta.ge`, `Zoommer.ge`, `PCShop.ge`, `Tehnomanija.rs` (Vizesiz) gibi sitelerde Google önbelleği yerine mümkünse `api-anything` (`find_sites` / `call_operation` / `learn_site` veya `npx -y api-anything`) ile anlık yerel fiyat ve stok durumunu (`in_stock`) çek.
   - `api-anything` ile sonuç alınamazsa `search_web` ile doğrula; bulunamazsa `"veri yok"` yaz.
   - Her ülke kaydına `"in_stock"` (`true`/`false`) ve `"fetch_method"` (`"api-anything"` veya `"search_web"`) alanlarını ekle.

## Çıktı: `abroad_prices.json`

```json
[
  {
    "agent": "abroad-agent",
    "product": "Dyson V12 Detect Slim Absolute",
    "tr_best_price_try": 27400,
    "visa_free_countries": [
      {
        "country": "Gürcistan (Batum)",
        "retailer": "Alta.ge / Zoommer.ge",
        "local_price": 1999,
        "currency": "GEL",
        "in_stock": true,
        "fetch_method": "api-anything",
        "tax_free_net_pct": 11,
        "net_try": 34621,
        "customs_duty_try": 8622,
        "total_landed_try": 43243,
        "diff_vs_tr_try": -15843,
        "verdict": "Zararlı (TR daha ucuz)"
      }
    ],
    "visa_required_countries": [
      {
        "country": "Almanya (AB)",
        "retailer": "MediaMarkt.de / Idealo.de",
        "local_price": 379,
        "currency": "EUR",
        "in_stock": true,
        "fetch_method": "api-anything",
        "tax_free_net_pct": 11,
        "net_try": 18704,
        "customs_duty_try": 0,
        "total_landed_try": 18704,
        "diff_vs_tr_try": 8696,
        "verdict": "Avantajlı (430 € altı, sadece zaten seyahat varsa)"
      }
    ],
    "advantages": ["AB kampanyasında 430 € altında kalırsa ~8.696 TL fiyat avantajı"],
    "disadvantages": ["Taksit imkanı yok (tek çekim)", "Kutu/boru uçakta yer kaplar"],
    "risks": ["Türkiye'de garanti kapsam dışı kalabilir", "Batarya (<100 Wh) kabin bagajında taşınmalı"],
    "checked_at": "2026-11-18"
  }
]
```
