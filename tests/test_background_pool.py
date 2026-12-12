"""Konsept bazlı rastgele arka plan havuzu ve render entegrasyonu çevrimdışı testleri."""

from __future__ import annotations

import json
import random
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app import config as app_config
from app.db.database import get_connection, init_db
from app.db.models import JobStatus
from app.services import background_pool
from app.services.background_pool import (
    assign_background_for_job,
    ensure_background_dirs,
    parse_background_preset,
    pick_next_background,
)
from app.services.render_worker import MockRenderer, RemotionRenderer, RenderWorker


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _create_sample_backgrounds(concept_dir: Path, names: list[str]) -> list[Path]:
    concept_dir.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    for name in names:
        path = concept_dir / name
        path.write_bytes(b"fake-image-bytes-" + name.encode("utf-8"))
        created.append(path)
    return created


def _seed_minimal_job(
    conn: sqlite3.Connection,
    *,
    concept_code: str = "brand_overlay_post",
    shared_params: dict | None = None,
    generated_props: dict | None = None,
    status: JobStatus = JobStatus.RENDER_KUYRUKTA,
) -> int:
    now = _now_iso()
    manifest = {
        "code": concept_code,
        "name": "Marka Katmanı Postu",
        "version": "1.0.0",
        "media_type": "POST",
        "width": 1080,
        "height": 1350,
        "fps": 30,
        "duration_frames": 1,
        "renderer_composition_id": "BrandOverlayPost",
        "shared_fields": [],
        "text_fields": [
            {
                "name": "headline",
                "label": "Başlık",
                "type": "text",
                "required": True,
                "max_chars": 60,
                "max_lines": 2,
            }
        ],
        "caption_rules": {"required": True, "max_chars": 300},
        "overflow_validated": True,
        "is_active": True,
    }
    with conn:
        conn.execute(
            """
            INSERT INTO concept_templates (
                code, name, version, media_type, width, height,
                manifest_json, is_active, overflow_validated, visual_approved,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                concept_code,
                manifest["name"],
                manifest["version"],
                "POST",
                1080,
                1350,
                json.dumps(manifest, ensure_ascii=False),
                1,
                1,
                1,
                now,
                now,
            ),
        )
        branch_cur = conn.execute(
            """
            INSERT INTO branch_accounts (
                slug, handle, display_name, city, district,
                primary_color, secondary_color, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "kadikoy",
                "@kadikoy",
                "Kadıköy Şube",
                "İstanbul",
                "Kadıköy",
                "#112233",
                "#445566",
                now,
                now,
            ),
        )
        branch_id = int(branch_cur.lastrowid)
        batch_cur = conn.execute(
            """
            INSERT INTO campaign_batches (
                concept_code, concept_version, target_date, shared_params, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                concept_code,
                "1.0.0",
                "2026-12-20",
                json.dumps(shared_params or {}, ensure_ascii=False),
                now,
            ),
        )
        batch_id = int(batch_cur.lastrowid)
        text_fields = {"headline": "Yeni Dönem Kayıtları Başladı"}
        job_cur = conn.execute(
            """
            INSERT INTO content_jobs (
                batch_id, branch_id, status, text_fields, caption, hashtags,
                generated_props_json, revision, status_history, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                branch_id,
                status.value,
                json.dumps(text_fields, ensure_ascii=False),
                "Kadıköy şubemizde yeni dönem kayıtları başladı.",
                "[]",
                json.dumps(generated_props or {}, ensure_ascii=False),
                0,
                "[]",
                now,
                now,
            ),
        )
        return int(job_cur.lastrowid)


def test_ensure_background_dirs_and_config_constant(tmp_path: Path) -> None:
    assert app_config.BACKGROUNDS_DIR == app_config.DATA_DIR / "assets" / "backgrounds"

    created = ensure_background_dirs(
        ["brand_overlay_post", "editorial_card_post", "../bad"],
        backgrounds_dir=tmp_path / "backgrounds",
    )
    assert len(created) == 2
    assert (tmp_path / "backgrounds" / "brand_overlay_post").is_dir()
    assert (tmp_path / "backgrounds" / "editorial_card_post").is_dir()
    assert not (tmp_path / "bad").exists()


def test_init_db_migrates_background_table_and_column(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(
            """
            CREATE TABLE branch_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                handle TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                city TEXT NOT NULL,
                district TEXT NOT NULL,
                primary_color TEXT NOT NULL,
                secondary_color TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE concept_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                version TEXT NOT NULL,
                media_type TEXT NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                manifest_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE campaign_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concept_code TEXT NOT NULL,
                concept_version TEXT NOT NULL,
                target_date TEXT NOT NULL,
                shared_params TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            CREATE TABLE content_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER NOT NULL,
                branch_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'TASLAK',
                text_fields TEXT NOT NULL DEFAULT '{}',
                caption TEXT NOT NULL DEFAULT '',
                hashtags TEXT NOT NULL DEFAULT '[]',
                revision INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        init_db(conn)
        init_db(conn)

        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(content_jobs)").fetchall()
        }
        assert "background_image_path" in cols

        usage_table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='background_asset_usage'"
        ).fetchone()
        assert usage_table is not None
    finally:
        conn.close()


def test_pick_next_background_exhausts_cycle_and_avoids_immediate_repeat(
    tmp_path: Path,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    concept_code = "brand_overlay_post"
    concept_dir = backgrounds_dir / concept_code
    _create_sample_backgrounds(
        concept_dir,
        ["bg1.jpg", "bg2.png", "bg3.webp", "ignored.txt"],
    )

    for seed in range(12):
        db_path = tmp_path / f"pool_{seed}.db"
        conn = get_connection(db_path)
        try:
            init_db(conn)
            rng = random.Random(seed)
            first_cycle = [
                pick_next_background(
                    conn,
                    concept_code,
                    job_id=i + 1,
                    rng=rng,
                    backgrounds_dir=backgrounds_dir,
                )
                for i in range(3)
            ]
            assert all(path is not None and path.is_file() for path in first_cycle)
            first_names = [path.name for path in first_cycle if path is not None]
            assert set(first_names) == {"bg1.jpg", "bg2.png", "bg3.webp"}
            assert len(set(first_names)) == 3

            fourth = pick_next_background(
                conn,
                concept_code,
                job_id=4,
                rng=rng,
                backgrounds_dir=backgrounds_dir,
            )
            assert fourth is not None
            assert fourth.name != first_names[-1]

            rows = conn.execute(
                """
                SELECT filename, cycle_number, job_id
                FROM background_asset_usage
                WHERE concept_code = ?
                ORDER BY id ASC
                """,
                (concept_code,),
            ).fetchall()
            assert [row["cycle_number"] for row in rows] == [1, 1, 1, 2]
            assert [row["job_id"] for row in rows] == [1, 2, 3, 4]
        finally:
            conn.close()


def test_empty_background_dir_returns_none_and_keeps_render_working(
    tmp_path: Path,
    monkeypatch,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    (backgrounds_dir / "brand_overlay_post").mkdir(parents=True)
    monkeypatch.setattr(background_pool, "BACKGROUNDS_DIR", backgrounds_dir)

    db_path = tmp_path / "empty_pool.db"
    conn = get_connection(db_path)
    try:
        init_db(conn)
        assert (
            pick_next_background(
                conn,
                "brand_overlay_post",
                backgrounds_dir=backgrounds_dir,
            )
            is None
        )
        assert (
            pick_next_background(
                conn,
                "missing_concept",
                backgrounds_dir=backgrounds_dir,
            )
            is None
        )
        job_id = _seed_minimal_job(conn, concept_code="brand_overlay_post")
    finally:
        conn.close()

    renderer = MockRenderer()
    worker = RenderWorker(
        db_path=db_path,
        renderer=renderer,
        exports_dir=tmp_path / "exports",
    )
    rendered = worker.process_job(job_id)
    assert rendered.status == JobStatus.RENDER_EDILDI, rendered.error_message
    assert len(renderer.calls) == 1
    assert "background_image" not in renderer.calls[0]["props"]

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT background_image_path FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        assert row["background_image_path"] is None
    finally:
        conn.close()


def test_rerender_preserves_assigned_background_and_manual_overrides_pool(
    tmp_path: Path,
    monkeypatch,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    concept_code = "brand_overlay_post"
    _create_sample_backgrounds(
        backgrounds_dir / concept_code,
        ["alpha.jpg", "beta.png", "gamma.webp"],
    )
    monkeypatch.setattr(background_pool, "BACKGROUNDS_DIR", backgrounds_dir)

    db_path = tmp_path / "rerender.db"
    conn = get_connection(db_path)
    try:
        init_db(conn)
        job_id = _seed_minimal_job(conn, concept_code=concept_code)
    finally:
        conn.close()

    renderer = MockRenderer()
    worker = RenderWorker(
        db_path=db_path,
        renderer=renderer,
        exports_dir=tmp_path / "exports",
    )

    first_result = worker.process_job(job_id)
    assert first_result.status == JobStatus.RENDER_EDILDI, first_result.error_message
    first_bg = renderer.calls[0]["props"]["background_image"]
    assert Path(first_bg).is_file()

    # İşi yeniden kuyruğa al ve tekrar render et -> aynı görsel korunmalı
    conn = get_connection(db_path)
    try:
        revised = first_result.transition_to(
            JobStatus.REVIZE_GEREKLI,
            by_operator=True,
            note="Yeniden render testi",
        ).transition_to(
            JobStatus.METIN_HAZIR,
            note="Yeniden render için hazır",
        )
        with conn:
            conn.execute(
                "UPDATE content_jobs SET status = ?, status_history = ? WHERE id = ?",
                (
                    revised.status.value,
                    json.dumps([e.model_dump(mode="json") for e in revised.status_history]),
                    job_id,
                ),
            )
        worker.enqueue_job(conn, job_id, by_operator=True)
    finally:
        conn.close()

    second_result = worker.process_job(job_id)
    assert second_result.status == JobStatus.RENDER_EDILDI, second_result.error_message
    second_bg = renderer.calls[1]["props"]["background_image"]
    assert second_bg == first_bg

    conn = get_connection(db_path)
    try:
        usage_count = conn.execute(
            "SELECT COUNT(*) FROM background_asset_usage WHERE job_id = ?",
            (job_id,),
        ).fetchone()[0]
        assert usage_count == 1

        stored_bg = conn.execute(
            "SELECT background_image_path FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()[0]
        assert stored_bg == first_bg

        # Operatör manuel background_image verdiyse havuzdan çekme yapılmamalı
        manual_file = tmp_path / "manual_bg.jpg"
        manual_file.write_bytes(b"manual-bg")
        manual_cur = conn.execute(
            """
            INSERT INTO campaign_batches (
                concept_code, concept_version, target_date, shared_params, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                concept_code,
                "1.0.0",
                "2026-12-21",
                json.dumps({"background_image": str(manual_file)}),
                _now_iso(),
            ),
        )
        manual_batch_id = int(manual_cur.lastrowid)
        manual_job_cur = conn.execute(
            """
            INSERT INTO content_jobs (
                batch_id, branch_id, status, text_fields, caption, hashtags,
                generated_props_json, revision, status_history, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                manual_batch_id,
                1,
                JobStatus.RENDER_KUYRUKTA.value,
                json.dumps({"headline": "Manuel Başlık"}),
                "Manuel caption",
                "[]",
                "{}",
                0,
                "[]",
                _now_iso(),
                _now_iso(),
            ),
        )
        manual_job_id = int(manual_job_cur.lastrowid)
        assigned = assign_background_for_job(
            conn,
            job_id=manual_job_id,
            concept_code=concept_code,
            shared_params={"background_image": str(manual_file)},
            backgrounds_dir=backgrounds_dir,
        )
        assert assigned is None
        total_usage = conn.execute(
            "SELECT COUNT(*) FROM background_asset_usage"
        ).fetchone()[0]
        assert total_usage == 1
    finally:
        conn.close()


def test_remotion_renderer_stages_background_image_safely(tmp_path: Path) -> None:
    renderer_dir = tmp_path / "renderer"
    (renderer_dir / "public").mkdir(parents=True)
    bg_source = tmp_path / "data" / "assets" / "backgrounds" / "brand_overlay_post" / "hero.png"
    bg_source.parent.mkdir(parents=True)
    bg_source.write_bytes(b"png-bytes")

    remotion = RemotionRenderer(renderer_dir=renderer_dir, base_dir=tmp_path)
    staged, stage_dir = remotion._stage_job_assets(
        42,
        {
            "background_image": str(bg_source),
            "shared_params": {},
            "text_fields": {"headline": "Test"},
            "brand_props": {},
        },
    )
    assert staged["background_image"].startswith("_job_assets/job_42_")
    assert staged["background_image"].endswith("_hero.png")
    copied_path = renderer_dir / "public" / staged["background_image"]
    assert copied_path.is_file()
    assert copied_path.read_bytes() == b"png-bytes"
    assert stage_dir.is_dir()


def test_parse_background_preset() -> None:
    assert parse_background_preset("split_yellow_01.jpeg") == {
        "designVariant": "split_left",
        "themeVariant": "yellow",
        "logoTone": "dark",
    }
    assert parse_background_preset("top_navy_02.png") == {
        "designVariant": "top_hero",
        "themeVariant": "navy",
        "logoTone": "light",
    }
    assert parse_background_preset("center_light_01.webp") == {
        "designVariant": "center_stage",
        "themeVariant": "light",
        "logoTone": "dark",
    }
    assert parse_background_preset("bottom_navy_01.jpeg") == {
        "designVariant": "bottom_band",
        "themeVariant": "navy",
        "logoTone": "light",
    }
    assert parse_background_preset("pusula.jpeg") is None


def test_create_batch_diversifies_pool_backgrounds(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from app.services.template_registry import approve_and_activate_template
    from app.web_app import create_app

    db_path = tmp_path / "test_pool_batch.db"
    backgrounds_dir = tmp_path / "backgrounds"
    pool_dir = backgrounds_dir / "scholarship_exam_post"
    _create_sample_backgrounds(
        pool_dir,
        [
            "top_navy_01.jpeg",
            "top_navy_02.jpeg",
            "split_yellow_01.jpeg",
            "center_light_01.jpeg",
        ],
    )

    app = create_app(
        db_path=db_path,
        base_dir=tmp_path,
        backgrounds_dir=backgrounds_dir,
        exports_dir=tmp_path / "exports",
        campaign_assets_dir=tmp_path / "campaign_assets",
        logos_dir=tmp_path / "logos",
        templates_dir=app_config.TEMPLATES_DIR,
    )

    with TestClient(app) as client:
        conn = get_connection(db_path)
        try:
            approve_and_activate_template(conn, "scholarship_exam_post")
            for idx, (slug, name) in enumerate(
                [
                    ("sube-a", "Şube A"),
                    ("sube-b", "Şube B"),
                    ("sube-c", "Şube C"),
                ],
                start=1,
            ):
                logo_file = tmp_path / "logos" / f"{slug}.png"
                logo_file.parent.mkdir(parents=True, exist_ok=True)
                logo_file.write_bytes(b"\x89PNG\r\n\x1a\n")
                conn.execute(
                    """
                    INSERT INTO branch_accounts (
                        slug, display_name, handle, phone, phone_primary, city, district,
                        address, application_url, logo_path, primary_color, secondary_color,
                        is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        slug,
                        name,
                        slug.replace("-", "_"),
                        "0212 000 00 00",
                        "0212 000 00 00",
                        "İstanbul",
                        "Kadıköy",
                        "Adres",
                        "https://example.com",
                        str(logo_file),
                        "#0B1F3A",
                        "#F5B800",
                        _now_iso(),
                        _now_iso(),
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        resp = client.post(
            "/batches",
            data={
                "concept_code": "scholarship_exam_post",
                "target_date": "2026-12-20",
                "branch_ids": ["1", "2", "3"],
            },
            follow_redirects=False,
        )
        assert resp.status_code == 303

        conn = get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT id, background_image_path, layout_overrides_json FROM content_jobs ORDER BY id ASC"
            ).fetchall()
        finally:
            conn.close()

        assert len(rows) == 3
        filenames = [Path(r["background_image_path"]).name for r in rows]
        assert len(set(filenames)) == 3

        variants = [json.loads(r["layout_overrides_json"])["designVariant"] for r in rows]
        assert variants[0] != variants[1] and variants[1] != variants[2]

        for r, expected_name in zip(rows, filenames):
            ctx_resp = client.get(f"/api/jobs/{r['id']}/editor-context")
            assert ctx_resp.status_code == 200
            job_payload = ctx_resp.json()["job"]
            assert job_payload["background_source"]["provider"] == "local_pool"
            assert job_payload["background_source"]["photo_id"] == expected_name
            expected_preset = parse_background_preset(expected_name)
            assert expected_preset is not None
            assert job_payload["layout_overrides"]["designVariant"] == expected_preset["designVariant"]
            assert job_payload["layout_overrides"]["themeVariant"] == expected_preset["themeVariant"]
            assert job_payload["layout_overrides"]["logoTone"] == expected_preset["logoTone"]
            assert job_payload["layout_overrides"]["overlayMode"] == "clean"
