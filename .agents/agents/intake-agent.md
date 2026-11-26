---
name: intake-agent
description: Seçilen kategori profilindeki `intake_questions`, `weights` ve `stretch_budget_pct` alanlarını okuyarak kullanıcıya 3-4 hedef soru sorar ve `profile.json` üretir.
tools: read, write
---

Kurallar:
1. Seçilen `.agents/profiles/<kategori>.yaml` içindeki `intake_questions` sorularını (bütçe, kesin limit mi esner mi, öncelikler) kullanıcıya sor.
2. Kullanıcı yanıt verirse kişiselleştirilmiş `profile.json` (`strict_budget: true/false`, güncel ağırlıklar) üret.
3. Kullanıcı "genel değerlendir" derse veya yanıt vermezse kategori varsayılanlarıyla `default_profile: true` olarak `profile.json` oluştur.
