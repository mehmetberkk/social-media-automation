"""Render sonrası Visual QA kapısı, tek seferlik kurtarma, toplu onay koruması ve Vision API testleri ($0, mock)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.db.database import get_connection, init_db, migrate_content_jobs
from app.db.models import ContentJob, JobStatus
from app.services import background_pool, visual_qa_service
from app.services.publisher import LocalPanelPublisher
from app.services.render_worker import MockRenderer, RenderWorker
from tests.test_api_v1 import _create_sample_branch, _setup_test_app
from tests.test_render_worker import _setup_ready_batch

QA_COLUMNS = {"visual_qa_status", "visual_qa_report_json", "visual_qa_retry_count"}


class _PillowRenderer(MockRenderer):
    """1080x1350 gerçek (düz gri) JPEG üretir; Pillow QA'sı bu çıktıyı FAIL yapar."""

    produces_real_media = True

    def render(self, *, job, template, props, output_path, frame_range=None):  # type: ignore[override]
        result = super().render(
            job=job,
            template=template,
            props=props,
            output_path=output_path,
            frame_range=frame_range,
        )
        Image.new("RGB", (1080, 1350), (128, 128, 128)).save(output_path, "JPEG")
        return result


def _make_worker(db_file: Path, exports_dir: Path) -> tuple[RenderWorker, _PillowRenderer]:
    renderer = _PillowRenderer()
    worker = RenderWorker(
        db_path=db_file,
        renderer=renderer,
        exports_dir=exports_dir,
        publisher=LocalPanelPublisher(exports_dir=exports_dir),
    )
    return worker, renderer


def _job(conn: sqlite3.Connection, job_id: int) -> ContentJob:
    return ContentJob.from_row(
        conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
    )


def test_render_writes_visual_qa_status_and_report(tmp_path: Path) -> None:
    db_file = tmp_path / "db" / "studio.db"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        _, _, job_ids = _setup_ready_batch(conn, tmp_path, branch_count=1)
        worker, _ = _make_worker(db_file, tmp_path / "exports")
        worker.enqueue_job(conn, job_ids[0], by_operator=True)
        worker.process_job(job_ids[0])

        job = _job(conn, job_ids[0])
        assert job.status == JobStatus.RENDER_EDILDI
        assert job.visual_qa_status in {"PASS", "WARN", "FAIL"}
        report = json.loads(job.visual_qa_report_json or "{}")
        assert set(report) >= {"status", "issues", "metrics", "checked_at", "source"}
        assert report["source"] == "pixel"
        assert report["status"] == job.visual_qa_status
        assert job.visual_qa_retry_count == 0  # uyumsuzluk yok → kurtarma denenmedi
    finally:
        conn.close()


def test_fail_with_background_mismatch_retries_exactly_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = tmp_path / "pool"
    concept_dir = pool / "exam_schedule_post"
    concept_dir.mkdir(parents=True)
    (concept_dir / "top_navy_01.jpeg").write_bytes(b"\xff\xd8\xff\xd9")
    monkeypatch.setattr(background_pool, "BACKGROUNDS_DIR", pool)

    db_file = tmp_path / "db" / "studio.db"
    conn = get_connection(db_file)
    init_db(conn)
    try:
        _, _, job_ids = _setup_ready_batch(conn, tmp_path, branch_count=1)
        job_id = job_ids[0]
        mismatched = str(concept_dir / "center_light_01.jpeg")
        with conn:
            conn.execute(
                "UPDATE content_jobs SET background_image_path = ?, layout_overrides_json = ? WHERE id = ?",
                (mismatched, json.dumps({"version": 1, "designVariant": "top_hero"}), job_id),
            )
        worker, renderer = _make_worker(db_file, tmp_path / "exports")
        worker.enqueue_job(conn, job_id, by_operator=True)
        worker.process_job(job_id)

        job = _job(conn, job_id)
        assert len(renderer.calls) == 2  # ilk render + tam 1 kurtarma
        assert job.visual_qa_retry_count == 1
        assert job.visual_qa_status == "FAIL"  # düz gri görsel hâlâ FAIL ama iş çökmedi
        assert job.status == JobStatus.RENDER_EDILDI
        assert Path(job.output_media_path or "").is_file()
        assert Path(job.background_image_path or "").name == "top_navy_01.jpeg"

        # retry_count == 1 iken yeniden uyumsuzluk olsa bile sonsuz döngü / ek render yok
        with conn:
            conn.execute(
                "UPDATE content_jobs SET background_image_path = ? WHERE id = ?",
                (mismatched, job_id),
            )
        before = len(renderer.calls)
        worker.process_job(job_id)
        assert len(renderer.calls) == before + 1
        assert _job(conn, job_id).visual_qa_retry_count == 1
    finally:
        conn.close()


def _seed_two_branch_batch(client: TestClient, tmp_path: Path) -> tuple[int, list[int]]:
    from datetime import date

    client.post("/api/v1/templates/promo_post/approve")
    b1 = _create_sample_branch(client, slug="ankara", handle="ankara_sube")
    b2 = _create_sample_branch(client, slug="izmir", handle="izmir_sube")
    resp = client.post(
        "/api/v1/batches",
        data={
            "concept_code": "promo_post",
            "target_date": date.today().isoformat(),
            "shared__campaign_title": "QA Kampanyası",
            "branch_ids": [str(b1["id"]), str(b2["id"])],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["batch_id"], [j["id"] for j in resp.json()["jobs"]]


def _mark_rendered(db: Path, job_id: int, qa_status: str | None, media: Path | None = None) -> None:
    with sqlite3.connect(db) as raw:
        raw.execute(
            "UPDATE content_jobs SET status = ?, visual_qa_status = ?, output_media_path = ? WHERE id = ?",
            (JobStatus.RENDER_EDILDI.value, qa_status, str(media) if media else None, job_id),
        )


def test_bulk_approve_skips_qa_failed_jobs(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        batch_id, (fail_id, pass_id) = _seed_two_branch_batch(client, tmp_path)
        _mark_rendered(tmp_path / "test.db", fail_id, "FAIL")
        _mark_rendered(tmp_path / "test.db", pass_id, "PASS")

        resp = client.post(f"/api/v1/batches/{batch_id}/approve-all")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["approved_count"] == 1
        assert body["skipped_qa_failed_job_ids"] == [fail_id]
        statuses = {j["id"]: j["status"] for j in body["jobs"]}
        assert statuses[pass_id] == "ONAYLANDI"
        assert statuses[fail_id] == "RENDER_EDILDI"
        assert {j["id"]: j["visual_qa_status"] for j in body["jobs"]}[fail_id] == "FAIL"

        # Tekil bilinçli onay serbest
        single = client.post(f"/api/v1/jobs/{fail_id}/approve")
        assert single.status_code == 200
        assert single.json()["job"]["status"] == "ONAYLANDI"


def test_visual_qa_endpoint_pixel_and_mock_vision(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        batch_id, (job_id, _other) = _seed_two_branch_batch(client, tmp_path)

        # Render edilmemiş iş → 409
        assert client.post(f"/api/v1/jobs/{job_id}/visual-qa").status_code == 409
        assert client.post("/api/v1/jobs/999999/visual-qa").status_code == 404

        media = tmp_path / "exports" / "poster.jpg"
        media.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1080, 1350), (10, 10, 10)).save(media, "JPEG")
        _mark_rendered(tmp_path / "test.db", job_id, None, media)

        pixel = client.post(f"/api/v1/jobs/{job_id}/visual-qa")  # varsayılan mode=pixel
        assert pixel.status_code == 200, pixel.text
        pbody = pixel.json()
        assert pbody["mode"] == "pixel"
        assert pbody["report"]["source"] == "pixel"
        assert pbody["job"]["visual_qa_status"] == pbody["report"]["status"] == "FAIL"
        assert pbody["job"]["visual_qa_report"]["issues"]

        vision = client.post(f"/api/v1/jobs/{job_id}/visual-qa", params={"mode": "vision"})
        assert vision.status_code == 200, vision.text
        vbody = vision.json()
        assert vbody["report"]["source"] == "vision"
        assert vbody["report"]["score_10"] == 8.5
        assert vbody["report"]["suggestions_tr"]
        assert vbody["job"]["visual_qa_status"] == "PASS"
        detail = client.get(f"/api/v1/batches/{batch_id}").json()
        persisted = next(j for j in detail["jobs"] if j["id"] == job_id)
        assert persisted["visual_qa_report"]["source"] == "vision"

        # pixel her zaman ücretsiz yerel denetimi yeniden çalıştırıp DB'yi günceller
        again = client.post(f"/api/v1/jobs/{job_id}/visual-qa", params={"mode": "pixel"})
        assert again.json()["job"]["visual_qa_report"]["source"] == "pixel"

        assert client.post(f"/api/v1/jobs/{job_id}/visual-qa", params={"mode": "bogus"}).status_code == 422


def _contains_key(node: Any, needles: set[str]) -> bool:
    if isinstance(node, dict):
        return any(k in needles or _contains_key(v, needles) for k, v in node.items())
    if isinstance(node, list):
        return any(_contains_key(v, needles) for v in node)
    return False


def test_vision_schema_has_no_additional_properties() -> None:
    schema = visual_qa_service.build_vision_response_schema()
    assert not _contains_key(schema, {"additional_properties", "additionalProperties"})
    assert set(schema["properties"]) == {"score_10", "status", "red_flags", "suggestions_tr"}


def test_reels_media_runs_qa_never_skipped(tmp_path: Path) -> None:
    from PIL import Image, ImageDraw

    # Eksik MP4 artık SKIPPED dönmez; FAIL (CORRUPT_IMAGE) döner
    missing_report = visual_qa_service.check_job_media(tmp_path / "x.mp4", "REELS", None)
    assert missing_report["status"] == "FAIL"
    assert missing_report["source"] == "pixel"
    assert any(i.get("code") == "CORRUPT_IMAGE" for i in missing_report["issues"])

    # Bozuk/okunamayan MP4 de SKIPPED dönmez; FAIL + REELS_FRAME_EXTRACTION_FAILED döner
    corrupt_mp4 = tmp_path / "corrupt.mp4"
    corrupt_mp4.write_bytes(b"not-a-valid-mp4-stream")
    corrupt_report = visual_qa_service.check_job_media(corrupt_mp4, "REELS", None)
    assert corrupt_report["status"] == "FAIL"
    assert any(
        i.get("code") == "REELS_FRAME_EXTRACTION_FAILED" for i in corrupt_report["issues"]
    )

    # Geçerli 9:16 orta/outro kareleri verildiğinde Reels QA PASS döner
    good_frame = Image.new("RGB", (1080, 1920), (12, 34, 96))
    draw = ImageDraw.Draw(good_frame)
    draw.rectangle([120, 420, 880, 1320], fill=(255, 222, 0))
    draw.rectangle([200, 560, 820, 1180], fill=(0, 28, 168))
    draw.rectangle([240, 700, 760, 1020], fill=(255, 255, 255))
    mid_path = tmp_path / "reels_mid.png"
    outro_path = tmp_path / "reels_outro.png"
    good_frame.save(mid_path)
    good_frame.save(outro_path)

    ok_report = visual_qa_service.check_job_media(
        tmp_path / "ok.mp4",
        "REELS",
        None,
        reels_frames=[mid_path, outro_path],
    )
    assert ok_report["status"] == "PASS"
    assert len(ok_report["metrics"]["frames_checked"]) == 2

    # Boş/tekdüze 9:16 kare FAIL (REELS_EMPTY_SAFE_ZONE) yakalanır
    empty_frame = Image.new("RGB", (1080, 1920), (20, 20, 20))
    empty_path = tmp_path / "reels_empty.png"
    empty_frame.save(empty_path)
    bad_report = visual_qa_service.check_job_media(
        tmp_path / "empty.mp4",
        "REELS",
        None,
        reels_frames=[empty_path],
    )
    assert bad_report["status"] == "FAIL"
    assert any(i.get("code") == "REELS_EMPTY_SAFE_ZONE" for i in bad_report["issues"])


def test_migration_adds_qa_columns_without_touching_existing_rows(tmp_path: Path) -> None:
    conn = get_connection(tmp_path / "legacy.db")
    try:
        init_db(conn)
        for col in QA_COLUMNS:
            conn.execute(f"ALTER TABLE content_jobs DROP COLUMN {col}")
        conn.commit()
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(content_jobs)")}
        assert not QA_COLUMNS & cols

        added = migrate_content_jobs(conn)
        assert QA_COLUMNS <= set(added)
        assert migrate_content_jobs(conn) == []  # idempotent
        info = {r["name"]: r for r in conn.execute("PRAGMA table_info(content_jobs)")}
        assert info["visual_qa_retry_count"]["dflt_value"] == "0"
    finally:
        conn.close()


def test_auto_fix_repairs_outdated_year_syncs_background_and_requeues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime

    pool = tmp_path / "pool"
    concept_dir = pool / "promo_post"
    concept_dir.mkdir(parents=True)
    (concept_dir / "top_navy_01.jpeg").write_bytes(b"\xff\xd8\xff\xd9")
    monkeypatch.setattr(background_pool, "BACKGROUNDS_DIR", pool)

    app, _ = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        batch_id, (job_id, fallback_job_id) = _seed_two_branch_batch(client, tmp_path)
        db_path = tmp_path / "test.db"
        current_year = datetime.now().year
        mismatched_bg = str(concept_dir / "center_light_01.jpeg")

        with sqlite3.connect(db_path) as raw:
            raw.execute(
                """
                UPDATE content_jobs
                SET status = ?,
                    visual_qa_status = 'FAIL',
                    visual_qa_retry_count = 1,
                    text_fields = ?,
                    background_image_path = ?,
                    layout_overrides_json = ?,
                    visual_qa_report_json = ?
                WHERE id = ?
                """,
                (
                    JobStatus.RENDER_EDILDI.value,
                    json.dumps(
                        {
                            "headline": "2025 YKS Kayıtları Başladı",
                            "exam_date": "15 Haziran 2025",
                            "badge_text": "2025 DÖNEMİ",
                        },
                        ensure_ascii=False,
                    ),
                    mismatched_bg,
                    json.dumps(
                        {
                            "version": 1,
                            "designVariant": "top_hero",
                            "themeVariant": "navy",
                            "logoTone": "dark",
                        }
                    ),
                    json.dumps(
                        {
                            "status": "FAIL",
                            "issues": [{"code": "BACKGROUND_MISMATCH", "severity": "FAIL"}],
                        }
                    ),
                    job_id,
                ),
            )

        resp = client.post(f"/api/v1/jobs/{job_id}/visual-qa/auto-fix")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["requeued"] is True
        assert body["fixed_actions_tr"]
        updated = body["job"]
        assert updated["status"] == JobStatus.RENDER_KUYRUKTA.value
        assert updated["visual_qa_retry_count"] == 0
        assert str(current_year) in updated["text_fields"]["headline"]
        assert "2025" not in updated["text_fields"]["headline"]
        assert str(current_year) in updated["text_fields"]["exam_date"]
        assert str(current_year) in updated["text_fields"]["badge_text"]
        assert updated["background_filename"] == "top_navy_01.jpeg"
        assert updated["layout_overrides"]["designVariant"] == "top_hero"
        assert updated["layout_overrides"]["logoTone"] == "light"

        # Havuzda bottom_band görseli yokken center_* zemin varsa iskeleti center_stage'e çeker
        with sqlite3.connect(db_path) as raw:
            raw.execute(
                """
                UPDATE content_jobs
                SET status = ?,
                    visual_qa_status = 'FAIL',
                    background_image_path = ?,
                    layout_overrides_json = ?
                WHERE id = ?
                """,
                (
                    JobStatus.RENDER_EDILDI.value,
                    mismatched_bg,
                    json.dumps(
                        {
                            "version": 1,
                            "designVariant": "bottom_band",
                            "themeVariant": "light",
                            "logoTone": "light",
                        }
                    ),
                    fallback_job_id,
                ),
            )
        fallback_resp = client.post(f"/api/v1/jobs/{fallback_job_id}/visual-qa/auto-fix")
        assert fallback_resp.status_code == 200, fallback_resp.text
        fb_job = fallback_resp.json()["job"]
        assert fb_job["layout_overrides"]["designVariant"] == "center_stage"
        assert fb_job["layout_overrides"]["logoTone"] == "dark"

        assert client.post("/api/v1/jobs/999999/visual-qa/auto-fix").status_code == 404


def test_auto_fix_returns_409_for_published_job_without_modifying(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        _batch_id, (job_id, _other) = _seed_two_branch_batch(client, tmp_path)
        db_path = tmp_path / "test.db"
        original_texts = json.dumps({"headline": "2025 Eski Başlık"}, ensure_ascii=False)
        with sqlite3.connect(db_path) as raw:
            raw.execute(
                """
                UPDATE content_jobs
                SET status = ?, visual_qa_status = 'FAIL', visual_qa_retry_count = 1, text_fields = ?
                WHERE id = ?
                """,
                (JobStatus.PAYLASILDI.value, original_texts, job_id),
            )

        resp = client.post(f"/api/v1/jobs/{job_id}/visual-qa/auto-fix")
        assert resp.status_code == 409, resp.text
        assert "Paylaşılmış" in resp.json()["detail"]

        with sqlite3.connect(db_path) as raw:
            row = raw.execute(
                "SELECT status, text_fields, visual_qa_retry_count FROM content_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        assert row[0] == JobStatus.PAYLASILDI.value
        assert row[1] == original_texts
        assert row[2] == 1


def test_outdated_year_returns_turkish_label_without_duplication() -> None:
    expected_keys = {
        "DEAD_CENTER_VOID",
        "EMPTY_LOGO_BAND",
        "OUTDATED_YEAR",
        "INVALID_RESOLUTION",
        "EDGE_CLIP",
        "SAFE_ZONE_VIOLATION",
        "BACKGROUND_MISMATCH",
        "MISSING_INSTITUTION_TYPE",
        "MISSING_LOGO_TEXT",
        "LOW_CONTRAST",
        "TEXT_OVERFLOW",
        "BADGE_CLIP",
    }
    assert expected_keys <= set(visual_qa_service.QA_ISSUE_LABELS_TR)

    report = visual_qa_service._vision_report(
        {
            "score_10": 5.0,
            "status": "FAIL",
            "red_flags": ["OUTDATED_YEAR", "CUSTOM_UNKNOWN_CODE"],
            "suggestions_tr": [],
        }
    )
    by_code = {item["code"]: item for item in report["issues"]}
    outdated = by_code["OUTDATED_YEAR"]
    assert outdated["message_tr"] == "Afiş metninde geçmiş yıl tespit edildi."
    assert outdated["message"] == "Afiş metninde geçmiş yıl tespit edildi."
    assert "OUTDATED_YEAR" not in outdated["message_tr"]
    assert "OUTDATED_YEAR" not in outdated["message"]

    custom = by_code["CUSTOM_UNKNOWN_CODE"]
    assert custom["message_tr"] == ""
    assert custom["message"] == "CUSTOM_UNKNOWN_CODE"


def test_a05_vision_score_threshold_gibberish_palette_and_empty_ai_poster(
    tmp_path: Path,
) -> None:
    from PIL import Image
    from app.config import Settings

    # 1) Model serbest metinde "PASS" dönse bile < 8.0 asla PASS olamaz
    sub8 = visual_qa_service._vision_report(
        {
            "score_10": 7.4,
            "status": "PASS",
            "red_flags": [],
            "suggestions_tr": [],
        }
    )
    assert sub8["status"] == "WARN"

    # 2) Kritik bayrak (IN_SCENE_GIBBERISH_TEXT / FORBIDDEN_PALETTE_LEAK) yüksek skorda bile FAIL döner
    gibberish = visual_qa_service._vision_report(
        {
            "score_10": 9.2,
            "status": "PASS",
            "red_flags": ["IN_SCENE_GIBBERISH_TEXT"],
            "suggestions_tr": [],
        }
    )
    assert gibberish["status"] == "FAIL"
    assert any(i["code"] == "IN_SCENE_GIBBERISH_TEXT" for i in gibberish["issues"])

    palette_leak = visual_qa_service._vision_report(
        {
            "score_10": 8.8,
            "status": "PASS",
            "red_flags": ["FORBIDDEN_PALETTE_LEAK"],
            "suggestions_tr": [],
        }
    )
    assert palette_leak["status"] == "FAIL"
    assert any(i["code"] == "FORBIDDEN_PALETTE_LEAK" for i in palette_leak["issues"])

    # 3) Düz/boş tek renkli AgencyPosterPost (ai_full_art) require_background=False olsa bile EMPTY_AI_POSTER FAIL yakalanır
    flat_img = tmp_path / "flat_agency.png"
    Image.new("RGB", (1080, 1350), (0, 28, 168)).save(flat_img)
    flat_report = visual_qa_service.check_poster_image(
        flat_img,
        None,
        agency_mode="ai_full_art",
        engine_mode="ai_full_art",
        require_background=False,
    )
    assert flat_report["status"] == "FAIL"
    assert any(i["code"] == "EMPTY_AI_POSTER" for i in flat_report["issues"])

    # 4) ai_full_art Vision QA promptu gibberish ve yasaklı palet bayraklarını açıkça içerir
    captured_prompts: list[str] = []

    class _FakeModels:
        def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            if isinstance(contents, list):
                for item in contents:
                    if isinstance(item, str):
                        captured_prompts.append(item)
            return type(
                "_Resp",
                (),
                {
                    "text": json.dumps(
                        {
                            "score_10": 7.5,
                            "status": "PASS",
                            "red_flags": [],
                            "suggestions_tr": [],
                        }
                    )
                },
            )()

    fake_client = type("_FakeClient", (), {"models": _FakeModels()})()
    live_settings = Settings(_env_file=None, llm_provider="gemini", gemini_api_key="dummy")
    vision_res = visual_qa_service.run_vision_check(
        flat_img,
        None,
        agency_mode="ai_full_art",
        expected_headline="SINAV STRATEJİNİ KUR",
        settings=live_settings,
        client=fake_client,
    )
    assert vision_res["status"] == "WARN"  # 7.5 < 8.0 olduğu için PASS olamaz
    assert captured_prompts
    assert "IN_SCENE_GIBBERISH_TEXT" in captured_prompts[0]
    assert "FORBIDDEN_PALETTE_LEAK" in captured_prompts[0]
