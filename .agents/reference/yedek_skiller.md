# Arka Cep — Yedek Skill ve Kütüphane Kataloğu (On-Demand)

Bu dosya **aktif `.agents/skills/` klasörünün dışında** tutulur; böylece normal oturumlarda bağlam (context) şişirmez. İhtiyaç doğduğunda buradan tekil skill veya paket seçilip güvenlik/prompt-injection kontrolünden geçirilerek projeye alınır. GitHub üzerinden iki PC arasında otomatik senkronize edilir.

---

## 1. `mattpocock/skills` — Mühendislik & Üretkenlik Skill Koleksiyonu

- **Repo:** https://github.com/mattpocock/skills
- **Yıldız / Lisans:** ~333.546 ★ · **MIT** (Saf Markdown, sıfır harici çalışma zamanı)
- **Neden Arka Cepte?** Elimizde zaten `obra/superpowers` (`systematic-debugging`, `verification-before-completion`) ve yerleşik `/grill-me` var. Tüm koleksiyonu aktif klasöre yığmak yerine yalnızca tekil bir mühendislik ihtiyacı çıktığında seçilerek alınır.

### Mevcut Skill Listesi

#### `skills/engineering/` (Mühendislik)
| Skill | Ne İşe Yarar / Bizdeki Durumu |
| :--- | :--- |
| `tdd` | Test-driven development akışı — büyük yeni modül yazarken çok faydalı |
| `improve-codebase-architecture` | Kod tabanı mimari iyileştirme & derin refactor planı |
| `codebase-design` | Yeni modül/sistem tasarımı |
| `code-review` | Değişiklik öncesi/sonrası disiplinli kod incelemesi |
| `domain-modeling` | Veri şeması ve domain modelleme |
| `to-spec` / `implement-spec` | Özelliği önce teknik şartnameye döküp sonra adım adım uygulama |
| `to-tickets` / `triage` | Büyük işleri küçük görevlere bölme ve önceliklendirme |
| `prototype` / `implement` | Hızlı prototip ve uygulama akışları |
| `research` / `wayfinder` / `retro` | Kod tabanı keşfi, yön bulma ve retrospektif |
| `pr` / `grill-with-docs` / `ask-matt` / `wizard` | PR hazırlığı ve doküman bazlı sorgulama |
| `diagnosing-bugs` | *(Bizde zaten `systematic-debugging` var — çakışır)* |

#### `skills/productivity/` (Üretkenlik)
| Skill | Ne İşe Yarar / Bizdeki Durumu |
| :--- | :--- |
| `handoff` | Uzun oturum veya PC geçişi öncesi devir notu çıkarma |
| `writing-for-agents` | Ajan talimatları (`AGENTS.md`, `SKILL.md`) yazım ve sadeleştirme rehberi |
| `teach` / `wait-what` / `to-questionnaire` | Öğretici açıklama, varsayım kontrolü, soru seti oluşturma |
| `grill-me` / `grilling` | *(Yerleşik `/grill-me` slash komutuyla örtüşür)* |

#### `skills/misc/` (Yardımcı)
- `setup-pre-commit` — Commit öncesi otomatik kalite kontrol kancaları
- `git-guardrails-claude-code`, `migrate-to-shoehorn`, `scaffold-exercises`

### Tekil Skill Çekme (İhtiyaç Olduğunda)

Sadece seçilen tek bir skill'i incelemek ve temizse `.agents/skills/<skill-adi>/` altına almak için (örnek: `tdd`):

```powershell
$cat = "engineering"
$name = "tdd"
$url = "https://raw.githubusercontent.com/mattpocock/skills/main/skills/$cat/$name/SKILL.md"
$dest = Join-Path (git rev-parse --show-toplevel) ".agents\skills\$name"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Invoke-WebRequest -Uri $url -OutFile "$dest\SKILL.md"
# Zorunlu: Aktifleştirmeden önce $dest\SKILL.md içeriğini prompt-injection ve gizli komutlara karşı oku!
```

---

## 2. Diğer Onaylı Yedek Paketler (İhtiyaç Olursa)

| Repo | Yıldız · Lisans | Ne Zaman Alınır? |
| :--- | :--- | :--- |
| [microsoft/markitdown](https://github.com/microsoft/markitdown) | ~198.605 ★ · MIT | PDF teknik şartname, ürün kataloğu veya garanti belgelerini doğrudan Markdown'a çevirmek gerektiğinde |
| [wangzan101/Mika](https://github.com/wangzan101/Mika) | ~10.072 ★ · Apache-2.0 | İleride sadece Android/ADB cihaz otomasyonu gerekirse (masaüstü PC akışında gerekli değil) |
