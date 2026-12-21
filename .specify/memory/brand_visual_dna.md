# Marka Görsel DNA'sı (Brand Visual DNA) — Natavega Final VIP Kurs

Bu belge, `data/assets/agency_archive/` içindeki gerçek geçmiş ajans afişlerinin (7 adet 6×3 Instagram profil ızgarası + 1 adet tekil yüksek çözünürlüklü afiş) görsel ve piksel analizinden çıkarılan kalıcı marka kimliği kurallarını tanımlar. Makinece okunabilir eşdeğeri: [`templates/agency_poster_post/brand_dna.json`](../../templates/agency_poster_post/brand_dna.json).

---

## 1. Ana Renk Sistemi (Gerçek Arşiv Örneklemesi)

| Rol | Adı | Birincil Hex | Destekleyici / Ton Aralığı | Kullanım |
| --- | --- | --- | --- | --- |
| Ana Zemin (Koyu) | Elektrik Kraliyet Mavisi | `#001CA8` | `#0022B8`, `#0024C4`, derin uç `#000B4F` (`#071A52`) | Ana afiş zemini, radyal ışık geçişi, güçlü kurumsal arka plan |
| Ana Zemin (Açık) | Temiz Beyaz / Defter Kağıdı | `#FFFFFF` | `#F7F8FA` (ince kareli/çizgili defter dokusu) | Dekupe öğrenci/obje kolajı ve bilgilendirme afişleri |
| Vurgu 1 | Bayrak Kırmızısı | `#E30613` | `#DB0609` | Satır/kelime arkası vurgu şeridi (highlight strip), rozet, takvim başlığı |
| Vurgu 2 | Canlı Elektrik Sarısı | `#FFDE00` | `#F6ED0B`, `#FFD400` | Ana kanca kelimeler, vurgu blokları, el çizimi oklar/yıldızlar |

> **Kritik Ton Notu:** Arşivdeki mavi zemin **donuk koyu lacivert veya soğuk füme değil**, yüksek doygunluklu **elektrik/kobalt kraliyet mavisidir** (`#001CA8`–`#0024C4`). Örnek piksel ölçümü (`Ekran görüntüsü 2026-12-21 211042.png`): köşe koyu elektrik `#00094D`, merkez ışık `#0220A6`, kırmızı şerit `#DB0609`, sarı vurgu `#F6ED0B`.

---

## 2. Kesin Yasaklı Paletler

Aşağıdaki renk ve atmosferler hiçbir `agency_poster_post` üretiminde (Art Director, Nano Banana, Vision Layout) baskın olarak kullanılamaz:

- Terrakota (`terracotta`)
- Kiremit turuncusu / yanık turuncu (`brick orange`, `burnt orange`)
- Şampanya / pirinç altını / bronz (`champagne gold`, `brushed brass gold`, `bronze`)
- Soluk şeftali (`muted peach`)
- Çamurlu kahve / sepya (`muddy brown`, `warm coffee`, `sepia`)
- Pastel bej / krem-bej (`pastel beige`, `cream-beige`)
- Soğuk gri-füme / soluk adaçayı yeşili (`cool charcoal-slate`, `muted sage/grey-green`)

---

## 3. Tipografi ve Grafik Dili

1. **Vurgu Şeritleri (Highlight Strips):** Ana mesajın veya önemli satırın arkasına keskin, hafif açılı veya düz **bayrak kırmızısı (`#E30613`)** ya da **canlı sarı (`#FFDE00`)** dolu şerit blokları oturur (ör. *"Biri sınavdaki hızını artırır,"*, *"Birebir Rehberlik"*, *"NOT AL / PEKİŞTİR / ÇÖZÜMLE"*).
2. **Ağırlık Kontrastı:** Aynı başlık içinde ince/normal satır (`AYNI ÇALIŞMA MASASINDA`) ile ultra-kalın büyük vurgu satırı (`İKİ AYRI YOLCULUK:`) güçlü kontrast oluşturur; tüm Türkçe karakterler (`Ç, Ğ, İ, Ö, Ş, Ü, ç, ğ, ı, ö, ş, ü`) kusursuz çizilir.
3. **El Çizimi Doodle & Dinamik Aksiyon:** Beyaz, sarı veya kırmızı el çizimi oklar, kesik çizgili rota eğrileri, yıldızlar, soru işaretleri, makas/ataç çizgileri, çizgili çift renk (kırmızı-sarı) yön okları.
4. **Dekupe Kolaj & Kağıt Enerjisi:** Beyaz zeminli postlarda yırtık kağıt dokusu, kareli/çizgili defter yaprağı, espiralli defter, temiz dekupe edilmiş öğrenci/obje fotoğrafları ve düz renkli geometrik vurgu blokları.
5. **Kompozisyon Çeşitleri (Stil Kategorileri):**
   - `royal_blue_doodle_*`: Elektrik/kobalt mavisi zemin + kırmızı/sarı şerit + el çizimi doodle/ok/konsept obje (çalışma masası, pusula, denklem).
   - `white_notebook_collage_*`: Temiz beyaz/defter kağıdı zemin + dekupe fotoğraf + sarı/kırmızı/mavi blok.
   - `red_yellow_announcement_*`: Bursluluk, kayıt avantajı, sınav takvimi ve yüksek enerjili duyuru.
   - `special_day_*`: 24 Kasım, 23 Nisan, 30 Ağustos, 10 Kasım, 1 Mayıs gibi özel gün kompozisyonları.

---

## 4. Alt İmza Standardı (`centered_emblem`)

Gerçek ajans arşivindeki afişlerde **geniş kurumsal web footer'ı (sol logo + sağ iletişim çubuğu) YOKTUR**. Bunun yerine:

- Doğrudan **alt ortada** (`y: ~86%–97%`, `bottom 14%` temiz bölge) kompakt `BranchLogoLockup` yer alır:
  - Üstte orijinal şube logosu (beyaz kontur/koruyucu yumuşak gölge ile koyu zeminde net görünür),
  - Altında `final eğitim kurumları`,
  - Hemen altında `{şube} VIP kurs` (`VIP` küçük eliptik mühür içinde, italik kalın).
- Telefon veya web sitesi bilgisi yalnızca kampanya/şube için açıkça girildiğinde ve operatör istediğinde küçük kompakt rozet olarak eklenir.
- Nano Banana / Art Director üretimlerinde en alt %14 merkez bölgesi **yazısız, objesiz ve kutusuz** temiz bırakılır.

---

## 5. Stil Referansı Kullanım Kuralları

- Tüm stil referansları `data/assets/style_references/` altında **tekil 4:5 dilimlenmiş grafik afişler** olarak saklanır ve `manifest.json` ile indekslenir.
- Ham 6×3 Instagram ızgara ekran görüntüleri **asla** modele doğrudan gönderilmez.
- Referans görsellerden **yalnızca** elektrik mavisi/beyaz zemin enerjisi, kırmızı-sarı vurgu şeritleri, el çizimi doodle/kolaj ruhu ve grafik kalite miras alınır; eski yazılar, telefon numaraları, yüzler, pozlar veya logolar **ASLA** kopyalanmaz.
