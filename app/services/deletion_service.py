"""Merkezi güvenli veritabanı ve disk temizliği (Silme Yönetimi) servisi."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import config as app_config
from app.db.models import JobStatus
from app.services.background_pool import VALID_BACKGROUND_EXTENSIONS

logger = logging.getLogger(__name__)

_FORBIDDEN_DIR_NAMES: frozenset[str] = frozenset(
    {
        "_backups",
        ".git",
        "agency_archive",
        "templates",
    }
)
_FORBIDDEN_FILE_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".gitkeep",
    }
)


class DeletionError(Exception):
    """Silme yönetimi işlemlerinde oluşan yapılandırılmış temel hata."""

    status_code: int = 400

    def __init__(
        self,
        detail: str,
        *,
        status_code: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        self.extra: dict[str, Any] = dict(extra or {})

    def to_payload(self) -> dict[str, Any]:
        return {"detail": self.detail, **self.extra}


class NotFoundDeletionError(DeletionError):
    """Silinmek istenen kayıt veya dosya bulunamadığında fırlatılır (404)."""

    status_code: int = 404


class ConflictDeletionError(DeletionError):
    """Aktif render veya bağlı iş nedeniyle onay gerektiğinde fırlatılır (409)."""

    status_code: int = 409


class BadRequestDeletionError(DeletionError):
    """Geçersiz yol veya güvenlik ihlali durumunda fırlatılır (400)."""

    status_code: int = 400


def build_forbidden_roots(base_dir: Path | None = None) -> tuple[Path, ...]:
    """Asla silinemeyecek korumalı dizin ve dosya köklerini döndürür."""
    roots: set[Path] = set()
    for candidate_base in (app_config.BASE_DIR, base_dir):
        if candidate_base is None:
            continue
        resolved_base = Path(candidate_base).resolve()
        roots.add((resolved_base / "_backups").resolve())
        roots.add((resolved_base / "data" / "assets" / "agency_archive").resolve())
        roots.add((resolved_base / "templates").resolve())
        roots.add((resolved_base / ".git").resolve())
        roots.add((resolved_base / ".env").resolve())
    return tuple(roots)


def _is_forbidden_target(
    target: Path,
    *,
    matched_root: Path | None = None,
    forbidden_roots: Iterable[Path] = (),
) -> bool:
    name_lower = target.name.lower()
    if name_lower in _FORBIDDEN_FILE_NAMES:
        return True

    parts_lower = {part.lower() for part in target.parts}
    if parts_lower & {"_backups", ".git", "agency_archive"}:
        return True

    for forbidden in forbidden_roots:
        resolved_forbidden = Path(forbidden).resolve()
        if target == resolved_forbidden or target.is_relative_to(resolved_forbidden):
            return True

    if matched_root is not None:
        if matched_root.name.lower() in _FORBIDDEN_DIR_NAMES:
            return True
        try:
            rel_parts = {p.lower() for p in target.relative_to(matched_root).parts}
        except ValueError:
            return True
        if rel_parts & _FORBIDDEN_DIR_NAMES:
            return True

    return False


def safe_unlink(
    path: Path,
    allowed_roots: list[Path],
    *,
    forbidden_roots: Iterable[Path] | None = None,
) -> bool:
    """Dosya güvenli köklerden birinin içindeyse ve yasaklı alanda değilse siler.

    `Path.resolve().is_relative_to(...)` kontrolü zorunludur; `_backups/`,
    `data/assets/agency_archive/`, `templates/`, `.git/`, `.env` ve `.gitkeep`
    altındaki hiçbir dosya doğrudan veya sembolik bağ üzerinden asla silinmez.
    """
    if path is None or not str(path).strip() or "\x00" in str(path):
        return False
    if not allowed_roots:
        return False

    try:
        target = Path(path).resolve()
    except (OSError, ValueError):
        logger.warning("safe_unlink geçersiz yolu çözemedi: %r", path)
        return False

    effective_forbidden: list[Path] = list(build_forbidden_roots())
    if forbidden_roots is not None:
        effective_forbidden.extend(Path(f).resolve() for f in forbidden_roots)

    matched_root: Path | None = None
    for raw_root in allowed_roots:
        try:
            root = Path(raw_root).resolve()
        except (OSError, ValueError):
            continue
        if root.name.lower() in _FORBIDDEN_DIR_NAMES:
            continue
        if _is_forbidden_target(root, forbidden_roots=effective_forbidden):
            continue
        if target != root and target.is_relative_to(root):
            matched_root = root
            break

    if matched_root is None:
        logger.warning("safe_unlink izin verilen kökler dışındaki yolu reddetti: %s", target)
        return False

    if _is_forbidden_target(
        target,
        matched_root=matched_root,
        forbidden_roots=effective_forbidden,
    ):
        logger.warning("safe_unlink korumalı yolu reddetti: %s", target)
        return False

    if not target.is_file():
        return False

    try:
        target.unlink()
        return True
    except OSError as exc:
        logger.warning("safe_unlink dosya silinemedi (%s): %s", target, exc)
        return False


def _resolve_optional_file_path(raw: str | None, base_dir: Path) -> Path | None:
    if not raw or not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if (
        not trimmed
        or "\x00" in trimmed
        or trimmed.startswith(("http://", "https://", "data:"))
    ):
        return None
    try:
        candidate = Path(trimmed)
        if not candidate.is_absolute():
            candidate = base_dir / candidate
        return candidate.resolve()
    except (OSError, ValueError):
        return None


def _resolve_paths(
    *,
    base_dir: Path | None = None,
    exports_dir: Path | None = None,
    data_exports_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    logos_dir: Path | None = None,
    campaign_assets_dir: Path | None = None,
    renderer_dir: Path | None = None,
) -> dict[str, Any]:
    resolved_base = Path(base_dir).resolve() if base_dir is not None else app_config.BASE_DIR.resolve()
    resolved_exports = (
        Path(exports_dir).resolve()
        if exports_dir is not None
        else (
            resolved_base / "exports"
            if base_dir is not None
            else app_config.EXPORTS_DIR.resolve()
        )
    )
    resolved_data_exports = (
        Path(data_exports_dir).resolve()
        if data_exports_dir is not None
        else (resolved_base / "data" / "exports").resolve()
    )
    resolved_backgrounds = (
        Path(backgrounds_dir).resolve()
        if backgrounds_dir is not None
        else (
            resolved_base / "data" / "assets" / "backgrounds"
            if base_dir is not None
            else app_config.BACKGROUNDS_DIR.resolve()
        )
    )
    resolved_logos = (
        Path(logos_dir).resolve()
        if logos_dir is not None
        else (
            resolved_base / "data" / "assets" / "logos"
            if base_dir is not None
            else app_config.LOGOS_DIR.resolve()
        )
    )
    resolved_campaign_assets = (
        Path(campaign_assets_dir).resolve()
        if campaign_assets_dir is not None
        else (resolved_base / "data" / "campaign_assets").resolve()
    )
    resolved_renderer = (
        Path(renderer_dir).resolve()
        if renderer_dir is not None
        else (
            resolved_base / "renderer"
            if base_dir is not None
            else app_config.RENDERER_DIR.resolve()
        )
    )
    job_assets_root = (resolved_renderer / "public" / "_job_assets").resolve()
    output_allowed_roots = [resolved_exports, resolved_data_exports, job_assets_root]
    forbidden_roots = build_forbidden_roots(resolved_base)
    return {
        "base_dir": resolved_base,
        "exports_dir": resolved_exports,
        "data_exports_dir": resolved_data_exports,
        "backgrounds_dir": resolved_backgrounds,
        "logos_dir": resolved_logos,
        "campaign_assets_dir": resolved_campaign_assets,
        "renderer_dir": resolved_renderer,
        "job_assets_root": job_assets_root,
        "output_allowed_roots": output_allowed_roots,
        "forbidden_roots": forbidden_roots,
    }


def _collect_strings_from_json_value(value: Any, out: list[str]) -> None:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            out.append(stripped)
        return
    if isinstance(value, dict):
        for nested in value.values():
            _collect_strings_from_json_value(nested, out)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _collect_strings_from_json_value(item, out)


def _extract_campaign_asset_refs(
    raw_json_values: Iterable[str | None],
    *,
    base_dir: Path,
    campaign_assets_dir: Path,
) -> set[Path]:
    refs: set[Path] = set()
    for raw in raw_json_values:
        if not raw or not isinstance(raw, str):
            continue
        strings: list[str] = []
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError:
            strings.append(raw)
        else:
            _collect_strings_from_json_value(decoded, strings)
        for text in strings:
            resolved = _resolve_optional_file_path(text, base_dir)
            if (
                resolved is not None
                and resolved != campaign_assets_dir
                and resolved.is_relative_to(campaign_assets_dir)
            ):
                refs.add(resolved)
    return refs


def _safe_remove_empty_dirs(
    start_dir: Path,
    stop_roots: Sequence[Path],
    forbidden_roots: Iterable[Path],
) -> None:
    current = start_dir.resolve()
    while True:
        matching_stop = next(
            (root for root in stop_roots if current != root and current.is_relative_to(root)),
            None,
        )
        if matching_stop is None:
            return
        if _is_forbidden_target(current, matched_root=matching_stop, forbidden_roots=forbidden_roots):
            return
        if not current.is_dir():
            current = current.parent
            continue
        try:
            if any(current.iterdir()):
                return
            current.rmdir()
        except OSError:
            return
        current = current.parent


def _safe_cleanup_job_assets(
    job_id: int,
    *,
    job_assets_root: Path,
    forbidden_roots: Iterable[Path],
) -> list[str]:
    removed: list[str] = []
    if not job_assets_root.is_dir():
        return removed
    if _is_forbidden_target(job_assets_root, forbidden_roots=forbidden_roots):
        return removed

    prefix_dir = f"job_{job_id}_"
    exact_dir = f"job_{job_id}"
    for entry in list(job_assets_root.iterdir()):
        name = entry.name
        if not (
            name == exact_dir
            or name.startswith(prefix_dir)
            or name.startswith(f"{exact_dir}.")
        ):
            continue
        resolved_entry = entry.resolve()
        if resolved_entry == job_assets_root or not resolved_entry.is_relative_to(job_assets_root):
            continue
        if _is_forbidden_target(
            resolved_entry,
            matched_root=job_assets_root,
            forbidden_roots=forbidden_roots,
        ):
            continue
        if resolved_entry.is_file():
            if safe_unlink(resolved_entry, [job_assets_root], forbidden_roots=forbidden_roots):
                removed.append(str(resolved_entry))
        elif resolved_entry.is_dir():
            files = sorted(
                (p for p in resolved_entry.rglob("*") if p.is_file()),
                key=lambda p: len(p.parts),
                reverse=True,
            )
            for file_path in files:
                if safe_unlink(file_path, [job_assets_root], forbidden_roots=forbidden_roots):
                    removed.append(str(file_path))
            dirs = sorted(
                (p for p in resolved_entry.rglob("*") if p.is_dir()),
                key=lambda p: len(p.parts),
                reverse=True,
            )
            for sub_dir in [*dirs, resolved_entry]:
                _safe_remove_empty_dirs(sub_dir, [job_assets_root], forbidden_roots)
    return removed


def _collect_job_output_refs(
    rows: Sequence[sqlite3.Row],
    *,
    base_dir: Path,
    export_roots: Sequence[Path],
) -> tuple[set[Path], set[Path]]:
    file_paths: set[Path] = set()
    dir_paths: set[Path] = set()
    for row in rows:
        for col in ("output_media_path", "output_caption_path", "output_metadata_path"):
            resolved = _resolve_optional_file_path(row[col], base_dir)
            if resolved is not None:
                file_paths.add(resolved)
        resolved_dir = _resolve_optional_file_path(row["output_dir"], base_dir)
        if resolved_dir is not None and any(
            resolved_dir != root and resolved_dir.is_relative_to(root)
            for root in export_roots
        ):
            dir_paths.add(resolved_dir)
    return file_paths, dir_paths


def _cleanup_job_output_files(
    *,
    deleted_job_ids: Sequence[int],
    candidate_files: set[Path],
    candidate_dirs: set[Path],
    surviving_files: set[Path],
    surviving_dirs: set[Path],
    paths: dict[str, Any],
) -> list[str]:
    export_roots = [paths["exports_dir"], paths["data_exports_dir"]]
    output_allowed_roots = paths["output_allowed_roots"]
    forbidden_roots = paths["forbidden_roots"]
    removed_files: list[str] = []

    expanded_files: set[Path] = set()
    for candidate in candidate_files:
        if any(candidate != root and candidate.is_relative_to(root) for root in export_roots):
            expanded_files.add(candidate)

    dirs_to_prune: set[Path] = set()
    for cand_dir in candidate_dirs:
        if not cand_dir.is_dir():
            continue
        if cand_dir in surviving_dirs:
            continue
        has_surviving_inside = any(
            surv == cand_dir or surv.is_relative_to(cand_dir)
            for surv in (*surviving_files, *surviving_dirs)
        )
        if has_surviving_inside:
            continue
        for entry in cand_dir.rglob("*"):
            if entry.is_file():
                expanded_files.add(entry.resolve())
        dirs_to_prune.add(cand_dir)

    seen_removed: set[Path] = set()
    for target in sorted(expanded_files):
        if target in surviving_files or target in seen_removed:
            continue
        if safe_unlink(target, output_allowed_roots, forbidden_roots=forbidden_roots):
            seen_removed.add(target)
            removed_files.append(str(target))
            dirs_to_prune.add(target.parent)

    for job_id in deleted_job_ids:
        removed_files.extend(
            _safe_cleanup_job_assets(
                job_id,
                job_assets_root=paths["job_assets_root"],
                forbidden_roots=forbidden_roots,
            )
        )

    for directory in sorted(dirs_to_prune, key=lambda p: len(p.parts), reverse=True):
        _safe_remove_empty_dirs(directory, export_roots, forbidden_roots)

    return removed_files


def _delete_job_rows_in_tx(db: sqlite3.Connection, job_ids: Sequence[int]) -> None:
    if not job_ids:
        return
    placeholders = ", ".join("?" for _ in job_ids)
    params = tuple(int(jid) for jid in job_ids)
    db.execute(
        f"DELETE FROM background_asset_usage WHERE job_id IN ({placeholders})",
        params,
    )
    db.execute(
        f"DELETE FROM job_status_history WHERE job_id IN ({placeholders})",
        params,
    )
    db.execute(
        f"DELETE FROM publication_records WHERE job_id IN ({placeholders})",
        params,
    )
    db.execute(
        f"DELETE FROM content_jobs WHERE id IN ({placeholders})",
        params,
    )


def _fetch_surviving_output_refs(
    db: sqlite3.Connection,
    *,
    base_dir: Path,
    export_roots: Sequence[Path],
) -> tuple[set[Path], set[Path]]:
    rows = db.execute(
        """
        SELECT output_media_path, output_caption_path, output_metadata_path, output_dir
        FROM content_jobs
        """
    ).fetchall()
    return _collect_job_output_refs(rows, base_dir=base_dir, export_roots=export_roots)


def delete_job(
    db: sqlite3.Connection,
    job_id: int,
    force: bool = False,
    *,
    base_dir: Path | None = None,
    exports_dir: Path | None = None,
    data_exports_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    logos_dir: Path | None = None,
    campaign_assets_dir: Path | None = None,
    renderer_dir: Path | None = None,
) -> dict[str, Any]:
    """Tek bir içerik işini (`PAYLASILDI` dahil) ve işe özel çıktı dosyalarını siler."""
    paths = _resolve_paths(
        base_dir=base_dir,
        exports_dir=exports_dir,
        data_exports_dir=data_exports_dir,
        backgrounds_dir=backgrounds_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        renderer_dir=renderer_dir,
    )
    row = db.execute(
        """
        SELECT id, batch_id, branch_id, status,
               output_media_path, output_caption_path, output_metadata_path, output_dir
        FROM content_jobs
        WHERE id = ?
        """,
        (job_id,),
    ).fetchone()
    if row is None:
        raise NotFoundDeletionError(f"İçerik işi bulunamadı (job_id={job_id}).")

    was_queued = str(row["status"]) == JobStatus.RENDER_KUYRUKTA.value
    if was_queued and not force:
        raise ConflictDeletionError(
            "Aktif render sürüyor; zorla silmek için onaylayın.",
            extra={"requires_force": True, "job_id": int(job_id)},
        )

    export_roots = [paths["exports_dir"], paths["data_exports_dir"]]
    candidate_files, candidate_dirs = _collect_job_output_refs(
        [row],
        base_dir=paths["base_dir"],
        export_roots=export_roots,
    )

    with db:
        _delete_job_rows_in_tx(db, [int(job_id)])
        surviving_files, surviving_dirs = _fetch_surviving_output_refs(
            db,
            base_dir=paths["base_dir"],
            export_roots=export_roots,
        )

    removed_files = _cleanup_job_output_files(
        deleted_job_ids=[int(job_id)],
        candidate_files=candidate_files,
        candidate_dirs=candidate_dirs,
        surviving_files=surviving_files,
        surviving_dirs=surviving_dirs,
        paths=paths,
    )
    return {
        "ok": True,
        "deleted_id": int(job_id),
        "batch_id": int(row["batch_id"]),
        "branch_id": int(row["branch_id"]),
        "removed_files_count": len(removed_files),
        "removed_files": removed_files,
        "forced": bool(force and was_queued),
    }


def delete_jobs_bulk(
    db: sqlite3.Connection,
    job_ids: list[int],
    force: bool = False,
    *,
    base_dir: Path | None = None,
    exports_dir: Path | None = None,
    data_exports_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    logos_dir: Path | None = None,
    campaign_assets_dir: Path | None = None,
    renderer_dir: Path | None = None,
) -> dict[str, Any]:
    """Seçilen işleri tek transaction'da siler; aktif render işlerini zorlama yoksa atlar."""
    paths = _resolve_paths(
        base_dir=base_dir,
        exports_dir=exports_dir,
        data_exports_dir=data_exports_dir,
        backgrounds_dir=backgrounds_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        renderer_dir=renderer_dir,
    )
    unique_ids: list[int] = []
    seen: set[int] = set()
    for raw_id in job_ids:
        jid = int(raw_id)
        if jid not in seen:
            seen.add(jid)
            unique_ids.append(jid)

    if not unique_ids:
        return {
            "ok": True,
            "deleted_ids": [],
            "skipped_ids": [],
            "skipped_reasons": {},
            "removed_files_count": 0,
        }

    placeholders = ", ".join("?" for _ in unique_ids)
    rows = db.execute(
        f"""
        SELECT id, batch_id, branch_id, status,
               output_media_path, output_caption_path, output_metadata_path, output_dir
        FROM content_jobs
        WHERE id IN ({placeholders})
        """,
        tuple(unique_ids),
    ).fetchall()
    rows_by_id = {int(r["id"]): r for r in rows}

    deleted_ids: list[int] = []
    skipped_ids: list[int] = []
    skipped_reasons: dict[str, str] = {}
    rows_to_delete: list[sqlite3.Row] = []

    for jid in unique_ids:
        row = rows_by_id.get(jid)
        if row is None:
            skipped_ids.append(jid)
            skipped_reasons[str(jid)] = "İş bulunamadı."
            continue
        if str(row["status"]) == JobStatus.RENDER_KUYRUKTA.value and not force:
            skipped_ids.append(jid)
            skipped_reasons[str(jid)] = "Aktif render sürüyor; zorla silme gerekli."
            continue
        deleted_ids.append(jid)
        rows_to_delete.append(row)

    if not deleted_ids:
        return {
            "ok": True,
            "deleted_ids": [],
            "skipped_ids": skipped_ids,
            "skipped_reasons": skipped_reasons,
            "removed_files_count": 0,
        }

    export_roots = [paths["exports_dir"], paths["data_exports_dir"]]
    candidate_files, candidate_dirs = _collect_job_output_refs(
        rows_to_delete,
        base_dir=paths["base_dir"],
        export_roots=export_roots,
    )

    with db:
        _delete_job_rows_in_tx(db, deleted_ids)
        surviving_files, surviving_dirs = _fetch_surviving_output_refs(
            db,
            base_dir=paths["base_dir"],
            export_roots=export_roots,
        )

    removed_files = _cleanup_job_output_files(
        deleted_job_ids=deleted_ids,
        candidate_files=candidate_files,
        candidate_dirs=candidate_dirs,
        surviving_files=surviving_files,
        surviving_dirs=surviving_dirs,
        paths=paths,
    )
    return {
        "ok": True,
        "deleted_ids": deleted_ids,
        "skipped_ids": skipped_ids,
        "skipped_reasons": skipped_reasons,
        "removed_files_count": len(removed_files),
    }


def delete_batch(
    db: sqlite3.Connection,
    batch_id: int,
    force: bool = False,
    *,
    base_dir: Path | None = None,
    exports_dir: Path | None = None,
    data_exports_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    logos_dir: Path | None = None,
    campaign_assets_dir: Path | None = None,
    renderer_dir: Path | None = None,
) -> dict[str, Any]:
    """Kampanya partisini, bağlı tüm işleri, çıktıları ve sahipsiz ham yüklemeleri siler."""
    paths = _resolve_paths(
        base_dir=base_dir,
        exports_dir=exports_dir,
        data_exports_dir=data_exports_dir,
        backgrounds_dir=backgrounds_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        renderer_dir=renderer_dir,
    )
    batch_row = db.execute(
        "SELECT id, shared_params FROM campaign_batches WHERE id = ?",
        (batch_id,),
    ).fetchone()
    if batch_row is None:
        raise NotFoundDeletionError(f"Kampanya partisi bulunamadı (batch_id={batch_id}).")

    job_rows = db.execute(
        """
        SELECT id, status, generated_props_json, background_image_path,
               output_media_path, output_caption_path, output_metadata_path, output_dir
        FROM content_jobs
        WHERE batch_id = ?
        """,
        (batch_id,),
    ).fetchall()

    queued_count = sum(
        1 for r in job_rows if str(r["status"]) == JobStatus.RENDER_KUYRUKTA.value
    )
    if queued_count > 0 and not force:
        raise ConflictDeletionError(
            "Bu partide aktif render sürüyor; zorla silmek için onaylayın.",
            extra={
                "requires_force": True,
                "batch_id": int(batch_id),
                "queued_jobs_count": queued_count,
            },
        )

    deleted_job_ids = [int(r["id"]) for r in job_rows]
    export_roots = [paths["exports_dir"], paths["data_exports_dir"]]
    candidate_files, candidate_dirs = _collect_job_output_refs(
        job_rows,
        base_dir=paths["base_dir"],
        export_roots=export_roots,
    )

    campaign_asset_candidates = _extract_campaign_asset_refs(
        [
            batch_row["shared_params"],
            *(r["generated_props_json"] for r in job_rows),
            *(r["background_image_path"] for r in job_rows),
        ],
        base_dir=paths["base_dir"],
        campaign_assets_dir=paths["campaign_assets_dir"],
    )

    with db:
        _delete_job_rows_in_tx(db, deleted_job_ids)
        db.execute("DELETE FROM campaign_batches WHERE id = ?", (batch_id,))
        surviving_files, surviving_dirs = _fetch_surviving_output_refs(
            db,
            base_dir=paths["base_dir"],
            export_roots=export_roots,
        )
        surviving_batch_params = [
            r["shared_params"]
            for r in db.execute("SELECT shared_params FROM campaign_batches").fetchall()
        ]
        surviving_job_props = db.execute(
            "SELECT generated_props_json, background_image_path FROM content_jobs"
        ).fetchall()
        surviving_campaign_assets = _extract_campaign_asset_refs(
            [
                *surviving_batch_params,
                *(r["generated_props_json"] for r in surviving_job_props),
                *(r["background_image_path"] for r in surviving_job_props),
            ],
            base_dir=paths["base_dir"],
            campaign_assets_dir=paths["campaign_assets_dir"],
        )

    removed_files = _cleanup_job_output_files(
        deleted_job_ids=deleted_job_ids,
        candidate_files=candidate_files,
        candidate_dirs=candidate_dirs,
        surviving_files=surviving_files,
        surviving_dirs=surviving_dirs,
        paths=paths,
    )

    removed_campaign_assets: list[str] = []
    for asset_path in sorted(campaign_asset_candidates):
        if asset_path in surviving_campaign_assets:
            continue
        if safe_unlink(
            asset_path,
            [paths["campaign_assets_dir"]],
            forbidden_roots=paths["forbidden_roots"],
        ):
            removed_campaign_assets.append(str(asset_path))

    return {
        "ok": True,
        "deleted_batch_id": int(batch_id),
        "deleted_job_ids": deleted_job_ids,
        "deleted_jobs_count": len(deleted_job_ids),
        "removed_files_count": len(removed_files) + len(removed_campaign_assets),
        "removed_campaign_assets_count": len(removed_campaign_assets),
        "forced": bool(force and queued_count > 0),
    }


def delete_branch(
    db: sqlite3.Connection,
    branch_id: int,
    cascade: bool = False,
    *,
    base_dir: Path | None = None,
    exports_dir: Path | None = None,
    data_exports_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    logos_dir: Path | None = None,
    campaign_assets_dir: Path | None = None,
    renderer_dir: Path | None = None,
) -> dict[str, Any]:
    """Şubeyi siler; bağlı iş varsa `cascade=False` iken `409` + `linked_jobs_count` döner."""
    paths = _resolve_paths(
        base_dir=base_dir,
        exports_dir=exports_dir,
        data_exports_dir=data_exports_dir,
        backgrounds_dir=backgrounds_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        renderer_dir=renderer_dir,
    )
    branch_row = db.execute(
        "SELECT id, display_name, logo_path, logo_dark_path FROM branch_accounts WHERE id = ?",
        (branch_id,),
    ).fetchone()
    if branch_row is None:
        raise NotFoundDeletionError(f"Şube bulunamadı (branch_id={branch_id}).")

    job_rows = db.execute(
        """
        SELECT id, batch_id, status,
               output_media_path, output_caption_path, output_metadata_path, output_dir
        FROM content_jobs
        WHERE branch_id = ?
        """,
        (branch_id,),
    ).fetchall()

    linked_jobs_count = len(job_rows)
    linked_batches_count = len({int(r["batch_id"]) for r in job_rows})
    if linked_jobs_count > 0 and not cascade:
        raise ConflictDeletionError(
            f"Bu şubeye bağlı {linked_jobs_count} iş bulunuyor. Şubeyi ve bağlı tüm işleri birlikte silmek istiyor musunuz?",
            extra={
                "linked_jobs_count": linked_jobs_count,
                "linked_batches_count": linked_batches_count,
            },
        )

    deleted_job_ids = [int(r["id"]) for r in job_rows]
    export_roots = [paths["exports_dir"], paths["data_exports_dir"]]
    candidate_files, candidate_dirs = _collect_job_output_refs(
        job_rows,
        base_dir=paths["base_dir"],
        export_roots=export_roots,
    )

    candidate_logos: set[Path] = set()
    for col in ("logo_path", "logo_dark_path"):
        resolved_logo = _resolve_optional_file_path(branch_row[col], paths["base_dir"])
        if (
            resolved_logo is not None
            and resolved_logo != paths["logos_dir"]
            and resolved_logo.is_relative_to(paths["logos_dir"])
        ):
            candidate_logos.add(resolved_logo)

    with db:
        _delete_job_rows_in_tx(db, deleted_job_ids)
        db.execute("DELETE FROM branch_accounts WHERE id = ?", (branch_id,))
        surviving_files, surviving_dirs = _fetch_surviving_output_refs(
            db,
            base_dir=paths["base_dir"],
            export_roots=export_roots,
        )
        surviving_logos: set[Path] = set()
        for other_row in db.execute(
            "SELECT logo_path, logo_dark_path FROM branch_accounts"
        ).fetchall():
            for col in ("logo_path", "logo_dark_path"):
                resolved_other = _resolve_optional_file_path(other_row[col], paths["base_dir"])
                if resolved_other is not None:
                    surviving_logos.add(resolved_other)

    removed_files = _cleanup_job_output_files(
        deleted_job_ids=deleted_job_ids,
        candidate_files=candidate_files,
        candidate_dirs=candidate_dirs,
        surviving_files=surviving_files,
        surviving_dirs=surviving_dirs,
        paths=paths,
    )

    removed_logos: list[str] = []
    for logo_file in sorted(candidate_logos):
        if logo_file in surviving_logos:
            continue
        if safe_unlink(
            logo_file,
            [paths["logos_dir"]],
            forbidden_roots=paths["forbidden_roots"],
        ):
            removed_logos.append(str(logo_file))

    return {
        "ok": True,
        "deleted_branch_id": int(branch_id),
        "deleted_job_ids": deleted_job_ids,
        "deleted_jobs_count": len(deleted_job_ids),
        "removed_files_count": len(removed_files) + len(removed_logos),
        "removed_logos_count": len(removed_logos),
    }


def delete_background_asset(
    relative_path: str,
    *,
    backgrounds_dir: Path | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Yalnızca `data/assets/backgrounds/` içindeki tekil havuz görselini siler."""
    if not relative_path or not isinstance(relative_path, str):
        raise BadRequestDeletionError("Silinecek görsel yolu (path) zorunludur.")

    raw = relative_path.strip()
    if not raw or "\x00" in raw:
        raise BadRequestDeletionError("Geçersiz dosya yolu.")

    normalized = raw.replace("\\", "/")
    if (
        normalized.startswith("/")
        or ":" in normalized
        or Path(normalized).is_absolute()
    ):
        raise BadRequestDeletionError("Mutlak veya yetkisiz dosya yolu reddedildi.")

    parts = [part for part in normalized.split("/") if part != ""]
    if not parts:
        raise BadRequestDeletionError("Geçersiz dosya yolu.")

    for part in parts:
        if part in (".", "..") or part.lower() in _FORBIDDEN_DIR_NAMES or part.lower() in _FORBIDDEN_FILE_NAMES:
            raise BadRequestDeletionError("Güvenlik nedeniyle geçersiz dosya yolu reddedildi.")

    # İsteğe bağlı "data/assets/backgrounds/" önekini soy
    lower_parts = tuple(p.lower() for p in parts)
    if len(parts) > 3 and lower_parts[:3] == ("data", "assets", "backgrounds"):
        parts = parts[3:]
    elif "agency_archive" in lower_parts or "_backups" in lower_parts:
        raise BadRequestDeletionError("Korumalı arşiv/yedek dizinindeki dosyalar silinemez.")

    paths = _resolve_paths(base_dir=base_dir, backgrounds_dir=backgrounds_dir)
    bg_root: Path = paths["backgrounds_dir"]
    forbidden_roots = paths["forbidden_roots"]

    try:
        target = bg_root.joinpath(*parts).resolve()
    except (OSError, ValueError) as exc:
        raise BadRequestDeletionError("Geçersiz dosya yolu.") from exc

    if target == bg_root or not target.is_relative_to(bg_root):
        raise BadRequestDeletionError("Havuz dizini dışındaki dosyalar silinemez.")

    if _is_forbidden_target(
        target,
        matched_root=bg_root,
        forbidden_roots=forbidden_roots,
    ):
        raise BadRequestDeletionError("Korumalı dizindeki dosyalar silinemez.")

    if target.is_dir():
        raise BadRequestDeletionError("Klasör silinemez; yalnızca tekil görsel dosyası seçin.")

    if target.suffix.lower() not in VALID_BACKGROUND_EXTENSIONS:
        raise BadRequestDeletionError(
            "Yalnızca geçerli havuz görsel dosyaları (.jpg, .jpeg, .png, .webp) silinebilir."
        )

    if not target.exists():
        raise NotFoundDeletionError("Silinecek arka plan görseli bulunamadı.")

    if not safe_unlink(target, [bg_root], forbidden_roots=forbidden_roots):
        raise BadRequestDeletionError("Güvenlik nedeniyle dosya silinemedi.")

    rel_deleted = target.relative_to(bg_root).as_posix()
    concept_code = target.parent.name if target.parent != bg_root else None
    return {
        "ok": True,
        "deleted": rel_deleted,
        "filename": target.name,
        "concept_code": concept_code,
    }


def _load_template_linked_records(
    db: sqlite3.Connection,
    concept_codes: Sequence[str],
) -> tuple[dict[str, list[sqlite3.Row]], dict[str, list[sqlite3.Row]]]:
    """Verilen şablon kodlarına bağlı campaign_batches ve content_jobs satırlarını gruplar."""
    batches_by_code: dict[str, list[sqlite3.Row]] = {code: [] for code in concept_codes}
    jobs_by_code: dict[str, list[sqlite3.Row]] = {code: [] for code in concept_codes}
    if not concept_codes:
        return batches_by_code, jobs_by_code

    placeholders = ", ".join("?" for _ in concept_codes)
    batch_rows = db.execute(
        f"""
        SELECT id, concept_code, shared_params
        FROM campaign_batches
        WHERE concept_code IN ({placeholders})
        """,
        tuple(concept_codes),
    ).fetchall()

    batch_to_code: dict[int, str] = {}
    batch_ids: list[int] = []
    for row in batch_rows:
        code = str(row["concept_code"])
        bid = int(row["id"])
        batches_by_code.setdefault(code, []).append(row)
        batch_to_code[bid] = code
        batch_ids.append(bid)

    if batch_ids:
        job_placeholders = ", ".join("?" for _ in batch_ids)
        job_rows = db.execute(
            f"""
            SELECT id, batch_id, status, generated_props_json, background_image_path,
                   output_media_path, output_caption_path, output_metadata_path, output_dir
            FROM content_jobs
            WHERE batch_id IN ({job_placeholders})
            """,
            tuple(batch_ids),
        ).fetchall()
        for jrow in job_rows:
            code = batch_to_code.get(int(jrow["batch_id"]))
            if code is not None:
                jobs_by_code.setdefault(code, []).append(jrow)

    return batches_by_code, jobs_by_code


def _soft_delete_templates_and_cleanup(
    db: sqlite3.Connection,
    *,
    target_codes: Sequence[str],
    batch_rows: Sequence[sqlite3.Row],
    job_rows: Sequence[sqlite3.Row],
    paths: dict[str, Any],
    now_iso: str,
) -> tuple[list[int], list[int], list[str], list[str]]:
    """Tek transaction'da bağlı parti/işleri siler, şablonları soft-delete eder ve çıktıları temizler."""
    deleted_batch_ids = [int(r["id"]) for r in batch_rows]
    deleted_job_ids = [int(r["id"]) for r in job_rows]
    export_roots = [paths["exports_dir"], paths["data_exports_dir"]]

    candidate_files, candidate_dirs = _collect_job_output_refs(
        job_rows,
        base_dir=paths["base_dir"],
        export_roots=export_roots,
    )
    campaign_asset_candidates = _extract_campaign_asset_refs(
        [
            *(r["shared_params"] for r in batch_rows),
            *(r["generated_props_json"] for r in job_rows),
            *(r["background_image_path"] for r in job_rows),
        ],
        base_dir=paths["base_dir"],
        campaign_assets_dir=paths["campaign_assets_dir"],
    )

    with db:
        if deleted_job_ids:
            _delete_job_rows_in_tx(db, deleted_job_ids)
        if deleted_batch_ids:
            b_placeholders = ", ".join("?" for _ in deleted_batch_ids)
            db.execute(
                f"DELETE FROM campaign_batches WHERE id IN ({b_placeholders})",
                tuple(deleted_batch_ids),
            )
        if target_codes:
            c_placeholders = ", ".join("?" for _ in target_codes)
            db.execute(
                f"""
                UPDATE concept_templates
                SET is_deleted = 1,
                    is_active = 0,
                    deleted_at = COALESCE(deleted_at, ?),
                    updated_at = ?
                WHERE code IN ({c_placeholders})
                """,
                (now_iso, now_iso, *target_codes),
            )
        surviving_files, surviving_dirs = _fetch_surviving_output_refs(
            db,
            base_dir=paths["base_dir"],
            export_roots=export_roots,
        )
        surviving_batch_params = [
            r["shared_params"]
            for r in db.execute("SELECT shared_params FROM campaign_batches").fetchall()
        ]
        surviving_job_props = db.execute(
            "SELECT generated_props_json, background_image_path FROM content_jobs"
        ).fetchall()
        surviving_campaign_assets = _extract_campaign_asset_refs(
            [
                *surviving_batch_params,
                *(r["generated_props_json"] for r in surviving_job_props),
                *(r["background_image_path"] for r in surviving_job_props),
            ],
            base_dir=paths["base_dir"],
            campaign_assets_dir=paths["campaign_assets_dir"],
        )

    removed_files = _cleanup_job_output_files(
        deleted_job_ids=deleted_job_ids,
        candidate_files=candidate_files,
        candidate_dirs=candidate_dirs,
        surviving_files=surviving_files,
        surviving_dirs=surviving_dirs,
        paths=paths,
    )
    removed_campaign_assets: list[str] = []
    for asset_path in sorted(campaign_asset_candidates):
        if asset_path in surviving_campaign_assets:
            continue
        if safe_unlink(
            asset_path,
            [paths["campaign_assets_dir"]],
            forbidden_roots=paths["forbidden_roots"],
        ):
            removed_campaign_assets.append(str(asset_path))

    return deleted_batch_ids, deleted_job_ids, removed_files, removed_campaign_assets


def delete_template(
    db: sqlite3.Connection,
    concept_code: str,
    cascade: bool = False,
    force: bool = False,
    *,
    base_dir: Path | None = None,
    exports_dir: Path | None = None,
    data_exports_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    logos_dir: Path | None = None,
    campaign_assets_dir: Path | None = None,
    renderer_dir: Path | None = None,
) -> dict[str, Any]:
    """Şablonu disk manifestine dokunmadan soft-delete eder (`is_deleted=1, is_active=0`).

    Bağlı parti veya iş varsa `cascade=False` iken `409` + `linked_batches_count`,
    `linked_jobs_count` döner; `cascade=True` (veya bağlı kayıt yoksa) bağlı kayıt
    ve çıktıları temizleyip şablonu silindi olarak işaretler.
    """
    clean_code = str(concept_code or "").strip()
    if not clean_code:
        raise NotFoundDeletionError("Şablon kodu (concept_code) zorunludur.")

    row = db.execute(
        "SELECT code, name, is_deleted, deleted_at FROM concept_templates WHERE code = ?",
        (clean_code,),
    ).fetchone()
    if row is None:
        raise NotFoundDeletionError(f"Şablon bulunamadı (concept_code={clean_code}).")

    batches_by_code, jobs_by_code = _load_template_linked_records(db, [clean_code])
    batch_rows = batches_by_code[clean_code]
    job_rows = jobs_by_code[clean_code]
    linked_batches_count = len(batch_rows)
    linked_jobs_count = len(job_rows)
    queued_jobs_count = sum(
        1 for r in job_rows if str(r["status"]) == JobStatus.RENDER_KUYRUKTA.value
    )

    if (linked_batches_count > 0 or linked_jobs_count > 0) and not cascade:
        raise ConflictDeletionError(
            f"Bu şablona bağlı {linked_batches_count} parti ve {linked_jobs_count} iş bulunuyor. "
            "Şablonu ve bağlı kayıtları birlikte silmek istiyor musunuz?",
            extra={
                "concept_code": clean_code,
                "linked_batches_count": linked_batches_count,
                "linked_jobs_count": linked_jobs_count,
                "queued_jobs_count": queued_jobs_count,
            },
        )

    paths = _resolve_paths(
        base_dir=base_dir,
        exports_dir=exports_dir,
        data_exports_dir=data_exports_dir,
        backgrounds_dir=backgrounds_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        renderer_dir=renderer_dir,
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    effective_deleted_at = (
        str(row["deleted_at"])
        if bool(row["is_deleted"]) and row["deleted_at"]
        else now_iso
    )
    (
        deleted_batch_ids,
        deleted_job_ids,
        removed_files,
        removed_campaign_assets,
    ) = _soft_delete_templates_and_cleanup(
        db,
        target_codes=[clean_code],
        batch_rows=batch_rows,
        job_rows=job_rows,
        paths=paths,
        now_iso=effective_deleted_at,
    )
    return {
        "ok": True,
        "deleted_code": clean_code,
        "is_deleted": True,
        "deleted_at": effective_deleted_at,
        "deleted_batch_ids": deleted_batch_ids,
        "deleted_batches_count": len(deleted_batch_ids),
        "deleted_job_ids": deleted_job_ids,
        "deleted_jobs_count": len(deleted_job_ids),
        "removed_files_count": len(removed_files) + len(removed_campaign_assets),
        "removed_campaign_assets_count": len(removed_campaign_assets),
        "forced": bool(force and queued_jobs_count > 0),
    }


def bulk_delete_templates(
    db: sqlite3.Connection,
    concept_codes: list[str],
    cascade: bool = False,
    force: bool = False,
    *,
    base_dir: Path | None = None,
    exports_dir: Path | None = None,
    data_exports_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    logos_dir: Path | None = None,
    campaign_assets_dir: Path | None = None,
    renderer_dir: Path | None = None,
) -> dict[str, Any]:
    """Verilen şablonları tek işlemde soft-delete eder; `cascade=True` ise bağlı kayıtları da temizler."""
    unique_codes: list[str] = []
    seen: set[str] = set()
    for raw_code in concept_codes:
        cleaned = str(raw_code or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            unique_codes.append(cleaned)

    if not unique_codes:
        return {
            "ok": True,
            "deleted_codes": [],
            "skipped_codes": [],
            "skipped_reasons": {},
            "linked_summary": {
                "total_batches": 0,
                "total_jobs": 0,
                "deleted_batches": 0,
                "deleted_jobs": 0,
                "by_code": {},
            },
            "deleted_batches_count": 0,
            "deleted_jobs_count": 0,
            "removed_files_count": 0,
            "removed_campaign_assets_count": 0,
            "forced": False,
        }

    placeholders = ", ".join("?" for _ in unique_codes)
    existing_rows = db.execute(
        f"SELECT code, name, is_deleted FROM concept_templates WHERE code IN ({placeholders})",
        tuple(unique_codes),
    ).fetchall()
    rows_by_code = {str(r["code"]): r for r in existing_rows}
    batches_by_code, jobs_by_code = _load_template_linked_records(
        db, list(rows_by_code.keys())
    )

    deleted_codes: list[str] = []
    skipped_codes: list[str] = []
    skipped_reasons: dict[str, str] = {}
    linked_by_code: dict[str, dict[str, int]] = {}
    total_skipped_batches = 0
    total_skipped_jobs = 0
    queued_jobs_deleted = 0
    batches_to_delete: list[sqlite3.Row] = []
    jobs_to_delete: list[sqlite3.Row] = []

    for code in unique_codes:
        row = rows_by_code.get(code)
        if row is None:
            skipped_codes.append(code)
            skipped_reasons[code] = "Şablon bulunamadı."
            continue

        b_rows = batches_by_code.get(code, [])
        j_rows = jobs_by_code.get(code, [])
        linked_batches = len(b_rows)
        linked_jobs = len(j_rows)

        if bool(row["is_deleted"]) and (not cascade or (linked_batches == 0 and linked_jobs == 0)):
            skipped_codes.append(code)
            skipped_reasons[code] = "Şablon zaten silinmiş."
            continue

        if (linked_batches > 0 or linked_jobs > 0) and not cascade:
            skipped_codes.append(code)
            skipped_reasons[code] = (
                f"{linked_batches} parti ve {linked_jobs} bağlı iş bulunuyor."
            )
            linked_by_code[code] = {
                "linked_batches_count": linked_batches,
                "linked_jobs_count": linked_jobs,
            }
            total_skipped_batches += linked_batches
            total_skipped_jobs += linked_jobs
            continue

        deleted_codes.append(code)
        batches_to_delete.extend(b_rows)
        jobs_to_delete.extend(j_rows)
        queued_jobs_deleted += sum(
            1 for jr in j_rows if str(jr["status"]) == JobStatus.RENDER_KUYRUKTA.value
        )

    if not deleted_codes:
        return {
            "ok": True,
            "deleted_codes": [],
            "skipped_codes": skipped_codes,
            "skipped_reasons": skipped_reasons,
            "linked_summary": {
                "total_batches": total_skipped_batches,
                "total_jobs": total_skipped_jobs,
                "deleted_batches": 0,
                "deleted_jobs": 0,
                "by_code": linked_by_code,
            },
            "deleted_batches_count": 0,
            "deleted_jobs_count": 0,
            "removed_files_count": 0,
            "removed_campaign_assets_count": 0,
            "forced": False,
        }

    paths = _resolve_paths(
        base_dir=base_dir,
        exports_dir=exports_dir,
        data_exports_dir=data_exports_dir,
        backgrounds_dir=backgrounds_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        renderer_dir=renderer_dir,
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    (
        deleted_batch_ids,
        deleted_job_ids,
        removed_files,
        removed_campaign_assets,
    ) = _soft_delete_templates_and_cleanup(
        db,
        target_codes=deleted_codes,
        batch_rows=batches_to_delete,
        job_rows=jobs_to_delete,
        paths=paths,
        now_iso=now_iso,
    )

    return {
        "ok": True,
        "deleted_codes": deleted_codes,
        "skipped_codes": skipped_codes,
        "skipped_reasons": skipped_reasons,
        "linked_summary": {
            "total_batches": total_skipped_batches,
            "total_jobs": total_skipped_jobs,
            "deleted_batches": len(deleted_batch_ids),
            "deleted_jobs": len(deleted_job_ids),
            "by_code": linked_by_code,
        },
        "deleted_batches_count": len(deleted_batch_ids),
        "deleted_jobs_count": len(deleted_job_ids),
        "removed_files_count": len(removed_files) + len(removed_campaign_assets),
        "removed_campaign_assets_count": len(removed_campaign_assets),
        "forced": bool(force and queued_jobs_deleted > 0),
    }


def restore_template(
    db: sqlite3.Connection,
    concept_code: str,
) -> dict[str, Any]:
    """Soft-delete edilmiş şablonu geri yükler (`is_deleted=0, deleted_at=NULL`)."""
    clean_code = str(concept_code or "").strip()
    if not clean_code:
        raise NotFoundDeletionError("Şablon kodu (concept_code) zorunludur.")

    row = db.execute(
        "SELECT code, is_deleted FROM concept_templates WHERE code = ?",
        (clean_code,),
    ).fetchone()
    if row is None:
        raise NotFoundDeletionError(f"Şablon bulunamadı (concept_code={clean_code}).")

    now_iso = datetime.now(timezone.utc).isoformat()
    with db:
        db.execute(
            """
            UPDATE concept_templates
            SET is_deleted = 0,
                deleted_at = NULL,
                updated_at = ?
            WHERE code = ?
            """,
            (now_iso, clean_code),
        )
    return {
        "ok": True,
        "restored_code": clean_code,
        "is_deleted": False,
        "deleted_at": None,
    }
