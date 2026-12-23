"""Konsept bazlı tekrarsız rastgele arka plan görseli havuzu servisi."""

from __future__ import annotations

import json
import random
import re
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, TypedDict

from app import config as app_config
from app.db.models import DesignVariant, LogoToneOverride, ThemeVariant

SelectionSource = Literal["auto", "manual_pool", "stock"]
VALID_SELECTION_SOURCES: frozenset[str] = frozenset({"auto", "manual_pool", "stock"})

VALID_BACKGROUND_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp"}
)

_PRESET_FILENAME_RE = re.compile(
    r"^(top|split|center|bottom)_(navy|light|yellow)_[^.\\/]+\.[^.\\/]+$",
    re.IGNORECASE,
)
_PREFIX_TO_DESIGN: dict[str, DesignVariant] = {
    "top": "top_hero",
    "split": "split_left",
    "center": "center_stage",
    "bottom": "bottom_band",
}
_THEME_TO_PRESET: dict[str, tuple[ThemeVariant, LogoToneOverride]] = {
    "navy": ("navy", "light"),
    "light": ("light", "dark"),
    "yellow": ("yellow", "dark"),
}


class BackgroundPreset(TypedDict):
    """Dosya adından otomatik çıkarılan tasarım önayarları."""

    designVariant: DesignVariant
    themeVariant: ThemeVariant
    logoTone: LogoToneOverride


def parse_background_preset(filename: str | Path | None) -> BackgroundPreset | None:
    """`{prefix}_{theme}_{index}.ext` kalıbındaki dosya adından tasarım önayarı çıkarır."""
    if filename is None:
        return None
    raw_name = Path(str(filename).strip()).name
    if not raw_name:
        return None
    match = _PRESET_FILENAME_RE.match(raw_name)
    if match is None:
        return None
    prefix_key = match.group(1).lower()
    theme_key = match.group(2).lower()
    design_variant = _PREFIX_TO_DESIGN[prefix_key]
    theme_variant, logo_tone = _THEME_TO_PRESET[theme_key]
    return {
        "designVariant": design_variant,
        "themeVariant": theme_variant,
        "logoTone": logo_tone,
    }


def is_background_compatible_with_variant(
    filename: str | Path | None,
    design_variant: DesignVariant | None,
) -> bool:
    """Arka plan dosya önayarının hedef designVariant ile uyumlu olup olmadığını döndürür."""
    if design_variant is None:
        return True
    preset = parse_background_preset(filename)
    if preset is None:
        return True
    return preset["designVariant"] == design_variant


def sync_layout_overrides_with_background(
    existing_overrides_json: str | None,
    background_path: str | Path | None,
) -> str | None:
    """Seçilen arka plan önayarına göre layout_overrides_json değerini senkronize eder."""
    preset = parse_background_preset(background_path)
    if preset is None:
        return None
    base: dict[str, Any] = {}
    if isinstance(existing_overrides_json, str) and existing_overrides_json.strip():
        try:
            loaded = json.loads(existing_overrides_json)
            if isinstance(loaded, dict):
                base = loaded
        except json.JSONDecodeError:
            base = {}
    merged: dict[str, Any] = {
        **base,
        "version": 1,
        "designVariant": preset["designVariant"],
        "themeVariant": preset["themeVariant"],
        "logoTone": preset["logoTone"],
        "overlayMode": base.get("overlayMode") or "clean",
    }
    return json.dumps(merged, ensure_ascii=False)


def order_pool_for_batch(paths: list[Path]) -> list[Path]:
    """Havuz görsellerini ardışık aynı designVariant gelmeyecek şekilde sıralar."""
    if len(paths) <= 1:
        return list(paths)

    groups: dict[str | None, list[Path]] = {}
    for p in paths:
        preset = parse_background_preset(p.name)
        key = preset["designVariant"] if preset is not None else None
        groups.setdefault(key, []).append(p)

    ordered: list[Path] = []
    last_key: str | None = "__init__"
    total = len(paths)
    for _ in range(total):
        candidates = [
            (k, items) for k, items in groups.items() if items and k != last_key
        ]
        if not candidates:
            candidates = [(k, items) for k, items in groups.items() if items]
        chosen_key, chosen_items = max(candidates, key=lambda pair: len(pair[1]))
        ordered.append(chosen_items.pop(0))
        last_key = chosen_key
    return ordered
_MANUAL_BACKGROUND_KEYS: tuple[str, ...] = (
    "base_image_path",
    "background_image",
    "background_image_path",
    "background_asset_path",
)
_DEFAULT_BACKGROUNDS_DIR: Path = app_config.BACKGROUNDS_DIR
BACKGROUNDS_DIR: Path = app_config.BACKGROUNDS_DIR


def _resolve_backgrounds_dir(backgrounds_dir: Path | None = None) -> Path:
    if backgrounds_dir is not None:
        return Path(backgrounds_dir)
    if BACKGROUNDS_DIR != _DEFAULT_BACKGROUNDS_DIR:
        return Path(BACKGROUNDS_DIR)
    return Path(app_config.BACKGROUNDS_DIR)


def _concept_background_dir(
    concept_code: str,
    backgrounds_dir: Path | None = None,
) -> Path | None:
    cleaned = str(concept_code or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        return None
    return _resolve_backgrounds_dir(backgrounds_dir) / cleaned


def ensure_background_dirs(
    concept_codes: Iterable[str],
    *,
    backgrounds_dir: Path | None = None,
) -> list[Path]:
    """Her geçerli konsept kodu için arka plan havuzu klasörünü oluşturur."""
    ensured: list[Path] = []
    for concept_code in concept_codes:
        concept_dir = _concept_background_dir(concept_code, backgrounds_dir)
        if concept_dir is None:
            continue
        concept_dir.mkdir(parents=True, exist_ok=True)
        ensured.append(concept_dir)
    return ensured


def _has_non_empty_string(mapping: Mapping[str, Any] | None) -> bool:
    if not isinstance(mapping, Mapping):
        return False
    for key in _MANUAL_BACKGROUND_KEYS:
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return True
    return False


def has_manual_background_image(
    shared_params: Mapping[str, Any] | None = None,
    generated_props: Mapping[str, Any] | None = None,
) -> bool:
    """Operatör tarafından manuel arka plan görseli sağlanıp sağlanmadığını döndürür."""
    if _has_non_empty_string(shared_params):
        return True
    if _has_non_empty_string(generated_props):
        return True
    if isinstance(generated_props, Mapping):
        nested_shared = generated_props.get("shared_params")
        if _has_non_empty_string(nested_shared):
            return True
    return False


def list_concept_backgrounds(
    concept_code: str,
    *,
    backgrounds_dir: Path | None = None,
) -> list[Path]:
    """Konsept havuzundaki geçerli görsel dosyalarını kullanım kaydı yazmadan sıralı döndürür."""
    concept_dir = _concept_background_dir(concept_code, backgrounds_dir)
    if concept_dir is None or not concept_dir.is_dir():
        return []

    return [
        entry.resolve()
        for entry in sorted(concept_dir.iterdir(), key=lambda p: p.name)
        if entry.is_file() and entry.suffix.lower() in VALID_BACKGROUND_EXTENSIONS
    ]


def bind_manual_background_for_job(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    concept_code: str,
    image_path: Path | str,
    selection_source: SelectionSource = "manual_pool",
    backgrounds_dir: Path | None = None,
) -> Path:
    """İşin aktif döngü kullanımını güncelleyerek manuel/stok görseli bağlar."""
    if selection_source not in VALID_SELECTION_SOURCES:
        raise ValueError(
            f"Geçersiz selection_source değeri: '{selection_source}'."
        )

    concept_dir = _concept_background_dir(concept_code, backgrounds_dir)
    if concept_dir is None:
        raise ValueError(f"Geçersiz konsept kodu: '{concept_code}'.")
    concept_dir_resolved = concept_dir.resolve()

    raw_str = str(image_path).strip() if image_path is not None else ""
    if not raw_str:
        raise ValueError("Görsel yolu boş olamaz.")

    raw_path = Path(raw_str)
    if raw_path.is_absolute():
        resolved_target = raw_path.resolve()
    elif len(raw_path.parts) == 1:
        resolved_target = (concept_dir_resolved / raw_path.name).resolve()
    else:
        resolved_target = raw_path.resolve()

    if (
        not resolved_target.is_relative_to(concept_dir_resolved)
        or resolved_target.parent != concept_dir_resolved
    ):
        raise ValueError(
            f"Görsel dosyası konsept havuzu dışında olamaz: '{resolved_target}'."
        )
    if not resolved_target.is_file():
        raise FileNotFoundError(
            f"Seçilen arka plan görseli bulunamadı: '{resolved_target}'."
        )
    if resolved_target.suffix.lower() not in VALID_BACKGROUND_EXTENSIONS:
        raise ValueError(
            f"Desteklenmeyen görsel uzantısı: '{resolved_target.suffix}'."
        )

    max_row = conn.execute(
        "SELECT MAX(cycle_number) FROM background_asset_usage WHERE concept_code = ?",
        (concept_code,),
    ).fetchone()
    max_cycle = max_row[0] if max_row is not None else None
    active_cycle = int(max_cycle) if max_cycle is not None else 1

    used_at = datetime.now(timezone.utc).isoformat()
    delete_sql = """
        DELETE FROM background_asset_usage
        WHERE concept_code = ? AND cycle_number = ? AND job_id = ?
    """
    insert_sql = """
        INSERT INTO background_asset_usage (
            concept_code, filename, cycle_number, job_id, used_at, selection_source
        ) VALUES (?, ?, ?, ?, ?, ?)
    """
    update_sql = "UPDATE content_jobs SET background_image_path = ? WHERE id = ?"

    def _apply() -> None:
        conn.execute(delete_sql, (concept_code, active_cycle, job_id))
        conn.execute(
            insert_sql,
            (
                concept_code,
                resolved_target.name,
                active_cycle,
                job_id,
                used_at,
                selection_source,
            ),
        )
        conn.execute(update_sql, (str(resolved_target), job_id))

    if conn.in_transaction:
        _apply()
    else:
        with conn:
            _apply()

    return resolved_target


def pick_next_background(
    conn: sqlite3.Connection,
    concept_code: str,
    job_id: int | None = None,
    rng: random.Random | None = None,
    *,
    backgrounds_dir: Path | None = None,
    design_variant: DesignVariant | None = None,
) -> Path | None:
    """Konsept havuzundan mevcut döngüde kullanılmamış rastgele bir arka plan seçer."""
    concept_dir = _concept_background_dir(concept_code, backgrounds_dir)
    if concept_dir is None or not concept_dir.is_dir():
        return None

    files_by_name: dict[str, Path] = {}
    for entry in sorted(concept_dir.iterdir(), key=lambda p: p.name):
        if entry.is_file() and entry.suffix.lower() in VALID_BACKGROUND_EXTENSIONS:
            files_by_name[entry.name] = entry

    all_filenames = list(files_by_name.keys())
    if design_variant is not None:
        exact_prefixed = [
            name
            for name in all_filenames
            if (preset := parse_background_preset(name)) is not None
            and preset["designVariant"] == design_variant
        ]
        if exact_prefixed:
            all_filenames = exact_prefixed
        else:
            all_filenames = [
                name
                for name in all_filenames
                if is_background_compatible_with_variant(name, design_variant)
            ]
    if not all_filenames:
        return None

    max_row = conn.execute(
        "SELECT MAX(cycle_number) FROM background_asset_usage WHERE concept_code = ?",
        (concept_code,),
    ).fetchone()
    max_cycle = max_row[0] if max_row is not None else None

    if max_cycle is None:
        current_cycle = 1
        used_in_cycle: set[str] = set()
    else:
        current_cycle = int(max_cycle)
        used_rows = conn.execute(
            """
            SELECT filename
            FROM background_asset_usage
            WHERE concept_code = ? AND cycle_number = ?
            """,
            (concept_code, current_cycle),
        ).fetchall()
        used_in_cycle = {str(row[0]) for row in used_rows}

    remaining = [name for name in all_filenames if name not in used_in_cycle]
    if remaining:
        chosen_cycle = current_cycle
        candidates = remaining
    else:
        chosen_cycle = current_cycle + 1
        candidates = list(all_filenames)
        if len(all_filenames) >= 2:
            last_row = conn.execute(
                """
                SELECT filename
                FROM background_asset_usage
                WHERE concept_code = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (concept_code,),
            ).fetchone()
            if last_row is not None:
                last_filename = str(last_row[0])
                filtered = [name for name in candidates if name != last_filename]
                if filtered:
                    candidates = filtered

    selector = rng if rng is not None else random
    chosen_name = selector.choice(candidates)
    chosen_path = files_by_name[chosen_name].resolve()

    used_at = datetime.now(timezone.utc).isoformat()
    insert_sql = """
        INSERT INTO background_asset_usage (
            concept_code, filename, cycle_number, job_id, used_at, selection_source
        ) VALUES (?, ?, ?, ?, ?, ?)
    """
    params = (concept_code, chosen_name, chosen_cycle, job_id, used_at, "auto")
    if conn.in_transaction:
        conn.execute(insert_sql, params)
    else:
        with conn:
            conn.execute(insert_sql, params)

    return chosen_path


def _extract_explicit_design_variant(
    layout_overrides_json: str | None,
) -> DesignVariant | None:
    if not isinstance(layout_overrides_json, str) or not layout_overrides_json.strip():
        return None
    try:
        parsed = json.loads(layout_overrides_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    val = parsed.get("designVariant")
    if val in ("top_hero", "split_left", "center_stage", "bottom_band"):
        return val  # type: ignore[return-value]
    return None


def assign_background_for_job(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    concept_code: str,
    shared_params: Mapping[str, Any] | None = None,
    generated_props: Mapping[str, Any] | None = None,
    rng: random.Random | None = None,
    backgrounds_dir: Path | None = None,
) -> str | None:
    """İşin mevcut arka planını korur; yoksa ve manuel verilmediyse havuzdan uyumlu olanı atar."""
    existing_row = conn.execute(
        "SELECT background_image_path, layout_overrides_json FROM content_jobs WHERE id = ?",
        (job_id,),
    ).fetchone()
    existing_overrides_json: str | None = None
    if existing_row is not None:
        existing_val = existing_row[0]
        existing_overrides_json = (
            existing_row[1] if len(existing_row) > 1 and isinstance(existing_row[1], str) else None
        )
        if isinstance(existing_val, str) and existing_val.strip():
            return existing_val.strip()

    if has_manual_background_image(shared_params, generated_props):
        return None

    explicit_variant = _extract_explicit_design_variant(existing_overrides_json)
    picked = pick_next_background(
        conn,
        concept_code,
        job_id=job_id,
        rng=rng,
        backgrounds_dir=backgrounds_dir,
        design_variant=explicit_variant,
    )
    if picked is None:
        return None

    picked_str = str(picked)
    synced_overrides = sync_layout_overrides_with_background(
        existing_overrides_json, picked
    )
    if synced_overrides is not None:
        update_sql = (
            "UPDATE content_jobs SET background_image_path = ?, layout_overrides_json = ? WHERE id = ?"
        )
        update_params: tuple[Any, ...] = (picked_str, synced_overrides, job_id)
    else:
        update_sql = "UPDATE content_jobs SET background_image_path = ? WHERE id = ?"
        update_params = (picked_str, job_id)

    if conn.in_transaction:
        conn.execute(update_sql, update_params)
    else:
        with conn:
            conn.execute(update_sql, update_params)
    return picked_str
