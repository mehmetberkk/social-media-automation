"""React Stüdyo arayüzü (/studio) için JSON API v1 katmanı."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import unicodedata
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.db.models import (
    BranchAccount,
    CampaignBatch,
    ContentJob,
    JobStatus,
    MediaType,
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
    perform_enqueue_batch_jobs,
    perform_regenerate_job,
    perform_retry_batch_job,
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
from app.services.background_pool import (
    VALID_BACKGROUND_EXTENSIONS,
    list_concept_backgrounds,
    parse_background_preset,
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


class BatchEnqueueRequest(BaseModel):
    """Partide seçili veya tüm hazır işleri kuyruğa alma isteği."""

    job_ids: list[int] = Field(default_factory=list)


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


def _resolve_template_preview_url(
    conn: sqlite3.Connection,
    ctx: AppContext,
    concept_code: str,
    pool_files: list[Path],
) -> str | None:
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


def _serialize_template(
    conn: sqlite3.Connection,
    ctx: AppContext,
    tpl: RegisteredConceptTemplate,
) -> dict[str, Any]:
    manifest = parse_template_manifest(tpl)
    safe_zone = manifest.safe_zone or get_default_safe_zone(manifest.media_type)
    pool_files = list_concept_backgrounds(tpl.code, backgrounds_dir=ctx.backgrounds_dir)
    preview_url = _resolve_template_preview_url(conn, ctx, tpl.code, pool_files)
    return {
        "code": tpl.code,
        "name": tpl.name,
        "format": manifest.media_type.value,
        "media_type": manifest.media_type.value,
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
        "is_selectable": is_template_selectable_for_batch(tpl),
        "is_editor_enabled": manifest.is_editor_enabled,
        "approved_at": _iso_or_none(tpl.visual_approved_at),
        "text_field_specs": [f.model_dump(mode="json") for f in manifest.text_fields],
        "shared_field_specs": [f.model_dump(mode="json") for f in manifest.shared_fields],
        "required_brand_fields": list(manifest.branch_bindings),
        "pool_count": len(pool_files),
        "preview_url": preview_url,
    }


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
        "is_video": is_video_path(job.output_media_path),
        "warnings": warnings,
        "error_message": job.error_message,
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

    cleaned_concept = concept_code.strip() if concept_code and concept_code.strip() else None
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
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Tüm kayıtlı şablonları havuz sayısı ve önizleme URL'iyle döndürür."""
    with open_db(ctx) as conn:
        templates = list_templates(conn, active_only=False)
        items = [_serialize_template(conn, ctx, tpl) for tpl in templates]
    return JSONResponse(content={"templates": items})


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

    candidate.unlink()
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

    if field_errors or manifest is None:
        first_msg = next(iter(field_errors.values()), "Kampanya partisi oluşturulamadı.")
        return JSONResponse(
            status_code=422,
            content={
                "detail": first_msg,
                "field_errors": field_errors,
            },
        )

    with open_db(ctx) as conn:
        batch_id = create_batch_and_generate(
            conn,
            ctx,
            manifest=manifest,
            target_date=target_date,
            shared_params=shared_params,
            selected_ids=selected_ids,
        )
        payload = _build_batch_detail_payload(conn, ctx, batch_id)

    return JSONResponse(
        status_code=201,
        content={
            "batch_id": batch_id,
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
        approved_count = perform_approve_all_batch_jobs(conn, batch_id)
        payload = _build_batch_detail_payload(conn, ctx, batch_id)
    return JSONResponse(
        content={
            "ok": True,
            "batch_id": batch_id,
            "approved_count": approved_count,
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


@router.post("/batches/{batch_id}/jobs/{job_id}/regenerate")
def api_regenerate_batch_job(
    batch_id: int,
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """Tek bir iş için metin varyasyonunu yeniden üretir."""
    with open_db(ctx) as conn:
        batch, manifest, branch, job_out, card_error, saved_notice = perform_regenerate_job(
            conn, ctx, batch_id, job_id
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
        }
    )


@router.post("/batches/{batch_id}/jobs/{job_id}/retry")
def api_retry_batch_job(
    batch_id: int,
    job_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    """HATA durumundaki tek işi yeniden render kuyruğuna alır."""
    with open_db(ctx) as conn:
        batch, manifest, branch, updated_job = perform_retry_batch_job(
            conn, ctx, batch_id, job_id
        )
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
