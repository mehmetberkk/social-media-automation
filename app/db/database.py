"""SQLite WAL bağlantısı, şema kurulumu ve yarım kalan iş kurtarma katmanı."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.config import get_settings
from app.db.models import JobStatus, StatusHistoryEntry, validate_transition

RECOVERY_MESSAGE = "Uygulama render sırasında kapandı; iş yeniden denenebilir."

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS branch_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    handle TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    city TEXT NOT NULL,
    district TEXT NOT NULL,
    phone TEXT NOT NULL DEFAULT '',
    phone_primary TEXT NOT NULL DEFAULT '',
    phone_secondary TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    application_url TEXT NOT NULL DEFAULT '',
    brand_tagline TEXT NOT NULL DEFAULT '',
    logo_path TEXT,
    logo_dark_path TEXT,
    primary_color TEXT NOT NULL,
    secondary_color TEXT NOT NULL,
    font_family TEXT,
    tone_notes TEXT NOT NULL DEFAULT '',
    default_hashtags TEXT NOT NULL DEFAULT '[]',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS concept_templates (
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

CREATE TABLE IF NOT EXISTS campaign_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    concept_code TEXT NOT NULL REFERENCES concept_templates(code),
    concept_version TEXT NOT NULL,
    target_date TEXT NOT NULL,
    shared_params TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS content_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES campaign_batches(id) ON DELETE CASCADE,
    branch_id INTEGER NOT NULL REFERENCES branch_accounts(id),
    status TEXT NOT NULL DEFAULT 'TASLAK' CHECK(
        status IN (
            'TASLAK',
            'METIN_HAZIR',
            'RENDER_KUYRUKTA',
            'RENDER_EDILDI',
            'ONAYLANDI',
            'PAYLASILDI',
            'REVIZE_GEREKLI',
            'HATA'
        )
    ),
    text_fields TEXT NOT NULL DEFAULT '{}',
    caption TEXT NOT NULL DEFAULT '',
    hashtags TEXT NOT NULL DEFAULT '[]',
    generated_props_json TEXT NOT NULL DEFAULT '{}',
    revision INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    error_log TEXT,
    output_dir TEXT,
    output_media_path TEXT,
    output_caption_path TEXT,
    output_metadata_path TEXT,
    published_at TEXT,
    status_history TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(batch_id, branch_id)
);

CREATE INDEX IF NOT EXISTS idx_content_jobs_status ON content_jobs(status);
CREATE INDEX IF NOT EXISTS idx_content_jobs_batch_id ON content_jobs(batch_id);
CREATE INDEX IF NOT EXISTS idx_campaign_batches_target_date ON campaign_batches(target_date);
"""


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """WAL modu ve yabancı anahtarlar etkin bir SQLite bağlantısı döndürür."""
    target_path = db_path if db_path is not None else get_settings().db_path
    target_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


BRANCH_ACCOUNT_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("logo_dark_path", "TEXT"),
    ("phone_primary", "TEXT NOT NULL DEFAULT ''"),
    ("phone_secondary", "TEXT NOT NULL DEFAULT ''"),
    ("address", "TEXT NOT NULL DEFAULT ''"),
    ("application_url", "TEXT NOT NULL DEFAULT ''"),
    ("brand_tagline", "TEXT NOT NULL DEFAULT ''"),
)

CONTENT_JOB_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("generated_props_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("output_dir", "TEXT"),
    ("error_log", "TEXT"),
)


def _migrate_table_columns(
    conn: sqlite3.Connection,
    table_name: str,
    migrations: tuple[tuple[str, str], ...],
) -> list[str]:
    existing_columns = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    }
    added: list[str] = []
    for column_name, column_def in migrations:
        if column_name not in existing_columns:
            conn.execute(
                f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}"
            )
            added.append(column_name)
    return added


def migrate_branch_accounts(conn: sqlite3.Connection) -> list[str]:
    """Mevcut branch_accounts tablosuna eksik yeni marka sütunlarını güvenle ekler."""
    return _migrate_table_columns(conn, "branch_accounts", BRANCH_ACCOUNT_MIGRATIONS)


def migrate_content_jobs(conn: sqlite3.Connection) -> list[str]:
    """Mevcut content_jobs tablosuna eksik üretim ve çıktı sütunlarını güvenle ekler."""
    return _migrate_table_columns(conn, "content_jobs", CONTENT_JOB_MIGRATIONS)


def init_db(conn: sqlite3.Connection) -> None:
    """Veritabanı tablolarını ve indekslerini kurar, eksik sütunları göçürür."""
    conn.executescript(SCHEMA_SQL)
    migrate_branch_accounts(conn)
    migrate_content_jobs(conn)
    conn.execute("PRAGMA user_version = 1")
    conn.commit()


def recover_interrupted_jobs(
    conn: sqlite3.Connection,
    now: datetime | None = None,
) -> int:
    """Açılışta RENDER_KUYRUKTA durumunda kalmış işleri HATA durumuna çeker."""
    timestamp = now or datetime.now(timezone.utc)
    timestamp_iso = timestamp.isoformat()
    updated_count = 0

    with conn:
        rows = conn.execute(
            "SELECT id, status_history FROM content_jobs WHERE status = ?",
            (JobStatus.RENDER_KUYRUKTA.value,),
        ).fetchall()

        for row in rows:
            validate_transition(JobStatus.RENDER_KUYRUKTA, JobStatus.HATA)
            history = json.loads(row["status_history"]) if row["status_history"] else []
            entry = StatusHistoryEntry(
                from_status=JobStatus.RENDER_KUYRUKTA,
                to_status=JobStatus.HATA,
                at=timestamp,
                note=RECOVERY_MESSAGE,
            ).model_dump(mode="json")
            history.append(entry)

            conn.execute(
                """
                UPDATE content_jobs
                SET status = ?, error_message = ?, status_history = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    JobStatus.HATA.value,
                    RECOVERY_MESSAGE,
                    json.dumps(history, ensure_ascii=False),
                    timestamp_iso,
                    row["id"],
                ),
            )
            updated_count += 1

    return updated_count


def initialize_database(db_path: Path | None = None) -> sqlite3.Connection:
    """Bağlantıyı açar, şemayı kurar ve yarım kalan işleri kurtarır."""
    conn = get_connection(db_path)
    init_db(conn)
    recover_interrupted_jobs(conn)
    return conn
