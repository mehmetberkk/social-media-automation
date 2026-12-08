# Yerel Dershane İçerik Stüdyosu (Faz 1)

Çok şubeli eğitim kurumları için şube marka izolasyonlu, yapay zekâ metin varyasyonlu ve Remotion tabanlı yerel sosyal medya içerik üretim stüdyosu.

## 1. Kurulum (Windows)

1. **Python sanal ortamını oluşturun ve bağımlılıkları kurun:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
   > Not: `pywebview` kurulamayan ortamlarda uygulama otomatik olarak Microsoft Edge / Google Chrome `--app=` pencere moduna veya varsayılan tarayıcıya düşer.

2. **Remotion render motoru (Node.js) bağımlılıklarını kurun:**
   ```powershell
   cd renderer
   npm install
   cd ..
   ```

3. **`.env` yapılandırmasını oluşturun:**
   `.env.example` dosyasını `.env` olarak kopyalayın ve ihtiyacınıza göre düzenleyin.

## 2. `.env` ile LLM Sağlayıcı Ayarları

Sabit şube marka alanları (logo, renk, resmi ad, telefon, adres) her zaman SQLite veritabanından okunur; LLM yalnızca kampanya metinlerini ve açıklamayı üretir.

- **Çevrimdışı / Ücretsiz Test Modu (Varsayılan):**
  ```env
  STUDIO_LLM_PROVIDER=mock
  ```
- **Google Gemini:**
  ```env
  STUDIO_LLM_PROVIDER=gemini
  STUDIO_LLM_MODEL=gemini-2.0-flash
  STUDIO_LLM_API_KEY=your_api_key
  ```
- **OpenAI / OpenAI-Uyumlu API:**
  ```env
  STUDIO_LLM_PROVIDER=openai_compatible
  STUDIO_LLM_MODEL=gpt-4o-mini
  STUDIO_LLM_API_KEY=your_api_key
  STUDIO_LLM_BASE_URL=https://api.openai.com/v1
  ```
- **Yerel Ollama:**
  ```env
  STUDIO_LLM_PROVIDER=ollama
  STUDIO_LLM_MODEL=qwen2.5:7b
  STUDIO_OLLAMA_BASE_URL=http://localhost:11434
  STUDIO_LLM_TIMEOUT=60
  ```
  > İpucu: Düşük VRAM veya daha hızlı yanıt için `qwen2.5:3b` modelini tercih edebilirsiniz (`ollama pull qwen2.5:7b` veya `ollama pull qwen2.5:3b`). Ollama kapalı veya erişilemezse panel otomatik olarak çevrimdışı manuel metin girişi moduna düşer.

## 3. Uygulamayı Başlatma

- **Tek tıkla masaüstü başlatıcı:** Proje kökündeki `start_studio.bat` dosyasına çift tıklayın.
- **Komut satırı seçenekleri:**
  ```powershell
  .\.venv\Scripts\python.exe -m app.main              # Masaüstü penceresi
  .\.venv\Scripts\python.exe -m app.main --web        # Varsayılan tarayıcıda aç
  .\.venv\Scripts\python.exe -m app.main --no-browser # Yalnızca sunucu
  .\.venv\Scripts\python.exe -m app.main --port 8080  # Özel port (doluysa otomatik boş port seçer)
  ```

Çıktılar tarih ve şube klasörüne göre `exports/YYYY-AA-GG/<sube_slug>/` altında kaydedilir.

## 4. Yeni Konsept Şablonu Ekleme

1. `templates/<konsept_kodu>/template.json` manifest dosyasını oluşturun (`media_type`, `width`, `height`, `renderer_composition_id`, `shared_fields`, `text_fields`, `branch_bindings`).
2. `renderer/src/concepts/` altında karşılık gelen React/Remotion bileşenini yazıp `renderer/src/Root.tsx` içinde kaydedin.
3. Uygulama açılışında `sync_templates()` yeni manifesti otomatik doğrular ve `concept_templates` tablosuna ekler.

## 5. Faz 2 `PublisherAdapter` Geçiş Notu

Faz 1 teslimatı [publisher.py](app/services/publisher.py) içindeki `LocalPanelPublisher` ile yerel `exports/` klasörüne yazım ve operatör onaylı `PAYLASILDI` işaretlemesi yapar. Faz 2'de Instagram Graph API / otomatik paylaşım eklendiğinde çekirdek motor veya rota akışı değiştirilmeden `PublisherAdapter` arayüzünü uygulayan yeni bir adaptör sınıfa enjekte edilir.

## 6. Testler

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```
