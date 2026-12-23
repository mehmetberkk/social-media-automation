"""SQLite WAL bağlantısı, şema kurulumu ve yarım kalan iş kurtarma katmanı."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.config import EXPORTS_DIR, RENDERER_DIR, get_settings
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
    font_family TEXT DEFAULT 'Inter',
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
    origin TEXT NOT NULL DEFAULT 'builtin',
    recipe_json TEXT DEFAULT NULL,
    render_engine TEXT DEFAULT NULL,
    brief_tr TEXT DEFAULT NULL,
    preview_image_path TEXT DEFAULT NULL,
    is_active INTEGER NOT NULL DEFAULT 0 CHECK(is_active IN (0, 1)),
    overflow_validated INTEGER NOT NULL DEFAULT 0 CHECK(overflow_validated IN (0, 1)),
    visual_approved INTEGER DEFAULT 0,
    visual_approved_at TEXT,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT DEFAULT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaign_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    concept_code TEXT NOT NULL REFERENCES concept_templates(code),
    concept_version TEXT NOT NULL,
    target_date TEXT NOT NULL,
    shared_params TEXT NOT NULL DEFAULT '{}',
    branch_mode TEXT NOT NULL DEFAULT 'branch_varied' CHECK(branch_mode IN ('logo_only', 'branch_varied')),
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
    background_image_path TEXT,
    layout_overrides_json TEXT NOT NULL DEFAULT '{}',
    stock_photo_query TEXT,
    visual_qa_status TEXT DEFAULT NULL,
    visual_qa_report_json TEXT DEFAULT NULL,
    visual_qa_retry_count INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    error_log TEXT,
    output_dir TEXT,
    output_media_path TEXT,
    output_caption_path TEXT,
    output_metadata_path TEXT,
    render_started_at TEXT,
    published_at TEXT,
    status_history TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(batch_id, branch_id)
);

CREATE TABLE IF NOT EXISTS job_status_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES content_jobs(id) ON DELETE CASCADE,
    from_status TEXT,
    to_status TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'system',
    note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS publication_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES content_jobs(id) ON DELETE CASCADE,
    adapter_name TEXT NOT NULL,
    output_dir TEXT,
    media_path TEXT,
    status TEXT DEFAULT 'PUBLISHED',
    external_post_id TEXT,
    published_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS background_asset_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    concept_code TEXT NOT NULL,
    filename TEXT NOT NULL,
    cycle_number INTEGER NOT NULL,
    job_id INTEGER,
    used_at TEXT NOT NULL,
    selection_source TEXT NOT NULL DEFAULT 'auto' CHECK(selection_source IN ('auto', 'manual_pool', 'stock'))
);

CREATE TABLE IF NOT EXISTS stock_search_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL CHECK(provider IN ('unsplash', 'pixabay')),
    normalized_query TEXT NOT NULL,
    orientation TEXT NOT NULL CHECK(orientation IN ('landscape', 'portrait')),
    results_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    UNIQUE(provider, normalized_query, orientation)
);

CREATE TABLE IF NOT EXISTS stock_photo_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL CHECK(provider IN ('unsplash', 'pixabay')),
    photo_id TEXT NOT NULL,
    concept_code TEXT NOT NULL,
    photographer_name TEXT NOT NULL DEFAULT '',
    photographer_url TEXT NOT NULL DEFAULT '',
    source_page_url TEXT NOT NULL DEFAULT '',
    download_location TEXT,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    local_path TEXT NOT NULL,
    downloaded_at TEXT NOT NULL,
    pending_notification INTEGER NOT NULL DEFAULT 0 CHECK(pending_notification IN (0, 1)),
    UNIQUE(provider, photo_id, concept_code)
);

CREATE INDEX IF NOT EXISTS idx_content_jobs_status ON content_jobs(status);
CREATE INDEX IF NOT EXISTS idx_content_jobs_batch_id ON content_jobs(batch_id);
CREATE INDEX IF NOT EXISTS idx_campaign_batches_target_date ON campaign_batches(target_date);
CREATE INDEX IF NOT EXISTS idx_job_status_history_job_id ON job_status_history(job_id);
CREATE INDEX IF NOT EXISTS idx_publication_records_job_id ON publication_records(job_id);
CREATE INDEX IF NOT EXISTS idx_background_asset_usage_concept_cycle ON background_asset_usage(concept_code, cycle_number);
CREATE INDEX IF NOT EXISTS idx_background_asset_usage_job_id ON background_asset_usage(job_id);
CREATE INDEX IF NOT EXISTS idx_stock_search_cache_lookup ON stock_search_cache(provider, normalized_query, orientation, expires_at);
CREATE INDEX IF NOT EXISTS idx_stock_photo_assets_local_path ON stock_photo_assets(local_path);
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
    ("font_family", "TEXT DEFAULT 'Inter'"),
)

CONCEPT_TEMPLATE_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("visual_approved", "INTEGER DEFAULT 0"),
    ("visual_approved_at", "TEXT"),
    ("is_deleted", "INTEGER NOT NULL DEFAULT 0"),
    ("deleted_at", "TEXT DEFAULT NULL"),
    ("origin", "TEXT NOT NULL DEFAULT 'builtin'"),
    ("recipe_json", "TEXT DEFAULT NULL"),
    ("render_engine", "TEXT DEFAULT NULL"),
    ("brief_tr", "TEXT DEFAULT NULL"),
    ("preview_image_path", "TEXT DEFAULT NULL"),
)

PUBLICATION_RECORD_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("status", "TEXT DEFAULT 'PUBLISHED'"),
    ("external_post_id", "TEXT"),
)

CONTENT_JOB_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("generated_props_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("background_image_path", "TEXT"),
    ("output_dir", "TEXT"),
    ("error_log", "TEXT"),
    ("render_started_at", "TEXT"),
    ("layout_overrides_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("stock_photo_query", "TEXT"),
    ("visual_qa_status", "TEXT DEFAULT NULL"),
    ("visual_qa_report_json", "TEXT DEFAULT NULL"),
    ("visual_qa_retry_count", "INTEGER NOT NULL DEFAULT 0"),
)

BACKGROUND_ASSET_USAGE_MIGRATIONS: tuple[tuple[str, str], ...] = (
    (
        "selection_source",
        "TEXT NOT NULL DEFAULT 'auto' CHECK(selection_source IN ('auto', 'manual_pool', 'stock'))",
    ),
)

CAMPAIGN_BATCH_MIGRATIONS: tuple[tuple[str, str], ...] = (
    (
        "branch_mode",
        "TEXT NOT NULL DEFAULT 'branch_varied' CHECK(branch_mode IN ('logo_only', 'branch_varied'))",
    ),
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


def migrate_concept_templates(conn: sqlite3.Connection) -> list[str]:
    """Mevcut concept_templates tablosuna görsel onay sütunlarını güvenle ekler."""
    return _migrate_table_columns(conn, "concept_templates", CONCEPT_TEMPLATE_MIGRATIONS)


def migrate_publication_records(conn: sqlite3.Connection) -> list[str]:
    """Mevcut publication_records tablosuna durum ve harici gönderi sütunlarını güvenle ekler."""
    return _migrate_table_columns(conn, "publication_records", PUBLICATION_RECORD_MIGRATIONS)


def migrate_background_asset_usage(conn: sqlite3.Connection) -> list[str]:
    """Mevcut background_asset_usage tablosuna selection_source sütunu ve job_id indeksini ekler."""
    added = _migrate_table_columns(
        conn, "background_asset_usage", BACKGROUND_ASSET_USAGE_MIGRATIONS
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_background_asset_usage_job_id ON background_asset_usage(job_id)"
    )
    return added


def migrate_campaign_batches(conn: sqlite3.Connection) -> list[str]:
    """Mevcut campaign_batches tablosuna geriye uyumlu branch_mode sütununu ekler."""
    return _migrate_table_columns(conn, "campaign_batches", CAMPAIGN_BATCH_MIGRATIONS)


def init_db(conn: sqlite3.Connection) -> None:
    """Veritabanı tablolarını ve indekslerini kurar, eksik sütunları göçürür."""
    conn.executescript(SCHEMA_SQL)
    migrate_branch_accounts(conn)
    migrate_content_jobs(conn)
    migrate_concept_templates(conn)
    migrate_publication_records(conn)
    migrate_background_asset_usage(conn)
    migrate_campaign_batches(conn)
    conn.execute("PRAGMA user_version = 1")
    conn.commit()


def record_status_transition(
    conn: sqlite3.Connection,
    *,
    job_id: int | None,
    from_status: JobStatus | str | None,
    to_status: JobStatus | str,
    actor: str = "system",
    note: str | None = None,
    created_at: datetime | str | None = None,
) -> None:
    """Durum geçişini kalıcı job_status_history denetim tablosuna yazar."""
    if job_id is None:
        return
    from_val = from_status.value if isinstance(from_status, JobStatus) else from_status
    to_val = to_status.value if isinstance(to_status, JobStatus) else str(to_status)
    if isinstance(created_at, datetime):
        created_iso = created_at.isoformat()
    elif isinstance(created_at, str) and created_at:
        created_iso = created_at
    else:
        created_iso = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """
        INSERT INTO job_status_history (
            job_id, from_status, to_status, actor, note, created_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (job_id, from_val, to_val, actor, note, created_iso),
    )


def cleanup_render_temp_files(
    *,
    renderer_dir: Path | None = None,
    exports_dir: Path | None = None,
) -> int:
    """renderer/public/_job_assets altındaki sahipsiz klasörleri ve yarım .tmp dosyalarını temizler."""
    cleaned = 0
    resolved_renderer = Path(renderer_dir) if renderer_dir is not None else RENDERER_DIR
    job_assets_dir = resolved_renderer / "public" / "_job_assets"
    if job_assets_dir.is_dir():
        for entry in list(job_assets_dir.iterdir()):
            try:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                cleaned += 1
            except OSError:
                pass

    resolved_exports = Path(exports_dir) if exports_dir is not None else EXPORTS_DIR
    if resolved_exports.is_dir():
        for tmp_file in list(resolved_exports.rglob("*")):
            if not tmp_file.is_file():
                continue
            name = tmp_file.name
            if name.startswith(".tmp") or name.endswith(".tmp"):
                try:
                    tmp_file.unlink(missing_ok=True)
                    cleaned += 1
                except OSError:
                    pass

    return cleaned


def recover_interrupted_jobs(
    conn: sqlite3.Connection,
    now: datetime | None = None,
    *,
    renderer_dir: Path | None = None,
    exports_dir: Path | None = None,
) -> int:
    """Açılışta geçici dosyaları temizler, render ortasında kesilen işleri HATA'ya çeker.

    render_started_at IS NULL olan henüz başlamamış RENDER_KUYRUKTA işleri kuyrukta korunur.
    """
    cleanup_render_temp_files(renderer_dir=renderer_dir, exports_dir=exports_dir)

    timestamp = now or datetime.now(timezone.utc)
    timestamp_iso = timestamp.isoformat()
    updated_count = 0

    with conn:
        rows = conn.execute(
            """
            SELECT id, status_history
            FROM content_jobs
            WHERE status = ? AND render_started_at IS NOT NULL
            """,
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
                SET status = ?,
                    error_message = ?,
                    error_log = ?,
                    render_started_at = NULL,
                    status_history = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    JobStatus.HATA.value,
                    RECOVERY_MESSAGE,
                    RECOVERY_MESSAGE,
                    json.dumps(history, ensure_ascii=False),
                    timestamp_iso,
                    row["id"],
                ),
            )
            record_status_transition(
                conn,
                job_id=int(row["id"]),
                from_status=JobStatus.RENDER_KUYRUKTA,
                to_status=JobStatus.HATA,
                actor="system",
                note=RECOVERY_MESSAGE,
                created_at=timestamp,
            )
            updated_count += 1

    return updated_count


def initialize_database(
    db_path: Path | None = None,
    *,
    renderer_dir: Path | None = None,
    exports_dir: Path | None = None,
) -> sqlite3.Connection:
    """Bağlantıyı açar, şemayı kurar ve yarım kalan işleri kurtarır."""
    conn = get_connection(db_path)
    init_db(conn)
    recover_interrupted_jobs(
        conn,
        renderer_dir=renderer_dir,
        exports_dir=exports_dir,
    )
    return conn
