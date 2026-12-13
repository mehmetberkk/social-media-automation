"""Günlük dağıtım panosu ("Şu Hesaba Şu Atılacak") ve 4 tek-tık kart aksiyonu."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.db.database import record_status_transition
from app.db.models import (
    BranchAccount,
    ContentJob,
    InvalidTransitionError,
    JobStatus,
    MediaType,
)
from app.services.branch_service import list_branches
from app.services.publisher import PublisherError
from app.services.render_worker import RenderError
from app.services.template_registry import list_templates
from app.web_app import AppContext, get_ctx, open_db

router = APIRouter(tags=["dashboard"])

_PENDING_STATUSES: tuple[str, ...] = (
    JobStatus.TASLAK.value,
    JobStatus.METIN_HAZIR.value,
    JobStatus.RENDER_KUYRUKTA.value,
    JobStatus.RENDER_EDILDI.value,
    JobStatus.ONAYLANDI.value,
)
_PUBLISHED_STATUSES: tuple[str, ...] = (JobStatus.PAYLASILDI.value,)
_ERROR_STATUSES: tuple[str, ...] = (
    JobStatus.HATA.value,
    JobStatus.REVIZE_GEREKLI.value,
)


def _row_to_card_item(row: sqlite3.Row) -> dict[str, Any]:
    job = ContentJob.from_row(row)
    return {
        "job": job,
        "branch_display_name": row["branch_display_name"],
        "branch_handle": row["branch_handle"],
        "branch_slug": row["branch_slug"],
        "concept_code": row["concept_code"],
        "concept_name": row["concept_name"],
        "media_type": MediaType(row["media_type"]),
        "target_date": row["target_date"],
    }


def _load_card_item(conn: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT cj.*,
               ba.display_name AS branch_display_name,
               ba.handle AS branch_handle,
               ba.slug AS branch_slug,
               cb.concept_code AS concept_code,
               cb.target_date AS target_date,
               ct.name AS concept_name,
               ct.media_type AS media_type
        FROM content_jobs cj
        JOIN campaign_batches cb ON cb.id = cj.batch_id
        JOIN branch_accounts ba ON ba.id = cj.branch_id
        JOIN concept_templates ct ON ct.code = cb.concept_code
        WHERE cj.id = ?
        """,
        (job_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"İçerik işi bulunamadı (job_id={job_id}).")
    return _row_to_card_item(row)


def _persist_status_change(
    conn: sqlite3.Connection,
    job: ContentJob,
    *,
    from_status: JobStatus | None = None,
    actor: str = "operator",
    note: str | None = None,
) -> None:
    timestamp = job.updated_at or datetime.now(timezone.utc)
    timestamp_iso = timestamp.isoformat()
    history_payload = [entry.model_dump(mode="json") for entry in job.status_history]
    with conn:
        conn.execute(
            """
            UPDATE content_jobs
            SET status = ?,
                error_message = ?,
                error_log = ?,
                status_history = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                job.status.value,
                job.error_message,
                job.error_log,
                json.dumps(history_payload, ensure_ascii=False),
                timestamp_iso,
                job.id,
            ),
        )
        if from_status is not None and from_status != job.status:
            record_status_transition(
                conn,
                job_id=job.id,
                from_status=from_status,
                to_status=job.status,
                actor=actor,
                note=note,
                created_at=timestamp,
            )


def _card_or_redirect(
    request: Request,
    conn: sqlite3.Connection,
    ctx: AppContext,
    job_id: int,
) -> Response:
    if request.headers.get("HX-Request") == "true":
        item = _load_card_item(conn, job_id)
        return ctx.jinja.TemplateResponse(
            request=request,
            name="dashboard/_job_card.html",
            context={"item": item},
        )
    referer = request.headers.get("referer") or "/"
    return RedirectResponse(url=referer, status_code=303)


def _build_dashboard_where(
    *,
    effective_date: str | None,
    parsed_branch_id: int | None,
    cleaned_concept: str | None,
    cleaned_status: str,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if effective_date is not None:
        clauses.append("cb.target_date = ?")
        params.append(effective_date)

    if parsed_branch_id is not None:
        clauses.append("cj.branch_id = ?")
        params.append(parsed_branch_id)

    if cleaned_concept is not None:
        clauses.append("cb.concept_code = ?")
        params.append(cleaned_concept)

    if cleaned_status == "pending":
        placeholders = ", ".join("?" for _ in _PENDING_STATUSES)
        clauses.append(f"cj.status IN ({placeholders})")
        params.extend(_PENDING_STATUSES)
    elif cleaned_status == "published":
        placeholders = ", ".join("?" for _ in _PUBLISHED_STATUSES)
        clauses.append(f"cj.status IN ({placeholders})")
        params.extend(_PUBLISHED_STATUSES)
    elif cleaned_status == "error":
        placeholders = ", ".join("?" for _ in _ERROR_STATUSES)
        clauses.append(f"cj.status IN ({placeholders})")
        params.extend(_ERROR_STATUSES)
    elif cleaned_status in {s.value for s in JobStatus}:
        clauses.append("cj.status = ?")
        params.append(cleaned_status)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def query_dashboard_cards(
    conn: sqlite3.Connection,
    *,
    effective_date: str | None,
    branch_id: int | None = None,
    concept_code: str | None = None,
    status: str = "all",
) -> list[dict[str, Any]]:
    """Filtrelere göre dağıtım panosu kart listesini sorgular."""
    where_sql, params = _build_dashboard_where(
        effective_date=effective_date,
        parsed_branch_id=branch_id,
        cleaned_concept=concept_code,
        cleaned_status=status,
    )
    rows = conn.execute(
        f"""
        SELECT cj.*,
               ba.display_name AS branch_display_name,
               ba.handle AS branch_handle,
               ba.slug AS branch_slug,
               cb.concept_code AS concept_code,
               cb.target_date AS target_date,
               ct.name AS concept_name,
               ct.media_type AS media_type
        FROM content_jobs cj
        JOIN campaign_batches cb ON cb.id = cj.batch_id
        JOIN branch_accounts ba ON ba.id = cj.branch_id
        JOIN concept_templates ct ON ct.code = cb.concept_code
        {where_sql}
        ORDER BY cb.target_date DESC, ba.display_name ASC, cj.id DESC
        """,
        params,
    ).fetchall()
    return [_row_to_card_item(row) for row in rows]


def resolve_job_folder_target(ctx: AppContext, item: dict[str, Any]) -> Path:
    """İş için açılacak çıktı dosyası veya klasörünü path-traversal kontrolüyle çözer."""
    job: ContentJob = item["job"]
    exports_root = ctx.exports_dir.resolve()
    target_path: Path | None = None

    if job.output_media_path:
        raw_media = Path(job.output_media_path)
        candidate = (
            raw_media if raw_media.is_absolute() else ctx.base_dir / raw_media
        ).resolve()
        if candidate.is_relative_to(exports_root) and candidate.is_file():
            target_path = candidate

    if target_path is None and job.output_dir:
        raw_dir = Path(job.output_dir)
        candidate_dir = (
            raw_dir if raw_dir.is_absolute() else ctx.base_dir / raw_dir
        ).resolve()
        if candidate_dir.is_relative_to(exports_root) and candidate_dir.is_dir():
            target_path = candidate_dir

    if target_path is None:
        fallback_dir = (exports_root / str(item["target_date"]) / str(item["branch_slug"])).resolve()
        if fallback_dir.is_relative_to(exports_root) and fallback_dir.is_dir():
            target_path = fallback_dir

    if target_path is None:
        raise HTTPException(
            status_code=404,
            detail="Açılacak çıktı dosyası veya klasörü bulunamadı.",
        )
    return target_path


def perform_revise_job(conn: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    """İşi REVIZE_GEREKLI durumuna geçirir ve güncel kart bilgisini döndürür."""
    item = _load_card_item(conn, job_id)
    job: ContentJob = item["job"]
    if job.status != JobStatus.REVIZE_GEREKLI:
        try:
            updated = job.transition_to(
                JobStatus.REVIZE_GEREKLI,
                by_operator=True,
                note="Dağıtım panosundan revize istendi.",
            )
        except InvalidTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _persist_status_change(
            conn,
            updated,
            from_status=job.status,
            actor="operator",
            note="Dağıtım panosundan revize istendi.",
        )
    return _load_card_item(conn, job_id)


def perform_approve_job(conn: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    """RENDER_EDILDI durumundaki işi ONAYLANDI durumuna geçirir ve güncel kartı döndürür."""
    item = _load_card_item(conn, job_id)
    job: ContentJob = item["job"]
    try:
        updated = job.transition_to(
            JobStatus.ONAYLANDI,
            by_operator=True,
            note="Operatör panodan onayladı.",
        )
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    _persist_status_change(
        conn,
        updated,
        from_status=job.status,
        actor="operator",
        note="Operatör panodan onayladı.",
    )
    return _load_card_item(conn, job_id)


def perform_mark_published(
    conn: sqlite3.Connection,
    ctx: AppContext,
    job_id: int,
) -> dict[str, Any]:
    """ONAYLANDI durumundaki işi PAYLASILDI işaretler ve güncel kartı döndürür."""
    item = _load_card_item(conn, job_id)
    job: ContentJob = item["job"]
    if job.status != JobStatus.ONAYLANDI:
        raise HTTPException(
            status_code=409,
            detail="Yalnızca ONAYLANDI durumundaki işler paylaşıldı işaretlenebilir.",
        )
    try:
        ctx.publisher.mark_published(conn, job_id)
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PublisherError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _load_card_item(conn, job_id)


def perform_retry_render(
    conn: sqlite3.Connection,
    ctx: AppContext,
    job_id: int,
) -> dict[str, Any]:
    """HATA durumundaki işi yeniden render kuyruğuna gönderir ve güncel kartı döndürür."""
    item = _load_card_item(conn, job_id)
    job: ContentJob = item["job"]
    if job.status != JobStatus.HATA:
        raise HTTPException(
            status_code=409,
            detail="Yalnızca HATA durumundaki işler tekrar denenebilir.",
        )
    try:
        ctx.render_worker.enqueue_job(conn, job_id, by_operator=True)
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RenderError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _load_card_item(conn, job_id)


@router.get("/", response_class=HTMLResponse)
def dashboard_page(
    request: Request,
    target_date: str | None = None,
    branch_id: str | None = None,
    concept_code: str | None = None,
    status: str = "all",
    ctx: AppContext = Depends(get_ctx),
) -> HTMLResponse:
    """Günlük dağıtım panosunu tarih, şube, konsept ve durum filtreleriyle gösterir."""
    if target_date is None:
        effective_date: str | None = date.today().isoformat()
    else:
        cleaned_date = target_date.strip()
        if not cleaned_date or cleaned_date.lower() == "all":
            effective_date = None
        else:
            try:
                effective_date = date.fromisoformat(cleaned_date).isoformat()
            except ValueError:
                effective_date = date.today().isoformat()

    parsed_branch_id: int | None = None
    if branch_id and branch_id.strip():
        try:
            parsed_branch_id = int(branch_id.strip())
        except ValueError:
            parsed_branch_id = None

    cleaned_concept = concept_code.strip() if concept_code and concept_code.strip() else None
    cleaned_status = (status or "all").strip().lower()
    if cleaned_status not in ("all", "pending", "published", "error"):
        cleaned_status = "all"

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

    return ctx.jinja.TemplateResponse(
        request=request,
        name="dashboard/index.html",
        context={
            "active_nav": "dashboard",
            "cards": cards,
            "branches": branches,
            "templates": templates,
            "filters": {
                "target_date": effective_date or "",
                "branch_id": parsed_branch_id,
                "concept_code": cleaned_concept or "",
                "status": cleaned_status,
                "today": date.today().isoformat(),
            },
        },
    )


@router.post("/jobs/{job_id}/open-folder", response_model=None)
def open_job_folder(
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Üretilen medya dosyasını veya şube çıktı klasörünü işletim sisteminde açar."""
    with open_db(ctx) as conn:
        item = _load_card_item(conn, job_id)
    target_path = resolve_job_folder_target(ctx, item)

    ctx.folder_opener(target_path)

    if request.headers.get("HX-Request") == "true":
        return HTMLResponse('<span class="action-feedback">Klasör açıldı ✓</span>')
    return JSONResponse({"ok": True, "path": str(target_path)})


@router.post("/jobs/{job_id}/revise", response_model=None)
def revise_job(
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """İşi REVIZE_GEREKLI durumuna geçirip metin düzenleme ekranına yönlendirir."""
    with open_db(ctx) as conn:
        item = perform_revise_job(conn, job_id)
        job: ContentJob = item["job"]

    target_url = f"/batches/{job.batch_id}#job-{job.id}"
    if request.headers.get("HX-Request") == "true":
        return Response(status_code=200, headers={"HX-Redirect": target_url})
    return RedirectResponse(url=target_url, status_code=303)


@router.post("/jobs/{job_id}/approve", response_model=None)
def approve_job(
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """RENDER_EDILDI durumundaki işi operatör onayıyla ONAYLANDI durumuna geçirir."""
    with open_db(ctx) as conn:
        perform_approve_job(conn, job_id)
        return _card_or_redirect(request, conn, ctx, job_id)


@router.post("/jobs/{job_id}/mark-published", response_model=None)
def mark_job_published(
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Yalnızca ONAYLANDI durumundaki işi durum makinesine uygun biçimde PAYLASILDI işaretler."""
    with open_db(ctx) as conn:
        perform_mark_published(conn, ctx, job_id)
        return _card_or_redirect(request, conn, ctx, job_id)


@router.post("/jobs/{job_id}/retry-render", response_model=None)
@router.post("/jobs/{job_id}/retry", response_model=None)
def retry_render_job(
    job_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """HATA durumundaki işi operatör eylemiyle yeniden render kuyruğuna gönderir."""
    with open_db(ctx) as conn:
        perform_retry_render(conn, ctx, job_id)
        return _card_or_redirect(request, conn, ctx, job_id)
