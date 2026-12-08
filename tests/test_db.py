"""Parti 1: Yapılandırma, SQLite şeması, Pydantic modelleri ve durum makinesi testleri."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app import config
from app.config import DB_PATH, Settings, TEMPLATES_DIR, ensure_directories
from app.db.database import (
    RECOVERY_MESSAGE,
    get_connection,
    init_db,
    initialize_database,
    recover_interrupted_jobs,
)
from app.db.models import (
    OUTPUT_PROFILES,
    BranchAccount,
    BranchAccountCreate,
    ConceptTemplateRecord,
    ContentJob,
    InvalidTransitionError,
    JobStatus,
    MediaType,
    PublicationRecord,
    slugify_tr,
)
from tests.conftest import insert_batch, insert_branch, insert_concept, insert_job


def test_schema_tables_wal_and_foreign_keys(db_conn: sqlite3.Connection) -> None:
    tables = {
        row["name"]
        for row in db_conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    assert {
        "branch_accounts",
        "concept_templates",
        "campaign_batches",
        "content_jobs",
        "job_status_history",
        "publication_records",
    }.issubset(tables)

    journal_mode = db_conn.execute("PRAGMA journal_mode").fetchone()[0]
    foreign_keys = db_conn.execute("PRAGMA foreign_keys").fetchone()[0]
    assert str(journal_mode).lower() == "wal"
    assert foreign_keys == 1


def test_init_db_is_idempotent(db_conn: sqlite3.Connection) -> None:
    init_db(db_conn)
    user_version = db_conn.execute("PRAGMA user_version").fetchone()[0]
    assert user_version == 1


def test_foreign_key_constraint_rejects_missing_batch(
    db_conn: sqlite3.Connection,
) -> None:
    branch_id = insert_branch(db_conn)
    with pytest.raises(sqlite3.IntegrityError):
        insert_job(db_conn, batch_id=99999, branch_id=branch_id)


def test_check_constraint_rejects_invalid_job_status(
    db_conn: sqlite3.Connection,
) -> None:
    branch_id = insert_branch(db_conn)
    insert_concept(db_conn)
    batch_id = insert_batch(db_conn)
    with pytest.raises(sqlite3.IntegrityError):
        insert_job(db_conn, batch_id=batch_id, branch_id=branch_id, status="BILINMEYEN")


def test_unique_slug_constraint_rejects_duplicate(
    db_conn: sqlite3.Connection,
) -> None:
    insert_branch(db_conn, slug="ankara-sube", handle="ankara_1")
    with pytest.raises(sqlite3.IntegrityError):
        insert_branch(db_conn, slug="ankara-sube", handle="ankara_2")


def test_content_job_happy_path_transitions() -> None:
    job = ContentJob(id=1, batch_id=1, branch_id=1)

    job = job.transition_to(JobStatus.METIN_HAZIR, note="Ajan metinleri üretti")
    job = job.transition_to(
        JobStatus.RENDER_KUYRUKTA, by_operator=True, note="Operatör onayladı"
    )
    job = job.transition_to(JobStatus.RENDER_EDILDI, note="Render tamamlandı")
    job = job.transition_to(JobStatus.ONAYLANDI, by_operator=True, note="Görsel onay")
    job = job.transition_to(JobStatus.PAYLASILDI, by_operator=True, note="Paylaşıldı")

    assert job.status == JobStatus.PAYLASILDI
    assert len(job.status_history) == 5
    assert [entry.to_status for entry in job.status_history] == [
        JobStatus.METIN_HAZIR,
        JobStatus.RENDER_KUYRUKTA,
        JobStatus.RENDER_EDILDI,
        JobStatus.ONAYLANDI,
        JobStatus.PAYLASILDI,
    ]


@pytest.mark.parametrize(
    ("start", "target"),
    [
        (JobStatus.TASLAK, JobStatus.RENDER_KUYRUKTA),
        (JobStatus.PAYLASILDI, JobStatus.TASLAK),
        (JobStatus.HATA, JobStatus.HATA),
    ],
)
def test_invalid_transitions_raise(start: JobStatus, target: JobStatus) -> None:
    job = ContentJob(id=1, batch_id=1, branch_id=1, status=start)
    with pytest.raises(InvalidTransitionError):
        job.transition_to(target, by_operator=True)


def test_operator_gate_blocks_render_queue_without_operator() -> None:
    job = ContentJob(id=1, batch_id=1, branch_id=1, status=JobStatus.METIN_HAZIR)
    with pytest.raises(InvalidTransitionError):
        job.transition_to(JobStatus.RENDER_KUYRUKTA, by_operator=False)


def test_transition_to_hata_sets_error_and_is_immutable() -> None:
    original = ContentJob(id=1, batch_id=1, branch_id=1, status=JobStatus.RENDER_KUYRUKTA)
    updated = original.transition_to(JobStatus.HATA, note="Logo dosyası bulunamadı")

    assert original.status == JobStatus.RENDER_KUYRUKTA
    assert original.error_message is None
    assert original.status_history == []

    assert updated.status == JobStatus.HATA
    assert updated.error_message == "Logo dosyası bulunamadı"
    assert len(updated.status_history) == 1
    assert updated.status_history[0].from_status == JobStatus.RENDER_KUYRUKTA
    assert updated.status_history[0].to_status == JobStatus.HATA


def test_recover_interrupted_jobs_marks_only_inflight_jobs_and_cleans_temp_files(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    b1 = insert_branch(db_conn, slug="sube-1", handle="sube_1")
    b2 = insert_branch(db_conn, slug="sube-2", handle="sube_2")
    b3 = insert_branch(db_conn, slug="sube-3", handle="sube_3")
    b4 = insert_branch(db_conn, slug="sube-4", handle="sube_4")
    insert_concept(db_conn)
    batch_id = insert_batch(db_conn)

    j_inflight = insert_job(
        db_conn, batch_id=batch_id, branch_id=b1, status=JobStatus.RENDER_KUYRUKTA
    )
    db_conn.execute(
        "UPDATE content_jobs SET render_started_at = ? WHERE id = ?",
        ("2026-12-02T15:55:00+00:00", j_inflight),
    )
    j_unstarted_queued = insert_job(
        db_conn, batch_id=batch_id, branch_id=b4, status=JobStatus.RENDER_KUYRUKTA
    )
    j_rendered = insert_job(
        db_conn, batch_id=batch_id, branch_id=b2, status=JobStatus.RENDER_EDILDI
    )
    j_text = insert_job(
        db_conn, batch_id=batch_id, branch_id=b3, status=JobStatus.METIN_HAZIR
    )
    db_conn.commit()

    fake_renderer = tmp_path / "renderer"
    orphan_asset_dir = fake_renderer / "public" / "_job_assets" / "job_99_dead"
    orphan_asset_dir.mkdir(parents=True)
    (orphan_asset_dir / "01_logo.png").write_bytes(b"PNG")

    fake_exports = tmp_path / "exports"
    export_branch_dir = fake_exports / "2026-12-02" / "sube-1"
    export_branch_dir.mkdir(parents=True)
    tmp_render_file = export_branch_dir / ".tmp_render_1_abcd.mp4"
    tmp_render_file.write_bytes(b"PARTIAL")
    good_media_file = export_branch_dir / "branded_reel_video.mp4"
    good_media_file.write_bytes(b"VALID")

    fixed_now = datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc)
    count = recover_interrupted_jobs(
        db_conn,
        now=fixed_now,
        renderer_dir=fake_renderer,
        exports_dir=fake_exports,
    )
    assert count == 1

    # Geçici dosyalar temizlenmiş, geçerli çıktı korunmuş olmalı
    assert not orphan_asset_dir.exists()
    assert not tmp_render_file.exists()
    assert good_media_file.is_file()

    row_inflight = db_conn.execute(
        "SELECT * FROM content_jobs WHERE id = ?", (j_inflight,)
    ).fetchone()
    job_inflight = ContentJob.from_row(row_inflight)
    assert job_inflight.status == JobStatus.HATA
    assert job_inflight.render_started_at is None
    assert job_inflight.error_message == RECOVERY_MESSAGE
    assert len(job_inflight.status_history) == 1
    assert job_inflight.status_history[-1].from_status == JobStatus.RENDER_KUYRUKTA
    assert job_inflight.status_history[-1].to_status == JobStatus.HATA

    audit_row = db_conn.execute(
        "SELECT * FROM job_status_history WHERE job_id = ?", (j_inflight,)
    ).fetchone()
    assert audit_row is not None
    assert audit_row["from_status"] == JobStatus.RENDER_KUYRUKTA.value
    assert audit_row["to_status"] == JobStatus.HATA.value
    assert audit_row["actor"] == "system"

    # Henüz başlamamış RENDER_KUYRUKTA işi kuyrukta korunmalı
    row_unstarted = db_conn.execute(
        "SELECT status, render_started_at FROM content_jobs WHERE id = ?",
        (j_unstarted_queued,),
    ).fetchone()
    assert row_unstarted["status"] == JobStatus.RENDER_KUYRUKTA.value
    assert row_unstarted["render_started_at"] is None

    row_rendered = db_conn.execute(
        "SELECT status FROM content_jobs WHERE id = ?", (j_rendered,)
    ).fetchone()
    row_text = db_conn.execute(
        "SELECT status FROM content_jobs WHERE id = ?", (j_text,)
    ).fetchone()
    assert row_rendered["status"] == JobStatus.RENDER_EDILDI.value
    assert row_text["status"] == JobStatus.METIN_HAZIR.value

    assert (
        recover_interrupted_jobs(
            db_conn,
            now=fixed_now,
            renderer_dir=fake_renderer,
            exports_dir=fake_exports,
        )
        == 0
    )


def test_initialize_database_creates_tables_on_new_file(tmp_path: Path) -> None:
    db_file = tmp_path / "yeni klasör" / "studio.db"
    conn = initialize_database(db_file)
    try:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "content_jobs" in tables
        assert db_file.exists()
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Kadıköy Şube", "kadikoy-sube"),
        ("İSTANBUL Üsküdar", "istanbul-uskudar"),
        ("  Çağlayan--Ğ ", "caglayan-g"),
    ],
)
def test_slugify_tr(raw: str, expected: str) -> None:
    assert slugify_tr(raw) == expected


def test_branch_account_validation_and_from_row(db_conn: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):
        BranchAccountCreate(
            slug="kadikoy-sube",
            handle="@Kadikoy_Dershane",
            display_name="Kadıköy Şube",
            city="İstanbul",
            district="Kadıköy",
            primary_color="red",
            secondary_color="#FFFFFF",
        )

    valid = BranchAccountCreate(
        slug="Yeşilbayır VIP",
        handle="@Kadikoy_Dershane",
        display_name="Kadıköy Şube",
        city="İstanbul",
        district="Kadıköy",
        primary_color="#112233",
        secondary_color="#445566",
    )
    assert valid.slug == "yesilbayir-vip"
    assert valid.handle == "kadikoy_dershane"

    upper_slug = BranchAccountCreate(
        slug="Mamakvip",
        handle="mamak_vip",
        display_name="Mamak VIP Şube",
        city="Ankara",
        district="Mamak",
        primary_color="#112233",
        secondary_color="#445566",
    )
    assert upper_slug.slug == "mamakvip"

    branch_id = insert_branch(db_conn)
    row = db_conn.execute(
        "SELECT * FROM branch_accounts WHERE id = ?", (branch_id,)
    ).fetchone()
    loaded = BranchAccount.from_row(row)
    assert loaded.slug == "kadikoy-sube"
    assert loaded.default_hashtags == ["#yks", "#kadikoy"]
    assert loaded.is_active is True


def test_concept_template_cannot_be_active_without_overflow_validation() -> None:
    with pytest.raises(ValidationError):
        ConceptTemplateRecord(
            code="yks_countdown",
            name="YKS Geri Sayım",
            version="1.0.0",
            media_type=MediaType.REELS,
            width=1080,
            height=1920,
            is_active=True,
            overflow_validated=False,
        )


def test_output_profiles_match_constitution() -> None:
    assert (OUTPUT_PROFILES[MediaType.REELS].width, OUTPUT_PROFILES[MediaType.REELS].height, OUTPUT_PROFILES[MediaType.REELS].extension) == (1080, 1920, "mp4")
    assert (OUTPUT_PROFILES[MediaType.VIDEO_STORY].width, OUTPUT_PROFILES[MediaType.VIDEO_STORY].height, OUTPUT_PROFILES[MediaType.VIDEO_STORY].extension) == (1080, 1920, "mp4")
    assert (OUTPUT_PROFILES[MediaType.STATIC_STORY].width, OUTPUT_PROFILES[MediaType.STATIC_STORY].height, OUTPUT_PROFILES[MediaType.STATIC_STORY].extension) == (1080, 1920, "jpg")
    assert (OUTPUT_PROFILES[MediaType.POST].width, OUTPUT_PROFILES[MediaType.POST].height, OUTPUT_PROFILES[MediaType.POST].extension) == (1080, 1350, "jpg")


def test_config_paths_and_settings_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    assert (config.BASE_DIR / "app").is_dir()
    assert TEMPLATES_DIR.name == "templates"

    for key in (
        "STUDIO_ENV",
        "STUDIO_DB_PATH",
        "STUDIO_EXPORTS_DIR",
        "STUDIO_LLM_PROVIDER",
        "STUDIO_LLM_MODEL",
        "STUDIO_LLM_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    default_settings = Settings(_env_file=None)
    assert default_settings.db_path == DB_PATH

    monkeypatch.setenv("STUDIO_LLM_PROVIDER", "ollama")
    env_settings = Settings(_env_file=None)
    assert env_settings.llm_provider == "ollama"

    custom_settings = Settings(
        _env_file=None,
        db_path=tmp_path / "custom db" / "studio.db",
        exports_dir=tmp_path / "custom exports",
    )
    ensure_directories(custom_settings)
    assert custom_settings.db_path.parent.is_dir()
    assert custom_settings.exports_dir.is_dir()


@pytest.mark.parametrize(
    ("start", "target"),
    [
        (JobStatus.TASLAK, JobStatus.REVIZE_GEREKLI),
        (JobStatus.METIN_HAZIR, JobStatus.HATA),
        (JobStatus.METIN_HAZIR, JobStatus.REVIZE_GEREKLI),
        (JobStatus.REVIZE_GEREKLI, JobStatus.HATA),
    ],
)
def test_extended_job_status_transitions(start: JobStatus, target: JobStatus) -> None:
    job = ContentJob(id=1, batch_id=1, branch_id=1, status=start)
    updated = job.transition_to(target, note="Durum güncellemesi")
    assert updated.status == target
    assert updated.status_history[-1].from_status == start
    assert updated.status_history[-1].to_status == target


def test_revize_gerekli_cannot_skip_to_onaylandi() -> None:
    job = ContentJob(id=1, batch_id=1, branch_id=1, status=JobStatus.REVIZE_GEREKLI)
    with pytest.raises(InvalidTransitionError):
        job.transition_to(JobStatus.ONAYLANDI, by_operator=True)


def test_t030_migrations_add_columns_safely_on_legacy_tables(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy_t030" / "studio.db"
    conn = get_connection(db_file)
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
                phone TEXT NOT NULL DEFAULT '',
                logo_path TEXT,
                primary_color TEXT NOT NULL,
                secondary_color TEXT NOT NULL,
                tone_notes TEXT NOT NULL DEFAULT '',
                default_hashtags TEXT NOT NULL DEFAULT '[]',
                is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE concept_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                version TEXT NOT NULL,
                media_type TEXT NOT NULL CHECK(media_type IN ('REELS', 'VIDEO_STORY', 'STATIC_STORY', 'POST')),
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                duration_seconds REAL,
                fps INTEGER,
                manifest_json TEXT NOT NULL,
                manifest_path TEXT,
                is_active INTEGER NOT NULL DEFAULT 0 CHECK(is_active IN (0, 1)),
                overflow_validated INTEGER NOT NULL DEFAULT 0 CHECK(overflow_validated IN (0, 1)),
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
                error_message TEXT,
                output_media_path TEXT,
                output_caption_path TEXT,
                output_metadata_path TEXT,
                published_at TEXT,
                status_history TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE publication_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                adapter_name TEXT NOT NULL,
                output_dir TEXT,
                media_path TEXT,
                published_at TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}'
            );
            """
        )
        now_iso = "2026-12-01T10:00:00+00:00"
        conn.execute(
            """
            INSERT INTO branch_accounts (
                slug, handle, display_name, city, district, primary_color, secondary_color,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("pilot-sube", "pilot_sube", "Pilot Şube", "İstanbul", "Kadıköy", "#112233", "#445566", now_iso, now_iso),
        )
        conn.execute(
            """
            INSERT INTO concept_templates (
                code, name, version, media_type, width, height, manifest_json,
                is_active, overflow_validated, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("brand_overlay_post", "Pilot Post", "1.0.0", "POST", 1080, 1350, "{}", 1, 1, now_iso, now_iso),
        )
        conn.execute(
            """
            INSERT INTO campaign_batches (concept_code, concept_version, target_date, created_at)
            VALUES (?, ?, ?, ?)
            """,
            ("brand_overlay_post", "1.0.0", "2026-12-02", now_iso),
        )
        conn.execute(
            """
            INSERT INTO content_jobs (batch_id, branch_id, created_at, updated_at)
            VALUES (1, 1, ?, ?)
            """,
            (now_iso, now_iso),
        )
        conn.execute(
            """
            INSERT INTO publication_records (job_id, adapter_name, output_dir, media_path, published_at, metadata_json)
            VALUES (1, 'local_export', 'exports/1', 'exports/1/post.jpg', ?, '{"ok": true}')
            """,
            (now_iso,),
        )
        conn.commit()

        init_db(conn)
        init_db(conn)

        branch_cols = {r["name"] for r in conn.execute("PRAGMA table_info(branch_accounts)").fetchall()}
        concept_cols = {r["name"] for r in conn.execute("PRAGMA table_info(concept_templates)").fetchall()}
        pub_cols = {r["name"] for r in conn.execute("PRAGMA table_info(publication_records)").fetchall()}

        assert "font_family" in branch_cols
        assert {"visual_approved", "visual_approved_at"}.issubset(concept_cols)
        assert {"status", "external_post_id"}.issubset(pub_cols)

        branch_row = conn.execute("SELECT * FROM branch_accounts WHERE slug = 'pilot-sube'").fetchone()
        assert branch_row["font_family"] == "Inter"
        assert BranchAccount.from_row(branch_row).font_family == "Inter"

        concept_row = conn.execute("SELECT * FROM concept_templates WHERE code = 'brand_overlay_post'").fetchone()
        assert concept_row["visual_approved"] == 0
        assert concept_row["visual_approved_at"] is None
        assert concept_row["is_active"] == 1

        pub_row = conn.execute("SELECT * FROM publication_records WHERE job_id = 1").fetchone()
        pub_model = PublicationRecord.from_row(pub_row)
        assert pub_model.status == "PUBLISHED"
        assert pub_model.external_post_id is None
        assert pub_model.metadata == {"ok": True}
    finally:
        conn.close()
