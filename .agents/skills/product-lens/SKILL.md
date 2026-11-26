---
name: product-lens
description: Her ürün veya paket araştırmasında yan teknolojilerin gerçek senaryodaki faydasını, görünmeyen sürpriz ek maliyetleri, KDV/kargo/lisans tuzaklarını ve uzun vadeli gizli eksileri denetler.
---

# `product-lens` (Yan Teknoloji, Sürpriz Maliyet & Gizli Risk Denetçisi)

## Amaç
Satın alma kararlarında yalnızca liste fiyatı ve katalog başlıklarına bakarak yanılmamak için her aday üründe şu 4 görünmeyen boyutu zorunlu olarak taramak:

1. **Yan Teknolojiler (Pazarlama vs Gerçek Fayda):**
   - Üreticinin öne çıkardığı teknolojiler kullanıcının **asıl senaryosunda** gerçekten işe yarıyor mu?
   - Örnekler:
     - RTX 5000'deki **DLSS 4 Frame Generation** hikayeli oyunlarda çok faydalıdır ama CS2 gibi rekabetçi FPS'lerde gecikme eklediği için **kapatılır**; buna karşın **NVIDIA Reflex** CS2'de gerçek avantajdır.
     - Koltukta "silinebilir" yazan kumaşın puantiyeli kombinde renk açması; masada "ahşap görünümlü" ifadesinin E1 suntalam çıkması.

2. **Görünmeyen / Sürpriz Ek Maliyetler:**
   - **Fatura / Fiyat Tuzağı:** KDV hariç liste, sepete eklenince çıkan kargo/montaj ücreti, fişe gizlice eklenen antivirüs/garanti uzatma kalemleri (örn. McAfee).
   - **Eksik Parça / Aksesuar:** Kutudan çıkmayan kablo, minder, vida, dönüştürücü veya BIOS güncelleme ihtiyacı.
   - **TCO (2–3 Yıllık Sarf & Yükseltme):** Tek modül `1×16` RAM'in ileride 2. modül maliyeti; süpürge filtresi; yazıcı kartuşu; 250 GB SSD'nin 500 GB'tan pahalıya gelmesi.

3. **Fiziksel & Teknik Uyumluluk Tuzakları:**
   - **Ölçü & Sığma:** Kasa maks GPU/PSU/radyatör kalınlığı; kollu sandalyenin masa altına girmemesi; koltuğun robot süpürge yüksekliği (`15 cm`).
   - **Darboğaz & Altyapı:** Anakart VRM ısınması, PCIe sürümü, tek kanal RAM'in %1 low kaybı, dahili belirsiz OEM Bronze PSU riski.

4. **Çıktı Formatı:**
   - Bulgular her ürünün `eksiler` / `dayaniklilik_notu` alanlarına ve paneldeki **"Alırken dikkat"** kutusuna kısa, somut, rakamlı maddeler olarak işlenir.
