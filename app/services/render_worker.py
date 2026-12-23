"""Tek tüketici arka plan render kuyruğu, MockRenderer ve RemotionRenderer köprüsü."""

from __future__ import annotations

import copy
import json
import os
import queue
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from app.config import (
    AI_DRAFTS_DIR,
    BASE_DIR,
    BACKGROUNDS_DIR,
    DATA_DIR,
    EXPORTS_DIR,
    RENDERER_DIR,
    STYLE_REFERENCES_DIR,
    TEMPLATES_DIR,
    Settings,
    get_settings,
)
from app.db.database import get_connection, record_status_transition
from app.db.models import (
    BranchAccount,
    CampaignBatch,
    ConceptTemplateRecord,
    ContentJob,
    JobStatus,
    LayoutOverrides,
    MediaType,
    can_transition,
    get_output_profile,
    parse_layout_overrides,
)
import logging

from app.services.background_pool import (
    _MANUAL_BACKGROUND_KEYS,
    _extract_explicit_design_variant,
    assign_background_for_job,
    is_background_compatible_with_variant,
    pick_next_background,
    sync_layout_overrides_with_background,
)
from app.services.media_probe import (
    MediaProbeError,
    compute_reel_duration_frames,
    find_ffprobe_bin,
    probe_video_metadata,
)
from app.services import google_ai_service, style_reference_service, vision_layout_service
from app.services.visual_qa_service import (
    build_reused_vision_report,
    check_job_media,
    find_cached_batch_vision_report,
    persist_report,
    run_vision_check,
)
from app.services.branch_service import get_branch
from app.services.publisher import LocalPanelPublisher, build_job_export_dir
from app.services.template_registry import (
    get_template,
    parse_template_manifest,
    validate_job_text_fit,
)
from app.services.variation_agent import build_brand_props


logger = logging.getLogger(__name__)

_BATCH_BG_LOCKS_GUARD = threading.Lock()
_BATCH_BG_LOCKS: dict[int, threading.Lock] = {}


def _get_batch_bg_lock(batch_id: int) -> threading.Lock:
    """Aynı parti için paralel worker kaynaklı mükerrer AI görsel üretimini önler."""
    with _BATCH_BG_LOCKS_GUARD:
        lock = _BATCH_BG_LOCKS.get(batch_id)
        if lock is None:
            lock = threading.Lock()
            _BATCH_BG_LOCKS[batch_id] = lock
        return lock


def _find_shared_batch_background(
    conn: sqlite3.Connection,
    *,
    batch_id: int,
    exclude_job_id: int,
    base_dir: Path,
) -> tuple[str, dict[str, Any] | None] | None:
    """logo_only partisinde kardeş işlerden geçerli ana arka planı (ve varsa freeLayout'u) bulur."""
    rows = conn.execute(
        """
        SELECT id, background_image_path, layout_overrides_json
        FROM content_jobs
        WHERE batch_id = ? AND id != ?
          AND background_image_path IS NOT NULL
          AND TRIM(background_image_path) != ''
        ORDER BY id ASC
        """,
        (batch_id, exclude_job_id),
    ).fetchall()
    for row in rows:
        candidate = str(row["background_image_path"] or "").strip()
        if candidate and _is_valid_background_ref(candidate, base_dir=base_dir):
            free_layout: dict[str, Any] | None = None
            raw_ov = row["layout_overrides_json"]
            if isinstance(raw_ov, str) and raw_ov.strip():
                try:
                    loaded_ov = json.loads(raw_ov)
                    if isinstance(loaded_ov, dict) and isinstance(
                        loaded_ov.get("freeLayout"), dict
                    ):
                        free_layout = loaded_ov["freeLayout"]
                except json.JSONDecodeError:
                    free_layout = None
            return candidate, free_layout
    return None


def _merge_shared_free_layout(
    existing_overrides_json: str | None,
    *,
    free_layout: dict[str, Any] | None,
    agency_mode: str,
    art_preset: str | None = None,
    footer_style: str | None = None,
) -> str:
    if not isinstance(free_layout, dict):
        return existing_overrides_json or "{}"
    ov_obj: dict[str, Any] = {}
    if isinstance(existing_overrides_json, str) and existing_overrides_json.strip():
        try:
            loaded = json.loads(existing_overrides_json)
            if isinstance(loaded, dict):
                ov_obj = dict(loaded)
        except json.JSONDecodeError:
            ov_obj = {}
    ov_obj["version"] = 1
    ov_obj.setdefault("agencyMode", agency_mode)
    if art_preset:
        ov_obj.setdefault("artPreset", art_preset)
    if footer_style:
        ov_obj.setdefault("footerStyle", footer_style)
    ov_obj["freeLayout"] = free_layout
    try:
        validated = parse_layout_overrides(ov_obj)
        return json.dumps(
            validated.model_dump(mode="json", exclude_none=True)
            if validated is not None
            else ov_obj,
            ensure_ascii=False,
        )
    except (ValueError, ValidationError):
        return json.dumps(ov_obj, ensure_ascii=False)


def _share_background_with_batch_siblings(
    conn: sqlite3.Connection,
    *,
    batch_id: int,
    source_job_id: int,
    background_path: str,
    free_layout: dict[str, Any] | None = None,
    agency_mode: str = "vision_layout",
    art_preset: str | None = None,
    footer_style: str | None = None,
    overwrite_existing: bool = False,
    base_dir: Path,
) -> int:
    """Üretilen/seçilen ana arka planı logo_only partisindeki kardeş işlere paylaşır."""
    rows = conn.execute(
        """
        SELECT id, status, background_image_path, layout_overrides_json, generated_props_json
        FROM content_jobs
        WHERE batch_id = ? AND id != ?
        ORDER BY id ASC
        """,
        (batch_id, source_job_id),
    ).fetchall()
    now_iso = datetime.now(timezone.utc).isoformat()
    updated_count = 0
    with conn:
        for row in rows:
            status_val = str(row["status"] or "")
            if status_val == JobStatus.PAYLASILDI.value:
                continue
            existing_bg = str(row["background_image_path"] or "").strip()
            has_valid_existing = bool(
                existing_bg and _is_valid_background_ref(existing_bg, base_dir=base_dir)
            )
            if has_valid_existing and not overwrite_existing:
                continue
            try:
                sib_props = json.loads(row["generated_props_json"] or "{}")
                if not isinstance(sib_props, dict):
                    sib_props = {}
            except json.JSONDecodeError:
                sib_props = {}
            if sib_props.get("_skip_batch_bg_sync"):
                continue
            sib_props.pop("_force_regenerate_background", None)
            new_ov_json = (
                _merge_shared_free_layout(
                    row["layout_overrides_json"],
                    free_layout=free_layout,
                    agency_mode=agency_mode,
                    art_preset=art_preset,
                    footer_style=footer_style,
                )
                if isinstance(free_layout, dict)
                else (row["layout_overrides_json"] or "{}")
            )
            conn.execute(
                """
                UPDATE content_jobs
                SET background_image_path = ?,
                    layout_overrides_json = ?,
                    generated_props_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    background_path,
                    new_ov_json,
                    json.dumps(sib_props, ensure_ascii=False),
                    now_iso,
                    int(row["id"]),
                ),
            )
            updated_count += 1
    return updated_count


class RenderError(Exception):
    """Medya render işlemi sırasında oluşan hata."""


_IMAGE_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})
_LIGHT_ART_PRESETS: frozenset[str] = frozenset({"white_notebook_collage", "special_day"})


def is_agency_poster_template(
    concept_code: str | None,
    manifest: Any | None = None,
    template: Any | None = None,
) -> bool:
    """Şablonun `AgencyPosterPost` motorunu (yerleşik veya özel) kullanıp kullanmadığını döndürür."""
    return (
        concept_code == "agency_poster_post"
        or getattr(manifest, "renderer_composition_id", None) == "AgencyPosterPost"
        or getattr(template, "render_engine", None) == "AgencyPosterPost"
    )


def resolve_agency_modes(
    shared_params: Mapping[str, Any] | None,
    layout_overrides_json: str | Mapping[str, Any] | None = None,
    recipe: Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    """`(engine_mode, agency_mode)` ikilisini override > shared_params > recipe önceliğiyle çözer."""
    ov_obj: Mapping[str, Any] = {}
    if isinstance(layout_overrides_json, Mapping):
        ov_obj = layout_overrides_json
    elif isinstance(layout_overrides_json, str) and layout_overrides_json.strip():
        try:
            loaded = json.loads(layout_overrides_json)
            if isinstance(loaded, Mapping):
                ov_obj = loaded
        except json.JSONDecodeError:
            ov_obj = {}

    sp = shared_params if isinstance(shared_params, Mapping) else {}
    rec = recipe if isinstance(recipe, Mapping) else {}

    valid_engine = ("ai_full_art", "vision_layout", "structured_card")
    ov_engine = ov_obj.get("engineMode")
    ov_agency = ov_obj.get("agencyMode")
    sp_engine = sp.get("engine_mode")
    sp_agency = sp.get("agency_mode")
    rec_engine = rec.get("engine_mode")

    if ov_engine in valid_engine:
        engine_mode = str(ov_engine)
    elif ov_agency == "ai_full_art":
        engine_mode = "ai_full_art"
    elif ov_agency == "vision_layout" and sp_engine != "structured_card":
        engine_mode = "vision_layout"
    elif sp_engine in valid_engine:
        engine_mode = str(sp_engine)
    elif sp_agency == "ai_full_art":
        engine_mode = "ai_full_art"
    elif rec_engine in valid_engine:
        engine_mode = str(rec_engine)
    else:
        engine_mode = "vision_layout"

    agency_mode = "ai_full_art" if engine_mode == "ai_full_art" else "vision_layout"
    return engine_mode, agency_mode


def extract_manual_background_value(
    shared_params: Mapping[str, Any] | None = None,
    generated_props: Mapping[str, Any] | None = None,
) -> str | None:
    """`shared_params` veya `generated_props` içindeki ilk boş olmayan manuel arka plan değerini döndürür."""
    candidates: list[Mapping[str, Any]] = []
    if isinstance(shared_params, Mapping):
        candidates.append(shared_params)
    if isinstance(generated_props, Mapping):
        candidates.append(generated_props)
        nested = generated_props.get("shared_params")
        if isinstance(nested, Mapping):
            candidates.append(nested)
    for mapping in candidates:
        for key in _MANUAL_BACKGROUND_KEYS:
            val = mapping.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _resolve_readable_local_image(raw_path: str, *, base_dir: Path) -> Path | None:
    trimmed = raw_path.strip()
    if not trimmed:
        return None
    candidate = Path(trimmed)
    if not candidate.is_absolute():
        candidate = Path(base_dir) / candidate
    try:
        resolved = candidate.resolve()
    except (OSError, ValueError):
        return None
    if not resolved.is_file() or resolved.stat().st_size == 0:
        return None
    if resolved.suffix.lower() not in _IMAGE_EXTS:
        return None
    return resolved


def _is_valid_background_ref(raw_path: str | None, *, base_dir: Path) -> bool:
    if not isinstance(raw_path, str):
        return False
    trimmed = raw_path.strip()
    if not trimmed:
        return False
    if trimmed.lower().startswith(("http://", "https://", "data:")):
        return True
    return _resolve_readable_local_image(trimmed, base_dir=base_dir) is not None


def _normalize_style_ref_id_list(raw_refs: Any) -> list[str]:
    if isinstance(raw_refs, (list, tuple)):
        return [str(item).strip() for item in raw_refs if str(item).strip()][:3]
    if isinstance(raw_refs, str) and raw_refs.strip():
        return [part.strip() for part in raw_refs.split(",") if part.strip()][:3]
    return []


def _load_valid_style_ref_items(
    ref_ids: list[str],
    *,
    style_references_dir: Path | None,
) -> list[dict[str, Any]]:
    if not ref_ids:
        return []
    root = style_reference_service._resolve_root(style_references_dir)
    if not root.is_dir():
        return []
    manifest = style_reference_service._load_manifest(root)
    by_name = style_reference_service._manifest_by_filename(manifest)
    items: list[dict[str, Any]] = []
    for rid in ref_ids[:3]:
        try:
            ref_path = style_reference_service.resolve_style_reference_path(
                rid, style_refs_dir=root, must_exist=True
            )
            item = style_reference_service._serialize_item(ref_path, by_name.get(ref_path.name))
            item["bytes"] = ref_path.read_bytes()
            items.append(item)
        except Exception:
            continue
    return items


_NON_CONTENT_AGENCY_SHARED_KEYS: frozenset[str] = frozenset(
    {
        "engine_mode",
        "agency_mode",
        "headline_highlight",
        "footer_style",
        "lock_brand_palette",
        "art_preset",
        "style_reference_ids",
        "use_style_references",
        "base_image_path",
        "background_image",
        "background_asset_path",
        "background_tone",
        "overlay_defaults",
        "source_video_path",
        "audio_path",
        "overlay_style",
        "include_outro",
        "keep_original_audio",
        "auto_hide_top_title",
        "theme_variant",
        "source_video_duration_seconds",
        "source_video_fps",
        "source_video_width",
        "source_video_height",
        "source_video_has_audio",
        "main_duration_frames",
        "outro_duration_frames",
        "duration_frames",
    }
)


def _extract_custom_campaign_content(
    template: Any,
    manifest: Any,
    shared_params: Mapping[str, Any],
) -> tuple[list[tuple[str, str, str]], str | None, str | None]:
    """Kampanyada doldurulan özel `shared_params` alanlarını etiketleriyle ve kopya ipuçlarıyla çıkarır."""
    if not isinstance(shared_params, Mapping):
        return [], None, None

    label_by_name: dict[str, str] = {}
    type_by_name: dict[str, str] = {}
    ordered_keys: list[str] = []

    recipe = getattr(template, "recipe", None)
    if isinstance(recipe, Mapping):
        for rf in recipe.get("fields") or []:
            if not isinstance(rf, Mapping):
                continue
            fname = str(rf.get("name") or "").strip()
            if not fname:
                continue
            flabel = str(rf.get("label") or fname).strip()
            ftype = str(rf.get("type") or "text").strip()
            for candidate_name in (fname, f"shared_{fname}"):
                label_by_name.setdefault(candidate_name, flabel)
                type_by_name.setdefault(candidate_name, ftype)
                if candidate_name in shared_params and candidate_name not in ordered_keys:
                    ordered_keys.append(candidate_name)

    for sf in getattr(manifest, "shared_fields", None) or []:
        sname = str(getattr(sf, "name", "") or "").strip()
        if not sname:
            continue
        label_by_name.setdefault(sname, str(getattr(sf, "label", sname) or sname).strip())
        type_by_name.setdefault(sname, str(getattr(sf, "type", "text") or "text").strip())
        if sname in shared_params and sname not in ordered_keys:
            ordered_keys.append(sname)

    for key in shared_params.keys():
        if key not in ordered_keys:
            ordered_keys.append(key)

    entries: list[tuple[str, str, str]] = []
    for key in ordered_keys:
        if key in _NON_CONTENT_AGENCY_SHARED_KEYS:
            continue
        raw_val = shared_params.get(key)
        if raw_val is None or isinstance(raw_val, (bool, Mapping)):
            continue
        if isinstance(raw_val, list):
            cleaned = ", ".join(
                re.sub(r"\s+", " ", str(item)).strip()
                for item in raw_val
                if str(item).strip()
            )
        else:
            cleaned = re.sub(r"\s+", " ", str(raw_val)).strip()
        if not cleaned:
            continue
        entries.append((key, label_by_name.get(key, key), cleaned))

    headline_parts: list[str] = []
    subtext_candidate: str | None = None
    first_text_candidate: str | None = None

    for key, _label, val in entries:
        ftype = type_by_name.get(key, "text")
        lowered = key.lower()
        if lowered in ("shared_headline", "campaign_topic", "campaign_title") and not headline_parts:
            headline_parts.append(val)
        elif "headline" in lowered and ftype == "text":
            headline_parts.append(val)
        elif lowered in ("shared_subtext", "campaign_detail", "cloud_text") and not subtext_candidate:
            subtext_candidate = val
        elif ftype == "textarea" and not subtext_candidate:
            subtext_candidate = val
        elif ftype == "text" and first_text_candidate is None:
            first_text_candidate = val

    headline_hint = " ".join(headline_parts).strip() if headline_parts else first_text_candidate
    if subtext_candidate and headline_hint and subtext_candidate == headline_hint:
        subtext_candidate = None
    return entries, headline_hint, subtext_candidate


def _build_agency_generation_brief(
    template: Any,
    manifest: Any,
    shared_params: Mapping[str, Any],
) -> str:
    recipe = getattr(template, "recipe", None)
    style_parts: list[str] = []
    if isinstance(recipe, Mapping):
        art_dir_tr = str(recipe.get("art_direction_tr") or "").strip()
        if art_dir_tr:
            style_parts.append(art_dir_tr)
    if not style_parts:
        for candidate in (
            getattr(template, "brief_tr", None),
            getattr(manifest, "description", None),
        ):
            text = str(candidate or "").strip()
            if text and text not in style_parts:
                style_parts.append(text)

    custom_entries, _headline_hint, _subtext_hint = _extract_custom_campaign_content(
        template, manifest, shared_params
    )
    base_style = " — ".join(style_parts)
    campaign_parts: list[str] = []
    for _key, label, value in custom_entries:
        if value not in base_style:
            campaign_parts.append(f"{label}: {value}")

    if base_style and campaign_parts:
        return f"{base_style} | Kampanya İçeriği: {' · '.join(campaign_parts)}"
    if campaign_parts:
        return f"Kampanya İçeriği: {' · '.join(campaign_parts)}"
    return base_style or str(getattr(manifest, "name", None) or "Modern eğitim kampanyası")


def ensure_agency_job_background(
    conn: sqlite3.Connection,
    *,
    job: ContentJob,
    batch: CampaignBatch,
    branch: BranchAccount,
    template: ConceptTemplateRecord,
    manifest: Any,
    settings: Settings | None = None,
    base_dir: Path = BASE_DIR,
    campaign_assets_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    style_references_dir: Path | None = STYLE_REFERENCES_DIR,
    templates_dir: Path | None = TEMPLATES_DIR,
    ai_drafts_dir: Path | None = None,
    genai_client: Any | None = None,
) -> str | None:
    """`AgencyPosterPost` (`ai_full_art`/`vision_layout`) işi için arka plan/afiş görselini güvenceye alır.

    Öncelik: mevcut `job.background_image_path` → manuel `base_image_path` → havuz → canlı AI üretimi (Gemini).
    `structured_card` modunda ve görsel gerektirmeyen şablonlarda `None` döndürür.
    """
    if not is_agency_poster_template(batch.concept_code, manifest, template):
        return job.background_image_path

    recipe = getattr(template, "recipe", None)
    base_shared = (
        job.generated_props.get("shared_params")
        if isinstance(job.generated_props.get("shared_params"), Mapping)
        else batch.shared_params
    )
    effective_shared = _merge_recipe_defaults_into_shared_params(
        base_shared,
        recipe,
        render_engine=getattr(template, "render_engine", None),
        media_type=getattr(template, "media_type", None),
    )
    engine_mode, agency_mode = resolve_agency_modes(
        effective_shared,
        job.layout_overrides_json,
        recipe=recipe,
    )
    if engine_mode == "structured_card":
        return job.background_image_path

    is_logo_only = getattr(batch, "branch_mode", "branch_varied") == "logo_only"
    batch_id_val = batch.id or job.batch_id
    if is_logo_only and batch_id_val:
        with _get_batch_bg_lock(int(batch_id_val)):
            return _ensure_agency_job_background_locked(
                conn,
                job=job,
                batch=batch,
                branch=branch,
                template=template,
                manifest=manifest,
                effective_shared=effective_shared,
                engine_mode=engine_mode,
                agency_mode=agency_mode,
                is_logo_only=True,
                settings=settings,
                base_dir=base_dir,
                campaign_assets_dir=campaign_assets_dir,
                backgrounds_dir=backgrounds_dir,
                style_references_dir=style_references_dir,
                templates_dir=templates_dir,
                ai_drafts_dir=ai_drafts_dir,
                genai_client=genai_client,
            )

    return _ensure_agency_job_background_locked(
        conn,
        job=job,
        batch=batch,
        branch=branch,
        template=template,
        manifest=manifest,
        effective_shared=effective_shared,
        engine_mode=engine_mode,
        agency_mode=agency_mode,
        is_logo_only=False,
        settings=settings,
        base_dir=base_dir,
        campaign_assets_dir=campaign_assets_dir,
        backgrounds_dir=backgrounds_dir,
        style_references_dir=style_references_dir,
        templates_dir=templates_dir,
        ai_drafts_dir=ai_drafts_dir,
        genai_client=genai_client,
    )


def _ensure_agency_job_background_locked(
    conn: sqlite3.Connection,
    *,
    job: ContentJob,
    batch: CampaignBatch,
    branch: BranchAccount,
    template: ConceptTemplateRecord,
    manifest: Any,
    effective_shared: Mapping[str, Any],
    engine_mode: str,
    agency_mode: str,
    is_logo_only: bool,
    settings: Settings | None = None,
    base_dir: Path = BASE_DIR,
    campaign_assets_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    style_references_dir: Path | None = STYLE_REFERENCES_DIR,
    templates_dir: Path | None = TEMPLATES_DIR,
    ai_drafts_dir: Path | None = None,
    genai_client: Any | None = None,
) -> str | None:
    job_id = job.id or 0
    resolved_base = Path(base_dir).resolve()

    # Paralel worker sonrası DB yeniden kontrolü (logo_only modunda)
    if is_logo_only and job_id:
        fresh_row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if fresh_row is not None:
            job = ContentJob.from_row(fresh_row)

    force_regenerate = bool(job.generated_props.get("_force_regenerate_background"))
    skip_batch_bg_sync = bool(job.generated_props.get("_skip_batch_bg_sync"))
    art_preset_default = str(effective_shared.get("art_preset") or "royal_blue_doodle").strip()
    footer_style_default = (
        str(effective_shared["footer_style"])
        if effective_shared.get("footer_style")
        else None
    )

    if not force_regenerate:
        # 1) İş üzerinde zaten geçerli bir görsel varsa koru (ek AI maliyeti yok)
        existing_bg = (job.background_image_path or "").strip()
        if existing_bg and _is_valid_background_ref(existing_bg, base_dir=resolved_base):
            return existing_bg

        # 1b) logo_only modunda kardeş işlerden biri ana görseli ürettiyse/seçtiyse onu paylaş
        if is_logo_only and batch.id:
            shared_hit = _find_shared_batch_background(
                conn,
                batch_id=batch.id,
                exclude_job_id=job_id,
                base_dir=resolved_base,
            )
            if shared_hit is not None:
                shared_bg, shared_free_layout = shared_hit
                new_ov_json = (
                    _merge_shared_free_layout(
                        job.layout_overrides_json,
                        free_layout=shared_free_layout,
                        agency_mode=agency_mode,
                        art_preset=art_preset_default,
                        footer_style=footer_style_default,
                    )
                    if isinstance(shared_free_layout, dict)
                    else job.layout_overrides_json
                )
                with conn:
                    conn.execute(
                        "UPDATE content_jobs SET background_image_path = ?, layout_overrides_json = ? WHERE id = ?",
                        (shared_bg, new_ov_json, job_id),
                    )
                return shared_bg

        # 2) Operatör manuel `base_image_path` vb. verdiyse doğrula ve bağla
        manual_bg = extract_manual_background_value(effective_shared, job.generated_props)
        if manual_bg:
            if manual_bg.lower().startswith(("http://", "https://", "data:")):
                persisted_bg = manual_bg
            else:
                local_img = _resolve_readable_local_image(manual_bg, base_dir=resolved_base)
                if local_img is None:
                    raise RenderError(
                        f"Belirtilen hazır arka plan/afiş görseli bulunamadı veya geçersiz: '{manual_bg}'."
                    )
                persisted_bg = (
                    local_img.relative_to(resolved_base).as_posix()
                    if local_img.is_relative_to(resolved_base)
                    else str(local_img)
                )
            with conn:
                conn.execute(
                    "UPDATE content_jobs SET background_image_path = ? WHERE id = ?",
                    (persisted_bg, job_id),
                )
            if is_logo_only and batch.id and not skip_batch_bg_sync:
                _share_background_with_batch_siblings(
                    conn,
                    batch_id=batch.id,
                    source_job_id=job_id,
                    background_path=persisted_bg,
                    agency_mode=agency_mode,
                    art_preset=art_preset_default,
                    footer_style=footer_style_default,
                    overwrite_existing=False,
                    base_dir=resolved_base,
                )
            return persisted_bg

        # 3) Konsept havuzunda kullanılabilir görsel varsa ata
        pool_bg = assign_background_for_job(
            conn,
            job_id=job_id,
            concept_code=batch.concept_code,
            shared_params=effective_shared,
            generated_props=job.generated_props,
            backgrounds_dir=backgrounds_dir,
        )
        if pool_bg and _is_valid_background_ref(pool_bg, base_dir=resolved_base):
            if is_logo_only and batch.id and not skip_batch_bg_sync:
                _share_background_with_batch_siblings(
                    conn,
                    batch_id=batch.id,
                    source_job_id=job_id,
                    background_path=pool_bg,
                    agency_mode=agency_mode,
                    art_preset=art_preset_default,
                    footer_style=footer_style_default,
                    overwrite_existing=False,
                    base_dir=resolved_base,
                )
            return pool_bg

    # 4) Canlı Gemini sağlayıcısı (veya enjekte edilmiş test istemcisi) ile gerçek afiş/arka plan üret
    if genai_client is None and (settings is None or settings.llm_provider != "gemini"):
        if force_regenerate or skip_batch_bg_sync:
            cleaned_props = dict(job.generated_props or {})
            cleaned_props.pop("_force_regenerate_background", None)
            cleaned_props.pop("_skip_batch_bg_sync", None)
            with conn:
                conn.execute(
                    "UPDATE content_jobs SET generated_props_json = ? WHERE id = ?",
                    (json.dumps(cleaned_props, ensure_ascii=False), job_id),
                )
        return None

    active_settings = settings or get_settings()
    resolved_campaign_dir = (
        Path(campaign_assets_dir)
        if campaign_assets_dir is not None
        else resolved_base / "data" / "campaign_assets"
    ).resolve()
    resolved_drafts_dir = (
        Path(ai_drafts_dir)
        if ai_drafts_dir is not None
        else (
            active_settings.ai_drafts_dir
            if active_settings.ai_drafts_dir != AI_DRAFTS_DIR
            else resolved_base / "data" / "tmp" / "ai_drafts"
        )
    )
    effective_templates_dir = (
        Path(templates_dir)
        if templates_dir is not None
        and (Path(templates_dir) / "agency_poster_post" / "art_direction_presets.json").is_file()
        else None
    )

    art_preset = str(effective_shared.get("art_preset") or "royal_blue_doodle").strip()
    theme = "light" if art_preset in _LIGHT_ART_PRESETS else "navy"
    raw_lock = effective_shared.get("lock_brand_palette", True)
    lock_brand_palette = (
        raw_lock
        if isinstance(raw_lock, bool)
        else str(raw_lock).strip().lower() not in ("false", "0", "no", "off")
    )
    ref_ids = _normalize_style_ref_id_list(effective_shared.get("style_reference_ids"))
    valid_ref_items = _load_valid_style_ref_items(
        ref_ids,
        style_references_dir=style_references_dir,
    )
    valid_ref_ids = [str(item["id"]) for item in valid_ref_items if item.get("id")]

    text_fields = (
        job.generated_props.get("text_fields")
        if isinstance(job.generated_props.get("text_fields"), Mapping)
        else job.text_fields
    )
    custom_entries, custom_headline_hint, custom_subtext_hint = _extract_custom_campaign_content(
        template, manifest, effective_shared
    )
    branch_headline = str(
        (text_fields.get("headline") if isinstance(text_fields, Mapping) else "") or ""
    ).strip()
    branch_subheadline = str(
        (text_fields.get("subheadline") if isinstance(text_fields, Mapping) else "") or ""
    ).strip()
    branch_badge = str(
        (text_fields.get("badge_text") if isinstance(text_fields, Mapping) else "") or ""
    ).strip()

    headline_tr = (
        branch_headline
        or str(effective_shared.get("shared_headline") or "").strip()
        or (custom_headline_hint or "")
    ).strip() or None
    subtext_tr = (
        branch_subheadline
        or str(effective_shared.get("shared_subtext") or "").strip()
        or (custom_subtext_hint or "")
    ).strip() or None

    if agency_mode == "ai_full_art" and (custom_entries or branch_badge):
        covered_fold = f"{headline_tr or ''} {subtext_tr or ''}".casefold()
        prominent_callouts: list[str] = []
        for c_key, c_label, c_val in custom_entries:
            val_clean = c_val.strip()
            if not val_clean:
                continue
            is_date_field = any(
                tok in f"{c_key} {c_label}".casefold()
                for tok in ("tarih", "date", "gün", "gun", "saat")
            )
            # Tarih/bilet vurgusunu büyük harf formuyla veya henüz kapsanmamış özel değerleri öne çıkar
            if is_date_field and val_clean not in f"{headline_tr or ''} {subtext_tr or ''}":
                prominent_callouts.append(val_clean)
                covered_fold += f" {val_clean.casefold()}"
            elif val_clean.casefold() not in covered_fold:
                prominent_callouts.append(val_clean)
                covered_fold += f" {val_clean.casefold()}"
        if branch_badge and branch_badge.casefold() not in covered_fold:
            prominent_callouts.append(branch_badge)
        if prominent_callouts:
            callout_prefix = " · ".join(prominent_callouts[:3])
            subtext_tr = (
                f"{callout_prefix} — {subtext_tr}"[:240]
                if subtext_tr
                else callout_prefix[:240]
            )

    user_idea_tr = _build_agency_generation_brief(template, manifest, effective_shared)
    if agency_mode == "ai_full_art" and custom_entries:
        extra_copy_notes = [
            f"{label}: {val}"
            for _k, label, val in custom_entries
            if val not in (headline_tr or "") and val not in (subtext_tr or "")
        ]
        if extra_copy_notes and "Kampanya İçeriği:" not in user_idea_tr:
            user_idea_tr = f"{user_idea_tr} | Kampanya İçeriği: {' · '.join(extra_copy_notes)}"
    brand_colors = (
        None
        if lock_brand_palette
        else [c for c in (branch.primary_color, branch.secondary_color) if c]
    )

    candidates = google_ai_service.generate_background_candidates(
        concept_code=batch.concept_code,
        layout="top_hero",
        theme=theme,
        user_idea_tr=user_idea_tr,
        count=1,
        agency_mode="ai_full_art" if agency_mode == "ai_full_art" else "vision_layout",
        art_preset=art_preset,
        headline_tr=headline_tr,
        subtext_tr=subtext_tr,
        brand_colors=brand_colors,
        lock_brand_palette=lock_brand_palette,
        style_reference_ids=valid_ref_ids or None,
        style_reference_items=valid_ref_items if valid_ref_items else None,
        style_references_dir=style_references_dir,
        media_type=MediaType.POST,
        aspect_ratio="4:5",
        db_path=None,
        conn=conn,
        settings=active_settings,
        client=genai_client,
        drafts_dir=resolved_drafts_dir,
        templates_dir=effective_templates_dir,
    )
    if not candidates:
        raise RenderError("AI görsel üretimi boş sonuç döndürdü.")

    draft_id = str(candidates[0]["draft_id"])
    draft_path = google_ai_service.resolve_draft_path(
        draft_id,
        drafts_dir=resolved_drafts_dir,
        settings=active_settings,
        must_exist=True,
    )

    target_dir = resolved_campaign_dir / "agency_generated"
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_code = re.sub(r"[^a-z0-9_]+", "_", batch.concept_code.lower()).strip("_") or "agency"
    target_path = target_dir / f"{safe_code}_job_{job_id}_{uuid4().hex[:8]}.png"
    tmp_path = target_dir / f".tmp_bg_{job_id}_{uuid4().hex[:8]}.png"
    try:
        shutil.copy2(draft_path, tmp_path)
        os.replace(tmp_path, target_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    draft_path.unlink(missing_ok=True)

    stored_bg = (
        target_path.relative_to(resolved_base).as_posix()
        if target_path.is_relative_to(resolved_base)
        else str(target_path)
    )

    updated_overrides_json = job.layout_overrides_json
    generated_free_layout: dict[str, Any] | None = None
    if engine_mode == "vision_layout":
        try:
            ov_obj: dict[str, Any] = {}
            if isinstance(job.layout_overrides_json, str) and job.layout_overrides_json.strip():
                loaded = json.loads(job.layout_overrides_json)
                if isinstance(loaded, dict):
                    ov_obj = dict(loaded)
            if force_regenerate or not isinstance(ov_obj.get("freeLayout"), dict):
                free_layout = vision_layout_service.analyze_image_for_layout(
                    target_path,
                    headline=headline_tr or "",
                    subtext=subtext_tr,
                    lock_brand_palette=lock_brand_palette,
                    primary_color=branch.primary_color,
                    secondary_color=branch.secondary_color,
                    settings=active_settings,
                )
                generated_free_layout = free_layout
                ov_obj["version"] = 1
                ov_obj.setdefault("agencyMode", agency_mode)
                ov_obj.setdefault("artPreset", art_preset)
                if effective_shared.get("footer_style"):
                    ov_obj.setdefault("footerStyle", str(effective_shared["footer_style"]))
                ov_obj["freeLayout"] = free_layout
                validated_ov = parse_layout_overrides(ov_obj)
                updated_overrides_json = json.dumps(
                    validated_ov.model_dump(mode="json", exclude_none=True)
                    if validated_ov is not None
                    else ov_obj,
                    ensure_ascii=False,
                )
            elif isinstance(ov_obj.get("freeLayout"), dict):
                generated_free_layout = ov_obj["freeLayout"]
        except Exception as exc:  # noqa: BLE001 - analiz hatası üretilmiş görseli çöpe atmaz
            logger.warning("Vision yerleşim analizi atlandı (job_id=%s): %s", job_id, exc)

    now_iso = datetime.now(timezone.utc).isoformat()
    cleaned_props = dict(job.generated_props or {})
    cleaned_props.pop("_force_regenerate_background", None)
    cleaned_props.pop("_skip_batch_bg_sync", None)
    with conn:
        conn.execute(
            """
            UPDATE content_jobs
            SET background_image_path = ?,
                layout_overrides_json = ?,
                generated_props_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                stored_bg,
                updated_overrides_json,
                json.dumps(cleaned_props, ensure_ascii=False),
                now_iso,
                job_id,
            ),
        )
    if is_logo_only and batch.id and not skip_batch_bg_sync:
        _share_background_with_batch_siblings(
            conn,
            batch_id=batch.id,
            source_job_id=job_id,
            background_path=stored_bg,
            free_layout=generated_free_layout,
            agency_mode=agency_mode,
            art_preset=art_preset,
            footer_style=footer_style_default,
            overwrite_existing=force_regenerate,
            base_dir=resolved_base,
        )
    return stored_bg


def _build_mock_jpeg_bytes(width: int, height: int) -> bytes:
    """MockRenderer için geçerli JPEG SOI, APP0, SOF0 (boyut) ve EOI başlıkları üretir."""
    soi = b"\xff\xd8"
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0_payload = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    eoi = b"\xff\xd9"
    return soi + app0 + sof0 + eoi


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise RenderError("Çıktı dosyası geçerli bir JPEG başlığına sahip değil.")
    idx = 2
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
    }
    length = len(data)
    while idx < length - 1:
        if data[idx] != 0xFF:
            idx += 1
            continue
        while idx < length and data[idx] == 0xFF:
            idx += 1
        if idx >= length:
            break
        marker = data[idx]
        idx += 1
        if marker in (0xD8, 0xD9, 0x00) or (0xD0 <= marker <= 0xD7):
            continue
        if idx + 2 > length:
            break
        seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
        if seg_len < 2 or idx + seg_len > length:
            break
        if marker in sof_markers and seg_len >= 7:
            height, width = struct.unpack(">HH", data[idx + 3 : idx + 7])
            return width, height
        idx += seg_len
    raise RenderError("JPEG dosyasında çözünürlük bilgisi (SOF) bulunamadı.")


def validate_jpeg_output(
    file_path: Path,
    *,
    expected_width: int,
    expected_height: int,
) -> None:
    """Üretilen JPEG dosyasının formatını ve piksel çözünürlüğünü doğrular."""
    target = Path(file_path)
    if not target.is_file() or target.stat().st_size == 0:
        raise RenderError(f"JPEG çıktı dosyası bulunamadı veya boş: {target}")

    try:
        from PIL import Image, UnidentifiedImageError  # type: ignore[import-not-found]
    except ImportError:
        width, height = _parse_jpeg_dimensions(target.read_bytes())
    else:
        try:
            with Image.open(target) as img:
                if (img.format or "").upper() != "JPEG":
                    raise RenderError(
                        f"Beklenen çıktı formatı JPEG ancak '{img.format}' üretildi: {target}"
                    )
                width, height = img.size
        except (UnidentifiedImageError, OSError) as exc:
            raise RenderError(f"Geçersiz veya bozuk JPEG çıktısı ({target}): {exc}") from exc

    if (width, height) != (expected_width, expected_height):
        raise RenderError(
            f"JPEG çözünürlük uyuşmazlığı: {width}x{height} "
            f"(beklenen: {expected_width}x{expected_height})."
        )


def validate_mp4_output(
    file_path: Path,
    *,
    expected_width: int,
    expected_height: int,
    ffprobe_bin: str | None = None,
) -> None:
    """Üretilen MP4 dosyasını ffprobe ile (1080x1920, H.264 video + AAC ses) doğrular."""
    target = Path(file_path)
    if not target.is_file() or target.stat().st_size == 0:
        raise RenderError(f"MP4 çıktı dosyası bulunamadı veya boş: {target}")

    resolved_ffprobe = find_ffprobe_bin(explicit_bin=ffprobe_bin)
    if not resolved_ffprobe:
        raise RenderError(
            "MP4 çıktı doğrulaması için 'ffprobe' ikilisi PATH veya Remotion paketleri içinde bulunamadı."
        )

    cmd = [
        resolved_ffprobe,
        "-v",
        "error",
        "-show_streams",
        "-of",
        "json",
        str(target),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise RenderError(f"ffprobe doğrulaması çalıştırılamadı: {exc}") from exc

    if proc.returncode != 0:
        stderr_tail = (proc.stderr or "").strip()[-400:]
        raise RenderError(
            f"ffprobe medya çözümlemesi başarısız (kod={proc.returncode}): {stderr_tail}"
        )

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RenderError(f"ffprobe JSON çıktısı çözümlenemedi: {exc}") from exc

    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams:
        raise RenderError(f"MP4 dosyasında medya akışı bulunamadı: {target}")

    video_streams = [s for s in streams if isinstance(s, Mapping) and s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if isinstance(s, Mapping) and s.get("codec_type") == "audio"]

    if not video_streams:
        raise RenderError(f"MP4 dosyasında video akışı bulunamadı: {target}")
    video = video_streams[0]
    codec_name = str(video.get("codec_name") or "").lower()
    if codec_name != "h264":
        raise RenderError(
            f"MP4 video codec uyuşmazlığı: '{codec_name or 'yok'}' (beklenen: 'h264')."
        )

    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    if (width, height) != (expected_width, expected_height):
        raise RenderError(
            f"MP4 çözünürlük uyuşmazlığı: {width}x{height} "
            f"(beklenen: {expected_width}x{expected_height})."
        )

    if not audio_streams:
        raise RenderError(
            "MP4 dosyasında AAC ses akışı bulunamadı (sessiz video dahil AAC akışı zorunludur)."
        )
    audio_codec = str(audio_streams[0].get("codec_name") or "").lower()
    if audio_codec != "aac":
        raise RenderError(
            f"MP4 ses codec uyuşmazlığı: '{audio_codec or 'yok'}' (beklenen: 'aac')."
        )


def validate_rendered_output(
    file_path: Path,
    media_type: MediaType,
    *,
    ffprobe_bin: str | None = None,
) -> None:
    """Medya profiline göre render çıktısını doğrular."""
    profile = get_output_profile(media_type)
    if profile.extension == "jpg":
        validate_jpeg_output(
            file_path,
            expected_width=profile.width,
            expected_height=profile.height,
        )
    else:
        validate_mp4_output(
            file_path,
            expected_width=profile.width,
            expected_height=profile.height,
            ffprobe_bin=ffprobe_bin,
        )


class RenderResult(BaseModel):
    """Tek bir render çağrısının çıktısı."""

    job_id: int
    output_media_path: Path
    composition_id: str
    media_type: MediaType
    duration_ms: int


class RendererBackend(ABC):
    """Deterministik medya render motoru soyut arayüzü."""

    # False ise çıktı yer tutucudur (ör. MockRenderer); piksel QA kapısı atlanır.
    produces_real_media: bool = True

    @abstractmethod
    def render(
        self,
        *,
        job: ContentJob,
        template: ConceptTemplateRecord,
        props: Mapping[str, Any],
        output_path: Path,
        frame_range: str | None = None,
    ) -> RenderResult:
        """Verilen iş ve props ile medya çıktısını hedef yola üretir."""

    def render_still_frame(
        self,
        *,
        job: ContentJob,
        template: ConceptTemplateRecord,
        props: Mapping[str, Any],
        output_path: Path,
        frame: int = 0,
    ) -> Path:
        """Belirtilen karenin (poster/kapak) JPEG önizlemesini hedef yola üretir."""
        profile = get_output_profile(template.media_type)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = output_path.parent / f".tmp_still_{job.id or 0}_{uuid4().hex[:8]}.jpg"
        try:
            tmp_path.write_bytes(_build_mock_jpeg_bytes(profile.width, profile.height))
            os.replace(tmp_path, output_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        return output_path


class MockRenderer(RendererBackend):
    """Çevrimdışı testler için geçici dosya + atomik taşıma kullanan sahte renderer."""

    produces_real_media = False

    def __init__(
        self,
        *,
        failing_branch_ids: set[int] | None = None,
        failing_job_ids: set[int] | None = None,
        on_render: Callable[
            [ContentJob, ConceptTemplateRecord, Mapping[str, Any], Path], None
        ]
        | None = None,
    ) -> None:
        self.failing_branch_ids: set[int] = failing_branch_ids or set()
        self.failing_job_ids: set[int] = failing_job_ids or set()
        self.on_render = on_render
        self.calls: list[dict[str, Any]] = []

    def render(
        self,
        *,
        job: ContentJob,
        template: ConceptTemplateRecord,
        props: Mapping[str, Any],
        output_path: Path,
        frame_range: str | None = None,
    ) -> RenderResult:
        start = time.monotonic()
        manifest = parse_template_manifest(template)
        composition_id = manifest.renderer_composition_id
        self.calls.append(
            {
                "job_id": job.id,
                "branch_id": job.branch_id,
                "composition_id": composition_id,
                "output_path": output_path,
                "props": copy.deepcopy(dict(props)),
            }
        )

        if job.branch_id in self.failing_branch_ids or (
            job.id is not None and job.id in self.failing_job_ids
        ):
            raise RenderError(
                f"Simüle edilmiş render hatası (job_id={job.id}, branch_id={job.branch_id})."
            )

        if self.on_render is not None:
            self.on_render(job, template, props, output_path)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = output_path.parent / f".tmp_mock_{job.id}_{uuid4().hex[:8]}{output_path.suffix}"
        profile = get_output_profile(template.media_type)
        try:
            payload = (
                _build_mock_jpeg_bytes(profile.width, profile.height)
                if template.media_type in (MediaType.POST, MediaType.STATIC_STORY)
                else b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isomMOCKMP4"
            )
            tmp_path.write_bytes(payload)
            os.replace(tmp_path, output_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        duration_ms = max(1, int((time.monotonic() - start) * 1000))
        return RenderResult(
            job_id=job.id or 0,
            output_media_path=output_path,
            composition_id=composition_id,
            media_type=template.media_type,
            duration_ms=duration_ms,
        )


class RemotionRenderer(RendererBackend):
    """subprocess + Remotion CLI (still / render) çalıştıran gerçek render motoru."""

    _BRAND_ASSET_KEYS: tuple[str, ...] = (
        "logo_path",
        "logo_dark_path",
        "effective_logo_path",
    )
    _SHARED_ASSET_KEYS: tuple[str, ...] = (
        "source_video_path",
        "base_image_path",
        "background_asset_path",
        "background_image",
        "mid_image_path",
        "audio_path",
    )

    def __init__(
        self,
        *,
        renderer_dir: Path = RENDERER_DIR,
        base_dir: Path = BASE_DIR,
        timeout_seconds: int | None = None,
    ) -> None:
        self.renderer_dir = Path(renderer_dir)
        self.base_dir = Path(base_dir)
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else get_settings().render_timeout_seconds
        )

    def _resolve_npx(self) -> str:
        npx_bin = shutil.which("npx")
        if not npx_bin:
            raise RenderError(
                "Node.js 'npx' ikilisi PATH içinde bulunamadı; Remotion render çalıştırılamıyor."
            )
        return npx_bin

    def _resolve_local_file(self, raw_path: str | Path) -> Path | None:
        trimmed = str(raw_path) if isinstance(raw_path, Path) else raw_path.strip()
        if not trimmed or trimmed.startswith(("http://", "https://", "data:")):
            return None
        try:
            candidate = Path(trimmed)
            if not candidate.is_absolute():
                candidate = self.base_dir / candidate
            resolved = candidate.resolve()
        except (OSError, ValueError):
            return None
        return resolved if resolved.is_file() else None

    def _stage_job_assets(
        self,
        job_id: int,
        props: Mapping[str, Any],
    ) -> tuple[dict[str, Any], Path]:
        staged = copy.deepcopy(dict(props))
        stage_rel = Path("_job_assets") / f"job_{job_id}_{uuid4().hex[:6]}"
        stage_dir = self.renderer_dir / "public" / stage_rel
        stage_dir.mkdir(parents=True, exist_ok=True)
        counter = 0

        def stage_path_value(raw_val: Any) -> Any:
            nonlocal counter
            if not isinstance(raw_val, (str, Path)):
                return raw_val
            local_file = self._resolve_local_file(raw_val)
            if local_file is None:
                return raw_val
            counter += 1
            safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", local_file.stem).strip("_") or f"asset_{job_id}"
            ext = local_file.suffix.lower()
            staged_filename = f"{counter:02d}_{safe_stem}{ext}"
            shutil.copy2(local_file, stage_dir / staged_filename)
            return (stage_rel / staged_filename).as_posix()

        brand_props = staged.get("brand_props")
        if isinstance(brand_props, dict):
            for key in self._BRAND_ASSET_KEYS:
                if key in brand_props:
                    brand_props[key] = stage_path_value(brand_props[key])

        shared_params = staged.get("shared_params")
        if isinstance(shared_params, dict):
            raw_source_video = shared_params.get("source_video_path")
            if isinstance(raw_source_video, (str, Path)) and str(raw_source_video).strip():
                source_local = self._resolve_local_file(raw_source_video)
                if source_local is not None:
                    try:
                        meta = probe_video_metadata(
                            source_local,
                            renderer_dir=self.renderer_dir,
                        )
                    except MediaProbeError:
                        meta = None
                    if meta is not None:
                        raw_include_outro = shared_params.get("include_outro", True)
                        include_outro = (
                            raw_include_outro
                            if isinstance(raw_include_outro, bool)
                            else str(raw_include_outro).strip().lower()
                            not in ("false", "0", "no", "off")
                        )
                        main_frames, outro_frames, total_frames = compute_reel_duration_frames(
                            meta.duration_seconds,
                            include_outro=include_outro,
                            fps=30,
                        )
                        shared_params.setdefault("source_video_duration_seconds", meta.duration_seconds)
                        shared_params.setdefault("source_video_fps", meta.fps)
                        shared_params.setdefault("source_video_width", meta.width)
                        shared_params.setdefault("source_video_height", meta.height)
                        shared_params.setdefault("source_video_has_audio", meta.has_audio)
                        shared_params["main_duration_frames"] = main_frames
                        shared_params["outro_duration_frames"] = outro_frames
                        shared_params["duration_frames"] = total_frames

            for key in self._SHARED_ASSET_KEYS:
                if key in shared_params:
                    shared_params[key] = stage_path_value(shared_params[key])

            intro_media = shared_params.get("intro_media_paths")
            if isinstance(intro_media, list):
                shared_params["intro_media_paths"] = [
                    stage_path_value(item) for item in intro_media
                ]
            elif isinstance(intro_media, str) and intro_media.strip():
                try:
                    parsed_list = json.loads(intro_media)
                    if isinstance(parsed_list, list):
                        shared_params["intro_media_paths"] = [
                            stage_path_value(item) for item in parsed_list
                        ]
                except json.JSONDecodeError:
                    shared_params["intro_media_paths"] = stage_path_value(intro_media)

        bg_candidate = staged.get("background_image")
        if not bg_candidate and staged.get("background_image_path"):
            bg_candidate = staged.get("background_image_path")
        if bg_candidate:
            staged["background_image"] = stage_path_value(bg_candidate)

        return staged, stage_dir

    def render(
        self,
        *,
        job: ContentJob,
        template: ConceptTemplateRecord,
        props: Mapping[str, Any],
        output_path: Path,
        frame_range: str | None = None,
    ) -> RenderResult:
        if not self.renderer_dir.is_dir():
            raise RenderError(f"Remotion renderer dizini bulunamadı: {self.renderer_dir}")

        npx_bin = self._resolve_npx()
        manifest = parse_template_manifest(template)
        composition_id = manifest.renderer_composition_id
        job_id_num = job.id or 0
        start = time.monotonic()

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_output = output_path.parent / (
            f".tmp_render_{job_id_num}_{uuid4().hex[:8]}{output_path.suffix}"
        )

        props_to_stage = dict(props)
        if not props_to_stage.get("background_image"):
            job_bg = getattr(job, "background_image_path", None)
            if isinstance(job_bg, str) and job_bg.strip():
                props_to_stage["background_image"] = job_bg.strip()
        staged_props, stage_dir = self._stage_job_assets(job_id_num, props_to_stage)
        tmp_props_path: Path | None = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".json",
                prefix=f"remotion_props_{job_id_num}_",
                encoding="utf-8",
                delete=False,
            ) as tmp_file:
                json.dump(staged_props, tmp_file, ensure_ascii=False)
                tmp_props_path = Path(tmp_file.name)

            is_still = template.media_type in (MediaType.POST, MediaType.STATIC_STORY)
            if is_still:
                cmd = [
                    npx_bin,
                    "remotion",
                    "still",
                    "src/index.ts",
                    composition_id,
                    str(tmp_output),
                    "--image-format=jpeg",
                    "--jpeg-quality=95",
                    f"--props={tmp_props_path}",
                ]
            else:
                cmd = [
                    npx_bin,
                    "remotion",
                    "render",
                    "src/index.ts",
                    composition_id,
                    str(tmp_output),
                    "--codec=h264",
                    "--audio-codec=aac",
                    f"--props={tmp_props_path}",
                ]
                if frame_range:
                    cmd.append(f"--frames={frame_range}")

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(self.renderer_dir),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired as exc:
                raise RenderError(
                    f"Remotion render zaman aşımına uğradı ({self.timeout_seconds}s): "
                    f"composition={composition_id}"
                ) from exc
            except OSError as exc:
                raise RenderError(
                    f"Remotion alt süreci başlatılamadı: {exc}"
                ) from exc

            if proc.returncode != 0:
                stderr_tail = (proc.stderr or "").strip()[-800:]
                stdout_tail = (proc.stdout or "").strip()[-400:]
                details = stderr_tail or stdout_tail or "Bilinmeyen Remotion hatası"
                raise RenderError(
                    f"Remotion render başarısız (kod={proc.returncode}, "
                    f"composition={composition_id}): {details}"
                )

            if not tmp_output.is_file() or tmp_output.stat().st_size == 0:
                raise RenderError(
                    f"Remotion çıktı dosyası oluşturulamadı veya boş: {tmp_output}"
                )

            os.replace(tmp_output, output_path)
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
            if tmp_props_path is not None:
                tmp_props_path.unlink(missing_ok=True)
            if tmp_output.exists():
                tmp_output.unlink(missing_ok=True)

        duration_ms = max(1, int((time.monotonic() - start) * 1000))
        return RenderResult(
            job_id=job_id_num,
            output_media_path=output_path,
            composition_id=composition_id,
            media_type=template.media_type,
            duration_ms=duration_ms,
        )

    def render_still_frame(
        self,
        *,
        job: ContentJob,
        template: ConceptTemplateRecord,
        props: Mapping[str, Any],
        output_path: Path,
        frame: int = 0,
    ) -> Path:
        """Remotion `still` CLI ile tek kare JPEG poster/önizleme üretir."""
        if not self.renderer_dir.is_dir():
            raise RenderError(f"Remotion renderer dizini bulunamadı: {self.renderer_dir}")

        npx_bin = self._resolve_npx()
        manifest = parse_template_manifest(template)
        composition_id = manifest.renderer_composition_id
        job_id_num = job.id or 0

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_output = output_path.parent / (
            f".tmp_still_{job_id_num}_{uuid4().hex[:8]}.jpg"
        )
        props_to_stage = dict(props)
        if not props_to_stage.get("background_image"):
            job_bg = getattr(job, "background_image_path", None)
            if isinstance(job_bg, str) and job_bg.strip():
                props_to_stage["background_image"] = job_bg.strip()
        staged_props, stage_dir = self._stage_job_assets(job_id_num, props_to_stage)
        tmp_props_path: Path | None = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".json",
                prefix=f"remotion_still_props_{job_id_num}_",
                encoding="utf-8",
                delete=False,
            ) as tmp_file:
                json.dump(staged_props, tmp_file, ensure_ascii=False)
                tmp_props_path = Path(tmp_file.name)

            cmd = [
                npx_bin,
                "remotion",
                "still",
                "src/index.ts",
                composition_id,
                str(tmp_output),
                f"--frame={max(0, int(frame))}",
                "--image-format=jpeg",
                "--jpeg-quality=92",
                f"--props={tmp_props_path}",
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(self.renderer_dir),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired as exc:
                raise RenderError(
                    f"Remotion still zaman aşımına uğradı ({self.timeout_seconds}s): "
                    f"composition={composition_id}"
                ) from exc
            except OSError as exc:
                raise RenderError(f"Remotion alt süreci başlatılamadı: {exc}") from exc

            if proc.returncode != 0:
                stderr_tail = (proc.stderr or "").strip()[-800:]
                stdout_tail = (proc.stdout or "").strip()[-400:]
                details = stderr_tail or stdout_tail or "Bilinmeyen Remotion still hatası"
                raise RenderError(
                    f"Remotion still başarısız (kod={proc.returncode}, "
                    f"composition={composition_id}): {details}"
                )

            if not tmp_output.is_file() or tmp_output.stat().st_size == 0:
                raise RenderError(
                    f"Remotion poster dosyası oluşturulamadı veya boş: {tmp_output}"
                )
            os.replace(tmp_output, output_path)
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
            if tmp_props_path is not None:
                tmp_props_path.unlink(missing_ok=True)
            if tmp_output.exists():
                tmp_output.unlink(missing_ok=True)

        return output_path


class RenderWorker:
    """Tek tüketici thread üzerinde sıralı arka plan render kuyruğu yöneticisi."""

    def __init__(
        self,
        *,
        db_path: Path,
        renderer: RendererBackend,
        exports_dir: Path | None = None,
        publisher: LocalPanelPublisher | None = None,
        output_validator: Callable[[Path, MediaType], None] | None = None,
        settings: Settings | None = None,
        base_dir: Path = BASE_DIR,
        campaign_assets_dir: Path | None = None,
        backgrounds_dir: Path | None = None,
        style_references_dir: Path | None = STYLE_REFERENCES_DIR,
        templates_dir: Path | None = TEMPLATES_DIR,
        ai_drafts_dir: Path | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.renderer = renderer
        self.exports_dir = Path(exports_dir) if exports_dir is not None else EXPORTS_DIR
        self.publisher = publisher or LocalPanelPublisher(exports_dir=self.exports_dir)
        self.output_validator = output_validator
        self.settings = settings
        self.base_dir = Path(base_dir)
        self.campaign_assets_dir = (
            Path(campaign_assets_dir)
            if campaign_assets_dir is not None
            else DATA_DIR / "campaign_assets"
        )
        self.backgrounds_dir = Path(backgrounds_dir) if backgrounds_dir is not None else None
        self.style_references_dir = style_references_dir
        self.templates_dir = templates_dir
        self.ai_drafts_dir = ai_drafts_dir
        self._queue: queue.Queue[int | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()

    def _validate_output(self, file_path: Path, media_type: MediaType) -> None:
        if self.output_validator is not None:
            self.output_validator(file_path, media_type)
            return
        if media_type in (MediaType.POST, MediaType.STATIC_STORY):
            validate_rendered_output(file_path, media_type)
            return
        if isinstance(self.renderer, MockRenderer) and shutil.which("ffprobe") is None:
            if not file_path.is_file() or b"ftyp" not in file_path.read_bytes()[:32]:
                raise RenderError(f"Geçersiz MP4 çıktısı: {file_path}")
            return
        validate_rendered_output(file_path, media_type)

    def start(self) -> None:
        """Arka plan tüketici thread'ini başlatır ve bekleyen kuyruk işlerini yeniden besler."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._requeue_pending_jobs()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="render-worker",
                daemon=True,
            )
            self._thread.start()

    def _requeue_pending_jobs(self) -> int:
        """Henüz render'a başlanmamış RENDER_KUYRUKTA işlerini DB'den kuyruğa besler."""
        if not self.db_path.is_file():
            return 0
        conn = get_connection(self.db_path)
        try:
            table_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'content_jobs'"
            ).fetchone()
            if table_exists is None:
                return 0
            rows = conn.execute(
                """
                SELECT id
                FROM content_jobs
                WHERE status = ? AND render_started_at IS NULL
                ORDER BY id ASC
                """,
                (JobStatus.RENDER_KUYRUKTA.value,),
            ).fetchall()
            requeued = 0
            for row in rows:
                self._queue.put(int(row["id"]))
                requeued += 1
            return requeued
        finally:
            conn.close()

    def stop(self, *, wait: bool = True, timeout: float | None = 10.0) -> None:
        """Tüketici thread'ine durma sinyali gönderir."""
        self._stop_event.set()
        self._queue.put(None)
        if wait and self._thread is not None:
            self._thread.join(timeout=timeout)

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Kuyruktaki tüm işlerin tamamlanmasını bekler."""
        if timeout is None:
            self._queue.join()
            return True

        deadline = time.monotonic() + timeout
        while True:
            if self._queue.unfinished_tasks == 0:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            item = self._queue.get()
            try:
                if item is None:
                    return
                self.process_job(item)
            except RenderError as exc:
                logger.warning("Render kuyruğu işi atlandı (job_id=%s): %s", item, exc)
            finally:
                self._queue.task_done()

    def enqueue_job(
        self,
        conn: sqlite3.Connection,
        job_id: int,
        *,
        by_operator: bool = True,
        now: datetime | None = None,
    ) -> ContentJob:
        """İşi RENDER_KUYRUKTA durumuna alır ve kuyruğa ekler."""
        row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            raise RenderError(f"Kuyruğa alınacak iş bulunamadı (job_id={job_id}).")

        job = ContentJob.from_row(row)
        batch_row = conn.execute(
            "SELECT * FROM campaign_batches WHERE id = ?",
            (job.batch_id,),
        ).fetchone()
        if batch_row is not None:
            batch = CampaignBatch.from_row(batch_row)
            assign_background_for_job(
                conn,
                job_id=job_id,
                concept_code=batch.concept_code,
                shared_params=batch.shared_params,
                generated_props=job.generated_props,
            )
        timestamp = now or datetime.now(timezone.utc)

        if job.status != JobStatus.RENDER_KUYRUKTA:
            updated = job.transition_to(
                JobStatus.RENDER_KUYRUKTA,
                by_operator=by_operator,
                note="Render kuyruğuna alındı.",
                now=timestamp,
            ).model_copy(
                update={
                    "error_message": None,
                    "error_log": None,
                    "render_started_at": None,
                }
            )
            # Yeni (operatör tetikli) render döngüsü: QA kurtarma hakkı sıfırlanır.
            with conn:
                conn.execute(
                    "UPDATE content_jobs SET visual_qa_status = NULL,"
                    " visual_qa_report_json = NULL, visual_qa_retry_count = 0 WHERE id = ?",
                    (job_id,),
                )
            _persist_render_job(
                conn,
                updated,
                from_status=job.status,
                actor="operator" if by_operator else "system",
                note="Render kuyruğuna alındı.",
            )
        else:
            updated = job

        self._queue.put(job_id)
        return updated

    def _run_visual_qa_gate(
        self,
        conn: sqlite3.Connection,
        *,
        job_id: int,
        batch: CampaignBatch,
        branch: BranchAccount,
        template: ConceptTemplateRecord,
        manifest: Any,
        profile_extension: str,
        target_path: Path,
    ) -> None:
        """Render sonrası piksel QA çalıştırır; uyumsuz zeminde en fazla 1 kez kurtarma render'ı yapar."""
        row = conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return
        job = ContentJob.from_row(row)
        variant = _extract_explicit_design_variant(job.layout_overrides_json)
        agency_mode: str | None = None
        engine_mode: str | None = None
        free_layout: dict[str, Any] | None = None
        effective_bg_path: str | None = job.background_image_path
        if is_agency_poster_template(batch.concept_code, manifest, template):
            ov_obj: dict[str, Any] = {}
            try:
                loaded_ov = json.loads(job.layout_overrides_json or "{}")
                if isinstance(loaded_ov, dict):
                    ov_obj = loaded_ov
            except json.JSONDecodeError:
                ov_obj = {}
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
            engine_mode, agency_mode = resolve_agency_modes(
                effective_shared,
                ov_obj,
                recipe=getattr(template, "recipe", None),
            )
            if isinstance(ov_obj.get("freeLayout"), dict):
                free_layout = ov_obj["freeLayout"]
            if not (effective_bg_path or "").strip():
                effective_bg_path = extract_manual_background_value(
                    effective_shared, job.generated_props
                )

        if template.media_type in (MediaType.REELS, MediaType.VIDEO_STORY):
            reels_frames: list[tuple[str, Path]] = []
            tmp_frames_dir: Path | None = None
            report = check_job_media(target_path, template.media_type.value, None)
            if report["status"] == "FAIL" and any(
                i.get("code") == "REELS_FRAME_EXTRACTION_FAILED"
                for i in report.get("issues") or []
            ):
                # ffmpeg yoksa veya çözümleyemediyse Remotion render_still_frame ile orta & outro karesi üret
                try:
                    tmp_frames_dir = Path(tempfile.mkdtemp(prefix=f"reels_qa_{job_id}_"))
                    overrides = parse_layout_overrides(job.layout_overrides_json)
                    still_props = _build_render_props(
                        job,
                        batch,
                        branch,
                        background_image_path=job.background_image_path,
                        layout_overrides=overrides,
                        template=template,
                    )
                    total_frames = int(
                        (still_props.get("shared_params") or {}).get("duration_frames")
                        or getattr(manifest, "duration_frames", 180)
                        or 180
                    )
                    mid_frame = max(1, int(total_frames * 0.45))
                    outro_frame = max(mid_frame + 1, int(total_frames * 0.88))
                    for lbl, frm in (("reels_mid", mid_frame), ("reels_outro", outro_frame)):
                        out_jpg = tmp_frames_dir / f"{lbl}.jpg"
                        self.renderer.render_still_frame(
                            job=job,
                            template=template,
                            props=still_props,
                            output_path=out_jpg,
                            frame=frm,
                        )
                        if out_jpg.is_file() and out_jpg.stat().st_size > 0:
                            reels_frames.append((lbl, out_jpg))
                    if reels_frames:
                        report = check_job_media(
                            target_path,
                            template.media_type.value,
                            None,
                            reels_frames=reels_frames,
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Reels still QA karesi üretilemedi (job_id=%s): %s", job_id, exc)
                finally:
                    if tmp_frames_dir is not None:
                        shutil.rmtree(tmp_frames_dir, ignore_errors=True)
            persist_report(conn, job_id, report)
            return

        require_background = engine_mode in ("ai_full_art", "vision_layout")
        report = check_job_media(
            target_path,
            template.media_type.value,
            variant,
            background_path=effective_bg_path,
            agency_mode=agency_mode,
            free_layout=free_layout,
            require_background=require_background,
            engine_mode=engine_mode,
            base_dir=self.base_dir,
        )

        # Canlı Gemini sağlayıcısında ai_full_art çıktısı için render sonrası 1 hafif otomatik Vision QA çalıştır
        # logo_only modunda aynı ana görseli paylaşan kardeş işler ilk Vision QA raporunu yeniden kullanır
        active_settings = self.settings or get_settings()
        is_logo_only = getattr(batch, "branch_mode", "branch_varied") == "logo_only"
        if (
            agency_mode == "ai_full_art"
            and active_settings.llm_provider == "gemini"
            and report.get("status") != "FAIL"
        ):
            try:
                pixel_report = report
                cached_hit = (
                    find_cached_batch_vision_report(
                        conn,
                        batch_id=batch.id,
                        background_image_path=effective_bg_path,
                        exclude_job_id=job_id,
                    )
                    if (is_logo_only and batch.id and effective_bg_path)
                    else None
                )
                if cached_hit is not None:
                    cached_job_id, cached_report = cached_hit
                    report = build_reused_vision_report(
                        cached_report,
                        pixel_report,
                        source_job_id=cached_job_id,
                    )
                else:
                    expected_headline = str(
                        (job.text_fields or {}).get("headline")
                        or (batch.shared_params or {}).get("shared_headline")
                        or ""
                    ).strip() or None
                    vision_report = run_vision_check(
                        target_path,
                        variant,
                        agency_mode="ai_full_art",
                        expected_headline=expected_headline,
                        settings=active_settings,
                    )
                    vision_report["local_pixel_status"] = pixel_report.get("status")
                    vision_report["local_pixel_metrics"] = dict(pixel_report.get("metrics") or {})
                    report = vision_report
            except Exception as v_exc:  # noqa: BLE001 - Vision hatası render'ı çökertmez
                logger.warning("Otomatik ai_full_art Vision QA atlandı (job_id=%s): %s", job_id, v_exc)

        persist_report(conn, job_id, report)

        if report["status"] != "FAIL" or job.visual_qa_retry_count != 0:
            return
        mismatch = any(i.get("code") == "BACKGROUND_VARIANT_MISMATCH" for i in report["issues"])
        if not mismatch or variant is None:
            return

        new_bg = pick_next_background(
            conn, batch.concept_code, job_id=job_id, design_variant=variant
        )
        if new_bg is None or not is_background_compatible_with_variant(new_bg, variant):
            return

        synced = sync_layout_overrides_with_background(job.layout_overrides_json, new_bg)
        with conn:
            conn.execute(
                "UPDATE content_jobs SET background_image_path = ?, layout_overrides_json = ?,"
                " visual_qa_retry_count = 1 WHERE id = ?",
                (str(new_bg), synced or job.layout_overrides_json, job_id),
            )

        # Tek seferlik yeniden render (döngü yok: retry_count artık 1).
        row = conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
        job = ContentJob.from_row(row)
        try:
            overrides = parse_layout_overrides(job.layout_overrides_json)
            props = _build_render_props(
                job,
                batch,
                branch,
                background_image_path=str(new_bg),
                layout_overrides=overrides,
                template=template,
            )
            staged = target_path.parent / (
                f".tmp_qa_{job_id}_{uuid4().hex[:8]}.{profile_extension}"
            )
            try:
                self.renderer.render(
                    job=job, template=template, props=props, output_path=staged
                )
                self._validate_output(staged, template.media_type)
                os.replace(staged, target_path)
            finally:
                if staged.exists():
                    staged.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001 - kurtarma hatası işi çökertmez
            logger.warning("Visual QA kurtarma render'ı başarısız (job_id=%s): %s", job_id, exc)
            return

        second = check_job_media(
            target_path,
            template.media_type.value,
            variant,
            background_path=str(new_bg),
        )
        persist_report(conn, job_id, second, retry_count=1)

    def process_job(
        self,
        job_id: int,
        *,
        now: datetime | None = None,
    ) -> ContentJob:
        """Tek bir render işini izole biçimde yürütür; hata yalnız bu işi HATA yapar."""
        conn = get_connection(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM content_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise RenderError(f"İş bulunamadı (job_id={job_id}).")

            job = ContentJob.from_row(row)
            timestamp = now or datetime.now(timezone.utc)

            try:
                batch_row = conn.execute(
                    "SELECT * FROM campaign_batches WHERE id = ?",
                    (job.batch_id,),
                ).fetchone()
                if batch_row is None:
                    raise RenderError(f"Kampanya partisi bulunamadı (batch_id={job.batch_id}).")

                batch = CampaignBatch.from_row(batch_row)
                branch = get_branch(conn, job.branch_id)
                template = get_template(conn, batch.concept_code)
                manifest = parse_template_manifest(template)
                profile = get_output_profile(template.media_type)
                try:
                    layout_overrides = parse_layout_overrides(job.layout_overrides_json)
                except (ValueError, ValidationError) as exc:
                    raise RenderError(
                        f"Geçersiz layout_overrides_json verisi; render iptal edildi: {exc}"
                    ) from exc

                if is_agency_poster_template(batch.concept_code, manifest, template):
                    base_shared = (
                        job.generated_props.get("shared_params")
                        if isinstance(job.generated_props.get("shared_params"), Mapping)
                        else batch.shared_params
                    )
                    effective_shared = _merge_recipe_defaults_into_shared_params(
                        base_shared,
                        getattr(template, "recipe", None),
                        render_engine=getattr(template, "render_engine", None),
                        media_type=getattr(template, "media_type", None),
                    )
                    agency_engine_mode, _ = resolve_agency_modes(
                        effective_shared,
                        job.layout_overrides_json,
                        recipe=getattr(template, "recipe", None),
                    )
                    if agency_engine_mode in ("ai_full_art", "vision_layout"):
                        background_image_path = ensure_agency_job_background(
                            conn,
                            job=job,
                            batch=batch,
                            branch=branch,
                            template=template,
                            manifest=manifest,
                            settings=self.settings,
                            base_dir=self.base_dir,
                            campaign_assets_dir=self.campaign_assets_dir,
                            backgrounds_dir=self.backgrounds_dir,
                            style_references_dir=self.style_references_dir,
                            templates_dir=self.templates_dir,
                            ai_drafts_dir=self.ai_drafts_dir,
                        )
                        if not background_image_path or not _is_valid_background_ref(
                            background_image_path, base_dir=self.base_dir
                        ):
                            raise RenderError(
                                f"Arka plan/afiş görseli eksik veya yüklenemedi (mod: {agency_engine_mode}). "
                                "Düz lacivert ekranla sessiz render engellendi; lütfen AI görsel üretimini "
                                "kontrol edin veya hazır bir arka plan/afiş görseli yükleyin."
                            )
                        # ensure_agency_job_background layout_overrides_json/background_image_path güncellemiş olabilir
                        refreshed_job_row = conn.execute(
                            "SELECT * FROM content_jobs WHERE id = ?",
                            (job.id or job_id,),
                        ).fetchone()
                        if refreshed_job_row is not None:
                            job = ContentJob.from_row(refreshed_job_row)
                            layout_overrides = parse_layout_overrides(job.layout_overrides_json)
                    else:
                        explicit_bg = (
                            job.background_image_path.strip()
                            if isinstance(job.background_image_path, str)
                            and job.background_image_path.strip()
                            else None
                        )
                        background_image_path = explicit_bg or assign_background_for_job(
                            conn,
                            job_id=job.id or job_id,
                            concept_code=batch.concept_code,
                            shared_params=batch.shared_params,
                            generated_props=job.generated_props,
                            backgrounds_dir=self.backgrounds_dir,
                        )
                else:
                    explicit_bg = (
                        job.background_image_path.strip()
                        if isinstance(job.background_image_path, str)
                        and job.background_image_path.strip()
                        else None
                    )
                    shared_bg: str | None = None
                    if (
                        not explicit_bg
                        and getattr(batch, "branch_mode", "branch_varied") == "logo_only"
                        and batch.id
                    ):
                        shared_hit = _find_shared_batch_background(
                            conn,
                            batch_id=batch.id,
                            exclude_job_id=job.id or job_id,
                            base_dir=self.base_dir,
                        )
                        if shared_hit is not None:
                            shared_bg = shared_hit[0]
                            with conn:
                                conn.execute(
                                    "UPDATE content_jobs SET background_image_path = ? WHERE id = ?",
                                    (shared_bg, job.id or job_id),
                                )
                    background_image_path = (
                        explicit_bg
                        or shared_bg
                        or assign_background_for_job(
                            conn,
                            job_id=job.id or job_id,
                            concept_code=batch.concept_code,
                            shared_params=batch.shared_params,
                            generated_props=job.generated_props,
                            backgrounds_dir=self.backgrounds_dir,
                        )
                    )
                job_export_dir = build_job_export_dir(
                    self.exports_dir,
                    batch.target_date,
                    branch.slug,
                    template.code,
                    job.id or job_id,
                )
                target_path = job_export_dir / f"{template.code}.{profile.extension}"

                render_props = _build_render_props(
                    job,
                    batch,
                    branch,
                    background_image_path=background_image_path,
                    layout_overrides=layout_overrides,
                    template=template,
                    base_dir=self.base_dir,
                )
                overflow_errors = validate_job_text_fit(
                    manifest,
                    render_props.get("text_fields", {}),
                )
                if overflow_errors:
                    raise RenderError(
                        "Render iptal edildi - metin sığmıyor: "
                        + " | ".join(overflow_errors)
                    )

                job_export_dir.mkdir(parents=True, exist_ok=True)
                for stale_tmp in job_export_dir.glob(".tmp_*"):
                    if stale_tmp.is_file():
                        stale_tmp.unlink(missing_ok=True)

                started_at = datetime.now(timezone.utc) if now is None else timestamp
                with conn:
                    conn.execute(
                        "UPDATE content_jobs SET render_started_at = ?, updated_at = ? WHERE id = ?",
                        (started_at.isoformat(), started_at.isoformat(), job.id),
                    )
                job = job.model_copy(update={"render_started_at": started_at})

                staged_output = job_export_dir / (
                    f".tmp_stage_{job.id or job_id}_{uuid4().hex[:8]}.{profile.extension}"
                )
                try:
                    self.renderer.render(
                        job=job,
                        template=template,
                        props=render_props,
                        output_path=staged_output,
                    )
                    self._validate_output(staged_output, template.media_type)
                    if job.revision >= 1:
                        _archive_previous_revision(
                            job_export_dir,
                            prev_revision=job.revision,
                            media_path=target_path,
                        )
                    os.replace(staged_output, target_path)
                finally:
                    if staged_output.exists():
                        staged_output.unlink(missing_ok=True)

                updated_job = job.transition_to(
                    JobStatus.RENDER_EDILDI,
                    note="Render tamamlandı.",
                    now=timestamp,
                ).model_copy(
                    update={
                        "revision": job.revision + 1,
                        "output_media_path": str(target_path),
                        "render_started_at": None,
                        "error_message": None,
                        "error_log": None,
                    }
                )
                _persist_render_job(
                    conn,
                    updated_job,
                    from_status=job.status,
                    actor="system",
                    note="Render tamamlandı.",
                )

                self.publisher.deliver(
                    updated_job,
                    branch,
                    template,
                    target_date=batch.target_date,
                    conn=conn,
                    now=timestamp,
                )
                if template.media_type in (MediaType.POST, MediaType.REELS, MediaType.VIDEO_STORY) and getattr(
                    self.renderer, "produces_real_media", True
                ):
                    try:
                        self._run_visual_qa_gate(
                            conn,
                            job_id=job_id,
                            batch=batch,
                            branch=branch,
                            template=template,
                            manifest=manifest,
                            profile_extension=profile.extension,
                            target_path=target_path,
                        )
                    except Exception as qa_exc:  # noqa: BLE001 - QA asla işi çökertmez
                        logger.warning("Visual QA kapısı atlandı (job_id=%s): %s", job_id, qa_exc)
                refreshed = conn.execute(
                    "SELECT * FROM content_jobs WHERE id = ?",
                    (job_id,),
                ).fetchone()
                return ContentJob.from_row(refreshed)
            except Exception as exc:
                err_msg = str(exc)
                transitioned = can_transition(job.status, JobStatus.HATA)
                if transitioned:
                    failed_job = job.transition_to(
                        JobStatus.HATA,
                        note=err_msg,
                        now=timestamp,
                    ).model_copy(update={"render_started_at": None})
                else:
                    failed_job = job.model_copy(
                        update={
                            "render_started_at": None,
                            "error_message": err_msg,
                            "error_log": err_msg,
                            "updated_at": timestamp,
                        }
                    )
                _persist_render_job(
                    conn,
                    failed_job,
                    from_status=job.status if transitioned else None,
                    actor="system",
                    note=err_msg if transitioned else None,
                )
                return failed_job
        finally:
            conn.close()


def _archive_previous_revision(
    job_export_dir: Path,
    *,
    prev_revision: int,
    media_path: Path,
) -> Path | None:
    """Önceki çıktıyı (medya, caption.txt, metadata.json) revisions/rev_XX/ altına kopyalar."""
    sources = [
        media_path,
        job_export_dir / "caption.txt",
        job_export_dir / "metadata.json",
    ]
    existing = [src for src in sources if src.is_file()]
    if not existing:
        return None
    archive_dir = job_export_dir / "revisions" / f"rev_{prev_revision:02d}"
    archive_dir.mkdir(parents=True, exist_ok=True)
    for src in existing:
        shutil.copy2(src, archive_dir / src.name)
    return archive_dir


def _merge_recipe_defaults_into_shared_params(
    shared_params: Mapping[str, Any],
    recipe: Mapping[str, Any] | None,
    *,
    render_engine: str | None = None,
    media_type: MediaType | None = None,
) -> dict[str, Any]:
    """Özel şablon reçete varsayılanlarını operatör girdilerini ezmeden shared_params'a ekler."""
    merged = dict(shared_params)
    if not isinstance(recipe, Mapping):
        return merged

    def _set_if_missing(key: str, value: Any) -> None:
        if value is None:
            return
        if key not in merged or merged.get(key) in (None, "", []):
            merged[key] = value

    engine_mode = recipe.get("engine_mode")
    _set_if_missing("engine_mode", engine_mode)

    is_post_engine = (
        render_engine == "AgencyPosterPost"
        or media_type == MediaType.POST
        or recipe.get("format") == "POST"
    )
    if is_post_engine and engine_mode:
        derived_agency_mode = "ai_full_art" if engine_mode == "ai_full_art" else "vision_layout"
        _set_if_missing("agency_mode", derived_agency_mode)

    _set_if_missing("headline_highlight", recipe.get("headline_highlight"))
    _set_if_missing("footer_style", recipe.get("footer_style"))
    if "lock_brand_palette" not in merged or merged.get("lock_brand_palette") is None:
        if recipe.get("lock_brand_palette") is not None:
            merged["lock_brand_palette"] = bool(recipe["lock_brand_palette"])
    _set_if_missing("art_preset", recipe.get("art_preset"))
    raw_refs = recipe.get("style_reference_ids")
    if isinstance(raw_refs, list) and raw_refs:
        _set_if_missing("style_reference_ids", list(raw_refs))
    raw_overlay = recipe.get("overlay_defaults")
    if isinstance(raw_overlay, Mapping) and "overlay_defaults" not in merged:
        merged["overlay_defaults"] = dict(raw_overlay)

    return merged


def _detect_agency_footer_is_light(
    bg_ref: str | None,
    *,
    base_dir: Path = BASE_DIR,
) -> bool | None:
    """Yerel arka plan/afiş görselinin alt %14 imza bölgesinin açık/parlak (ör. sarı/beyaz) olup olmadığını ölçer."""
    if not bg_ref or not isinstance(bg_ref, str):
        return None
    local_path = _resolve_readable_local_image(bg_ref, base_dir=base_dir)
    if local_path is None:
        return None
    try:
        from PIL import Image, ImageStat

        with Image.open(local_path) as img:
            width, height = img.size
            if width <= 0 or height <= 0:
                return None
            left = int(width * 0.08)
            right = max(left + 1, int(width * 0.92))
            top = int(height * 0.86)
            bottom = max(top + 1, height)
            footer_gray = img.crop((left, top, right, bottom)).convert("L")
            mean_luma = float(ImageStat.Stat(footer_gray).mean[0])
            if mean_luma >= 145.0:
                return True
            if mean_luma <= 115.0:
                return False
    except Exception:
        return None
    return None


def _build_render_props(
    job: ContentJob,
    batch: CampaignBatch,
    branch: BranchAccount,
    *,
    background_image_path: str | None = None,
    layout_overrides: LayoutOverrides | None = None,
    template: ConceptTemplateRecord | None = None,
    base_dir: Path = BASE_DIR,
) -> dict[str, Any]:
    base_props = copy.deepcopy(job.generated_props) if job.generated_props else {}
    shared_params = dict(base_props.get("shared_params") or dict(batch.shared_params))
    if template is not None and getattr(template, "recipe", None):
        shared_params = _merge_recipe_defaults_into_shared_params(
            shared_params,
            template.recipe,
            render_engine=getattr(template, "render_engine", None),
            media_type=getattr(template, "media_type", None),
        )
    text_fields = base_props.get("text_fields") or dict(job.text_fields)

    resolved_bg: str | None = None
    job_bg = (
        job.background_image_path.strip()
        if isinstance(job.background_image_path, str)
        and job.background_image_path.strip()
        else None
    )
    if job_bg:
        resolved_bg = job_bg
    elif isinstance(background_image_path, str) and background_image_path.strip():
        resolved_bg = background_image_path.strip()
    else:
        manual_bg = extract_manual_background_value(shared_params, base_props)
        if manual_bg:
            resolved_bg = manual_bg

    is_agency_tpl = bool(
        batch.concept_code == "agency_poster_post"
        or (template is not None and getattr(template, "render_engine", None) == "AgencyPosterPost")
    )
    detected_light_footer: bool | None = None
    if is_agency_tpl and resolved_bg:
        detected_light_footer = _detect_agency_footer_is_light(resolved_bg, base_dir=base_dir)
        if detected_light_footer is not None and not shared_params.get("background_tone"):
            shared_params["background_tone"] = "light" if detected_light_footer else "navy"

    brand_props = build_brand_props(branch, shared_params=shared_params)
    result: dict[str, Any] = {
        "shared_params": dict(shared_params),
        "text_fields": dict(text_fields),
        "brand_props": brand_props,
    }
    if resolved_bg:
        result["background_image"] = resolved_bg

    raw_ov_keys: set[str] = set()
    if job.layout_overrides_json:
        try:
            loaded_ov = json.loads(job.layout_overrides_json)
            if isinstance(loaded_ov, Mapping):
                raw_ov_keys = set(loaded_ov.keys())
        except json.JSONDecodeError:
            raw_ov_keys = set()

    ov_dict: dict[str, Any] = (
        layout_overrides.model_dump(mode="json", exclude_none=True)
        if layout_overrides is not None and not layout_overrides.is_empty
        else {}
    )
    if template is not None and isinstance(getattr(template, "recipe", None), Mapping):
        overlay_defaults = template.recipe.get("overlay_defaults")
        if isinstance(overlay_defaults, Mapping):
            theme_default = overlay_defaults.get("theme_variant")
            is_reels = (
                template.media_type == MediaType.REELS
                or template.recipe.get("format") == "REELS"
            )
            if (
                theme_default in ("navy", "yellow", "light")
                and "themeVariant" not in raw_ov_keys
                and (is_reels or bool(ov_dict))
            ):
                ov_dict.setdefault("version", 1)
                ov_dict["themeVariant"] = theme_default

    if (
        is_agency_tpl
        and detected_light_footer is not None
        and ov_dict.get("logoTone", "auto") == "auto"
    ):
        ov_dict.setdefault("version", 1)
        ov_dict["logoTone"] = "dark" if detected_light_footer else "light"

    if ov_dict:
        result["layout_overrides"] = ov_dict
    return result


def _persist_render_job(
    conn: sqlite3.Connection,
    job: ContentJob,
    *,
    from_status: JobStatus | None = None,
    actor: str = "system",
    note: str | None = None,
) -> None:
    timestamp = job.updated_at or datetime.now(timezone.utc)
    timestamp_iso = timestamp.isoformat()
    render_started_iso = job.render_started_at.isoformat() if job.render_started_at else None
    history_payload = [entry.model_dump(mode="json") for entry in job.status_history]
    with conn:
        conn.execute(
            """
            UPDATE content_jobs
            SET status = ?,
                revision = ?,
                output_media_path = ?,
                render_started_at = ?,
                error_message = ?,
                error_log = ?,
                status_history = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                job.status.value,
                job.revision,
                job.output_media_path,
                render_started_iso,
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
