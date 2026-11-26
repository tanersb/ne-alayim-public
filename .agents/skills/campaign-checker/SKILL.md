---
name: campaign-checker
description: Marka ve satıcı sayfalarındaki kademeli sepet indirimlerini, havale/EFT indirimlerini ve peşin taksit kampanyalarını tarar; data/kampanyalar.json dosyasını günceller ve bitiş tarihlerini doğrular.
---

# `campaign-checker` (Kampanya & Toplu Sepet Kontrol Ajanı)

## Amaç
Tekil ürün fiyatına ek olarak marka veya satıcının sunduğu **kademeli sepet indirimlerini** (`65K+ 7K`, `120K+ 15K` vb.), **havale ek indirimini** ve **peşin taksit** avantajlarını yakalayıp `data/kampanyalar.json` içine işlemek; böylece birden fazla kategoriden (ör. koltuk + masa veya 5 PC parçası) alışveriş yaparken toplu alım tasarrufunu otomatik hesaplamak.

## Ne Zaman Çalışır?
1. Yeni bir marka/satıcıdan ürün araştırılırken (`price-checker-tr` ile paralel).
2. Kullanıcı bir kampanya ekran görüntüsü veya linki paylaştığında.
3. Mevcut `data/kampanyalar.json` içindeki `bitis_tarihi` dolduğunda veya dolmaya 5 gün kaldığında.

## Adımlar
1. **Mevcut Durumu Doğrula:**
   ```bash
   python .agents/tools/sepet_kampanya.py dogrula
   ```
   Süresi dolmuş veya bitmek üzere olan markaları listele.
2. **Kampanya Tarama (Resmi Site / Satıcı Sayfası):**
   - Marka veya satıcının ürün/kampanya sayfasında şu 4 bilgiyi ara (bulunamayanı tahmin etme, `null` bırak):
     - Kademeli sepet eşikleri (`min_tutar_try`, `max_tutar_try`, `indirim_try` / `indirim_pct`)
     - Havale / EFT ek indirimi (`havale_indirim_pct`) ve sepet indirimiyle birleşip birleşmediği (`havale_sepetle_birlesir`)
     - Peşin fiyatına maksimum taksit (`pesin_taksit`)
     - Geçerlilik bitiş tarihi (`bitis_tarihi`, `YYYY-MM-DD`) ve `kaynak_url` + `kanit_turu` (`browser | api | katalog | kullanici_foto`)
3. **Kaydet & Doğrula:**
   - `.agents/schema/kampanya.schema.json` formatında `data/kampanyalar.json` dosyasını güncelle.
   - Tekrar `python .agents/tools/sepet_kampanya.py dogrula` çalıştırıp `hata=0` al.
4. **Toplu Sepet Senaryosu Hesapla:**
   - Kullanıcının birden fazla kategoriden seçtiği veya almayı düşündüğü ürünler aynı marka/satıcıda toplanabiliyorsa:
     ```bash
     python .agents/tools/sepet_kampanya.py paket [--havale] <urun_id_1> <urun_id_2> ...
     ```
   - Tekli alım vs toplu sepet net fiyatını ve **bir sonraki kademeye kalan tutarı** raporla.
