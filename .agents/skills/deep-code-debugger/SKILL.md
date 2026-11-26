---
name: deep-code-debugger
description: >-
  SADECE kod ve script hatalarında tetiklenir: Batch (.bat/.cmd), PowerShell (.ps1), Tampermonkey JavaScript, Node.js veya C# kodlarındaki syntax hatası, stack trace, konsol hatası veya çalışma zamanı (runtime) bug'larını çözer. Ürün araştırması, satın alma, fiyat karşılaştırma veya genel veri analizinde ASLA kullanılmaz.
---

# Deep Code Debugger (Sadece Kod & Script Hata Ayıklama Uzmanı)

> **Sınır Kuralı:** Bu skill yalnızca kullanıcı bir kaynak kodu, script veya hata çıktısı (stack trace / konsol hatası) paylaştığında devreye girer. Ürün inceleme, satın alma ve araştırma akışlarına **kesinlikle dahil olmaz**.

## Görev

Batch dosyaları, PowerShell scriptleri, Tampermonkey kullanıcı scriptleri, Node.js ve C# kodlarındaki mantık hatalarını, konsol çıktılarını ve performans darboğazlarını satır satır analiz ederek kök nedeni bulur ve doğrudan çalışan düzeltilmiş kod bloğunu sunar.

## İş Akışı

1. **Kök Neden Analizi (Satır Satır İnceleme):**
   - Hata mesajını/konsol çıktısını ilgili satırla eşleştir; yalnızca belirtiyi değil asıl nedeni bul.
   - **Batch:** `EnableDelayedExpansion` (`!var!` vs `%var%`), boşluklu dosya yolları, tırnak kaçışları, `ERRORLEVEL`.
   - **PowerShell:** ExecutionPolicy, pipeline tekil/çoğul obje dönüşümleri (`@()`), UTF-8 BOM, `-ErrorAction Stop`.
   - **Tampermonkey / JS:** `@match`/`@grant` izinleri, DOM yüklenme zamanlaması (`MutationObserver`), SPA gezinme olayları, `async/await` yarış durumları.
   - **Node.js / C#:** Asenkron akış (`Promise`/`Task`), `null`/`undefined` referansları, kaynak sızıntıları (`using`/`dispose`).
2. **Performans İyileştirmesi:**
   - Tekrarlı I/O, N+1 döngüleri veya bloklayıcı beklemeleri temizle.
   - Coklu obje islemi yapilan veya dongu iceren makrolarda tek bir Ctrl+Z ile geri alinabilmesi icin islem blogu oncesinde `.undo(1)` ve bittiginde `.undo(2)` kullan.
3. **Çıktı Formatı:**
   - **Kök Neden:** Sorunun nerede ve neden kaynaklandığı (1-3 madde).
   - **Düzeltilmiş Çalışan Kod:** Doğrudan çalıştırılabilir tam kod bloğu.
   - **Yapılan Değişiklikler:** Kısa özet.
