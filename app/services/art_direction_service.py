"""JSON tabanlı genişletilebilir sanat yönetimi (art direction) preset kayıt defteri."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from app import config as app_config

AgencyMode = Literal["vision_layout", "ai_full_art"]
FooterStyle = Literal["centered_emblem", "solid_bar", "floating_pill", "minimal_transparent"]

DEFAULT_PRESETS_RELATIVE_PATH = Path("agency_poster_post") / "art_direction_presets.json"
DEFAULT_BRAND_DNA_RELATIVE_PATH = Path("agency_poster_post") / "brand_dna.json"

LEGACY_PRESET_ALIASES: dict[str, str] = {
    "paper_collage": "white_notebook_collage",
    "editorial_magazine": "royal_blue_doodle",
    "minimal_3d": "conceptual_flatlay",
    "cinematic_photo": "conceptual_flatlay",
}


class ArtDirectionPreset(BaseModel):
    """Tek bir sanat stili (art direction preset) tanımı."""

    id: str = Field(..., pattern=r"^[a-z0-9_]+$")
    label_tr: str = Field(..., min_length=1)
    description_tr: str = Field(..., min_length=1)
    prompt_directive_en: str = Field(..., min_length=1)
    default_footer_style: FooterStyle = "centered_emblem"
    recommended_footer_style: FooterStyle = "centered_emblem"
    recommended_modes: list[AgencyMode] = Field(
        default_factory=lambda: ["vision_layout", "ai_full_art"]
    )
    reference_categories: list[str] = Field(
        default_factory=lambda: ["royal_blue_doodle"]
    )
    is_primary: bool = True
    alias_of: str | None = None


class ArtDirectionRegistryError(Exception):
    """Sanat stili kayıt defteri okunamadığında veya geçersiz olduğunda fırlatılır."""


def resolve_presets_path(templates_dir: Path | None = None) -> Path:
    """`art_direction_presets.json` dosyasının tam yolunu çözer."""
    root = Path(templates_dir) if templates_dir is not None else Path(app_config.TEMPLATES_DIR)
    return root / DEFAULT_PRESETS_RELATIVE_PATH


def load_brand_dna(*, templates_dir: Path | None = None) -> dict[str, object]:
    """`templates/agency_poster_post/brand_dna.json` dosyasını güvenli biçimde okur."""
    root = Path(templates_dir) if templates_dir is not None else Path(app_config.TEMPLATES_DIR)
    target = root / DEFAULT_BRAND_DNA_RELATIVE_PATH
    if not target.is_file():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def load_art_direction_presets(
    *,
    templates_dir: Path | None = None,
    presets_path: Path | None = None,
) -> list[ArtDirectionPreset]:
    """Diskteki JSON kayıt defterinden tüm geçerli sanat stillerini okur."""
    target = Path(presets_path) if presets_path is not None else resolve_presets_path(templates_dir)
    if not target.is_file():
        raise ArtDirectionRegistryError(f"Sanat stili kayıt defteri bulunamadı: {target}")

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ArtDirectionRegistryError(f"Sanat stili JSON okunamadı ({target}): {exc}") from exc

    raw_items = raw.get("presets") if isinstance(raw, dict) else raw
    if not isinstance(raw_items, list) or not raw_items:
        raise ArtDirectionRegistryError("Sanat stili JSON dosyasında 'presets' listesi boş veya geçersiz.")

    presets: list[ArtDirectionPreset] = []
    seen_ids: set[str] = set()
    for entry in raw_items:
        try:
            preset = ArtDirectionPreset.model_validate(entry)
        except ValidationError as exc:
            raise ArtDirectionRegistryError(f"Geçersiz sanat stili kaydı: {exc}") from exc
        if preset.id in seen_ids:
            raise ArtDirectionRegistryError(f"Yinelenen sanat stili kimliği: '{preset.id}'.")
        seen_ids.add(preset.id)
        presets.append(preset)

    return presets


def list_art_direction_presets(
    *,
    templates_dir: Path | None = None,
    presets_path: Path | None = None,
) -> list[dict[str, object]]:
    """API ve frontend tüketimi için serileştirilmiş sanat stili listesi döndürür."""
    return [
        preset.model_dump(mode="json")
        for preset in load_art_direction_presets(
            templates_dir=templates_dir,
            presets_path=presets_path,
        )
    ]


def get_art_direction_preset(
    preset_id: str | None,
    *,
    templates_dir: Path | None = None,
    presets_path: Path | None = None,
) -> ArtDirectionPreset | None:
    """Kimliğe göre tek bir sanat stilini döndürür; eski ID'ler için alias eşlemesi yapar."""
    clean = str(preset_id or "").strip().lower()
    if not clean:
        return None
    presets = load_art_direction_presets(
        templates_dir=templates_dir,
        presets_path=presets_path,
    )
    for preset in presets:
        if preset.id == clean:
            return preset
    alias_target = LEGACY_PRESET_ALIASES.get(clean)
    if alias_target:
        for preset in presets:
            if preset.id == alias_target:
                return preset
    return None
