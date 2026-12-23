"""React Stüdyo arayüzü (/studio) için JSON API v1 katmanı."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile as StarletteUploadFile

from app import config as app_config
from app.db.models import (
    BranchAccount,
    BranchMode,
    CampaignBatch,
    ContentJob,
    JobStatus,
    LayoutOverrides,
    MediaType,
    VALID_BRANCH_MODES,
    parse_layout_overrides,
)
from app.routes._uploads import UploadValidationError, has_uploaded_file
from app.routes.batches import (
    BatchFormValidationError,
    _compute_queue_summary,
    _default_shared_params,
    _load_batch_and_manifest,
    _load_batch_jobs,
    apply_batch_job_save,
    create_batch_and_generate,
    parse_batch_shared_params,
    perform_approve_all_batch_jobs,
    perform_approve_all_batch_jobs_detailed,
    perform_enqueue_batch_jobs,
    perform_regenerate_job,
    perform_retry_batch_job,
    propagate_logo_only_text_to_batch,
    validate_editor_text_edit,
)
from app.routes.branches import (
    _extract_submitted_values,
    create_branch_from_form,
    format_branch_validation_error,
    perform_toggle_branch_active,
    update_branch_from_form,
)
from app.routes.dashboard import (
    _ERROR_STATUSES,
    _PENDING_STATUSES,
    _PUBLISHED_STATUSES,
    _load_card_item,
    perform_approve_job,
    perform_mark_published,
    perform_retry_render,
    perform_revise_job,
    query_dashboard_cards,
    resolve_job_folder_target,
)
from app.services import (
    art_direction_service,
    background_pool,
    custom_template_service,
    deletion_service,
    style_reference_service,
    vision_layout_service,
    visual_qa_service,
)
from app.services.background_pool import (
    VALID_BACKGROUND_EXTENSIONS,
    bind_manual_background_for_job,
    is_background_compatible_with_variant,
    list_concept_backgrounds,
    parse_background_preset,
)
from app.services.media_probe import (
    MediaProbeError,
    compute_reel_duration_frames,
    generate_synthetic_vertical_video,
)
from app.services.render_worker import (
    RenderError,
    _merge_recipe_defaults_into_shared_params,
    extract_manual_background_value,
    is_agency_poster_template,
    resolve_agency_modes,
)
from app.services.export_service import (
    ExportError,
    ExportJobRecord,
    build_distribution_zip,
    cleanup_temp_file,
    compact_date_str,
    sanitize_archive_segment,
)
from app.services.variation_agent import build_brand_props
from app.services.google_ai_service import (
    GoogleAIConfigError,
    GoogleAIDraftNotFoundError,
    GoogleAIExternalError,
    GoogleAIValidationError,
    edit_background_draft,
    generate_background_candidates,
    get_ai_status,
    resolve_draft_path,
    save_draft_to_pool,
)
from app.services.branch_service import (
    BranchConflictError,
    BranchNotFoundError,
    BranchServiceError,
    get_branch,
    list_branches,
    validate_branch_for_generation,
    validate_branch_profile,
    validate_branches_for_batch,
)
from app.services.template_registry import (
    ConceptManifest,
    RegisteredConceptTemplate,
    TemplateActivationError,
    TemplateNotFoundError,
    approve_and_activate_template,
    get_default_safe_zone,
    get_template,
    is_template_selectable_for_batch,
    list_templates,
    parse_template_manifest,
)
from app.web_app import (
    AppContext,
    _guess_media_type,
    get_ctx,
    is_video_path,
    open_db,
    status_label,
)

router = APIRouter(prefix="/api/v1", tags=["api_v1"])

_MAX_BACKGROUND_BYTES = 15 * 1024 * 1024
_VALID_PREVIEW_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".mp4"}
)
_CONCEPT_CODE_RE = re.compile(r"^[a-z0-9_]+$")
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]+")
_TR_ASCII_MAP = str.maketrans(
    {
        "ç": "c",
        "Ç": "C",
        "ğ": "g",
        "Ğ": "G",
        "ı": "i",
        "İ": "I",
        "ö": "o",
        "Ö": "O",
        "ş": "s",
        "Ş": "S",
        "ü": "u",
        "Ü": "U",
    }
)


class BatchJobSaveRequest(BaseModel):
    """Parti ekranı üzerinden metin ve caption kaydetme isteği."""

    text_fields: dict[str, Any] = Field(default_factory=dict)
    caption: str | None = None
    apply_to_batch: bool = True


class BatchEnqueueRequest(BaseModel):
    """Partide seçili veya tüm hazır işleri kuyruğa alma isteği."""

    job_ids: list[int] = Field(default_factory=list)


class BatchJobRetryRequest(BaseModel):
    """Tek işi yeniden render kuyruğuna alma ve opsiyonel AI arka plan yenileme isteği."""

    regenerate_background: bool = False
    apply_to_batch: bool = True


class BatchJobRegenerateRequest(BaseModel):
    """Tek işi veya logo_only partisini yeniden metin üretimine alma isteği."""

    apply_to_batch: bool = True


class BulkDeleteJobsRequest(BaseModel):
    """Birden fazla işi tek işlemde silme isteği."""

    job_ids: list[int] = Field(default_factory=list)
    force: bool = False


class BulkDeleteTemplatesRequest(BaseModel):
    """Birden fazla şablonu tek işlemde silme isteği."""

    concept_codes: list[str] = Field(default_factory=list)
    cascade: bool = False
    force: bool = False


class BackgroundDeleteRequest(BaseModel):
    """Havuz görselini göreli yol ile silme isteği."""

    path: str = ""


class SamplePreviewRequest(BaseModel):
    """Şablon örnek prova üretim isteği (tümü opsiyonel)."""

    theme: Literal["navy", "yellow", "light"] = "navy"
    overlay_mode: Literal["themed", "clean"] | None = None


class DesignTemplateDraftRequest(BaseModel):
    """Özel şablon AI/Mock tasarım taslağı ve tek cümlelik revize isteği."""

    name: str = Field(..., min_length=1, max_length=120)
    format: Literal["POST", "REELS"] = "POST"
    engine_preference: Literal[
        "auto", "ai_full_art", "vision_layout", "structured_card", "video_overlay"
    ] = "auto"
    brief_tr: str = Field(..., min_length=5, max_length=2000)
    lock_brand_palette: bool = True
    footer_style: Literal[
        "centered_emblem", "minimal_transparent", "floating_pill", "solid_bar"
    ] = "centered_emblem"
    style_reference_ids: list[str] = Field(default_factory=list, max_length=3)
    current_recipe: dict[str, Any] | None = None
    revision_note: str | None = None

    @field_validator("name", "brief_tr", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class PreviewTemplateDraftRequest(BaseModel):
    """Adım 2 reçete örnek prova üretim isteği."""

    name: str = "Özel Şablon"
    brief_tr: str = ""
    recipe: dict[str, Any]
    sample_values: dict[str, Any] = Field(default_factory=dict)
    revision_note: str | None = None


class PreviewTemplateEditRequest(BaseModel):
    """Adım 2 prova görseli bölgesel AI düzenleme isteği."""

    preview_image_path: str = Field(..., min_length=1)
    recipe: dict[str, Any]
    edit_instruction_tr: str = Field(..., min_length=3, max_length=1000)
    region_box: custom_template_service.PreviewRegionBox | None = None
    name: str = "Özel Şablon"
    sample_values: dict[str, Any] = Field(default_factory=dict)

    @field_validator("preview_image_path", "edit_instruction_tr", mode="before")
    @classmethod
    def _strip_fields(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class PreviewTemplateReframeRequest(BaseModel):
    """Adım 2 prova görseli $0 anlık kadraj ve konum kaydırma isteği."""

    preview_image_path: str = Field(..., min_length=1)
    recipe: dict[str, Any]
    scale: float = Field(default=1.0, ge=1.0, le=1.6)
    offset_x: float = Field(default=0.0, ge=-40.0, le=40.0)
    offset_y: float = Field(default=0.0, ge=-40.0, le=40.0)
    name: str = "Özel Şablon"
    sample_values: dict[str, Any] = Field(default_factory=dict)

    @field_validator("preview_image_path", mode="before")
    @classmethod
    def _strip_path(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class CreateCustomTemplateRequest(BaseModel):
    """Yeni özel şablon kalıcı kayıt isteği."""

    name: str = Field(..., min_length=1, max_length=120)
    brief_tr: str = Field(..., min_length=5, max_length=2000)
    recipe: dict[str, Any]
    preview_filename: str | None = None
    activate_immediately: bool = True

    @field_validator("name", "brief_tr", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class UpdateCustomTemplateRequest(BaseModel):
    """Mevcut özel şablon güncelleme isteği."""

    name: str = Field(..., min_length=1, max_length=120)
    brief_tr: str = Field(..., min_length=5, max_length=2000)
    recipe: dict[str, Any]
    preview_filename: str | None = None
    activate_immediately: bool | None = None

    @field_validator("name", "brief_tr", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class DuplicateTemplateRequest(BaseModel):
    """Yerleşik veya özel şablonu kopyalama isteği."""

    name: str | None = None
    activate_immediately: bool = False


class ReelJobSettingsRequest(BaseModel):
    """Reels/video iş kartı üzerinden tema, giydirme ve havuz görseli güncelleme isteği."""

    theme_variant: Literal["navy", "yellow", "light"] | None = None
    overlay_mode: Literal["themed", "clean"] | None = None
    logo_tone: Literal["auto", "light", "dark"] | None = None
    font_preset: Literal["modern", "poster", "editorial"] | None = None
    selected_local_filename: str | None = None
    overlay_style: Literal["minimal_bottom", "top_title_and_bottom", "frame_band"] | None = None
    include_outro: bool | None = None
    keep_original_audio: bool | None = None
    auto_hide_top_title: bool | None = None
    enqueue: bool = False


def _iso_or_none(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _serialize_dashboard_job(
    item: dict[str, Any],
    *,
    editor_enabled_by_code: dict[str, bool] | None = None,
) -> dict[str, Any]:
    job: ContentJob = item["job"]
    concept_code = str(item["concept_code"])
    media_type_raw = (
        item["media_type"].value
        if isinstance(item["media_type"], MediaType)
        else str(item["media_type"])
    )
    is_editor = (
        editor_enabled_by_code.get(concept_code, media_type_raw == MediaType.POST.value)
        if editor_enabled_by_code is not None
        else media_type_raw == MediaType.POST.value
    )
    has_media = bool(job.output_media_path and job.output_media_path.strip())
    return {
        "id": job.id,
        "batch_id": job.batch_id,
        "branch_id": job.branch_id,
        "branch_name": item["branch_display_name"],
        "branch_display_name": item["branch_display_name"],
        "branch_handle": item["branch_handle"],
        "branch_slug": item["branch_slug"],
        "concept_code": concept_code,
        "concept_name": item["concept_name"],
        "media_type": media_type_raw,
        "target_date": str(item["target_date"]),
        "status": job.status.value,
        "status_label": status_label(job.status),
        "text_fields": dict(job.text_fields or {}),
        "caption": job.caption or "",
        "hashtags": list(job.hashtags or []),
        "media_url": f"/jobs/{job.id}/media" if has_media else None,
        "download_url": f"/jobs/{job.id}/media?download=1" if has_media else None,
        "editor_url": f"/jobs/{job.id}/editor" if is_editor else None,
        "is_video": is_video_path(job.output_media_path),
        "error_message": job.error_message,
        "published_at": _iso_or_none(job.published_at),
        "created_at": _iso_or_none(job.created_at),
        "updated_at": _iso_or_none(job.updated_at),
    }


def _editor_enabled_map(conn: sqlite3.Connection) -> dict[str, bool]:
    mapping: dict[str, bool] = {}
    for tpl in list_templates(conn, active_only=False):
        try:
            mapping[tpl.code] = parse_template_manifest(tpl).is_editor_enabled
        except Exception:
            mapping[tpl.code] = False
    return mapping


def _serialize_branch(branch: BranchAccount, ctx: AppContext) -> dict[str, Any]:
    validation = validate_branch_profile(branch, base_dir=ctx.base_dir)
    return {
        "id": branch.id,
        "slug": branch.slug,
        "handle": branch.handle,
        "ig_handle": branch.ig_handle,
        "display_name": branch.display_name,
        "city": branch.city,
        "district": branch.district,
        "phone": branch.phone,
        "phone_primary": branch.phone_primary,
        "phone_secondary": branch.phone_secondary,
        "address": branch.address,
        "application_url": branch.application_url,
        "brand_tagline": branch.brand_tagline,
        "primary_color": branch.primary_color,
        "secondary_color": branch.secondary_color,
        "font_family": branch.font_family,
        "tone_notes": branch.tone_notes,
        "default_hashtags": list(branch.default_hashtags or []),
        "is_active": branch.is_active,
        "logo_url": (
            f"/branches/{branch.id}/logo/light"
            if branch.logo_path and branch.logo_path.strip()
            else None
        ),
        "logo_dark_url": (
            f"/branches/{branch.id}/logo/dark"
            if branch.logo_dark_path and branch.logo_dark_path.strip()
            else None
        ),
        "validation": validation.model_dump(mode="json"),
        "warnings": list(validation.errors),
        "missing_fields": list(validation.missing_fields),
        "created_at": _iso_or_none(branch.created_at),
        "updated_at": _iso_or_none(branch.updated_at),
    }


def _validate_concept_code_path(concept_code: str) -> str:
    cleaned = str(concept_code or "").strip()
    if not cleaned or not _CONCEPT_CODE_RE.match(cleaned):
        raise HTTPException(
            status_code=403,
            detail=f"Geçersiz konsept kodu: '{concept_code}'.",
        )
    return cleaned


def _resolve_background_target(
    ctx: AppContext,
    concept_code: str,
    filename: str,
) -> Path:
    clean_code = _validate_concept_code_path(concept_code)
    raw_name = str(filename or "").strip()
    if (
        not raw_name
        or "\x00" in raw_name
        or "/" in raw_name
        or "\\" in raw_name
        or ".." in raw_name
        or raw_name in (".", "..")
    ):
        raise HTTPException(status_code=403, detail="Geçersiz dosya yolu.")

    backgrounds_root = ctx.backgrounds_dir.resolve()
    concept_root = (backgrounds_root / clean_code).resolve()
    if not concept_root.is_relative_to(backgrounds_root) or concept_root.parent != backgrounds_root:
        raise HTTPException(status_code=403, detail="Yetkisiz konsept dizini.")

    candidate = (concept_root / raw_name).resolve()
    if not candidate.is_relative_to(concept_root) or candidate.parent != concept_root:
        raise HTTPException(status_code=403, detail="Yetkisiz dosya yolu.")
    return candidate


def _serialize_background_item(concept_code: str, path: Path) -> dict[str, Any]:
    return {
        "filename": path.name,
        "url": f"/api/v1/backgrounds/{quote(concept_code)}/{quote(path.name)}",
        "size_bytes": path.stat().st_size,
        "preset": parse_background_preset(path.name),
    }


def _sanitize_background_filename(original_name: str) -> tuple[str, str]:
    base_name = Path(str(original_name or "").replace("\\", "/")).name.strip()
    ext = Path(base_name).suffix.lower()
    if ext not in VALID_BACKGROUND_EXTENSIONS:
        allowed = ", ".join(sorted(VALID_BACKGROUND_EXTENSIONS))
        raise HTTPException(
            status_code=422,
            detail=f"Desteklenmeyen dosya uzantısı '{ext or '(yok)'}'. Yalnızca {allowed} yüklenebilir.",
        )

    raw_stem = Path(base_name).stem.translate(_TR_ASCII_MAP)
    ascii_stem = (
        unicodedata.normalize("NFKD", raw_stem)
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    cleaned_stem = _SAFE_STEM_RE.sub("_", ascii_stem)
    cleaned_stem = re.sub(r"_+", "_", cleaned_stem).strip("._-")
    if not cleaned_stem:
        cleaned_stem = "background"
    return cleaned_stem[:80], ext


def _template_aspect_ratio(manifest: ConceptManifest) -> str:
    if manifest.media_type in (
        MediaType.REELS,
        MediaType.VIDEO_STORY,
        MediaType.STATIC_STORY,
    ) or (manifest.width > 0 and manifest.height / manifest.width >= 1.5):
        return "9:16"
    return "4:5"


def _resolve_preview_target(
    ctx: AppContext,
    concept_code: str,
    filename: str,
) -> Path:
    clean_code = _validate_concept_code_path(concept_code)
    raw_name = str(filename or "").strip()
    if (
        not raw_name
        or "\x00" in raw_name
        or "/" in raw_name
        or "\\" in raw_name
        or ".." in raw_name
        or raw_name in (".", "..")
    ):
        raise HTTPException(status_code=403, detail="Geçersiz önizleme dosya yolu.")

    previews_root = ctx.previews_dir.resolve()
    concept_root = (previews_root / clean_code).resolve()
    if not concept_root.is_relative_to(previews_root) or concept_root.parent != previews_root:
        raise HTTPException(status_code=403, detail="Yetkisiz önizleme konsept dizini.")

    candidate = (concept_root / raw_name).resolve()
    if not candidate.is_relative_to(concept_root) or candidate.parent != concept_root:
        raise HTTPException(status_code=403, detail="Yetkisiz önizleme dosya yolu.")
    return candidate


def _find_sample_preview_urls(
    ctx: AppContext,
    concept_code: str,
    media_type: MediaType,
) -> tuple[str | None, str | None]:
    concept_dir = (ctx.previews_dir / concept_code).resolve()
    if not concept_dir.is_dir():
        return None, None
    is_video_tpl = media_type in (MediaType.REELS, MediaType.VIDEO_STORY)
    if is_video_tpl:
        poster = concept_dir / "poster.jpg"
        video = concept_dir / "sample.mp4"
        poster_url = (
            f"/api/v1/previews/{quote(concept_code)}/poster.jpg"
            if poster.is_file() and poster.stat().st_size > 0
            else None
        )
        video_url = (
            f"/api/v1/previews/{quote(concept_code)}/sample.mp4"
            if video.is_file() and video.stat().st_size > 0
            else None
        )
        return poster_url, video_url

    sample_jpg = concept_dir / "sample.jpg"
    sample_url = (
        f"/api/v1/previews/{quote(concept_code)}/sample.jpg"
        if sample_jpg.is_file() and sample_jpg.stat().st_size > 0
        else None
    )
    return sample_url, None


def _resolve_template_preview_url(
    conn: sqlite3.Connection,
    ctx: AppContext,
    concept_code: str,
    pool_files: list[Path],
    sample_preview_url: str | None = None,
) -> str | None:
    if sample_preview_url:
        return sample_preview_url
    if pool_files:
        return f"/api/v1/backgrounds/{quote(concept_code)}/{quote(pool_files[0].name)}"

    row = conn.execute(
        """
        SELECT cj.id
        FROM content_jobs cj
        JOIN campaign_batches cb ON cb.id = cj.batch_id
        WHERE cb.concept_code = ?
          AND cj.output_media_path IS NOT NULL
          AND TRIM(cj.output_media_path) != ''
        ORDER BY cj.updated_at DESC, cj.id DESC
        LIMIT 1
        """,
        (concept_code,),
    ).fetchone()
    if row is not None:
        return f"/jobs/{int(row['id'])}/media"
    return None


def _resolve_custom_preview_fallback_url(
    ctx: AppContext,
    tpl: RegisteredConceptTemplate,
) -> str | None:
    raw = (tpl.preview_image_path or "").strip()
    if not raw:
        return None
    raw_path = Path(raw)
    previews_root = ctx.previews_dir.resolve()
    by_name = (previews_root / tpl.code / raw_path.name).resolve()
    if by_name.is_file() and by_name.stat().st_size > 0 and by_name.is_relative_to(previews_root):
        return f"/api/v1/previews/{quote(tpl.code)}/{quote(by_name.name)}"

    candidate = (raw_path if raw_path.is_absolute() else (ctx.base_dir / raw_path)).resolve()
    if not candidate.is_file() or candidate.stat().st_size == 0:
        return None
    if candidate.is_relative_to(previews_root):
        return f"/api/v1/previews/{quote(tpl.code)}/{quote(candidate.name)}"
    custom_tmp_root = ctx.custom_template_previews_dir.resolve()
    if candidate.is_relative_to(custom_tmp_root):
        return f"/api/v1/templates/custom-previews/{quote(candidate.name)}"
    bg_root = ctx.backgrounds_dir.resolve()
    if candidate.is_relative_to(bg_root):
        return f"/api/v1/backgrounds/{quote(tpl.code)}/{quote(candidate.name)}"
    return None


def _serialize_template(
    conn: sqlite3.Connection,
    ctx: AppContext,
    tpl: RegisteredConceptTemplate,
) -> dict[str, Any]:
    manifest = parse_template_manifest(tpl)
    safe_zone = manifest.safe_zone or get_default_safe_zone(manifest.media_type)
    pool_files = list_concept_backgrounds(tpl.code, backgrounds_dir=ctx.backgrounds_dir)
    sample_preview_url, sample_video_url = _find_sample_preview_urls(
        ctx, tpl.code, manifest.media_type
    )
    fallback_sample_url = sample_preview_url or _resolve_custom_preview_fallback_url(ctx, tpl)
    preview_url = _resolve_template_preview_url(
        conn, ctx, tpl.code, pool_files, sample_preview_url=fallback_sample_url
    )
    return {
        "code": tpl.code,
        "name": tpl.name,
        "origin": tpl.origin,
        "render_engine": tpl.render_engine,
        "recipe": tpl.recipe,
        "brief_tr": tpl.brief_tr,
        "preview_image_path": tpl.preview_image_path,
        "linked_batches_count": tpl.linked_batches_count,
        "linked_jobs_count": tpl.linked_jobs_count,
        "format": manifest.media_type.value,
        "media_type": manifest.media_type.value,
        "aspect_ratio": _template_aspect_ratio(manifest),
        "width": manifest.width,
        "height": manifest.height,
        "duration_seconds": tpl.duration_seconds,
        "fps": tpl.fps,
        "version": tpl.version,
        "description": manifest.description,
        "safe_zone": safe_zone.model_dump(mode="json"),
        "is_active": tpl.is_active,
        "visual_approved": tpl.visual_approved,
        "overflow_validated": tpl.overflow_validated,
        "is_deleted": tpl.is_deleted,
        "deleted_at": _iso_or_none(tpl.deleted_at),
        "is_selectable": is_template_selectable_for_batch(tpl),
        "is_editor_enabled": manifest.is_editor_enabled,
        "approved_at": _iso_or_none(tpl.visual_approved_at),
        "text_field_specs": [f.model_dump(mode="json") for f in manifest.text_fields],
        "shared_field_specs": [f.model_dump(mode="json") for f in manifest.shared_fields],
        "required_brand_fields": list(manifest.branch_bindings),
        "pool_count": len(pool_files),
        "preview_url": preview_url,
        "sample_preview_url": fallback_sample_url,
        "sample_video_url": sample_video_url,
    }


def _parse_qa_report(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return visual_qa_service.normalize_report_issues(parsed) if isinstance(parsed, dict) else None


def _serialize_batch_job(
    job: ContentJob,
    branch: BranchAccount,
    manifest: ConceptManifest,
    batch: CampaignBatch,
    ctx: AppContext,
) -> dict[str, Any]:
    has_media = bool(job.output_media_path and job.output_media_path.strip())
    gen_check = validate_branch_for_generation(
        branch,
        manifest,
        shared_params=batch.shared_params,
        base_dir=ctx.base_dir,
    )
    warnings: list[str] = list(gen_check.warnings)
    prop_warnings = job.generated_props.get("warnings")
    if isinstance(prop_warnings, list):
        for w in prop_warnings:
            w_str = str(w).strip()
            if w_str and w_str not in warnings:
                warnings.append(w_str)

    try:
        parsed_overrides = json.loads(job.layout_overrides_json or "{}")
        if not isinstance(parsed_overrides, dict):
            parsed_overrides = {}
    except json.JSONDecodeError:
        parsed_overrides = {}

    bg_filename = (
        Path(job.background_image_path).name
        if isinstance(job.background_image_path, str) and job.background_image_path.strip()
        else None
    )

    effective_shared = (
        job.generated_props.get("shared_params")
        if isinstance(job.generated_props.get("shared_params"), dict)
        else batch.shared_params
    )
    reel_overlay_settings: dict[str, Any] | None = None
    if manifest.media_type == MediaType.REELS:
        reel_overlay_settings = {
            "overlay_style": str(effective_shared.get("overlay_style") or "minimal_bottom"),
            "include_outro": bool(effective_shared.get("include_outro", True)),
            "keep_original_audio": bool(effective_shared.get("keep_original_audio", True)),
            "auto_hide_top_title": bool(effective_shared.get("auto_hide_top_title", True)),
            "source_video_path": str(effective_shared.get("source_video_path") or ""),
            "source_video_duration_seconds": effective_shared.get("source_video_duration_seconds"),
            "duration_frames": effective_shared.get("duration_frames"),
        }

    return {
        "id": job.id,
        "batch_id": job.batch_id,
        "branch_id": job.branch_id,
        "branch_name": branch.display_name,
        "branch_handle": branch.handle,
        "branch_slug": branch.slug,
        "status": job.status.value,
        "status_label": status_label(job.status),
        "text_fields": dict(job.text_fields or {}),
        "caption": job.caption or "",
        "hashtags": list(job.hashtags or []),
        "media_url": f"/jobs/{job.id}/media" if has_media else None,
        "download_url": f"/jobs/{job.id}/media?download=1" if has_media else None,
        "editor_url": f"/jobs/{job.id}/editor" if manifest.is_editor_enabled else None,
        "background_image_path": job.background_image_path,
        "background_filename": bg_filename,
        "layout_overrides": parsed_overrides,
        "reel_overlay_settings": reel_overlay_settings,
        "is_video": is_video_path(job.output_media_path),
        "warnings": warnings,
        "error_message": job.error_message,
        "visual_qa_status": job.visual_qa_status,
        "visual_qa_report": _parse_qa_report(job.visual_qa_report_json),
        "visual_qa_retry_count": job.visual_qa_retry_count,
        "published_at": _iso_or_none(job.published_at),
        "created_at": _iso_or_none(job.created_at),
        "updated_at": _iso_or_none(job.updated_at),
    }


def _build_batch_detail_payload(
    conn: sqlite3.Connection,
    ctx: AppContext,
    batch_id: int,
) -> dict[str, Any]:
    batch, template, manifest = _load_batch_and_manifest(conn, batch_id)
    job_items = _load_batch_jobs(conn, batch_id)
    summary = _compute_queue_summary(job_items)
    serialized_jobs = [
        _serialize_batch_job(item["job"], item["branch"], manifest, batch, ctx)
        for item in job_items
    ]
    return {
        "batch": {
            "id": batch.id,
            "concept_code": batch.concept_code,
            "concept_name": template.name,
            "concept_version": batch.concept_version,
            "media_type": manifest.media_type.value,
            "target_date": str(batch.target_date),
            "branch_mode": batch.branch_mode,
            "shared_params": dict(batch.shared_params or {}),
            "created_at": _iso_or_none(batch.created_at),
        },
        "template": {
            "code": template.code,
            "name": template.name,
            "format": manifest.media_type.value,
            "width": manifest.width,
            "height": manifest.height,
            "is_editor_enabled": manifest.is_editor_enabled,
            "render_engine": getattr(template, "render_engine", None),
            "recipe": getattr(template, "recipe", None),
            "text_field_specs": [f.model_dump(mode="json") for f in manifest.text_fields],
            "shared_field_specs": [f.model_dump(mode="json") for f in manifest.shared_fields],
            "caption_rules": manifest.caption_rules.model_dump(mode="json"),
        },
        "queue_summary": summary,
        "jobs": serialized_jobs,
    }


# ---------------------------------------------------------------------------
# 1. Dağıtım Panosu ve İş Aksiyonları
# ---------------------------------------------------------------------------


def _parse_dashboard_filters(
    *,
    date: str | None,
    all_dates: bool,
    branch_id: str | None,
    concept_code: str | None,
    status: str,
) -> tuple[str | None, int | None, str | None, str, str]:
    """Dashboard ve dashboard/export.zip için ortak filtre doğrulama yardımcısı."""
    today_iso = date_type_today().isoformat()
    if all_dates:
        effective_date: str | None = None
    elif date is None or not date.strip():
        effective_date = today_iso
    elif date.strip().lower() == "all":
        effective_date = None
    else:
        try:
            effective_date = date_from_iso(date.strip()).isoformat()
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Geçersiz tarih formatı: '{date}'. YYYY-MM-DD bekleniyor.",
            ) from exc

    parsed_branch_id: int | None = None
    if branch_id is not None and branch_id.strip():
        try:
            parsed_branch_id = int(branch_id.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Geçersiz şube kimliği (branch_id): '{branch_id}'.",
            ) from exc

    cleaned_concept = (
        concept_code.strip() if concept_code and concept_code.strip() else None
    )
    raw_status = (status or "all").strip()
    lower_status = raw_status.lower()
    valid_job_statuses = {s.value for s in JobStatus}
    if lower_status in ("all", "pending", "published", "error"):
        cleaned_status = lower_status
    elif raw_status in valid_job_statuses:
        cleaned_status = raw_status
    else:
        raise HTTPException(
            status_code=422,
            detail=f"Geçersiz durum filtresi: '{status}'.",
        )

    return effective_date, parsed_branch_id, cleaned_concept, cleaned_status, today_iso


@router.get("/dashboard")
def api_get_dashboard(
    date: str | None = Query(default=None),
    all_dates: bool = Query(default=False),
    branch_id: str | None = Query(default=None),
    concept_code: str | None = Query(default=None),
    status: str = Query(default="all"),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Dağıtım panosu iş listesini, filtre seçeneklerini ve özet sayaçları JSON döndürür."""
    (
        effective_date,
        parsed_branch_id,
        cleaned_concept,
        cleaned_status,
        today_iso,
    ) = _parse_dashboard_filters(
        date=date,
        all_dates=all_dates,
        branch_id=branch_id,
        concept_code=concept_code,
        status=status,
    )

    with open_db(ctx) as conn:
        cards = query_dashboard_cards(
            conn,
            effective_date=effective_date,
            branch_id=parsed_branch_id,
            concept_code=cleaned_concept,
            status=cleaned_status,
        )
        branches = list_branches(conn, active_only=False)
        templates = list_templates(conn, active_only=False)
        editor_map = _editor_enabled_map(conn)

    serialized_jobs = [
        _serialize_dashboard_job(item, editor_enabled_by_code=editor_map)
        for item in cards
    ]
    pending_count = sum(1 for item in cards if item["job"].status.value in _PENDING_STATUSES)
    published_count = sum(1 for item in cards if item["job"].status.value in _PUBLISHED_STATUSES)
    error_count = sum(1 for item in cards if item["job"].status.value in _ERROR_STATUSES)
    rendered_count = sum(1 for item in cards if item["job"].status == JobStatus.RENDER_EDILDI)
    approved_count = sum(1 for item in cards if item["job"].status == JobStatus.ONAYLANDI)
    revision_count = sum(1 for item in cards if item["job"].status == JobStatus.REVIZE_GEREKLI)

    return JSONResponse(
        content={
            "filters": {
                "date": effective_date,
                "all_dates": all_dates or effective_date is None,
                "branch_id": parsed_branch_id,
                "concept_code": cleaned_concept,
                "status": cleaned_status,
                "today": today_iso,
            },
            "summary": {
                "total": len(cards),
                "pending": pending_count,
                "rendered": rendered_count,
                "approved": approved_count,
                "published": published_count,
                "revision": revision_count,
                "error": error_count,
            },
            "filter_options": {
                "branches": [
                    {
                        "id": b.id,
                        "slug": b.slug,
                        "display_name": b.display_name,
                        "handle": b.handle,
                        "is_active": b.is_active,
                    }
                    for b in branches
                ],
                "concepts": [
                    {
                        "code": t.code,
                        "name": t.name,
                        "media_type": t.media_type.value,
                        "is_active": t.is_active,
                    }
                    for t in templates
                ],
                "statuses": [
                    {"value": "all", "label": "Tümü"},
                    {"value": "pending", "label": "Bekleyen / Hazır"},
                    {"value": "published", "label": "Paylaşıldı"},
                    {"value": "error", "label": "Hata / Revize"},
                ],
            },
            "jobs": serialized_jobs,
        }
    )


def date_type_today() -> date:
    return date.today()


def date_from_iso(value: str) -> date:
    return date.fromisoformat(value)


@router.get("/dashboard/export.zip")
def api_export_dashboard_zip(
    date: str | None = Query(default=None),
    all_dates: bool = Query(default=False),
    branch_id: str | None = Query(default=None),
    concept_code: str | None = Query(default=None),
    status: str = Query(default="all"),
    include_rendered: bool = Query(default=False),
    ctx: AppContext = Depends(get_ctx),
) -> FileResponse:
    """Dağıtım panosu aktif filtrelerine uyan içerikleri toplu ZIP paketi olarak indirir."""
    (
        effective_date,
        parsed_branch_id,
        cleaned_concept,
        cleaned_status,
        today_iso,
    ) = _parse_dashboard_filters(
        date=date,
        all_dates=all_dates,
        branch_id=branch_id,
        concept_code=concept_code,
        status=status,
    )

    allowed_statuses: set[JobStatus] = {JobStatus.ONAYLANDI, JobStatus.PAYLASILDI}
    if include_rendered or cleaned_status == JobStatus.RENDER_EDILDI.value:
        allowed_statuses.add(JobStatus.RENDER_EDILDI)

    with open_db(ctx) as conn:
        cards = query_dashboard_cards(
            conn,
            effective_date=effective_date,
            branch_id=parsed_branch_id,
            concept_code=cleaned_concept,
            status=cleaned_status,
        )
        branch_slug_for_name: str | None = None
        if parsed_branch_id is not None:
            try:
                branch_slug_for_name = get_branch(conn, parsed_branch_id).slug
            except BranchNotFoundError:
                branch_slug_for_name = None

    records: list[ExportJobRecord] = []
    for item in cards:
        job: ContentJob = item["job"]
        if job.status not in allowed_statuses:
            continue
        if job.id is None:
            continue
        records.append(
            ExportJobRecord(
                job_id=job.id,
                branch_slug=str(item["branch_slug"]),
                branch_name=str(item["branch_display_name"]),
                branch_handle=str(item["branch_handle"] or ""),
                concept_code=str(item["concept_code"]),
                target_date=str(item["target_date"]),
                status=job.status.value,
                media_path=job.output_media_path,
                caption=job.caption or "",
                hashtags=list(job.hashtags or []),
                text_fields=dict(job.text_fields or {}),
                published_at=_iso_or_none(job.published_at),
            )
        )

    ymd = compact_date_str(effective_date or today_iso)
    if branch_slug_for_name:
        safe_branch = sanitize_archive_segment(branch_slug_for_name, fallback="sube")
        archive_filename = f"dagitim-{safe_branch}-{ymd}.zip"
    else:
        archive_filename = f"dagitim-paketi-{ymd}.zip"

    empty_msg = (
        "Aktif filtrelere uyan indirilebilir (Onaylandı, Paylaşıldı veya Render Edildi) iş bulunamadı."
        if (include_rendered or cleaned_status == JobStatus.RENDER_EDILDI.value)
        else "Aktif filtrelere uyan onaylanmış veya paylaşılmış iş bulunamadı. Render edilenleri de eklemek için 'Render dahil' seçeneğini kullanabilirsiniz."
    )

    try:
        result = build_distribution_zip(
            records,
            exports_dir=ctx.exports_dir,
            base_dir=ctx.base_dir,
            archive_filename=archive_filename,
            empty_message=empty_msg,
        )
    except ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return FileResponse(
        path=result.temp_path,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{result.filename}"',
        },
        background=BackgroundTask(cleanup_temp_file, result.temp_path),
    )


@router.post("/jobs/{job_id}/approve")
def api_approve_job(
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """RENDER_EDILDI durumundaki işi onaylar ve güncel iş nesnesini döndürür."""
    with open_db(ctx) as conn:
        item = perform_approve_job(conn, job_id)
        editor_map = _editor_enabled_map(conn)
    return JSONResponse(
        content={
            "ok": True,
            "job": _serialize_dashboard_job(item, editor_enabled_by_code=editor_map),
        }
    )


def _run_single_job_visual_qa(
    conn: sqlite3.Connection,
    ctx: AppContext,
    job_id: int,
    mode: Literal["pixel", "vision"],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Tek iş için görsel QA (pixel veya vision) çalıştırır, DB'ye yazar ve (serialized_job, report) döner."""
    row = conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="İş bulunamadı.")
    job = ContentJob.from_row(row)
    batch, template, manifest = _load_batch_and_manifest(conn, job.batch_id)
    media_path = (job.output_media_path or "").strip()
    if not media_path:
        raise HTTPException(
            status_code=409, detail="İş henüz render edilmedi; görsel QA çalıştırılamaz."
        )
    media_type = manifest.media_type.value
    variant = None
    overrides_obj: dict[str, Any] = {}
    try:
        loaded_ov = json.loads(job.layout_overrides_json or "{}")
        if isinstance(loaded_ov, dict):
            overrides_obj = loaded_ov
            variant = loaded_ov.get("designVariant")
    except (json.JSONDecodeError, AttributeError):
        variant = None

    base_shared = (
        job.generated_props.get("shared_params")
        if isinstance(job.generated_props.get("shared_params"), dict)
        else batch.shared_params
    )
    effective_shared = _merge_recipe_defaults_into_shared_params(
        base_shared,
        getattr(template, "recipe", None),
        render_engine=getattr(template, "render_engine", None),
        media_type=getattr(template, "media_type", None),
    )
    agency_mode = None
    engine_mode = None
    effective_bg_path = job.background_image_path
    free_layout = (
        overrides_obj.get("freeLayout")
        if isinstance(overrides_obj.get("freeLayout"), dict)
        else None
    )
    if is_agency_poster_template(batch.concept_code, manifest, template):
        engine_mode, agency_mode = resolve_agency_modes(
            effective_shared,
            overrides_obj,
            recipe=getattr(template, "recipe", None),
        )
        if not (effective_bg_path or "").strip():
            effective_bg_path = extract_manual_background_value(
                effective_shared, job.generated_props
            )

    if media_type != "POST":
        report = visual_qa_service.check_job_media(
            media_path,
            media_type,
            variant,
            base_dir=ctx.base_dir,
        )
    elif mode == "vision":
        try:
            report = visual_qa_service.run_vision_check(
                media_path,
                variant,
                agency_mode=agency_mode,
                expected_headline=(
                    str(
                        job.text_fields.get("headline")
                        or effective_shared.get("shared_headline")
                        or ""
                    )
                    or None
                ),
                settings=ctx.settings,
            )
        except visual_qa_service.VisualQAVisionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    else:
        report = visual_qa_service.check_job_media(
            media_path,
            media_type,
            variant,
            background_path=effective_bg_path,
            agency_mode=agency_mode,
            free_layout=free_layout,
            require_background=(engine_mode in ("ai_full_art", "vision_layout")),
            engine_mode=engine_mode,
            base_dir=ctx.base_dir,
        )
    visual_qa_service.persist_report(conn, job_id, report)

    job_items = _load_batch_jobs(conn, job.batch_id)
    item = next(i for i in job_items if i["job"].id == job_id)
    serialized = _serialize_batch_job(item["job"], item["branch"], manifest, batch, ctx)
    return serialized, report


@router.post("/jobs/{job_id}/visual-qa")
def api_run_job_visual_qa(
    job_id: int,
    mode: Literal["pixel", "vision"] = Query(default="pixel"),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Görsel QA'yı yeniden çalıştırır (pixel: ücretsiz Pillow, vision: Gemini/mock) ve DB'yi günceller."""
    with open_db(ctx) as conn:
        serialized, report = _run_single_job_visual_qa(conn, ctx, job_id, mode)
    return JSONResponse(content={"ok": True, "mode": mode, "job": serialized, "report": report})


@router.post("/jobs/{job_id}/visual-qa/auto-fix")
def api_auto_fix_job_visual_qa(
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Visual QA bulgularını $0 deterministik onarımlarla düzeltip işi yeniden render kuyruğuna alır."""
    with open_db(ctx) as conn:
        row = conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="İş bulunamadı.")
        job = ContentJob.from_row(row)

        if job.status == JobStatus.PAYLASILDI:
            raise HTTPException(
                status_code=409,
                detail="Paylaşılmış işler otomatik değiştirilemez; yeni bir kampanya başlatın veya kopya oluşturun.",
            )
        if job.status == JobStatus.RENDER_KUYRUKTA:
            raise HTTPException(
                status_code=409,
                detail="Render kuyruğundaki iş otomatik düzeltilemez; mevcut render tamamlanmasını bekleyin.",
            )

        batch, _template, manifest = _load_batch_and_manifest(conn, job.batch_id)
        if manifest.media_type != MediaType.POST:
            raise HTTPException(
                status_code=400,
                detail="Otomatik görsel QA düzeltmesi yalnızca 4:5 Post işleri için desteklenir.",
            )

        effective_bg_dir = (
            background_pool.BACKGROUNDS_DIR
            if background_pool.BACKGROUNDS_DIR != background_pool._DEFAULT_BACKGROUNDS_DIR
            else ctx.backgrounds_dir
        )

        (
            updated_text_fields,
            updated_generated_props,
            new_bg_path,
            updated_overrides_json,
            fixed_actions_tr,
        ) = visual_qa_service.apply_deterministic_auto_fix(
            conn,
            job,
            batch.concept_code,
            backgrounds_dir=effective_bg_dir,
        )

        now = datetime.now(timezone.utc)
        working = job
        if working.status in (JobStatus.RENDER_EDILDI, JobStatus.ONAYLANDI):
            working = working.transition_to(
                JobStatus.REVIZE_GEREKLI,
                by_operator=True,
                note="Görsel QA otomatik düzeltme uygulandı.",
                now=now,
            )
        if working.status in (JobStatus.REVIZE_GEREKLI, JobStatus.HATA, JobStatus.TASLAK):
            working = working.transition_to(
                JobStatus.METIN_HAZIR,
                note="Otomatik düzeltme sonrası yeniden render için hazırlandı.",
                now=now,
            )

        history_payload = [e.model_dump(mode="json") for e in working.status_history]
        with conn:
            conn.execute(
                """
                UPDATE content_jobs
                SET text_fields = ?,
                    generated_props_json = ?,
                    background_image_path = ?,
                    layout_overrides_json = ?,
                    visual_qa_retry_count = 0,
                    status = ?,
                    status_history = ?,
                    error_message = NULL,
                    error_log = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    json.dumps(updated_text_fields, ensure_ascii=False),
                    json.dumps(updated_generated_props, ensure_ascii=False),
                    new_bg_path,
                    updated_overrides_json,
                    working.status.value,
                    json.dumps(history_payload, ensure_ascii=False),
                    now.isoformat(),
                    job_id,
                ),
            )

        ctx.render_worker.enqueue_job(conn, job_id, by_operator=True, now=now)

        refreshed_row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        updated_job = ContentJob.from_row(refreshed_row)
        branch = get_branch(conn, updated_job.branch_id)
        job_items = _load_batch_jobs(conn, job.batch_id)
        summary = _compute_queue_summary(job_items)
        serialized = _serialize_batch_job(updated_job, branch, manifest, batch, ctx)

    return JSONResponse(
        content={
            "ok": True,
            "fixed_actions_tr": fixed_actions_tr,
            "requeued": True,
            "job": serialized,
            "queue_summary": summary,
        }
    )


@router.post("/jobs/{job_id}/mark-published")
def api_mark_job_published(
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """ONAYLANDI durumundaki işi PAYLASILDI olarak işaretler ve güncel işi döndürür."""
    with open_db(ctx) as conn:
        item = perform_mark_published(conn, ctx, job_id)
        editor_map = _editor_enabled_map(conn)
    return JSONResponse(
        content={
            "ok": True,
            "job": _serialize_dashboard_job(item, editor_enabled_by_code=editor_map),
        }
    )


@router.post("/jobs/{job_id}/revise")
def api_revise_job(
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """İşi REVIZE_GEREKLI durumuna geçirir ve güncel iş nesnesini döndürür."""
    with open_db(ctx) as conn:
        item = perform_revise_job(conn, job_id)
        editor_map = _editor_enabled_map(conn)
    return JSONResponse(
        content={
            "ok": True,
            "job": _serialize_dashboard_job(item, editor_enabled_by_code=editor_map),
        }
    )


@router.post("/jobs/{job_id}/retry-render")
def api_retry_render_job(
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """HATA durumundaki işi yeniden render kuyruğuna ekler ve güncel işi döndürür."""
    with open_db(ctx) as conn:
        item = perform_retry_render(conn, ctx, job_id)
        editor_map = _editor_enabled_map(conn)
    return JSONResponse(
        content={
            "ok": True,
            "job": _serialize_dashboard_job(item, editor_enabled_by_code=editor_map),
        }
    )


def _ctx_deletion_paths(ctx: AppContext) -> dict[str, Path]:
    return {
        "base_dir": ctx.base_dir,
        "exports_dir": ctx.exports_dir,
        "backgrounds_dir": ctx.backgrounds_dir,
        "logos_dir": ctx.logos_dir,
        "campaign_assets_dir": ctx.campaign_assets_dir,
        "renderer_dir": (
            ctx.base_dir / "renderer"
            if ctx.base_dir != app_config.BASE_DIR
            else app_config.RENDERER_DIR
        ),
    }


@router.post("/jobs/bulk-delete")
def api_bulk_delete_jobs(
    payload: BulkDeleteJobsRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Seçilen işleri tek transaction'da ve güvenli çıktı temizliğiyle siler."""
    try:
        with open_db(ctx) as conn:
            result = deletion_service.delete_jobs_bulk(
                conn,
                payload.job_ids,
                force=payload.force,
                **_ctx_deletion_paths(ctx),
            )
    except deletion_service.DeletionError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.delete("/jobs/{job_id}")
def api_delete_job(
    job_id: int,
    force: bool = Query(default=False),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Tek bir içerik işini (`PAYLASILDI` dahil) ve işe özel çıktılarını siler."""
    try:
        with open_db(ctx) as conn:
            result = deletion_service.delete_job(
                conn,
                job_id,
                force=force,
                **_ctx_deletion_paths(ctx),
            )
    except deletion_service.DeletionError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.post("/jobs/{job_id}/open-folder")
def api_open_job_folder(
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Üretilen medya dosyasını veya şube çıktı klasörünü açar ve güncel işi döndürür."""
    with open_db(ctx) as conn:
        item = _load_card_item(conn, job_id)
        editor_map = _editor_enabled_map(conn)
    target_path = resolve_job_folder_target(ctx, item)
    ctx.folder_opener(target_path)
    return JSONResponse(
        content={
            "ok": True,
            "path": str(target_path),
            "job": _serialize_dashboard_job(item, editor_enabled_by_code=editor_map),
        }
    )


# ---------------------------------------------------------------------------
# 2. Şablonlar ve Yerel Arka Plan Havuzu
# ---------------------------------------------------------------------------


@router.get("/templates")
def api_list_templates(
    include_deleted: bool = Query(default=False),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Tüm kayıtlı şablonları havuz sayısı ve önizleme URL'iyle döndürür."""
    with open_db(ctx) as conn:
        templates = list_templates(
            conn,
            active_only=False,
            include_deleted=include_deleted,
        )
        items = [_serialize_template(conn, ctx, tpl) for tpl in templates]
    return JSONResponse(content={"templates": items})


@router.post("/templates/design-draft")
def api_design_template_draft(
    payload: DesignTemplateDraftRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Türkçe tariften AI veya mock destekli CustomTemplateRecipe taslağı oluşturur/revize eder."""
    with open_db(ctx) as conn:
        existing_codes = [
            str(r["code"]) for r in conn.execute("SELECT code FROM concept_templates").fetchall()
        ]
    try:
        result = custom_template_service.design_template_draft(
            name=payload.name,
            format=payload.format,
            engine_preference=payload.engine_preference,
            brief_tr=payload.brief_tr,
            lock_brand_palette=payload.lock_brand_palette,
            footer_style=payload.footer_style,
            style_reference_ids=payload.style_reference_ids,
            current_recipe=payload.current_recipe,
            revision_note=payload.revision_note,
            existing_codes=existing_codes,
            settings=ctx.settings,
            style_references_dir=ctx.style_references_dir,
            templates_dir=ctx.templates_dir,
        )
    except custom_template_service.CustomTemplateError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.post("/templates/preview-draft")
def api_preview_template_draft(
    payload: PreviewTemplateDraftRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Adım 2 reçetesi için Q2→B ayrımına göre canlı AI veya $0 yerel prova görseli üretir."""
    try:
        with open_db(ctx) as conn:
            result = custom_template_service.generate_recipe_proof_preview(
                name=payload.name,
                brief_tr=payload.brief_tr,
                recipe=payload.recipe,
                sample_values=payload.sample_values,
                revision_note=payload.revision_note,
                conn=conn,
                settings=ctx.settings,
                renderer=ctx.render_worker.renderer,
                custom_previews_dir=ctx.custom_template_previews_dir,
                ai_drafts_dir=_resolve_ai_drafts_dir(ctx),
                style_references_dir=ctx.style_references_dir,
                templates_dir=ctx.templates_dir,
                base_dir=ctx.base_dir,
            )
    except custom_template_service.CustomTemplateError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.post("/templates/preview-edit")
def api_edit_template_preview(
    payload: PreviewTemplateEditRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Geçici prova görseli üzerinde bölgesel AI (veya mock $0) image-to-image düzenleme uygular."""
    try:
        with open_db(ctx) as conn:
            result = custom_template_service.edit_custom_template_preview(
                preview_image_path=payload.preview_image_path,
                recipe=payload.recipe,
                edit_instruction_tr=payload.edit_instruction_tr,
                region_box=payload.region_box,
                name=payload.name,
                sample_values=payload.sample_values,
                conn=conn,
                settings=ctx.settings,
                renderer=ctx.render_worker.renderer,
                custom_previews_dir=ctx.custom_template_previews_dir,
                base_dir=ctx.base_dir,
            )
    except custom_template_service.CustomTemplateError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.post("/templates/preview-reframe")
def api_reframe_template_preview(
    payload: PreviewTemplateReframeRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Geçici prova görseli üzerinde $0 yerel kadraj/yakınlaştırma uygular."""
    try:
        with open_db(ctx) as conn:
            result = custom_template_service.reframe_custom_template_preview(
                preview_image_path=payload.preview_image_path,
                recipe=payload.recipe,
                scale=payload.scale,
                offset_x=payload.offset_x,
                offset_y=payload.offset_y,
                name=payload.name,
                sample_values=payload.sample_values,
                conn=conn,
                settings=ctx.settings,
                renderer=ctx.render_worker.renderer,
                custom_previews_dir=ctx.custom_template_previews_dir,
                base_dir=ctx.base_dir,
            )
    except custom_template_service.CustomTemplateError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.get("/templates/custom-previews/{filename:path}")
def api_get_custom_template_preview(
    filename: str,
    ctx: AppContext = Depends(get_ctx),
) -> FileResponse:
    """`data/tmp/custom_template_previews/` içindeki geçici prova görselini güvenle sunar."""
    try:
        target = custom_template_service.resolve_custom_preview_path(
            filename,
            custom_previews_dir=ctx.custom_template_previews_dir,
            must_exist=True,
        )
    except custom_template_service.CustomTemplatePreviewForbiddenError as exc:
        raise HTTPException(status_code=403, detail=exc.detail) from exc
    except custom_template_service.CustomTemplatePreviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.detail) from exc

    return FileResponse(
        path=target,
        media_type=_guess_media_type(target),
        filename=target.name,
    )


@router.post("/templates/custom")
def api_create_custom_template(
    payload: CreateCustomTemplateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Onaylanan özel şablonu kalıcı `origin='custom'` kaydı olarak oluşturur."""
    try:
        with open_db(ctx) as conn:
            created = custom_template_service.create_custom_template(
                conn,
                name=payload.name,
                brief_tr=payload.brief_tr,
                recipe=payload.recipe,
                preview_filename=payload.preview_filename,
                activate_immediately=payload.activate_immediately,
                custom_previews_dir=ctx.custom_template_previews_dir,
                previews_dir=ctx.previews_dir,
                base_dir=ctx.base_dir,
            )
            serialized = _serialize_template(conn, ctx, created)
    except custom_template_service.CustomTemplateError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(status_code=201, content={"ok": True, "template": serialized})


@router.put("/templates/custom/{concept_code}")
def api_update_custom_template(
    concept_code: str,
    payload: UpdateCustomTemplateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Mevcut özel şablonu günceller; Q3→B bağlı iş varsa format değişimini 409 ile kilitler."""
    try:
        with open_db(ctx) as conn:
            updated = custom_template_service.update_custom_template(
                conn,
                concept_code,
                name=payload.name,
                brief_tr=payload.brief_tr,
                recipe=payload.recipe,
                preview_filename=payload.preview_filename,
                activate_immediately=payload.activate_immediately,
                custom_previews_dir=ctx.custom_template_previews_dir,
                previews_dir=ctx.previews_dir,
                base_dir=ctx.base_dir,
            )
            serialized = _serialize_template(conn, ctx, updated)
    except TemplateNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except custom_template_service.CustomTemplateError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content={"ok": True, "template": serialized})


@router.post("/templates/{concept_code}/duplicate")
async def api_duplicate_template(
    concept_code: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Aktif, bekleyen veya silinmiş herhangi bir şablonu bağımsız özel şablona kopyalar."""
    raw_body = await request.body()
    req_params = DuplicateTemplateRequest()
    if raw_body.strip():
        try:
            req_params = DuplicateTemplateRequest.model_validate(json.loads(raw_body))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Geçersiz çoğaltma isteği gövdesi: {exc}",
            ) from exc

    try:
        with open_db(ctx) as conn:
            duplicated = custom_template_service.duplicate_template(
                conn,
                concept_code,
                name=req_params.name,
                activate_immediately=req_params.activate_immediately,
                previews_dir=ctx.previews_dir,
                base_dir=ctx.base_dir,
            )
            serialized = _serialize_template(conn, ctx, duplicated)
    except TemplateNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except custom_template_service.CustomTemplateError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(
        status_code=201,
        content={"ok": True, "source_code": concept_code, "template": serialized},
    )


@router.post("/templates/bulk-delete")
def api_bulk_delete_templates(
    payload: BulkDeleteTemplatesRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Verilen şablonları tek işlemde soft-delete eder; `cascade=true` ise bağlı kayıtları temizler."""
    try:
        with open_db(ctx) as conn:
            result = deletion_service.bulk_delete_templates(
                conn,
                payload.concept_codes,
                cascade=payload.cascade,
                force=payload.force,
                **_ctx_deletion_paths(ctx),
            )
    except deletion_service.DeletionError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.delete("/templates/{concept_code}")
def api_delete_template(
    concept_code: str,
    cascade: bool = Query(default=False),
    force: bool = Query(default=False),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Tek bir şablonu disk manifestine dokunmadan soft-delete eder."""
    try:
        with open_db(ctx) as conn:
            result = deletion_service.delete_template(
                conn,
                concept_code,
                cascade=cascade,
                force=force,
                **_ctx_deletion_paths(ctx),
            )
    except deletion_service.DeletionError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.post("/templates/{concept_code}/restore")
def api_restore_template(
    concept_code: str,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Silinen şablonu geri yükler (`is_deleted=0, deleted_at=NULL`)."""
    try:
        with open_db(ctx) as conn:
            result = deletion_service.restore_template(conn, concept_code)
            restored_tpl = get_template(conn, concept_code)
            serialized = _serialize_template(conn, ctx, restored_tpl)
    except deletion_service.DeletionError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    except TemplateNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(content={**result, "template": serialized})


@router.post("/templates/{concept_code}/approve")
def api_approve_template(
    concept_code: str,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Şablonu görsel inceleme onayıyla aktifleştirir ve güncel şablon özetini döndürür."""
    with open_db(ctx) as conn:
        try:
            updated = approve_and_activate_template(conn, concept_code)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except TemplateActivationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        serialized = _serialize_template(conn, ctx, updated)
    return JSONResponse(content={"ok": True, "template": serialized})


def _build_sample_preview_data(
    manifest: ConceptManifest,
    branch: BranchAccount,
    *,
    theme: Literal["navy", "yellow", "light"] = "navy",
    overlay_mode: Literal["themed", "clean"] | None = None,
    background_image_path: str | None = None,
    recipe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Şablon manifestindeki örnek alanlardan $0 maliyetli gerçekçi örnek render props üretir."""
    recipe_samples = (
        dict(recipe.get("sample_values") or {})
        if isinstance(recipe, dict) and isinstance(recipe.get("sample_values"), dict)
        else {}
    )
    sample_text_fields: dict[str, str] = {}
    for field in manifest.text_fields:
        val = str(recipe_samples.get(field.name) or "").strip() or (field.placeholder or "").strip()
        if not val:
            if field.name == "headline":
                val = str(recipe_samples.get("campaign_topic") or recipe_samples.get("campaign_title") or "ÖSYM 2027 SINAV TAKVİMİ").strip()
            elif field.name == "footer_tagline":
                val = branch.brand_tagline or "Türkiye’nin eğitim markası"
            elif field.name == "intro_banner_text":
                val = "Hayallerine giden yolda seninleyiz!"
            elif field.name == "overlay_title":
                val = str(recipe_samples.get("campaign_topic") or "2026 Yeni Dönem Duyurusu").strip()
            elif field.name == "caption_hook":
                val = "Şubemizde yeni dönem kayıt fırsatları başladı!"
            elif field.name == "mid_quote_text":
                val = "Bugün attığın her adım yarının büyük başarısını kurar."
            elif field.name == "mid_quote_author":
                val = "Eğitim Kadromuz"
            else:
                val = f"Örnek {field.label}"
        sample_text_fields[field.name] = val[: field.max_chars]

    sample_shared_params: dict[str, Any] = {}
    for sfield in manifest.shared_fields:
        if sfield.name in recipe_samples and recipe_samples[sfield.name] is not None:
            raw_sv = recipe_samples[sfield.name]
            sample_shared_params[sfield.name] = (
                "\n".join(str(x) for x in raw_sv) if isinstance(raw_sv, list) else raw_sv
            )
        elif sfield.default is not None:
            sample_shared_params[sfield.name] = sfield.default
        elif sfield.type == "json" and sfield.placeholder:
            sample_shared_params[sfield.name] = sfield.placeholder
        elif sfield.type in ("text", "textarea") and sfield.placeholder:
            sample_shared_params[sfield.name] = sfield.placeholder
    if isinstance(recipe, dict) and isinstance(recipe.get("overlay_defaults"), dict):
        sample_shared_params.setdefault("overlay_defaults", dict(recipe["overlay_defaults"]))

    effective_overlay: Literal["themed", "clean"] = (
        overlay_mode
        if overlay_mode is not None
        else ("clean" if background_image_path else "themed")
    )
    bg_preset = parse_background_preset(background_image_path)
    is_schedule_engine = (
        manifest.code == "exam_schedule_post"
        or manifest.renderer_composition_id == "ExamSchedulePost"
    )
    default_design_variant = "center_stage" if is_schedule_engine else "top_hero"
    layout_overrides: dict[str, Any] = {
        "version": 1,
        "themeVariant": bg_preset["themeVariant"] if bg_preset else theme,
        "overlayMode": effective_overlay,
        "logoTone": (
            bg_preset["logoTone"]
            if bg_preset
            else ("light" if theme == "navy" else "dark")
        ),
        "fontPreset": "poster" if is_schedule_engine else "modern",
        "designVariant": (
            bg_preset["designVariant"] if bg_preset else default_design_variant
        ),
    }

    brand_props = build_brand_props(branch)
    props: dict[str, Any] = {
        "concept_code": manifest.code,
        "shared_params": sample_shared_params,
        "text_fields": sample_text_fields,
        "brand_props": brand_props,
        "layout_overrides": layout_overrides,
    }
    if background_image_path:
        props["background_image"] = background_image_path
    return props


def _pick_sample_branch(conn: sqlite3.Connection) -> BranchAccount:
    branches = list_branches(conn, active_only=True)
    if not branches:
        branches = list_branches(conn, active_only=False)
    if branches:
        return branches[0]
    now = datetime.now(timezone.utc)
    return BranchAccount(
        id=0,
        slug="ornek-sube",
        handle="orneksube",
        display_name="Örnek Eğitim Kurumu Şubesi",
        city="İstanbul",
        district="Kadıköy",
        phone="0216 000 00 00",
        phone_primary="0216 000 00 00",
        application_url="www.ornekegitim.com.tr",
        brand_tagline="Türkiye’nin eğitim markası",
        primary_color="#071A52",
        secondary_color="#FFD400",
        font_family="Inter",
        is_active=True,
        created_at=now,
        updated_at=now,
    )


@router.get("/previews/{concept_code}/{filename:path}")
def api_serve_preview_file(
    concept_code: str,
    filename: str,
    ctx: AppContext = Depends(get_ctx),
) -> FileResponse:
    """Üretilmiş örnek prova görsel/videosunu path-traversal korumasıyla sunar."""
    candidate = _resolve_preview_target(ctx, concept_code, filename)
    if candidate.suffix.lower() not in _VALID_PREVIEW_EXTENSIONS:
        raise HTTPException(status_code=403, detail="Yetkisiz önizleme dosyası.")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="Örnek önizleme dosyası bulunamadı.")

    return FileResponse(
        path=candidate,
        media_type=_guess_media_type(candidate),
        filename=candidate.name,
    )


@router.post("/templates/{concept_code}/sample-preview")
async def api_generate_template_sample_preview(
    concept_code: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Gerçekçi yerel örnek veriyle Remotion üzerinden örnek JPG veya MP4+poster üretir."""
    raw_body = await request.body()
    req_params = SamplePreviewRequest()
    if raw_body.strip():
        try:
            req_params = SamplePreviewRequest.model_validate(json.loads(raw_body))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Geçersiz örnek prova parametreleri: {exc}",
            ) from exc

    clean_code = _validate_concept_code_path(concept_code)
    with open_db(ctx) as conn:
        try:
            tpl = get_template(conn, clean_code)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        manifest = parse_template_manifest(tpl)
        sample_branch = _pick_sample_branch(conn)

    pool_files = list_concept_backgrounds(clean_code, backgrounds_dir=ctx.backgrounds_dir)
    is_schedule_engine = (
        manifest.code == "exam_schedule_post"
        or manifest.renderer_composition_id == "ExamSchedulePost"
    )
    target_variant = "center_stage" if is_schedule_engine else "top_hero"
    matching_pool = [
        p
        for p in pool_files
        if (preset := parse_background_preset(p.name)) is not None
        and preset["designVariant"] == target_variant
    ]
    themed_pool = [
        p
        for p in matching_pool
        if (preset := parse_background_preset(p.name)) is not None
        and preset["themeVariant"] == req_params.theme
    ]
    compatible_pool = themed_pool or matching_pool or [
        p for p in pool_files if is_background_compatible_with_variant(p.name, target_variant)
    ]
    chosen_pool = compatible_pool or pool_files
    sample_bg_path = str(chosen_pool[0]) if chosen_pool else None
    props = _build_sample_preview_data(
        manifest,
        sample_branch,
        theme=req_params.theme,
        overlay_mode=req_params.overlay_mode,
        background_image_path=sample_bg_path,
        recipe=tpl.recipe,
    )

    concept_preview_dir = (ctx.previews_dir / clean_code).resolve()
    previews_root = ctx.previews_dir.resolve()
    if not concept_preview_dir.is_relative_to(previews_root):
        raise HTTPException(status_code=403, detail="Yetkisiz önizleme dizini.")
    concept_preview_dir.mkdir(parents=True, exist_ok=True)

    dummy_job = ContentJob(
        id=0,
        batch_id=0,
        branch_id=sample_branch.id,
        status=JobStatus.METIN_HAZIR,
        text_fields=props["text_fields"],
        background_image_path=sample_bg_path,
        layout_overrides_json=json.dumps(props["layout_overrides"], ensure_ascii=False),
    )

    renderer = ctx.render_worker.renderer
    is_video_tpl = manifest.media_type in (MediaType.REELS, MediaType.VIDEO_STORY)
    try:
        if is_video_tpl:
            video_out = concept_preview_dir / "sample.mp4"
            poster_out = concept_preview_dir / "poster.jpg"
            render_frame_range: str | None = "0-119"
            if (
                clean_code == "branded_reel_video"
                or manifest.renderer_composition_id == "BrandedReelVideo"
            ):
                sp = props.setdefault("shared_params", {})
                if not str(sp.get("source_video_path") or "").strip():
                    synth_path = (ctx.campaign_assets_dir / "sample_raw_vertical.mp4").resolve()
                    try:
                        if (
                            getattr(renderer, "produces_real_media", True)
                            and (not synth_path.is_file() or synth_path.stat().st_size == 0)
                        ):
                            generate_synthetic_vertical_video(
                                synth_path,
                                duration_seconds=3.0,
                                width=1080,
                                height=1920,
                                fps=30,
                            )
                        if synth_path.is_file() and synth_path.stat().st_size > 0:
                            sp["source_video_path"] = str(synth_path)
                    except MediaProbeError:
                        pass
                main_f, outro_f, total_f = compute_reel_duration_frames(
                    3.0,
                    include_outro=bool(sp.get("include_outro", True)),
                    fps=30,
                )
                sp["source_video_duration_seconds"] = 3.0
                sp["main_duration_frames"] = main_f
                sp["outro_duration_frames"] = outro_f
                sp["duration_frames"] = total_f
                render_frame_range = None
            renderer.render(
                job=dummy_job,
                template=tpl,
                props=props,
                output_path=video_out,
                frame_range=render_frame_range,
            )
            renderer.render_still_frame(
                job=dummy_job,
                template=tpl,
                props=props,
                output_path=poster_out,
                frame=45,
            )
            primary_size = video_out.stat().st_size if video_out.is_file() else 0
            poster_size = poster_out.stat().st_size if poster_out.is_file() else 0
        else:
            jpg_out = concept_preview_dir / "sample.jpg"
            renderer.render(
                job=dummy_job,
                template=tpl,
                props=props,
                output_path=jpg_out,
            )
            primary_size = jpg_out.stat().st_size if jpg_out.is_file() else 0
            poster_size = primary_size
    except RenderError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    with open_db(ctx) as conn:
        refreshed_tpl = get_template(conn, clean_code)
        serialized = _serialize_template(conn, ctx, refreshed_tpl)

    return JSONResponse(
        content={
            "ok": True,
            "concept_code": clean_code,
            "aspect_ratio": serialized["aspect_ratio"],
            "preview_url": serialized["preview_url"],
            "sample_preview_url": serialized["sample_preview_url"],
            "sample_video_url": serialized["sample_video_url"],
            "size_bytes": primary_size,
            "poster_size_bytes": poster_size,
            "template": serialized,
        }
    )


@router.get("/templates/{concept_code}/backgrounds")
def api_list_template_backgrounds(
    concept_code: str,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Konseptin yerel arka plan havuzundaki görselleri ve önayarlarını döndürür."""
    with open_db(ctx) as conn:
        try:
            get_template(conn, concept_code)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    files = list_concept_backgrounds(concept_code, backgrounds_dir=ctx.backgrounds_dir)
    items = [_serialize_background_item(concept_code, p) for p in files]
    return JSONResponse(
        content={
            "concept_code": concept_code,
            "count": len(items),
            "backgrounds": items,
        }
    )


@router.get("/backgrounds/{concept_code}/{filename:path}")
def api_serve_background_file(
    concept_code: str,
    filename: str,
    ctx: AppContext = Depends(get_ctx),
) -> FileResponse:
    """Konsept havuzundaki arka plan görselini path-traversal korumasıyla sunar."""
    candidate = _resolve_background_target(ctx, concept_code, filename)
    if (
        candidate.name == ".gitkeep"
        or candidate.suffix.lower() not in VALID_BACKGROUND_EXTENSIONS
    ):
        raise HTTPException(status_code=403, detail="Yetkisiz arka plan dosyası.")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="Arka plan dosyası bulunamadı.")

    return FileResponse(
        path=candidate,
        media_type=_guess_media_type(candidate),
        filename=candidate.name,
    )


@router.post("/templates/{concept_code}/backgrounds")
async def api_upload_template_backgrounds(
    concept_code: str,
    files: list[UploadFile] = File(default=[]),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Konsept havuzuna çoklu görsel yükler (.jpg/.jpeg/.png/.webp, max 15 MB, atomik kayıt)."""
    with open_db(ctx) as conn:
        try:
            get_template(conn, concept_code)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    clean_code = _validate_concept_code_path(concept_code)
    valid_uploads = [u for u in files if has_uploaded_file(u)]
    if not valid_uploads:
        raise HTTPException(
            status_code=422,
            detail="Yüklenecek en az bir görsel dosyası seçilmelidir.",
        )

    backgrounds_root = ctx.backgrounds_dir.resolve()
    concept_dir = (backgrounds_root / clean_code).resolve()
    if not concept_dir.is_relative_to(backgrounds_root) or concept_dir.parent != backgrounds_root:
        raise HTTPException(status_code=403, detail="Yetkisiz konsept dizini.")
    concept_dir.mkdir(parents=True, exist_ok=True)

    prepared: list[tuple[Path, bytes]] = []
    reserved_names: set[str] = set()
    for upload in valid_uploads:
        stem, ext = _sanitize_background_filename(upload.filename or "")
        data = await upload.read(_MAX_BACKGROUND_BYTES + 1)
        if not data:
            raise HTTPException(
                status_code=422,
                detail=f"'{upload.filename}' dosyası boş olamaz.",
            )
        if len(data) > _MAX_BACKGROUND_BYTES:
            raise HTTPException(
                status_code=422,
                detail=f"'{upload.filename}' dosyası 15 MB boyut sınırını aşıyor.",
            )

        candidate_name = f"{stem}{ext}"
        counter = 1
        while candidate_name in reserved_names or (concept_dir / candidate_name).exists():
            candidate_name = f"{stem}_{counter}{ext}"
            counter += 1
        reserved_names.add(candidate_name)
        prepared.append((concept_dir / candidate_name, data))

    uploaded_names: list[str] = []
    for target_path, payload in prepared:
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=concept_dir,
                prefix=".bg_upload_",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(payload)
                tmp_file.flush()
            os.replace(tmp_path, target_path)
            uploaded_names.append(target_path.name)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    pool_files = list_concept_backgrounds(clean_code, backgrounds_dir=ctx.backgrounds_dir)
    items = [_serialize_background_item(clean_code, p) for p in pool_files]
    return JSONResponse(
        content={
            "ok": True,
            "concept_code": clean_code,
            "uploaded": uploaded_names,
            "count": len(items),
            "backgrounds": items,
        }
    )


@router.delete("/templates/{concept_code}/backgrounds/{filename:path}")
def api_delete_template_background(
    concept_code: str,
    filename: str,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Konsept havuzundan arka plan görselini path-traversal korumasıyla siler."""
    with open_db(ctx) as conn:
        try:
            get_template(conn, concept_code)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    candidate = _resolve_background_target(ctx, concept_code, filename)
    if candidate.name == ".gitkeep":
        raise HTTPException(status_code=403, detail="'.gitkeep' dosyası silinemez.")
    if candidate.suffix.lower() not in VALID_BACKGROUND_EXTENSIONS:
        raise HTTPException(status_code=403, detail="Yalnızca havuz görsel dosyaları silinebilir.")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="Silinecek arka plan dosyası bulunamadı.")

    if not deletion_service.safe_unlink(
        candidate,
        [ctx.backgrounds_dir],
        forbidden_roots=deletion_service.build_forbidden_roots(ctx.base_dir),
    ):
        raise HTTPException(status_code=400, detail="Güvenlik nedeniyle dosya silinemedi.")
    pool_files = list_concept_backgrounds(concept_code, backgrounds_dir=ctx.backgrounds_dir)
    items = [_serialize_background_item(concept_code, p) for p in pool_files]
    return JSONResponse(
        content={
            "ok": True,
            "deleted": candidate.name,
            "concept_code": concept_code,
            "count": len(items),
            "backgrounds": items,
        }
    )


@router.delete("/backgrounds")
async def api_delete_background_by_path(
    request: Request,
    path: str | None = Query(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Query `?path=` veya JSON gövdesi `{"path": "..."}` ile havuz görselini güvenle siler."""
    target_path = (path or "").strip()
    if not target_path:
        raw_body = await request.body()
        if raw_body.strip():
            try:
                parsed = BackgroundDeleteRequest.model_validate(json.loads(raw_body))
                target_path = (parsed.path or "").strip()
            except (json.JSONDecodeError, ValidationError) as exc:
                return JSONResponse(
                    status_code=400,
                    content={"detail": f"Geçersiz silme isteği gövdesi: {exc}"},
                )

    try:
        result = deletion_service.delete_background_asset(
            target_path,
            backgrounds_dir=ctx.backgrounds_dir,
            base_dir=ctx.base_dir,
        )
    except deletion_service.DeletionError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


# ---------------------------------------------------------------------------
# 3. Kampanya / Parti Akışı
# ---------------------------------------------------------------------------


@router.get("/batches")
def api_list_batches(
    limit: int = Query(default=50, ge=1, le=200),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Son kampanya partilerini özet iş sayaçlarıyla döndürür."""
    with open_db(ctx) as conn:
        rows = conn.execute(
            """
            SELECT cb.id,
                   cb.concept_code,
                   cb.target_date,
                   cb.branch_mode,
                   cb.created_at,
                   ct.name AS concept_name,
                   ct.media_type AS media_type,
                   COUNT(cj.id) AS total_jobs,
                   SUM(CASE WHEN cj.status IN (?, ?, ?) THEN 1 ELSE 0 END) AS completed_jobs,
                   SUM(CASE WHEN cj.status IN (?, ?, ?) THEN 1 ELSE 0 END) AS pending_jobs,
                   SUM(CASE WHEN cj.status IN (?, ?) THEN 1 ELSE 0 END) AS error_jobs
            FROM campaign_batches cb
            JOIN concept_templates ct ON ct.code = cb.concept_code
            LEFT JOIN content_jobs cj ON cj.batch_id = cb.id
            GROUP BY cb.id
            ORDER BY cb.id DESC
            LIMIT ?
            """,
            (
                JobStatus.RENDER_EDILDI.value,
                JobStatus.ONAYLANDI.value,
                JobStatus.PAYLASILDI.value,
                JobStatus.TASLAK.value,
                JobStatus.METIN_HAZIR.value,
                JobStatus.RENDER_KUYRUKTA.value,
                JobStatus.HATA.value,
                JobStatus.REVIZE_GEREKLI.value,
                limit,
            ),
        ).fetchall()

    batches_list = [
        {
            "id": int(row["id"]),
            "concept_code": row["concept_code"],
            "concept_name": row["concept_name"],
            "media_type": row["media_type"],
            "target_date": str(row["target_date"]),
            "branch_mode": (
                "logo_only"
                if "branch_mode" in row.keys() and str(row["branch_mode"] or "").strip() == "logo_only"
                else "branch_varied"
            ),
            "created_at": row["created_at"],
            "total_jobs": int(row["total_jobs"] or 0),
            "completed_jobs": int(row["completed_jobs"] or 0),
            "pending_jobs": int(row["pending_jobs"] or 0),
            "error_jobs": int(row["error_jobs"] or 0),
        }
        for row in rows
    ]
    return JSONResponse(content={"batches": batches_list})


def _parse_branch_ids_from_form(form: Any) -> list[int]:
    raw_items = form.getlist("branch_ids")
    parsed: list[int] = []
    for raw in raw_items:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned:
            continue
        if cleaned.startswith("["):
            try:
                loaded = json.loads(cleaned)
                if isinstance(loaded, list):
                    for entry in loaded:
                        parsed.append(int(entry))
                    continue
            except (json.JSONDecodeError, ValueError, TypeError):
                pass
        for part in cleaned.split(","):
            token = part.strip()
            if not token:
                continue
            try:
                parsed.append(int(token))
            except ValueError as exc:
                raise BatchFormValidationError(
                    f"Geçersiz şube kimliği: '{token}'.",
                    field_errors={"branch_ids": f"Geçersiz şube kimliği: '{token}'."},
                ) from exc
    return parsed


@router.post("/batches")
async def api_create_batch(
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """multipart/form-data ile kampanya partisi oluşturur ve varyasyonları üretir."""
    form = await request.form()
    concept_code = str(form.get("concept_code") or "").strip()
    target_date_raw = str(form.get("target_date") or "").strip() or date.today().isoformat()

    field_errors: dict[str, str] = {}
    selected_ids: list[int] = []
    try:
        selected_ids = _parse_branch_ids_from_form(form)
    except BatchFormValidationError as exc:
        field_errors.update(exc.field_errors)

    try:
        target_date = date.fromisoformat(target_date_raw)
    except ValueError:
        target_date = date.today()
        field_errors["target_date"] = f"Geçersiz tarih formatı: '{target_date_raw}'."

    manifest: ConceptManifest | None = None
    shared_params: dict[str, Any] = {}

    if not concept_code:
        field_errors["concept_code"] = "Konsept şablonu seçilmelidir."
    else:
        with open_db(ctx) as conn:
            try:
                selected_template = get_template(conn, concept_code)
                manifest = parse_template_manifest(selected_template)
                shared_params = _default_shared_params(manifest)
                if not is_template_selectable_for_batch(selected_template):
                    field_errors["concept_code"] = (
                        f"'{selected_template.name}' ({selected_template.code}) şablonu "
                        "görsel inceleme onayı (visual_approved=1) olmadan seçilemez."
                    )
            except TemplateNotFoundError as exc:
                field_errors["concept_code"] = str(exc)

    if manifest is not None and not field_errors:
        try:
            await parse_batch_shared_params(manifest, form, ctx, shared_params)
            with open_db(ctx) as conn:
                validate_branches_for_batch(
                    conn,
                    selected_ids,
                    manifest=manifest,
                    shared_params=shared_params,
                    base_dir=ctx.base_dir,
                )
        except BatchFormValidationError as exc:
            field_errors.update(exc.field_errors or {"detail": str(exc)})
        except (BranchServiceError, UploadValidationError, ValueError) as exc:
            field_errors["branch_ids"] = str(exc)

    raw_branch_mode = str(form.get("branch_mode") or "").strip().lower()
    if not raw_branch_mode:
        branch_mode: BranchMode = "logo_only"
    elif raw_branch_mode in VALID_BRANCH_MODES:
        branch_mode = "logo_only" if raw_branch_mode == "logo_only" else "branch_varied"
    else:
        branch_mode = "logo_only"
        field_errors["branch_mode"] = (
            f"Geçersiz branch_mode değeri: '{raw_branch_mode}'. "
            "Geçerli değerler: 'logo_only', 'branch_varied'."
        )

    if field_errors or manifest is None:
        first_msg = next(iter(field_errors.values()), "Kampanya partisi oluşturulamadı.")
        return JSONResponse(
            status_code=422,
            content={
                "detail": first_msg,
                "field_errors": field_errors,
            },
        )

    auto_render_raw = str(form.get("auto_render") or "").strip().lower()
    auto_render = auto_render_raw in ("true", "1", "yes", "on")

    auto_enqueued_job_ids: list[int] = []
    with open_db(ctx) as conn:
        batch_id = create_batch_and_generate(
            conn,
            ctx,
            manifest=manifest,
            target_date=target_date,
            shared_params=shared_params,
            selected_ids=selected_ids,
            branch_mode=branch_mode,
        )
        if auto_render:
            auto_enqueued_job_ids = perform_enqueue_batch_jobs(conn, ctx, batch_id)
        payload = _build_batch_detail_payload(conn, ctx, batch_id)

    return JSONResponse(
        status_code=201,
        content={
            "batch_id": batch_id,
            "auto_render": auto_render,
            "auto_enqueued_job_ids": auto_enqueued_job_ids,
            **payload,
        },
    )


@router.get("/batches/{batch_id}")
def api_get_batch_detail(
    batch_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Parti detayı, kuyruk özeti ve her işin ayrıntılı durumunu döndürür."""
    with open_db(ctx) as conn:
        payload = _build_batch_detail_payload(conn, ctx, batch_id)
    return JSONResponse(content=payload)


@router.delete("/batches/{batch_id}")
def api_delete_batch(
    batch_id: int,
    force: bool = Query(default=False),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Kampanya partisini, bağlı işleri, çıktıları ve sahipsiz ham yüklemeleri siler."""
    try:
        with open_db(ctx) as conn:
            result = deletion_service.delete_batch(
                conn,
                batch_id,
                force=force,
                **_ctx_deletion_paths(ctx),
            )
    except deletion_service.DeletionError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


@router.post("/batches/{batch_id}/enqueue")
async def api_enqueue_batch(
    batch_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Partideki seçili veya tüm METIN_HAZIR işleri render kuyruğuna ekler."""
    selected_job_ids: list[int] = []
    raw_body = await request.body()
    if raw_body.strip():
        try:
            body_data = json.loads(raw_body)
            parsed = BatchEnqueueRequest.model_validate(body_data)
            selected_job_ids = parsed.job_ids
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Geçersiz kuyruk isteği gövdesi: {exc}",
            ) from exc

    with open_db(ctx) as conn:
        enqueued_ids = perform_enqueue_batch_jobs(conn, ctx, batch_id, selected_job_ids)
        payload = _build_batch_detail_payload(conn, ctx, batch_id)

    return JSONResponse(
        content={
            "ok": True,
            "batch_id": batch_id,
            "enqueued_job_ids": enqueued_ids,
            **payload,
        }
    )


@router.post("/batches/{batch_id}/approve-all")
def api_approve_all_batch_jobs(
    batch_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Partideki tüm RENDER_EDILDI işleri toplu onaylar."""
    with open_db(ctx) as conn:
        approved_count, skipped_qa_failed = perform_approve_all_batch_jobs_detailed(
            conn, batch_id
        )
        payload = _build_batch_detail_payload(conn, ctx, batch_id)
    return JSONResponse(
        content={
            "ok": True,
            "batch_id": batch_id,
            "approved_count": approved_count,
            "skipped_qa_failed_job_ids": skipped_qa_failed,
            **payload,
        }
    )


@router.post("/batches/{batch_id}/visual-qa")
def api_run_batch_visual_qa(
    batch_id: int,
    mode: Literal["pixel", "vision"] = Query(default="vision"),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Partideki render edilmiş tüm işler üzerinde sıralı görsel/Vision QA denetimi çalıştırır."""
    checked_count = 0
    pass_count = 0
    warn_count = 0
    fail_count = 0
    skipped_count = 0
    errors: list[dict[str, Any]] = []

    with open_db(ctx) as conn:
        batch, _template, manifest = _load_batch_and_manifest(conn, batch_id)
        job_items = _load_batch_jobs(conn, batch_id)
        vision_cache_by_bg: dict[str, tuple[int, dict[str, Any]]] = {}

        for item in job_items:
            job: ContentJob = item["job"]
            branch: BranchAccount = item["branch"]
            if job.id is None:
                continue
            if job.status == JobStatus.RENDER_KUYRUKTA or not (job.output_media_path or "").strip():
                skipped_count += 1
                continue
            try:
                bg_key = str(job.background_image_path or "").strip().replace("\\", "/")
                if (
                    mode == "vision"
                    and batch.branch_mode == "logo_only"
                    and manifest.media_type == MediaType.POST
                    and bg_key
                    and bg_key in vision_cache_by_bg
                ):
                    _px_serialized, pixel_report = _run_single_job_visual_qa(
                        conn, ctx, job.id, "pixel"
                    )
                    src_job_id, cached_report = vision_cache_by_bg[bg_key]
                    report = visual_qa_service.build_reused_vision_report(
                        cached_report,
                        pixel_report,
                        source_job_id=src_job_id,
                    )
                    visual_qa_service.persist_report(conn, job.id, report)
                else:
                    _serialized, report = _run_single_job_visual_qa(conn, ctx, job.id, mode)
                    if (
                        mode == "vision"
                        and batch.branch_mode == "logo_only"
                        and manifest.media_type == MediaType.POST
                        and bg_key
                        and report.get("source") == visual_qa_service.REPORT_SOURCE_VISION
                    ):
                        vision_cache_by_bg[bg_key] = (job.id, report)
                checked_count += 1
                qa_status = str(report.get("status") or "").upper()
                if qa_status == "PASS":
                    pass_count += 1
                elif qa_status == "WARN":
                    warn_count += 1
                elif qa_status == "FAIL":
                    fail_count += 1
                else:
                    skipped_count += 1
            except HTTPException as exc:
                errors.append(
                    {
                        "job_id": job.id,
                        "branch_name": branch.display_name,
                        "detail": str(exc.detail),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - tek iş hatası tüm parti denetimini durdurmamalı
                errors.append(
                    {
                        "job_id": job.id,
                        "branch_name": branch.display_name,
                        "detail": str(exc),
                    }
                )

        payload = _build_batch_detail_payload(conn, ctx, batch_id)

    return JSONResponse(
        content={
            "ok": True,
            "batch_id": batch_id,
            "mode": mode,
            "checked_count": checked_count,
            "pass_count": pass_count,
            "warn_count": warn_count,
            "fail_count": fail_count,
            "skipped_count": skipped_count,
            "error_count": len(errors),
            "errors": errors,
            **payload,
        }
    )


@router.get("/batches/{batch_id}/export.zip")
def api_export_batch_zip(
    batch_id: int,
    include_rendered: bool = Query(default=False),
    ctx: AppContext = Depends(get_ctx),
) -> FileResponse:
    """Belirli bir partinin onaylı/paylaşılmış (opsiyonel render edilmiş) işlerini ZIP olarak indirir."""
    allowed_statuses: set[JobStatus] = {JobStatus.ONAYLANDI, JobStatus.PAYLASILDI}
    if include_rendered:
        allowed_statuses.add(JobStatus.RENDER_EDILDI)

    with open_db(ctx) as conn:
        batch, _template, _manifest = _load_batch_and_manifest(conn, batch_id)
        job_items = _load_batch_jobs(conn, batch_id)

    records: list[ExportJobRecord] = []
    for item in job_items:
        job: ContentJob = item["job"]
        branch: BranchAccount = item["branch"]
        if job.status not in allowed_statuses or job.id is None:
            continue
        records.append(
            ExportJobRecord(
                job_id=job.id,
                branch_slug=branch.slug,
                branch_name=branch.display_name,
                branch_handle=branch.handle or "",
                concept_code=batch.concept_code,
                target_date=str(batch.target_date),
                status=job.status.value,
                media_path=job.output_media_path,
                caption=job.caption or "",
                hashtags=list(job.hashtags or []),
                text_fields=dict(job.text_fields or {}),
                published_at=_iso_or_none(job.published_at),
            )
        )

    safe_concept = sanitize_archive_segment(batch.concept_code, fallback="konsept")
    ymd = compact_date_str(batch.target_date)
    archive_filename = f"parti-{batch.id}-{safe_concept}-{ymd}.zip"
    empty_msg = (
        "Bu partide indirilebilir (Onaylandı, Paylaşıldı veya Render Edildi) durumunda iş bulunamadı."
        if include_rendered
        else "Bu partide henüz onaylanmış veya paylaşılmış iş bulunamadı. Render edilenleri de indirmek için 'Render edilenleri de dahil et' seçeneğini işaretleyebilirsiniz."
    )

    try:
        result = build_distribution_zip(
            records,
            exports_dir=ctx.exports_dir,
            base_dir=ctx.base_dir,
            archive_filename=archive_filename,
            empty_message=empty_msg,
        )
    except ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return FileResponse(
        path=result.temp_path,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{result.filename}"',
        },
        background=BackgroundTask(cleanup_temp_file, result.temp_path),
    )


@router.post("/batches/{batch_id}/mark-published-all")
def api_mark_published_all_batch_jobs(
    batch_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Partideki yalnızca ONAYLANDI durumundaki işleri durum makinesine uyarak PAYLASILDI yapar."""
    updated_job_ids: list[int] = []
    skipped_reasons: list[dict[str, Any]] = []

    with open_db(ctx) as conn:
        _load_batch_and_manifest(conn, batch_id)
        job_items = _load_batch_jobs(conn, batch_id)

        for item in job_items:
            job: ContentJob = item["job"]
            branch: BranchAccount = item["branch"]
            if job.id is None:
                continue
            if job.status == JobStatus.ONAYLANDI:
                perform_mark_published(conn, ctx, job.id)
                updated_job_ids.append(job.id)
            else:
                if job.status == JobStatus.PAYLASILDI:
                    reason = "Zaten paylaşıldı durumunda."
                elif job.status == JobStatus.RENDER_EDILDI:
                    reason = "Henüz onaylanmadı (ONAYLANDI bekleniyor)."
                else:
                    reason = (
                        f"Mevcut durum ({status_label(job.status)}) paylaşıldı "
                        "işaretlemeye uygun değil."
                    )
                skipped_reasons.append(
                    {
                        "job_id": job.id,
                        "branch_name": branch.display_name,
                        "status": job.status.value,
                        "reason": reason,
                    }
                )

        payload = _build_batch_detail_payload(conn, ctx, batch_id)

    return JSONResponse(
        content={
            "ok": True,
            "batch_id": batch_id,
            "updated_count": len(updated_job_ids),
            "skipped_count": len(skipped_reasons),
            "updated_job_ids": updated_job_ids,
            "skipped_reasons": skipped_reasons,
            **payload,
        }
    )


@router.post("/batches/{batch_id}/jobs/{job_id}/save")
def api_save_batch_job_text(
    batch_id: int,
    job_id: int,
    payload: BatchJobSaveRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """JSON `text_fields` (ve opsiyonel `caption`) ile iş metinlerini doğrular ve kaydeder."""
    with open_db(ctx) as conn:
        batch, _template, manifest = _load_batch_and_manifest(conn, batch_id)
        row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ? AND batch_id = ?",
            (job_id, batch_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"İş bulunamadı (job_id={job_id}).")

        job = ContentJob.from_row(row)
        if job.status == JobStatus.RENDER_KUYRUKTA:
            raise HTTPException(
                status_code=409,
                detail="Render kuyruğundaki iş düzenlenemez.",
            )

        branch = get_branch(conn, job.branch_id)
        cleaned_fields, caption_text, error = validate_editor_text_edit(
            conn,
            batch_id=batch_id,
            job_id=job_id,
            manifest=manifest,
            text_fields=payload.text_fields,
            caption=payload.caption,
            existing_text_fields=dict(job.text_fields or {}),
            existing_caption=job.caption or "",
            skip_duplicate_check=(batch.branch_mode == "logo_only"),
        )
        if error is not None:
            raise HTTPException(status_code=422, detail=error)

        updated_job = apply_batch_job_save(
            conn,
            batch=batch,
            manifest=manifest,
            job=job,
            branch=branch,
            cleaned_fields=cleaned_fields,
            caption_text=caption_text,
        )
        applied_sibling_ids: list[int] = []
        if batch.branch_mode == "logo_only" and payload.apply_to_batch:
            applied_sibling_ids = propagate_logo_only_text_to_batch(
                conn,
                batch=batch,
                manifest=manifest,
                source_job=updated_job,
                cleaned_fields=cleaned_fields,
                caption_text=caption_text,
            )
        job_items = _load_batch_jobs(conn, batch_id)
        summary = _compute_queue_summary(job_items)
        serialized = _serialize_batch_job(updated_job, branch, manifest, batch, ctx)

    return JSONResponse(
        content={
            "ok": True,
            "job": serialized,
            "queue_summary": summary,
            "applied_to_batch": bool(batch.branch_mode == "logo_only" and payload.apply_to_batch),
            "applied_sibling_job_ids": applied_sibling_ids,
        }
    )


@router.post("/batches/{batch_id}/jobs/{job_id}/regenerate")
async def api_regenerate_batch_job(
    batch_id: int,
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Tek bir iş için metin varyasyonunu yeniden üretir (logo_only modunda opsiyonel tüm partiye uygular)."""
    apply_to_batch = True
    raw_body = await request.body()
    if raw_body.strip():
        try:
            body_data = json.loads(raw_body)
            parsed = BatchJobRegenerateRequest.model_validate(body_data)
            apply_to_batch = bool(parsed.apply_to_batch)
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Geçersiz yeniden üretim isteği gövdesi: {exc}",
            ) from exc

    with open_db(ctx) as conn:
        batch, manifest, branch, job_out, card_error, saved_notice = perform_regenerate_job(
            conn, ctx, batch_id, job_id, apply_to_batch=apply_to_batch
        )
        job_items = _load_batch_jobs(conn, batch_id)
        summary = _compute_queue_summary(job_items)
        serialized = _serialize_batch_job(job_out, branch, manifest, batch, ctx)

    return JSONResponse(
        content={
            "ok": card_error is None,
            "job": serialized,
            "error": card_error,
            "notice": saved_notice,
            "queue_summary": summary,
            "apply_to_batch": bool(batch.branch_mode == "logo_only" and apply_to_batch),
        }
    )


@router.post("/batches/{batch_id}/jobs/{job_id}/retry")
async def api_retry_batch_job(
    batch_id: int,
    job_id: int,
    request: Request,
    regenerate_background: bool = Query(default=False),
    apply_to_batch: bool = Query(default=True),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Tek işi yeniden render kuyruğuna alır; regenerate_background=true ise AI görselini yeniler."""
    effective_regen = bool(regenerate_background)
    effective_apply = bool(apply_to_batch)
    raw_body = await request.body()
    if raw_body.strip():
        try:
            body_data = json.loads(raw_body)
            parsed = BatchJobRetryRequest.model_validate(body_data)
            effective_regen = effective_regen or bool(parsed.regenerate_background)
            if isinstance(body_data, dict) and "apply_to_batch" in body_data:
                effective_apply = bool(parsed.apply_to_batch)
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Geçersiz tekrar render isteği gövdesi: {exc}",
            ) from exc

    with open_db(ctx) as conn:
        batch, manifest, branch, updated_job = perform_retry_batch_job(
            conn,
            ctx,
            batch_id,
            job_id,
            regenerate_background=effective_regen,
            allow_rerender=True,
            apply_to_batch=effective_apply,
        )
        job_items = _load_batch_jobs(conn, batch_id)
        summary = _compute_queue_summary(job_items)
        serialized = _serialize_batch_job(updated_job, branch, manifest, batch, ctx)

    return JSONResponse(
        content={
            "ok": True,
            "regenerate_background": effective_regen,
            "apply_to_batch": bool(batch.branch_mode == "logo_only" and effective_apply),
            "job": serialized,
            "queue_summary": summary,
        }
    )


@router.post("/batches/{batch_id}/jobs/{job_id}/reel-settings")
def api_update_reel_job_settings(
    batch_id: int,
    job_id: int,
    payload: ReelJobSettingsRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Reels işinde tema, giydirme, logo tonu, font ve 9:16 havuz görselini günceller."""
    with open_db(ctx) as conn:
        batch, _template, manifest = _load_batch_and_manifest(conn, batch_id)
        row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ? AND batch_id = ?",
            (job_id, batch_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"İş bulunamadı (job_id={job_id}).")

        job = ContentJob.from_row(row)
        if job.status in (JobStatus.RENDER_KUYRUKTA, JobStatus.PAYLASILDI):
            raise HTTPException(
                status_code=409,
                detail="Render kuyruğundaki veya paylaşılmış iş güncellenemez.",
            )

        existing_parsed = parse_layout_overrides(job.layout_overrides_json)
        merged_dict: dict[str, Any] = (
            existing_parsed.model_dump(mode="json", exclude_none=True)
            if existing_parsed is not None
            else {"version": 1}
        )
        if payload.theme_variant is not None:
            merged_dict["themeVariant"] = payload.theme_variant
        if payload.overlay_mode is not None:
            merged_dict["overlayMode"] = payload.overlay_mode
        if payload.logo_tone is not None:
            merged_dict["logoTone"] = payload.logo_tone
        if payload.font_preset is not None:
            merged_dict["fontPreset"] = payload.font_preset

        try:
            validated = LayoutOverrides.model_validate(merged_dict)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=f"Geçersiz Reels ayarları: {exc}") from exc

        new_overrides_json = json.dumps(
            validated.model_dump(mode="json", exclude_none=True),
            ensure_ascii=False,
        )
        now = datetime.now(timezone.utc)

        try:
            if payload.selected_local_filename is not None:
                cleaned_bg = payload.selected_local_filename.strip()
                if cleaned_bg:
                    bind_manual_background_for_job(
                        conn,
                        job_id=job_id,
                        concept_code=batch.concept_code,
                        image_path=cleaned_bg,
                        selection_source="manual_pool",
                        backgrounds_dir=ctx.backgrounds_dir,
                    )
                else:
                    with conn:
                        conn.execute(
                            "UPDATE content_jobs SET background_image_path = NULL WHERE id = ?",
                            (job_id,),
                        )
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with conn:
            generated_props = dict(job.generated_props or {})
            shared_props = dict(generated_props.get("shared_params") or batch.shared_params or {})
            shared_changed = False
            if payload.overlay_style is not None:
                shared_props["overlay_style"] = payload.overlay_style
                shared_changed = True
            if payload.include_outro is not None:
                shared_props["include_outro"] = payload.include_outro
                shared_changed = True
            if payload.keep_original_audio is not None:
                shared_props["keep_original_audio"] = payload.keep_original_audio
                shared_changed = True
            if payload.auto_hide_top_title is not None:
                shared_props["auto_hide_top_title"] = payload.auto_hide_top_title
                shared_changed = True

            if shared_changed:
                raw_dur = shared_props.get("source_video_duration_seconds")
                if isinstance(raw_dur, (int, float)) and raw_dur > 0:
                    main_f, outro_f, total_f = compute_reel_duration_frames(
                        float(raw_dur),
                        include_outro=bool(shared_props.get("include_outro", True)),
                        fps=manifest.fps or 30,
                    )
                    shared_props["main_duration_frames"] = main_f
                    shared_props["outro_duration_frames"] = outro_f
                    shared_props["duration_frames"] = total_f
                generated_props["shared_params"] = shared_props
                conn.execute(
                    """
                    UPDATE content_jobs
                    SET layout_overrides_json = ?, generated_props_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_overrides_json,
                        json.dumps(generated_props, ensure_ascii=False),
                        now.isoformat(),
                        job_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE content_jobs
                    SET layout_overrides_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_overrides_json, now.isoformat(), job_id),
                )

        if payload.enqueue:
            refreshed_row = conn.execute(
                "SELECT * FROM content_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            working = ContentJob.from_row(refreshed_row)
            if working.status in (JobStatus.RENDER_EDILDI, JobStatus.ONAYLANDI):
                working = working.transition_to(
                    JobStatus.REVIZE_GEREKLI,
                    by_operator=True,
                    note="Reels görsel ayarları güncellendi.",
                    now=now,
                )
            if working.status in (JobStatus.REVIZE_GEREKLI, JobStatus.HATA, JobStatus.TASLAK):
                working = working.transition_to(
                    JobStatus.METIN_HAZIR,
                    note="Reels yeniden render için hazırlandı.",
                    now=now,
                )
            history_payload = [e.model_dump(mode="json") for e in working.status_history]
            with conn:
                conn.execute(
                    """
                    UPDATE content_jobs
                    SET status = ?, status_history = ?, error_message = NULL,
                        error_log = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        working.status.value,
                        json.dumps(history_payload, ensure_ascii=False),
                        now.isoformat(),
                        job_id,
                    ),
                )
            ctx.render_worker.enqueue_job(conn, job_id, by_operator=True, now=now)

        final_row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        updated_job = ContentJob.from_row(final_row)
        branch = get_branch(conn, updated_job.branch_id)
        job_items = _load_batch_jobs(conn, batch_id)
        summary = _compute_queue_summary(job_items)
        serialized = _serialize_batch_job(updated_job, branch, manifest, batch, ctx)

    return JSONResponse(
        content={
            "ok": True,
            "job": serialized,
            "queue_summary": summary,
        }
    )


# ---------------------------------------------------------------------------
# 4. Şubeler CRUD
# ---------------------------------------------------------------------------


@router.get("/branches")
def api_list_branches(
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Tüm şubeleri logo URL'leri ve eksik marka alanı uyarılarıyla döndürür."""
    with open_db(ctx) as conn:
        branches = list_branches(conn, active_only=False)
    return JSONResponse(
        content={
            "branches": [_serialize_branch(b, ctx) for b in branches],
        }
    )


@router.post("/branches")
async def api_create_branch(
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """multipart/form-data ile yeni şube ve opsiyonel logoları oluşturur."""
    form = await request.form()
    values = _extract_submitted_values(form)
    try:
        created = await create_branch_from_form(ctx, form, values)
    except BranchConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (BranchServiceError, ValidationError, UploadValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=format_branch_validation_error(exc),
        ) from exc

    return JSONResponse(
        status_code=201,
        content={
            "ok": True,
            "branch": _serialize_branch(created, ctx),
        },
    )


@router.post("/branches/{branch_id}")
@router.put("/branches/{branch_id}")
async def api_update_branch(
    branch_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """multipart/form-data ile mevcut şube profilini ve opsiyonel logoları günceller."""
    with open_db(ctx) as conn:
        try:
            existing = get_branch(conn, branch_id)
        except BranchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    form = await request.form()
    values = _extract_submitted_values(form)
    try:
        updated = await update_branch_from_form(ctx, branch_id, existing, form, values)
    except BranchConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (BranchServiceError, ValidationError, UploadValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=format_branch_validation_error(exc),
        ) from exc

    return JSONResponse(
        content={
            "ok": True,
            "branch": _serialize_branch(updated, ctx),
        },
    )


@router.post("/branches/{branch_id}/toggle-active")
def api_toggle_branch_active(
    branch_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Şubenin aktif/pasif durumunu değiştirir ve güncel şube JSON'ını döndürür."""
    updated, _validation = perform_toggle_branch_active(ctx, branch_id)
    return JSONResponse(
        content={
            "ok": True,
            "branch": _serialize_branch(updated, ctx),
        }
    )


@router.delete("/branches/{branch_id}")
def api_delete_branch(
    branch_id: int,
    cascade: bool = Query(default=False),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Şubeyi siler; bağlı iş varsa `cascade=false` iken `409` + `linked_jobs_count` döner."""
    try:
        with open_db(ctx) as conn:
            result = deletion_service.delete_branch(
                conn,
                branch_id,
                cascade=cascade,
                **_ctx_deletion_paths(ctx),
            )
    except deletion_service.DeletionError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
    return JSONResponse(content=result)


# ---------------------------------------------------------------------------
# 5. Google AI Görsel Üretim ve Düzenleme (/api/v1/ai/...)
# ---------------------------------------------------------------------------


class AIBackgroundGenerateRequest(BaseModel):
    """Şablon farkındalıklı 4:5 AI arka plan üretim isteği."""

    concept_code: str
    layout: str
    theme: str
    user_idea_tr: str = ""
    count: int = Field(default=1, ge=1, le=4)
    custom_prompt: str | None = None
    agency_mode: Literal["vision_layout", "ai_full_art"] | None = None
    art_preset: str | None = None
    headline_tr: str | None = None
    subtext_tr: str | None = None
    brand_colors: list[str] | None = None
    lock_brand_palette: bool = True
    style_reference_ids: list[str] = Field(default_factory=list)
    use_style_references: bool = False


class AIBackgroundEditRequest(BaseModel):
    """Mevcut AI taslak arka plan görselini Türkçe talimatla revize etme isteği."""

    draft_id: str
    instruction_tr: str
    concept_code: str
    layout: str
    theme: str
    agency_mode: Literal["vision_layout", "ai_full_art"] | None = None
    art_preset: str | None = None
    brand_colors: list[str] | None = None
    lock_brand_palette: bool = True


class AISaveDraftToPoolRequest(BaseModel):
    """Onaylanan AI taslağını konsept arka plan havuzuna kaydetme isteği."""

    draft_id: str
    concept_code: str
    layout: str
    theme: str
    label: str | None = None


def _resolve_ai_drafts_dir(ctx: AppContext) -> Path | None:
    if ctx.settings.ai_drafts_dir != app_config.AI_DRAFTS_DIR:
        return ctx.settings.ai_drafts_dir
    if ctx.base_dir != app_config.BASE_DIR:
        return ctx.base_dir / "data" / "tmp" / "ai_drafts"
    return None


@router.get("/ai/status")
def api_get_ai_status(
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Google AI yapılandırma durumunu, aktif metin sağlayıcısını ve varsayılan arayüzü döndürür."""
    return JSONResponse(content=get_ai_status(ctx.settings))


@router.post("/ai/backgrounds/generate")
def api_generate_ai_backgrounds(
    payload: AIBackgroundGenerateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """4:5 veya 9:16 şablon farkındalıklı arka plan taslak görselleri üretir."""
    db_media_type: str | None = None
    try:
        with open_db(ctx) as conn:
            row = conn.execute(
                "SELECT media_type FROM concept_templates WHERE code = ?",
                (payload.concept_code,),
            ).fetchone()
            if row is not None:
                db_media_type = str(row["media_type"])
    except Exception:
        db_media_type = None

    try:
        candidates = generate_background_candidates(
            concept_code=payload.concept_code,
            layout=payload.layout,
            theme=payload.theme,
            user_idea_tr=payload.user_idea_tr,
            count=payload.count,
            custom_prompt=payload.custom_prompt,
            agency_mode=payload.agency_mode,
            art_preset=payload.art_preset,
            headline_tr=payload.headline_tr,
            subtext_tr=payload.subtext_tr,
            brand_colors=payload.brand_colors,
            lock_brand_palette=payload.lock_brand_palette,
            style_reference_ids=payload.style_reference_ids,
            use_style_references=payload.use_style_references,
            style_references_dir=ctx.style_references_dir,
            media_type=db_media_type,
            db_path=ctx.db_path,
            settings=ctx.settings,
            drafts_dir=_resolve_ai_drafts_dir(ctx),
            templates_dir=ctx.templates_dir,
        )
    except style_reference_service.StyleReferenceValidationError as exc:
        return JSONResponse(status_code=422, content={"detail": str(exc)})
    except style_reference_service.StyleReferenceNotFoundError as exc:
        return JSONResponse(status_code=404, content={"detail": str(exc)})
    except GoogleAIConfigError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})
    except GoogleAIValidationError as exc:
        return JSONResponse(status_code=422, content={"detail": str(exc)})
    except GoogleAIExternalError as exc:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    return JSONResponse(
        content={
            "ok": True,
            "candidates": candidates,
        }
    )


@router.post("/ai/backgrounds/edit")
def api_edit_ai_background(
    payload: AIBackgroundEditRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Mevcut AI taslak görselini kompozisyonu koruyarak revize eder."""
    db_media_type: str | None = None
    try:
        with open_db(ctx) as conn:
            row = conn.execute(
                "SELECT media_type FROM concept_templates WHERE code = ?",
                (payload.concept_code,),
            ).fetchone()
            if row is not None:
                db_media_type = str(row["media_type"])
    except Exception:
        db_media_type = None

    try:
        candidate = edit_background_draft(
            draft_id=payload.draft_id,
            instruction_tr=payload.instruction_tr,
            concept_code=payload.concept_code,
            layout=payload.layout,
            theme=payload.theme,
            agency_mode=payload.agency_mode,
            art_preset=payload.art_preset,
            brand_colors=payload.brand_colors,
            lock_brand_palette=payload.lock_brand_palette,
            media_type=db_media_type,
            db_path=ctx.db_path,
            settings=ctx.settings,
            drafts_dir=_resolve_ai_drafts_dir(ctx),
            templates_dir=ctx.templates_dir,
        )
    except GoogleAIConfigError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})
    except GoogleAIDraftNotFoundError as exc:
        return JSONResponse(status_code=404, content={"detail": str(exc)})
    except GoogleAIValidationError as exc:
        return JSONResponse(status_code=422, content={"detail": str(exc)})
    except GoogleAIExternalError as exc:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    return JSONResponse(
        content={
            "ok": True,
            "candidate": candidate,
        }
    )


@router.get("/ai/drafts/{draft_id:path}")
def api_get_ai_draft(
    draft_id: str,
    ctx: AppContext = Depends(get_ctx),
) -> FileResponse:
    """Geçici AI taslak PNG dosyasını path-traversal korumasıyla sunar."""
    try:
        draft_path = resolve_draft_path(
            draft_id,
            drafts_dir=_resolve_ai_drafts_dir(ctx),
            settings=ctx.settings,
            must_exist=True,
        )
    except GoogleAIValidationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GoogleAIDraftNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return FileResponse(
        path=draft_path,
        media_type="image/png",
        filename=draft_path.name,
    )


@router.post("/ai/backgrounds/save-to-pool")
def api_save_ai_draft_to_pool(
    payload: AISaveDraftToPoolRequest,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """AI taslağını `parse_background_preset` uyumlu dosya adıyla konsept havuzuna kaydeder."""
    try:
        saved = save_draft_to_pool(
            draft_id=payload.draft_id,
            concept_code=payload.concept_code,
            layout=payload.layout,
            theme=payload.theme,
            label=payload.label,
            drafts_dir=_resolve_ai_drafts_dir(ctx),
            backgrounds_dir=ctx.backgrounds_dir,
            settings=ctx.settings,
        )
    except GoogleAIDraftNotFoundError as exc:
        return JSONResponse(status_code=404, content={"detail": str(exc)})
    except GoogleAIValidationError as exc:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    return JSONResponse(content=saved)


@router.get("/agency/presets")
def api_get_agency_presets(
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """`agency_poster_post` için JSON tabanlı sanat yönetimi (art direction) stillerini döndürür."""
    try:
        presets = art_direction_service.list_art_direction_presets(
            templates_dir=ctx.templates_dir
        )
    except art_direction_service.ArtDirectionRegistryError as exc:
        return JSONResponse(status_code=500, content={"detail": str(exc)})
    return JSONResponse(content={"presets": presets})


@router.get("/agency/style-references")
def api_list_style_references(
    category: str | None = Query(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """`data/assets/style_references/` içindeki manifest destekli tekil ajans referans görsellerini listeler."""
    refs = style_reference_service.list_style_references(
        style_refs_dir=ctx.style_references_dir,
        category=category,
    )
    categories: dict[str, int] = {}
    for ref in refs:
        cat = str(ref.get("category") or "custom")
        categories[cat] = categories.get(cat, 0) + 1
    return JSONResponse(
        content={
            "references": refs,
            "count": len(refs),
            "categories": categories,
        }
    )


@router.get("/agency/style-references/{ref_id}/file")
def api_get_style_reference_file(
    ref_id: str,
    thumb: int | None = Query(default=None),
    w: int | None = Query(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> FileResponse:
    """Stil referans görselini (veya `?thumb=1` ile önbellekli küçük önizlemesini) path-traversal korumasıyla sunar."""
    try:
        if thumb:
            width = w if (w is not None and w > 0) else 360
            thumb_cache_dir = ctx.base_dir / "data" / "tmp" / "style_ref_thumbs"
            target = style_reference_service.get_or_create_style_reference_thumbnail(
                ref_id,
                width=width,
                style_refs_dir=ctx.style_references_dir,
                cache_dir=thumb_cache_dir,
            )
        else:
            target = style_reference_service.resolve_style_reference_path(
                ref_id, style_refs_dir=ctx.style_references_dir, must_exist=True
            )
    except style_reference_service.StyleReferenceValidationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except style_reference_service.StyleReferenceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path=target,
        media_type=_guess_media_type(target),
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.post("/agency/style-references/sync-archive")
def api_sync_style_references_archive(
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """`data/assets/agency_archive/` içindeki görselleri tek tıkla referans havuzuna senkronlar."""
    archive_dir = ctx.base_dir / "data" / "assets" / "agency_archive"
    manifest = style_reference_service.sync_archive(
        archive_dir=archive_dir,
        style_refs_dir=ctx.style_references_dir,
    )
    refs = style_reference_service.list_style_references(
        style_refs_dir=ctx.style_references_dir
    )
    return JSONResponse(
        content={
            "ok": True,
            "total_references": manifest.get("total_references", len(refs)),
            "category_counts": manifest.get("category_counts", {}),
            "skipped_duplicates": manifest.get("skipped_duplicates", 0),
            "skipped_low_quality": manifest.get("skipped_low_quality", 0),
            "references": refs,
            "count": len(refs),
        }
    )


@router.post("/agency/style-references")
async def api_upload_style_reference(
    file: UploadFile = File(...),
    label: str | None = None,
    category: str | None = None,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Güvenli PNG/JPG/WEBP stil referansı yükler (boyut/uzantı/görsel ve traversal korumalı)."""
    raw_bytes = await file.read(style_reference_service.MAX_STYLE_REF_BYTES + 1)
    try:
        created = style_reference_service.save_style_reference(
            original_filename=file.filename or "",
            raw_bytes=raw_bytes,
            label=label,
            category=category,
            style_refs_dir=ctx.style_references_dir,
        )
    except style_reference_service.StyleReferenceValidationError as exc:
        return JSONResponse(status_code=422, content={"detail": str(exc)})
    refs = style_reference_service.list_style_references(
        style_refs_dir=ctx.style_references_dir
    )
    return JSONResponse(
        status_code=201,
        content={"ok": True, "reference": created, "references": refs, "count": len(refs)},
    )


@router.delete("/agency/style-references/{ref_id}")
def api_delete_style_reference(
    ref_id: str,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Seçilen stil referans görselini güvenli biçimde siler."""
    try:
        result = style_reference_service.delete_style_reference(
            ref_id, style_refs_dir=ctx.style_references_dir
        )
    except style_reference_service.StyleReferenceValidationError as exc:
        return JSONResponse(status_code=403, content={"detail": str(exc)})
    except style_reference_service.StyleReferenceNotFoundError as exc:
        return JSONResponse(status_code=404, content={"detail": str(exc)})
    refs = style_reference_service.list_style_references(
        style_refs_dir=ctx.style_references_dir
    )
    return JSONResponse(
        content={**result, "references": refs, "count": len(refs)}
    )


@router.post("/jobs/{job_id}/analyze-layout")
def api_analyze_job_layout(
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """İşin seçili görseli üzerinde Vision / Pillow yerleşim analizini çalıştırıp `layout_overrides_json` içine kaydeder."""
    with open_db(ctx) as conn:
        row = conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="İş bulunamadı.")
        job = ContentJob.from_row(row)
        batch, _template, manifest = _load_batch_and_manifest(conn, job.batch_id)

        effective_shared = (
            job.generated_props.get("shared_params")
            if isinstance(job.generated_props.get("shared_params"), dict)
            else batch.shared_params
        )
        raw_image = (
            (job.background_image_path or "").strip()
            or str(effective_shared.get("base_image_path") or "").strip()
        )
        if not raw_image:
            raise HTTPException(
                status_code=400,
                detail="Yerleşim analizi için iş üzerinde seçili bir arka plan veya afiş görseli bulunmalıdır.",
            )

        candidate_path = Path(raw_image)
        if not candidate_path.is_absolute():
            candidate_path = (ctx.base_dir / candidate_path).resolve()
        else:
            candidate_path = candidate_path.resolve()

        if not candidate_path.is_file():
            raise HTTPException(
                status_code=404,
                detail=f"Analiz edilecek görsel dosyası bulunamadı: {Path(raw_image).name}",
            )

        headline = str(
            job.text_fields.get("headline")
            or effective_shared.get("shared_headline")
            or ""
        ).strip()
        subtext = str(
            job.text_fields.get("subheadline")
            or effective_shared.get("shared_subtext")
            or ""
        ).strip() or None

        branch = get_branch(conn, job.branch_id)
        raw_lock = effective_shared.get("lock_brand_palette", True)
        lock_brand_palette = (
            raw_lock
            if isinstance(raw_lock, bool)
            else str(raw_lock).strip().lower() not in ("false", "0", "no", "off")
        )
        free_layout = vision_layout_service.analyze_image_for_layout(
            candidate_path,
            headline=headline,
            subtext=subtext,
            lock_brand_palette=lock_brand_palette,
            primary_color=branch.primary_color,
            secondary_color=branch.secondary_color,
            settings=ctx.settings,
        )

        existing_ov: dict[str, Any] = {}
        try:
            loaded = json.loads(job.layout_overrides_json or "{}")
            if isinstance(loaded, dict):
                existing_ov = dict(loaded)
        except json.JSONDecodeError:
            existing_ov = {}

        existing_ov["version"] = 1
        existing_ov.setdefault(
            "agencyMode",
            effective_shared.get("agency_mode")
            if effective_shared.get("agency_mode") in ("vision_layout", "ai_full_art")
            else "vision_layout",
        )
        if effective_shared.get("art_preset") and "artPreset" not in existing_ov:
            existing_ov["artPreset"] = str(effective_shared["art_preset"])
        if effective_shared.get("footer_style") and "footerStyle" not in existing_ov:
            existing_ov["footerStyle"] = str(effective_shared["footer_style"])
        existing_ov["freeLayout"] = free_layout

        # Doğrulama: katı LayoutOverrides şemasından geçir
        validated_ov = parse_layout_overrides(existing_ov)
        serialized_ov = json.dumps(
            validated_ov.model_dump(mode="json", exclude_none=True)
            if validated_ov is not None
            else existing_ov,
            ensure_ascii=False,
        )

        now_iso = datetime.now(timezone.utc).isoformat()
        with conn:
            conn.execute(
                "UPDATE content_jobs SET layout_overrides_json = ?, updated_at = ? WHERE id = ?",
                (serialized_ov, now_iso, job_id),
            )

        job_items = _load_batch_jobs(conn, job.batch_id)
        item = next(i for i in job_items if i["job"].id == job_id)
        serialized_job = _serialize_batch_job(item["job"], item["branch"], manifest, batch, ctx)

    return JSONResponse(
        content={
            "ok": True,
            "job_id": job_id,
            "free_layout": free_layout,
            "layout_overrides": serialized_job["layout_overrides"],
            "job": serialized_job,
        }
    )
