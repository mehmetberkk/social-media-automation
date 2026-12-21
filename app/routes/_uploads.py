"""Yüklenen logo ve kampanya varlıklarını güvenli biçimde diske kaydeden yardımcılar."""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

LOGO_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg"})
VIDEO_OVERLAY_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".webm"})
CAMPAIGN_ASSET_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".webm", ".mp3", ".wav", ".aac"}
)


class UploadValidationError(ValueError):
    """Yüklenen dosya uzantısı, boyutu veya hedef yolu geçersiz olduğunda fırlatılır."""


def has_uploaded_file(upload: UploadFile | None) -> bool:
    """Form alanından gerçek bir dosya seçilip seçilmediğini döndürür."""
    return upload is not None and bool(upload.filename and upload.filename.strip())


async def save_upload_file(
    upload: UploadFile,
    target_dir: Path,
    *,
    prefix: str,
    allowed_extensions: frozenset[str] | set[str],
    base_dir: Path | None = None,
) -> str:
    """Yüklenen dosyayı uzantı ve yol güvenliği kontrolleriyle hedef dizine kaydeder."""
    if not upload.filename or not upload.filename.strip():
        raise UploadValidationError("Yüklenen dosya adı boş olamaz.")

    raw_name = upload.filename.replace("\\", "/")
    if ".." in Path(raw_name).parts or "\x00" in upload.filename:
        raise UploadValidationError("Güvenlik nedeniyle geçersiz dosya adı reddedildi.")

    ext = Path(raw_name).suffix.lower()
    if ext not in allowed_extensions:
        allowed_text = ", ".join(sorted(allowed_extensions))
        raise UploadValidationError(
            f"Desteklenmeyen dosya uzantısı '{ext or '(yok)'}'. İzin verilenler: {allowed_text}"
        )

    content = await upload.read()
    if not content:
        raise UploadValidationError(f"Yüklenen dosya boş: '{upload.filename}'.")

    safe_prefix = re.sub(r"[^a-z0-9_-]+", "_", prefix.lower()).strip("_") or "file"
    filename = f"{safe_prefix}_{uuid4().hex[:8]}{ext}"

    resolved_dir = target_dir.resolve()
    resolved_dir.mkdir(parents=True, exist_ok=True)
    dest = (resolved_dir / filename).resolve()
    if not dest.is_relative_to(resolved_dir):
        raise UploadValidationError("Güvenlik nedeniyle hedef dosya yolu reddedildi.")

    dest.write_bytes(content)

    if base_dir is not None:
        resolved_base = base_dir.resolve()
        if dest.is_relative_to(resolved_base):
            return dest.relative_to(resolved_base).as_posix()
    return str(dest)
