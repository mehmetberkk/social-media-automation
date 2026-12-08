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
from app.db.models import ContentJob, JobStatus, MediaType
from app.services.branch_service import BranchCreateInput, create_branch
from app.services.publisher import LocalPanelPublisher, build_job_export_dir
from app.services.render_worker import (
    MockRenderer,
    RemotionRenderer,
    RenderError,
    RenderWorker,
    _build_mock_jpeg_bytes,
    validate_rendered_output,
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


def test_same_day_multiple_concepts_render_without_export_collision(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "coklu_konsept.db"
    exports_dir = tmp_path / "exports"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        sync_templates(conn, TEMPLATES_DIR)
        logo_file = tmp_path / "logo.png"
        logo_file.write_bytes(b"PNG-MOCK")
        branch = create_branch(
            conn,
            BranchCreateInput(
                handle="@coklu_sube",
                display_name="Çoklu Konsept Şube",
                city="İstanbul",
                district="Kadıköy",
                phone_primary="0216 111 22 33",
                logo_path=str(logo_file),
                primary_color="#1E3A8A",
                secondary_color="#F59E0B",
            ),
        )

        target_date = "2026-12-25"
        b1 = insert_batch(conn, concept_code="exam_schedule_post", concept_version="1.0.0", target_date=target_date)
        conn.execute(
            "UPDATE campaign_batches SET shared_params = ? WHERE id = ?",
            (json.dumps({"sections_json": [{"title": "Takvim", "rows": [{"label": "TYT", "date": "25 Aralık"}]}]}), b1),
        )
        b2 = insert_batch(conn, concept_code="editorial_card_post", concept_version="1.0.0", target_date=target_date)
        conn.commit()

        j1 = insert_job(conn, batch_id=b1, branch_id=branch.id)
        j2 = insert_job(conn, batch_id=b2, branch_id=branch.id)
        VariationService(MockVariationProvider()).generate_for_batch(conn, b1)
        VariationService(MockVariationProvider()).generate_for_batch(conn, b2)

        worker = RenderWorker(db_path=db_file, renderer=MockRenderer(), exports_dir=exports_dir)
        worker.enqueue_job(conn, j1, by_operator=True)
        worker.enqueue_job(conn, j2, by_operator=True)
        res1 = worker.process_job(j1)
        res2 = worker.process_job(j2)

        assert res1.status == JobStatus.RENDER_EDILDI
        assert res2.status == JobStatus.RENDER_EDILDI
        dir1 = build_job_export_dir(exports_dir, target_date, branch.slug, "exam_schedule_post", j1)
        dir2 = build_job_export_dir(exports_dir, target_date, branch.slug, "editorial_card_post", j2)
        assert Path(res1.output_dir or "") == dir1
        assert Path(res2.output_dir or "") == dir2
        assert Path(res1.output_media_path or "").is_file()
        assert Path(res2.output_media_path or "").is_file()
        assert Path(res1.output_caption_path or "").is_file()
        assert Path(res2.output_caption_path or "").is_file()
        assert not list(dir1.glob(".tmp_*"))
        assert not list(dir2.glob(".tmp_*"))
    finally:
        conn.close()


def test_render_worker_cancels_before_render_when_text_overflows(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "tasma_iptal.db"
    exports_dir = tmp_path / "exports"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        _, _, job_ids = _setup_ready_batch(conn, tmp_path, concept_code="editorial_card_post", branch_count=1)
        job_id = job_ids[0]
        oversized_text = "A" * 200
        row = conn.execute("SELECT generated_props_json, text_fields FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
        props = json.loads(row["generated_props_json"])
        text_fields = json.loads(row["text_fields"])
        text_fields["headline"] = oversized_text
        props["text_fields"] = text_fields
        conn.execute(
            "UPDATE content_jobs SET text_fields = ?, generated_props_json = ? WHERE id = ?",
            (json.dumps(text_fields, ensure_ascii=False), json.dumps(props, ensure_ascii=False), job_id),
        )
        conn.commit()

        renderer = MockRenderer()
        worker = RenderWorker(db_path=db_file, renderer=renderer, exports_dir=exports_dir)
        worker.enqueue_job(conn, job_id, by_operator=True)
        failed = worker.process_job(job_id)

        assert renderer.calls == []
        assert failed.status == JobStatus.HATA
        assert failed.error_message is not None and "metin sığmıyor" in failed.error_message.lower()
        assert failed.output_media_path is None
    finally:
        conn.close()


def test_render_worker_rejects_invalid_jpg_resolution_and_corrupt_bytes(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "jpg_dogrulama.db"
    exports_dir = tmp_path / "exports"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        _, _, job_ids = _setup_ready_batch(conn, tmp_path, concept_code="exam_schedule_post", branch_count=2)

        class _WrongSizeJpegRenderer(MockRenderer):
            def render(self, *, job: ContentJob, template: Any, props: Any, output_path: Path, frame_range: str | None = None):
                res = super().render(job=job, template=template, props=props, output_path=output_path, frame_range=frame_range)
                output_path.write_bytes(_build_mock_jpeg_bytes(800, 600))
                return res

        worker1 = RenderWorker(db_path=db_file, renderer=_WrongSizeJpegRenderer(), exports_dir=exports_dir)
        worker1.enqueue_job(conn, job_ids[0], by_operator=True)
        failed_size = worker1.process_job(job_ids[0])
        assert failed_size.status == JobStatus.HATA
        assert "çözünürlük" in (failed_size.error_message or "").lower()

        class _CorruptBytesRenderer(MockRenderer):
            def render(self, *, job: ContentJob, template: Any, props: Any, output_path: Path, frame_range: str | None = None):
                res = super().render(job=job, template=template, props=props, output_path=output_path, frame_range=frame_range)
                output_path.write_bytes(b"NOT-A-VALID-JPEG")
                return res

        worker2 = RenderWorker(db_path=db_file, renderer=_CorruptBytesRenderer(), exports_dir=exports_dir)
        worker2.enqueue_job(conn, job_ids[1], by_operator=True)
        failed_corrupt = worker2.process_job(job_ids[1])
        assert failed_corrupt.status == JobStatus.HATA
        assert "jpeg" in (failed_corrupt.error_message or "").lower()
    finally:
        conn.close()


def test_validate_mp4_output_enforces_h264_1080x1920_and_aac_audio(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mp4_path = tmp_path / "reels.mp4"
    mp4_path.write_bytes(b"\x00\x00\x00\x18ftypmp42MOCK")
    monkeypatch.setattr("shutil.which", lambda name: "C:\\ffmpeg\\ffprobe.exe" if name == "ffprobe" else None)

    def _mock_ffprobe(streams: list[dict[str, Any]]):
        def _run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            assert isinstance(cmd, list)
            assert cmd[0].endswith("ffprobe.exe")
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"streams": streams}), stderr="")
        return _run

    # 1. Geçersiz codec (vp9) reddedilir
    monkeypatch.setattr(
        "subprocess.run",
        _mock_ffprobe([
            {"codec_type": "video", "codec_name": "vp9", "width": 1080, "height": 1920},
            {"codec_type": "audio", "codec_name": "aac"},
        ]),
    )
    with pytest.raises(RenderError, match="h264"):
        validate_rendered_output(mp4_path, MediaType.REELS)

    # 2. Geçersiz çözünürlük (720x1280) reddedilir
    monkeypatch.setattr(
        "subprocess.run",
        _mock_ffprobe([
            {"codec_type": "video", "codec_name": "h264", "width": 720, "height": 1280},
            {"codec_type": "audio", "codec_name": "aac"},
        ]),
    )
    with pytest.raises(RenderError, match="1080x1920"):
        validate_rendered_output(mp4_path, MediaType.REELS)

    # 3. AAC ses akışı eksikse reddedilir
    monkeypatch.setattr(
        "subprocess.run",
        _mock_ffprobe([
            {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920},
        ]),
    )
    with pytest.raises(RenderError, match="AAC"):
        validate_rendered_output(mp4_path, MediaType.REELS)

    # 4. Geçerli H.264 1080x1920 + AAC geçer
    monkeypatch.setattr(
        "subprocess.run",
        _mock_ffprobe([
            {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920},
            {"codec_type": "audio", "codec_name": "aac"},
        ]),
    )
    validate_rendered_output(mp4_path, MediaType.REELS)


def test_renderer_safezone_uses_shared_json_and_local_fonts() -> None:
    safe_zone_tsx = (BASE_DIR / "renderer" / "src" / "shared" / "SafeZone.tsx").read_text(encoding="utf-8")
    assert "templates/safe_zones.json" in safe_zone_tsx
    assert "fonts.googleapis.com" not in safe_zone_tsx
    assert "fonts.gstatic.com" not in safe_zone_tsx


@pytest.mark.parametrize(
    ("concept_code", "media_type", "expected_filename"),
    [
        ("brand_overlay_post", MediaType.POST, "brand_overlay_post.jpg"),
        ("editorial_card_post", MediaType.POST, "editorial_card_post.jpg"),
        ("exam_schedule_post", MediaType.POST, "exam_schedule_post.jpg"),
        ("branded_reel_video", MediaType.REELS, "branded_reel_video.mp4"),
    ],
)
def test_all_four_pilot_concepts_render_and_validate_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    concept_code: str,
    media_type: MediaType,
    expected_filename: str,
) -> None:
    if media_type == MediaType.REELS:
        monkeypatch.setattr(
            "shutil.which",
            lambda name: "C:\\ffmpeg\\ffprobe.exe" if name == "ffprobe" else None,
        )
        monkeypatch.setattr(
            "subprocess.run",
            lambda cmd, **kwargs: subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {
                        "streams": [
                            {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920},
                            {"codec_type": "audio", "codec_name": "aac"},
                        ]
                    }
                ),
                stderr="",
            ),
        )

    db_path = tmp_path / "pilot_render.db"
    exports_dir = tmp_path / "exports"
    conn = get_connection(db_path)
    init_db(conn)
    try:
        batch_id, _, job_ids = _setup_ready_batch(
            conn,
            tmp_path,
            concept_code=concept_code,
            branch_count=1,
            target_date="2026-12-25",
        )
        assert batch_id > 0
    finally:
        conn.close()

    worker = RenderWorker(
        db_path=db_path,
        renderer=MockRenderer(),
        exports_dir=exports_dir,
        publisher=LocalPanelPublisher(exports_dir=exports_dir),
    )
    worker.start()
    try:
        conn = get_connection(db_path)
        try:
            for jid in job_ids:
                worker.enqueue_job(conn, jid)
        finally:
            conn.close()
        assert worker.wait_idle(timeout=5.0) is True
    finally:
        worker.stop()

    conn = get_connection(db_path)
    try:
        job = ContentJob.from_row(
            conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_ids[0],)).fetchone()
        )
        assert job.status == JobStatus.RENDER_EDILDI
        assert job.output_media_path is not None
        out_path = Path(job.output_media_path)
        assert out_path.name == expected_filename
        assert out_path.is_file()
        validate_rendered_output(out_path, media_type)
    finally:
        conn.close()


def test_windows_path_with_spaces_and_turkish_chars_write_and_read(tmp_path: Path) -> None:
    special_root = tmp_path / "berk onemli şube"
    special_root.mkdir(parents=True, exist_ok=True)
    db_path = special_root / "veritabanı.db"
    exports_dir = special_root / "çıktılar"

    conn = get_connection(db_path)
    init_db(conn)
    try:
        _, _, job_ids = _setup_ready_batch(
            conn,
            special_root,
            concept_code="editorial_card_post",
            branch_count=1,
            target_date="2026-12-26",
        )
    finally:
        conn.close()

    worker = RenderWorker(
        db_path=db_path,
        renderer=MockRenderer(),
        exports_dir=exports_dir,
        publisher=LocalPanelPublisher(exports_dir=exports_dir),
    )
    worker.start()
    try:
        conn = get_connection(db_path)
        try:
            for jid in job_ids:
                worker.enqueue_job(conn, jid)
        finally:
            conn.close()
        assert worker.wait_idle(timeout=5.0) is True
    finally:
        worker.stop()

    conn = get_connection(db_path)
    try:
        job = ContentJob.from_row(
            conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_ids[0],)).fetchone()
        )
        assert job.status == JobStatus.RENDER_EDILDI
        assert job.output_media_path is not None
        media_file = Path(job.output_media_path)
        assert media_file.is_file()
        assert "berk onemli şube" in str(media_file)
        assert media_file.read_bytes().startswith(b"\xff\xd8\xff")
    finally:
        conn.close()
