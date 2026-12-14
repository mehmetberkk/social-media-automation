"""Parti 1 testleri için ortak SQLite fikstürleri ve ekleme yardımcıları."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.config import get_settings
from app.db.database import get_connection, init_db
from app.db.models import JobStatus


@pytest.fixture(autouse=True)
def _isolate_test_llm_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """Yerel .env içinde Gemini aktif olsa bile test koşularını varsayılan olarak mock sağlayıcıda izole eder."""
    monkeypatch.setenv("STUDIO_LLM_PROVIDER", "mock")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


@pytest.fixture
def db_conn(tmp_path: Path) -> sqlite3.Connection:
    """Boşluk ve Türkçe karakter içeren geçici yolda WAL etkin SQLite bağlantısı sağlar."""
    db_file = tmp_path / "klasör boşluk" / "studio.db"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        yield conn
    finally:
        conn.close()


def insert_branch(
    conn: sqlite3.Connection,
    *,
    slug: str = "kadikoy-sube",
    handle: str = "kadikoy_dershane",
    display_name: str = "Kadıköy Şube",
    city: str = "İstanbul",
    district: str = "Kadıköy",
) -> int:
    """Testler için branch_accounts tablosuna örnek şube ekler ve kimliğini döndürür."""
    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        """
        INSERT INTO branch_accounts (
            slug, handle, display_name, city, district, phone, logo_path,
            primary_color, secondary_color, font_family, tone_notes,
            default_hashtags, is_active, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            slug,
            handle,
            display_name,
            city,
            district,
            "0216 000 00 00",
            None,
            "#112233",
            "#445566",
            "Inter",
            "Samimi ve motive edici",
            json.dumps(["#yks", "#kadikoy"], ensure_ascii=False),
            1,
            now,
            now,
        ),
    )
    conn.commit()
    return int(cursor.lastrowid)


def insert_concept(
    conn: sqlite3.Connection,
    *,
    code: str = "yks_countdown",
    name: str = "YKS Geri Sayım",
    version: str = "1.0.0",
    media_type: str = "REELS",
    width: int = 1080,
    height: int = 1920,
) -> int:
    """Testler için concept_templates tablosuna örnek konsept ekler."""
    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        """
        INSERT INTO concept_templates (
            code, name, version, media_type, width, height, duration_seconds, fps,
            manifest_json, manifest_path, is_active, overflow_validated,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            code,
            name,
            version,
            media_type,
            width,
            height,
            15.0,
            30,
            json.dumps({"code": code, "version": version}),
            None,
            1,
            1,
            now,
            now,
        ),
    )
    conn.commit()
    return int(cursor.lastrowid)


def insert_batch(
    conn: sqlite3.Connection,
    *,
    concept_code: str = "yks_countdown",
    concept_version: str = "1.0.0",
    target_date: str = "2026-12-03",
) -> int:
    """Testler için campaign_batches tablosuna örnek parti ekler."""
    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        """
        INSERT INTO campaign_batches (
            concept_code, concept_version, target_date, shared_params, created_at
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (concept_code, concept_version, target_date, "{}", now),
    )
    conn.commit()
    return int(cursor.lastrowid)


def insert_job(
    conn: sqlite3.Connection,
    *,
    batch_id: int,
    branch_id: int,
    status: JobStatus | str = JobStatus.TASLAK,
    status_history: list[dict] | None = None,
) -> int:
    """Testler için content_jobs tablosuna örnek iş kaydı ekler."""
    now = datetime.now(timezone.utc).isoformat()
    status_value = status.value if isinstance(status, JobStatus) else status
    cursor = conn.execute(
        """
        INSERT INTO content_jobs (
            batch_id, branch_id, status, text_fields, caption, hashtags,
            revision, error_message, status_history, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            branch_id,
            status_value,
            "{}",
            "",
            "[]",
            0,
            None,
            json.dumps(status_history or [], ensure_ascii=False),
            now,
            now,
        ),
    )
    conn.commit()
    return int(cursor.lastrowid)
