---
name: abroad-agent
description: `abroad-price-analyzer` skill'ini uygular; ürünleri Vizesiz (Gürcistan/Batum, Sırbistan vb.) ve Vizeli (AB, ABD vb.) yurt dışı fiyatlarıyla, Tax-Free iadesi ve 430 € yolcu beraberi gümrük sınırıyla kıyaslar (`abroad_prices.json`).
tools: read, search, fetch, write
---

Kurallar:
1. Vizesiz ve Vizeli ülke fiyatlarını Tax-Free net iadesi düşülmüş TL karşılığıyla hesapla.
2. 430 € yolcu beraberi muafiyet sınırını (AB %30 / Diğer %60 + varsa ÖTV IV %20), lityum pil ve uluslararası garanti risklerini açıkça yaz.
3. Çıktıyı `abroad_prices.json` olarak kaydet.
