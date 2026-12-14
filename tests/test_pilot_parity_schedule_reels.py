"""Çevrimdışı ($0 API kredisi) sınav takvimi & markalı Reels pilot eşitlik testleri."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
from pydantic import SecretStr

from app.config import BASE_DIR, Settings
from app.db.database import get_connection
from app.db.models import BranchAccountCreate
from app.services.background_pool import order_pool_for_batch, parse_background_preset
from app.services.branch_service import create_branch
from app.services.google_ai_service import (
    CONCEPT_STYLE_HINTS,
    build_poster_prompt,
    edit_background_draft,
    generate_background_candidates,
    resolve_concept_aspect_ratio,
)
from app.services.render_worker import MockRenderer, RenderWorker
from app.services.template_registry import approve_and_activate_template
from app.web_app import create_app


def _make_png_bytes(width: int = 32, height: int = 40, color: tuple[int, int, int] = (7, 26, 82)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


class _FakeGenAIClient:
    """Hiçbir ağ çağrısı yapmayan sahte Google GenAI istemcisi ($0 maliyet)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.models = self

    def generate_content(self, *, model: str, contents: Any, config: Any = None) -> Any:
        image_cfg = getattr(config, "image_config", None)
        aspect_ratio = getattr(image_cfg, "aspect_ratio", None)
        self.calls.append(
            {
                "method": "generate_content",
                "model": model,
                "contents": contents,
                "aspect_ratio": aspect_ratio,
            }
        )
        # Metin prompt çevirisi çağrısı
        if image_cfg is None:
            return SimpleNamespace(text="Clean studio backdrop with uncluttered negative space.")
        # Görsel üretim çağrısı
        png_bytes = _make_png_bytes(32, 56 if aspect_ratio == "9:16" else 40)
        part = SimpleNamespace(inline_data=SimpleNamespace(data=png_bytes))
        return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])


def _build_test_app(tmp_path: Path):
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
    return app, worker, mock_renderer, backgrounds_dir, previews_dir, db_path


def test_gitkeep_files_exist_for_schedule_and_reels() -> None:
    assert (BASE_DIR / "data" / "assets" / "backgrounds" / "exam_schedule_post" / ".gitkeep").is_file()
    assert (BASE_DIR / "data" / "assets" / "backgrounds" / "branded_reel_video" / ".gitkeep").is_file()


def test_aspect_ratio_and_concept_style_hints() -> None:
    assert resolve_concept_aspect_ratio("exam_schedule_post") == "4:5"
    assert resolve_concept_aspect_ratio("branded_reel_video") == "9:16"
    assert resolve_concept_aspect_ratio("scholarship_exam_post") == "4:5"

    assert "exam_schedule_post" in CONCEPT_STYLE_HINTS
    assert "65%" in CONCEPT_STYLE_HINTS["exam_schedule_post"]
    assert "branded_reel_video" in CONCEPT_STYLE_HINTS
    assert "220px" in CONCEPT_STYLE_HINTS["branded_reel_video"]
    assert "420px" in CONCEPT_STYLE_HINTS["branded_reel_video"]
    assert "140px" in CONCEPT_STYLE_HINTS["branded_reel_video"]

    prompt_post = build_poster_prompt("exam_schedule_post", "center_stage", "navy", "")
    assert "4:5" in prompt_post
    assert "ZERO text" in prompt_post

    prompt_reel = build_poster_prompt("branded_reel_video", "top_hero", "navy", "")
    assert "9:16" in prompt_reel
    assert "ZERO text" in prompt_reel
    assert "220px" in prompt_reel


def test_ai_generate_and_edit_use_manifest_aspect_ratio(tmp_path: Path) -> None:
    fake_client = _FakeGenAIClient()
    settings = Settings(
        ai_drafts_dir=tmp_path / "drafts",
        gemini_api_key=SecretStr("fake-key"),
    )

    # 4:5 exam_schedule_post
    post_candidates = generate_background_candidates(
        concept_code="exam_schedule_post",
        layout="center_stage",
        theme="navy",
        user_idea_tr="sade takvim zemini",
        count=1,
        settings=settings,
        client=fake_client,
        drafts_dir=tmp_path / "drafts",
    )
    assert len(post_candidates) == 1
    assert post_candidates[0]["aspect_ratio"] == "4:5"
    image_calls = [c for c in fake_client.calls if c["aspect_ratio"] is not None]
    assert image_calls[-1]["aspect_ratio"] == "4:5"

    # 9:16 branded_reel_video generate + edit
    reel_candidates = generate_background_candidates(
        concept_code="branded_reel_video",
        layout="top_hero",
        theme="yellow",
        user_idea_tr="modern kampüs stüdyosu",
        count=1,
        settings=settings,
        client=fake_client,
        drafts_dir=tmp_path / "drafts",
    )
    assert len(reel_candidates) == 1
    assert reel_candidates[0]["aspect_ratio"] == "9:16"
    image_calls = [c for c in fake_client.calls if c["aspect_ratio"] is not None]
    assert image_calls[-1]["aspect_ratio"] == "9:16"

    edited = edit_background_draft(
        draft_id=reel_candidates[0]["draft_id"],
        instruction_tr="ışığı biraz yumuşat",
        concept_code="branded_reel_video",
        layout="top_hero",
        theme="yellow",
        settings=settings,
        client=fake_client,
        drafts_dir=tmp_path / "drafts",
    )
    assert edited["aspect_ratio"] == "9:16"
    image_calls = [c for c in fake_client.calls if c["aspect_ratio"] is not None]
    assert image_calls[-1]["aspect_ratio"] == "9:16"


def test_background_pool_preset_and_diversification(tmp_path: Path) -> None:
    paths = [
        tmp_path / "top_navy_01.png",
        tmp_path / "top_yellow_02.png",
        tmp_path / "center_light_01.png",
        tmp_path / "bottom_navy_01.png",
    ]
    ordered = order_pool_for_batch(paths)
    variants = [parse_background_preset(p.name)["designVariant"] for p in ordered]
    assert len(variants) == 4
    # Ardışık iki öğe aynı designVariant olmamalı
    for prev, curr in zip(variants, variants[1:]):
        assert prev != curr


def test_sample_preview_api_and_templates_listing(tmp_path: Path) -> None:
    app, _worker, _renderer, _bg_dir, previews_dir, _db_path = _build_test_app(tmp_path)
    with TestClient(app) as client:
        # 1. GET /api/v1/templates 5 şablonu ve aspect_ratio alanlarını döndürür
        resp = client.get("/api/v1/templates")
        assert resp.status_code == 200
        by_code = {t["code"]: t for t in resp.json()["templates"]}
        assert "exam_schedule_post" in by_code
        assert "branded_reel_video" in by_code
        assert by_code["exam_schedule_post"]["aspect_ratio"] == "4:5"
        assert by_code["branded_reel_video"]["aspect_ratio"] == "9:16"

        # 2. exam_schedule_post sample preview (POST -> sample.jpg)
        sp_post = client.post("/api/v1/templates/exam_schedule_post/sample-preview", json={})
        assert sp_post.status_code == 200
        sp_post_data = sp_post.json()
        assert sp_post_data["ok"] is True
        assert sp_post_data["aspect_ratio"] == "4:5"
        assert sp_post_data["size_bytes"] > 0
        assert sp_post_data["preview_url"] == "/api/v1/previews/exam_schedule_post/sample.jpg"
        assert (previews_dir / "exam_schedule_post" / "sample.jpg").is_file()

        img_resp = client.get(sp_post_data["preview_url"])
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"].startswith("image/jpeg")

        # 3. branded_reel_video sample preview (REELS -> sample.mp4 + poster.jpg)
        sp_reel = client.post("/api/v1/templates/branded_reel_video/sample-preview", json={"theme": "yellow"})
        assert sp_reel.status_code == 200
        sp_reel_data = sp_reel.json()
        assert sp_reel_data["ok"] is True
        assert sp_reel_data["aspect_ratio"] == "9:16"
        assert sp_reel_data["size_bytes"] > 0
        assert sp_reel_data["poster_size_bytes"] > 0
        assert sp_reel_data["preview_url"] == "/api/v1/previews/branded_reel_video/poster.jpg"
        assert sp_reel_data["sample_video_url"] == "/api/v1/previews/branded_reel_video/sample.mp4"

        poster_resp = client.get(sp_reel_data["preview_url"])
        assert poster_resp.status_code == 200
        assert poster_resp.headers["content-type"].startswith("image/jpeg")

        video_resp = client.get(sp_reel_data["sample_video_url"])
        assert video_resp.status_code == 200
        assert video_resp.headers["content-type"].startswith("video/mp4")

        # 4. Path-traversal koruması
        trav_resp = client.get("/api/v1/previews/branded_reel_video/..%2F..%2F.env")
        assert trav_resp.status_code in (400, 403, 404)
        bad_ext_resp = client.get("/api/v1/previews/branded_reel_video/secret.txt")
        assert bad_ext_resp.status_code == 403


def test_reel_settings_api_and_editor_409_preserved(tmp_path: Path) -> None:
    app, worker, mock_renderer, bg_dir, _previews_dir, db_path = _build_test_app(tmp_path)

    # 9:16 havuz görseli ve örnek şube logosu ekle
    reel_bg_dir = bg_dir / "branded_reel_video"
    reel_bg_dir.mkdir(parents=True, exist_ok=True)
    (reel_bg_dir / "top_yellow_01.png").write_bytes(_make_png_bytes(32, 56, (255, 212, 0)))
    logo_file = tmp_path / "kadikoy_logo.png"
    logo_file.write_bytes(_make_png_bytes(64, 64, (255, 255, 255)))

    with TestClient(app) as client:
        conn = get_connection(db_path)
        try:
            branch = create_branch(
                conn,
                BranchAccountCreate(
                    slug="kadikoy-final",
                    handle="kadikoyfinal",
                    display_name="Kadıköy Final Kurs",
                    city="İstanbul",
                    district="Kadıköy",
                    phone="0216 555 00 00",
                    logo_path=str(logo_file),
                    primary_color="#071A52",
                    secondary_color="#FFD400",
                    brand_tagline="Türkiye'nin eğitim markası",
                ),
            )
            approve_and_activate_template(conn, "branded_reel_video")
        finally:
            conn.close()

        # Kampanya partisi oluştur
        create_resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "branded_reel_video",
                "target_date": "2026-12-14",
                "branch_ids": str(branch.id),
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        batch_data = create_resp.json()
        batch_id = batch_data["batch_id"]
        job_id = batch_data["jobs"][0]["id"]

        # GET /jobs/{id}/editor REELS için 409 sözleşmesi %100 korunmalı
        editor_resp = client.get(f"/jobs/{job_id}/editor")
        assert editor_resp.status_code == 409

        # Reels iş ayarlarını güncelle ve yeniden kuyruğa al
        settings_resp = client.post(
            f"/api/v1/batches/{batch_id}/jobs/{job_id}/reel-settings",
            json={
                "theme_variant": "yellow",
                "overlay_mode": "clean",
                "selected_local_filename": "top_yellow_01.png",
                "enqueue": True,
            },
        )
        assert settings_resp.status_code == 200, settings_resp.text
        updated_job = settings_resp.json()["job"]
        assert updated_job["layout_overrides"]["themeVariant"] == "yellow"
        assert updated_job["layout_overrides"]["overlayMode"] == "clean"
        assert updated_job["background_filename"] == "top_yellow_01.png"
        assert updated_job["status"] == "RENDER_KUYRUKTA"

        # Worker tek işi MockRenderer ile işlesin
        processed = worker.process_job(job_id)
        assert processed.status.value == "RENDER_EDILDI"
        assert len(mock_renderer.calls) >= 1
        last_props = mock_renderer.calls[-1]["props"]
        assert last_props["layout_overrides"]["themeVariant"] == "yellow"
        assert last_props["layout_overrides"]["overlayMode"] == "clean"
        assert "top_yellow_01.png" in str(last_props.get("background_image", ""))
