# ne-alayim

Türkiye için çok ajanlı satın alma karar sistemi: ürün araştırması, canlı fiyat ve satıcı doğrulama, şikayet madenciliği, ağırlıklı puanlama ve tarayıcıda açılan karşılaştırma paneli.

## Ne yapar?
- Kategoriye özel profil (`.agents/profiles/`) ile ürünü kendi ölçütleriyle değerlendirir.
- Akakçe, MediaMarkt, Trendyol, İdefix gibi sitelerden fiyat, kargo ve satıcı puanı toplar.
- Forum ve şikayet sitelerinden kronik sorunları çıkarır.
- Tek dosya HTML panel üretir (`.agents/tools/panel_builder.py`, `--paylasilabilir` ile görseller gömülü).
- Chrome eklentisi (`extension/`) ile bot korumalı sitelerden tek tıkla fiyat gözlemi alır.
- İsteğe bağlı Telegram botu (`automation/bot.py`) ile fiyat düşüşü alarmı verir.

## Kurulum (Windows)
```powershell
git clone <bu-repo-adresi>
cd ne-alayim
.\setup_pc.bat
```
`setup_pc.bat` Python paketlerini kurar ve birim testlerini çalıştırır (Python 3.11+ gerekir).

## Yapı
| Klasör | İçerik |
| :--- | :--- |
| `AGENTS.md` | Ajan mimarisi ve zorunlu kurallar |
| `.agents/` | Ajanlar, skill'ler, kategori profilleri, şemalar, araçlar |
| `automation/` | Fiyat çekme, arama, doğrulama modülleri ve testler |
| `extension/` | Chrome (Manifest V3) ürün yakalayıcı |
| `data/` | Kişisel araştırma çıktıları (repoya girmez) |

## Gizlilik
API anahtarları `automation/.env` içinde tutulur ve repoya girmez (`.env.example` şablondur). Kişisel araştırma verileri `data/` altında `.gitignore` ile dışarıda bırakılır.

## Lisans
MIT. Bağımlılıkların lisansları (trafilatura Apache-2.0, RapidFuzz MIT, ddgs MIT, price-parser BSD-3-Clause, youtube-transcript-api MIT) bu lisansla uyumludur.
