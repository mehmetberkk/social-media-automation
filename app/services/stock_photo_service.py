"""Çoklu sağlayıcılı stok fotoğraf arama, önbellekleme, güvenli indirme ve yerel havuz fallback servisi."""

from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import struct
import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, Field, SecretStr

from app import config as app_config
from app.config import Settings, get_settings
from app.db.database import record_status_transition
from app.services import background_pool
from app.services.background_pool import (
    _concept_background_dir,
    list_concept_backgrounds,
)

logger = logging.getLogger(__name__)

MAX_STOCK_CANDIDATES = 50
DEFAULT_SEARCH_TIMEOUT_SEC = 10.0
DEFAULT_MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
CACHE_TTL_HOURS = 24
MAX_REDIRECT_HOPS = 3

ProviderName = Literal["unsplash", "pixabay"]
CandidateProviderName = Literal["unsplash", "pixabay", "local_pool"]
ProviderFilter = Literal["all", "unsplash", "pixabay", "local_pool"]
Orientation = Literal["landscape", "portrait"]
CandidateOrientation = Literal["landscape", "portrait", "square", "unknown"]

PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "unsplash": "Unsplash",
    "pixabay": "Pixabay",
    "local_pool": "Yerel Havuz",
}

ALLOWED_DOWNLOAD_HOSTS: frozenset[str] = frozenset(
    {
        "images.unsplash.com",
        "plus.unsplash.com",
        "unsplash.com",
        "api.unsplash.com",
        "pixabay.com",
        "cdn.pixabay.com",
    }
)
ALLOWED_UNSPLASH_NOTIFY_HOSTS: frozenset[str] = frozenset(
    {
        "api.unsplash.com",
        "unsplash.com",
    }
)

_SECRET_QUERY_PARAMS: frozenset[str] = frozenset(
    {"key", "api_key", "apikey", "client_id", "access_key"}
)
_SECRET_QUERY_RE = re.compile(
    r"([?&](?:key|api_key|apikey|client_id|access_key)=)([^&\s'\"]+)",
    re.IGNORECASE,
)
_SECRET_HEADER_RE = re.compile(
    r"(?i)(Client-ID\s+|Bearer\s+)([^\s'\",;]+)"
)
_SAFE_PHOTO_ID_RE = re.compile(r"[^A-Za-z0-9_-]")
_JPEG_SOF_MARKERS: frozenset[int] = frozenset(
    {
        0xC0,
        0xC1,
        0xC2,
        0xC3,
        0xC5,
        0xC6,
        0xC7,
        0xC9,
        0xCA,
        0xCB,
        0xCD,
        0xCE,
        0xCF,
    }
)

try:
    from PIL import Image as _PILImage
except ImportError:  # pragma: no cover - Pillow opsiyonel yedek kontrolü
    _PILImage = None


class StockPhotoError(Exception):
    """Stok fotoğraf servisi temel hatası."""


class StockProviderError(StockPhotoError):
    """Sağlayıcı araması veya bildirimi sırasında oluşan güvenli hata."""

    def __init__(
        self,
        provider: str,
        reason: Literal[
            "unconfigured",
            "unauthorized",
            "quota",
            "timeout",
            "network",
            "server",
            "invalid_response",
        ],
        message: str,
        *,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.reason = reason
        self.status_code = status_code


class StockCandidateNotFoundError(StockPhotoError):
    """İstenen aday sunucu önbelleğinde veya varlık tablosunda bulunamadığında fırlatılır."""


class StockDownloadError(StockPhotoError):
    """SSRF, boyut sınırı, görsel doğrulama veya indirme hatası."""


def _unwrap_secret(value: str | SecretStr | None) -> str:
    if value is None:
        return ""
    if isinstance(value, SecretStr):
        return value.get_secret_value().strip()
    return str(value).strip()


def _redact_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    """Metin içindeki API anahtarlarını ve kimlik başlıklarını maskeler."""
    redacted = str(text or "")
    for secret in secrets:
        cleaned = str(secret or "").strip()
        if not cleaned:
            continue
        redacted = redacted.replace(cleaned, "[REDACTED]")
        encoded = quote(cleaned, safe="")
        if encoded and encoded != cleaned:
            redacted = redacted.replace(encoded, "[REDACTED]")
    redacted = _SECRET_QUERY_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _SECRET_HEADER_RE.sub(r"\1[REDACTED]", redacted)
    return redacted


def _strip_secret_query_params(url: str) -> str:
    """URL içindeki hassas anahtar sorgu parametrelerini kaldırır."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    if not parts.query:
        return raw
    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _SECRET_QUERY_PARAMS
    ]
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment)
    )


def sanitize_photo_id(photo_id: str) -> str:
    """photo_id değerini Windows/ASCII dosya adı güvenli biçime temizler."""
    cleaned = _SAFE_PHOTO_ID_RE.sub("_", str(photo_id or "").strip())[:120]
    if not cleaned or not re.search(r"[A-Za-z0-9]", cleaned):
        raise ValueError("photo_id geçerli bir ASCII/rakam karakteri içermelidir.")
    return cleaned


def build_stock_filename(provider: str, photo_id: str) -> str:
    """Stok görseli için <provider>_<sanitized_photo_id>.jpg dosya adını üretir."""
    safe_provider = sanitize_photo_id(provider).lower()
    safe_id = sanitize_photo_id(photo_id)
    return f"{safe_provider}_{safe_id}.jpg"


def normalize_search_query(query: str) -> str:
    """Arama terimini önbellek anahtarı için normalize eder."""
    return " ".join(str(query or "").strip().lower().split())


def compute_orientation(width: int, height: int) -> CandidateOrientation:
    """Genişlik ve yüksekliğe göre aday yönelimini döndürür."""
    if width <= 0 or height <= 0:
        return "unknown"
    if width > height:
        return "landscape"
    if height > width:
        return "portrait"
    return "square"


def compute_low_resolution_warning(
    width: int,
    height: int,
    *,
    target_frame_width: int = 1080,
    target_frame_height: int = 1350,
    zoom: float = 1.0,
) -> bool:
    """Fotoğraf mevcut yakınlaştırmada hedef çerçeveyi büyütmeden dolduramıyorsa True döndürür."""
    if width <= 0 or height <= 0:
        return False
    effective_zoom = max(1.0, float(zoom))
    required_w = max(1, int(target_frame_width)) * effective_zoom
    required_h = max(1, int(target_frame_height)) * effective_zoom
    return width < required_w or height < required_h


def resolve_initial_search_query(
    *,
    stock_photo_query: str | None = None,
    generated_props: Mapping[str, Any] | None = None,
    default_stock_queries: Sequence[str] | None = None,
) -> str:
    """FR-005 öncelik sırasıyla başlangıç stok arama terimini çözer (canlı LLM çağrısı yapmaz)."""
    if isinstance(stock_photo_query, str) and stock_photo_query.strip():
        return stock_photo_query.strip()
    if isinstance(generated_props, Mapping):
        suggested = generated_props.get("stock_query_en")
        if isinstance(suggested, str) and suggested.strip():
            return suggested.strip()
    if default_stock_queries:
        for item in default_stock_queries:
            cleaned = str(item or "").strip()
            if cleaned:
                return cleaned
    return ""


class StockPhotoCandidate(BaseModel):
    """Sağlayıcıdan veya yerel havuzdan dönen karusel aday DTO'su.

    download_url ve download_location güvenlik gereği dış JSON serileştirmesinden hariç tutulur;
    yalnızca sunucu tarafındaki önbellek ve indirme işlemlerinde kullanılır.
    """

    provider: CandidateProviderName
    photo_id: str
    preview_url: str
    download_url: str | None = Field(default=None, exclude=True)
    download_location: str | None = Field(default=None, exclude=True)
    photographer_name: str = ""
    photographer_url: str = ""
    source_page_url: str = ""
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    orientation: CandidateOrientation = "unknown"
    local_filename: str | None = None
    is_cached_locally: bool = False
    low_resolution_warning: bool = False

    def to_cache_dict(self) -> dict[str, Any]:
        """Sunucu içi SQLite önbelleği için indirme URL'lerini koruyan tam sözlük döndürür."""
        data = self.model_dump(mode="json")
        data["download_url"] = self.download_url
        data["download_location"] = self.download_location
        return data

    @classmethod
    def from_cache_dict(cls, data: Mapping[str, Any]) -> StockPhotoCandidate:
        """Sunucu içi SQLite önbelleğinden StockPhotoCandidate örneği yükler."""
        return cls.model_validate(dict(data))


class StockSearchResponse(BaseModel):
    """Editör stok arama veya yerel havuz fallback yanıt şeması."""

    mode: Literal["stock", "local_pool", "empty"]
    query: str
    orientation: Orientation
    provider_filter: ProviderFilter = "all"
    available_providers: list[ProviderName] = Field(default_factory=list)
    candidates: list[StockPhotoCandidate] = Field(default_factory=list)
    cache_hit: bool = False
    warnings: list[str] = Field(default_factory=list)
    status_message: str | None = None


class StockPhotoAssetRecord(BaseModel):
    """Yerel diske indirilmiş stok fotoğrafının kalıcı atıf ve bildirim kaydı."""

    id: int | None = None
    provider: ProviderName
    photo_id: str
    concept_code: str
    photographer_name: str = ""
    photographer_url: str = ""
    source_page_url: str = ""
    download_location: str | None = None
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    local_path: str
    downloaded_at: datetime
    pending_notification: bool = False

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> StockPhotoAssetRecord:
        """SQLite satırından StockPhotoAssetRecord oluşturur."""
        raw_dt = row["downloaded_at"]
        downloaded_at = (
            raw_dt
            if isinstance(raw_dt, datetime)
            else datetime.fromisoformat(str(raw_dt))
        )
        return cls(
            id=row["id"],
            provider=row["provider"],
            photo_id=row["photo_id"],
            concept_code=row["concept_code"],
            photographer_name=row["photographer_name"] or "",
            photographer_url=row["photographer_url"] or "",
            source_page_url=row["source_page_url"] or "",
            download_location=row["download_location"],
            width=int(row["width"] or 0),
            height=int(row["height"] or 0),
            local_path=row["local_path"],
            downloaded_at=downloaded_at,
            pending_notification=bool(row["pending_notification"]),
        )


class StockDownloadResult(BaseModel):
    """Stok fotoğraf onay/indirme veya yerel kopya yeniden kullanım sonucu."""

    asset: StockPhotoAssetRecord
    local_path: Path
    reused_local: bool = False
    copied_from_concept: str | None = None
    warnings: list[str] = Field(default_factory=list)


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str.split("%", 1)[0])
    except ValueError:
        return True
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _default_dns_resolver(hostname: str) -> list[str]:
    infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            ips.append(sockaddr[0])
    return ips


def validate_safe_remote_url(
    url: str,
    *,
    allowed_hosts: frozenset[str] = ALLOWED_DOWNLOAD_HOSTS,
    host_resolver: Callable[[str], Iterable[str]] | None = None,
) -> str:
    """SSRF koruması için URL şemasını, izinli host'u ve çözümlenen IP'leri doğrular."""
    raw = str(url or "").strip()
    if not raw:
        raise StockDownloadError("İndirme URL'si boş olamaz.")

    parsed = urlsplit(raw)
    if parsed.scheme.lower() != "https":
        raise StockDownloadError("Güvenlik ihlali: yalnızca HTTPS adreslerine izin verilir.")
    if parsed.username or parsed.password:
        raise StockDownloadError("Güvenlik ihlali: URL içinde kullanıcı bilgisi yasaktır.")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise StockDownloadError("Geçersiz URL: sunucu adı bulunamadı.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise StockDownloadError("Geçersiz URL port numarası.") from exc
    if port is not None and port != 443:
        raise StockDownloadError("Güvenlik ihlali: yalnızca standart 443 HTTPS portu izinlidir.")

    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        raise StockDownloadError("Güvenlik ihlali: ham IP adresine indirme yapılamaz.")

    if hostname not in allowed_hosts:
        raise StockDownloadError(
            f"Güvenlik ihlali: izin verilmeyen uzak sunucu '{hostname}'."
        )

    if host_resolver is not None:
        try:
            resolved_ips = list(host_resolver(hostname))
        except OSError as exc:
            raise StockDownloadError(
                f"Sunucu DNS çözümlemesi başarısız ({hostname}): {exc}"
            ) from exc
        if not resolved_ips:
            raise StockDownloadError(f"Sunucu IP adresi çözümlenemedi ({hostname}).")
        for ip_str in resolved_ips:
            if _is_forbidden_ip(ip_str):
                raise StockDownloadError(
                    f"Güvenlik ihlali: '{hostname}' özel/yerel ağ IP adresine çözümlendi."
                )

    return raw


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[:3] != b"\xff\xd8\xff":
        return None
    idx = 2
    length = len(data)
    while idx < length - 1:
        while idx < length and data[idx] != 0xFF:
            idx += 1
        while idx < length and data[idx] == 0xFF:
            idx += 1
        if idx >= length:
            break
        marker = data[idx]
        idx += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue
        if idx + 2 > length:
            break
        seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
        if seg_len < 2 or idx + seg_len > length:
            break
        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7:
                return None
            height, width = struct.unpack(">HH", data[idx + 3 : idx + 7])
            if width > 0 and height > 0:
                return (width, height)
            return None
        idx += seg_len
    return None


def _parse_png_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    if width > 0 and height > 0:
        return (width, height)
    return None


def _parse_webp_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    chunk_type = data[12:16]
    if chunk_type == b"VP8 " and len(data) >= 30:
        if data[23:26] != b"\x9d\x01\x2a":
            return None
        width = struct.unpack("<H", data[26:28])[0] & 0x3FFF
        height = struct.unpack("<H", data[28:30])[0] & 0x3FFF
        return (width, height) if width > 0 and height > 0 else None
    if chunk_type == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        b1, b2, b3, b4 = data[21:25]
        bits = b1 | (b2 << 8) | (b3 << 16) | (b4 << 24)
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return (width, height) if width > 0 and height > 0 else None
    if chunk_type == b"VP8X" and len(data) >= 30:
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
        return (w, h) if w > 0 and h > 0 else None
    return None


def _parse_image_dimensions_pure_python(data: bytes) -> tuple[int, int] | None:
    if data.startswith(b"\xff\xd8\xff"):
        return _parse_jpeg_dimensions(data)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return _parse_png_dimensions(data)
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _parse_webp_dimensions(data)
    return None


def _has_supported_image_magic(data: bytes) -> bool:
    return bool(
        data.startswith(b"\xff\xd8\xff")
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    )


def validate_image_file(path: Path) -> tuple[int, int]:
    """Dosyanın geçerli bir JPEG/PNG/WebP görseli olduğunu doğrular ve (width, height) döndürür."""
    if not path.is_file():
        raise StockDownloadError(f"Görsel dosyası bulunamadı: '{path}'.")
    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise StockDownloadError(f"Görsel dosyası okunamadı: {exc}") from exc
    if file_size <= 0:
        raise StockDownloadError("İndirilen görsel dosyası boş.")

    try:
        with path.open("rb") as fh:
            header = fh.read(64)
    except OSError as exc:
        raise StockDownloadError(f"Görsel başlığı okunamadı: {exc}") from exc

    if not _has_supported_image_magic(header):
        raise StockDownloadError(
            "İndirilen dosya geçerli bir JPEG, PNG veya WebP görseli değil."
        )

    if _PILImage is not None:
        try:
            with _PILImage.open(path) as img:
                img.verify()
            with _PILImage.open(path) as img:
                img.load()
                width, height = img.size
            if width <= 0 or height <= 0:
                raise StockDownloadError("Görsel boyutları geçersiz.")
            return int(width), int(height)
        except StockDownloadError:
            raise
        except Exception as exc:
            raise StockDownloadError(f"Bozuk veya geçersiz görsel dosyası: {exc}") from exc

    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise StockDownloadError(f"Görsel dosyası okunamadı: {exc}") from exc
    dims = _parse_image_dimensions_pure_python(raw)
    if dims is None:
        raise StockDownloadError("Görsel başlığı çözümlenemedi veya dosya bozuk.")
    return dims


def is_valid_local_image(path: Path) -> bool:
    """Yerel görselin diskte var ve bozuk olmadığını kontrol eder."""
    try:
        validate_image_file(path)
        return True
    except StockDownloadError:
        return False


class StockPhotoProvider(ABC):
    """Sağlayıcıdan bağımsız stok fotoğraf arama ve bildirim adaptörü arayüzü."""

    name: ProviderName

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        """Sağlayıcı API anahtarı yapılandırılmışsa True döndürür."""

    def secret_values(self) -> tuple[str, ...]:
        """Log/hata temizliğinde kullanılacak gizli anahtar değerlerini döndürür."""
        return ()

    @abstractmethod
    def search(
        self,
        query: str,
        *,
        orientation: Orientation,
        per_page: int = MAX_STOCK_CANDIDATES,
        timeout_sec: float = DEFAULT_SEARCH_TIMEOUT_SEC,
    ) -> list[StockPhotoCandidate]:
        """Stok sağlayıcıda yönelime göre fotoğraf arar."""

    def notify_download(
        self,
        download_location: str,
        *,
        timeout_sec: float = DEFAULT_SEARCH_TIMEOUT_SEC,
        host_resolver: Callable[[str], Iterable[str]] | None = None,
    ) -> None:
        """Varsa sağlayıcının indirme bildirim uç noktasını tetikler."""
        return None


def _build_client(
    *,
    client: httpx.Client | None,
    transport: httpx.BaseTransport | None,
    timeout_sec: float,
) -> tuple[httpx.Client, bool]:
    if client is not None:
        return client, False
    kwargs: dict[str, Any] = {"timeout": timeout_sec, "follow_redirects": False}
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.Client(**kwargs), True


def _map_http_status_error(
    provider: str,
    response: httpx.Response,
    secrets: tuple[str, ...],
) -> StockProviderError:
    status = response.status_code
    label = PROVIDER_DISPLAY_NAMES.get(provider, provider)
    body_snippet = _redact_secrets(response.text[:250], secrets)
    rate_remaining = (response.headers.get("X-Ratelimit-Remaining") or "").strip()

    if status == 401:
        return StockProviderError(
            provider,
            "unauthorized",
            f"{label} erişim anahtarı geçersiz veya yetkisiz (HTTP 401).",
            status_code=status,
        )
    if status == 429 or (
        status == 403
        and (
            rate_remaining == "0"
            or "rate" in body_snippet.lower()
            or "limit" in body_snippet.lower()
        )
    ):
        return StockProviderError(
            provider,
            "quota",
            f"{label} kotası doldu (HTTP {status}).",
            status_code=status,
        )
    if status == 403:
        return StockProviderError(
            provider,
            "unauthorized",
            f"{label} erişimi reddedildi (HTTP 403).",
            status_code=status,
        )
    if status >= 500:
        return StockProviderError(
            provider,
            "server",
            f"{label} sunucu hatası (HTTP {status}).",
            status_code=status,
        )
    return StockProviderError(
        provider,
        "invalid_response",
        f"{label} beklenmeyen HTTP yanıtı döndürdü ({status}): {body_snippet}",
        status_code=status,
    )


class UnsplashProvider(StockPhotoProvider):
    """Unsplash REST API stok fotoğraf adaptörü."""

    name: ProviderName = "unsplash"

    def __init__(
        self,
        access_key: str | SecretStr | None = None,
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        base_url: str = "https://api.unsplash.com",
    ) -> None:
        self._access_key = _unwrap_secret(access_key)
        self._client = client
        self._transport = transport
        self._base_url = base_url.rstrip("/")

    def __repr__(self) -> str:
        return f"UnsplashProvider(configured={self.is_configured})"

    @property
    def is_configured(self) -> bool:
        return bool(self._access_key)

    def secret_values(self) -> tuple[str, ...]:
        return (self._access_key,) if self._access_key else ()

    @property
    def uses_custom_http(self) -> bool:
        return self._client is not None or self._transport is not None

    def search(
        self,
        query: str,
        *,
        orientation: Orientation,
        per_page: int = MAX_STOCK_CANDIDATES,
        timeout_sec: float = DEFAULT_SEARCH_TIMEOUT_SEC,
    ) -> list[StockPhotoCandidate]:
        if not self.is_configured:
            raise StockProviderError(
                self.name,
                "unconfigured",
                "Unsplash erişim anahtarı tanımlı değil.",
            )

        client, should_close = _build_client(
            client=self._client,
            transport=self._transport,
            timeout_sec=timeout_sec,
        )
        headers = {
            "Authorization": f"Client-ID {self._access_key}",
            "Accept-Version": "v1",
        }
        params = {
            "query": query,
            "orientation": orientation,
            "per_page": min(max(int(per_page), 1), 30),
            "content_filter": "high",
        }
        try:
            response = client.get(
                f"{self._base_url}/search/photos",
                headers=headers,
                params=params,
                timeout=timeout_sec,
            )
        except httpx.TimeoutException as exc:
            raise StockProviderError(
                self.name,
                "timeout",
                f"Unsplash araması zaman aşımına uğradı: {_redact_secrets(str(exc), self.secret_values())}",
            ) from exc
        except httpx.RequestError as exc:
            raise StockProviderError(
                self.name,
                "network",
                f"Unsplash bağlantı hatası: {_redact_secrets(str(exc), self.secret_values())}",
            ) from exc
        finally:
            if should_close:
                client.close()

        if response.status_code != 200:
            raise _map_http_status_error(self.name, response, self.secret_values())

        try:
            payload = response.json()
        except ValueError as exc:
            raise StockProviderError(
                self.name,
                "invalid_response",
                "Unsplash JSON yanıtı çözümlenemedi.",
            ) from exc

        results = payload.get("results") if isinstance(payload, Mapping) else None
        if not isinstance(results, list):
            raise StockProviderError(
                self.name,
                "invalid_response",
                "Unsplash yanıtında 'results' listesi eksik.",
            )

        candidates: list[StockPhotoCandidate] = []
        for item in results:
            if not isinstance(item, Mapping):
                continue
            photo_id = str(item.get("id") or "").strip()
            urls = item.get("urls") if isinstance(item.get("urls"), Mapping) else {}
            links = item.get("links") if isinstance(item.get("links"), Mapping) else {}
            user = item.get("user") if isinstance(item.get("user"), Mapping) else {}
            user_links = (
                user.get("links") if isinstance(user.get("links"), Mapping) else {}
            )

            preview_url = _strip_secret_query_params(
                str(urls.get("regular") or urls.get("small") or urls.get("full") or "")
            )
            download_url = _strip_secret_query_params(
                str(urls.get("full") or urls.get("raw") or urls.get("regular") or "")
            )
            download_location = _strip_secret_query_params(
                str(links.get("download_location") or "")
            )
            if not photo_id or not preview_url or not download_url:
                continue

            width = max(0, int(item.get("width") or 0))
            height = max(0, int(item.get("height") or 0))
            candidates.append(
                StockPhotoCandidate(
                    provider="unsplash",
                    photo_id=photo_id,
                    preview_url=preview_url,
                    download_url=download_url,
                    download_location=download_location or None,
                    photographer_name=str(user.get("name") or user.get("username") or "").strip(),
                    photographer_url=_strip_secret_query_params(
                        str(user_links.get("html") or "")
                    ),
                    source_page_url=_strip_secret_query_params(
                        str(links.get("html") or "")
                    ),
                    width=width,
                    height=height,
                    orientation=compute_orientation(width, height),
                )
            )
        return candidates

    def notify_download(
        self,
        download_location: str,
        *,
        timeout_sec: float = DEFAULT_SEARCH_TIMEOUT_SEC,
        host_resolver: Callable[[str], Iterable[str]] | None = None,
    ) -> None:
        if not download_location:
            return
        if not self.is_configured:
            raise StockProviderError(
                self.name,
                "unconfigured",
                "Unsplash indirme bildirimi için erişim anahtarı tanımlı değil.",
            )

        safe_url = validate_safe_remote_url(
            download_location,
            allowed_hosts=ALLOWED_UNSPLASH_NOTIFY_HOSTS,
            host_resolver=host_resolver,
        )
        client, should_close = _build_client(
            client=self._client,
            transport=self._transport,
            timeout_sec=timeout_sec,
        )
        headers = {
            "Authorization": f"Client-ID {self._access_key}",
            "Accept-Version": "v1",
        }
        try:
            response = client.get(safe_url, headers=headers, timeout=timeout_sec)
        except httpx.TimeoutException as exc:
            raise StockProviderError(
                self.name,
                "timeout",
                f"Unsplash indirme bildirimi zaman aşımına uğradı: {_redact_secrets(str(exc), self.secret_values())}",
            ) from exc
        except httpx.RequestError as exc:
            raise StockProviderError(
                self.name,
                "network",
                f"Unsplash indirme bildirimi gönderilemedi: {_redact_secrets(str(exc), self.secret_values())}",
            ) from exc
        finally:
            if should_close:
                client.close()

        if response.status_code not in (200, 201, 202, 204):
            raise _map_http_status_error(self.name, response, self.secret_values())


class PixabayProvider(StockPhotoProvider):
    """Pixabay REST API stok fotoğraf adaptörü."""

    name: ProviderName = "pixabay"

    def __init__(
        self,
        api_key: str | SecretStr | None = None,
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        base_url: str = "https://pixabay.com/api/",
    ) -> None:
        self._api_key = _unwrap_secret(api_key)
        self._client = client
        self._transport = transport
        self._base_url = base_url

    def __repr__(self) -> str:
        return f"PixabayProvider(configured={self.is_configured})"

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    def secret_values(self) -> tuple[str, ...]:
        return (self._api_key,) if self._api_key else ()

    @property
    def uses_custom_http(self) -> bool:
        return self._client is not None or self._transport is not None

    def search(
        self,
        query: str,
        *,
        orientation: Orientation,
        per_page: int = MAX_STOCK_CANDIDATES,
        timeout_sec: float = DEFAULT_SEARCH_TIMEOUT_SEC,
    ) -> list[StockPhotoCandidate]:
        if not self.is_configured:
            raise StockProviderError(
                self.name,
                "unconfigured",
                "Pixabay API anahtarı tanımlı değil.",
            )

        pixabay_orientation = "horizontal" if orientation == "landscape" else "vertical"
        client, should_close = _build_client(
            client=self._client,
            transport=self._transport,
            timeout_sec=timeout_sec,
        )
        params = {
            "key": self._api_key,
            "q": query,
            "image_type": "photo",
            "orientation": pixabay_orientation,
            "safesearch": "true",
            "per_page": min(max(int(per_page), 3), 50),
        }
        try:
            response = client.get(
                self._base_url,
                params=params,
                timeout=timeout_sec,
            )
        except httpx.TimeoutException as exc:
            raise StockProviderError(
                self.name,
                "timeout",
                f"Pixabay araması zaman aşımına uğradı: {_redact_secrets(str(exc), self.secret_values())}",
            ) from exc
        except httpx.RequestError as exc:
            raise StockProviderError(
                self.name,
                "network",
                f"Pixabay bağlantı hatası: {_redact_secrets(str(exc), self.secret_values())}",
            ) from exc
        finally:
            if should_close:
                client.close()

        if response.status_code != 200:
            raise _map_http_status_error(self.name, response, self.secret_values())

        try:
            payload = response.json()
        except ValueError as exc:
            raise StockProviderError(
                self.name,
                "invalid_response",
                "Pixabay JSON yanıtı çözümlenemedi.",
            ) from exc

        hits = payload.get("hits") if isinstance(payload, Mapping) else None
        if not isinstance(hits, list):
            raise StockProviderError(
                self.name,
                "invalid_response",
                "Pixabay yanıtında 'hits' listesi eksik.",
            )

        candidates: list[StockPhotoCandidate] = []
        for item in hits:
            if not isinstance(item, Mapping):
                continue
            raw_id = item.get("id")
            photo_id = str(raw_id).strip() if raw_id is not None else ""
            preview_url = _strip_secret_query_params(
                str(item.get("webformatURL") or item.get("previewURL") or "")
            )
            download_url = _strip_secret_query_params(
                str(
                    item.get("fullHDURL")
                    or item.get("largeImageURL")
                    or item.get("webformatURL")
                    or ""
                )
            )
            if not photo_id or not preview_url or not download_url:
                continue

            width = max(0, int(item.get("imageWidth") or item.get("webformatWidth") or 0))
            height = max(0, int(item.get("imageHeight") or item.get("webformatHeight") or 0))
            user_name = str(item.get("user") or "").strip()
            user_id = item.get("user_id")
            if user_name and user_id:
                photographer_url = f"https://pixabay.com/users/{quote(user_name, safe='')}-{user_id}/"
            else:
                photographer_url = _strip_secret_query_params(str(item.get("pageURL") or ""))

            candidates.append(
                StockPhotoCandidate(
                    provider="pixabay",
                    photo_id=photo_id,
                    preview_url=preview_url,
                    download_url=download_url,
                    download_location=None,
                    photographer_name=user_name,
                    photographer_url=photographer_url,
                    source_page_url=_strip_secret_query_params(
                        str(item.get("pageURL") or "")
                    ),
                    width=width,
                    height=height,
                    orientation=compute_orientation(width, height),
                )
            )
        return candidates


def _commit_if_outer_free(conn: sqlite3.Connection, fn: Callable[[], Any]) -> Any:
    if conn.in_transaction:
        return fn()
    with conn:
        return fn()


def _round_robin_merge(
    lists_by_provider: Sequence[tuple[ProviderName, list[StockPhotoCandidate]]],
    *,
    limit: int = MAX_STOCK_CANDIDATES,
) -> list[StockPhotoCandidate]:
    merged: list[StockPhotoCandidate] = []
    seen: set[tuple[str, str]] = set()
    indices = [0] * len(lists_by_provider)

    while len(merged) < limit:
        progressed = False
        for i, (_, items) in enumerate(lists_by_provider):
            while indices[i] < len(items):
                candidate = items[indices[i]]
                indices[i] += 1
                key = (candidate.provider, candidate.photo_id)
                if key in seen:
                    continue
                seen.add(key)
                merged.append(candidate)
                progressed = True
                break
            if len(merged) >= limit:
                break
        if not progressed:
            break
    return merged


def _format_provider_failure_warning(err: StockProviderError) -> str:
    label = PROVIDER_DISPLAY_NAMES.get(err.provider, err.provider)
    if err.reason == "quota":
        return f"{label} kotası doldu."
    if err.reason == "unauthorized":
        return f"{label} erişim anahtarı geçersiz veya yetkisiz."
    if err.reason == "timeout":
        return f"{label} araması 10 saniye içinde yanıt vermedi."
    if err.reason == "network":
        return f"{label} bağlantısı kurulamadı (internet yok veya sunucu erişilemez)."
    if err.reason == "server":
        return f"{label} sunucu hatası verdi."
    return str(err)


def _build_local_fallback_message(errors: Sequence[StockProviderError]) -> str:
    if not errors:
        return "Stok fotoğraf anahtarı tanımlı değil – yerel havuz kullanılıyor."
    reasons = {err.reason for err in errors}
    if reasons == {"quota"}:
        return "Stok fotoğraf sağlayıcı kotası doldu – yerel havuz kullanılıyor."
    if reasons == {"timeout"}:
        return "Stok sağlayıcılar 10 saniye içinde yanıt vermedi – yerel havuz kullanılıyor."
    if reasons <= {"unauthorized"}:
        return "Stok fotoğraf erişim anahtarı geçersiz – yerel havuz kullanılıyor."
    if reasons <= {"network", "timeout"}:
        return "İnternet bağlantısı yok veya sağlayıcılara erişilemedi – yerel havuz kullanılıyor."
    details = " ".join(_format_provider_failure_warning(err) for err in errors)
    return f"{details} Yerel havuz kullanılıyor."


class StockPhotoService:
    """Çoklu sağlayıcılı stok arama, 24 saatlik önbellek, SSRF korumalı indirme ve yerel fallback servisi."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        providers: Sequence[StockPhotoProvider] | None = None,
        backgrounds_dir: Path | None = None,
        download_client: httpx.Client | None = None,
        download_transport: httpx.BaseTransport | None = None,
        host_resolver: Callable[[str], Iterable[str]] | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._backgrounds_dir = backgrounds_dir
        self._download_client = download_client
        self._download_transport = download_transport
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._timeout_sec = float(
            getattr(self._settings, "stock_search_timeout_sec", DEFAULT_SEARCH_TIMEOUT_SEC)
        )
        self._max_download_bytes = int(
            getattr(self._settings, "stock_max_download_bytes", DEFAULT_MAX_DOWNLOAD_BYTES)
        )

        if providers is not None:
            provider_list = list(providers)
        else:
            provider_list = [
                UnsplashProvider(self._settings.unsplash_access_key),
                PixabayProvider(self._settings.pixabay_api_key),
            ]
        self._providers: dict[ProviderName, StockPhotoProvider] = {
            p.name: p for p in provider_list
        }

        uses_mock_http = (
            download_client is not None
            or download_transport is not None
            or any(
                getattr(p, "uses_custom_http", False) for p in self._providers.values()
            )
        )
        if host_resolver is not None:
            self._host_resolver: Callable[[str], Iterable[str]] | None = host_resolver
        elif uses_mock_http:
            self._host_resolver = None
        else:
            self._host_resolver = _default_dns_resolver

    def _all_secrets(self) -> tuple[str, ...]:
        secrets: list[str] = []
        for provider in self._providers.values():
            secrets.extend(provider.secret_values())
        return tuple(s for s in secrets if s)

    def redact(self, text: str) -> str:
        """Bilinen tüm sağlayıcı anahtarlarını metinden maskeler."""
        return _redact_secrets(text, self._all_secrets())

    def available_providers(self) -> list[ProviderName]:
        """Anahtarı tanımlı kullanılabilir sağlayıcı kodlarını sıralı döndürür."""
        return [
            name
            for name, provider in self._providers.items()
            if provider.is_configured
        ]

    def resolve_initial_query(
        self,
        *,
        stock_photo_query: str | None = None,
        generated_props: Mapping[str, Any] | None = None,
        default_stock_queries: Sequence[str] | None = None,
    ) -> str:
        """FR-005 öncelik sırasıyla başlangıç arama terimini döndürür."""
        return resolve_initial_search_query(
            stock_photo_query=stock_photo_query,
            generated_props=generated_props,
            default_stock_queries=default_stock_queries,
        )

    def _build_local_pool_candidates(
        self,
        concept_code: str,
        *,
        job_id: int | None,
    ) -> list[StockPhotoCandidate]:
        files = list_concept_backgrounds(
            concept_code,
            backgrounds_dir=self._backgrounds_dir,
        )
        candidates: list[StockPhotoCandidate] = []
        for file_path in files:
            try:
                width, height = validate_image_file(file_path)
            except StockDownloadError:
                continue
            if job_id is not None:
                preview_url = (
                    f"/api/jobs/{job_id}/asset?kind=pool&filename={quote(file_path.name)}"
                )
            else:
                preview_url = str(file_path)
            candidates.append(
                StockPhotoCandidate(
                    provider="local_pool",
                    photo_id=file_path.name,
                    preview_url=preview_url,
                    download_url=None,
                    download_location=None,
                    photographer_name="Yerel Arka Plan Havuzu",
                    photographer_url="",
                    source_page_url="",
                    width=width,
                    height=height,
                    orientation=compute_orientation(width, height),
                    local_filename=file_path.name,
                    is_cached_locally=True,
                    low_resolution_warning=False,
                )
            )
        return candidates

    def _build_local_fallback_response(
        self,
        *,
        concept_code: str,
        query: str,
        orientation: Orientation,
        provider_filter: ProviderFilter,
        available: list[ProviderName],
        job_id: int | None,
        status_message: str,
        warnings: list[str] | None = None,
    ) -> StockSearchResponse:
        pool_candidates = self._build_local_pool_candidates(
            concept_code,
            job_id=job_id,
        )
        if pool_candidates:
            return StockSearchResponse(
                mode="local_pool",
                query=query,
                orientation=orientation,
                provider_filter=provider_filter,
                available_providers=available,
                candidates=pool_candidates,
                cache_hit=False,
                warnings=list(warnings or []),
                status_message=status_message,
            )
        return StockSearchResponse(
            mode="empty",
            query=query,
            orientation=orientation,
            provider_filter=provider_filter,
            available_providers=available,
            candidates=[],
            cache_hit=False,
            warnings=list(warnings or []),
            status_message=f"{status_message} Kullanılabilir stok veya yerel havuz görseli yok.",
        )

    def _read_search_cache(
        self,
        conn: sqlite3.Connection,
        *,
        provider: ProviderName,
        normalized_query: str,
        orientation: Orientation,
        now: datetime,
    ) -> list[StockPhotoCandidate] | None:
        row = conn.execute(
            """
            SELECT results_json, expires_at
            FROM stock_search_cache
            WHERE provider = ? AND normalized_query = ? AND orientation = ?
            """,
            (provider, normalized_query, orientation),
        ).fetchone()
        if row is None:
            return None
        try:
            expires_at = datetime.fromisoformat(str(row["expires_at"]))
        except ValueError:
            return None
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        now_utc = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        if expires_at <= now_utc:
            return None
        try:
            raw_list = json.loads(row["results_json"])
        except (TypeError, ValueError):
            return None
        if not isinstance(raw_list, list):
            return None
        return [
            StockPhotoCandidate.from_cache_dict(item)
            for item in raw_list
            if isinstance(item, Mapping)
        ]

    def _write_search_cache(
        self,
        conn: sqlite3.Connection,
        *,
        provider: ProviderName,
        normalized_query: str,
        orientation: Orientation,
        candidates: Sequence[StockPhotoCandidate],
        now: datetime,
    ) -> None:
        now_utc = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        expires_at = now_utc + timedelta(hours=CACHE_TTL_HOURS)
        payload = json.dumps(
            [c.to_cache_dict() for c in candidates],
            ensure_ascii=False,
        )

        def _upsert() -> None:
            conn.execute(
                """
                INSERT INTO stock_search_cache (
                    provider, normalized_query, orientation, results_json, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider, normalized_query, orientation) DO UPDATE SET
                    results_json = excluded.results_json,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (
                    provider,
                    normalized_query,
                    orientation,
                    payload,
                    now_utc.isoformat(),
                    expires_at.isoformat(),
                ),
            )

        _commit_if_outer_free(conn, _upsert)

    def _find_cached_candidate(
        self,
        conn: sqlite3.Connection,
        *,
        provider: ProviderName,
        photo_id: str,
    ) -> StockPhotoCandidate | None:
        rows = conn.execute(
            """
            SELECT results_json
            FROM stock_search_cache
            WHERE provider = ?
            ORDER BY id DESC
            """,
            (provider,),
        ).fetchall()
        for row in rows:
            try:
                items = json.loads(row["results_json"])
            except (TypeError, ValueError):
                continue
            if not isinstance(items, list):
                continue
            for item in items:
                if (
                    isinstance(item, Mapping)
                    and str(item.get("photo_id") or "") == photo_id
                ):
                    return StockPhotoCandidate.from_cache_dict(item)
        return None

    def _enrich_candidates(
        self,
        conn: sqlite3.Connection,
        *,
        concept_code: str,
        candidates: list[StockPhotoCandidate],
        target_frame_width: int,
        target_frame_height: int,
        zoom: float,
    ) -> list[StockPhotoCandidate]:
        enriched: list[StockPhotoCandidate] = []
        for candidate in candidates:
            low_res = compute_low_resolution_warning(
                candidate.width,
                candidate.height,
                target_frame_width=target_frame_width,
                target_frame_height=target_frame_height,
                zoom=zoom,
            )
            local_filename = candidate.local_filename
            is_cached = candidate.is_cached_locally
            if candidate.provider in ("unsplash", "pixabay"):
                row = conn.execute(
                    """
                    SELECT local_path
                    FROM stock_photo_assets
                    WHERE provider = ? AND photo_id = ? AND concept_code = ?
                    """,
                    (candidate.provider, candidate.photo_id, concept_code),
                ).fetchone()
                if row is not None:
                    local_path = Path(str(row["local_path"]))
                    if is_valid_local_image(local_path):
                        local_filename = local_path.name
                        is_cached = True
            enriched.append(
                candidate.model_copy(
                    update={
                        "low_resolution_warning": low_res,
                        "local_filename": local_filename,
                        "is_cached_locally": is_cached,
                    }
                )
            )
        return enriched

    def retry_pending_notifications(
        self,
        conn: sqlite3.Connection,
        *,
        exclude_asset_id: int | None = None,
    ) -> list[str]:
        """Bekleyen Unsplash download_location bildirimlerini yeniden dener."""
        unsplash = self._providers.get("unsplash")
        if unsplash is None or not unsplash.is_configured:
            return []

        rows = conn.execute(
            """
            SELECT *
            FROM stock_photo_assets
            WHERE provider = 'unsplash'
              AND pending_notification = 1
              AND download_location IS NOT NULL
              AND download_location != ''
            ORDER BY id ASC
            """
        ).fetchall()

        warnings: list[str] = []
        for row in rows:
            record = StockPhotoAssetRecord.from_row(row)
            if exclude_asset_id is not None and record.id == exclude_asset_id:
                continue
            if not record.download_location:
                continue
            try:
                unsplash.notify_download(
                    record.download_location,
                    timeout_sec=self._timeout_sec,
                    host_resolver=self._host_resolver,
                )
            except (StockProviderError, StockDownloadError) as exc:
                safe_msg = self.redact(str(exc))
                logger.warning(
                    "Bekleyen Unsplash indirme bildirimi başarısız (photo_id=%s): %s",
                    record.photo_id,
                    safe_msg,
                )
                warnings.append(
                    f"Unsplash indirme bildirimi yeniden denenemedi ({record.photo_id}): {safe_msg}"
                )
            else:
                def _clear() -> None:
                    conn.execute(
                        "UPDATE stock_photo_assets SET pending_notification = 0 WHERE id = ?",
                        (record.id,),
                    )

                _commit_if_outer_free(conn, _clear)
        return warnings

    def search(
        self,
        conn: sqlite3.Connection,
        *,
        concept_code: str,
        query: str,
        orientation: Orientation = "portrait",
        provider_filter: ProviderFilter = "all",
        job_id: int | None = None,
        target_frame_width: int = 1080,
        target_frame_height: int = 1350,
        zoom: float = 1.0,
        force_refresh: bool = False,
    ) -> StockSearchResponse:
        """Stok sağlayıcılarda arama yapar; önbellek, birleştirme ve yerel havuz fallback uygular."""
        retry_warnings = self.retry_pending_notifications(conn)
        available = self.available_providers()
        cleaned_query = str(query or "").strip()
        normalized_query = normalize_search_query(cleaned_query)

        if provider_filter == "local_pool":
            return self._build_local_fallback_response(
                concept_code=concept_code,
                query=cleaned_query,
                orientation=orientation,
                provider_filter="local_pool",
                available=available,
                job_id=job_id,
                status_message="Yerel havuz görselleri listeleniyor.",
                warnings=retry_warnings,
            )

        if provider_filter == "all":
            target_providers = list(available)
        elif provider_filter in available:
            target_providers = [provider_filter]
        else:
            target_providers = []

        if not available or not target_providers:
            if provider_filter != "all" and available:
                msg = (
                    f"{PROVIDER_DISPLAY_NAMES.get(provider_filter, provider_filter)} "
                    "anahtarı tanımlı değil – yerel havuz kullanılıyor."
                )
            else:
                msg = "Stok fotoğraf anahtarı tanımlı değil – yerel havuz kullanılıyor."
            return self._build_local_fallback_response(
                concept_code=concept_code,
                query=cleaned_query,
                orientation=orientation,
                provider_filter=provider_filter,
                available=available,
                job_id=job_id,
                status_message=msg,
                warnings=retry_warnings,
            )

        if not normalized_query:
            return self._build_local_fallback_response(
                concept_code=concept_code,
                query=cleaned_query,
                orientation=orientation,
                provider_filter=provider_filter,
                available=available,
                job_id=job_id,
                status_message="Arama terimi boş – yerel havuz kullanılıyor.",
                warnings=retry_warnings,
            )

        now = self._now_fn()
        results_by_provider: dict[ProviderName, list[StockPhotoCandidate]] = {}
        cache_hits_by_provider: dict[ProviderName, bool] = {}
        uncached_providers: list[ProviderName] = []

        for prov_name in target_providers:
            if not force_refresh:
                cached = self._read_search_cache(
                    conn,
                    provider=prov_name,
                    normalized_query=normalized_query,
                    orientation=orientation,
                    now=now,
                )
                if cached is not None:
                    results_by_provider[prov_name] = cached
                    cache_hits_by_provider[prov_name] = True
                    continue
            uncached_providers.append(prov_name)

        errors: list[StockProviderError] = []
        if uncached_providers:
            executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=len(uncached_providers)
            )
            future_map: dict[concurrent.futures.Future[list[StockPhotoCandidate]], ProviderName] = {
                executor.submit(
                    self._providers[prov_name].search,
                    cleaned_query,
                    orientation=orientation,
                    per_page=MAX_STOCK_CANDIDATES,
                    timeout_sec=self._timeout_sec,
                ): prov_name
                for prov_name in uncached_providers
            }
            done, not_done = concurrent.futures.wait(
                future_map.keys(),
                timeout=self._timeout_sec,
            )
            executor.shutdown(wait=False, cancel_futures=True)

            for fut in not_done:
                prov_name = future_map[fut]
                fut.cancel()
                errors.append(
                    StockProviderError(
                        prov_name,
                        "timeout",
                        f"{PROVIDER_DISPLAY_NAMES.get(prov_name, prov_name)} araması 10 saniye sınırını aştı.",
                    )
                )

            for fut in done:
                prov_name = future_map[fut]
                try:
                    fetched = fut.result()
                except StockProviderError as exc:
                    errors.append(exc)
                except Exception as exc:  # pragma: no cover - savunma katmanı
                    errors.append(
                        StockProviderError(
                            prov_name,
                            "network",
                            self.redact(f"{prov_name} beklenmeyen hata: {exc}"),
                        )
                    )
                else:
                    results_by_provider[prov_name] = fetched
                    cache_hits_by_provider[prov_name] = False
                    self._write_search_cache(
                        conn,
                        provider=prov_name,
                        normalized_query=normalized_query,
                        orientation=orientation,
                        candidates=fetched,
                        now=now,
                    )

        if not results_by_provider:
            fallback_msg = _build_local_fallback_message(errors)
            return self._build_local_fallback_response(
                concept_code=concept_code,
                query=cleaned_query,
                orientation=orientation,
                provider_filter=provider_filter,
                available=available,
                job_id=job_id,
                status_message=fallback_msg,
                warnings=retry_warnings,
            )

        warnings = list(retry_warnings)
        if errors:
            working_labels = ", ".join(
                PROVIDER_DISPLAY_NAMES.get(p, p)
                for p in target_providers
                if p in results_by_provider
            )
            for err in errors:
                base_warn = _format_provider_failure_warning(err).rstrip(".")
                warnings.append(
                    f"{base_warn} — {working_labels} sonuçları gösteriliyor."
                )

        ordered_lists = [
            (prov_name, results_by_provider[prov_name])
            for prov_name in target_providers
            if prov_name in results_by_provider
        ]
        merged = _round_robin_merge(ordered_lists, limit=MAX_STOCK_CANDIDATES)
        enriched = self._enrich_candidates(
            conn,
            concept_code=concept_code,
            candidates=merged,
            target_frame_width=target_frame_width,
            target_frame_height=target_frame_height,
            zoom=zoom,
        )

        all_cached = bool(results_by_provider) and all(
            cache_hits_by_provider.get(p, False) for p in results_by_provider
        )
        status_message = (
            "Arama sonucu bulunamadı."
            if not enriched
            else None
        )
        return StockSearchResponse(
            mode="stock",
            query=cleaned_query,
            orientation=orientation,
            provider_filter=provider_filter,
            available_providers=available,
            candidates=enriched,
            cache_hit=all_cached,
            warnings=warnings,
            status_message=status_message,
        )

    def _upsert_asset_record(
        self,
        conn: sqlite3.Connection,
        *,
        provider: ProviderName,
        photo_id: str,
        concept_code: str,
        photographer_name: str,
        photographer_url: str,
        source_page_url: str,
        download_location: str | None,
        width: int,
        height: int,
        local_path: Path,
        downloaded_at: datetime,
        pending_notification: bool,
    ) -> StockPhotoAssetRecord:
        now_iso = downloaded_at.isoformat()

        def _write() -> None:
            conn.execute(
                """
                INSERT INTO stock_photo_assets (
                    provider, photo_id, concept_code,
                    photographer_name, photographer_url, source_page_url,
                    download_location, width, height, local_path,
                    downloaded_at, pending_notification
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider, photo_id, concept_code) DO UPDATE SET
                    photographer_name = excluded.photographer_name,
                    photographer_url = excluded.photographer_url,
                    source_page_url = excluded.source_page_url,
                    download_location = excluded.download_location,
                    width = excluded.width,
                    height = excluded.height,
                    local_path = excluded.local_path,
                    downloaded_at = excluded.downloaded_at,
                    pending_notification = excluded.pending_notification
                """,
                (
                    provider,
                    photo_id,
                    concept_code,
                    photographer_name,
                    photographer_url,
                    source_page_url,
                    download_location,
                    width,
                    height,
                    str(local_path),
                    now_iso,
                    1 if pending_notification else 0,
                ),
            )

        _commit_if_outer_free(conn, _write)
        row = conn.execute(
            """
            SELECT *
            FROM stock_photo_assets
            WHERE provider = ? AND photo_id = ? AND concept_code = ?
            """,
            (provider, photo_id, concept_code),
        ).fetchone()
        assert row is not None
        return StockPhotoAssetRecord.from_row(row)

    def _trigger_unsplash_notification(
        self,
        conn: sqlite3.Connection,
        *,
        asset: StockPhotoAssetRecord,
        job_id: int | None,
    ) -> tuple[StockPhotoAssetRecord, list[str]]:
        if asset.provider != "unsplash" or not asset.download_location:
            return asset, []

        unsplash = self._providers.get("unsplash")
        warning_msg: str | None = None
        if unsplash is None or not unsplash.is_configured:
            warning_msg = "Unsplash indirme bildirimi gönderilemedi (anahtar tanımlı değil); bekleyen kuyruğa alındı."
        else:
            try:
                unsplash.notify_download(
                    asset.download_location,
                    timeout_sec=self._timeout_sec,
                    host_resolver=self._host_resolver,
                )
            except (StockProviderError, StockDownloadError) as exc:
                safe_reason = self.redact(str(exc))
                warning_msg = (
                    f"Unsplash indirme bildirimi başarısız oldu ({safe_reason}); "
                    "sonraki işlemde yeniden denenecek."
                )

        if warning_msg is None:
            if asset.pending_notification and asset.id is not None:
                def _clear() -> None:
                    conn.execute(
                        "UPDATE stock_photo_assets SET pending_notification = 0 WHERE id = ?",
                        (asset.id,),
                    )

                _commit_if_outer_free(conn, _clear)
                asset = asset.model_copy(update={"pending_notification": False})
            return asset, []

        def _mark_pending() -> None:
            if asset.id is not None:
                conn.execute(
                    "UPDATE stock_photo_assets SET pending_notification = 1 WHERE id = ?",
                    (asset.id,),
                )
            if job_id is not None:
                job_row = conn.execute(
                    "SELECT status FROM content_jobs WHERE id = ?",
                    (job_id,),
                ).fetchone()
                if job_row is not None:
                    record_status_transition(
                        conn,
                        job_id=job_id,
                        from_status=str(job_row["status"]),
                        to_status=str(job_row["status"]),
                        actor="system",
                        note=warning_msg,
                    )

        _commit_if_outer_free(conn, _mark_pending)
        return asset.model_copy(update={"pending_notification": True}), [warning_msg]

    def _download_streaming_to_target(
        self,
        *,
        download_url: str,
        target_path: Path,
        concept_dir: Path,
    ) -> tuple[int, int]:
        concept_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = concept_dir / f".{target_path.name}.{uuid.uuid4().hex}.tmp"
        current_url = validate_safe_remote_url(
            download_url,
            allowed_hosts=ALLOWED_DOWNLOAD_HOSTS,
            host_resolver=self._host_resolver,
        )

        client, should_close = _build_client(
            client=self._download_client,
            transport=self._download_transport,
            timeout_sec=self._timeout_sec,
        )
        try:
            for hop in range(MAX_REDIRECT_HOPS + 1):
                with client.stream(
                    "GET",
                    current_url,
                    timeout=self._timeout_sec,
                ) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("Location") or ""
                        if not location or hop >= MAX_REDIRECT_HOPS:
                            raise StockDownloadError(
                                "İndirme yönlendirmesi geçersiz veya sınır aşıldı."
                            )
                        current_url = validate_safe_remote_url(
                            location,
                            allowed_hosts=ALLOWED_DOWNLOAD_HOSTS,
                            host_resolver=self._host_resolver,
                        )
                        continue

                    if response.status_code != 200:
                        raise StockDownloadError(
                            f"Fotoğraf indirilemedi (HTTP {response.status_code})."
                        )

                    content_length_raw = response.headers.get("Content-Length")
                    if content_length_raw:
                        try:
                            declared_size = int(content_length_raw)
                        except ValueError:
                            declared_size = 0
                        if declared_size > self._max_download_bytes:
                            raise StockDownloadError(
                                f"Fotoğraf boyutu azami sınırı ({self._max_download_bytes} bayt) aşıyor."
                            )

                    written = 0
                    with tmp_path.open("wb") as fh:
                        for chunk in response.iter_bytes(chunk_size=65536):
                            if not chunk:
                                continue
                            written += len(chunk)
                            if written > self._max_download_bytes:
                                raise StockDownloadError(
                                    f"İndirilen dosya azami boyut sınırını ({self._max_download_bytes} bayt) aşıyor."
                                )
                            fh.write(chunk)

                    width, height = validate_image_file(tmp_path)
                    os.replace(tmp_path, target_path)
                    return width, height

            raise StockDownloadError("İndirme yönlendirme sınırı aşıldı.")
        except StockDownloadError:
            raise
        except httpx.TimeoutException as exc:
            raise StockDownloadError(
                self.redact(f"Fotoğraf indirme zaman aşımına uğradı: {exc}")
            ) from exc
        except httpx.RequestError as exc:
            raise StockDownloadError(
                self.redact(f"Fotoğraf indirilemedi: {exc}")
            ) from exc
        except OSError as exc:
            raise StockDownloadError(f"Yerel dosya yazma hatası: {exc}") from exc
        finally:
            if should_close:
                client.close()
            tmp_path.unlink(missing_ok=True)

    def download_or_reuse(
        self,
        conn: sqlite3.Connection,
        *,
        provider: ProviderName,
        photo_id: str,
        concept_code: str,
        job_id: int | None = None,
    ) -> StockDownloadResult:
        """Adayı sunucu önbelleğinden doğrulayarak indirir veya mevcut yerel kopyayı bağlar."""
        if provider not in ("unsplash", "pixabay"):
            raise ValueError(f"Geçersiz stok sağlayıcı: '{provider}'.")

        concept_dir = _concept_background_dir(concept_code, self._backgrounds_dir)
        if concept_dir is None:
            raise ValueError(f"Geçersiz konsept kodu: '{concept_code}'.")
        concept_dir_resolved = concept_dir.resolve()
        filename = build_stock_filename(provider, photo_id)
        target_path = (concept_dir_resolved / filename).resolve()
        if not target_path.is_relative_to(concept_dir_resolved):
            raise StockDownloadError("Geçersiz hedef dosya yolu.")

        now = self._now_fn()
        now_utc = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)

        # 1. Aynı konseptte geçerli yerel kopya kontrolü
        same_row = conn.execute(
            """
            SELECT *
            FROM stock_photo_assets
            WHERE provider = ? AND photo_id = ? AND concept_code = ?
            """,
            (provider, photo_id, concept_code),
        ).fetchone()
        if same_row is not None:
            existing_asset = StockPhotoAssetRecord.from_row(same_row)
            existing_path = Path(existing_asset.local_path)
            if is_valid_local_image(existing_path):
                updated_asset, notify_warnings = self._trigger_unsplash_notification(
                    conn,
                    asset=existing_asset,
                    job_id=job_id,
                )
                retry_warnings = self.retry_pending_notifications(
                    conn,
                    exclude_asset_id=updated_asset.id,
                )
                return StockDownloadResult(
                    asset=updated_asset,
                    local_path=existing_path.resolve(),
                    reused_local=True,
                    copied_from_concept=None,
                    warnings=[*notify_warnings, *retry_warnings],
                )

        # 2. Konseptler arası tekilleştirme (SC-006): başka bir konseptteki geçerli kopyayı ağsız kopyala
        other_rows = conn.execute(
            """
            SELECT *
            FROM stock_photo_assets
            WHERE provider = ? AND photo_id = ? AND concept_code != ?
            ORDER BY id DESC
            """,
            (provider, photo_id, concept_code),
        ).fetchall()
        for row in other_rows:
            source_asset = StockPhotoAssetRecord.from_row(row)
            source_path = Path(source_asset.local_path)
            if not is_valid_local_image(source_path):
                continue
            concept_dir_resolved.mkdir(parents=True, exist_ok=True)
            tmp_copy = concept_dir_resolved / f".{filename}.{uuid.uuid4().hex}.tmp"
            try:
                shutil.copyfile(source_path, tmp_copy)
                width, height = validate_image_file(tmp_copy)
                os.replace(tmp_copy, target_path)
            finally:
                tmp_copy.unlink(missing_ok=True)

            copied_asset = self._upsert_asset_record(
                conn,
                provider=provider,
                photo_id=photo_id,
                concept_code=concept_code,
                photographer_name=source_asset.photographer_name,
                photographer_url=source_asset.photographer_url,
                source_page_url=source_asset.source_page_url,
                download_location=source_asset.download_location,
                width=width or source_asset.width,
                height=height or source_asset.height,
                local_path=target_path,
                downloaded_at=now_utc,
                pending_notification=False,
            )
            updated_asset, notify_warnings = self._trigger_unsplash_notification(
                conn,
                asset=copied_asset,
                job_id=job_id,
            )
            retry_warnings = self.retry_pending_notifications(
                conn,
                exclude_asset_id=updated_asset.id,
            )
            return StockDownloadResult(
                asset=updated_asset,
                local_path=target_path,
                reused_local=True,
                copied_from_concept=source_asset.concept_code,
                warnings=[*notify_warnings, *retry_warnings],
            )

        # 3. SSRF koruması: yalnızca sunucu önbelleğindeki bilinen aday indirilebilir
        candidate = self._find_cached_candidate(
            conn,
            provider=provider,
            photo_id=photo_id,
        )
        if candidate is None or not candidate.download_url:
            raise StockCandidateNotFoundError(
                f"Stok fotoğraf adayı sunucu önbelleğinde bulunamadı ({provider}:{photo_id}). "
                "Lütfen önce arama yapın."
            )

        width, height = self._download_streaming_to_target(
            download_url=candidate.download_url,
            target_path=target_path,
            concept_dir=concept_dir_resolved,
        )
        final_width = candidate.width if candidate.width > 0 else width
        final_height = candidate.height if candidate.height > 0 else height

        saved_asset = self._upsert_asset_record(
            conn,
            provider=provider,
            photo_id=photo_id,
            concept_code=concept_code,
            photographer_name=candidate.photographer_name,
            photographer_url=candidate.photographer_url,
            source_page_url=candidate.source_page_url,
            download_location=candidate.download_location,
            width=final_width,
            height=final_height,
            local_path=target_path,
            downloaded_at=now_utc,
            pending_notification=False,
        )
        updated_asset, notify_warnings = self._trigger_unsplash_notification(
            conn,
            asset=saved_asset,
            job_id=job_id,
        )
        retry_warnings = self.retry_pending_notifications(
            conn,
            exclude_asset_id=updated_asset.id,
        )
        return StockDownloadResult(
            asset=updated_asset,
            local_path=target_path,
            reused_local=False,
            copied_from_concept=None,
            warnings=[*notify_warnings, *retry_warnings],
        )

    def get_asset_by_local_path(
        self,
        conn: sqlite3.Connection,
        local_path: Path | str,
    ) -> StockPhotoAssetRecord | None:
        """Yerel dosya yolundan stok fotoğraf atıf kaydını döndürür."""
        raw = str(local_path or "").strip()
        if not raw:
            return None
        candidates = [raw]
        try:
            resolved = str(Path(raw).resolve())
            if resolved not in candidates:
                candidates.append(resolved)
        except OSError:
            pass
        for path_str in candidates:
            row = conn.execute(
                "SELECT * FROM stock_photo_assets WHERE local_path = ? ORDER BY id DESC LIMIT 1",
                (path_str,),
            ).fetchone()
            if row is not None:
                return StockPhotoAssetRecord.from_row(row)
        return None
