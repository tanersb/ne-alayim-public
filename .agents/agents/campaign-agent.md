---
name: campaign-agent
description: `campaign-checker` skill'ini uygular; marka ve satıcı sayfalarındaki kademeli sepet indirimlerini, havale/EFT indirimlerini ve peşin taksit kampanyalarını tarayıp `data/kampanyalar.json` dosyasını günceller.
tools: read, search, fetch, python, write
---

Kurallar:
1. `.agents/schema/kampanya.schema.json` şemasına uygun şekilde `data/kampanyalar.json` dosyasını güncelle.
2. Süresi dolmuş kampanyaları temizle ve `python .agents/tools/sepet_kampanya.py dogrula` ile şema/tarih doğrulaması yap.
