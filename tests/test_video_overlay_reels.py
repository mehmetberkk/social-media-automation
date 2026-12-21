"""Spec 009: branded_reel_video Hazır Video Giydirme ve post temizliği testleri."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
from pydantic import SecretStr

from app.config import BASE_DIR, Settings
from app.db.database import get_connection
from app.db.models import BranchAccountCreate
from app.services.background_pool import list_concept_backgrounds
from app.services.branch_service import create_branch
from app.services.media_probe import (
    compute_reel_duration_frames,
    find_ffmpeg_bin,
    find_ffprobe_bin,
    generate_synthetic_vertical_video,
    probe_video_metadata,
)
from app.services.render_worker import MockRenderer, RenderWorker
from app.services.template_registry import approve_and_activate_template
from app.web_app import create_app


def _make_png_bytes(color: tuple[int, int, int] = (255, 255, 255)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="PNG")
    return buf.getvalue()


def _build_overlay_test_app(tmp_path: Path):
    db_path = tmp_path / "studio.db"
    exports_dir = tmp_path / "exports"
    backgrounds_dir = tmp_path / "backgrounds"
    previews_dir = tmp_path / "previews"
    drafts_dir = tmp_path / "ai_drafts"
    settings = Settings(
        db_path=db_path,
        exports_dir=exports_dir,
        ai_drafts_dir=drafts_dir,
        llm_provider="mock",
        gemini_api_key=SecretStr("fake-test-key"),
    )
    mock_renderer = MockRenderer()
    worker = RenderWorker(
        db_path=db_path,
        renderer=mock_renderer,
        exports_dir=exports_dir,
    )
    app = create_app(
        db_path=db_path,
        exports_dir=exports_dir,
        backgrounds_dir=backgrounds_dir,
        previews_dir=previews_dir,
        render_worker=worker,
        settings=settings,
        start_worker=False,
    )
    return app, worker, mock_renderer, db_path


def _seed_two_branches_and_activate_reel(db_path: Path, tmp_path: Path) -> tuple[int, int]:
    logo1 = tmp_path / "natavega_logo.png"
    logo2 = tmp_path / "cankaya_logo.png"
    logo1.write_bytes(_make_png_bytes((255, 255, 255)))
    logo2.write_bytes(_make_png_bytes((255, 212, 0)))

    conn = get_connection(db_path)
    try:
        b1 = create_branch(
            conn,
            BranchAccountCreate(
                slug="natavega-final-vip",
                handle="natavega_final_vip",
                display_name="Natavega Final VIP Kurs",
                city="Ankara",
                district="Mamak",
                phone="0312 555 20 26",
                phone_primary="0312 555 20 26",
                application_url="natavegafinal.com",
                logo_path=str(logo1),
                primary_color="#071A52",
                secondary_color="#FFD400",
                brand_tagline="final eğitim kurumları",
            ),
        )
        b2 = create_branch(
            conn,
            BranchAccountCreate(
                slug="cankaya-final-vip",
                handle="cankaya_final_vip",
                display_name="Çankaya Final VIP Kurs",
                city="Ankara",
                district="Çankaya",
                phone="0312 444 10 10",
                phone_primary="0312 444 10 10",
                application_url="cankayafinal.com",
                logo_path=str(logo2),
                primary_color="#071A52",
                secondary_color="#FFD400",
                brand_tagline="final eğitim kurumları",
            ),
        )
        approve_and_activate_template(conn, "branded_reel_video")
        return b1.id, b2.id
    finally:
        conn.close()


def test_bundled_ffmpeg_ffprobe_and_duration_clamping() -> None:
    assert find_ffmpeg_bin() is not None
    assert find_ffprobe_bin() is not None

    # Normal 5s with outro (+2s = 7s = 210 frames)
    main_f, outro_f, total_f = compute_reel_duration_frames(5.0, include_outro=True, fps=30)
    assert (main_f, outro_f, total_f) == (150, 60, 210)

    # Normal 5s without outro (5s = 150 frames)
    main_f, outro_f, total_f = compute_reel_duration_frames(5.0, include_outro=False, fps=30)
    assert (main_f, outro_f, total_f) == (150, 0, 150)

    # Lower clamp (0.5s -> 3.0s = 90 frames + 60 outro = 150)
    main_f, outro_f, total_f = compute_reel_duration_frames(0.5, include_outro=True, fps=30)
    assert (main_f, outro_f, total_f) == (90, 60, 150)

    # Upper clamp (140s -> 90.0s = 2700 frames + 60 outro = 2760)
    main_f, outro_f, total_f = compute_reel_duration_frames(140.0, include_outro=True, fps=30)
    assert (main_f, outro_f, total_f) == (2700, 60, 2760)


def test_single_raw_video_creates_two_branch_overlay_jobs_and_preserves_409(
    tmp_path: Path,
) -> None:
    app, worker, mock_renderer, db_path = _build_overlay_test_app(tmp_path)

    raw_video = tmp_path / "kampus_duyuru.mp4"
    generate_synthetic_vertical_video(raw_video, duration_seconds=3.0, width=1080, height=1920, fps=30)
    meta = probe_video_metadata(raw_video)
    assert meta.width == 1080
    assert meta.height == 1920
    assert meta.has_audio is True
    assert 2.8 <= meta.duration_seconds <= 3.3

    with TestClient(app) as client:
        b1_id, b2_id = _seed_two_branches_and_activate_reel(db_path, tmp_path)
        resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "branded_reel_video",
                "target_date": "2026-12-19",
                "branch_ids": [str(b1_id), str(b2_id)],
                "shared__overlay_style": "top_title_and_bottom",
                "shared__include_outro": "true",
                "shared__keep_original_audio": "true",
                "shared__auto_hide_top_title": "true",
            },
            files={
                "shared_file__source_video_path": (
                    "kampus_duyuru.mp4",
                    raw_video.read_bytes(),
                    "video/mp4",
                )
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        batch_id = data["batch_id"]
        shared = data["batch"]["shared_params"]
        assert shared["source_video_path"].endswith(".mp4")
        assert shared["overlay_style"] == "top_title_and_bottom"
        assert shared["include_outro"] is True
        assert shared["keep_original_audio"] is True
        assert shared["outro_duration_frames"] == 60
        assert shared["duration_frames"] == shared["main_duration_frames"] + 60
        assert 145 <= shared["duration_frames"] <= 160

        jobs = data["jobs"]
        assert len(jobs) == 2
        saved_paths = {j["reel_overlay_settings"]["source_video_path"] for j in jobs}
        assert len(saved_paths) == 1  # Tek ham video iki şubede de paylaşıldı

        # Her şube için GET /jobs/{id}/editor REELS 409 sözleşmesi korunmalı
        for j in jobs:
            ed_resp = client.get(f"/jobs/{j['id']}/editor")
            assert ed_resp.status_code == 409

        # İlk iş için include_outro=False ve overlay_style=frame_band güncelle
        j1_id = jobs[0]["id"]
        upd = client.post(
            f"/api/v1/batches/{batch_id}/jobs/{j1_id}/reel-settings",
            json={
                "overlay_style": "frame_band",
                "include_outro": False,
                "keep_original_audio": False,
                "enqueue": True,
            },
        )
        assert upd.status_code == 200, upd.text
        upd_settings = upd.json()["job"]["reel_overlay_settings"]
        assert upd_settings["overlay_style"] == "frame_band"
        assert upd_settings["include_outro"] is False
        assert upd_settings["keep_original_audio"] is False
        assert upd_settings["duration_frames"] == shared["main_duration_frames"]

        # Worker render props kontrolü (her şubeye kendi logosu + aynı ham video)
        processed = worker.process_job(j1_id)
        assert processed.status.value == "RENDER_EDILDI"
        last_props = mock_renderer.calls[-1]["props"]
        assert last_props["shared_params"]["overlay_style"] == "frame_band"
        assert last_props["shared_params"]["include_outro"] is False
        assert last_props["shared_params"]["source_video_path"] == shared["source_video_path"]


def test_video_overlay_rejects_invalid_extension_and_path_traversal(tmp_path: Path) -> None:
    app, _worker, _renderer, db_path = _build_overlay_test_app(tmp_path)

    with TestClient(app) as client:
        b1_id, _b2_id = _seed_two_branches_and_activate_reel(db_path, tmp_path)
        # 1. Geçersiz uzantı (.txt)
        bad_ext = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "branded_reel_video",
                "target_date": "2026-12-19",
                "branch_ids": [str(b1_id)],
            },
            files={
                "shared_file__source_video_path": (
                    "not_a_video.txt",
                    b"hello world",
                    "text/plain",
                )
            },
        )
        assert bad_ext.status_code == 422

        # 2. Path-traversal dosya yolu (shared__source_video_path)
        traversal = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "branded_reel_video",
                "target_date": "2026-12-19",
                "branch_ids": [str(b1_id)],
                "shared__source_video_path": "../../.env",
            },
        )
        assert traversal.status_code == 422

        # 3. Path-traversal multipart filename
        trav_upload = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "branded_reel_video",
                "target_date": "2026-12-19",
                "branch_ids": [str(b1_id)],
            },
            files={
                "shared_file__source_video_path": (
                    "../../evil.mp4",
                    b"\x00\x00\x00\x18ftypmp42",
                    "video/mp4",
                )
            },
        )
        assert trav_upload.status_code == 422


def test_editorial_pool_excludes_stressed_student_photo() -> None:
    pool_files = list_concept_backgrounds(
        "editorial_card_post",
        backgrounds_dir=BASE_DIR / "data" / "assets" / "backgrounds",
    )
    names = [p.name.lower() for p in pool_files]
    assert not any("student sitting floor" in name for name in names)
