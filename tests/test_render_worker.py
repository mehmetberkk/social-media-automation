"""Parti 4: Arka plan render kuyruğu, hata izolasyonu, Remotion staging ve stress-test testleri."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from app.config import BASE_DIR, TEMPLATES_DIR
from app.db.database import get_connection, init_db
from app.db.models import ContentJob, JobStatus
from app.services.branch_service import BranchCreateInput, create_branch
from app.services.publisher import LocalPanelPublisher
from app.services.render_worker import (
    MockRenderer,
    RemotionRenderer,
    RenderError,
    RenderWorker,
)
from app.services.template_registry import sync_templates
from app.services.variation_agent import MockVariationProvider, VariationService
from tests.conftest import insert_batch, insert_job


def _setup_ready_batch(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    concept_code: str = "exam_schedule_post",
    branch_count: int = 3,
    target_date: str = "2026-12-20",
) -> tuple[int, list[int], list[int]]:
    sync_templates(conn, TEMPLATES_DIR)
    logo_dir = tmp_path / "şube logoları"
    logo_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("Kadıköy Şube", "@kadikoy_render", "İstanbul", "Kadıköy"),
        ("Çankaya Şube", "@cankaya_render", "Ankara", "Çankaya"),
        ("Bornova Şube", "@bornova_render", "İzmir", "Bornova"),
    ]

    branch_ids: list[int] = []
    for idx in range(branch_count):
        name, handle, city, district = specs[idx]
        logo_file = logo_dir / f"logo_{idx}.png"
        logo_file.write_bytes(b"PNG-MOCK")
        branch = create_branch(
            conn,
            BranchCreateInput(
                handle=handle,
                display_name=name,
                city=city,
                district=district,
                phone_primary=f"0216 000 00 0{idx}",
                logo_path=str(logo_file),
                primary_color="#1E3A8A",
                secondary_color="#F59E0B",
            ),
        )
        branch_ids.append(branch.id)

    shared_params: dict[str, Any] = {}
    if concept_code == "exam_schedule_post":
        shared_params = {
            "sections_json": [
                {
                    "title": "Deneme Takvimi",
                    "rows": [{"label": "TYT Deneme", "date": "20 Aralık 2026"}],
                }
            ]
        }

    batch_id = insert_batch(
        conn,
        concept_code=concept_code,
        concept_version="1.0.0",
        target_date=target_date,
    )
    conn.execute(
        "UPDATE campaign_batches SET shared_params = ? WHERE id = ?",
        (json.dumps(shared_params, ensure_ascii=False), batch_id),
    )
    conn.commit()

    job_ids: list[int] = []
    for bid in branch_ids:
        job_ids.append(insert_job(conn, batch_id=batch_id, branch_id=bid))

    VariationService(MockVariationProvider()).generate_for_batch(conn, batch_id)
    return batch_id, branch_ids, job_ids


def test_render_worker_sequential_queue_creates_media_caption_and_metadata(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "render alanı" / "studio.db"
    exports_dir = tmp_path / "çıktı klasörü"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        _, _, job_ids = _setup_ready_batch(conn, tmp_path, branch_count=2)

        order: list[int] = []

        def _record_order(job: ContentJob, template: Any, props: Any, out: Path) -> None:
            order.append(job.id or 0)

        renderer = MockRenderer(on_render=_record_order)
        worker = RenderWorker(
            db_path=db_file,
            renderer=renderer,
            exports_dir=exports_dir,
            publisher=LocalPanelPublisher(exports_dir=exports_dir),
        )
        worker.start()
        try:
            for jid in job_ids:
                queued = worker.enqueue_job(conn, jid, by_operator=True)
                assert queued.status == JobStatus.RENDER_KUYRUKTA

            assert worker.wait_idle(timeout=10.0) is True
        finally:
            worker.stop()

        assert order == job_ids
        for jid in job_ids:
            row = conn.execute("SELECT * FROM content_jobs WHERE id = ?", (jid,)).fetchone()
            job = ContentJob.from_row(row)
            assert job.status == JobStatus.RENDER_EDILDI
            assert job.revision == 1
            assert job.output_media_path is not None
            media_file = Path(job.output_media_path)
            assert media_file.is_file()
            assert media_file.name == "exam_schedule_post.jpg"
            assert job.output_caption_path is not None and Path(job.output_caption_path).is_file()
            assert job.output_metadata_path is not None and Path(job.output_metadata_path).is_file()
    finally:
        conn.close()


def test_render_worker_isolates_single_branch_failure_from_other_branches(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "hata_izolasyon.db"
    exports_dir = tmp_path / "exports"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        _, branch_ids, job_ids = _setup_ready_batch(conn, tmp_path, branch_count=3)
        failing_branch_id = branch_ids[1]

        renderer = MockRenderer(failing_branch_ids={failing_branch_id})
        worker = RenderWorker(
            db_path=db_file,
            renderer=renderer,
            exports_dir=exports_dir,
        )
        worker.start()
        try:
            for jid in job_ids:
                worker.enqueue_job(conn, jid, by_operator=True)
            assert worker.wait_idle(timeout=10.0) is True
        finally:
            worker.stop()

        jobs = [
            ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = ?", (jid,)).fetchone()
            )
            for jid in job_ids
        ]
        assert jobs[0].status == JobStatus.RENDER_EDILDI
        assert jobs[1].status == JobStatus.HATA
        assert jobs[1].error_log is not None and "Simüle" in jobs[1].error_log
        assert jobs[2].status == JobStatus.RENDER_EDILDI
    finally:
        conn.close()


def test_revision_rerender_updates_only_target_branch_and_increments_revision(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "revize.db"
    exports_dir = tmp_path / "exports"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        _, _, job_ids = _setup_ready_batch(conn, tmp_path, branch_count=2)
        renderer = MockRenderer()
        worker = RenderWorker(db_path=db_file, renderer=renderer, exports_dir=exports_dir)
        worker.start()
        try:
            for jid in job_ids:
                worker.enqueue_job(conn, jid, by_operator=True)
            assert worker.wait_idle(timeout=10.0) is True

            first_job = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_ids[0],)).fetchone()
            )
            other_job = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_ids[1],)).fetchone()
            )
            other_media_path = Path(other_job.output_media_path or "")
            other_mtime_before = other_media_path.stat().st_mtime_ns

            # İlk işi revizeye al -> metni hazırla -> yeniden kuyruğa ekle
            rev_job = first_job.transition_to(JobStatus.REVIZE_GEREKLI, note="Başlık güncellendi")
            ready_again = rev_job.transition_to(JobStatus.METIN_HAZIR, note="Yeni başlık hazır").model_copy(
                update={
                    "text_fields": {**first_job.text_fields, "headline": "Revize Başlık"},
                    "caption": "Revize edilmiş açıklama.",
                }
            )
            conn.execute(
                """
                UPDATE content_jobs
                SET status = ?, text_fields = ?, caption = ?, status_history = ?
                WHERE id = ?
                """,
                (
                    ready_again.status.value,
                    json.dumps(ready_again.text_fields, ensure_ascii=False),
                    ready_again.caption,
                    json.dumps([e.model_dump(mode="json") for e in ready_again.status_history], ensure_ascii=False),
                    job_ids[0],
                ),
            )
            conn.commit()

            worker.enqueue_job(conn, job_ids[0], by_operator=True)
            assert worker.wait_idle(timeout=10.0) is True
        finally:
            worker.stop()

        updated_first = ContentJob.from_row(
            conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_ids[0],)).fetchone()
        )
        assert updated_first.status == JobStatus.RENDER_EDILDI
        assert updated_first.revision == 2
        assert Path(updated_first.output_caption_path or "").read_text(encoding="utf-8") == "Revize edilmiş açıklama."
        assert other_media_path.stat().st_mtime_ns == other_mtime_before
    finally:
        conn.close()


def test_remotion_renderer_stages_assets_and_cleans_up_on_success_and_error(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    from app.services.template_registry import get_template

    template = get_template(db_conn, "brand_overlay_post")
    fake_renderer_dir = tmp_path / "renderer"
    (fake_renderer_dir / "public").mkdir(parents=True)

    asset_dir = tmp_path / "kaynak varlıklar"
    asset_dir.mkdir()
    logo_file = asset_dir / "şube logo.png"
    base_img = asset_dir / "arka plan.jpg"
    logo_file.write_bytes(b"LOGO")
    base_img.write_bytes(b"BG")

    props = {
        "shared_params": {"base_image_path": str(base_img), "background_tone": "dark"},
        "text_fields": {"caption_hook": "Deneme"},
        "brand_props": {"display_name": "Test Şube", "logo_path": str(logo_file)},
    }

    job = ContentJob(id=77, batch_id=1, branch_id=1)
    out_file = tmp_path / "exports" / "brand_overlay_post.jpg"
    captured_cmds: list[list[str]] = []

    monkeypatch.setattr("shutil.which", lambda name: "C:\\Program Files\\nodejs\\npx.cmd")

    def _fake_run_success(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured_cmds.append(cmd)
        tmp_out = Path(cmd[5])
        tmp_out.write_bytes(b"\xff\xd8\xff\xe0MOCKJPEG\xff\xd9")
        props_arg = next(arg for arg in cmd if arg.startswith("--props="))
        props_file = Path(props_arg.split("=", 1)[1])
        staged_props = json.loads(props_file.read_text(encoding="utf-8"))
        assert staged_props["brand_props"]["logo_path"].startswith("_job_assets/job_77_")
        assert staged_props["shared_params"]["base_image_path"].startswith("_job_assets/job_77_")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr("subprocess.run", _fake_run_success)
    renderer = RemotionRenderer(renderer_dir=fake_renderer_dir, base_dir=tmp_path)
    result = renderer.render(job=job, template=template, props=props, output_path=out_file)

    assert result.output_media_path == out_file
    assert out_file.is_file()
    assert captured_cmds[0][1:3] == ["remotion", "still"]
    assert "--image-format=jpeg" in captured_cmds[0]
    assert list((fake_renderer_dir / "public" / "_job_assets").glob("*")) == []

    # Hata durumunda da geçici asset klasörü temizlenmelidir
    def _fake_run_failure(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Render error")

    monkeypatch.setattr("subprocess.run", _fake_run_failure)
    with pytest.raises(RenderError, match="Render error"):
        renderer.render(
            job=job,
            template=template,
            props=props,
            output_path=tmp_path / "exports" / "fail.jpg",
        )
    assert list((fake_renderer_dir / "public" / "_job_assets").glob("*")) == []


def test_stress_render_props_fixture_contains_long_name_and_all_turkish_chars() -> None:
    fixture_path = BASE_DIR / "tests" / "fixtures" / "stress_render_props.json"
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    brand_name = data["brand_props"]["display_name"]
    assert len(brand_name) >= 50
    serialized = json.dumps(data, ensure_ascii=False)
    for ch in "ğĞşŞıİöÖüÜçÇ":
        assert ch in serialized
    assert set(data["concepts"].keys()) == {
        "brand_overlay_post",
        "editorial_card_post",
        "exam_schedule_post",
        "branded_reel_video",
    }


def test_render_worker_start_requeues_unstarted_jobs_and_logs_audit_history(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "requeue.db"
    exports_dir = tmp_path / "exports"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        _, _, job_ids = _setup_ready_batch(conn, tmp_path, branch_count=2)
        # İlk işi henüz başlamamış RENDER_KUYRUKTA (render_started_at IS NULL) olarak bırak
        conn.execute(
            "UPDATE content_jobs SET status = ?, render_started_at = NULL WHERE id = ?",
            (JobStatus.RENDER_KUYRUKTA.value, job_ids[0]),
        )
        conn.commit()

        renderer = MockRenderer()
        worker = RenderWorker(db_path=db_file, renderer=renderer, exports_dir=exports_dir)
        worker.start()
        try:
            assert worker.wait_idle(timeout=10.0) is True
        finally:
            worker.stop()

        job0 = ContentJob.from_row(
            conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_ids[0],)).fetchone()
        )
        job1 = ContentJob.from_row(
            conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_ids[1],)).fetchone()
        )
        assert job0.status == JobStatus.RENDER_EDILDI
        assert job0.render_started_at is None
        assert job1.status == JobStatus.METIN_HAZIR

        audit_rows = conn.execute(
            "SELECT from_status, to_status, actor FROM job_status_history WHERE job_id = ? ORDER BY id ASC",
            (job_ids[0],),
        ).fetchall()
        assert any(
            r["from_status"] == JobStatus.RENDER_KUYRUKTA.value
            and r["to_status"] == JobStatus.RENDER_EDILDI.value
            for r in audit_rows
        )
    finally:
        conn.close()
