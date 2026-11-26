---
name: weighted-scorecard
description: >-
  Eldeki doğrulanmış JSON verilerini, kategori profilini ve kullanıcı profilini okuyarak ağırlıklı puanlama (100 üzerinden), kesin bütçe limiti filtresi, 2-3 yıllık Toplam Sahip Olma Maliyeti (TCO) + gizli ek masraf + peşin taksit avantajı değerlendirmesi, uyumluluk etiketi ve duyarlılık analizi üretir (scoring-agent). Yeni veri aramaz.
---

# Weighted Scorecard (`scoring-agent` — Puanlama, TCO, Taksit ve Duyarlılık Analisti)

> **Katı Sınır Kuralı:** `weighted-scorecard` **kesinlikle internette yeni veri aramaz**. Yalnızca mevcut JSON dosyaları ve `.agents/profiles/<kategori>.yaml` ile hesaplama yapar.

## Kurallar

1. **Gerçek Maliyet & Fiyat Puanı (`fiyat_gozlemleri.jsonl` / `prices.json` + `MIN_SERI_GUN = 14`):**
   - Fiyat puanı verilirken yalnızca etiket fiyatına değil;
     - **Gizli Ek Masraflara** (`hidden_extra_cost_try` — kutudan çıkmayan zorunlu başlık/keçe/pil vb.),
     - **Kutu İçi Artı Değere (`box_value_bonus`):** Rakiplerin ekstra parayla sattığı aksesuarları (ör. ayaklı şarj standı/dock, evcil hayvan tüy başlığı, esnek dirsek, ekstra ana başlık, yedek filtre/batarya) kutudan **ücretsiz** çıkaran ürünlere kutu içeriği ve fiyat/TCO puanında **ekstra artı puan** verilir; aynı donanım için ekstra aksesuar satın almayı gerektiren rakibin eşdeğer maliyeti yükseltilir,
     - **2–3 Yıllık Sarf Maliyetine** (`tco_2_3_years_try` — ör. yıllık filtre, yedek kılıf),
     - **Yetkili/Resmi Satıcı Farkına** (50–100 TL farkla resmi satıcı güvenli mi?),
     - **Vade Farksız Taksit Avantajına** (peşin fiyatına 6-9 taksit vs vade farkı)
     birlikte bakılır. Gizli masrafı yüksek olan ürünün `fiyat` puanı düşürülür.
   - Tarihsel fiyat bonusu/cezası **yalnızca `>= 14` günlük (`MIN_SERI_GUN = 14`) doğrulanmış seride** uygulanır: 12 aylık en düşük `%20` (`"düşük"`) -> `+bonus`, `"normal"` -> `nötr`, en yüksek `%20` (`"yüksek"`) -> `-ceza`, sahte indirim -> uyarı. `< 14` günde tarihsel fiyat bonusu/cezası uygulanmaz (`nötr`).
2. **Dinamik Ağırlık Dağıtımı & Zorunlu `puanlama_notu` (AGENTS.md Kural 1):**
   - `default_profile: true` ise profildeki varsayılan `weights` kullanılır.
   - Kullanıcı belirli bir kriter için *"önemsiz / gerek yok"* (ör. orijinal marka, tasarım) veya *"en önemli önceliğim bu"* dediyse (`default_profile: false`), o oturum için `weights` ağırlıklarını dinamik olarak yeniden dağıt: düşürülen kriterin puanını F/P veya kullanıcının öne çıkardığı kritere aktar.
   - Yeniden dağıtılan ağırlıkların toplamı **mutlaka `100`** kalmalıdır (`puan_kirilimi` içindeki `maks` değerlerinin toplamı `= 100` ve `sum(puan) == puan`).
   - Her dinamik ağırlık ayarlamasında yapılan değişikliği ve gerekçesini `scores.json` ve `*_urunler.json` kökündeki **`puanlama_notu`** alanına açıkça yaz (panelde şeffaf biçimde gösterilir).
3. **Kesin Bütçe Limiti (`strict_budget`) ve `Stretch` Kuralı:**
   - `strict_budget: true` ise ana kazanan kesinlikle `<= budget_max_try` içinden seçilir; `%15-20` bütçe üstü sıçrama yaratan ürün ise `stretch_recommendation` olarak ayrıca sunulur.
4. **Aynı Tabloda Sadece Aynı Kategori:** Farklı kategoriler asla karıştırılmaz.
5. **Uyumluluk Etiketi & `"Veri Yok"` Yönetimi:**
   - Puandan bağımsız **`"uyumlu"` / `"uyumsuz"` / `"belirsiz"`** etiketi üret.
   - `"veri yok"` olan kriterde uydurma puan verme; nötr (`%50`) bırak.
   - Her ürün için profil ağırlıklarına uygun `puan_kirilimi` (`kriter, puan, maks, renk, neden`) dizisini doldur.
