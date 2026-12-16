"""İskelet–arka plan önek kilidi ve Pillow visual_qa_check.py birim testleri."""

from __future__ import annotations

import json
import random
import sqlite3
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from app.db.models import JobStatus
from app.services.background_pool import (
    assign_background_for_job,
    is_background_compatible_with_variant,
    pick_next_background,
    sync_layout_overrides_with_background,
)
from scripts.visual_qa_check import evaluate_poster_image
from tests.conftest import insert_batch, insert_branch, insert_concept, insert_job

REPO_ROOT = Path(__file__).resolve().parent.parent
VISUAL_QA_SCRIPT = REPO_ROOT / "scripts" / "visual_qa_check.py"


def _create_pool_files(concept_dir: Path, names: list[str]) -> None:
    concept_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        (concept_dir / name).write_bytes(b"\xff\xd8\xff\xd9")


def test_is_background_compatible_with_variant() -> None:
    assert is_background_compatible_with_variant("top_navy_01.jpeg", "top_hero") is True
    assert is_background_compatible_with_variant("split_yellow_01.jpeg", "split_left") is True
    assert is_background_compatible_with_variant("center_light_01.jpeg", "center_stage") is True
    assert is_background_compatible_with_variant("bottom_navy_01.jpeg", "bottom_band") is True

    # Çapraz iskelet-zemin çelişkisi yasaktır
    assert is_background_compatible_with_variant("center_light_01.jpeg", "top_hero") is False
    assert is_background_compatible_with_variant("center_navy_01.jpeg", "split_left") is False
    assert is_background_compatible_with_variant("center_yellow_01.jpeg", "bottom_band") is False
    assert is_background_compatible_with_variant("top_navy_01.jpeg", "center_stage") is False

    # Öneksiz legacy dosyalar ve None designVariant uyumludur
    assert is_background_compatible_with_variant("pusula.jpeg", "top_hero") is True
    assert is_background_compatible_with_variant("center_light_01.jpeg", None) is True


def test_pick_next_background_enforces_prefix_lock(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    concept_code = "scholarship_exam_post"
    _create_pool_files(
        backgrounds_dir / concept_code,
        [
            "center_light_01.jpeg",
            "center_navy_01.jpeg",
            "split_yellow_01.jpeg",
            "top_navy_01.jpeg",
        ],
    )

    # top_hero yalnızca top_* önekini seçebilir; center_* veya split_* asla seçilmez
    for idx in range(5):
        picked = pick_next_background(
            db_conn,
            concept_code,
            job_id=idx + 1,
            rng=random.Random(idx),
            backgrounds_dir=backgrounds_dir,
            design_variant="top_hero",
        )
        assert picked is not None
        assert picked.name == "top_navy_01.jpeg"

    # Havuzda bottom_* yoksa None döner (yanlışlıkla center_* seçmez)
    missing_pick = pick_next_background(
        db_conn,
        concept_code,
        job_id=99,
        rng=random.Random(0),
        backgrounds_dir=backgrounds_dir,
        design_variant="bottom_band",
    )
    assert missing_pick is None


def test_assign_background_for_job_respects_variant_and_syncs_overrides(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    concept_code = "scholarship_exam_post"
    _create_pool_files(
        backgrounds_dir / concept_code,
        ["center_light_01.jpeg", "top_navy_01.jpeg"],
    )

    insert_concept(db_conn, code=concept_code, media_type="POST", width=1080, height=1350)
    b1 = insert_branch(db_conn, slug="b1", handle="b1_h")
    b2 = insert_branch(db_conn, slug="b2", handle="b2_h")
    batch_id = insert_batch(db_conn, concept_code=concept_code)

    # 1) İşin layout_overrides_json'ında top_hero varsa yalnızca top_* seçilir
    job_top = insert_job(
        db_conn,
        batch_id=batch_id,
        branch_id=b1,
        status=JobStatus.METIN_HAZIR,
    )
    with db_conn:
        db_conn.execute(
            "UPDATE content_jobs SET layout_overrides_json = ? WHERE id = ?",
            (json.dumps({"version": 1, "designVariant": "top_hero"}), job_top),
        )
    assigned_top = assign_background_for_job(
        db_conn,
        job_id=job_top,
        concept_code=concept_code,
        rng=random.Random(42),
        backgrounds_dir=backgrounds_dir,
    )
    assert assigned_top is not None
    assert Path(assigned_top).name == "top_navy_01.jpeg"
    row_top = db_conn.execute(
        "SELECT layout_overrides_json FROM content_jobs WHERE id = ?",
        (job_top,),
    ).fetchone()
    parsed_top = json.loads(row_top["layout_overrides_json"])
    assert parsed_top["designVariant"] == "top_hero"
    assert parsed_top["themeVariant"] == "navy"
    assert parsed_top["logoTone"] == "light"

    # 2) İşin designVariant'ı boşsa seçilen arka planın önayarıyla senkronlanır
    job_auto = insert_job(
        db_conn,
        batch_id=batch_id,
        branch_id=b2,
        status=JobStatus.METIN_HAZIR,
    )
    assigned_auto = assign_background_for_job(
        db_conn,
        job_id=job_auto,
        concept_code=concept_code,
        rng=random.Random(0),
        backgrounds_dir=backgrounds_dir,
    )
    assert assigned_auto is not None
    row_auto = db_conn.execute(
        "SELECT layout_overrides_json FROM content_jobs WHERE id = ?",
        (job_auto,),
    ).fetchone()
    parsed_auto = json.loads(row_auto["layout_overrides_json"])
    assert parsed_auto["designVariant"] in ("center_stage", "top_hero")
    if Path(assigned_auto).name.startswith("center_"):
        assert parsed_auto["designVariant"] == "center_stage"
        assert parsed_auto["themeVariant"] == "light"
    else:
        assert parsed_auto["designVariant"] == "top_hero"
        assert parsed_auto["themeVariant"] == "navy"

    assert sync_layout_overrides_with_background("{}", "pusula.jpeg") is None


def _build_grid_image(size: tuple[int, int] = (1080, 1350)) -> Image.Image:
    img = Image.new("RGB", size, (248, 249, 245))
    draw = ImageDraw.Draw(img)
    for x in range(0, size[0], 30):
        draw.line([(x, 0), (x, size[1])], fill=(224, 228, 222), width=1)
    for y in range(0, size[1], 30):
        draw.line([(0, y), (size[0], y)], fill=(224, 228, 222), width=1)
    return img


def _make_grid_poster(path: Path, *, size: tuple[int, int] = (1080, 1350)) -> Path:
    img = _build_grid_image(size)
    img.save(path, format="JPEG", quality=90)
    return path


def _make_populated_poster(path: Path, *, include_logo: bool = True) -> Path:
    img = _build_grid_image()
    draw = ImageDraw.Draw(img)
    # Orta alan (%35-%72) için güçlü kontrastlı afiş başlığı ve tarih kartı
    draw.rounded_rectangle([(180, 380), (900, 500)], radius=18, fill=(7, 26, 82))
    draw.rounded_rectangle([(180, 540), (900, 720)], radius=22, fill=(217, 30, 42), outline=(255, 212, 0), width=5)
    draw.rounded_rectangle([(260, 760), (820, 830)], radius=30, fill=(255, 255, 255), outline=(7, 26, 82), width=3)
    if include_logo:
        # Alt logo bandı (%82-%96 = y: 1107..1296)
        draw.rounded_rectangle([(240, 1110), (840, 1160)], radius=24, fill=(7, 26, 82), outline=(255, 212, 0), width=3)
        draw.polygon([(540, 1170), (590, 1220), (540, 1270), (490, 1220)], fill=(7, 26, 82))
        draw.rectangle([(360, 1274), (720, 1294)], fill=(7, 26, 82))
    img.save(path, format="JPEG", quality=90)
    return path


def test_visual_qa_check_catches_dead_center_void_and_passes_populated(tmp_path: Path) -> None:
    empty_grid = _make_grid_poster(tmp_path / "empty_grid.jpg")
    for variant in ("top_hero", "center_stage"):
        res_empty = evaluate_poster_image(empty_grid, variant)
        assert res_empty["status"] == "FAIL"
        assert any("DEAD_CENTER_VOID" in f for f in res_empty["failures"])
        assert any("EMPTY_LOGO_BAND" in f for f in res_empty["failures"])

    cli_fail = subprocess.run(
        [sys.executable, str(VISUAL_QA_SCRIPT), str(empty_grid), "top_hero"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_fail.returncode == 1
    assert json.loads(cli_fail.stdout)["status"] == "FAIL"

    full_poster = _make_populated_poster(tmp_path / "full_poster.jpg", include_logo=True)
    res_pass = evaluate_poster_image(full_poster, "center_stage")
    assert res_pass["status"] == "PASS"
    assert res_pass["failures"] == []

    cli_pass = subprocess.run(
        [sys.executable, str(VISUAL_QA_SCRIPT), str(full_poster), "center_stage"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_pass.returncode == 0
    assert json.loads(cli_pass.stdout)["status"] == "PASS"


def test_visual_qa_check_catches_invalid_resolution_and_empty_logo_band(tmp_path: Path) -> None:
    wrong_size = _make_grid_poster(tmp_path / "wrong_size.jpg", size=(800, 600))
    res_size = evaluate_poster_image(wrong_size, "top_hero")
    assert res_size["status"] == "FAIL"
    assert any("INVALID_RESOLUTION" in f for f in res_size["failures"])

    no_logo = _make_populated_poster(tmp_path / "no_logo.jpg", include_logo=False)
    res_no_logo = evaluate_poster_image(no_logo, "center_stage")
    assert res_no_logo["status"] == "FAIL"
    assert any("EMPTY_LOGO_BAND" in f for f in res_no_logo["failures"])
