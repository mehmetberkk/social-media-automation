<!--
SYNC IMPACT REPORT
==================
Version change: 1.2.0 → 1.3.0
Bump gerekçesi: MINOR — Kalıcı görsel kalite kapısı olarak `.specify/memory/visual_qa_rubric.md`
ve `scripts/visual_qa_check.py` zorunlu referansları İlke VII, Kalite Kapıları ve Uyum Kontrol
Listesine eklendi.

Değiştirilen ilkeler: İlke VII (görsel kalite rubriği referansı)
Eklenen bölümler: Yok
  - Güncel Mimari Temel Çizgisi (Baseline) (hibrit arayüz, `/api/v1` + `/api/v1/ai`,
    çoklu iskelet & havuz motoru, çevrimdışı bundle kuralı)
Kaldırılan bölümler: Yok

Şablon uyum durumu:
  - .specify/templates/plan-template.md      ✅ "Constitution Check" kapısı uyumlu
  - .specify/templates/spec-template.md      ✅ Zorunlu bölüm çakışması yok
  - .specify/templates/tasks-template.md     ✅ Ek değişiklik gerekmez
  - .specify/templates/checklist-template.md ✅ Etkilenmez

Ertelenen TODO'lar: Yok.
-->

# Dershane İçerik Stüdyosu Constitution

## Core Principles

### I. Deterministik Medya Üretimi (AI Ham Görsel Yasağı)

Şubeye özel her hikaye ve Reels çıktısı, aynı girdilerle her seferinde aynı sonucu veren
parametrik kod şablonlarıyla üretilir.

- Şube logosu, resmi ad, iletişim bilgisi veya Türkçe karakter (ğ, ş, ı, İ, ö, ü, ç) içeren
  hiçbir hikaye, post veya Reels üretken AI görsel/video modelleriyle ham olarak
  üretilMEMELİDİR (MUST NOT).
- Tüm nihai medya çıktıları parametrik şablonlarla (Remotion veya HTML/CSS + FFmpeg)
  deterministik biçimde render EDİLMELİDİR (MUST). Metin, logo ve iletişim bilgileri her zaman
  şablon katmanında gerçek font ile çizilir.
- Üretken AI çıktısı, şablona yalnızca metin/logo içermeyen bir arka plan varlığı olarak
  girebilir; bu durumda bile marka öğeleri ve metin bu varlığın içine gömülMEMELİDİR (MUST NOT).
- Standart çıktı profilleri zorunludur (MUST):
  - Reels / Video Hikaye: 1080x1920, MP4, H.264 video, AAC ses
  - Statik Hikaye: 1080x1920, JPG
  - Post: 1080x1350, JPG
- Bu profillerin dışındaki bir çözünürlük veya codec ile çıktı üretilMEMELİDİR (MUST NOT);
  render hattı çıktıyı profil ile doğrulamadan `RENDER_EDILDI` durumuna geçirMEMELİDİR.

**Gerekçe:** Üretken modeller Türkçe karakterleri, logoları ve telefon numaralarını bozar;
yanlış iletişim bilgisi veya bozuk marka kurum itibarına doğrudan zarar verir. Deterministik
render tekrar üretilebilirlik ve test edilebilirlik sağlar.

### II. Marka Verisi İzolasyonu ve LLM Ajan Sınırı

LLM ajanları yalnızca metin varyasyonu üretir; marka gerçekliğinin tek kaynağı yerel
veritabanıdır.

- LLM ajanları yalnızca şube bazlı metin varyasyonu (başlık, kanca cümlesi, sahne metinleri,
  caption ve yerel hashtag) ile opsiyonel, marka verisi içermeyen yardımcı görsel arama terimi
  alanını (`stock_query_en`, en fazla 80 karakter, yalnızca genel stok fotoğraf araması için
  İngilizce anahtar kelimeler; görsele veya caption'a basılmaz) üretir (MUST).
- Her LLM yanıtı, sürümlü kesin bir JSON şemasına karşı doğrulanMALIDIR (MUST); şemaya uymayan
  yanıt reddedilir ve iş kaydına hata olarak yazılır, sessizce düzeltilip kabul edilMEZ.
- Sabit marka varlıkları (logo dosya yolu, birincil/ikincil renk, font, şube resmi adı,
  il/ilçe, telefon) yalnızca yerel veritabanından okunMALIDIR (MUST).
- LLM bu alanları üretMEMELİ, değiştirMEMELİ veya yeniden yazMAMALIDIR (MUST NOT); LLM çıktı
  şeması bu alanları içermez ve render katmanı bu değerleri yalnızca veritabanından birleştirir.
- Aynı kampanyada birden fazla şube için birebir aynı caption veya başlık üretilMEMELİDİR
  (MUST NOT). Kampanya içi benzersizlik kontrolü, metin `METIN_HAZIR` durumuna geçmeden önce
  otomatik çalışır; çakışma varsa ilgili iş yeniden varyasyona veya `REVIZE_GEREKLI`
  durumuna gönderilir.

**Gerekçe:** Marka verisinin halüsinasyonla bozulması geri alınamaz hatalar üretir. Birebir
kopya içerik, birden çok hesapta spam olarak algılanma ve erişim kısıtlaması riski taşır.

### III. Yayın Adaptörü Sınırı ve Faz 1 / Faz 2 Ayrımı

Teslim ve yayın, çekirdekten tamamen ayrılmış değiştirilebilir bir adaptör katmanıdır.

- Çekirdek üretim motoru ve yönetim paneli doğrudan Instagram veya Meta Graph API çağrısı
  yapMAMALIDIR (MUST NOT).
- Instagram'a tarayıcı otomasyonu (Playwright, Selenium veya benzeri araçlarla oturum açma,
  paylaşım atma, form doldurma) kesinlikle yasaktır (MUST NOT). Bu yasak test, prototip veya
  "geçici çözüm" gerekçesiyle esnetilemez.
- Tüm teslim/yayın işlemleri soyut bir `PublisherAdapter` arayüzü arkasında izole
  edilMELİDİR (MUST).
- **Faz 1 – `LocalPanelPublisher` (aktif):** Üretilen dosyaları yerel klasör yapısına yazar;
  Windows panelinde önizleme, tek tık caption kopyalama, klasörde açma ve manuel
  "Paylaşıldı" işaretleme sunar.
- **Faz 2 – `MetaGraphPublisher` (şimdi uygulanmayacak):** Mevcut `ContentJob` veri
  sözleşmesi değiştirilmeden, yalnızca yeni bir adaptör eklenerek resmi Meta Graph API
  üzerinden otomatik yayına geçilebilMELİDİR (MUST). Faz 1'de `ContentJob` sözleşmesine
  Faz 2'yi bozacak platforma özgü kısayollar eklenMEMELİDİR (MUST NOT).
- Faz 1 kapsamında `MetaGraphPublisher` için çalışan kod yazılMAMALIDIR (MUST NOT); yalnızca
  arayüz uyumluluğu korunur.

**Gerekçe:** Tarayıcı otomasyonu Instagram kullanım şartlarını ihlal eder ve hesap kapatma
riski taşır. Adaptör izolasyonu, Faz 2'ye geçişi çekirdeği yeniden yazmadan mümkün kılar.

### IV. Zorunlu İnsan Onay Kapısı ve Durum Makinesi

Her üretim işi izlenebilir bir durum makinesinden geçer ve insan onayı atlanamaz.

- Her üretim işi (`ContentJob`) şu durum makinesini takip etMELİDİR (MUST):
  `TASLAK → METIN_HAZIR → RENDER_KUYRUKTA → RENDER_EDILDI → ONAYLANDI → PAYLASILDI`
- İstisna durumları: `REVIZE_GEREKLI` ve `HATA`. Tanımlı olmayan durum veya tanımlı olmayan
  geçiş kabul edilMEMELİDİR (MUST NOT); geçiş kuralları tek bir merkezde tanımlanır ve test
  edilir.
- Ajanların ürettiği metinler operatör onayından geçmeden toplu video render işlemi
  başlatılMAMALIDIR (MUST NOT). `METIN_HAZIR → RENDER_KUYRUKTA` geçişi yalnızca açık operatör
  eylemiyle tetiklenir.
- `ONAYLANDI` ve `PAYLASILDI` durumlarına geçiş yalnızca operatör eylemiyle olur (MUST).
- Her durum geçişi zaman damgası, önceki/sonraki durum ve (varsa) hata/revize notu ile
  kaydedilMELİDİR (MUST).
- Toplu üretimde bir şubede oluşan hata diğer şubelerin üretim kuyruğunu durdurMAMALIDIR
  (MUST NOT); hata yalnızca ilgili iş kaydına `HATA` durumu ve okunabilir hata mesajıyla
  yazılır ve iş tek başına yeniden denenebilir olmalıdır.

**Gerekçe:** Render pahalıdır ve yanlış metinle toplu render zaman kaybettirir. İnsan onayı
kurumsal sorumluluğu korur; izole hata yönetimi toplu üretimin güvenilirliğini sağlar.

### V. Yerel-Öncelikli Windows Operasyonu

Faz 1, tek bir Windows makinesinde dış bağımlılık zorunluluğu olmadan uçtan uca çalışır.

- Faz 1 tamamen yerel Windows ortamında çalışMALIDIR (MUST); harici bulut depolama (S3, R2 vb.)
  veya ücretli SaaS zorunlu bağımlılık olarak eklenMEMELİDİR (MUST NOT).
- LLM sağlayıcısı yalnızca metin varyasyonu için çağrılabilen, değiştirilebilir bir bağımlılıktır;
  sağlayıcı erişilemez olduğunda panel, mevcut işler, önizleme ve dışa aktarım çalışmaya devam
  etMELİDİR (MUST).
- Tüm durum verisi yerel SQLite veritabanında WAL modu etkin olarak saklanMALIDIR (MUST).
- Çıktılar okunaklı şu dizin yapısında saklanMALIDIR (MUST):
  `exports/YYYY-AA-GG/<sube_slug>/` ve her iş için medya dosyası + `caption.txt` +
  `metadata.json`.
- Dosya yolları Windows uyumlu olMALIDIR (MUST): `<sube_slug>` ASCII küçük harf, rakam ve tire
  ile sınırlıdır (Türkçe karakterler transliterasyonla dönüştürülür); boşluk içeren kurulum
  yolları (ör. `c:\berk onemli\...`) desteklenir.

**Gerekçe:** Operatör tek bir Windows bilgisayardan çalışır; yerel-öncelikli yapı maliyeti
sıfırda tutar, gizliliği korur ve çıktıların dosya gezgininden doğrudan bulunabilmesini sağlar.

### VI. Eklenti Tabanlı Konsept Şablon Mimarisi

Her konsept, çekirdekten bağımsız, kendi kendini tanımlayan bir eklentidir.

- Her hikaye veya Reels konsepti standart bir manifest olarak tanımlanMALIDIR (MUST):
  `template.json` (kimlik, sürüm, çıktı profili, süre, sahneler) + girdi şeması (alan adları,
  tipleri, maksimum karakter uzunlukları) + şablon bileşeni.
- Referans örneklerden yeni bir konsept eklemek yönetim panelinin, iş kuyruğunun veya durum
  makinesinin çekirdek kodunda değişiklik gerektirMEMELİDİR (MUST NOT). Panel, konsept
  formlarını ve LLM çıktı şemasını manifestten türetir.
- Manifest veya girdi şeması geçersiz olan konsept yüklenMEMELİ ve panelde
  seçilebilir olMAMALIDIR (MUST NOT); hata açıkça raporlanır.
- Konsept manifestleri sürümlenMELİDİR (MUST); mevcut bir işin hangi şablon sürümüyle
  render edildiği `metadata.json` içinde kaydedilir.

**Gerekçe:** İçerik konseptleri sık değişir; çekirdeğe dokunmadan konsept eklemek regresyon
riskini sıfırlar ve tasarım iterasyonunu hızlandırır.

### VII. Çevrimdışı Test ve Taşma Doğrulaması

Sistem, harici maliyet olmadan test edilebilir; hiçbir şablon taşma testi olmadan canlıya
alınmaz.

- LLM varyasyon katmanı ve render motoru, mock JSON fixture'larıyla harici API çağrısı ve
  maliyeti olmadan otomatik test edilebilMELİDİR (MUST). Otomatik test paketi ağ erişimi
  gerektirMEMELİDİR (MUST NOT).
- Her yeni veya değiştirilmiş konsept şablonu, aktif edilmeden önce şu girdilerle doğrulanMALIDIR
  (MUST):
  - veritabanındaki en uzun şube adı,
  - girdi şemasındaki maksimum uzunlukta, Türkçe karakter yoğun (ğ, ş, ı, İ, ö, ü, ç) metin.
- Doğrulama; metin taşması (overflow), kesilme, satır sınırı aşımı ve Instagram arayüz güvenli
  alanı ihlalini kontrol etMELİDİR (MUST). Başlangıç güvenli alan varsayılanları (1080x1920
  tuval): üstten 250 px, alttan 340 px (Reels için alttan 420 px), yanlardan 60 px. Bu değerler
  tek bir yapılandırmada tutulur.
- Taşma veya güvenli alan testi başarısız olan şablon aktif edilMEMELİDİR (MUST NOT).
- Tüm afiş şablonları ve görsel yerleşim değişiklikleri `.specify/memory/visual_qa_rubric.md`
  içindeki 4 kırmızı bayrak (ölü boşluk, iskelet–zemin çelişkisi, logo/kurum kimliği,
  kenar çakışması/dikey ritim) kurallarına ve `scripts/visual_qa_check.py` otomatik denetimine
  uymak ZORUNDADIR (MUST).
- Durum makinesi geçişleri, kampanya içi caption/başlık benzersizliği ve LLM JSON şema
  doğrulaması için otomatik testler bulunMALIDIR (MUST).

**Gerekçe:** Uzun şube adları ve Türkçe karakterler en sık taşma kaynağıdır; Instagram arayüzü
alt/üst bölgeleri örttüğü için güvenli alan dışı içerik görünmez olur. Çevrimdışı testler
geliştirme maliyetini sıfırda tutar.

## Teknik Kısıtlar ve Çıktı Standartları

- **Render:** Remotion veya HTML/CSS + FFmpeg. Başka bir render yöntemi bu anayasa değiştirilmeden
  eklenMEMELİDİR.
- **Çıktı profilleri:** Reels/Video Hikaye 1080x1920 MP4 (H.264 + AAC); Statik Hikaye 1080x1920
  JPG; Post 1080x1350 JPG.
- **Veri:** Yerel SQLite, WAL modu. Marka varlıkları yalnızca bu veritabanından okunur.
- **Dışa aktarım:** `exports/YYYY-AA-GG/<sube_slug>/` altında medya + `caption.txt` +
  `metadata.json` (iş kimliği, kampanya, konsept + şablon sürümü, durum, zaman damgaları).
- **Yayın:** Yalnızca `PublisherAdapter` üzerinden; Faz 1'de yalnızca `LocalPanelPublisher`.
- **Yasaklar:** Instagram tarayıcı otomasyonu; çekirdekten doğrudan Instagram/Meta API çağrısı;
  marka öğesi veya Türkçe metin içeren ham AI görsel/video üretimi; Faz 1'de zorunlu bulut
  depolama veya ücretli SaaS.
- **Fontlar:** Kullanılan tüm fontlar Türkçe karakter setini eksiksiz desteklemeli ve yerel
  olarak paketlenmelidir; render sırasında ağdan font indirilmez.

## Güncel Mimari Temel Çizgisi (Baseline)

Gelecekteki `/speckit-specify` ve `/speckit-plan` çalışmaları için doğrulanan güncel yapı:

- **Hibrit Arayüz:** Legacy Jinja2 HTML rotaları (`/` ve mevcut 18 HTML testi korunuyor) ile
  paralel React/Vite/Tailwind/shadcn SPA (`/studio`, kaynak `frontend/` → derleme hedefi
  `app/web/static/studio/`) birlikte çalışır.
- **Tam JSON API Katmanı (`app/routes/api_v1.py`):**
  - Çekirdek uçlar (`/api/v1/...`): `dashboard`, `jobs` aksiyonları, `batches`, `branches`,
    `templates` ve yerel arka plan havuzu yükleme/silme (`POST`/`DELETE /api/v1/templates/{concept_code}/backgrounds`).
  - AI stüdyo uçları (`/api/v1/ai/...`): `app/services/google_ai_service.py` (`google-genai` SDK)
    üzerinden şablon farkındalıklı 4:5 metinsiz/logosuz görsel üretimi (`/ai/backgrounds/generate`),
    sohbet tarzı revize (`/ai/backgrounds/edit`) ve kalıcı havuza kaydetme (`/ai/backgrounds/save-to-pool`).
- **Çoklu İskelet & Havuz Motoru:** `scholarship_exam_post`, `editorial_card_post` ve
  `brand_overlay_post` şablonları ortak 4 iskelet (`top_hero`, `split_left`, `center_stage`,
  `bottom_band`) × 3 tema (`navy`, `yellow`, `light`) × 2 giydirme (`themed`, `clean`)
  sözleşmesini paylaşır; mevcut test tabanı `176 passed` durumundadır.
- **Çevrimdışı Derleme Kuralı:** Üretim arayüzü (`/studio` bundle'ı, `@fontsource/geist-sans` /
  `geist-mono` dahil) ve editör bundle'ları (`/static/editor`) harici CDN içermez.

## Geliştirme İş Akışı ve Kalite Kapıları

1. **Plan kapısı:** Her `/speckit-plan` çıktısı "Constitution Check" bölümünde yedi ilkeyi tek tek
   değerlendirir; ihlal varsa gerekçesi ve daha basit alternatifin neden reddedildiği yazılır.
2. **Şema önceliği:** `ContentJob`, LLM çıktı şeması ve konsept manifesti gibi veri sözleşmeleri,
   uygulama kodundan önce tanımlanır ve sürümlenir.
3. **Test kapısı:** Birleştirme öncesi çevrimdışı test paketi (mock fixture'lar, durum makinesi,
   benzersizlik, şema doğrulama) yeşil olmalıdır.
4. **Şablon aktivasyon kapısı:** Konsept şablonu, İlke VII taşma ve güvenli alan doğrulamasını,
   `.specify/memory/visual_qa_rubric.md` görsel kalite rubriğini (`scripts/visual_qa_check.py`
   otomatik denetimi dahil) geçmeden ve örnek render görsel olarak incelenmeden aktif edilmez.
5. **Render kapısı:** Toplu render yalnızca operatör onaylı metinlerle başlatılır (İlke IV).
6. **Sözleşme kararlılığı:** `ContentJob` sözleşmesini bozan her değişiklik, Faz 2 geçişine
   etkisi açıklanarak gerekçelendirilir.

## Governance

Bu anayasa projedeki diğer tüm uygulama, alışkanlık ve rehberlerin üzerindedir. Bir spesifikasyon,
plan, görev listesi veya kod bu anayasayla çelişirse anayasa geçerlidir.

**Değişiklik prosedürü:**

- Değişiklikler `/speckit-constitution` komutuyla yapılır; her değişiklik dosyanın başındaki
  Sync Impact Report ile belgelenir ve proje sahibi tarafından onaylanır.
- İlke kaldıran veya yeniden tanımlayan değişiklikler için mevcut özellikler/kod üzerindeki etki
  ve geçiş planı yazılmalıdır.

**Sürümleme politikası (Semantic Versioning):**

- MAJOR: Geriye dönük uyumsuz ilke kaldırma veya yeniden tanımlama.
- MINOR: Yeni ilke/bölüm ekleme veya mevcut kuralı anlamlı ölçüde genişletme.
- PATCH: Açıklama, ifade, yazım düzeltmesi ve eşik değeri ince ayarları (ör. güvenli alan px).

**Uyum incelemesi:**

- Her plan, görev listesi ve kod incelemesi aşağıdaki kontrol listesine göre doğrulanır.
- Karmaşıklık gerekçelendirilmelidir; ihlaller plan dosyasındaki "Complexity Tracking" tablosuna
  yazılmadan kabul edilmez.

**Uyum Kontrol Listesi:**

- [ ] Marka öğesi veya Türkçe metin içeren hiçbir çıktı üretken AI ile ham üretilmiyor; tüm
      çıktılar Remotion veya HTML/CSS + FFmpeg şablonlarıyla render ediliyor. (I)
- [ ] Çıktılar standart profillere uyuyor: 1080x1920 MP4 H.264/AAC, 1080x1920 JPG,
      1080x1350 JPG. (I)
- [ ] LLM yalnızca başlık, kanca, sahne metni, caption, yerel hashtag ve opsiyonel marka
      verisiz `stock_query_en` (maks. 80 karakter) üretiyor; yanıt kesin JSON şemasıyla
      doğrulanıyor. (II)
- [ ] Logo, renk, font, resmi ad, il/ilçe ve telefon yalnızca yerel veritabanından okunuyor;
      LLM bu alanlara erişip değiştiremiyor. (II)
- [ ] Aynı kampanyada şubeler arası birebir aynı caption/başlık engelleniyor. (II)
- [ ] Çekirdek ve panelde doğrudan Instagram/Meta API çağrısı yok; tarayıcı otomasyonu yok. (III)
- [ ] Tüm teslim `PublisherAdapter` üzerinden; Faz 2 yalnızca yeni adaptörle, `ContentJob`
      değişmeden eklenebilir. (III)
- [ ] Durum makinesi tanımlı durum ve geçişlerle sınırlı; operatör onayı olmadan toplu render
      başlamıyor. (IV)
- [ ] Bir şubedeki hata diğer şubelerin kuyruğunu durdurmuyor; hata iş kaydına yazılıyor. (IV)
- [ ] Faz 1 bulut depolama veya ücretli SaaS zorunluluğu olmadan Windows'ta yerel çalışıyor. (V)
- [ ] SQLite WAL modu etkin; çıktılar `exports/YYYY-AA-GG/<sube_slug>/` altında medya +
      `caption.txt` + `metadata.json` olarak yazılıyor. (V)
- [ ] Yeni konsept yalnızca manifest + girdi şeması + şablon bileşeni ekleyerek, çekirdek kod
      değişmeden eklenebiliyor. (VI)
- [ ] LLM ve render katmanları mock JSON fixture'larıyla ağsız test edilebiliyor. (VII)
- [ ] Yeni/değişen şablon en uzun şube adı + maksimum uzunlukta Türkçe metinle taşma ve güvenli
      alan testinden geçti. (VII)
- [ ] Üretilen afişler `.specify/memory/visual_qa_rubric.md` kurallarını ve
      `scripts/visual_qa_check.py` denetimini geçti (ölü boşluk yok, iskelet–zemin uyumlu,
      kurum türü/KURS ibaresi okunaklı). (VII)

**Version**: 1.3.0 | **Ratified**: 2026-12-02 | **Last Amended**: 2026-12-16
