"""Kampanya partisi oluşturma, dinamik şablon formu, metin inceleme/onay ve render kuyruğu rotaları."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.db.database import record_status_transition
from app.db.models import CampaignBatch, ContentJob, InvalidTransitionError, JobStatus
from app.routes._uploads import (
    CAMPAIGN_ASSET_EXTENSIONS,
    UploadValidationError,
    has_uploaded_file,
    save_upload_file,
)
from app.services.branch_service import (
    BranchAccount,
    BranchServiceError,
    get_branch,
    list_branches,
    validate_branch_for_generation,
    validate_branches_for_batch,
)
from app.services.render_worker import RenderError
from app.services.template_registry import (
    FORBIDDEN_TEXT_FIELD_NAMES,
    ConceptManifest,
    TemplateNotFoundError,
    get_template,
    get_template_manifest,
    list_templates,
    parse_template_manifest,
)
from app.services.variation_agent import (
    VariationError,
    VariationOutput,
    build_generated_props,
)
from app.web_app import AppContext, get_ctx, open_db

router = APIRouter(prefix="/batches", tags=["batches"])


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
    return {
        "total": len(jobs),
        "ready_count": counts.get(JobStatus.METIN_HAZIR.value, 0),
        "queued_count": queued_count,
        "rendered_count": counts.get(JobStatus.RENDER_EDILDI.value, 0)
        + counts.get(JobStatus.ONAYLANDI.value, 0)
        + counts.get(JobStatus.PAYLASILDI.value, 0),
        "revision_count": counts.get(JobStatus.REVIZE_GEREKLI.value, 0),
        "error_count": counts.get(JobStatus.HATA.value, 0),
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
        templates = list_templates(conn, active_only=False)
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

    with open_db(ctx) as conn:
        templates = list_templates(conn, active_only=False)
        try:
            selected_template = get_template(conn, concept_code)
            manifest = parse_template_manifest(selected_template)
            shared_params = _default_shared_params(manifest)
        except TemplateNotFoundError as exc:
            error_message = str(exc)

    if manifest is not None and error_message is None:
        try:
            for field in manifest.shared_fields:
                text_key = f"shared__{field.name}"
                file_key = f"shared_file__{field.name}"
                multi_file_key = f"shared_files__{field.name}"

                if field.type == "bool":
                    shared_params[field.name] = form.get(text_key) is not None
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
                            allowed_extensions=CAMPAIGN_ASSET_EXTENSIONS,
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
                        shared_params[field.name] = val_str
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
                    raw_val = form.get(text_key)
                    val_str = raw_val.strip() if isinstance(raw_val, str) else ""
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
                "selected_template": selected_template,
                "manifest": manifest,
                "shared_params": shared_params,
                "branch_items": branch_items,
                "target_date": target_date_raw,
                "error_message": error_message or "Kampanya oluşturulamadı.",
            },
            status_code=400,
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    with open_db(ctx) as conn:
        with conn:
            cursor = conn.execute(
                """
                INSERT INTO campaign_batches (
                    concept_code, concept_version, target_date, shared_params, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    manifest.code,
                    manifest.version,
                    target_date.isoformat(),
                    json.dumps(shared_params, ensure_ascii=False),
                    now_iso,
                ),
            )
            batch_id = int(cursor.lastrowid)

            for branch_id in selected_ids:
                conn.execute(
                    """
                    INSERT INTO content_jobs (
                        batch_id, branch_id, status, text_fields, caption, hashtags,
                        generated_props_json, revision, status_history, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        branch_id,
                        JobStatus.TASLAK.value,
                        "{}",
                        "",
                        "[]",
                        "{}",
                        0,
                        "[]",
                        now_iso,
                        now_iso,
                    ),
                )

        ctx.variation_service.generate_for_batch(conn, batch_id)
    return RedirectResponse(url=f"/batches/{batch_id}", status_code=303)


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
            if spec.required and not val:
                validation_error = f"'{spec.label}' alanı boş bırakılamaz."
                break
            if len(val) > spec.max_chars:
                validation_error = (
                    f"'{spec.label}' alanı en fazla {spec.max_chars} karakter olabilir "
                    f"(girilen: {len(val)})."
                )
                break
            cleaned_fields[spec.name] = val

        raw_caption = form.get("caption")
        caption_text = raw_caption.strip() if isinstance(raw_caption, str) else ""
        if validation_error is None and manifest.caption_rules.required and not caption_text:
            validation_error = "Instagram açıklaması (caption) boş bırakılamaz."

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
        batch, _template, manifest = _load_batch_and_manifest(conn, batch_id)
        row = conn.execute(
            "SELECT 1 FROM content_jobs WHERE id = ? AND batch_id = ?",
            (job_id, batch_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"İş bulunamadı (job_id={job_id}).")

        try:
            result = ctx.variation_service.generate_for_job(conn, job_id)
        except InvalidTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except VariationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        branch = get_branch(conn, result.branch_id)
    if request.headers.get("HX-Request") == "true":
        return ctx.jinja.TemplateResponse(
            request=request,
            name="batches/_job_card.html",
            context={
                "batch": batch,
                "manifest": manifest,
                "job": result.job,
                "branch": branch,
                "card_error": result.error if not result.succeeded else None,
                "saved_notice": "Yeni varyasyon üretildi ✓" if result.succeeded else None,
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
        _load_batch_and_manifest(conn, batch_id)
        if not selected_job_ids:
            rows = conn.execute(
                "SELECT id FROM content_jobs WHERE batch_id = ? AND status = ? ORDER BY id ASC",
                (batch_id, JobStatus.METIN_HAZIR.value),
            ).fetchall()
            selected_job_ids = [int(row["id"]) for row in rows]

        for jid in selected_job_ids:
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
            except (InvalidTransitionError, RenderError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    return RedirectResponse(url=f"/batches/{batch_id}", status_code=303)
