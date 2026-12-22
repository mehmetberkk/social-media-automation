"""Güvenli geçmiş ajans afişi stil referansı (Style Reference) havuz servisi."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unicodedata
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote

from PIL import Image, ImageOps, UnidentifiedImageError, features

from app import config as app_config

VALID_STYLE_REF_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
MAX_STYLE_REF_BYTES: int = 12 * 1024 * 1024  # 12 MB
MAX_STYLE_REFERENCES_PER_REQUEST: int = 3

VALID_CATEGORIES: tuple[str, ...] = (
    "royal_blue_doodle",
    "white_notebook_collage",
    "red_yellow_announcement",
    "special_day",
    "custom",
)

PRESET_TO_CATEGORIES: dict[str, tuple[str, ...]] = {
    "royal_blue_doodle": ("royal_blue_doodle",),
    "white_notebook_collage": ("white_notebook_collage",),
    "red_yellow_campaign": ("red_yellow_announcement", "royal_blue_doodle"),
    "conceptual_flatlay": ("royal_blue_doodle", "white_notebook_collage"),
    "special_day": ("special_day",),
    "custom_free": ("royal_blue_doodle", "white_notebook_collage"),
    # Geriye uyumlu eski preset ID eşlemeleri
    "paper_collage": ("white_notebook_collage",),
    "editorial_magazine": ("royal_blue_doodle",),
    "minimal_3d": ("royal_blue_doodle", "white_notebook_collage"),
    "cinematic_photo": ("royal_blue_doodle",),
}

_DEFAULT_STYLE_REFS_DIR: Path = app_config.STYLE_REFERENCES_DIR
STYLE_REFERENCES_DIR: Path = app_config.STYLE_REFERENCES_DIR

_REF_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]+")
_MANAGED_PREFIX_RE = re.compile(r"^(ref_[a-f0-9]{8,16})__(.+)$")
_GRID_NAME_RE = re.compile(r"(raw_grid|ekran_goruntusu|grid_\d+x\d+|6x3)", re.IGNORECASE)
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


class StyleReferenceError(Exception):
    """Stil referans servisi temel hatası."""


class StyleReferenceValidationError(StyleReferenceError):
    """Dosya türü, boyutu veya kimliği geçersiz olduğunda fırlatılır."""


class StyleReferenceNotFoundError(StyleReferenceError):
    """İstenen referans görseli bulunamadığında fırlatılır."""


def _resolve_root(style_refs_dir: Path | None = None) -> Path:
    if style_refs_dir is not None:
        return Path(style_refs_dir).resolve()
    if STYLE_REFERENCES_DIR != _DEFAULT_STYLE_REFS_DIR:
        return Path(STYLE_REFERENCES_DIR).resolve()
    return Path(app_config.STYLE_REFERENCES_DIR).resolve()


def _mime_type_for_path(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".png":
        return "image/png"
    if ext == ".webp":
        return "image/webp"
    return "image/jpeg"


def _derive_ref_id(filename: str) -> str:
    match = _MANAGED_PREFIX_RE.match(filename)
    if match:
        return match.group(1)
    digest = hashlib.sha1(filename.encode("utf-8")).hexdigest()[:12]
    return f"ref_{digest}"


def _infer_category(filename: str) -> str:
    lower = filename.lower()
    for cat in ("royal_blue_doodle", "white_notebook_collage", "red_yellow_announcement", "special_day"):
        if lower.startswith(f"{cat}_") or f"__{cat}_" in lower:
            return cat
    return "custom"


def _derive_label(filename: str) -> str:
    match = _MANAGED_PREFIX_RE.match(filename)
    stem = Path(match.group(2) if match else filename).stem
    for cat in ("royal_blue_doodle_", "white_notebook_collage_", "red_yellow_announcement_", "special_day_"):
        if stem.lower().startswith(cat):
            stem = stem[len(cat) :]
            break
    label = re.sub(r"[_-]+", " ", stem).strip()
    return label or stem or filename


def _sanitize_label_slug(raw_name: str, fallback: str = "ajans_ref") -> str:
    base = Path(str(raw_name or "").replace("\\", "/")).stem.translate(_TR_ASCII_MAP)
    ascii_text = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    cleaned = _SAFE_STEM_RE.sub("_", ascii_text.lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("._-")
    return (cleaned[:48] or fallback)


def _validate_ref_id(ref_id: str) -> str:
    cleaned = str(ref_id or "").strip()
    if (
        not cleaned
        or "\x00" in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or not _REF_ID_RE.match(cleaned)
    ):
        raise StyleReferenceValidationError(f"Geçersiz stil referansı kimliği: '{ref_id}'.")
    return cleaned


def _load_manifest(root: Path) -> dict[str, Any]:
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return {"references": []}
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {"references": []}
    except (OSError, json.JSONDecodeError):
        return {"references": []}


def _manifest_by_filename(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    by_name: dict[str, dict[str, Any]] = {}
    for entry in manifest.get("references") or []:
        if isinstance(entry, dict) and entry.get("filename"):
            by_name[str(entry["filename"])] = entry
    return by_name


def _is_raw_grid_candidate(path: Path, meta: dict[str, Any] | None = None) -> bool:
    """Ham 6×3 Instagram profil ekran görüntüsünü güvenli biçimde tespit edip eler."""
    if _GRID_NAME_RE.search(path.name):
        return True
    if meta and meta.get("is_sliced_single") is False:
        return True
    if meta and meta.get("aspect_ratio"):
        try:
            if float(meta["aspect_ratio"]) > 1.15:
                return True
        except (TypeError, ValueError):
            pass
    try:
        with Image.open(path) as img:
            w, h = img.size
            if h > 0 and (w / h) > 1.15:
                return True
    except (UnidentifiedImageError, OSError, ValueError):
        return True
    return False


def _serialize_item(path: Path, manifest_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    ref_id = str((manifest_meta or {}).get("id") or _derive_ref_id(path.name))
    category = str((manifest_meta or {}).get("category") or _infer_category(path.name))
    label = str((manifest_meta or {}).get("label") or _derive_label(path.name))
    file_url = f"/api/v1/agency/style-references/{quote(ref_id)}/file"
    return {
        "id": ref_id,
        "filename": path.name,
        "url": file_url,
        "thumbnail_url": f"{file_url}?thumb=1",
        "label": label,
        "category": category,
        "size_bytes": path.stat().st_size,
        "mime_type": _mime_type_for_path(path),
        "width": (manifest_meta or {}).get("width"),
        "height": (manifest_meta or {}).get("height"),
        "aspect_ratio": (manifest_meta or {}).get("aspect_ratio"),
        "is_sliced_single": bool((manifest_meta or {}).get("is_sliced_single", True)),
        "is_hero": bool((manifest_meta or {}).get("is_hero", False)),
        "source_file": (manifest_meta or {}).get("source_file"),
        "dominant_hexes": list((manifest_meta or {}).get("dominant_hexes") or []),
        "recommended_presets": list((manifest_meta or {}).get("recommended_presets") or []),
    }


def list_style_references(
    *,
    style_refs_dir: Path | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """`data/assets/style_references/` içindeki geçerli tekil referansları manifest ile zenginleştirerek listeler."""
    root = _resolve_root(style_refs_dir)
    if not root.is_dir():
        return []
    manifest = _load_manifest(root)
    by_name = _manifest_by_filename(manifest)
    clean_cat = str(category or "").strip().lower() or None

    files = [
        p
        for p in root.iterdir()
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() in VALID_STYLE_REF_EXTENSIONS
        and p.stat().st_size > 0
    ]
    items = [_serialize_item(p, by_name.get(p.name)) for p in files]
    if clean_cat:
        items = [item for item in items if item["category"] == clean_cat]
    items.sort(
        key=lambda it: (
            1 if it.get("is_hero") else 0,
            1 if it.get("category") != "custom" else 0,
            str(it.get("filename") or ""),
        ),
        reverse=True,
    )
    return items


def resolve_style_reference_path(
    ref_id: str,
    *,
    style_refs_dir: Path | None = None,
    must_exist: bool = True,
) -> Path:
    """`ref_id` değerini path-traversal korumasıyla gerçek dosya yoluna çözer."""
    clean_id = _validate_ref_id(ref_id)
    root = _resolve_root(style_refs_dir)
    if not root.is_dir():
        if must_exist:
            raise StyleReferenceNotFoundError(f"Stil referansı bulunamadı: '{clean_id}'.")
        raise StyleReferenceNotFoundError("Stil referansı dizini bulunamadı.")

    manifest = _load_manifest(root)
    by_name = _manifest_by_filename(manifest)

    for candidate in root.iterdir():
        if (
            not candidate.is_file()
            or candidate.name.startswith(".")
            or candidate.suffix.lower() not in VALID_STYLE_REF_EXTENSIONS
        ):
            continue
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root) or resolved.parent != root:
            continue
        meta_id = str((by_name.get(resolved.name) or {}).get("id") or "")
        if meta_id == clean_id or _derive_ref_id(resolved.name) == clean_id:
            return resolved

    if must_exist:
        raise StyleReferenceNotFoundError(f"Stil referansı bulunamadı: '{clean_id}'.")
    raise StyleReferenceNotFoundError(f"Stil referansı bulunamadı: '{clean_id}'.")


def get_or_create_style_reference_thumbnail(
    ref_id: str,
    width: int = 360,
    *,
    style_refs_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> Path:
    """Stil referansı görselinin disk önbellekli küçük önizlemesini (WebP/JPEG) döndürür."""
    clean_id = _validate_ref_id(ref_id)
    source_path = resolve_style_reference_path(
        clean_id,
        style_refs_dir=style_refs_dir,
        must_exist=True,
    )

    resolved_cache_dir = (
        Path(cache_dir)
        if cache_dir is not None
        else (app_config.DATA_DIR / "tmp" / "style_ref_thumbs")
    ).resolve()
    resolved_cache_dir.mkdir(parents=True, exist_ok=True)

    safe_width = max(64, min(int(width), 1024))
    mtime_ns = source_path.stat().st_mtime_ns
    supports_webp = bool(features.check("webp"))
    ext = ".webp" if supports_webp else ".jpg"
    fmt = "WEBP" if supports_webp else "JPEG"

    safe_ref_id = _SAFE_STEM_RE.sub("_", clean_id).strip("_") or "ref"
    thumb_path = (resolved_cache_dir / f"{safe_ref_id}_w{safe_width}_{mtime_ns}{ext}").resolve()
    if not thumb_path.is_relative_to(resolved_cache_dir) or thumb_path.parent != resolved_cache_dir:
        raise StyleReferenceValidationError("Geçersiz thumbnail önbellek yolu.")

    if thumb_path.is_file() and thumb_path.stat().st_size > 0:
        return thumb_path

    tmp_path: Path | None = None
    try:
        with Image.open(source_path) as img:
            transposed = ImageOps.exif_transpose(img)
            if transposed.mode in ("RGBA", "LA") or (
                transposed.mode == "P" and "transparency" in transposed.info
            ):
                rgba = transposed.convert("RGBA")
                rgb = Image.new("RGB", rgba.size, (255, 255, 255))
                rgb.paste(rgba, mask=rgba.split()[3])
            elif transposed.mode != "RGB":
                rgb = transposed.convert("RGB")
            else:
                rgb = transposed

            if rgb.width > safe_width:
                target_height = max(1, round(rgb.height * (safe_width / rgb.width)))
                rgb = rgb.resize((safe_width, target_height), Image.Resampling.LANCZOS)

            with tempfile.NamedTemporaryFile(
                dir=resolved_cache_dir,
                prefix=f".{safe_ref_id}_thumb_",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                save_kwargs: dict[str, Any] = {"format": fmt, "quality": 82}
                if fmt == "JPEG":
                    save_kwargs["optimize"] = True
                else:
                    save_kwargs["method"] = 4
                rgb.save(tmp_file, **save_kwargs)
                tmp_file.flush()

        os.replace(tmp_path, thumb_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return thumb_path


def save_style_reference(
    *,
    original_filename: str,
    raw_bytes: bytes,
    label: str | None = None,
    category: str | None = None,
    style_refs_dir: Path | None = None,
) -> dict[str, Any]:
    """Güvenli boyut/uzantı/görsel doğrulamasıyla yeni stil referansı kaydeder."""
    safe_orig = Path(str(original_filename or "").replace("\\", "/")).name.strip()
    if not safe_orig or "\x00" in safe_orig or ".." in safe_orig:
        raise StyleReferenceValidationError("Geçersiz dosya adı.")

    ext = Path(safe_orig).suffix.lower()
    if ext not in VALID_STYLE_REF_EXTENSIONS:
        allowed = ", ".join(sorted(VALID_STYLE_REF_EXTENSIONS))
        raise StyleReferenceValidationError(
            f"Desteklenmeyen dosya uzantısı '{ext or '(yok)'}'. Yalnızca {allowed} yüklenebilir."
        )

    if not raw_bytes:
        raise StyleReferenceValidationError("Yüklenen dosya boş.")
    if len(raw_bytes) > MAX_STYLE_REF_BYTES:
        limit_mb = MAX_STYLE_REF_BYTES // (1024 * 1024)
        raise StyleReferenceValidationError(
            f"Dosya boyutu çok büyük ({len(raw_bytes)} bayt). Maksimum sınır: {limit_mb} MB."
        )

    # Gerçek görsel doğrulaması (sahte uzantılı içerikleri reddeder)
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise StyleReferenceValidationError(
            f"Yüklenen dosya geçerli bir PNG/JPG/WEBP görseli değil: {exc}"
        ) from exc

    clean_cat = str(category or "").strip().lower()
    if clean_cat and clean_cat not in VALID_CATEGORIES:
        clean_cat = "custom"

    root = _resolve_root(style_refs_dir)
    root.mkdir(parents=True, exist_ok=True)

    ref_id = f"ref_{uuid.uuid4().hex[:12]}"
    slug = _sanitize_label_slug(label if (label and label.strip()) else safe_orig)
    prefix = f"{clean_cat}_" if (clean_cat and clean_cat != "custom") else ""
    target_name = f"{ref_id}__{prefix}{slug}{ext}"
    target_path = (root / target_name).resolve()
    if not target_path.is_relative_to(root) or target_path.parent != root:
        raise StyleReferenceValidationError("Yetkisiz hedef dosya yolu.")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=root,
            prefix=".style_ref_tmp_",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(raw_bytes)
            tmp_file.flush()
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return _serialize_item(target_path)


def delete_style_reference(
    ref_id: str,
    *,
    style_refs_dir: Path | None = None,
) -> dict[str, Any]:
    """Belirtilen `ref_id` stil referansını ve manifest kaydını güvenli biçimde siler."""
    root = _resolve_root(style_refs_dir)
    target = resolve_style_reference_path(ref_id, style_refs_dir=root, must_exist=True)
    manifest_path = root / "manifest.json"
    manifest_meta: dict[str, Any] | None = None
    if manifest_path.is_file():
        manifest = _load_manifest(root)
        remaining: list[dict[str, Any]] = []
        for entry in manifest.get("references") or []:
            if isinstance(entry, dict) and entry.get("filename") == target.name:
                manifest_meta = entry
                continue
            remaining.append(entry)
        if manifest_meta is not None:
            manifest["references"] = remaining
            manifest["total_references"] = len(remaining)
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    deleted_meta = _serialize_item(target, manifest_meta)
    from app.services.deletion_service import safe_unlink

    if not safe_unlink(target, [root]):
        raise StyleReferenceValidationError("Güvenlik nedeniyle stil referansı silinemedi.")
    return {
        "ok": True,
        "deleted": deleted_meta,
    }


def sync_archive(
    *,
    archive_dir: Path | None = None,
    style_refs_dir: Path | None = None,
    inner_crop_pct: float = 0.04,
) -> dict[str, Any]:
    """`data/assets/agency_archive/` klasöründeki görselleri dilimleyip referans havuzunu senkronlar."""
    from scripts.extract_style_references import sync_agency_archive

    out_root = _resolve_root(style_refs_dir)
    return sync_agency_archive(
        archive_dir=archive_dir,
        output_dir=out_root,
        inner_crop_pct=inner_crop_pct,
        preserve_manual_uploads=True,
    )


def pick_matching_references(
    preset_id: str | None = None,
    explicit_ids: list[str] | tuple[str, ...] | None = None,
    *,
    limit: int = 2,
    style_refs_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Seçilen `art_preset` kategorisine en uygun tekil referansları döndürür (asla ham 6×3 ızgara seçmez)."""
    capped_limit = max(1, min(int(limit), MAX_STYLE_REFERENCES_PER_REQUEST))
    root = _resolve_root(style_refs_dir)
    if not root.is_dir():
        return []

    manifest = _load_manifest(root)
    by_name = _manifest_by_filename(manifest)

    cleaned_ids: list[str] = []
    if explicit_ids:
        for raw in explicit_ids:
            val = str(raw or "").strip()
            if val and val not in cleaned_ids:
                cleaned_ids.append(val)

    selected: list[dict[str, Any]] = []
    if cleaned_ids:
        for rid in cleaned_ids:
            resolved = resolve_style_reference_path(rid, style_refs_dir=root, must_exist=True)
            meta = by_name.get(resolved.name)
            if _is_raw_grid_candidate(resolved, meta):
                continue
            item = _serialize_item(resolved, meta)
            item["bytes"] = resolved.read_bytes()
            selected.append(item)
            if len(selected) >= capped_limit:
                break
        return selected

    clean_preset = str(preset_id or "royal_blue_doodle").strip().lower()
    desired_cats = PRESET_TO_CATEGORIES.get(clean_preset, ("royal_blue_doodle", "white_notebook_collage"))

    all_items = list_style_references(style_refs_dir=root)
    eligible: list[tuple[int, int, str, Path, dict[str, Any]]] = []
    for item in all_items:
        candidate_path = (root / str(item["filename"])).resolve()
        if not candidate_path.is_file():
            continue
        meta = by_name.get(candidate_path.name)
        if _is_raw_grid_candidate(candidate_path, meta):
            continue
        cat = str(item.get("category") or "custom")
        if cat in desired_cats:
            cat_rank = len(desired_cats) - desired_cats.index(cat)
        elif cat == "custom":
            cat_rank = 0
        else:
            cat_rank = -1
        hero_rank = 2 if item.get("is_hero") else 1
        # Yüksek çözünürlüklü tekil hero referansları (ör. çalışma masası) ilk sıraya çıkar
        res_bonus = 1 if int(item.get("width") or 0) >= 600 else 0
        eligible.append((cat_rank, hero_rank * 10 + res_bonus, str(item["filename"]), candidate_path, item))

    # Yalnızca kategori eşleşen varsa öncelikle onları seç; yoksa özel/genel havuza düş
    matching = [row for row in eligible if row[0] > 0]
    pool = matching if matching else [row for row in eligible if row[0] >= 0] or eligible
    pool.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)

    for _cr, _hr, _fn, path, item in pool[:capped_limit]:
        entry = dict(item)
        entry["bytes"] = path.read_bytes()
        selected.append(entry)

    return selected


def load_style_reference_items(
    ref_ids: list[str] | tuple[str, ...] | None = None,
    *,
    preset_id: str | None = None,
    use_default_pool: bool = False,
    max_items: int = MAX_STYLE_REFERENCES_PER_REQUEST,
    style_refs_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """En fazla `max_items` (varsayılan 3) tekil referans görselini ham bayt ve meta verisiyle döndürür."""
    limit = max(1, min(int(max_items), MAX_STYLE_REFERENCES_PER_REQUEST))
    if ref_ids:
        return pick_matching_references(
            preset_id=preset_id,
            explicit_ids=ref_ids,
            limit=limit,
            style_refs_dir=style_refs_dir,
        )
    if use_default_pool:
        return pick_matching_references(
            preset_id=preset_id,
            explicit_ids=None,
            limit=min(limit, 2),
            style_refs_dir=style_refs_dir,
        )
    return []


def parse_style_reference_ids(raw_value: Any, *, max_items: int = MAX_STYLE_REFERENCES_PER_REQUEST) -> list[str]:
    """Form veya JSON'dan gelen `style_reference_ids` değerini temiz listeye dönüştürür."""
    if raw_value is None:
        return []
    candidates: list[str] = []
    if isinstance(raw_value, (list, tuple)):
        for item in raw_value:
            val = str(item or "").strip()
            if val:
                candidates.append(val)
    elif isinstance(raw_value, str):
        text = raw_value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    candidates = [str(x).strip() for x in parsed if str(x).strip()]
            except ValueError:
                candidates = []
        else:
            candidates = [part.strip() for part in text.split(",") if part.strip()]

    unique: list[str] = []
    for rid in candidates:
        _validate_ref_id(rid)
        if rid not in unique:
            unique.append(rid)
        if len(unique) >= max_items:
            break
    return unique
