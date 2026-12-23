"""Kampanya partisi oluşturma, dinamik şablon formu, metin inceleme/onay ve render kuyruğu rotaları."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Mapping
from datetime import date, datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.db.database import record_status_transition
from app.db.models import (
    BranchMode,
    CampaignBatch,
    ContentJob,
    InvalidTransitionError,
    JobStatus,
)
from app.routes._uploads import (
    CAMPAIGN_ASSET_EXTENSIONS,
    VIDEO_OVERLAY_EXTENSIONS,
    UploadValidationError,
    has_uploaded_file,
    save_upload_file,
)
from app.services.media_probe import (
    MediaProbeError,
    compute_reel_duration_frames,
    probe_video_metadata,
)
from app.services.background_pool import (
    assign_background_for_job,
    bind_manual_background_for_job,
    has_manual_background_image,
    list_concept_backgrounds,
    order_pool_for_batch,
    parse_background_preset,
)
from app.services.branch_service import (
    BranchAccount,
    BranchServiceError,
    get_branch,
    list_branches,
    validate_branch_for_generation,
    validate_branches_for_batch,
)
from app.services.render_worker import (
    RenderError,
    _merge_recipe_defaults_into_shared_params,
    ensure_agency_job_background,
    is_agency_poster_template,
    resolve_agency_modes,
)
from app.services.template_registry import (
    FORBIDDEN_TEXT_FIELD_NAMES,
    PILOT_TEMPLATE_CODES,
    TURKISH_STRESS_CHARS,
    ConceptManifest,
    RegisteredConceptTemplate,
    TemplateActivationError,
    TemplateNotFoundError,
    approve_and_activate_template,
    get_template,
    get_template_manifest,
    is_template_selectable_for_batch,
    list_selectable_templates,
    list_templates,
    parse_template_manifest,
    validate_template_layout_constraints,
)
from app.services.variation_agent import (
    VariationError,
    VariationOutput,
    build_generated_props,
    is_cross_branch_unique_field,
)
from app.web_app import AppContext, get_ctx, open_db

router = APIRouter(prefix="/batches", tags=["batches"])

_NON_ALNUM_RE = re.compile(r"[^\w\s]", flags=re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+", flags=re.UNICODE)


def _normalize_turkish_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = normalized.replace("İ", "i").replace("I", "ı").lower()
    normalized = _NON_ALNUM_RE.sub(" ", normalized)
    return _WHITESPACE_RE.sub(" ", normalized).strip()


normalize_turkish_text = _normalize_turkish_text


def check_cross_branch_duplicate_error(
    conn: sqlite3.Connection,
    *,
    batch_id: int,
    job_id: int,
    manifest: ConceptManifest,
    cleaned_fields: Mapping[str, str],
    caption_text: str,
) -> str | None:
    """Yalnızca şubeye özgü yaratıcı alanlar ve caption üzerinde Türkçe normalize kopya kontrolü yapar."""
    other_rows = conn.execute(
        """
        SELECT cj.text_fields, cj.caption, ba.display_name AS branch_display_name
        FROM content_jobs cj
        JOIN branch_accounts ba ON ba.id = cj.branch_id
        WHERE cj.batch_id = ? AND cj.id != ?
        """,
        (batch_id, job_id),
    ).fetchall()
    norm_caption = _normalize_turkish_text(caption_text)
    for other_row in other_rows:
        other_name = str(other_row["branch_display_name"])
        other_fields = json.loads(other_row["text_fields"] or "{}")
        for spec in manifest.text_fields:
            if spec.name in FORBIDDEN_TEXT_FIELD_NAMES:
                continue
            if not is_cross_branch_unique_field(spec.name, manifest):
                continue
            norm_val = _normalize_turkish_text(cleaned_fields.get(spec.name, ""))
            if norm_val and norm_val == _normalize_turkish_text(str(other_fields.get(spec.name, ""))):
                return (
                    f"'{spec.label}' alanı aynı partideki '{other_name}' şubesiyle aynı "
                    "(normalize kopya tespit edildi). Lütfen bu şube için özgün bir metin girin."
                )
        if norm_caption and norm_caption == _normalize_turkish_text(str(other_row["caption"] or "")):
            return (
                f"Instagram açıklaması (caption) aynı partideki '{other_name}' şubesiyle aynı "
                "(normalize kopya tespit edildi). Lütfen bu şube için özgün bir açıklama girin."
            )
    return None


def validate_editor_text_edit(
    conn: sqlite3.Connection,
    *,
    batch_id: int,
    job_id: int,
    manifest: ConceptManifest,
    text_fields: dict[str, Any],
    caption: str | None,
    existing_text_fields: dict[str, Any] | None = None,
    existing_caption: str = "",
    skip_duplicate_check: bool | None = None,
) -> tuple[dict[str, str], str, str | None]:
    """Editör metin doğrulaması: max_chars, zorunlu alan, yaratıcı alanlarda Türkçe benzersizlik.

    Şube/marka alanları (FORBIDDEN_TEXT_FIELD_NAMES) ve manifest dışı alanlar değiştirilemez.
    Ortak olgusal/yapısal alanlar (exam_date, exam_days, target_grades, cta_text vb.)
    çapraz-şube kopya reddinden muaftır.
    Dönüş: (temizlenmiş alanlar, caption, hata mesajı | None).
    """
    spec_names = {spec.name for spec in manifest.text_fields}
    for key in text_fields:
        if key in FORBIDDEN_TEXT_FIELD_NAMES:
            return {}, existing_caption, f"'{key}' alanı değiştirilemez (şube/marka verisi)."
        if key not in spec_names:
            return {}, existing_caption, f"Bilinmeyen metin alanı: '{key}'."

    base = dict(existing_text_fields or {})
    cleaned: dict[str, str] = {}
    for spec in manifest.text_fields:
        if spec.name in FORBIDDEN_TEXT_FIELD_NAMES:
            continue
        raw = text_fields.get(spec.name, base.get(spec.name, ""))
        val = str(raw or "").strip()
        cleaned[spec.name] = val
        if spec.required and not val:
            return {}, existing_caption, f"'{spec.label}' alanı boş bırakılamaz."
        if len(val) > spec.max_chars:
            return (
                {},
                existing_caption,
                f"'{spec.label}' alanı en fazla {spec.max_chars} karakter olabilir "
                f"(girilen: {len(val)}).",
            )

    caption_text = (existing_caption if caption is None else caption).strip()
    if manifest.caption_rules.required and not caption_text:
        return {}, caption_text, "Instagram açıklaması (caption) boş bırakılamaz."
    caption_max = getattr(manifest.caption_rules, "max_chars", None)
    if caption_max and len(caption_text) > caption_max:
        return (
            {},
            caption_text,
            f"Instagram açıklaması (caption) en fazla {caption_max} karakter olabilir "
            f"(girilen: {len(caption_text)}).",
        )

    if skip_duplicate_check is None:
        batch_mode_row = conn.execute(
            "SELECT branch_mode FROM campaign_batches WHERE id = ?",
            (batch_id,),
        ).fetchone()
        effective_skip_dup = bool(
            batch_mode_row is not None
            and "branch_mode" in batch_mode_row.keys()
            and str(batch_mode_row["branch_mode"] or "").strip() == "logo_only"
        )
    else:
        effective_skip_dup = bool(skip_duplicate_check)

    if not effective_skip_dup:
        dup_error = check_cross_branch_duplicate_error(
            conn,
            batch_id=batch_id,
            job_id=job_id,
            manifest=manifest,
            cleaned_fields=cleaned,
            caption_text=caption_text,
        )
        if dup_error is not None:
            return {}, caption_text, dup_error
    return cleaned, caption_text, None


class BatchFormValidationError(ValueError):
    """Parti formu alan doğrulama hatası (field_errors haritası ile)."""

    def __init__(self, message: str, *, field_errors: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.field_errors: dict[str, str] = field_errors or {}


def _default_shared_params(manifest: ConceptManifest) -> dict[str, Any]:
    defaults: dict[str, Any] = {}
    for field in manifest.shared_fields:
        if field.default is not None:
            defaults[field.name] = field.default
        elif field.type == "select" and field.options:
            defaults[field.name] = field.options[0]
        elif field.type == "bool":
            defaults[field.name] = False
        elif field.type == "asset_list":
            defaults[field.name] = []
        else:
            defaults[field.name] = ""
    return defaults


def _build_branch_items(
    conn: sqlite3.Connection,
    manifest: ConceptManifest | None,
    shared_params: dict[str, Any],
    *,
    ctx: AppContext,
    selected_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    active_branches = list_branches(conn, active_only=True)
    items: list[dict[str, Any]] = []
    for branch in active_branches:
        check = validate_branch_for_generation(
            branch,
            manifest,
            shared_params=shared_params,
            base_dir=ctx.base_dir,
        )
        items.append(
            {
                "branch": branch,
                "validation": check,
                "selected": (
                    branch.id in selected_ids if selected_ids is not None else check.is_valid
                ),
            }
        )
    return items


def _sample_text_for_field(label: str, max_chars: int) -> str:
    base = f"{label}: {TURKISH_STRESS_CHARS} örnek metin"
    if len(base) <= max_chars:
        return base
    return base[:max_chars]


def _build_template_review_cards(
    conn: sqlite3.Connection,
    all_templates: list[RegisteredConceptTemplate],
) -> list[dict[str, Any]]:
    row = conn.execute(
        "SELECT display_name FROM branch_accounts ORDER BY LENGTH(display_name) DESC LIMIT 1"
    ).fetchone()
    longest_branch_name = str(row["display_name"]).strip() if row and row["display_name"] else None

    cards: list[dict[str, Any]] = []
    for tpl in all_templates:
        manifest = parse_template_manifest(tpl)
        layout_check = validate_template_layout_constraints(
            manifest,
            longest_branch_name=longest_branch_name,
        )
        is_selectable = is_template_selectable_for_batch(tpl)
        is_pilot_default = (
            tpl.code in PILOT_TEMPLATE_CODES and not tpl.visual_approved and is_selectable
        )
        sample_preview = {
            "resolution": f"{manifest.width}x{manifest.height}",
            "composition_id": manifest.renderer_composition_id,
            "safe_zone": layout_check.safe_zone,
            "usable_size": f"{layout_check.usable_width}x{layout_check.usable_height}",
            "sample_branch_name": layout_check.sample_branch_name,
            "text_samples": [
                {
                    "name": field.name,
                    "label": field.label,
                    "max_chars": field.max_chars,
                    "sample": _sample_text_for_field(field.label, field.max_chars),
                }
                for field in manifest.text_fields
            ],
            "reference_screenshots": manifest.reference_screenshots,
        }
        cards.append(
            {
                "record": tpl,
                "manifest": manifest,
                "layout_check": layout_check,
                "is_selectable": is_selectable,
                "is_pilot_default": is_pilot_default,
                "sample_preview": sample_preview,
            }
        )
    return cards


def _load_batch_and_manifest(
    conn: sqlite3.Connection,
    batch_id: int,
) -> tuple[CampaignBatch, Any, ConceptManifest]:
    row = conn.execute(
        "SELECT * FROM campaign_batches WHERE id = ?",
        (batch_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Kampanya partisi bulunamadı (id={batch_id}).")
    batch = CampaignBatch.from_row(row)
    template = get_template(conn, batch.concept_code)
    manifest = parse_template_manifest(template)
    return batch, template, manifest


def _load_batch_jobs(
    conn: sqlite3.Connection,
    batch_id: int,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT cj.*
        FROM content_jobs cj
        JOIN branch_accounts ba ON ba.id = cj.branch_id
        WHERE cj.batch_id = ?
        ORDER BY ba.display_name ASC, cj.id ASC
        """,
        (batch_id,),
    ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        job = ContentJob.from_row(row)
        branch = get_branch(conn, job.branch_id)
        items.append({"job": job, "branch": branch})
    return items


def _compute_queue_summary(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {status.value: 0 for status in JobStatus}
    for item in jobs:
        status_val = item["job"].status.value
        counts[status_val] = counts.get(status_val, 0) + 1
    queued_count = counts.get(JobStatus.RENDER_KUYRUKTA.value, 0)
    awaiting_approval_count = counts.get(JobStatus.RENDER_EDILDI.value, 0)
    approved_count = counts.get(JobStatus.ONAYLANDI.value, 0)
    manual_entry_needed_count = sum(
        1
        for item in jobs
        if item["job"].status in (JobStatus.TASLAK, JobStatus.HATA)
        and (item["job"].error_message or item["job"].error_log)
    )
    return {
        "total": len(jobs),
        "ready_count": counts.get(JobStatus.METIN_HAZIR.value, 0),
        "queued_count": queued_count,
        "rendered_count": awaiting_approval_count
        + approved_count
        + counts.get(JobStatus.PAYLASILDI.value, 0),
        "awaiting_approval_count": awaiting_approval_count,
        "approved_count": approved_count,
        "revision_count": counts.get(JobStatus.REVIZE_GEREKLI.value, 0),
        "error_count": counts.get(JobStatus.HATA.value, 0),
        "manual_entry_needed_count": manual_entry_needed_count,
        "has_queued": queued_count > 0,
    }


def _persist_edited_job(
    conn: sqlite3.Connection,
    job: ContentJob,
    *,
    transitions: list[tuple[JobStatus, JobStatus, str]] | None = None,
    actor: str = "operator",
) -> None:
    timestamp = job.updated_at or datetime.now(timezone.utc)
    timestamp_iso = timestamp.isoformat()
    history_payload = [entry.model_dump(mode="json") for entry in job.status_history]
    with conn:
        conn.execute(
            """
            UPDATE content_jobs
            SET status = ?,
                text_fields = ?,
                caption = ?,
                hashtags = ?,
                generated_props_json = ?,
                error_message = ?,
                error_log = ?,
                status_history = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                job.status.value,
                json.dumps(job.text_fields, ensure_ascii=False),
                job.caption,
                json.dumps(job.hashtags, ensure_ascii=False),
                job.generated_props_json,
                job.error_message,
                job.error_log,
                json.dumps(history_payload, ensure_ascii=False),
                timestamp_iso,
                job.id,
            ),
        )
        for from_st, to_st, note in transitions or []:
            record_status_transition(
                conn,
                job_id=job.id,
                from_status=from_st,
                to_status=to_st,
                actor=actor,
                note=note,
                created_at=timestamp,
            )


@router.get("/new", response_class=HTMLResponse)
def new_batch_page(
    request: Request,
    concept_code: str | None = None,
    ctx: AppContext = Depends(get_ctx),
) -> HTMLResponse:
    """Yeni kampanya partisi oluşturma ekranını render eder."""
    with open_db(ctx) as conn:
        all_templates = list_templates(conn, active_only=False)
        templates = list_selectable_templates(conn)
        template_cards = _build_template_review_cards(conn, all_templates)
        selected_template = None
        manifest: ConceptManifest | None = None
        if templates:
            selected_code = concept_code or templates[0].code
            for tpl in templates:
                if tpl.code == selected_code:
                    selected_template = tpl
                    break
            if selected_template is None:
                selected_template = templates[0]
            manifest = parse_template_manifest(selected_template)

        shared_params = _default_shared_params(manifest) if manifest is not None else {}
        branch_items = _build_branch_items(conn, manifest, shared_params, ctx=ctx)

    return ctx.jinja.TemplateResponse(
        request=request,
        name="batches/new.html",
        context={
            "active_nav": "batches",
            "templates": templates,
            "template_cards": template_cards,
            "selected_template": selected_template,
            "manifest": manifest,
            "shared_params": shared_params,
            "branch_items": branch_items,
            "target_date": date.today().isoformat(),
            "error_message": None,
        },
    )


@router.get("/template-fields", response_class=HTMLResponse)
def get_template_fields_partial(
    request: Request,
    concept_code: str,
    ctx: AppContext = Depends(get_ctx),
) -> HTMLResponse:
    """Seçilen konseptin dinamik shared_fields form alanlarını HTMX parçası olarak döndürür."""
    with open_db(ctx) as conn:
        try:
            manifest = get_template_manifest(conn, concept_code)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        shared_params = _default_shared_params(manifest)
        branch_items = _build_branch_items(conn, manifest, shared_params, ctx=ctx)

    return ctx.jinja.TemplateResponse(
        request=request,
        name="batches/_template_fields.html",
        context={
            "manifest": manifest,
            "shared_params": shared_params,
            "branch_items": branch_items,
        },
    )


async def parse_batch_shared_params(
    manifest: ConceptManifest,
    form: Any,
    ctx: AppContext,
    shared_params: dict[str, Any],
) -> dict[str, Any]:
    """FormData içindeki ortak şablon alanlarını ve yüklenen dosyaları doğrular."""
    for field in manifest.shared_fields:
        text_key = f"shared__{field.name}"
        file_key = f"shared_file__{field.name}"
        multi_file_key = f"shared_files__{field.name}"

        try:
            if field.type == "bool":
                raw_bool = form.get(text_key)
                if raw_bool is None:
                    if field.name in (
                        "include_outro",
                        "keep_original_audio",
                        "auto_hide_top_title",
                        "lock_brand_palette",
                    ):
                        shared_params[field.name] = (
                            bool(field.default) if field.default is not None else True
                        )
                    else:
                        shared_params[field.name] = False
                elif isinstance(raw_bool, str):
                    shared_params[field.name] = raw_bool.strip().lower() not in (
                        "false",
                        "0",
                        "no",
                        "off",
                        "",
                    )
                else:
                    shared_params[field.name] = True
            elif field.type == "integer":
                raw_val = str(form.get(text_key) or "").strip()
                if raw_val:
                    try:
                        shared_params[field.name] = int(raw_val)
                    except ValueError as exc:
                        raise ValueError(
                            f"'{field.label}' alanı geçerli bir tam sayı olmalıdır."
                        ) from exc
                elif field.required:
                    raise ValueError(f"'{field.label}' alanı zorunludur.")
                else:
                    shared_params[field.name] = None
            elif field.type == "json":
                raw_val = str(form.get(text_key) or "").strip()
                if not raw_val:
                    if field.required:
                        raise ValueError(f"'{field.label}' (JSON) alanı zorunludur.")
                    shared_params[field.name] = []
                else:
                    try:
                        shared_params[field.name] = json.loads(raw_val)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"'{field.label}' geçerli bir JSON formatında olmalıdır: {exc}"
                        ) from exc
            elif field.type == "asset_path":
                is_overlay_video = field.name == "source_video_path"
                allowed_exts = (
                    VIDEO_OVERLAY_EXTENSIONS if is_overlay_video else CAMPAIGN_ASSET_EXTENSIONS
                )
                upload_candidate = form.get(file_key)
                if not isinstance(upload_candidate, StarletteUploadFile):
                    direct_candidate = form.get(text_key)
                    upload_candidate = (
                        direct_candidate
                        if isinstance(direct_candidate, StarletteUploadFile)
                        else None
                    )
                if isinstance(upload_candidate, StarletteUploadFile) and has_uploaded_file(
                    upload_candidate
                ):
                    saved_path = await save_upload_file(
                        upload_candidate,
                        ctx.campaign_assets_dir,
                        prefix=f"{manifest.code}_{field.name}",
                        allowed_extensions=allowed_exts,
                        base_dir=ctx.base_dir,
                    )
                    shared_params[field.name] = saved_path
                else:
                    raw_path = form.get(text_key)
                    val_str = raw_path.strip() if isinstance(raw_path, str) else ""
                    if field.required and not val_str:
                        raise ValueError(
                            f"'{field.label}' dosyası yüklenmeli veya yolu belirtilmelidir."
                        )
                    if is_overlay_video and val_str:
                        from pathlib import Path as _Path

                        normalized_raw = val_str.replace("\\", "/")
                        if "\x00" in val_str or ".." in _Path(normalized_raw).parts:
                            raise UploadValidationError(
                                "Güvenlik nedeniyle geçersiz video dosya yolu reddedildi."
                            )
                        ext = _Path(normalized_raw).suffix.lower()
                        if ext not in VIDEO_OVERLAY_EXTENSIONS:
                            allowed_txt = ", ".join(sorted(VIDEO_OVERLAY_EXTENSIONS))
                            raise UploadValidationError(
                                f"Desteklenmeyen video uzantısı '{ext or '(yok)'}'. "
                                f"İzin verilenler: {allowed_txt}"
                            )
                        resolved_base = ctx.base_dir.resolve()
                        resolved_assets = ctx.campaign_assets_dir.resolve()
                        candidate_path = _Path(val_str)
                        if not candidate_path.is_absolute():
                            candidate_path = resolved_base / candidate_path
                        resolved_target = candidate_path.resolve()
                        if not (
                            resolved_target.is_relative_to(resolved_assets)
                            or resolved_target.is_relative_to(resolved_base)
                        ):
                            raise UploadValidationError(
                                "Güvenlik nedeniyle izin verilen dizin dışındaki video yolu reddedildi."
                            )
                        if not resolved_target.is_file():
                            raise ValueError(
                                f"Belirtilen ham video dosyası bulunamadı: '{val_str}'."
                            )
                        val_str = (
                            resolved_target.relative_to(resolved_base).as_posix()
                            if resolved_target.is_relative_to(resolved_base)
                            else str(resolved_target)
                        )
                    shared_params[field.name] = val_str

                if is_overlay_video and shared_params.get(field.name):
                    from pathlib import Path as _Path

                    video_file = _Path(str(shared_params[field.name]))
                    if not video_file.is_absolute():
                        video_file = (ctx.base_dir / video_file).resolve()
                    if video_file.is_file():
                        try:
                            meta = probe_video_metadata(video_file)
                        except MediaProbeError as exc:
                            raise UploadValidationError(
                                f"Yüklenen video dosyası okunamadı: {exc}"
                            ) from exc
                        shared_params["source_video_duration_seconds"] = meta.duration_seconds
                        shared_params["source_video_fps"] = meta.fps
                        shared_params["source_video_width"] = meta.width
                        shared_params["source_video_height"] = meta.height
                        shared_params["source_video_has_audio"] = meta.has_audio
            elif field.type == "asset_list":
                saved_paths: list[str] = []
                for candidate in (
                    *form.getlist(multi_file_key),
                    *form.getlist(text_key),
                ):
                    if isinstance(candidate, StarletteUploadFile) and has_uploaded_file(
                        candidate
                    ):
                        saved = await save_upload_file(
                            candidate,
                            ctx.campaign_assets_dir,
                            prefix=f"{manifest.code}_{field.name}",
                            allowed_extensions=CAMPAIGN_ASSET_EXTENSIONS,
                            base_dir=ctx.base_dir,
                        )
                        saved_paths.append(saved)
                    elif isinstance(candidate, str) and candidate.strip():
                        for line in candidate.splitlines():
                            cleaned = line.strip()
                            if cleaned:
                                saved_paths.append(cleaned)
                if field.required and not saved_paths:
                    raise ValueError(
                        f"'{field.label}' için en az bir dosya eklenmelidir."
                    )
                shared_params[field.name] = saved_paths
            else:
                raw_vals = form.getlist(text_key)
                if len(raw_vals) <= 1 and field.name.startswith("shared_"):
                    alias_vals = form.getlist(f"shared__{field.name[7:]}")
                    if alias_vals:
                        raw_vals = alias_vals
                if len(raw_vals) > 1:
                    val_str = "\n".join(
                        str(v).strip() for v in raw_vals if isinstance(v, str) and v.strip()
                    )
                else:
                    raw_val = raw_vals[0] if raw_vals else form.get(text_key)
                    if raw_val is None and field.name.startswith("shared_"):
                        raw_val = form.get(f"shared__{field.name[7:]}")
                    val_str = raw_val.strip() if isinstance(raw_val, str) else ""

                if (
                    manifest.renderer_composition_id == "AgencyPosterPost"
                    and field.type == "textarea"
                    and val_str
                ):
                    if val_str.startswith("[") and val_str.endswith("]"):
                        try:
                            parsed_list = json.loads(val_str)
                            if isinstance(parsed_list, list):
                                val_str = "\n".join(
                                    str(item).strip()
                                    for item in parsed_list
                                    if str(item).strip()
                                )
                        except json.JSONDecodeError:
                            pass
                    elif "\n" in val_str:
                        val_str = "\n".join(
                            line.strip()
                            for line in val_str.splitlines()
                            if line.strip()
                        )

                if field.required and not val_str:
                    raise ValueError(f"'{field.label}' alanı zorunludur.")
                if field.max_chars and len(val_str) > field.max_chars:
                    raise ValueError(
                        f"'{field.label}' en fazla {field.max_chars} karakter olabilir."
                    )
                if field.type == "select" and val_str and val_str not in field.options:
                    raise ValueError(
                        f"'{field.label}' için geçersiz seçim: '{val_str}'."
                    )
                shared_params[field.name] = val_str
                if field.name.startswith("shared_") and val_str:
                    alias_name = field.name[7:]
                    if alias_name and alias_name not in shared_params:
                        shared_params[alias_name] = val_str
        except (UploadValidationError, ValueError) as exc:
            raise BatchFormValidationError(
                str(exc),
                field_errors={text_key: str(exc)},
            ) from exc

    for extra_key in (
        "campaign_topic",
        "exam_name",
        "occasion_name",
        "exam_date",
        "exam_days",
        "target_grades",
        "cta_text",
        "bullet_list",
        "rows",
    ):
        if extra_key not in shared_params:
            raw_extra_vals = form.getlist(f"shared__{extra_key}")
            if len(raw_extra_vals) > 1:
                joined = "\n".join(
                    str(item).strip()
                    for item in raw_extra_vals
                    if isinstance(item, str) and item.strip()
                )
                if joined:
                    shared_params[extra_key] = joined
            else:
                raw_extra = form.get(f"shared__{extra_key}")
                if isinstance(raw_extra, str) and raw_extra.strip():
                    shared_params[extra_key] = raw_extra.strip()

    if manifest.code == "agency_poster_post" or manifest.renderer_composition_id == "AgencyPosterPost":
        from app.services.style_reference_service import (
            StyleReferenceValidationError,
            parse_style_reference_ids,
        )

        raw_refs = shared_params.get("style_reference_ids")
        if raw_refs is None or raw_refs == "":
            form_list = form.getlist("shared__style_reference_ids")
            raw_refs = form_list if len(form_list) > 1 else (form_list[0] if form_list else "")
        try:
            shared_params["style_reference_ids"] = parse_style_reference_ids(raw_refs)
        except StyleReferenceValidationError as exc:
            raise BatchFormValidationError(
                str(exc),
                field_errors={"shared__style_reference_ids": str(exc)},
            ) from exc
        shared_params["lock_brand_palette"] = bool(shared_params.get("lock_brand_palette", True))

        for list_key in ("bullet_list", "rows"):
            raw_list_val = shared_params.get(list_key)
            if isinstance(raw_list_val, str) and raw_list_val.strip().startswith("["):
                try:
                    parsed_items = json.loads(raw_list_val.strip())
                    if isinstance(parsed_items, list):
                        shared_params[list_key] = [
                            str(item).strip() for item in parsed_items if str(item).strip()
                        ]
                except json.JSONDecodeError:
                    pass
            elif isinstance(raw_list_val, str) and "\n" in raw_list_val:
                shared_params[list_key] = [
                    line.strip() for line in raw_list_val.splitlines() if line.strip()
                ]

    if manifest.code == "branded_reel_video" or manifest.renderer_composition_id == "BrandedReelVideo":
        raw_dur = shared_params.get("source_video_duration_seconds")
        if isinstance(raw_dur, (int, float)) and raw_dur > 0:
            raw_outro = shared_params.get("include_outro", True)
            include_outro = (
                raw_outro
                if isinstance(raw_outro, bool)
                else str(raw_outro).strip().lower() not in ("false", "0", "no", "off")
            )
            main_frames, outro_frames, total_frames = compute_reel_duration_frames(
                float(raw_dur),
                include_outro=include_outro,
                fps=manifest.fps or 30,
            )
            shared_params["main_duration_frames"] = main_frames
            shared_params["outro_duration_frames"] = outro_frames
            shared_params["duration_frames"] = total_frames

    return shared_params


def create_batch_and_generate(
    conn: sqlite3.Connection,
    ctx: AppContext,
    *,
    manifest: ConceptManifest,
    target_date: date,
    shared_params: dict[str, Any],
    selected_ids: list[int],
    branch_mode: BranchMode = "branch_varied",
) -> int:
    """Kampanya partisini, iş satırlarını, havuz atamalarını ve metin varyasyonlarını üretir."""
    effective_branch_mode: BranchMode = (
        "logo_only" if str(branch_mode or "").strip() == "logo_only" else "branch_varied"
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    with conn:
        cursor = conn.execute(
            """
            INSERT INTO campaign_batches (
                concept_code, concept_version, target_date, shared_params, branch_mode, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                manifest.code,
                manifest.version,
                target_date.isoformat(),
                json.dumps(shared_params, ensure_ascii=False),
                effective_branch_mode,
                now_iso,
            ),
        )
        batch_id = int(cursor.lastrowid)

        pool_files = (
            order_pool_for_batch(
                list_concept_backgrounds(
                    manifest.code,
                    backgrounds_dir=ctx.backgrounds_dir,
                )
            )
            if not has_manual_background_image(shared_params)
            else []
        )

        first_assigned_bg: str | None = None
        for idx, branch_id in enumerate(selected_ids):
            if effective_branch_mode == "logo_only":
                chosen_path = pool_files[0] if pool_files else None
            else:
                chosen_path = pool_files[idx % len(pool_files)] if pool_files else None
            preset = (
                parse_background_preset(chosen_path.name)
                if chosen_path is not None
                else None
            )
            initial_layout_overrides_json = (
                json.dumps(
                    {
                        "version": 1,
                        "designVariant": preset["designVariant"],
                        "themeVariant": preset["themeVariant"],
                        "logoTone": preset["logoTone"],
                        "overlayMode": "clean",
                    },
                    ensure_ascii=False,
                )
                if preset is not None
                else "{}"
            )
            job_cursor = conn.execute(
                """
                INSERT INTO content_jobs (
                    batch_id, branch_id, status, text_fields, caption, hashtags,
                    generated_props_json, layout_overrides_json, revision, status_history, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    branch_id,
                    JobStatus.TASLAK.value,
                    "{}",
                    "",
                    "[]",
                    "{}",
                    initial_layout_overrides_json,
                    0,
                    "[]",
                    now_iso,
                    now_iso,
                ),
            )
            job_id = int(job_cursor.lastrowid)
            if chosen_path is not None:
                bind_manual_background_for_job(
                    conn,
                    job_id=job_id,
                    concept_code=manifest.code,
                    image_path=chosen_path,
                    selection_source="manual_pool",
                    backgrounds_dir=ctx.backgrounds_dir,
                )
                if first_assigned_bg is None:
                    first_assigned_bg = str(chosen_path)
            elif effective_branch_mode == "logo_only" and first_assigned_bg is not None:
                conn.execute(
                    "UPDATE content_jobs SET background_image_path = ? WHERE id = ?",
                    (first_assigned_bg, job_id),
                )
            else:
                assigned = assign_background_for_job(
                    conn,
                    job_id=job_id,
                    concept_code=manifest.code,
                    shared_params=shared_params,
                    backgrounds_dir=ctx.backgrounds_dir,
                )
                if first_assigned_bg is None and assigned:
                    first_assigned_bg = str(assigned)

    try:
        ctx.variation_service.generate_for_batch(conn, batch_id)
    except Exception as exc:
        err_msg = (
            f"LLM servisine erişilemedi veya metin üretimi başarısız oldu: {exc}. "
            "Dinamik metin alanlarını aşağıdan elle doldurup kaydedebilirsiniz."
        )
        err_ts = datetime.now(timezone.utc).isoformat()
        with conn:
            conn.execute(
                """
                UPDATE content_jobs
                SET error_message = ?,
                    error_log = ?,
                    updated_at = ?
                WHERE batch_id = ? AND status = ?
                """,
                (err_msg, err_msg, err_ts, batch_id, JobStatus.TASLAK.value),
            )

    # AgencyPosterPost (ai_full_art / vision_layout) şablonlarında arka plan/afiş görselini güvenceye al
    batch_row = conn.execute(
        "SELECT * FROM campaign_batches WHERE id = ?",
        (batch_id,),
    ).fetchone()
    if batch_row is not None:
        batch_obj = CampaignBatch.from_row(batch_row)
        template_obj = get_template(conn, manifest.code)
        if is_agency_poster_template(manifest.code, manifest, template_obj):
            effective_shared = _merge_recipe_defaults_into_shared_params(
                batch_obj.shared_params,
                getattr(template_obj, "recipe", None),
                render_engine=getattr(template_obj, "render_engine", None),
                media_type=getattr(template_obj, "media_type", None),
            )
            engine_mode, _ = resolve_agency_modes(
                effective_shared,
                recipe=getattr(template_obj, "recipe", None),
            )
            if engine_mode in ("ai_full_art", "vision_layout"):
                job_rows = conn.execute(
                    "SELECT * FROM content_jobs WHERE batch_id = ? ORDER BY id ASC",
                    (batch_id,),
                ).fetchall()
                from app import config as app_config

                if ctx.settings.ai_drafts_dir != app_config.AI_DRAFTS_DIR:
                    ai_drafts_dir = ctx.settings.ai_drafts_dir
                elif ctx.base_dir != app_config.BASE_DIR:
                    ai_drafts_dir = ctx.base_dir / "data" / "tmp" / "ai_drafts"
                else:
                    ai_drafts_dir = None
                for jrow in job_rows:
                    job_obj = ContentJob.from_row(jrow)
                    branch_obj = get_branch(conn, job_obj.branch_id)
                    try:
                        ensure_agency_job_background(
                            conn,
                            job=job_obj,
                            batch=batch_obj,
                            branch=branch_obj,
                            template=template_obj,
                            manifest=manifest,
                            settings=ctx.settings,
                            base_dir=ctx.base_dir,
                            campaign_assets_dir=ctx.campaign_assets_dir,
                            backgrounds_dir=ctx.backgrounds_dir,
                            style_references_dir=ctx.style_references_dir,
                            templates_dir=ctx.templates_dir,
                            ai_drafts_dir=ai_drafts_dir,
                        )
                    except Exception as bg_exc:
                        bg_err = (
                            f"Arka plan / afiş görseli üretilemedi veya doğrulanamadı: {bg_exc}"
                        )
                        bg_ts = datetime.now(timezone.utc).isoformat()
                        with conn:
                            conn.execute(
                                """
                                UPDATE content_jobs
                                SET error_message = ?,
                                    error_log = ?,
                                    updated_at = ?
                                WHERE id = ?
                                """,
                                (bg_err, bg_err, bg_ts, job_obj.id),
                            )
    return batch_id


@router.post("", response_model=None)
async def create_batch_submit(
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Kampanya partisini oluşturur, şube işleri için metin varyasyonu üretir."""
    form = await request.form()
    concept_code = str(form.get("concept_code") or "").strip()
    target_date_raw = str(form.get("target_date") or "").strip() or date.today().isoformat()

    raw_branch_ids = form.getlist("branch_ids")
    selected_ids: list[int] = []
    for raw_id in raw_branch_ids:
        try:
            selected_ids.append(int(str(raw_id)))
        except ValueError:
            pass

    selected_template = None
    manifest: ConceptManifest | None = None
    shared_params: dict[str, Any] = {}
    error_message: str | None = None

    try:
        target_date = date.fromisoformat(target_date_raw)
    except ValueError:
        target_date = date.today()
        error_message = f"Geçersiz tarih formatı: '{target_date_raw}'."

    all_templates: list[RegisteredConceptTemplate] = []
    templates: list[RegisteredConceptTemplate] = []
    with open_db(ctx) as conn:
        all_templates = list_templates(conn, active_only=False)
        templates = list_selectable_templates(conn)
        try:
            selected_template = get_template(conn, concept_code)
            manifest = parse_template_manifest(selected_template)
            shared_params = _default_shared_params(manifest)
            if not is_template_selectable_for_batch(selected_template):
                error_message = (
                    f"'{selected_template.name}' ({selected_template.code}) şablonu "
                    "görsel inceleme onayı (visual_approved=1) olmadan yeni kampanya partisinde seçilemez."
                )
        except TemplateNotFoundError as exc:
            error_message = str(exc)

    if manifest is not None and error_message is None:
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
        except (BranchServiceError, UploadValidationError, ValueError) as exc:
            error_message = str(exc)

    if error_message is not None or manifest is None or selected_template is None:
        with open_db(ctx) as conn:
            template_cards = _build_template_review_cards(conn, all_templates)
            branch_items = _build_branch_items(
                conn,
                manifest,
                shared_params,
                ctx=ctx,
                selected_ids=set(selected_ids),
            )
        return ctx.jinja.TemplateResponse(
            request=request,
            name="batches/new.html",
            context={
                "active_nav": "batches",
                "templates": templates,
                "template_cards": template_cards,
                "selected_template": selected_template,
                "manifest": manifest,
                "shared_params": shared_params,
                "branch_items": branch_items,
                "target_date": target_date_raw,
                "error_message": error_message or "Kampanya oluşturulamadı.",
            },
            status_code=400,
        )

    raw_branch_mode = str(form.get("branch_mode") or "").strip().lower()
    branch_mode: BranchMode = "logo_only" if raw_branch_mode == "logo_only" else "branch_varied"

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
    return RedirectResponse(url=f"/batches/{batch_id}", status_code=303)


@router.post("/templates/{concept_code}/approve", response_model=None)
def approve_template_visual_review(
    concept_code: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Şablonu görsel inceleme onayıyla birlikte aktifleştirir."""
    with open_db(ctx) as conn:
        try:
            approve_and_activate_template(conn, concept_code)
        except TemplateNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except TemplateActivationError as exc:
            all_templates = list_templates(conn, active_only=False)
            templates = list_selectable_templates(conn)
            template_cards = _build_template_review_cards(conn, all_templates)
            selected_template = templates[0] if templates else None
            manifest = parse_template_manifest(selected_template) if selected_template else None
            shared_params = _default_shared_params(manifest) if manifest is not None else {}
            branch_items = _build_branch_items(conn, manifest, shared_params, ctx=ctx)
            return ctx.jinja.TemplateResponse(
                request=request,
                name="batches/new.html",
                context={
                    "active_nav": "batches",
                    "templates": templates,
                    "template_cards": template_cards,
                    "selected_template": selected_template,
                    "manifest": manifest,
                    "shared_params": shared_params,
                    "branch_items": branch_items,
                    "target_date": date.today().isoformat(),
                    "error_message": str(exc),
                },
                status_code=400,
            )

    return RedirectResponse(url=f"/batches/new?concept_code={concept_code}", status_code=303)


@router.get("/{batch_id}", response_class=HTMLResponse)
def batch_detail_page(
    batch_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> HTMLResponse:
    """Metin inceleme, manuel düzenleme, yeniden üretim ve render onay ekranını gösterir."""
    with open_db(ctx) as conn:
        batch, template, manifest = _load_batch_and_manifest(conn, batch_id)
        jobs = _load_batch_jobs(conn, batch_id)
        summary = _compute_queue_summary(jobs)
    return ctx.jinja.TemplateResponse(
        request=request,
        name="batches/detail.html",
        context={
            "active_nav": "batches",
            "batch": batch,
            "template": template,
            "manifest": manifest,
            "jobs": jobs,
            "summary": summary,
        },
    )


@router.get("/{batch_id}/status", response_class=HTMLResponse)
def batch_queue_status_partial(
    batch_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> HTMLResponse:
    """HTMX polling için kuyruk ve render durum özetini döndürür."""
    with open_db(ctx) as conn:
        batch, _template, _manifest = _load_batch_and_manifest(conn, batch_id)
        jobs = _load_batch_jobs(conn, batch_id)
        summary = _compute_queue_summary(jobs)
    return ctx.jinja.TemplateResponse(
        request=request,
        name="batches/_queue_status.html",
        context={
            "batch": batch,
            "summary": summary,
        },
    )


def apply_batch_job_save(
    conn: sqlite3.Connection,
    *,
    batch: CampaignBatch,
    manifest: ConceptManifest,
    job: ContentJob,
    branch: BranchAccount,
    cleaned_fields: dict[str, str],
    caption_text: str,
) -> ContentJob:
    """Doğrulanmış metin alanlarını ve durum geçişini kalıcılaştırır."""
    timestamp = datetime.now(timezone.utc)
    recorded_transitions: list[tuple[JobStatus, JobStatus, str]] = []
    if job.status in (JobStatus.TASLAK, JobStatus.REVIZE_GEREKLI, JobStatus.HATA):
        working_job = job.transition_to(
            JobStatus.METIN_HAZIR,
            note="Operatör tarafından elle düzenlendi.",
            now=timestamp,
        )
        recorded_transitions.append(
            (job.status, JobStatus.METIN_HAZIR, "Operatör tarafından elle düzenlendi.")
        )
    elif job.status in (
        JobStatus.RENDER_EDILDI,
        JobStatus.ONAYLANDI,
        JobStatus.PAYLASILDI,
    ):
        working_job = job.transition_to(
            JobStatus.REVIZE_GEREKLI,
            by_operator=True,
            note="Operatör metni yeniden düzenledi.",
            now=timestamp,
        ).transition_to(
            JobStatus.METIN_HAZIR,
            note="Operatör tarafından elle düzenlendi.",
            now=timestamp,
        )
        recorded_transitions.append(
            (job.status, JobStatus.REVIZE_GEREKLI, "Operatör metni yeniden düzenledi.")
        )
        recorded_transitions.append(
            (
                JobStatus.REVIZE_GEREKLI,
                JobStatus.METIN_HAZIR,
                "Operatör tarafından elle düzenlendi.",
            )
        )
    else:
        working_job = job.model_copy(update={"updated_at": timestamp})

    validated_output = VariationOutput(
        text_fields=cleaned_fields,
        caption_body=caption_text,
        hashtags=working_job.hashtags,
    )
    generated_props = build_generated_props(
        branch,
        manifest,
        batch.shared_params,
        validated_output,
        caption_text,
        hashtags_override=working_job.hashtags if batch.branch_mode == "logo_only" else None,
    )

    updated_job = working_job.model_copy(
        update={
            "text_fields": cleaned_fields,
            "caption": caption_text,
            "generated_props": generated_props,
            "error_message": None,
            "error_log": None,
        }
    )
    _persist_edited_job(
        conn,
        updated_job,
        transitions=recorded_transitions,
        actor="operator",
    )
    return updated_job


def propagate_logo_only_text_to_batch(
    conn: sqlite3.Connection,
    *,
    batch: CampaignBatch,
    manifest: ConceptManifest,
    source_job: ContentJob,
    cleaned_fields: dict[str, str],
    caption_text: str,
) -> list[int]:
    """logo_only partisinde güncellenen ana metni kardeş şube işlerine yayar."""
    if batch.branch_mode != "logo_only" or batch.id is None:
        return []
    sibling_rows = conn.execute(
        "SELECT * FROM content_jobs WHERE batch_id = ? AND id != ? ORDER BY id ASC",
        (batch.id, source_job.id),
    ).fetchall()
    propagated_ids: list[int] = []
    timestamp = datetime.now(timezone.utc)
    for row in sibling_rows:
        sib = ContentJob.from_row(row)
        if sib.status in (JobStatus.RENDER_KUYRUKTA, JobStatus.PAYLASILDI):
            continue
        sib_branch = get_branch(conn, sib.branch_id)
        recorded_transitions: list[tuple[JobStatus, JobStatus, str]] = []
        if sib.status in (JobStatus.TASLAK, JobStatus.REVIZE_GEREKLI, JobStatus.HATA):
            working = sib.transition_to(
                JobStatus.METIN_HAZIR,
                note="Ana metin güncellemesi tüm şubelere uygulandı.",
                now=timestamp,
            )
            recorded_transitions.append(
                (sib.status, JobStatus.METIN_HAZIR, "Ana metin güncellemesi tüm şubelere uygulandı.")
            )
        elif sib.status in (JobStatus.RENDER_EDILDI, JobStatus.ONAYLANDI):
            working = sib.transition_to(
                JobStatus.REVIZE_GEREKLI,
                by_operator=True,
                note="Ana metin tüm şubeler için güncellendi.",
                now=timestamp,
            ).transition_to(
                JobStatus.METIN_HAZIR,
                note="Ana metin güncellemesi tüm şubelere uygulandı.",
                now=timestamp,
            )
            recorded_transitions.append(
                (sib.status, JobStatus.REVIZE_GEREKLI, "Ana metin tüm şubeler için güncellendi.")
            )
            recorded_transitions.append(
                (
                    JobStatus.REVIZE_GEREKLI,
                    JobStatus.METIN_HAZIR,
                    "Ana metin güncellemesi tüm şubelere uygulandı.",
                )
            )
        else:
            working = sib.model_copy(update={"updated_at": timestamp})

        validated_output = VariationOutput(
            text_fields=cleaned_fields,
            caption_body=caption_text,
            hashtags=list(source_job.hashtags or []),
        )
        generated_props = build_generated_props(
            sib_branch,
            manifest,
            batch.shared_params,
            validated_output,
            caption_text,
            hashtags_override=list(source_job.hashtags or []),
        )
        updated_sib = working.model_copy(
            update={
                "text_fields": dict(cleaned_fields),
                "caption": caption_text,
                "hashtags": list(source_job.hashtags or []),
                "generated_props": generated_props,
                "error_message": None,
                "error_log": None,
            }
        )
        _persist_edited_job(
            conn,
            updated_sib,
            transitions=recorded_transitions,
            actor="operator",
        )
        if sib.id is not None:
            propagated_ids.append(int(sib.id))
    return propagated_ids


def perform_regenerate_job(
    conn: sqlite3.Connection,
    ctx: AppContext,
    batch_id: int,
    job_id: int,
    *,
    apply_to_batch: bool = True,
) -> tuple[CampaignBatch, ConceptManifest, BranchAccount, ContentJob, str | None, str | None]:
    """Tek bir iş için metin varyasyonunu yeniden üretir (logo_only modunda opsiyonel tüm partiye yayar)."""
    batch, _template, manifest = _load_batch_and_manifest(conn, batch_id)
    row = conn.execute(
        "SELECT * FROM content_jobs WHERE id = ? AND batch_id = ?",
        (job_id, batch_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"İş bulunamadı (job_id={job_id}).")

    card_error: str | None = None
    saved_notice: str | None = None
    try:
        import inspect as _inspect

        gen_fn = ctx.variation_service.generate_for_job
        sig = _inspect.signature(gen_fn)
        has_var_kw = any(
            p.kind == _inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if "apply_to_batch" in sig.parameters or has_var_kw:
            result = gen_fn(conn, job_id, apply_to_batch=apply_to_batch)
        else:
            result = gen_fn(conn, job_id)
        job_out = result.job
        branch = get_branch(conn, result.branch_id)
        card_error = result.error if not result.succeeded else None
        saved_notice = (
            "Ana metin yeniden üretildi ve tüm şubelere uygulandı ✓"
            if result.succeeded and batch.branch_mode == "logo_only" and apply_to_batch
            else ("Yeni varyasyon üretildi ✓" if result.succeeded else None)
        )
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        err_msg = (
            f"LLM servisine erişilemedi veya metin üretilemedi: {exc}. "
            "Alanları elle doldurup Metni Kaydet ile devam edebilirsiniz."
        )
        err_ts = datetime.now(timezone.utc).isoformat()
        with conn:
            conn.execute(
                """
                UPDATE content_jobs
                SET error_message = ?,
                    error_log = ?,
                    updated_at = ?
                WHERE id = ? AND batch_id = ?
                """,
                (err_msg, err_msg, err_ts, job_id, batch_id),
            )
        updated_row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ? AND batch_id = ?",
            (job_id, batch_id),
        ).fetchone()
        job_out = ContentJob.from_row(updated_row)
        branch = get_branch(conn, job_out.branch_id)
        card_error = err_msg
    return batch, manifest, branch, job_out, card_error, saved_notice


def perform_approve_all_batch_jobs(conn: sqlite3.Connection, batch_id: int) -> int:
    """Partideki tüm RENDER_EDILDI işleri ONAYLANDI durumuna geçirir ve onaylanan sayıyı döndürür.

    `visual_qa_status == "FAIL"` olan işler atlanır (bkz. `perform_approve_all_batch_jobs_detailed`).
    """
    approved_count, _skipped = perform_approve_all_batch_jobs_detailed(conn, batch_id)
    return approved_count


def perform_approve_all_batch_jobs_detailed(
    conn: sqlite3.Connection, batch_id: int
) -> tuple[int, list[int]]:
    """Toplu onay: QA `FAIL` işleri atlar; (onaylanan sayı, atlanan iş kimlikleri) döndürür."""
    _load_batch_and_manifest(conn, batch_id)
    rows = conn.execute(
        "SELECT * FROM content_jobs WHERE batch_id = ? AND status = ? ORDER BY id ASC",
        (batch_id, JobStatus.RENDER_EDILDI.value),
    ).fetchall()
    timestamp = datetime.now(timezone.utc)
    approved_count = 0
    skipped_qa_failed: list[int] = []
    for row in rows:
        job = ContentJob.from_row(row)
        if job.visual_qa_status == "FAIL":
            skipped_qa_failed.append(int(job.id))
            continue
        try:
            updated = job.transition_to(
                JobStatus.ONAYLANDI,
                by_operator=True,
                note="Parti görünümünden toplu onaylandı.",
                now=timestamp,
            )
        except InvalidTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _persist_edited_job(
            conn,
            updated,
            transitions=[
                (
                    JobStatus.RENDER_EDILDI,
                    JobStatus.ONAYLANDI,
                    "Parti görünümünden toplu onaylandı.",
                )
            ],
            actor="operator",
        )
        approved_count += 1
    return approved_count, skipped_qa_failed


def _prepare_job_for_retry_enqueue(
    conn: sqlite3.Connection,
    job: ContentJob,
    *,
    regenerate_background: bool,
    skip_batch_bg_sync: bool = False,
    allow_rerender: bool,
) -> ContentJob:
    allowed_states = (
        JobStatus.HATA,
        JobStatus.METIN_HAZIR,
        JobStatus.RENDER_EDILDI,
        JobStatus.ONAYLANDI,
        JobStatus.REVIZE_GEREKLI,
    )
    if not allow_rerender and not regenerate_background:
        if job.status != JobStatus.HATA:
            raise HTTPException(
                status_code=409,
                detail="Yalnızca HATA durumundaki işler tekrar denenebilir.",
            )
    else:
        if job.status not in allowed_states:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Mevcut durum ({job.status.value}) yeniden render almaya uygun değil."
                ),
            )
        if job.status in (JobStatus.RENDER_EDILDI, JobStatus.ONAYLANDI, JobStatus.REVIZE_GEREKLI):
            timestamp = datetime.now(timezone.utc)
            transitions: list[tuple[JobStatus, JobStatus, str]] = []
            note_text = (
                "Operatör yeni metinle AI görselini yenileyip render istedi."
                if regenerate_background
                else "Operatör işi yeniden render kuyruğuna aldı."
            )
            try:
                if job.status in (JobStatus.RENDER_EDILDI, JobStatus.ONAYLANDI):
                    working = job.transition_to(
                        JobStatus.REVIZE_GEREKLI,
                        by_operator=True,
                        note=note_text,
                        now=timestamp,
                    ).transition_to(
                        JobStatus.METIN_HAZIR,
                        note=note_text,
                        now=timestamp,
                    )
                    transitions.append((job.status, JobStatus.REVIZE_GEREKLI, note_text))
                    transitions.append((JobStatus.REVIZE_GEREKLI, JobStatus.METIN_HAZIR, note_text))
                else:
                    working = job.transition_to(
                        JobStatus.METIN_HAZIR,
                        note=note_text,
                        now=timestamp,
                    )
                    transitions.append((job.status, JobStatus.METIN_HAZIR, note_text))
            except InvalidTransitionError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            _persist_edited_job(conn, working, transitions=transitions, actor="operator")
            job = working

    if regenerate_background:
        updated_props = dict(job.generated_props or {})
        updated_props.pop("background_image", None)
        updated_props.pop("background_image_path", None)
        if isinstance(updated_props.get("shared_params"), dict):
            cleaned_sp = dict(updated_props["shared_params"])
            for bg_key in ("base_image_path", "background_image", "background_asset_path"):
                val = str(cleaned_sp.get(bg_key) or "")
                if "agency_generated" in val.replace("\\", "/"):
                    cleaned_sp.pop(bg_key, None)
            updated_props["shared_params"] = cleaned_sp
        updated_props["_force_regenerate_background"] = True
        if skip_batch_bg_sync:
            updated_props["_skip_batch_bg_sync"] = True
        else:
            updated_props.pop("_skip_batch_bg_sync", None)
        now_iso = datetime.now(timezone.utc).isoformat()
        with conn:
            conn.execute(
                """
                UPDATE content_jobs
                SET background_image_path = NULL,
                    visual_qa_status = NULL,
                    visual_qa_report_json = NULL,
                    visual_qa_retry_count = 0,
                    generated_props_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(updated_props, ensure_ascii=False), now_iso, job.id),
            )
    return job


def perform_retry_batch_job(
    conn: sqlite3.Connection,
    ctx: AppContext,
    batch_id: int,
    job_id: int,
    *,
    regenerate_background: bool = False,
    allow_rerender: bool = False,
    apply_to_batch: bool = False,
) -> tuple[CampaignBatch, ConceptManifest, BranchAccount, ContentJob]:
    """Tek işi render kuyruğuna yeniden alır; opsiyonel olarak eski AI görselini temizleyip yeniler."""
    batch, _template, manifest = _load_batch_and_manifest(conn, batch_id)
    row = conn.execute(
        "SELECT * FROM content_jobs WHERE id = ? AND batch_id = ?",
        (job_id, batch_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"İş bulunamadı (job_id={job_id}).")

    job = ContentJob.from_row(row)
    is_logo_only = batch.branch_mode == "logo_only"
    should_spread = bool(
        is_logo_only and apply_to_batch and (regenerate_background or allow_rerender)
    )
    skip_bg_sync = bool(regenerate_background and is_logo_only and not apply_to_batch)

    _prepare_job_for_retry_enqueue(
        conn,
        job,
        regenerate_background=regenerate_background,
        skip_batch_bg_sync=skip_bg_sync,
        allow_rerender=allow_rerender,
    )

    jobs_to_enqueue: list[int] = [job_id]
    if should_spread:
        sib_rows = conn.execute(
            "SELECT * FROM content_jobs WHERE batch_id = ? AND id != ? ORDER BY id ASC",
            (batch_id, job_id),
        ).fetchall()
        allowed_states = (
            JobStatus.HATA,
            JobStatus.METIN_HAZIR,
            JobStatus.RENDER_EDILDI,
            JobStatus.ONAYLANDI,
            JobStatus.REVIZE_GEREKLI,
        )
        for srow in sib_rows:
            sib = ContentJob.from_row(srow)
            if sib.status not in allowed_states or sib.id is None:
                continue
            _prepare_job_for_retry_enqueue(
                conn,
                sib,
                regenerate_background=regenerate_background,
                skip_batch_bg_sync=False,
                allow_rerender=True,
            )
            jobs_to_enqueue.append(int(sib.id))

    try:
        for jid in jobs_to_enqueue:
            ctx.render_worker.enqueue_job(conn, jid, by_operator=True)
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RenderError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    updated_row = conn.execute(
        "SELECT * FROM content_jobs WHERE id = ? AND batch_id = ?",
        (job_id, batch_id),
    ).fetchone()
    updated_job = ContentJob.from_row(updated_row)
    branch = get_branch(conn, updated_job.branch_id)
    return batch, manifest, branch, updated_job


def perform_enqueue_batch_jobs(
    conn: sqlite3.Connection,
    ctx: AppContext,
    batch_id: int,
    selected_job_ids: list[int] | None = None,
) -> list[int]:
    """Partideki hazır/seçili işleri render kuyruğuna alır ve kuyruğa eklenen ID listesini döndürür."""
    _load_batch_and_manifest(conn, batch_id)
    target_ids = list(selected_job_ids or [])
    if not target_ids:
        rows = conn.execute(
            "SELECT id FROM content_jobs WHERE batch_id = ? AND status = ? ORDER BY id ASC",
            (batch_id, JobStatus.METIN_HAZIR.value),
        ).fetchall()
        target_ids = [int(row["id"]) for row in rows]

    enqueued_ids: list[int] = []
    for jid in target_ids:
        row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ? AND batch_id = ?",
            (jid, batch_id),
        ).fetchone()
        if row is None:
            continue
        job = ContentJob.from_row(row)
        if job.status not in (JobStatus.METIN_HAZIR, JobStatus.HATA):
            continue
        try:
            ctx.render_worker.enqueue_job(conn, jid, by_operator=True)
            enqueued_ids.append(jid)
        except (InvalidTransitionError, RenderError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return enqueued_ids


@router.post("/{batch_id}/jobs/{job_id}/save", response_model=None)
async def save_job_text_fields(
    batch_id: int,
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Operatörün düzenlediği metin alanlarını ve caption'ı doğrular ve kaydeder."""
    form = await request.form()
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

        branch: BranchAccount = get_branch(conn, job.branch_id)

        cleaned_fields: dict[str, str] = {}
        validation_error: str | None = None
        for spec in manifest.text_fields:
            if spec.name in FORBIDDEN_TEXT_FIELD_NAMES:
                continue
            raw_val = form.get(f"field__{spec.name}")
            val = raw_val.strip() if isinstance(raw_val, str) else ""
            cleaned_fields[spec.name] = val
            if validation_error is None:
                if spec.required and not val:
                    validation_error = f"'{spec.label}' alanı boş bırakılamaz."
                elif len(val) > spec.max_chars:
                    validation_error = (
                        f"'{spec.label}' alanı en fazla {spec.max_chars} karakter olabilir "
                        f"(girilen: {len(val)})."
                    )

        raw_caption = form.get("caption")
        caption_text = raw_caption.strip() if isinstance(raw_caption, str) else ""
        if validation_error is None and manifest.caption_rules.required and not caption_text:
            validation_error = "Instagram açıklaması (caption) boş bırakılamaz."
        caption_max = getattr(manifest.caption_rules, "max_chars", None)
        if validation_error is None and caption_max and len(caption_text) > caption_max:
            validation_error = (
                f"Instagram açıklaması (caption) en fazla {caption_max} karakter olabilir "
                f"(girilen: {len(caption_text)})."
            )

        if validation_error is None and batch.branch_mode != "logo_only":
            validation_error = check_cross_branch_duplicate_error(
                conn,
                batch_id=batch_id,
                job_id=job_id,
                manifest=manifest,
                cleaned_fields=cleaned_fields,
                caption_text=caption_text,
            )

        if validation_error is not None:
            if request.headers.get("HX-Request") == "true":
                preview_job = job.model_copy(
                    update={"text_fields": cleaned_fields or job.text_fields, "caption": caption_text}
                )
                return ctx.jinja.TemplateResponse(
                    request=request,
                    name="batches/_job_card.html",
                    context={
                        "batch": batch,
                        "manifest": manifest,
                        "job": preview_job,
                        "branch": branch,
                        "card_error": validation_error,
                        "saved_notice": None,
                    },
                    status_code=400,
                )
            raise HTTPException(status_code=400, detail=validation_error)

        updated_job = apply_batch_job_save(
            conn,
            batch=batch,
            manifest=manifest,
            job=job,
            branch=branch,
            cleaned_fields=cleaned_fields,
            caption_text=caption_text,
        )

    if request.headers.get("HX-Request") == "true":
        return ctx.jinja.TemplateResponse(
            request=request,
            name="batches/_job_card.html",
            context={
                "batch": batch,
                "manifest": manifest,
                "job": updated_job,
                "branch": branch,
                "card_error": None,
                "saved_notice": "Metin kaydedildi ✓",
            },
        )
    return RedirectResponse(url=f"/batches/{batch_id}#job-{job_id}", status_code=303)


@router.post("/{batch_id}/jobs/{job_id}/regenerate", response_model=None)
def regenerate_single_job(
    batch_id: int,
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Tek bir şube için kopya-korumalı ajan metin yeniden üretimi yapar."""
    with open_db(ctx) as conn:
        batch, manifest, branch, job_out, card_error, saved_notice = perform_regenerate_job(
            conn, ctx, batch_id, job_id
        )

    if request.headers.get("HX-Request") == "true":
        return ctx.jinja.TemplateResponse(
            request=request,
            name="batches/_job_card.html",
            context={
                "batch": batch,
                "manifest": manifest,
                "job": job_out,
                "branch": branch,
                "card_error": card_error,
                "saved_notice": saved_notice,
            },
        )
    return RedirectResponse(url=f"/batches/{batch_id}#job-{job_id}", status_code=303)


@router.post("/{batch_id}/approve-all", response_model=None)
def approve_all_batch_jobs(
    batch_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Partideki tüm RENDER_EDILDI işleri operatör onayıyla ONAYLANDI durumuna geçirir."""
    with open_db(ctx) as conn:
        perform_approve_all_batch_jobs(conn, batch_id)
    return RedirectResponse(url=f"/batches/{batch_id}", status_code=303)


@router.post("/{batch_id}/jobs/{job_id}/retry", response_model=None)
def retry_single_job(
    batch_id: int,
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """HATA durumundaki tek bir işi diğer işleri etkilemeden yeniden render kuyruğuna ekler."""
    with open_db(ctx) as conn:
        batch, manifest, branch, updated_job = perform_retry_batch_job(
            conn, ctx, batch_id, job_id
        )

        if request.headers.get("HX-Request") == "true":
            return ctx.jinja.TemplateResponse(
                request=request,
                name="batches/_job_card.html",
                context={
                    "batch": batch,
                    "manifest": manifest,
                    "job": updated_job,
                    "branch": branch,
                    "card_error": None,
                    "saved_notice": "İş yeniden render kuyruğuna alındı ✓",
                },
            )
    return RedirectResponse(url=f"/batches/{batch_id}#job-{job_id}", status_code=303)


@router.post("/{batch_id}/enqueue", response_model=None)
async def enqueue_batch_render(
    batch_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Operatör onayıyla seçili/hazır işleri arka plan render kuyruğuna ekler."""
    form = await request.form()
    raw_job_ids = form.getlist("job_ids")

    selected_job_ids: list[int] = []
    for raw_id in raw_job_ids:
        try:
            selected_job_ids.append(int(str(raw_id)))
        except ValueError:
            pass

    with open_db(ctx) as conn:
        perform_enqueue_batch_jobs(conn, ctx, batch_id, selected_job_ids)

    return RedirectResponse(url=f"/batches/{batch_id}", status_code=303)
