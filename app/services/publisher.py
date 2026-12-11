"""Yayın adaptörü sınırı (PublisherAdapter) ve Faz 1 yerel teslim adaptörü (LocalPanelPublisher)."""

from __future__ import annotations

import json
import os
import sqlite3
from abc import ABC, abstractmethod
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from app.config import EXPORTS_DIR
from app.db.database import record_status_transition
from app.db.models import (
    BranchAccount,
    ConceptTemplateRecord,
    ContentJob,
    JobStatus,
)


class PublisherError(Exception):
    """Teslim veya yayın işaretleme sırasında oluşan hata."""


class PublishResult(BaseModel):
    """Teslim adaptörünün döndürdüğü yerel/harici çıktı özeti."""

    job_id: int
    adapter_name: str
    output_dir: Path
    caption_path: Path
    metadata_path: Path
    media_path: Path | None = None
    delivered_at: datetime


class PublisherAdapter(ABC):
    """Çekirdek üretim motorunu teslim/yayın hedefinden izole eden soyut arayüz."""

    @property
    @abstractmethod
    def adapter_name(self) -> str:
        """Adaptörün kısa teknik adını döndürür."""

    @abstractmethod
    def deliver(
        self,
        job: ContentJob,
        branch: BranchAccount,
        template: ConceptTemplateRecord,
        *,
        target_date: str | date | None = None,
        conn: sqlite3.Connection | None = None,
        now: datetime | None = None,
    ) -> PublishResult:
        """Hazır içerik işini hedef ortama teslim eder."""

    @abstractmethod
    def mark_published(
        self,
        conn: sqlite3.Connection,
        job_id: int,
        *,
        note: str | None = None,
        now: datetime | None = None,
    ) -> ContentJob:
        """Onaylı işi PAYLASILDI durumuna geçirir ve paylaşım zamanını kaydeder."""


def build_job_export_dir(
    exports_dir: Path,
    target_date: str | date,
    branch_slug: str,
    concept_code: str,
    job_id: int,
) -> Path:
    """Çakışmasız çıktı dizinini (exports/YYYY-AA-GG/<sube_slug>/<concept_code>-<job_id>/) oluşturur."""
    date_part = target_date.isoformat() if isinstance(target_date, date) else str(target_date).strip()
    return Path(exports_dir) / date_part / branch_slug / f"{concept_code}-{job_id}"


def _write_text_atomic(target_path: Path, content: str) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.parent / f".tmp_{target_path.stem}_{uuid4().hex[:8]}.tmp"
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, target_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _resolve_background_source_meta(
    conn: sqlite3.Connection | None,
    job: ContentJob,
) -> dict[str, Any] | None:
    """Arka plan kaynağı ve (varsa) fotoğrafçı atıf bilgisini döndürür."""
    raw_bg = (job.background_image_path or "").strip()
    if not raw_bg:
        return None
    meta: dict[str, Any] = {
        "provider": "local_pool",
        "photo_id": Path(raw_bg).name,
        "photographer_name": "",
        "source_page_url": "",
        "local_path": raw_bg,
    }
    if conn is None:
        return meta
    try:
        row = conn.execute(
            """
            SELECT provider, photo_id, photographer_name, source_page_url
            FROM stock_photo_assets
            WHERE local_path = ? OR local_path LIKE ?
            LIMIT 1
            """,
            (raw_bg, "%" + Path(raw_bg).name),
        ).fetchone()
    except sqlite3.Error:
        return meta
    if row is not None:
        meta.update(
            provider=row["provider"],
            photo_id=row["photo_id"],
            photographer_name=row["photographer_name"] or "",
            source_page_url=row["source_page_url"] or "",
        )
    return meta


class LocalPanelPublisher(PublisherAdapter):
    """Faz 1: Çıktıları exports/YYYY-AA-GG/<sube_slug>/<concept_code>-<job_id>/ altına yazan yerel adaptör."""

    def __init__(
        self,
        exports_dir: Path | None = None,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        self.exports_dir: Path = exports_dir if exports_dir is not None else EXPORTS_DIR
        self._conn = conn

    @property
    def adapter_name(self) -> str:
        return "local_panel"

    def _resolve_target_date(
        self,
        job: ContentJob,
        *,
        target_date: str | date | None,
        conn: sqlite3.Connection | None,
        fallback_now: datetime,
    ) -> str:
        if isinstance(target_date, date):
            return target_date.isoformat()
        if isinstance(target_date, str) and target_date.strip():
            return target_date.strip()
        if conn is not None:
            row = conn.execute(
                "SELECT target_date FROM campaign_batches WHERE id = ?",
                (job.batch_id,),
            ).fetchone()
            if row is not None and row["target_date"]:
                return str(row["target_date"])
        if job.created_at is not None:
            return job.created_at.date().isoformat()
        return fallback_now.date().isoformat()

    def deliver(
        self,
        job: ContentJob,
        branch: BranchAccount,
        template: ConceptTemplateRecord,
        *,
        target_date: str | date | None = None,
        conn: sqlite3.Connection | None = None,
        now: datetime | None = None,
    ) -> PublishResult:
        if job.id is None:
            raise PublisherError("Veritabanı kimliği (id) olmayan iş teslim edilemez.")

        timestamp = now or datetime.now(timezone.utc)
        active_conn = conn if conn is not None else self._conn
        date_folder = self._resolve_target_date(
            job,
            target_date=target_date,
            conn=active_conn,
            fallback_now=timestamp,
        )

        output_dir = build_job_export_dir(
            self.exports_dir,
            date_folder,
            branch.slug,
            template.code,
            job.id,
        )
        output_dir.mkdir(parents=True, exist_ok=True)

        caption_path = output_dir / "caption.txt"
        metadata_path = output_dir / "metadata.json"
        media_path = Path(job.output_media_path) if job.output_media_path else None

        _write_text_atomic(caption_path, job.caption)

        layout_overrides: dict[str, Any] = {}
        raw_overrides = (job.layout_overrides_json or "").strip()
        if raw_overrides:
            try:
                decoded = json.loads(raw_overrides)
                if isinstance(decoded, dict) and (
                    decoded.get("blocks")
                    or decoded.get("photoCrop")
                    or (
                        decoded.get("themeVariant")
                        and decoded.get("themeVariant") != "navy"
                    )
                ):
                    layout_overrides = decoded
            except json.JSONDecodeError:
                layout_overrides = {}

        metadata: dict[str, Any] = {
            "job_id": job.id,
            "batch_id": job.batch_id,
            "branch_id": branch.id,
            "branch_slug": branch.slug,
            "branch_display_name": branch.display_name,
            "branch_handle": branch.handle,
            "concept_code": template.code,
            "concept_name": template.name,
            "concept_version": template.version,
            "template_version": template.version,
            "layout_mode": "custom" if layout_overrides else "default",
            "layout_overrides": layout_overrides,
            "background_source": _resolve_background_source_meta(active_conn, job),
            "media_type": template.media_type.value,
            "target_date": date_folder,
            "status": job.status.value,
            "revision": job.revision,
            "adapter": self.adapter_name,
            "output_dir": str(output_dir),
            "files": {
                "caption": str(caption_path),
                "metadata": str(metadata_path),
                "media": str(media_path) if media_path is not None else None,
            },
            "delivered_at": timestamp.isoformat(),
            "published_at": job.published_at.isoformat() if job.published_at else None,
            "external_post_id": None,
        }
        _write_text_atomic(
            metadata_path,
            json.dumps(metadata, ensure_ascii=False, indent=2),
        )

        if active_conn is not None:
            with active_conn:
                active_conn.execute(
                    """
                    UPDATE content_jobs
                    SET output_dir = ?,
                        output_caption_path = ?,
                        output_metadata_path = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        str(output_dir),
                        str(caption_path),
                        str(metadata_path),
                        timestamp.isoformat(),
                        job.id,
                    ),
                )

        return PublishResult(
            job_id=job.id,
            adapter_name=self.adapter_name,
            output_dir=output_dir,
            caption_path=caption_path,
            metadata_path=metadata_path,
            media_path=media_path,
            delivered_at=timestamp,
        )

    def mark_published(
        self,
        conn: sqlite3.Connection,
        job_id: int,
        *,
        note: str | None = None,
        now: datetime | None = None,
    ) -> ContentJob:
        row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            raise PublisherError(f"İçerik işi bulunamadı (id={job_id}).")

        job = ContentJob.from_row(row)
        timestamp = now or datetime.now(timezone.utc)
        transition_note = note or "Yerel panel üzerinden paylaşıldı olarak işaretlendi."
        updated = job.transition_to(
            JobStatus.PAYLASILDI,
            by_operator=True,
            note=transition_note,
            now=timestamp,
        ).model_copy(update={"published_at": timestamp})

        metadata_payload: dict[str, Any] = {
            "job_id": job_id,
            "adapter": self.adapter_name,
            "note": transition_note,
            "published_at": timestamp.isoformat(),
        }
        if updated.output_metadata_path:
            meta_file = Path(updated.output_metadata_path)
            if meta_file.is_file():
                meta_data = json.loads(meta_file.read_text(encoding="utf-8"))
                meta_data["status"] = updated.status.value
                meta_data["published_at"] = timestamp.isoformat()
                _write_text_atomic(
                    meta_file,
                    json.dumps(meta_data, ensure_ascii=False, indent=2),
                )
                metadata_payload = meta_data

        history_payload = [
            entry.model_dump(mode="json") for entry in updated.status_history
        ]
        with conn:
            conn.execute(
                """
                UPDATE content_jobs
                SET status = ?,
                    published_at = ?,
                    status_history = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    updated.status.value,
                    timestamp.isoformat(),
                    json.dumps(history_payload, ensure_ascii=False),
                    timestamp.isoformat(),
                    job_id,
                ),
            )
            record_status_transition(
                conn,
                job_id=job_id,
                from_status=job.status,
                to_status=JobStatus.PAYLASILDI,
                actor="operator",
                note=transition_note,
                created_at=timestamp,
            )
            conn.execute(
                """
                INSERT INTO publication_records (
                    job_id, adapter_name, output_dir, media_path, published_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    self.adapter_name,
                    updated.output_dir,
                    updated.output_media_path,
                    timestamp.isoformat(),
                    json.dumps(metadata_payload, ensure_ascii=False),
                ),
            )

        return updated
