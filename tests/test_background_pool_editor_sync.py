"""Editör arka plan havuzu listeleme, seçim bağlama ve döngü senkronizasyonu testleri (T022)."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path

import pytest

from app.db.models import JobStatus
from app.services.background_pool import (
    assign_background_for_job,
    bind_manual_background_for_job,
    list_concept_backgrounds,
    pick_next_background,
)
from tests.conftest import insert_batch, insert_branch, insert_concept, insert_job


def _create_pool_files(concept_dir: Path, names: list[str]) -> list[Path]:
    concept_dir.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    for name in names:
        path = concept_dir / name
        path.write_bytes(b"\xff\xd8\xff\xd9" if name.endswith(".jpg") else b"image-bytes")
        created.append(path)
    return created


def test_list_concept_backgrounds_returns_all_sorted_without_writing_usage(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    concept_code = "editorial_card_post"
    concept_dir = backgrounds_dir / concept_code
    names = [f"img_{i:02d}.jpg" for i in range(18)] + [
        "extra_a.png",
        "extra_b.webp",
        "notes.txt",
        "partial.tmp",
    ]
    _create_pool_files(concept_dir, names)

    listed = list_concept_backgrounds(concept_code, backgrounds_dir=backgrounds_dir)

    # All 20 valid image files returned deterministically without 15-item truncation
    assert len(listed) == 20
    assert [p.name for p in listed] == sorted(
        [n for n in names if n.endswith((".jpg", ".png", ".webp"))]
    )

    # Browsing must NEVER write usage rows (FR-015)
    usage_count = db_conn.execute(
        "SELECT COUNT(*) FROM background_asset_usage"
    ).fetchone()[0]
    assert usage_count == 0

    assert list_concept_backgrounds("../invalid", backgrounds_dir=backgrounds_dir) == []
    assert list_concept_backgrounds("nonexistent", backgrounds_dir=backgrounds_dir) == []


def test_bind_manual_background_records_source_and_validates_bounds(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    concept_code = "exam_schedule_post"
    concept_dir = backgrounds_dir / concept_code
    _create_pool_files(concept_dir, ["pool_one.jpg", "unsplash_u1.jpg", "readme.txt"])
    other_dir = backgrounds_dir / "other_concept"
    _create_pool_files(other_dir, ["foreign.jpg"])

    insert_concept(db_conn, code=concept_code, media_type="POST", width=1080, height=1350)
    branch_id = insert_branch(db_conn)
    batch_id = insert_batch(db_conn, concept_code=concept_code)
    job_id = insert_job(db_conn, batch_id=batch_id, branch_id=branch_id, status=JobStatus.METIN_HAZIR)

    bound_pool = bind_manual_background_for_job(
        db_conn,
        job_id=job_id,
        concept_code=concept_code,
        image_path="pool_one.jpg",
        selection_source="manual_pool",
        backgrounds_dir=backgrounds_dir,
    )
    assert bound_pool == (concept_dir / "pool_one.jpg").resolve()

    row = db_conn.execute(
        "SELECT filename, selection_source, cycle_number FROM background_asset_usage WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    assert dict(row) == {
        "filename": "pool_one.jpg",
        "selection_source": "manual_pool",
        "cycle_number": 1,
    }

    job_bg = db_conn.execute(
        "SELECT background_image_path FROM content_jobs WHERE id = ?",
        (job_id,),
    ).fetchone()["background_image_path"]
    assert job_bg == str(bound_pool)

    # Stock binding updates selection_source="stock"
    bound_stock = bind_manual_background_for_job(
        db_conn,
        job_id=job_id,
        concept_code=concept_code,
        image_path=concept_dir / "unsplash_u1.jpg",
        selection_source="stock",
        backgrounds_dir=backgrounds_dir,
    )
    assert bound_stock == (concept_dir / "unsplash_u1.jpg").resolve()

    # Path traversal, foreign concept, missing file, bad extension, bad source rejected
    with pytest.raises(ValueError):
        bind_manual_background_for_job(
            db_conn,
            job_id=job_id,
            concept_code=concept_code,
            image_path=other_dir / "foreign.jpg",
            backgrounds_dir=backgrounds_dir,
        )
    with pytest.raises(ValueError):
        bind_manual_background_for_job(
            db_conn,
            job_id=job_id,
            concept_code=concept_code,
            image_path="../other_concept/foreign.jpg",
            backgrounds_dir=backgrounds_dir,
        )
    with pytest.raises(FileNotFoundError):
        bind_manual_background_for_job(
            db_conn,
            job_id=job_id,
            concept_code=concept_code,
            image_path="missing.jpg",
            backgrounds_dir=backgrounds_dir,
        )
    with pytest.raises(ValueError):
        bind_manual_background_for_job(
            db_conn,
            job_id=job_id,
            concept_code=concept_code,
            image_path="readme.txt",
            backgrounds_dir=backgrounds_dir,
        )
    with pytest.raises(ValueError):
        bind_manual_background_for_job(
            db_conn,
            job_id=job_id,
            concept_code=concept_code,
            image_path="pool_one.jpg",
            selection_source="invalid",  # type: ignore[arg-type]
            backgrounds_dir=backgrounds_dir,
        )


def test_bind_manual_background_releases_previous_usage_in_active_cycle(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    concept_code = "brand_overlay_post"
    concept_dir = backgrounds_dir / concept_code
    _create_pool_files(concept_dir, ["a.jpg", "b.jpg", "c.jpg"])

    insert_concept(db_conn, code=concept_code, media_type="POST", width=1080, height=1350)
    b1 = insert_branch(db_conn, slug="sube-1", handle="sube_1")
    b2 = insert_branch(db_conn, slug="sube-2", handle="sube_2")
    b3 = insert_branch(db_conn, slug="sube-3", handle="sube_3")
    batch_id = insert_batch(db_conn, concept_code=concept_code)
    job1 = insert_job(db_conn, batch_id=batch_id, branch_id=b1, status=JobStatus.METIN_HAZIR)
    job2 = insert_job(db_conn, batch_id=batch_id, branch_id=b2, status=JobStatus.METIN_HAZIR)
    job3 = insert_job(db_conn, batch_id=batch_id, branch_id=b3, status=JobStatus.METIN_HAZIR)

    # Job 1 starts with a.jpg, Job 2 starts with b.jpg
    bind_manual_background_for_job(
        db_conn,
        job_id=job1,
        concept_code=concept_code,
        image_path="a.jpg",
        selection_source="manual_pool",
        backgrounds_dir=backgrounds_dir,
    )
    bind_manual_background_for_job(
        db_conn,
        job_id=job2,
        concept_code=concept_code,
        image_path="b.jpg",
        selection_source="auto",
        backgrounds_dir=backgrounds_dir,
    )

    # Job 1 switches to c.jpg -> a.jpg is released and Job 1 has only 1 active row in cycle 1
    bind_manual_background_for_job(
        db_conn,
        job_id=job1,
        concept_code=concept_code,
        image_path="c.jpg",
        selection_source="stock",
        backgrounds_dir=backgrounds_dir,
    )

    rows = db_conn.execute(
        """
        SELECT job_id, filename, cycle_number, selection_source
        FROM background_asset_usage
        WHERE concept_code = ?
        ORDER BY job_id ASC
        """,
        (concept_code,),
    ).fetchall()
    assert [dict(r) for r in rows] == [
        {"job_id": job1, "filename": "c.jpg", "cycle_number": 1, "selection_source": "stock"},
        {"job_id": job2, "filename": "b.jpg", "cycle_number": 1, "selection_source": "auto"},
    ]

    # Since a.jpg was released in cycle 1, automatic pick for Job 3 MUST pick a.jpg in cycle 1!
    picked = pick_next_background(
        db_conn,
        concept_code,
        job_id=job3,
        rng=random.Random(0),
        backgrounds_dir=backgrounds_dir,
    )
    assert picked is not None
    assert picked.name == "a.jpg"

    job3_row = db_conn.execute(
        "SELECT cycle_number, selection_source FROM background_asset_usage WHERE job_id = ?",
        (job3,),
    ).fetchone()
    assert dict(job3_row) == {"cycle_number": 1, "selection_source": "auto"}


def test_auto_assignment_preserves_bound_background_and_cycle_rules(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    concept_code = "editorial_card_post"
    concept_dir = backgrounds_dir / concept_code
    _create_pool_files(concept_dir, ["one.jpg", "two.jpg"])

    insert_concept(db_conn, code=concept_code, media_type="POST", width=1080, height=1350)
    b1 = insert_branch(db_conn, slug="s1", handle="s1_handle")
    b2 = insert_branch(db_conn, slug="s2", handle="s2_handle")
    b3 = insert_branch(db_conn, slug="s3", handle="s3_handle")
    batch_id = insert_batch(db_conn, concept_code=concept_code)
    job_bound = insert_job(db_conn, batch_id=batch_id, branch_id=b1, status=JobStatus.METIN_HAZIR)
    job_manual_param = insert_job(db_conn, batch_id=batch_id, branch_id=b2, status=JobStatus.METIN_HAZIR)
    job_auto = insert_job(db_conn, batch_id=batch_id, branch_id=b3, status=JobStatus.METIN_HAZIR)

    # Bound job preserves its image when assign_background_for_job is called later during render
    bound_path = bind_manual_background_for_job(
        db_conn,
        job_id=job_bound,
        concept_code=concept_code,
        image_path="one.jpg",
        selection_source="stock",
        backgrounds_dir=backgrounds_dir,
    )
    assigned_existing = assign_background_for_job(
        db_conn,
        job_id=job_bound,
        concept_code=concept_code,
        rng=random.Random(1),
        backgrounds_dir=backgrounds_dir,
    )
    assert assigned_existing == str(bound_path)

    # Manual shared_params skips pool assignment
    skipped = assign_background_for_job(
        db_conn,
        job_id=job_manual_param,
        concept_code=concept_code,
        shared_params={"background_image": "/tmp/custom.jpg"},
        rng=random.Random(1),
        backgrounds_dir=backgrounds_dir,
    )
    assert skipped is None

    # Auto assignment picks remaining image in cycle 1 ("two.jpg")
    auto_picked = assign_background_for_job(
        db_conn,
        job_id=job_auto,
        concept_code=concept_code,
        rng=random.Random(1),
        backgrounds_dir=backgrounds_dir,
    )
    assert auto_picked == str((concept_dir / "two.jpg").resolve())

    # Next pick starts cycle 2 and does NOT repeat the immediately preceding "two.jpg"
    next_cycle_pick = pick_next_background(
        db_conn,
        concept_code,
        job_id=999,
        rng=random.Random(1),
        backgrounds_dir=backgrounds_dir,
    )
    assert next_cycle_pick is not None
    assert next_cycle_pick.name == "one.jpg"
    last_row = db_conn.execute(
        "SELECT cycle_number, selection_source FROM background_asset_usage WHERE job_id = 999"
    ).fetchone()
    assert dict(last_row) == {"cycle_number": 2, "selection_source": "auto"}
