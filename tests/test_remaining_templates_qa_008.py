"""Spec 008: 9:16 Reels Visual QA ve kalan 3 post şablonunun önek kilidi/uyumluluk testleri."""

from __future__ import annotations

import json
import random
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.db.models import JobStatus
from app.services.background_pool import (
    assign_background_for_job,
    is_background_compatible_with_variant,
    pick_next_background,
)
from app.services.visual_qa_service import (
    REELS_HEIGHT,
    REELS_WIDTH,
    check_job_media,
    check_reels_frame,
    evaluate_reels_frame,
)
from tests.conftest import insert_batch, insert_branch, insert_concept, insert_job

REPO_ROOT = Path(__file__).resolve().parent.parent
VISUAL_QA_SCRIPT = REPO_ROOT / "scripts" / "visual_qa_check.py"


def _make_reels_canvas(
    path: Path,
    *,
    populate_safe_zone: bool = True,
    add_bottom_ui_clash: bool = False,
    size: tuple[int, int] = (REELS_WIDTH, REELS_HEIGHT),
) -> Path:
    img = Image.new("RGB", size, (7, 26, 82))
    draw = ImageDraw.Draw(img)
    if populate_safe_zone and size == (REELS_WIDTH, REELS_HEIGHT):
        # Güvenli alan içi: x: 60..940, y: 220..1500
        draw.rounded_rectangle([(60, 230), (460, 290)], radius=30, fill=(255, 212, 0))
        draw.rounded_rectangle([(740, 230), (930, 290)], radius=30, fill=(7, 26, 82), outline=(255, 212, 0), width=4)
        draw.rounded_rectangle(
            [(70, 580), (920, 1080)],
            radius=28,
            fill=(255, 255, 255),
            outline=(217, 30, 42),
            width=8,
        )
        draw.rectangle([(120, 680), (860, 760)], fill=(7, 26, 82))
        draw.rectangle([(120, 810), (760, 870)], fill=(217, 30, 42))
        draw.rounded_rectangle([(70, 1340), (480, 1440)], radius=40, fill=(255, 212, 0))
    if add_bottom_ui_clash and size == (REELS_WIDTH, REELS_HEIGHT):
        # Alt tehlikeli Instagram UI bölgesi (y: 1500..1920) içine keskin yüksek kontrastlı çizgiler
        for y in range(1520, 1890, 16):
            for x in range(80, 900, 32):
                draw.rectangle([(x, y), (x + 14, y + 8)], fill=(255, 255, 255))
    img.save(path, format="JPEG", quality=92)
    return path


def test_reels_qa_passes_valid_9_16_frame_and_cli_modes(tmp_path: Path) -> None:
    good = _make_reels_canvas(tmp_path / "good_reel.jpg", populate_safe_zone=True)
    res = evaluate_reels_frame(good, "scene1_intro")
    assert res["status"] == "PASS"
    assert res["format"] == "reels"
    assert res["resolution"] == [1080, 1920]
    assert res["failures"] == []

    cli_explicit = subprocess.run(
        [sys.executable, str(VISUAL_QA_SCRIPT), str(good), "scene1_intro", "--format", "reels"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_explicit.returncode == 0
    assert json.loads(cli_explicit.stdout)["status"] == "PASS"

    cli_auto = subprocess.run(
        [sys.executable, str(VISUAL_QA_SCRIPT), str(good)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_auto.returncode == 0
    auto_data = json.loads(cli_auto.stdout)
    assert auto_data["format"] == "reels"
    assert auto_data["status"] == "PASS"


def test_reels_qa_catches_empty_safe_zone(tmp_path: Path) -> None:
    empty = _make_reels_canvas(tmp_path / "empty_reel.jpg", populate_safe_zone=False)
    res = evaluate_reels_frame(empty, "scene_empty")
    assert res["status"] == "FAIL"
    assert any("REELS_EMPTY_SAFE_ZONE" in f for f in res["failures"])


def test_reels_qa_catches_bottom_ui_overlap(tmp_path: Path) -> None:
    clash = _make_reels_canvas(
        tmp_path / "clash_reel.jpg",
        populate_safe_zone=True,
        add_bottom_ui_clash=True,
    )
    res = evaluate_reels_frame(clash, "scene_clash")
    assert res["status"] == "FAIL"
    assert any("REELS_BOTTOM_UI_OVERLAP" in f for f in res["failures"])


def test_reels_qa_catches_invalid_resolution(tmp_path: Path) -> None:
    wrong = _make_reels_canvas(tmp_path / "wrong_res.jpg", size=(1080, 1350))
    res = evaluate_reels_frame(wrong, "scene_bad_size")
    assert res["status"] == "FAIL"
    assert any("INVALID_RESOLUTION" in f for f in res["failures"])


def test_check_reels_frame_report_schema_and_job_media_skips_mp4(tmp_path: Path) -> None:
    good = _make_reels_canvas(tmp_path / "good_schema.jpg", populate_safe_zone=True)
    report = check_reels_frame(good, "scene3_outro")
    assert report["status"] == "PASS"
    assert report["source"] == "pixel"
    assert set(report) >= {"status", "issues", "metrics", "checked_at", "source"}
    assert report["metrics"]["safe_zone"] == {
        "top": 220,
        "bottom": 420,
        "left": 60,
        "right": 140,
    }

    # A-05: Reels MP4 artık SKIPPED geçmez; eksik dosya FAIL döner, geçerli karelerle PASS döner
    missing_mp4_report = check_job_media(tmp_path / "reel.mp4", "REELS", "top_hero")
    assert missing_mp4_report["status"] == "FAIL"

    ok_mp4_report = check_job_media(
        tmp_path / "reel.mp4",
        "REELS",
        "top_hero",
        reels_frames=[good],
    )
    assert ok_mp4_report["status"] == "PASS"


@pytest.mark.parametrize(
    ("concept_code", "target_variant", "expected_prefix"),
    [
        ("exam_schedule_post", "center_stage", "center_"),
        ("exam_schedule_post", "top_hero", "top_"),
        ("editorial_card_post", "split_left", "split_"),
        ("editorial_card_post", "bottom_band", "bottom_"),
        ("brand_overlay_post", "top_hero", "top_"),
        ("brand_overlay_post", "center_stage", "center_"),
    ],
)
def test_remaining_post_templates_enforce_prefix_lock(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
    concept_code: str,
    target_variant: str,
    expected_prefix: str,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    pool_dir = backgrounds_dir / concept_code
    pool_dir.mkdir(parents=True, exist_ok=True)
    pool_files = [
        "top_navy_01.jpeg",
        "split_yellow_01.jpeg",
        "center_light_01.jpeg",
        "bottom_navy_01.jpeg",
    ]
    for name in pool_files:
        (pool_dir / name).write_bytes(b"\xff\xd8\xff\xd9")

    assert is_background_compatible_with_variant(f"{expected_prefix}x_01.jpeg", target_variant) is True  # type: ignore[arg-type]

    picked = pick_next_background(
        db_conn,
        concept_code,
        job_id=1,
        rng=random.Random(7),
        backgrounds_dir=backgrounds_dir,
        design_variant=target_variant,  # type: ignore[arg-type]
    )
    assert picked is not None
    assert picked.name.startswith(expected_prefix)

    insert_concept(db_conn, code=concept_code, media_type="POST", width=1080, height=1350)
    branch_id = insert_branch(db_conn, slug=f"b_{concept_code}_{target_variant}", handle=f"h_{concept_code}_{target_variant}")
    batch_id = insert_batch(db_conn, concept_code=concept_code)
    job_id = insert_job(db_conn, batch_id=batch_id, branch_id=branch_id, status=JobStatus.METIN_HAZIR)
    with db_conn:
        db_conn.execute(
            "UPDATE content_jobs SET layout_overrides_json = ? WHERE id = ?",
            (json.dumps({"version": 1, "designVariant": target_variant}), job_id),
        )
    assigned = assign_background_for_job(
        db_conn,
        job_id=job_id,
        concept_code=concept_code,
        rng=random.Random(13),
        backgrounds_dir=backgrounds_dir,
    )
    assert assigned is not None
    assert Path(assigned).name.startswith(expected_prefix)


def test_editor_and_template_contracts_for_008() -> None:
    editor_tsx = (REPO_ROOT / "renderer/src/editor/StudioEditorApp.tsx").read_text(encoding="utf-8")
    for comp in ("ScholarshipExamPost", "ExamSchedulePost", "EditorialCardPost", "BrandOverlayPost"):
        assert f'"{comp}"' in editor_tsx
    assert "bgVariantMismatch" in editor_tsx

    for filename in (
        "ExamSchedulePost.tsx",
        "EditorialCardPost.tsx",
        "BrandOverlayPost.tsx",
        "BrandedReelVideo.tsx",
    ):
        src = (REPO_ROOT / "renderer/src/concepts" / filename).read_text(encoding="utf-8")
        assert "BranchLogoLockup" in src, f"{filename} must render BranchLogoLockup"

    reels_tsx = (REPO_ROOT / "renderer/src/concepts/BrandedReelVideo.tsx").read_text(encoding="utf-8")
    assert "paddingTop: 220" in reels_tsx
    assert "paddingBottom: 420" in reels_tsx
    assert "paddingLeft: 60" in reels_tsx
    assert "paddingRight: 140" in reels_tsx

    exam_tsx = (REPO_ROOT / "renderer/src/concepts/ExamSchedulePost.tsx").read_text(encoding="utf-8")
    assert "2026 MSÜ" in exam_tsx
    assert "2026 YKS" in exam_tsx
