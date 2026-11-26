---
name: category-builder
description: >-
  .agents/profiles/ altında henüz profili bulunmayan yeni bir ürün kategorisi için bağımsız test siteleri ve forumlardan araştırma yaparak .agents/profiles/_draft/<kategori>.yaml altında yeni kategori profili taslağı üretir. Kullanıcı onayı olmadan kalıcı profile dönüştürmez.
---

# Category Builder (`category-builder` — Yeni Kategori Profili Tasarımcısı)

> **Dürüst Sınır ve Onay Kuralı:** `category-builder` ürettiği profili doğrudan aktif `.agents/profiles/` klasörüne **yazmaz**. Önce `.agents/profiles/_draft/<kategori>.yaml` altına taslak olarak kaydeder; kullanıcı onayladıktan sonra kalıcı profile taşınır.

## Görev

`category-router` tarafından bilinen bir profille eşleştirilemeyen ürün kategorileri için:
- Alıcıların en çok dikkat ettiği teknik kriterleri (`required_specs`),
- Ağırlıkları (`weights` — toplamı 100),
- Gerçek şikayet sınıflarını (`complaint_taxonomy`),
- Kaynak önceliğini (`source_priority`),
- Fiyat oynaklığına göre günlük kayıt sıklığını (`price_history`),
- Veri tazelik ömrünü (`data_shelf_life_months`),
- Fiziksel/teknik uyumluluk kontrollerini (`compatibility_checks`),
- Kategoriye özgü kırmızı bayrakları (`red_flags`)
içeren yeni bir YAML profil taslağı üret.

## Kurallar

1. **Gerçek Kanıta Dayalı Kriterler (`required_specs` & `agent-reach`):** Kategorideki alıcıların en çok neye dikkat ettiğini ve kritik teknik kriterleri (`required_specs`) bağımsız test sitelerinden ve forumlardan (Techolay, Technopat, DonanımHaber, Reddit vb.) çıkar. Yeni kategori profili (`.agents/profiles/_draft/<kategori>.yaml`) oluştururken `agent-reach` kullanarak YouTube inceleme videolarının transkript/yorumlarını ve Reddit tartışmalarını tara; kullanıcıların gerçekte en çok kıyasladığı ve karar verici bulduğu teknik kriterleri kanıta dayalı olarak çıkar.
2. **Gerçek Şikayet Taksonomisi (`complaint_taxonomy` & `agent-reach`):** Şikayet sınıflarını (`ürün`, `kargo`, `satıcı`, `servis`) gerçek şikayet örneklerinden türet; uydurma. `agent-reach` üzerinden YouTube inceleme transkript/yorumlarını ve Reddit tartışmalarını inceleyerek gerçek kullanıcı şikayet sınıflarını (`complaint_taxonomy`) ve kronik sorunları doğrudan kullanıcı deneyimlerinden çıkar.
3. **100 Puanlık Ağırlık ve Gerekçe:** `weights` altındaki değerlerin toplamı tam `100` olsun ve her ağırlığın yanına/altına gerekçesini bir cümleyle yorum (`# ...`) olarak yaz.
4. **Taslak İzolasyonu (`_draft/`):** Taslağı `.agents/profiles/_draft/<kategori>.yaml` dosyasına yaz. Kullanıcıdan açık onay gelmeden `.agents/profiles/` ana dizinine taşıma.
5. **Doğrulanmamış Alan Dürüstlüğü:** Emin olmadığın alanı uydurma; boş bırak ve `"doğrulanmadı"` diye işaretle.

