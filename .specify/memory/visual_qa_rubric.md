# Görsel Kalite Denetim Rubriği (Visual QA Rubric)

Bu belge, **Dershane İçerik Stüdyosu** tarafından üretilen tüm 1080×1350 afiş çıktılarının render sonrası uymak zorunda olduğu kalıcı görsel standartları ve kırmızı bayrakları tanımlar.

---

## Kırmızı Bayraklar (Otomatik RED Kriterleri)

Herhangi bir afiş aşağıdaki 4 kırmızı bayraktan birini tetiklerse **KESİN RED** alır ve yayın/onay aşamasına geçemez:

### 1. Kırmızı Bayrak 1 — Ölü Boşluk (`DEAD_CENTER_VOID`)
- Afişin orta %40–%50 bandında (`y: %35–%72`, `x: %15–%85`) kasıtsız boşluk, tekdüze düz zemin veya boş kareli defter ızgarası kalması kesin reddir.
- `top_hero` iskeletinde orta bölgede gerçek görsel sahne/nesne bulunmalıdır; boş çerçeve zemin kullanılamaz.
- `center_stage` iskeletinde ana başlık, tarih kartı ve sınıf bandı orta alanı dengeli doldurmalıdır; sınıf bandı ile alt CTA/logo arasında büyük bir ölü boşluk bırakılmamalıdır.

### 2. Kırmızı Bayrak 2 — İskelet–Zemin Çelişkisi
- `center_*` öneki taşıyan (ortası boş çerçeveli) bir arka plan asla `top_hero`, `split_left` veya `bottom_band` iskeletiyle otomatik eşleştirilemez.
- Her iskelet yalnızca kendi kompozisyon önekine sahip arka planlarla eşleşir:
  - `top_*` → `top_hero`
  - `split_*` → `split_left`
  - `center_*` → `center_stage`
  - `bottom_*` → `bottom_band`
- Editör arayüzünde uyumsuz önekli bir kombinasyon oluştuğunda sistem otomatik olarak uyumlu havuz görseline geçer veya kullanıcıya belirgin satır içi uyarı gösterir.

### 3. Kırmızı Bayrak 3 — Logo & Kurum Kimliği (`EMPTY_LOGO_BAND` / Eksik Kurum Türü)
- Alt marka kilidinde (`y: %82–%96`) logo, şube tam adı ve kurum türü (`KURS`, `KOLEJ`, `OKUL` vb.) eksik, kesik, taşmış veya arka plan üzerinde okunaksız olamaz.
- Logo PNG içinde kurum türü metni yer almıyorsa `BranchLogoLockup` bileşeni şube adına markayla uyumlu kurum türünü ekler (zaten metinde varsa tekrarlamaz).

### 4. Kırmızı Bayrak 4 — Kenar/Nesne Çakışması & Dikey Ritim
- Rozetler (`badge_text`) üst-sağ veya üst-sol arka plan kenar nesnelerinin (defter, kalem, ataç vb.) üzerine binmemelidir; güvenli iç alanda konumlandırılmalıdır.
- Bloklar arası dikey boşluk dengeli olmalıdır (üst başlık → tarih → sınıf bandı → CTA → logo kilidi).
- 60px dış güvenli alan içinde metin veya logo kesilmesi olmamalıdır (`EDGE_OVERFLOW`).
- Tarih ve kampanya metinlerinde güncel yıl (2026+) dışında geçmiş yıl (2025 vb.) yer almamalıdır.

---

## Puanlama Ölçeği (0–10) ve Geçiş Eşiği

Görsel incelemede her kriter 0–10 arasında puanlanır. Herhangi bir kriter **8/10** altındaysa veya `scripts/visual_qa_check.py` `FAIL` döndürürse afiş kabul edilmez:

| Kriter | Minimum Puan | Kontrol Odağı |
| --- | --- | --- |
| Orta Alan Doluluğu & Kompozisyon | 8 / 10 | Ölü boşluk olmaması, iskelet–zemin uyumu |
| Kurum Kimliği & Logo Okunaklılığı | 8 / 10 | Logo netliği, şube adı + `KURS` ibaresi, kontrast |
| Rozet & Kenar Güvenliği | 8 / 10 | Nesne çakışması olmaması, 60px güvenli alan |
| Dikey Ritim & Tipografi Dengesi | 8 / 10 | Blok aralıkları, hiyerarşi, güncel yıl (2026+) |
| Renk Kontrastı & Okunabilirlik | 8 / 10 | Arka plan üzerinde başlık, CTA ve logo ayrışması |

---

## Zorunlu Öz-Denetim Döngüsü (Render → İncele → Düzelt)

1. **Render:** Gerçek Remotion CLI (`npx remotion still`) ile 1080×1350 JPG çıktısı üret.
2. **Otomatik Denetim:** `scripts/visual_qa_check.py <jpg> <design_variant>` çalıştır ve exit `0` (`PASS`) doğrula.
3. **Görsel İnceleme:** Üretilen `.jpg` dosyasını doğrudan görsel olarak açıp bu rubrikteki 4 kırmızı bayrak ve 5 puanlama kriterine göre değerlendir.
4. **Düzelt & Yeniden Render:** `FAIL` veya `< 8/10` tespit edilirse kök sebebi düzelt, editör bundle'ını yeniden derle ve tekrar render al (en fazla 3 iterasyon).
