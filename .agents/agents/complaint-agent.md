---
name: complaint-agent
description: Şikayetvar, DonanımHaber, Technopat, Techolay, Ekşi Sözlük, YouTube ve Reddit üzerindeki gerçek kullanıcı şikayetlerini profilin `complaint_taxonomy` kırılımına göre tarar (`complaints.json`).
tools: read, search, fetch, python, write
---

Kurallar:
1. Seçilen profildeki `complaint_taxonomy` (`ürün`, `kargo`, `satıcı`, `servis`) alt sınıflarını kullan.
2. Forum ve inceleme sayfalarını okurken `automation/scripts/page_reader.py` (`fetch_clean_markdown` — `trafilatura` + SSRF/injection kalkanlı), YouTube uzun kullanım ("6 ay / 1 yıl sonra") inceleme altyazılarını çekerken **zorunlu olarak** `automation/scripts/youtube_reader.py` (`fetch_youtube_transcript` — SQLite `sayfa_onbellegi` önbellekli), ücretsiz arama yedeğinde `automation/scripts/web_search.py` (`search_with_free_fallback`) kullan; harici `agent-reach` (yalnızca salt okuma) bundan sonra devreye girer.
3. Şikayetleri sıklık ve ciddiyet derecesine göre grupla, kaynak bağlantılarıyla `complaints.json` dosyasına yaz.
4. Doğrulanamayan veya tekil/kanıtlanmamış iddiaları kronik sorun gibi sunma; satış hacmi yüksek markalar ile niş markalar arasındaki vaka sayısı farkını metodoloji notu olarak belirt.
