"""010 — Serbest Ajans Afişi (`agency_poster_post`) kapsamlı test paketi ($0 mock)."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest

from app.config import Settings, TEMPLATES_DIR
from app.db.database import get_connection, init_db
from app.db.models import ContentJob, JobStatus, parse_layout_overrides
from app.services import art_direction_service, google_ai_service, vision_layout_service, visual_qa_service
from app.services.branch_service import BranchCreateInput, create_branch
from app.services.template_registry import (
    approve_and_activate_template,
    get_template_manifest,
    sync_templates,
    validate_template_layout_constraints,
)
from app.services.variation_agent import MockVariationProvider, VariationService
from app.web_app import create_app


def _make_busy_pattern(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int]) -> None:
    """Belirtilen dikdörtgen bölgeye yüksek kenar yoğunluklu geometrik doku çizer."""
    x1, y1, x2, y2 = box
    step = 18
    for x in range(x1, x2, step):
        draw.line([(x, y1), (x, y2)], fill=(255, 220, 40), width=4)
    for y in range(y1, y2, step):
        draw.line([(x1, y), (x2, y)], fill=(20, 20, 20), width=4)
    for i in range(0, min(x2 - x1, y2 - y1), 36):
        draw.rectangle([x1 + i, y1 + i, min(x2, x1 + i + 24), min(y2, y1 + i + 24)], fill=(220, 40, 40))


def _create_logo(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (180, 90), (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 170, 80], outline=(7, 26, 82, 255), width=4)
    img.save(path, format="PNG")
    return path


def _setup_agency_app(tmp_path: Path) -> tuple[TestClient, Path, list[int]]:
    db_path = tmp_path / "studio.db"
    logos_dir = tmp_path / "logos"
    bg_dir = tmp_path / "backgrounds"
    (bg_dir / "agency_poster_post").mkdir(parents=True, exist_ok=True)

    logo_1 = _create_logo(logos_dir / "natavega_light.png")
    logo_2 = _create_logo(logos_dir / "cankaya_light.png")

    settings = Settings(
        llm_provider="mock",
        studio_db_path=db_path,
        gemini_api_key="",
    )
    app = create_app(
        db_path=db_path,
        exports_dir=tmp_path / "exports",
        templates_dir=TEMPLATES_DIR,
        logos_dir=logos_dir,
        backgrounds_dir=bg_dir,
        campaign_assets_dir=tmp_path / "assets",
        base_dir=tmp_path,
        variation_service=VariationService(MockVariationProvider()),
        settings=settings,
        start_worker=False,
    )

    conn = get_connection(db_path)
    try:
        init_db(conn)
        sync_templates(conn, TEMPLATES_DIR)
        approve_and_activate_template(conn, "agency_poster_post")
        b1 = create_branch(
            conn,
            BranchCreateInput(
                handle="@natavegafinal",
                display_name="Natavega Final VIP Kurs",
                city="Ankara",
                district="Mamak",
                phone_primary="0312 391 00 47",
                application_url="https://finalvip.edu.tr/natavega",
                brand_tagline="final eğitim kurumları",
                logo_path=str(logo_1),
                logo_dark_path=str(logo_1),
                primary_color="#071A52",
                secondary_color="#FFD400",
            ),
        )
        b2 = create_branch(
            conn,
            BranchCreateInput(
                handle="@cankayafinal",
                display_name="Çankaya Final VIP Kurs",
                city="Ankara",
                district="Çankaya",
                phone_primary="0312 444 00 47",
                application_url="https://finalvip.edu.tr/cankaya",
                brand_tagline="final eğitim kurumları",
                logo_path=str(logo_2),
                logo_dark_path=str(logo_2),
                primary_color="#071A52",
                secondary_color="#FFD400",
            ),
        )
        branch_ids = [b1.id, b2.id]
    finally:
        conn.close()

    return TestClient(app), db_path, branch_ids


def test_agency_presets_registry_and_endpoint(tmp_path: Path) -> None:
    presets = art_direction_service.list_art_direction_presets(templates_dir=TEMPLATES_DIR)
    preset_ids = {p["id"] for p in presets}
    assert {
        "paper_collage",
        "editorial_magazine",
        "minimal_3d",
        "cinematic_photo",
        "special_day",
        "custom_free",
    }.issubset(preset_ids)
    assert len(presets) >= 6

    for p in presets:
        assert p["label_tr"]
        assert p["description_tr"]
        assert p["prompt_directive_en"]
        assert p["default_footer_style"] in {"solid_bar", "floating_pill", "minimal_transparent"}
        assert p["recommended_modes"]

    client, _db, _ids = _setup_agency_app(tmp_path)
    with client:
        resp = client.get("/api/v1/agency/presets")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["presets"]) >= 6
        assert {item["id"] for item in data["presets"]} == preset_ids


def test_agency_manifest_passes_layout_constraints(db_conn: sqlite3.Connection) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    manifest = get_template_manifest(db_conn, "agency_poster_post")
    assert manifest.renderer_composition_id == "AgencyPosterPost"
    assert manifest.width == 1080 and manifest.height == 1350
    check = validate_template_layout_constraints(manifest)
    assert check.is_valid is True, f"agency_poster_post layout hataları: {check.errors}"


def test_vision_layout_selects_right_when_left_is_busy(tmp_path: Path) -> None:
    img_path = tmp_path / "left_busy.png"
    img = Image.new("RGB", (1080, 1350), (14, 30, 78))
    draw = ImageDraw.Draw(img)
    _make_busy_pattern(draw, (0, 0, 520, 1120))
    img.save(img_path, format="PNG")

    result = vision_layout_service.analyze_image_for_layout(
        img_path,
        headline="Geleceğini Tasarla",
        subtext="Yeni dönem kayıtları başladı.",
        settings=Settings(llm_provider="mock"),
    )
    box = result["text_box"]
    assert box["x_pct"] >= 45.0, f"Sol doluyken sağ boşluğu seçmeliydi, bulunan: {box}"
    assert 6.0 <= box["x_pct"] <= 60.0
    assert 6.0 <= box["y_pct"] <= 62.0
    assert box["y_pct"] < 84.0
    assert 0.0 <= result["scrim"]["opacity"] <= 0.65
    assert 0.0 <= result["confidence"] <= 1.0
    assert result["palette"]["footer_tone"] == "light"  # Koyu alt zemin -> beyaz logo


def test_vision_layout_selects_top_when_bottom_middle_is_busy(tmp_path: Path) -> None:
    img_path = tmp_path / "bottom_busy.png"
    img = Image.new("RGB", (1080, 1350), (240, 244, 250))
    draw = ImageDraw.Draw(img)
    _make_busy_pattern(draw, (0, 460, 1080, 1350))
    img.save(img_path, format="PNG")

    result = vision_layout_service.analyze_image_for_layout(
        img_path,
        headline="Başarıya Hazır Mısın?",
        subtext=None,
        settings=Settings(llm_provider="mock"),
    )
    box = result["text_box"]
    assert box["y_pct"] <= 15.0, f"Alt/orta doluyken üst boşluğu seçmeliydi, bulunan: {box}"
    assert 6.0 <= box["x_pct"] <= 60.0
    assert 6.0 <= box["y_pct"] <= 62.0
    assert box["y_pct"] < 84.0
    assert result["palette"]["text_color"] in ("#001CA8", "#071A52")


def test_analyze_layout_endpoint_persists_free_layout(tmp_path: Path) -> None:
    client, db_path, branch_ids = _setup_agency_app(tmp_path)

    # Solu dolu, sağı boş gerçek test görseli oluştur
    bg_path = tmp_path / "backgrounds" / "agency_poster_post" / "test_left_busy.png"
    img = Image.new("RGB", (1080, 1350), (12, 26, 68))
    draw = ImageDraw.Draw(img)
    _make_busy_pattern(draw, (0, 0, 520, 1100))
    img.save(bg_path, format="PNG")

    with client:
        create_resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "agency_poster_post",
                "target_date": "2026-12-20",
                "branch_ids": [str(branch_ids[0])],
                "shared__agency_mode": "vision_layout",
                "shared__art_preset": "cinematic_photo",
                "shared__shared_headline": "Geleceğini Bugünden Tasarla",
                "shared__footer_style": "floating_pill",
                "shared__base_image_path": str(bg_path),
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        batch_data = create_resp.json()
        job_id = batch_data["jobs"][0]["id"]

        # Görseli iş kaydına bağla
        conn = get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    "UPDATE content_jobs SET background_image_path = ? WHERE id = ?",
                    (str(bg_path), job_id),
                )
        finally:
            conn.close()

        analyze_resp = client.post(f"/api/v1/jobs/{job_id}/analyze-layout")
        assert analyze_resp.status_code == 200, analyze_resp.text
        payload = analyze_resp.json()
        assert payload["ok"] is True
        free_layout = payload["free_layout"]
        assert free_layout["text_box"]["x_pct"] >= 45.0

        # DB'ye kaydedildiğini ve katı şemadan geçtiğini doğrula
        conn = get_connection(db_path)
        try:
            row = conn.execute("SELECT layout_overrides_json FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
            assert row is not None
            parsed = parse_layout_overrides(row["layout_overrides_json"])
            assert parsed is not None
            assert parsed.freeLayout is not None
            assert parsed.freeLayout["text_box"]["x_pct"] == free_layout["text_box"]["x_pct"]
        finally:
            conn.close()


def test_agency_mode_a_and_b_prompts_and_qa_labels(tmp_path: Path) -> None:
    prompt_a = google_ai_service.build_agency_poster_prompt(
        agency_mode="vision_layout",
        art_preset="paper_collage",
        user_idea_tr="Canlı gençlik ve sınav motivasyonu",
        theme="navy",
        templates_dir=TEMPLATES_DIR,
    )
    assert "ZERO text" in prompt_a
    assert "bottom 16%" in prompt_a.lower()

    prompt_b = google_ai_service.build_agency_poster_prompt(
        agency_mode="ai_full_art",
        art_preset="editorial_magazine",
        user_idea_tr="Üniversiteye hazırlık kapak afişi",
        headline_tr="Geleceğini Şekillendir",
        subtext_tr="Özel Çalışma Programı",
        theme="navy",
        templates_dir=TEMPLATES_DIR,
    )
    assert "Geleceğini Şekillendir" in prompt_b
    assert "bottom 16%" in prompt_b.lower()
    assert "ZERO fake logos" in prompt_b
    assert "Ç, Ğ, İ, Ö, Ş, Ü" in prompt_b

    # Yeni QA etiketleri Türkçe sözlükte mevcut
    assert "TURKISH_TYPO_IN_IMAGE" in visual_qa_service.QA_ISSUE_LABELS_TR
    assert "SUBJECT_OCCLUSION" in visual_qa_service.QA_ISSUE_LABELS_TR

    # ai_full_art piksel QA'sı üstte görsel varken orta alan sakin kalsa da DEAD_CENTER_VOID yanlış alarmı vermez
    flat_with_logo = tmp_path / "full_art_flat_center.jpg"
    img = Image.new("RGB", (1080, 1350), (10, 24, 66))
    draw = ImageDraw.Draw(img)
    # Üst 1/3 afiş başlık/sanat alanı (orta alan tamamen sakin/düz kalır)
    draw.rectangle([120, 110, 960, 340], fill=(227, 6, 19))
    draw.rectangle([160, 150, 920, 300], fill=(255, 222, 0))
    # Alt logo bandına belirgin içerik çiz
    draw.rectangle([280, 1150, 800, 1280], fill=(255, 255, 255))
    draw.rectangle([310, 1180, 420, 1250], fill=(217, 30, 42))
    img.save(flat_with_logo, format="JPEG", quality=95)

    report_b = visual_qa_service.check_poster_image(
        flat_with_logo,
        "top_hero",
        agency_mode="ai_full_art",
    )
    issue_codes = {i["code"] for i in report_b["issues"]}
    assert "DEAD_CENTER_VOID" not in issue_codes
    assert report_b["status"] == "PASS", report_b

    # Ancak üst/orta gövde tamamen düz/boşsa A-05 EMPTY_AI_POSTER ile FAIL yakalanır
    truly_empty = tmp_path / "full_art_empty_body.jpg"
    empty_img = Image.new("RGB", (1080, 1350), (10, 24, 66))
    empty_draw = ImageDraw.Draw(empty_img)
    empty_draw.rectangle([280, 1150, 800, 1280], fill=(255, 255, 255))
    empty_img.save(truly_empty, format="JPEG", quality=95)
    empty_report = visual_qa_service.check_poster_image(
        truly_empty,
        "top_hero",
        agency_mode="ai_full_art",
    )
    assert empty_report["status"] == "FAIL"
    assert any(i["code"] == "EMPTY_AI_POSTER" for i in empty_report["issues"])

    # vision_layout özne çakışması varsa SUBJECT_OCCLUSION üretir
    report_overlap = visual_qa_service.check_poster_image(
        flat_with_logo,
        "top_hero",
        agency_mode="vision_layout",
        free_layout={
            "text_box": {"x_pct": 10.0, "y_pct": 10.0, "width_pct": 50.0, "align": "left"},
            "subject_avoid_boxes": [
                {"x_pct": 10.0, "y_pct": 10.0, "width_pct": 50.0, "height_pct": 30.0, "label": "face"}
            ],
        },
    )
    assert any(i["code"] == "SUBJECT_OCCLUSION" for i in report_overlap["issues"])


def test_expand_agency_art_prompt_mock_and_gemini_modes(tmp_path: Path) -> None:
    from types import SimpleNamespace

    # 1) STUDIO_LLM_PROVIDER=mock -> deterministik ($0) prompt
    mock_settings = Settings(_env_file=None, llm_provider="mock", gemini_api_key="")
    mock_prompt_b = google_ai_service.expand_agency_art_prompt(
        brief_tr="YKS erken kayıt dergi kapağı",
        headline_tr="ZİRVEYE YENİ ROTA",
        subtext_tr="2026-2027 Erken Kayıt Dönemi Başladı",
        art_preset="editorial_magazine",
        agency_mode="ai_full_art",
        brand_colors=["#071A52", "#FFD400"],
        settings=mock_settings,
        templates_dir=TEMPLATES_DIR,
    )
    assert "ZİRVEYE YENİ ROTA" in mock_prompt_b
    assert "PowerPoint" in mock_prompt_b
    assert "ZERO fake logos" in mock_prompt_b

    # 2) STUDIO_LLM_PROVIDER=gemini -> iki aşamalı Art Director çağrısı + güvenlik kuyruğu
    captured_calls: list[dict[str, object]] = []

    class _StubModels:
        def generate_content(self, *, model: str, contents: object, config: object = None) -> object:
            captured_calls.append({"model": model, "contents": contents, "config": config})
            return SimpleNamespace(
                text=(
                    "Sculpted medium-format editorial magazine portrait of a poised Turkish student "
                    "with integrated display typography and a calm dark ambient bottom floor gradient."
                )
            )

    gemini_settings = Settings(
        _env_file=None,
        llm_provider="gemini",
        gemini_api_key="dummy-key",
        gemini_text_model="gemini-3.5-flash",
    )
    expanded_b = google_ai_service.expand_agency_art_prompt(
        "YKS erken kayıt dergi kapağı",
        "ZİRVEYE YENİ ROTA",
        "2026-2027 Erken Kayıt Dönemi Başladı",
        "editorial_magazine",
        "ai_full_art",
        ["#071A52", "#FFD400"],
        settings=gemini_settings,
        client=SimpleNamespace(models=_StubModels()),
        templates_dir=TEMPLATES_DIR,
    )
    assert len(captured_calls) == 1
    assert captured_calls[0]["model"] == "gemini-3.5-flash"
    assert "Sculpted medium-format editorial magazine portrait" in expanded_b
    assert '"ZİRVEYE YENİ ROTA"' in expanded_b
    assert "Ç, Ğ, İ, Ö, Ş, Ü" in expanded_b

    # 3) Canlı Vision dar genişlik (örn. %31) döndürse bile 42%..82% aralığına dengelenir
    sample_img = tmp_path / "vision_narrow.png"
    Image.new("RGB", (1080, 1350), (14, 28, 68)).save(sample_img, format="PNG")
    refined = vision_layout_service._refine_live_vision_layout(
        {
            "text_box": {"x_pct": 8.0, "y_pct": 10.0, "width_pct": 31.0, "align": "left"},
            "palette": {
                "text_color": "#FFFFFF",
                "accent_color": "#F5B800",
                "badge_bg": "#071A52",
                "badge_text": "#FFFFFF",
                "footer_tone": "dark",
            },
            "scrim": {"direction": "left", "opacity": 0.3, "color": "#071A52"},
            "subject_avoid_boxes": [],
            "confidence": 0.88,
            "reasoning_tr": "Test dar kutu genişletme.",
        },
        sample_img,
        headline="DİSİPLİN BAŞARININ ANAHTARIDIR",
        subtext="Planlı çalışma sistemi.",
    )
    assert 42.0 <= refined["text_box"]["width_pct"] <= 82.0
    assert refined["palette"]["footer_tone"] == "light"  # Koyu alt zemin (14,28,68) -> light logo


def test_agency_multi_branch_batch_and_zip_export(tmp_path: Path) -> None:
    client, db_path, branch_ids = _setup_agency_app(tmp_path)

    with client:
        for mode in ("vision_layout", "ai_full_art"):
            resp = client.post(
                "/api/v1/batches",
                data={
                    "concept_code": "agency_poster_post",
                    "target_date": "2026-12-21",
                    "branch_ids": [str(bid) for bid in branch_ids],
                    "shared__agency_mode": mode,
                    "shared__art_preset": "minimal_3d",
                    "shared__shared_headline": "Hedefe Odaklan",
                    "shared__footer_style": "solid_bar",
                },
            )
            assert resp.status_code == 201, resp.text
            data = resp.json()
            batch_id = data["batch_id"]
            assert len(data["jobs"]) == 2

            # Sahte render edilmiş JPG çıktıları ekle ve ZIP dışa aktarımı doğrula
            conn = get_connection(db_path)
            try:
                with conn:
                    for job_item in data["jobs"]:
                        media_file = tmp_path / "exports" / f"agency_{mode}_{job_item['id']}.jpg"
                        media_file.parent.mkdir(parents=True, exist_ok=True)
                        Image.new("RGB", (1080, 1350), (15, 30, 75)).save(media_file, format="JPEG")
                        conn.execute(
                            "UPDATE content_jobs SET status = ?, output_media_path = ? WHERE id = ?",
                            (JobStatus.ONAYLANDI.value, str(media_file), job_item["id"]),
                        )
            finally:
                conn.close()

            zip_resp = client.get(f"/api/v1/batches/{batch_id}/export.zip")
            assert zip_resp.status_code == 200
            with zipfile.ZipFile(BytesIO(zip_resp.content)) as zf:
                names = zf.namelist()
                assert any(n.endswith(".jpg") for n in names)
                assert any(n.endswith(".txt") for n in names)
