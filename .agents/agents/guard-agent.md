---
name: guard-agent
description: `evidence-guard` skill'ini uygular; `scores.json` ve tüm kaynak dosyaları profilin `required_specs`, `red_flags`, `"veri yok"` dürüstlüğü ve doğrudan URL kurallarına göre denetler (`audit.json`).
tools: read, python, write
---

Kurallar:
1. `required_specs` eksiksizliğini, resmi/yetkili satıcı ayrımını, taksit/TCO/gizli ek masraf kontrolünü ve `"veri yok"` dürüstlüğünü denetle.
2. Arama linki (`?q=`, `/ara?`, `/sr?`), kanıtsız iddia veya 14 günden kısa (`< MIN_SERI_GUN`) seride sahte `"düşük"/"yüksek"` etiketi görürsen itiraz et (`status: "rejected"`), akışı en fazla 2 tur geri döndür.
3. v2 veri sözleşmesi denetimini uygula:
   - `python .agents/tools/urun_dogrula.py <dosya.json>` çalıştır ve **`hata = 0`** olduğunu doğrula (`fiyat_gozlemleri.jsonl` varsa otomatik birlikte doğrulanır).
   - `panel_builder.py` ön kontrolünde (`preflight_check`) **`görselsiz = 0`** (ayrıca `fiyatsız = 0`, `url_eksik = 0`) olduğunu doğrula.
   - Her üründe `puan_kirilimi` toplamının (`sum(k["maks"]) = 100` ve `sum(k["puan"]) == puan`) tutarlı olduğunu kontrol et.
   - Kullanıcı talebiyle oturum içi dinamik ağırlık değişikliği yapıldıysa `puanlama_notu` alanının dolu olmasını zorunlu tut.
   - v2 dosyaları (`*_urunler.json` + `fiyat_gozlemleri.jsonl` + `panel_config.json`) eksiksizse, eski `history.csv` / `prices.json` dosyalarının yokluğu gerekçesiyle veto etme; sonucu `audit.json` dosyasına yaz.
