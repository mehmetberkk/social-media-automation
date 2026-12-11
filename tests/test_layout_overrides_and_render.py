"""LayoutOverrides şeması, revizyon arşivi, metadata.json ve render izolasyonu testleri (T038)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import TEMPLATES_DIR
from app.db.database import get_connection, init_db
from app.db.models import JobStatus, LayoutOverrides, parse_layout_overrides
from app.services.render_worker import MockRenderer, RenderWorker
from app.services.template_registry import sync_templates
from tests.conftest import insert_batch, insert_branch, insert_job

CONCEPT = "brand_overlay_post"
OVERRIDES = {"version": 1, "blocks": {"footer_logo": {"dx": 12.0, "dy": -8.0, "scale": 1.2}}}


class _Env:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "render klasör"
        self.db_path = self.root / "studio.db"
        self.exports = self.root / "exports"
        self.renderer = MockRenderer()
        self.worker = RenderWorker(
            db_path=self.db_path,
            renderer=self.renderer,
            exports_dir=self.exports,
            output_validator=lambda path, media_type: None,
        )
        conn = get_connection(self.db_path)
        init_db(conn)
        sync_templates(conn, TEMPLATES_DIR)
        self.batch_id = insert_batch(conn, concept_code=CONCEPT)
        conn.close()
        self.bg = self.root / "arka plan.jpg"
        self.bg.write_bytes(b"\xff\xd8\xff\xd9")

    def add_job(self, slug: str, overrides_json: str = "{}") -> int:
        conn = get_connection(self.db_path)
        try:
            branch_id = insert_branch(conn, slug=slug, handle=f"{slug}_h", display_name=slug.title())
            job_id = insert_job(
                conn,
                batch_id=self.batch_id,
                branch_id=branch_id,
                status=JobStatus.RENDER_KUYRUKTA,
            )
            conn.execute(
                """
                UPDATE content_jobs
                SET text_fields = ?, caption = 'Açıklama', layout_overrides_json = ?,
                    background_image_path = ?
                WHERE id = ?
                """,
                (
                    json.dumps({"caption_hook": f"Kısa kanca {slug}"}, ensure_ascii=False),
                    overrides_json,
                    str(self.bg),
                    job_id,
                ),
            )
            conn.commit()
            return job_id
        finally:
            conn.close()

    def requeue(self, job_id: int, overrides_json: str | None = None) -> None:
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                "UPDATE content_jobs SET status = ?, layout_overrides_json = COALESCE(?, layout_overrides_json) WHERE id = ?",
                (JobStatus.RENDER_KUYRUKTA.value, overrides_json, job_id),
            )
            conn.commit()
        finally:
            conn.close()

    def row(self, job_id: int) -> sqlite3.Row:
        conn = get_connection(self.db_path)
        try:
            return conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
        finally:
            conn.close()

    def export_dir(self, job_id: int) -> Path:
        return Path(self.row(job_id)["output_media_path"]).parent


@pytest.fixture
def env(tmp_path: Path) -> _Env:
    return _Env(tmp_path)


# --- şema sınırları -------------------------------------------------------------


def test_schema_accepts_valid_v1_and_defaults() -> None:
    parsed = parse_layout_overrides(OVERRIDES)

    assert parsed is not None and not parsed.is_empty
    assert parsed.blocks["footer_logo"].scale == 1.2
    assert LayoutOverrides().is_empty


@pytest.mark.parametrize(
    "payload",
    [
        {"version": 2},
        {"version": True},
        {"version": 1, "ekstra": 1},
        {"version": 1, "blocks": {"bilinmeyen_blok": {"dx": 0, "dy": 0, "scale": 1}}},
        {"version": 1, "blocks": {"footer_logo": {"dx": 1e9, "dy": 0, "scale": 1}}},
        {"version": 1, "blocks": {"footer_logo": {"dx": 0, "dy": 0, "scale": 0}}},
        {"version": 1, "blocks": {"footer_logo": {"dx": 0, "dy": 0, "scale": 1, "x": 1}}},
        {"version": 1, "photoCrop": {"focalX": 500, "focalY": 0, "zoom": 1}},
        {"version": 1, "photoCrop": {"focalX": 50, "focalY": 50, "zoom": 1000}},
    ],
)
def test_schema_rejects_out_of_bounds_or_unknown_payloads(payload: dict) -> None:
    with pytest.raises((ValueError, ValidationError)):
        parse_layout_overrides(payload)


def test_schema_rejects_invalid_json_text() -> None:
    with pytest.raises(ValueError):
        parse_layout_overrides("{bozuk")


# --- boş {} regresyonu ----------------------------------------------------------


def test_empty_overrides_do_not_change_render_props(env: _Env) -> None:
    job_id = env.add_job("kadikoy", "{}")

    result = env.worker.process_job(job_id)

    assert result.status == JobStatus.RENDER_EDILDI
    assert "layout_overrides" not in env.renderer.calls[0]["props"]
    meta = json.loads((env.export_dir(job_id) / "metadata.json").read_text(encoding="utf-8"))
    assert meta["layout_overrides"] == {}
    assert meta["layout_mode"] == "default"


def test_non_empty_overrides_reach_renderer(env: _Env) -> None:
    job_id = env.add_job("kadikoy", json.dumps(OVERRIDES))

    env.worker.process_job(job_id)

    props = env.renderer.calls[0]["props"]
    assert props["layout_overrides"]["blocks"]["footer_logo"]["dx"] == 12.0


# --- revizyon arşivi + metadata.json -------------------------------------------


def test_second_render_archives_previous_revision_and_metadata(env: _Env) -> None:
    job_id = env.add_job("kadikoy", "{}")
    env.worker.process_job(job_id)
    out_dir = env.export_dir(job_id)
    assert not (out_dir / "revisions").exists()
    first_media = (out_dir / f"{CONCEPT}.jpg").read_bytes()

    env.requeue(job_id, json.dumps(OVERRIDES))
    result = env.worker.process_job(job_id)

    assert result.status == JobStatus.RENDER_EDILDI
    assert result.revision == 2
    archive = out_dir / "revisions" / "rev_01"
    assert (archive / f"{CONCEPT}.jpg").read_bytes() == first_media
    old_meta = json.loads((archive / "metadata.json").read_text(encoding="utf-8"))
    assert old_meta["layout_overrides"] == {}
    assert old_meta["layout_mode"] == "default"

    new_meta = json.loads((out_dir / "metadata.json").read_text(encoding="utf-8"))
    assert new_meta["layout_mode"] == "custom"
    assert new_meta["layout_overrides"]["blocks"]["footer_logo"]["scale"] == 1.2
    assert new_meta["concept_version"] == "1.0.0"
    assert "background_source" in new_meta


def test_third_render_creates_rev_02_without_overwriting_rev_01(env: _Env) -> None:
    job_id = env.add_job("kadikoy", "{}")
    env.worker.process_job(job_id)
    env.requeue(job_id)
    env.worker.process_job(job_id)
    env.requeue(job_id)
    env.worker.process_job(job_id)

    revisions = sorted(p.name for p in (env.export_dir(job_id) / "revisions").iterdir())

    assert revisions == ["rev_01", "rev_02"]


# --- bozuk layout_overrides_json -> HATA, kuyruk izolasyonu --------------------


def test_corrupt_overrides_json_marks_only_that_job_hata(env: _Env) -> None:
    bad_id = env.add_job("bozuk", "{bozuk json")
    schema_bad_id = env.add_job("semabozuk", json.dumps({"version": 1, "ekstra": 1}))
    good_id = env.add_job("saglam", json.dumps(OVERRIDES))

    bad = env.worker.process_job(bad_id)
    schema_bad = env.worker.process_job(schema_bad_id)
    good = env.worker.process_job(good_id)

    assert bad.status == JobStatus.HATA
    assert "layout_overrides" in (bad.error_message or "")
    assert schema_bad.status == JobStatus.HATA
    assert good.status == JobStatus.RENDER_EDILDI
    assert [c["job_id"] for c in env.renderer.calls] == [good_id]
    assert env.row(bad_id)["status"] == JobStatus.HATA.value
    assert env.row(bad_id)["render_started_at"] is None
    assert not (env.exports / "revisions").exists()


def test_theme_variant_saved_in_metadata_json(env: _Env) -> None:
    job_id = env.add_job("tema", json.dumps({"version": 1, "themeVariant": "yellow"}))
    result = env.worker.process_job(job_id)

    assert result.status == JobStatus.RENDER_EDILDI
    metadata = json.loads((env.export_dir(job_id) / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["layout_overrides"]["themeVariant"] == "yellow"

