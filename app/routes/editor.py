"""Etkileşimli stüdyo editörü okuma, varlık sunumu ve stok arama rotaları."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError

from app.db.database import record_status_transition
from app.routes.batches import validate_editor_text_edit
from app.services.background_pool import bind_manual_background_for_job
from app.services.stock_photo_service import (
    StockCandidateNotFoundError,
    StockDownloadError,
    StockPhotoError,
)
from app.services.variation_agent import VariationOutput, build_generated_props

from app.db.models import (
    CampaignBatch,
    ContentJob,
    JobStatus,
    LayoutOverrides,
    PhotoCropOverride,
    parse_layout_overrides,
)
from app.services.branch_service import BranchNotFoundError, get_branch
from app.services.template_registry import (
    TemplateNotFoundError,
    get_template,
    parse_template_manifest,
)
from app.services.variation_agent import build_brand_props
from app.web_app import AppContext, _guess_media_type, get_ctx, open_db

router = APIRouter(tags=["editor"])

_WRITE_BLOCKED_STATUSES = (
    JobStatus.TASLAK,
    JobStatus.RENDER_KUYRUKTA,
    JobStatus.PAYLASILDI,
)


class SelectedPhoto(BaseModel):
    provider: Literal["unsplash", "pixabay", "local_pool"]
    photo_id: str = Field(min_length=1)


class EditorDraftRequest(BaseModel):
    text_fields: dict[str, Any] = Field(default_factory=dict)
    caption: str | None = None
    stock_photo_query: str | None = None
    layout_overrides: dict[str, Any] | None = None
    selected_local_filename: str | None = None


class ApproveRenderRequest(BaseModel):
    text_fields: dict[str, Any] = Field(default_factory=dict)
    caption: str | None = None
    stock_photo_query: str | None = None
    layout_overrides: dict[str, Any] | None = None
    selected_photo: SelectedPhoto | None = None
    out_of_safe_zone_blocks: list[str] = Field(default_factory=list)
    confirm_safe_zone_overflow: bool = False


def _ensure_writable(job: ContentJob) -> None:
    if job.status in _WRITE_BLOCKED_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=_READ_ONLY_REASONS.get(job.status, "İş bu durumda düzenlenemez."),
        )


def _prepare_edit(
    conn: sqlite3.Connection,
    job: ContentJob,
    batch: CampaignBatch,
    *,
    text_fields: dict[str, Any],
    caption: str | None,
    layout_overrides: dict[str, Any] | None,
) -> tuple[Any, Any, dict[str, str], str, str | None, Any]:
    """Doğrulamaları DB'ye yazmadan yapar; (manifest, branch, alanlar, caption, overrides_json, parsed)."""
    try:
        branch = get_branch(conn, job.branch_id)
        template = get_template(conn, batch.concept_code)
    except (BranchNotFoundError, TemplateNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    manifest = parse_template_manifest(template)
    if not manifest.is_editor_enabled or manifest.editor is None:
        raise HTTPException(
            status_code=400,
            detail="Etkileşimli editör yalnızca statik POST konseptleri için etkindir.",
        )

    overrides_json: str | None = None
    parsed: LayoutOverrides | None = None
    if layout_overrides is not None:
        try:
            parsed = parse_layout_overrides(layout_overrides)
        except (ValueError, ValidationError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Düzen ayarları (layout_overrides) geçersiz: {exc}",
            ) from exc
        if parsed is not None:
            allowed = set(manifest.editor.editable_blocks)
            illegal = sorted(str(b) for b in parsed.blocks if b not in allowed)
            if illegal:
                raise HTTPException(
                    status_code=422,
                    detail=f"Bu konseptte düzenlenemeyen bloklar: {', '.join(illegal)}",
                )
        overrides_json = (
            "{}"
            if parsed is None or parsed.is_empty
            else json.dumps(parsed.model_dump(mode="json", exclude_none=True), ensure_ascii=False)
        )

    cleaned, caption_text, error = validate_editor_text_edit(
        conn,
        batch_id=batch.id,
        job_id=job.id,
        manifest=manifest,
        text_fields=text_fields,
        caption=caption,
        existing_text_fields=dict(job.text_fields or {}),
        existing_caption=job.caption or "",
    )
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    return manifest, branch, cleaned, caption_text, overrides_json, parsed


def _apply_text_and_status(
    conn: sqlite3.Connection,
    job: ContentJob,
    batch: CampaignBatch,
    manifest: Any,
    branch: Any,
    *,
    cleaned: dict[str, str],
    caption_text: str,
    overrides_json: str | None,
    stock_photo_query: str | None,
) -> ContentJob:
    """Metin/düzen/sorgu kaydı + durum geçişleri; commit çağırana aittir."""
    now = datetime.now(timezone.utc)
    transitions: list[tuple[JobStatus, JobStatus, str]] = []
    working = job
    if job.status in (JobStatus.RENDER_EDILDI, JobStatus.ONAYLANDI):
        working = working.transition_to(
            JobStatus.REVIZE_GEREKLI,
            by_operator=True,
            note="Operatör editörde düzenledi.",
            now=now,
        )
        transitions.append((job.status, JobStatus.REVIZE_GEREKLI, "Operatör editörde düzenledi."))
    if working.status in (JobStatus.REVIZE_GEREKLI, JobStatus.HATA):
        prev = working.status
        working = working.transition_to(
            JobStatus.METIN_HAZIR, note="Editörden kaydedildi.", now=now
        )
        transitions.append((prev, JobStatus.METIN_HAZIR, "Editörden kaydedildi."))

    output = VariationOutput(
        text_fields=cleaned, caption_body=caption_text, hashtags=working.hashtags
    )
    shared = job.generated_props.get("shared_params") or batch.shared_params
    generated_props = build_generated_props(branch, manifest, shared, output, caption_text)
    query = (
        stock_photo_query.strip()
        if stock_photo_query is not None
        else (job.stock_photo_query or "")
    )
    new_overrides = overrides_json if overrides_json is not None else (job.layout_overrides_json or "{}")
    updated = working.model_copy(
        update={
            "text_fields": cleaned,
            "caption": caption_text,
            "generated_props": generated_props,
            "error_message": None,
            "error_log": None,
            "updated_at": now,
        }
    )
    history_payload = [e.model_dump(mode="json") for e in updated.status_history]
    conn.execute(
        """
        UPDATE content_jobs
        SET status = ?, text_fields = ?, caption = ?, generated_props_json = ?,
            layout_overrides_json = ?, stock_photo_query = ?, error_message = NULL,
            error_log = NULL, status_history = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            updated.status.value,
            json.dumps(cleaned, ensure_ascii=False),
            caption_text,
            updated.generated_props_json,
            new_overrides,
            query,
            json.dumps(history_payload, ensure_ascii=False),
            now.isoformat(),
            job.id,
        ),
    )
    for from_st, to_st, note in transitions:
        record_status_transition(
            conn,
            job_id=job.id,
            from_status=from_st,
            to_status=to_st,
            actor="operator",
            note=note,
            created_at=now,
        )
    return updated


@router.post("/api/jobs/{job_id}/editor-draft")
def save_editor_draft(
    job_id: int, payload: EditorDraftRequest, request: Request
) -> JSONResponse:
    """Render başlatmadan metin, düzen ve arama terimini taslak olarak kaydeder."""
    ctx = get_ctx(request)
    with open_db(ctx) as conn:
        job, batch = _load_job_bundle(conn, job_id)
        _ensure_writable(job)
        manifest, branch, cleaned, caption_text, overrides_json, _ = _prepare_edit(
            conn,
            job,
            batch,
            text_fields=payload.text_fields,
            caption=payload.caption,
            layout_overrides=payload.layout_overrides,
        )
        try:
            if not conn.in_transaction:
                conn.execute("BEGIN")
            if payload.selected_local_filename:
                bind_manual_background_for_job(
                    conn,
                    job_id=job_id,
                    concept_code=batch.concept_code,
                    image_path=payload.selected_local_filename,
                    selection_source="manual_pool",
                    backgrounds_dir=ctx.backgrounds_dir,
                )
            updated = _apply_text_and_status(
                conn,
                job,
                batch,
                manifest,
                branch,
                cleaned=cleaned,
                caption_text=caption_text,
                overrides_json=overrides_json,
                stock_photo_query=payload.stock_photo_query,
            )
            conn.commit()
        except (ValueError, FileNotFoundError) as exc:
            conn.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception:
            conn.rollback()
            raise
        row = conn.execute(
            "SELECT layout_overrides_json, stock_photo_query FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
    return JSONResponse(
        content={
            "ok": True,
            "job_id": job_id,
            "status": updated.status.value,
            "text_fields": cleaned,
            "layout_overrides": json.loads(row["layout_overrides_json"] or "{}"),
            "stock_photo_query": row["stock_photo_query"] or "",
            "saved_notice": "Taslak kaydedildi ✓",
        }
    )


@router.post("/api/jobs/{job_id}/editor-reset")
def reset_editor_layout(job_id: int, request: Request) -> JSONResponse:
    """Yalnızca düzen ayarlarını sıfırlar; metin, seçili fotoğraf ve tema korunur."""
    ctx = get_ctx(request)
    with open_db(ctx) as conn:
        job, _batch = _load_job_bundle(conn, job_id)
        _ensure_writable(job)
        preserved: dict[str, Any] = {}
        if job.layout_overrides_json:
            try:
                existing = json.loads(job.layout_overrides_json)
                if isinstance(existing, dict):
                    for keep_key in (
                        "themeVariant",
                        "engineMode",
                        "agencyMode",
                        "headlineHighlight",
                        "artPreset",
                        "footerStyle",
                    ):
                        if existing.get(keep_key):
                            preserved[keep_key] = existing[keep_key]
            except json.JSONDecodeError:
                pass
        reset_json = json.dumps(preserved)
        with conn:
            conn.execute(
                "UPDATE content_jobs SET layout_overrides_json = ?, updated_at = ? WHERE id = ?",
                (reset_json, datetime.now(timezone.utc).isoformat(), job_id),
            )
    return JSONResponse(
        content={
            "ok": True,
            "job_id": job_id,
            "layout_overrides": preserved,
            "default_photo_crop": {"focalX": 50.0, "focalY": 20.0, "zoom": 1.0},
            "notice": "Konum ve kadraj ayarları varsayılana sıfırlandı.",
        }
    )


@router.post("/api/jobs/{job_id}/approve-render")
def approve_render(
    job_id: int, payload: ApproveRenderRequest, request: Request
) -> JSONResponse:
    """Atomik: görsel bağla → metin/düzen kaydet → RENDER_KUYRUKTA (asla ONAYLANDI değil)."""
    ctx = get_ctx(request)
    with open_db(ctx) as conn:
        job, batch = _load_job_bundle(conn, job_id)
        _ensure_writable(job)
        manifest, branch, cleaned, caption_text, overrides_json, _ = _prepare_edit(
            conn,
            job,
            batch,
            text_fields=payload.text_fields,
            caption=payload.caption,
            layout_overrides=payload.layout_overrides,
        )
        full_canvas_compositions = {
            "AgencyPosterPost",
            "BrandOverlayPost",
            "EditorialCardPost",
            "ScholarshipExamPost",
        }
        effective_out_of_safe_zone = [
            block_id
            for block_id in payload.out_of_safe_zone_blocks
            if not (
                manifest.renderer_composition_id in full_canvas_compositions
                and (
                    block_id == "media_block"
                    or (
                        block_id == "footer_logo"
                        and manifest.renderer_composition_id == "AgencyPosterPost"
                    )
                )
            )
        ]
        if effective_out_of_safe_zone and payload.confirm_safe_zone_overflow is not True:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": "Güvenli alan dışında bloklar var; açık onay gerekiyor.",
                    "out_of_safe_zone_blocks": effective_out_of_safe_zone,
                },
            )

        warnings: list[str] = []
        bind_path: str | None = None
        bind_source = "manual_pool"
        photo = payload.selected_photo
        # Adım 1a: indirme / yerel kopya (iş kaydına dokunmaz)
        if photo is not None:
            if photo.provider == "local_pool":
                bind_path = photo.photo_id
            else:
                try:
                    result = ctx.stock_photo_service.download_or_reuse(
                        conn,
                        provider=photo.provider,
                        photo_id=photo.photo_id,
                        concept_code=batch.concept_code,
                        job_id=job_id,
                    )
                except StockCandidateNotFoundError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                except (StockDownloadError, StockPhotoError):
                    raise HTTPException(
                        status_code=502,
                        detail="Fotoğraf indirilemedi; Tekrar Dene veya Yerel Havuzdan Seç kullanın.",
                    )
                bind_path = str(result.local_path)
                bind_source = "stock"
                warnings.extend(result.warnings)

        try:
            if not conn.in_transaction:
                conn.execute("BEGIN")
            # Adım 1b: bağlama
            if bind_path is not None:
                bind_manual_background_for_job(
                    conn,
                    job_id=job_id,
                    concept_code=batch.concept_code,
                    image_path=bind_path,
                    selection_source=bind_source,
                    backgrounds_dir=ctx.backgrounds_dir,
                )
            # Adım 2: metin + düzen + sorgu
            updated = _apply_text_and_status(
                conn,
                job,
                batch,
                manifest,
                branch,
                cleaned=cleaned,
                caption_text=caption_text,
                overrides_json=overrides_json,
                stock_photo_query=payload.stock_photo_query,
            )
            for warning in warnings:
                record_status_transition(
                    conn,
                    job_id=job_id,
                    from_status=updated.status,
                    to_status=updated.status,
                    actor="operator",
                    note=warning,
                )
            # Adım 3: RENDER_KUYRUKTA (enqueue_job kaydı commit eder)
            queued = ctx.render_worker.enqueue_job(conn, job_id, by_operator=True)
            conn.commit()
        except (ValueError, FileNotFoundError) as exc:
            conn.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception:
            conn.rollback()
            raise
        bg_row = conn.execute(
            "SELECT background_image_path FROM content_jobs WHERE id = ?", (job_id,)
        ).fetchone()
    return JSONResponse(
        content={
            "ok": True,
            "job_id": job_id,
            "status": queued.status.value,
            "background_image_path": bg_row["background_image_path"],
            "warnings": warnings,
            "redirect_url": f"/batches/{batch.id}#job-{job_id}",
        }
    )

_READ_ONLY_REASONS: dict[JobStatus, str] = {
    JobStatus.TASLAK: (
        "İş henüz Taslak durumunda; metin üretimi tamamlandıktan sonra düzenlenebilir."
    ),
    JobStatus.RENDER_KUYRUKTA: (
        "İş şu anda render kuyruğunda; render tamamlanana kadar salt okunurdur."
    ),
    JobStatus.PAYLASILDI: (
        "Bu içerik paylaşıldı olarak işaretlendi; düzenleme için önce panodan Revize İste ile kilidi açın."
    ),
}

_THIRD_PARTY_BRAND_REMINDER = (
    "Seçilen fotoğrafta üçüncü taraf logo, marka veya metin bulunmadığından emin olun."
)


def _load_job_bundle(
    conn: sqlite3.Connection,
    job_id: int,
) -> tuple[ContentJob, CampaignBatch]:
    job_row = conn.execute(
        "SELECT * FROM content_jobs WHERE id = ?",
        (job_id,),
    ).fetchone()
    if job_row is None:
        raise HTTPException(
            status_code=404,
            detail=f"İçerik işi bulunamadı (job_id={job_id}).",
        )
    job = ContentJob.from_row(job_row)
    batch_row = conn.execute(
        "SELECT * FROM campaign_batches WHERE id = ?",
        (job.batch_id,),
    ).fetchone()
    if batch_row is None:
        raise HTTPException(
            status_code=404,
            detail=f"Kampanya partisi bulunamadı (batch_id={job.batch_id}).",
        )
    return job, CampaignBatch.from_row(batch_row)


def _resolve_candidate_path(base_dir: Path, raw_path: str) -> Path | None:
    cleaned = str(raw_path or "").strip()
    if not cleaned:
        return None
    candidate = Path(cleaned)
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    try:
        return candidate.resolve()
    except (OSError, ValueError):
        return None


def _is_within_any(path: Path, roots: list[Path]) -> bool:
    for root in roots:
        try:
            if path.is_relative_to(root):
                return True
        except ValueError:
            continue
    return False


def _resolve_background_source(
    conn: sqlite3.Connection,
    ctx: AppContext,
    job: ContentJob,
    concept_code: str,
) -> dict[str, Any] | None:
    raw_bg = (job.background_image_path or "").strip()
    if not raw_bg:
        return None

    asset = ctx.stock_photo_service.get_asset_by_local_path(conn, raw_bg)
    if asset is not None:
        return {
            "provider": asset.provider,
            "photo_id": asset.photo_id,
            "photographer_name": asset.photographer_name,
            "source_page_url": asset.source_page_url,
        }

    bg_filename = Path(raw_bg).name
    usage_row = conn.execute(
        """
        SELECT selection_source
        FROM background_asset_usage
        WHERE job_id = ? AND concept_code = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (job.id, concept_code),
    ).fetchone()
    provider = "local_pool"
    if usage_row is not None and usage_row["selection_source"] == "auto":
        provider = "auto"

    return {
        "provider": provider,
        "photo_id": bg_filename,
        "photographer_name": "",
        "source_page_url": "",
    }


@router.get("/jobs/{job_id}/editor", response_class=HTMLResponse)
def editor_page(job_id: int, request: Request) -> HTMLResponse:
    """Çevrimdışı etkileşimli stüdyo editörü HTML sayfasını döndürür."""
    ctx = get_ctx(request)
    with open_db(ctx) as conn:
        job, batch = _load_job_bundle(conn, job_id)
        try:
            template = get_template(conn, batch.concept_code)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        manifest = parse_template_manifest(template)

    if not manifest.is_editor_enabled:
        return ctx.jinja.TemplateResponse(
            request=request,
            name="editor/editor.html",
            context={
                "unsupported_scope": True,
                "job_id": job_id,
                "batch_id": batch.id,
                "concept_code": manifest.code,
                "concept_name": manifest.name,
                "media_type": manifest.media_type.value,
            },
            status_code=409,
        )

    return ctx.jinja.TemplateResponse(
        request=request,
        name="editor/editor.html",
        context={
            "unsupported_scope": False,
            "job_id": job_id,
        },
        status_code=200,
    )


@router.get("/api/jobs/{job_id}/editor-context")
def get_editor_context(job_id: int, request: Request) -> JSONResponse:
    """Editör arayüzü başlangıç durumunu, manifest kurallarını ve props'ları döndürür."""
    ctx = get_ctx(request)
    with open_db(ctx) as conn:
        job, batch = _load_job_bundle(conn, job_id)
        try:
            branch = get_branch(conn, job.branch_id)
            template = get_template(conn, batch.concept_code)
        except (BranchNotFoundError, TemplateNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        manifest = parse_template_manifest(template)
        if not manifest.is_editor_enabled or manifest.editor is None:
            raise HTTPException(
                status_code=400,
                detail="Etkileşimli editör yalnızca statik POST konseptleri için etkindir.",
            )

        read_only = job.status in _READ_ONLY_REASONS
        read_only_reason = _READ_ONLY_REASONS.get(job.status)

        parsed_overrides: LayoutOverrides | None = None
        layout_overrides_error: str | None = None
        try:
            parsed_overrides = parse_layout_overrides(job.layout_overrides_json)
        except (ValueError, ValidationError) as exc:
            layout_overrides_error = (
                f"Kayıtlı düzen ayarları geçersiz ({exc}); varsayılan düzen gösteriliyor."
            )

        allowed_blocks = set(manifest.editor.editable_blocks)
        ignored_blocks: list[str] = []
        filtered_blocks: dict[str, dict[str, float]] = {}
        if parsed_overrides is not None:
            for block_id, transform in parsed_overrides.blocks.items():
                if block_id in allowed_blocks:
                    filtered_blocks[block_id] = transform.model_dump(mode="json")
                else:
                    ignored_blocks.append(block_id)

        photo_crop = (
            parsed_overrides.photoCrop
            if parsed_overrides is not None and parsed_overrides.photoCrop is not None
            else PhotoCropOverride()
        )
        layout_overrides_payload: dict[str, Any] = {
            "version": 1,
            "photoCrop": photo_crop.model_dump(mode="json"),
            "blocks": filtered_blocks,
        }
        if parsed_overrides is not None:
            layout_overrides_payload.update(
                {
                    "themeVariant": parsed_overrides.themeVariant,
                    "overlayMode": parsed_overrides.overlayMode,
                    "showTextOverlay": parsed_overrides.showTextOverlay,
                    "showContactStrip": parsed_overrides.showContactStrip,
                    "logoTone": parsed_overrides.logoTone,
                    "fontPreset": parsed_overrides.fontPreset,
                    "designVariant": parsed_overrides.designVariant,
                }
            )
            if parsed_overrides.agencyMode is not None:
                layout_overrides_payload["agencyMode"] = parsed_overrides.agencyMode
            if parsed_overrides.engineMode is not None:
                layout_overrides_payload["engineMode"] = parsed_overrides.engineMode
            if parsed_overrides.headlineHighlight is not None:
                layout_overrides_payload["headlineHighlight"] = parsed_overrides.headlineHighlight
            if parsed_overrides.artPreset is not None:
                layout_overrides_payload["artPreset"] = parsed_overrides.artPreset
            if parsed_overrides.footerStyle is not None:
                layout_overrides_payload["footerStyle"] = parsed_overrides.footerStyle
            if parsed_overrides.freeLayout is not None:
                layout_overrides_payload["freeLayout"] = parsed_overrides.freeLayout
        has_saved_overrides = bool(
            parsed_overrides is not None and not parsed_overrides.is_empty
        )

        initial_search_query = ctx.stock_photo_service.resolve_initial_query(
            stock_photo_query=job.stock_photo_query,
            generated_props=job.generated_props,
            default_stock_queries=manifest.editor.default_stock_queries,
        )

        shared_params = dict(
            job.generated_props.get("shared_params") or batch.shared_params
        )
        if isinstance(getattr(template, "recipe", None), Mapping):
            from app.services.render_worker import _merge_recipe_defaults_into_shared_params

            shared_params = _merge_recipe_defaults_into_shared_params(
                shared_params,
                template.recipe,
                render_engine=getattr(template, "render_engine", None),
                media_type=getattr(template, "media_type", None),
            )
        if manifest.renderer_composition_id == "AgencyPosterPost":
            raw_eng = str(
                layout_overrides_payload.get("engineMode")
                or shared_params.get("engine_mode")
                or shared_params.get("agency_mode")
                or ""
            ).strip()
            if raw_eng in ("ai_full_art", "vision_layout", "structured_card"):
                layout_overrides_payload.setdefault("engineMode", raw_eng)
                layout_overrides_payload.setdefault(
                    "agencyMode",
                    "ai_full_art" if raw_eng == "ai_full_art" else "vision_layout",
                )
            raw_hl = str(
                layout_overrides_payload.get("headlineHighlight")
                or shared_params.get("headline_highlight")
                or ""
            ).strip()
            if raw_hl in ("none", "red_strip", "yellow_strip"):
                layout_overrides_payload.setdefault("headlineHighlight", raw_hl)
            raw_preset = str(
                layout_overrides_payload.get("artPreset")
                or shared_params.get("art_preset")
                or ""
            ).strip()
            if raw_preset:
                layout_overrides_payload.setdefault("artPreset", raw_preset)
            raw_footer = str(
                layout_overrides_payload.get("footerStyle")
                or shared_params.get("footer_style")
                or ""
            ).strip()
            if raw_footer in ("centered_emblem", "solid_bar", "floating_pill", "minimal_transparent"):
                layout_overrides_payload.setdefault("footerStyle", raw_footer)
            if job.background_image_path and job.background_image_path.strip():
                from app.services.render_worker import _detect_agency_footer_is_light

                detected_light = _detect_agency_footer_is_light(
                    job.background_image_path.strip(),
                    base_dir=ctx.base_dir,
                )
                if detected_light is not None and not shared_params.get("background_tone"):
                    shared_params["background_tone"] = "light" if detected_light else "navy"
        text_fields = dict(job.text_fields or job.generated_props.get("text_fields") or {})
        raw_brand_props = build_brand_props(branch, shared_params=shared_params)
        tone = shared_params.get("background_tone")

        light_url = (
            f"/api/jobs/{job_id}/asset?kind=logo&variant=light"
            if branch.logo_path and branch.logo_path.strip()
            else None
        )
        dark_url = (
            f"/api/jobs/{job_id}/asset?kind=logo&variant=dark"
            if branch.logo_dark_path and branch.logo_dark_path.strip()
            else None
        )
        effective_logo_url = (
            dark_url
            if tone == "light" and dark_url is not None
            else (light_url or dark_url)
        )
        raw_brand_props["logo_path"] = light_url
        raw_brand_props["logo_dark_path"] = dark_url
        raw_brand_props["effective_logo_path"] = effective_logo_url

        bg_url: str | None = None
        if job.background_image_path and job.background_image_path.strip():
            bg_url = f"/api/jobs/{job_id}/asset?kind=job_bg"
        else:
            for candidate_key in ("background_image", "base_image_path", "background_asset_path"):
                candidate_val = shared_params.get(candidate_key)
                if isinstance(candidate_val, str) and candidate_val.strip():
                    bg_url = candidate_val.strip()
                    break
            if bg_url is None:
                gen_bg = job.generated_props.get("background_image")
                if isinstance(gen_bg, str) and gen_bg.strip():
                    bg_url = gen_bg.strip()

        background_source = _resolve_background_source(
            conn, ctx, job, manifest.code
        )

        available_providers = ctx.stock_photo_service.available_providers()
        offline_fallback_only = len(available_providers) == 0
        provider_status_message = (
            "Stok fotoğraf anahtarı tanımlı değil – yerel havuz kullanılıyor."
            if offline_fallback_only
            else None
        )

    safe_zone_model = manifest.safe_zone
    safe_zone_dict = (
        safe_zone_model.model_dump(mode="json")
        if safe_zone_model is not None
        else {"top": 60, "bottom": 60, "left": 60, "right": 60}
    )

    payload = {
        "job": {
            "id": job.id,
            "batch_id": job.batch_id,
            "branch_id": job.branch_id,
            "status": job.status.value,
            "read_only": read_only,
            "read_only_reason": read_only_reason,
            "revision": job.revision,
            "text_fields": text_fields,
            "caption": job.caption,
            "background_image_path": job.background_image_path,
            "background_source": background_source,
            "stock_photo_query": job.stock_photo_query or "",
            "initial_search_query": initial_search_query,
            "layout_overrides": layout_overrides_payload,
            "has_saved_overrides": has_saved_overrides,
            "layout_overrides_error": layout_overrides_error,
            "ignored_blocks": ignored_blocks,
        },
        "concept": {
            "code": manifest.code,
            "name": manifest.name,
            "version": manifest.version,
            "composition_id": manifest.renderer_composition_id,
            "width": manifest.width,
            "height": manifest.height,
            "safe_zone": safe_zone_dict,
            "editor": manifest.editor.model_dump(mode="json"),
            "text_field_specs": [
                field.model_dump(mode="json") for field in manifest.text_fields
            ],
        },
        "render_props": {
            "shared_params": shared_params,
            "text_fields": text_fields,
            "brand_props": raw_brand_props,
            "background_image": bg_url,
        },
        "stock_providers": {
            "available": available_providers,
            "default_provider_filter": "all",
            "offline_fallback_only": offline_fallback_only,
            "status_message": provider_status_message,
        },
        "notices": {
            "third_party_brand_reminder": _THIRD_PARTY_BRAND_REMINDER,
        },
    }
    return JSONResponse(content=payload)


@router.get("/api/jobs/{job_id}/asset")
def serve_editor_asset(
    job_id: int,
    request: Request,
    kind: Literal["job_bg", "pool", "campaign", "logo"] | None = Query(default=None),
    filename: str | None = Query(default=None),
    variant: Literal["light", "dark"] | None = Query(default=None),
    src: str | None = Query(default=None),
) -> FileResponse:
    """Editör önizlemesi için yerel görsel ve logoları path traversal korumasıyla sunar."""
    ctx = get_ctx(request)
    with open_db(ctx) as conn:
        job, batch = _load_job_bundle(conn, job_id)
        try:
            branch = get_branch(conn, job.branch_id)
        except BranchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    backgrounds_root = ctx.backgrounds_dir.resolve()
    concept_pool_root = (ctx.backgrounds_dir / batch.concept_code).resolve()
    campaign_root = ctx.campaign_assets_dir.resolve()
    logos_root = ctx.logos_dir.resolve()

    resolved_target: Path | None = None

    if kind == "logo":
        chosen_variant = variant or "light"
        raw_logo = branch.logo_path if chosen_variant == "light" else branch.logo_dark_path
        if not raw_logo or not raw_logo.strip():
            raise HTTPException(status_code=404, detail="Şube logosu tanımlı değil.")
        candidate = _resolve_candidate_path(ctx.base_dir, raw_logo)
        if candidate is None or not candidate.is_relative_to(logos_root):
            raise HTTPException(status_code=403, detail="Yetkisiz logo yolu.")
        resolved_target = candidate

    elif kind == "pool":
        if not filename or not filename.strip():
            raise HTTPException(status_code=400, detail="Havuz dosya adı (filename) gereklidir.")
        clean_name = filename.strip()
        if "/" in clean_name or "\\" in clean_name or ".." in clean_name:
            raise HTTPException(status_code=403, detail="Geçersiz havuz dosya yolu.")
        candidate = (concept_pool_root / clean_name).resolve()
        if not candidate.is_relative_to(concept_pool_root):
            raise HTTPException(status_code=403, detail="Yetkisiz havuz yolu.")
        resolved_target = candidate

    elif kind == "job_bg":
        raw_bg = (job.background_image_path or "").strip()
        if not raw_bg:
            shared_params = job.generated_props.get("shared_params") or batch.shared_params
            for key in ("background_image", "base_image_path", "background_asset_path"):
                val = shared_params.get(key) if isinstance(shared_params, dict) else None
                if isinstance(val, str) and val.strip():
                    raw_bg = val.strip()
                    break
        if not raw_bg:
            raise HTTPException(status_code=404, detail="İş için arka plan görseli tanımlı değil.")
        candidate = _resolve_candidate_path(ctx.base_dir, raw_bg)
        if candidate is None or not _is_within_any(
            candidate, [backgrounds_root, campaign_root, logos_root]
        ):
            raise HTTPException(status_code=403, detail="Yetkisiz arka plan yolu.")
        resolved_target = candidate

    elif kind == "campaign" or (src is not None and src.strip()):
        raw_src = (src or "").strip()
        if not raw_src:
            raise HTTPException(status_code=400, detail="Varlık yolu (src) gereklidir.")
        candidate = _resolve_candidate_path(ctx.base_dir, raw_src)
        if candidate is None:
            raise HTTPException(status_code=403, detail="Geçersiz varlık yolu.")

        allowed_logo_paths: list[Path] = []
        for raw_logo in (branch.logo_path, branch.logo_dark_path):
            if raw_logo and raw_logo.strip():
                resolved_logo = _resolve_candidate_path(ctx.base_dir, raw_logo)
                if resolved_logo is not None and resolved_logo.is_relative_to(logos_root):
                    allowed_logo_paths.append(resolved_logo)

        allowed_job_bg: Path | None = None
        if job.background_image_path and job.background_image_path.strip():
            cand_bg = _resolve_candidate_path(ctx.base_dir, job.background_image_path)
            if cand_bg is not None and cand_bg.is_relative_to(backgrounds_root):
                allowed_job_bg = cand_bg

        is_allowed = (
            candidate.is_relative_to(concept_pool_root)
            or candidate.is_relative_to(campaign_root)
            or (allowed_job_bg is not None and candidate == allowed_job_bg)
            or candidate in allowed_logo_paths
        )
        if not is_allowed:
            raise HTTPException(status_code=403, detail="Yetkisiz varlık yolu.")
        resolved_target = candidate

    else:
        raise HTTPException(
            status_code=400,
            detail="Geçerli bir varlık türü (kind) veya yol (src) belirtilmelidir.",
        )

    if resolved_target is None or not resolved_target.is_file():
        raise HTTPException(status_code=404, detail="Varlık dosyası diskte bulunamadı.")

    return FileResponse(
        path=resolved_target,
        media_type=_guess_media_type(resolved_target),
        filename=resolved_target.name,
    )


@router.get("/api/stock-photos/search")
def search_stock_photos(
    request: Request,
    concept: str = Query(..., min_length=1),
    job_id: int = Query(..., ge=1),
    query: str = Query(default=""),
    provider: Literal["all", "unsplash", "pixabay", "local_pool"] = Query(default="all"),
    force_refresh: bool = Query(default=False),
) -> JSONResponse:
    """Çoklu sağlayıcılı stok fotoğraf araması veya yerel havuz fallback sonuçlarını döndürür."""
    ctx = get_ctx(request)
    with open_db(ctx) as conn:
        try:
            template = get_template(conn, concept)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        manifest = parse_template_manifest(template)

        orientation = (
            manifest.editor.photo_orientation
            if manifest.editor is not None
            else "portrait"
        )
        target_frame_width = (
            manifest.editor.target_frame_width
            if manifest.editor is not None
            else manifest.width
        )
        target_frame_height = (
            manifest.editor.target_frame_height
            if manifest.editor is not None
            else manifest.height
        )

        zoom = 1.0
        job_row = conn.execute(
            "SELECT id, layout_overrides_json FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if job_row is not None:
            try:
                parsed_ov = parse_layout_overrides(job_row["layout_overrides_json"])
                if parsed_ov is not None and parsed_ov.photoCrop is not None:
                    zoom = float(parsed_ov.photoCrop.zoom)
            except (ValueError, ValidationError):
                zoom = 1.0

            cleaned_query = query.strip()
            if cleaned_query:
                now_iso = datetime.now(timezone.utc).isoformat()
                with conn:
                    conn.execute(
                        "UPDATE content_jobs SET stock_photo_query = ?, updated_at = ? WHERE id = ?",
                        (cleaned_query, now_iso, job_id),
                    )

        result = ctx.stock_photo_service.search(
            conn,
            concept_code=manifest.code,
            query=query,
            orientation=orientation,
            provider_filter=provider,
            job_id=job_id,
            target_frame_width=target_frame_width,
            target_frame_height=target_frame_height,
            zoom=zoom,
            force_refresh=force_refresh,
        )

    return JSONResponse(content=result.model_dump(mode="json"))
