"""Uygulama yol sabitleri ve .env tabanlı yapılandırma ayarları."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
EXPORTS_DIR = BASE_DIR / "exports"
TEMPLATES_DIR = BASE_DIR / "templates"
RENDERER_DIR = BASE_DIR / "renderer"
LOGOS_DIR = DATA_DIR / "assets" / "logos"
BACKGROUNDS_DIR = DATA_DIR / "assets" / "backgrounds"
PREVIEWS_DIR = DATA_DIR / "assets" / "previews"
STYLE_REFERENCES_DIR = DATA_DIR / "assets" / "style_references"
AI_DRAFTS_DIR = DATA_DIR / "tmp" / "ai_drafts"
CUSTOM_TEMPLATE_PREVIEWS_DIR = DATA_DIR / "tmp" / "custom_template_previews"
DB_PATH = DATA_DIR / "studio.db"

DEFAULT_GEMINI_TEXT_MODEL = "gemini-2.5-flash"
DEFAULT_GEMINI_IMAGE_MODEL = "gemini-2.5-flash-image"


class Settings(BaseSettings):
    """Ortam değişkenlerinden ve .env dosyasından yüklenen uygulama ayarları."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="STUDIO_",
        extra="ignore",
    )

    env: str = "development"
    db_path: Path = DB_PATH
    exports_dir: Path = EXPORTS_DIR
    llm_provider: Literal[
        "mock", "gemini", "openai_compatible", "openai", "ollama"
    ] = Field(
        default="mock",
        validation_alias=AliasChoices(
            "STUDIO_LLM_PROVIDER", "LLM_PROVIDER", "llm_provider"
        ),
    )
    llm_model: str = Field(
        default="",
        validation_alias=AliasChoices("STUDIO_LLM_MODEL", "LLM_MODEL", "llm_model"),
    )
    llm_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices(
            "STUDIO_LLM_API_KEY", "LLM_API_KEY", "llm_api_key"
        ),
    )
    llm_base_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "STUDIO_LLM_BASE_URL", "LLM_BASE_URL", "llm_base_url"
        ),
    )
    llm_timeout_sec: float = Field(
        default=60.0,
        gt=0,
        validation_alias=AliasChoices(
            "STUDIO_LLM_TIMEOUT",
            "LLM_TIMEOUT",
            "STUDIO_LLM_TIMEOUT_SEC",
            "LLM_TIMEOUT_SEC",
            "llm_timeout_sec",
            "llm_timeout",
        ),
    )
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        validation_alias=AliasChoices(
            "STUDIO_OLLAMA_BASE_URL",
            "OLLAMA_BASE_URL",
            "ollama_base_url",
        ),
    )
    unsplash_access_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices(
            "STUDIO_UNSPLASH_ACCESS_KEY",
            "UNSPLASH_ACCESS_KEY",
            "unsplash_access_key",
        ),
    )
    pixabay_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices(
            "STUDIO_PIXABAY_API_KEY",
            "PIXABAY_API_KEY",
            "pixabay_api_key",
        ),
    )
    stock_search_timeout_sec: float = Field(
        default=10.0,
        gt=0,
        validation_alias=AliasChoices(
            "STUDIO_STOCK_SEARCH_TIMEOUT_SEC",
            "STOCK_SEARCH_TIMEOUT_SEC",
            "stock_search_timeout_sec",
        ),
    )
    stock_max_download_bytes: int = Field(
        default=25 * 1024 * 1024,
        gt=0,
        validation_alias=AliasChoices(
            "STUDIO_STOCK_MAX_DOWNLOAD_BYTES",
            "STOCK_MAX_DOWNLOAD_BYTES",
            "stock_max_download_bytes",
        ),
    )
    ai_drafts_dir: Path = Field(
        default=AI_DRAFTS_DIR,
        validation_alias=AliasChoices(
            "STUDIO_AI_DRAFTS_DIR",
            "AI_DRAFTS_DIR",
            "ai_drafts_dir",
        ),
    )
    gemini_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices(
            "STUDIO_GEMINI_API_KEY",
            "GEMINI_API_KEY",
            "gemini_api_key",
        ),
    )
    google_genai_use_vertexai: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "STUDIO_GOOGLE_GENAI_USE_VERTEXAI",
            "GOOGLE_GENAI_USE_VERTEXAI",
            "google_genai_use_vertexai",
        ),
    )
    google_cloud_project: str = Field(
        default="",
        validation_alias=AliasChoices(
            "STUDIO_GOOGLE_CLOUD_PROJECT",
            "GOOGLE_CLOUD_PROJECT",
            "google_cloud_project",
        ),
    )
    google_cloud_location: str = Field(
        default="us-central1",
        validation_alias=AliasChoices(
            "STUDIO_GOOGLE_CLOUD_LOCATION",
            "GOOGLE_CLOUD_LOCATION",
            "google_cloud_location",
        ),
    )
    gemini_text_model: str = Field(
        default=DEFAULT_GEMINI_TEXT_MODEL,
        validation_alias=AliasChoices(
            "STUDIO_GEMINI_TEXT_MODEL",
            "GEMINI_TEXT_MODEL",
            "gemini_text_model",
        ),
    )
    gemini_image_model: str = Field(
        default=DEFAULT_GEMINI_IMAGE_MODEL,
        validation_alias=AliasChoices(
            "STUDIO_GEMINI_IMAGE_MODEL",
            "GEMINI_IMAGE_MODEL",
            "gemini_image_model",
        ),
    )
    host: str = "127.0.0.1"
    port: int = 8765
    default_ui: Literal["studio", "classic"] = Field(
        default="studio",
        validation_alias=AliasChoices(
            "STUDIO_DEFAULT_UI",
            "DEFAULT_UI",
            "default_ui",
        ),
    )
    render_timeout_seconds: int = 600


@lru_cache
def get_settings() -> Settings:
    """Önbelleklenmiş uygulama ayarları örneğini döndürür."""
    return Settings()


def ensure_directories(settings: Settings | None = None) -> None:
    """Çalışma zamanı için gerekli yerel veri ve çıktı dizinlerini oluşturur."""
    active = settings or get_settings()
    for directory in (
        DATA_DIR,
        LOGOS_DIR,
        BACKGROUNDS_DIR,
        PREVIEWS_DIR,
        STYLE_REFERENCES_DIR,
        CUSTOM_TEMPLATE_PREVIEWS_DIR,
        active.ai_drafts_dir,
        active.db_path.parent,
        active.exports_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)
