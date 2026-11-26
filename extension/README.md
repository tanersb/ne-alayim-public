# SatınAlırken Chrome Eklentisi (30 Saniyede Kurulum)

Normal günlük Chrome tarayıcınızda (ayrı debug penceresi açmadan) **Trendyol, Hepsiburada, Amazon TR, Akakçe ve MediaMarkt** ürün sayfalarından tek tıkla fiyat, satıcı, kargo ve taksit gözlemi yakalamanızı sağlar. İki PC arasında `git pull` ile taşınabilir.

## 1. Chrome'a Yükle (Her İki PC'de 30 Saniye)

1. Repoyu güncelleyin (`git pull`).
2. Chrome adres çubuğuna `chrome://extensions` yazıp açın.
3. Sağ üst köşeden **Geliştirici modu** (Developer mode) anahtarını açın.
4. Sol üstten **Paketlenmemiş öğe yükle** (Load unpacked) butonuna tıklayın ve bu klasörü seçin:
   bu reponun `extension` klasoru
5. Tarayıcı araç çubuğundaki yapboz ikonundan **SatınAlırken Ürün Yakalayıcı**'yı sabitleyin.

## 2. İki Çalışma Modu

### A) Çevrimdışı Mod (Sunucusuz — Anında Çalışır)
- Herhangi bir desteklenen ürün sayfasını açın ve eklenti ikonuna tıklayın.
- **JSONL Kopyala** butonuna basın.
- `.agents/schema/fiyat_gozlemi.schema.json` ile tam uyumlu tek satırlık JSON panoya kopyalanır; doğrudan ilgili `data/<kategori>/fiyat_gozlemleri.jsonl` dosyasına yapıştırabilirsiniz.

### B) Yerel Alıcı ile Tek Tık Kayıt & Telegram Takip
Klasöre otomatik yazmak ve Telegram bot takibine eklemek için proje kökünde yerel alıcıyı çalıştırın (yalnızca `127.0.0.1:18765` üzerinde dinler):

```powershell
python .agents/tools/eklenti_alici.py
```

Alıcı açıkken eklenti içinden:
- **Klasöre Kaydet**: Doğrudan `data/<kategori>/fiyat_gozlemleri.jsonl` dosyasına doğrulanmış satır ekler.
- **Telegram Takibe Al**: Ürünü `automation/data/watchlist.json` listesine ekler.
