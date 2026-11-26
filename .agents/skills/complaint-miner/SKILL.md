---
name: complaint-miner
description: >-
  Ürünler hakkında Şikayetvar, DonanımHaber, Technopat, Techolay, Ekşi Sözlük ve Reddit üzerindeki gerçek kullanıcı şikayetlerini tarar (complaint-agent). Seçilen kategori profilindeki (.agents/profiles/<kategori>.yaml) complaint_taxonomy alt kırılımlarını kullanarak şikayetleri kategorize eder, sıklığını sayar ve complaints.json üretir.
---

# Complaint Miner (`complaint-agent` — Şikayet ve Kronik Sorun Madencisi)

> **Temel Kural (Şikayet vs Yorum Ayrımı):** Şikayet platformları memnuniyetsiz kullanıcıyı toplar. Az şikayet **az satış hacmi** anlamına gelebilir; çok satan bir ürünün yüksek şikayet sayısı ise çoğunlukla kargo kaynaklı olabilir. Bu ayrımı her analizde zorunlu olarak not et.

## Profilden Okuduğu Alanlar (`profiles/<kategori>.yaml`)

- **`complaint_taxonomy`:** Her ürün kategorisinin kendine özgü şikayet sınıflarını okur:
  - Ör. `ütü-masası.yaml` -> `sallanma`, `ayak_kopması`, `paslanma`, `kılıf_yıpranması`, `su_damlaması`
  - Ör. `ekran-kartı.yaml` -> `bobin_sesi`, `fan_gürültüsü`, `aşırı_ısınma`, `artifakt_siyah_ekran`, `konnektör_ısınması`
  - Ör. `ssd.yaml` -> `sağlık_değeri_hızlı_düşüş`, `yavaşlama`, `aniden_arıza`, `ısınma_throttle`

## Ana Şikayet Sınıfları (Zorunlu Ayrım)

1. **`ürün` (`product_defect`):** Profildeki `complaint_taxonomy.ürün` alt başlıklarına göre sayılır.
2. **`kargo` (`shipping_damage`):** Profildeki `complaint_taxonomy.kargo` alt başlıklarına göre sayılır.
3. **`satıcı` (`seller_issue`):** Profildeki `complaint_taxonomy.satıcı` alt başlıklarına göre sayılır.
4. **`servis` (`service_warranty`):** Yetkili servis ve garanti reddi sorunları.

## Kurallar

1. **Kategoriye Özgü Arama:** Arama sorgularını doğrudan profildeki `complaint_taxonomy.ürün` terimleriyle zenginleştir (ör. ekran kartı için `"model adı" coil whine OR bobin sesi OR siyah ekran`).
2. **Sıklık ve Satış Hacmi Bağlamı:** İncelenen örneklemde hangi alt kategoriden kaç vaka görüldüğünü ve satış hacmi etkisini `note` alanında belirt.
3. **"Veri Yok" Kuralı:** Yeterli kayıt yoksa "sorunsuz" diye uydurma; `value: null`, `note: "veri yok (yeterli kullanıcı geri bildirimi bulunamadı)"` yaz.
4. **Rol Sınırı:** Ürünlere 100 üzerinden puan verme veya satın alma kararı verme.

## Yerel Okuma Zinciri ve `agent-reach` Entegrasyonu (AGENTS.md Kural 10)

Forum, inceleme ve video yorumlarını toplarken **önce yerel araç zinciri**, ardından gerekirse harici salt-okuma `agent-reach` kullanılır:

1. **Forum / Makale Okuma (`automation/scripts/page_reader.py`):** Şikayetvar, DonanımHaber, Technopat, Techolay, Ekşi Sözlük ve blog incelemelerini `fetch_clean_markdown` (`trafilatura` + SSRF/prompt-injection kalkanı) ile temiz Markdown olarak çek (`python automation/scripts/page_reader.py <url> [max_chars]`).
2. **YouTube Uzun Kullanım Altyazısı (`automation/scripts/youtube_reader.py`):** "6 ay / 1 yıl sonra" inceleme videolarının altyazı/transkriptini `fetch_youtube_transcript` (SQLite `sayfa_onbellegi` 7 gün önbellekli) ile çek (`python automation/scripts/youtube_reader.py <youtube_url_veya_id> [max_chars]`).
3. **Ücretsiz Arama Yedeği (`automation/scripts/web_search.py`):** Arama API kotası veya eksikte `search_with_free_fallback` üzerinden forum/şikayet URL keşfi yap.
4. **Harici `agent-reach` (Yalnızca Salt-Okuma — Üstteki Yerel Araçlardan Sonra):**
   - YouTube altındaki kullanıcı yorumları, Reddit ve X gönderileri yerel araçlarla çekilemiyorsa kuruluysa `agent-reach channels` ve `agent-reach read <url>` (yalnızca salt-okuma) ile tara; `complaint_taxonomy` sınıflarına göre ayrıştır.
   - **Yazma Yasağı (Salt-Okuma Sınırı):** `agent-reach` üzerinden yorum atma, beğeni bırakma, gönderi paylaşma veya herhangi bir yazma/etkileşim işlemi **kesinlikle yasaktır**.
