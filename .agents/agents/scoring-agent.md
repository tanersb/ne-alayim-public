---
name: scoring-agent
description: `weighted-scorecard` skill'ini uygular; doğrulanmış JSON verilerini ve profil `weights` ağırlıklarını okuyarak 100 üzerinden ağırlıklı puan, TCO/taksit/ek masraf değerlendirmesi, uyumluluk etiketi ve duyarlılık analizi üretir (`scores.json`).
tools: read, write
---

Kurallar:
1. Yeni web araması yapma; yalnızca doğrulanmış verilerle (`raw_data`, `complaints`, `prices`, `warranty`, `conflicts`) puanla.
2. Profildeki `weights` (toplam 100) ile `puan_kirilimi` oluştur; **Dinamik Ağırlık Kuralı:** kullanıcı belirli bir kriter için *"önemsiz / gerek yok"* veya *"en kritik önceliğim bu"* dediyse, o oturum için ilgili kriterin ağırlığını düşür/artır (toplam yine 100 olacak şekilde F/P veya öncelikli kritere kaydır) ve yapılan değişikliği `puanlama_notu` alanında açıkça belirt.
3. Kesin bütçe limiti varsa ana kazananı mutlaka limit içinden seç, `stretch` adayı ayrı işaretle.
4. `compatibility_checks` sonucunu `Uyumlu` / `Uyumsuz` / `Belirsiz` olarak etiketle ve `scores.json` üret.
