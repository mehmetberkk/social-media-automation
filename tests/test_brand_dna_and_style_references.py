"""011 — Gerçek Ajans Arşivi, Marka DNA Kilidi, Stil Referansları ve centered_emblem test paketi ($0 mock)."""

from __future__ import annotations

import json
import re
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.config import Settings, TEMPLATES_DIR
from app.db.database import get_connection, init_db
from app.db.models import parse_layout_overrides
from app.services import (
    art_direction_service,
    google_ai_service,
    style_reference_service,
    vision_layout_service,
)
from app.services.template_registry import sync_templates
from app.services.variation_agent import MockVariationProvider, VariationService
from app.web_app import create_app
from scripts import extract_style_references


def _make_image_bytes(
    fmt: str = "PNG",
    size: tuple[int, int] = (240, 300),
    color: tuple[int, int, int] = (0, 28, 168),
) -> bytes:
    img = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, size[0] - 20, 80], fill=(255, 222, 0))
    draw.ellipse(
        [size[0] // 2 - 30, size[1] // 2 - 30, size[0] // 2 + 30, size[1] // 2 + 30],
        fill=(227, 6, 19),
    )
    buf = BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_synthetic_6x3_grid(path: Path, cell_w: int = 210, cell_h: int = 280) -> Path:
    """Sentetik 6×3 Instagram profil ekran görüntüsü (koyu ayraçlı + köşe ikon simülasyonlu)."""
    cols, rows = 6, 3
    sep = 2
    width = cols * cell_w + (cols - 1) * sep
    height = rows * cell_h + (rows - 1) * sep
    img = Image.new("RGB", (width, height), (8, 8, 12))
    draw = ImageDraw.Draw(img)

    palette = [
        (0, 28, 168),
        (248, 249, 252),
        (227, 6, 19),
        (0, 34, 184),
        (255, 222, 0),
        (255, 255, 255),
    ]
    for r in range(rows):
        for c in range(cols):
            x0 = c * (cell_w + sep)
            y0 = r * (cell_h + sep)
            bg = palette[(r * 2 + c) % len(palette)]
            draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h - 1], fill=bg)
            # İç grafik detay (kenar/kontrast filtresinden geçsin)
            draw.rectangle([x0 + 24, y0 + 40, x0 + cell_w - 24, y0 + 88], fill=(255, 222, 0) if bg[0] < 100 else (0, 28, 168))
            draw.ellipse([x0 + 50, y0 + 115, x0 + cell_w - 50, y0 + 215], fill=(227, 6, 19) if bg != (227, 6, 19) else (255, 255, 255))
            # Sağ üstte küçük sahte Instagram ikon noktası (dış %4 içinde kalır)
            draw.rectangle([x0 + cell_w - 6, y0 + 1, x0 + cell_w - 1, y0 + 6], fill=(255, 0, 255))

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")
    return path


def _make_busy_image(path: Path, *, bg_color: tuple[int, int, int] = (247, 248, 250)) -> Path:
    """Pencere çıtası / kitaplık gibi yüksek kenar yoğunluklu ve varyanslı test görseli."""
    img = Image.new("RGB", (400, 500), bg_color)
    draw = ImageDraw.Draw(img)
    for x in range(0, 400, 16):
        draw.line([(x, 0), (x, 500)], fill=(0, 28, 168), width=5)
    for y in range(0, 500, 18):
        draw.line([(0, y), (400, y)], fill=(227, 6, 19), width=4)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")
    return path


def _setup_test_app(tmp_path: Path) -> tuple[TestClient, Path]:
    db_path = tmp_path / "studio.db"
    style_refs_dir = tmp_path / "style_references"
    style_refs_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        llm_provider="mock",
        studio_db_path=db_path,
        gemini_api_key="",
        ai_drafts_dir=tmp_path / "ai_drafts",
    )
    app = create_app(
        db_path=db_path,
        exports_dir=tmp_path / "exports",
        templates_dir=TEMPLATES_DIR,
        logos_dir=tmp_path / "logos",
        backgrounds_dir=tmp_path / "backgrounds",
        campaign_assets_dir=tmp_path / "assets",
        style_references_dir=style_refs_dir,
        base_dir=tmp_path,
        variation_service=VariationService(MockVariationProvider()),
        settings=settings,
        start_worker=False,
    )
    conn = get_connection(db_path)
    try:
        init_db(conn)
        sync_templates(conn, TEMPLATES_DIR)
    finally:
        conn.close()
    return TestClient(app), style_refs_dir


def test_synthetic_6x3_grid_slicer_produces_18_clean_4_5_tiles(tmp_path: Path) -> None:
    grid_path = _make_synthetic_6x3_grid(tmp_path / "synthetic_grid.png")
    tiles = extract_style_references.slice_grid_image(
        grid_path,
        cols=6,
        rows=3,
        inner_crop_pct=0.045,
        target_size=(400, 500),
    )
    assert len(tiles) == 18
    for tile in tiles:
        im: Image.Image = tile["image"]
        w, h = im.size
        assert (w, h) == (400, 500)
        assert abs((w / h) - 0.8) < 0.01
        # Sağ üst köşe %4.5 iç kırpmayla temizlendiği için sahte magenta (255,0,255) piksel olmamalı
        top_right_px = im.getpixel((w - 2, 2))
        assert not (top_right_px[0] > 230 and top_right_px[1] < 40 and top_right_px[2] > 230)


def test_brand_dna_json_and_all_presets_enforce_real_archive_palette() -> None:
    dna = art_direction_service.load_brand_dna(templates_dir=TEMPLATES_DIR)
    assert dna["palette"]["royal_blue"] == "#001CA8"
    assert dna["palette"]["flag_red"] == "#E30613"
    assert dna["palette"]["vivid_yellow"] == "#FFDE00"
    assert dna["palette"]["clean_white"] == "#FFFFFF"
    assert dna["signature"]["default_footer_style"] == "centered_emblem"
    forbidden = [str(x).lower() for x in dna["forbidden_palettes_en"]]
    assert "terracotta" in forbidden
    assert "champagne gold" in forbidden
    assert "pastel beige" in forbidden

    presets = art_direction_service.load_art_direction_presets(templates_dir=TEMPLATES_DIR)
    ids = {p.id for p in presets}
    assert {
        "royal_blue_doodle",
        "white_notebook_collage",
        "red_yellow_campaign",
        "conceptual_flatlay",
        "special_day",
        "custom_free",
        "paper_collage",
        "editorial_magazine",
        "minimal_3d",
        "cinematic_photo",
    }.issubset(ids)

    banned_positive_patterns = [
        r"(?<!zero )(?<!no )terracotta",
        r"(?<!zero )(?<!no )warm ochre",
        r"(?<!zero )(?<!no )brushed brass",
        r"(?<!zero )(?<!no )champagne",
        r"(?<!zero )(?<!no )golden-hour",
        r"(?<!zero )(?<!no )warm coffee",
    ]

    for preset in presets:
        directive_lower = preset.prompt_directive_en.lower()
        assert "#001ca8" in directive_lower, f"{preset.id} missing #001CA8"
        assert "#ffde00" in directive_lower, f"{preset.id} missing #FFDE00"
        assert "#e30613" in directive_lower, f"{preset.id} missing #E30613"
        assert preset.recommended_footer_style == "centered_emblem"
        for pattern in banned_positive_patterns:
            assert re.search(pattern, directive_lower) is None, (
                f"{preset.id} contains banned palette phrase matching {pattern!r}"
            )


def test_brand_palette_lock_prompt_reads_brand_dna_rules() -> None:
    prompt_locked = google_ai_service.build_agency_poster_prompt(
        agency_mode="ai_full_art",
        art_preset="royal_blue_doodle",
        user_idea_tr="Çalışma masası ve ok doodle kompozisyonu",
        headline_tr="STRATEJİNİ KUR",
        templates_dir=TEMPLATES_DIR,
    )
    assert "MANDATORY CORPORATE BRAND PALETTE LOCK" in prompt_locked
    assert "#001CA8" in prompt_locked
    assert "#FFDE00" in prompt_locked
    assert "#E30613" in prompt_locked
    assert "terracotta" in prompt_locked.lower()
    assert "champagne gold" in prompt_locked.lower()
    assert "bottom 14% center" in prompt_locked.lower()

    prompt_unlocked = google_ai_service.build_agency_poster_prompt(
        agency_mode="vision_layout",
        art_preset="custom_free",
        user_idea_tr="Serbest deneysel sahne",
        lock_brand_palette=False,
        templates_dir=TEMPLATES_DIR,
    )
    assert "MANDATORY CORPORATE BRAND PALETTE LOCK" not in prompt_unlocked


def test_pick_matching_references_never_selects_raw_6x3_grid(tmp_path: Path) -> None:
    ref_dir = tmp_path / "refs"
    ref_dir.mkdir(parents=True, exist_ok=True)

    # Ham 6×3 geniş ekran görüntüsü (ASLA seçilmemeli!)
    raw_grid = ref_dir / "Ekran_goruntusu_grid_6x3.png"
    Image.new("RGB", (1280, 840), (0, 28, 168)).save(raw_grid, format="PNG")

    # Temiz tekil 4:5 referanslar
    rb1 = ref_dir / "royal_blue_doodle_pusula.jpg"
    rb2 = ref_dir / "royal_blue_doodle_masa.jpg"
    wn1 = ref_dir / "white_notebook_collage_kariyer.jpg"
    Image.new("RGB", (480, 600), (0, 28, 168)).save(rb1, format="JPEG")
    Image.new("RGB", (480, 600), (0, 34, 184)).save(rb2, format="JPEG")
    Image.new("RGB", (480, 600), (250, 250, 252)).save(wn1, format="JPEG")

    manifest = {
        "version": "1.0.0",
        "references": [
            {
                "id": "ref_grid_bad",
                "filename": raw_grid.name,
                "category": "royal_blue_doodle",
                "label": "Raw Grid",
                "width": 1280,
                "height": 840,
                "aspect_ratio": 1.524,
                "is_sliced_single": False,
                "is_hero": True,
            },
            {
                "id": "ref_rb_1",
                "filename": rb1.name,
                "category": "royal_blue_doodle",
                "label": "Pusula",
                "width": 480,
                "height": 600,
                "aspect_ratio": 0.8,
                "is_sliced_single": True,
                "is_hero": True,
            },
            {
                "id": "ref_rb_2",
                "filename": rb2.name,
                "category": "royal_blue_doodle",
                "label": "Masa",
                "width": 640,
                "height": 800,
                "aspect_ratio": 0.8,
                "is_sliced_single": True,
                "is_hero": True,
            },
            {
                "id": "ref_wn_1",
                "filename": wn1.name,
                "category": "white_notebook_collage",
                "label": "Kariyer",
                "width": 480,
                "height": 600,
                "aspect_ratio": 0.8,
                "is_sliced_single": True,
                "is_hero": True,
            },
        ],
    }
    (ref_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    picked_blue = style_reference_service.pick_matching_references(
        "royal_blue_doodle",
        limit=2,
        style_refs_dir=ref_dir,
    )
    assert len(picked_blue) == 2
    assert all(p["id"] != "ref_grid_bad" for p in picked_blue)
    assert all(p["category"] == "royal_blue_doodle" for p in picked_blue)

    picked_white = style_reference_service.pick_matching_references(
        "white_notebook_collage",
        limit=2,
        style_refs_dir=ref_dir,
    )
    assert len(picked_white) == 1
    assert picked_white[0]["id"] == "ref_wn_1"


def test_multimodal_style_references_passed_to_art_director_and_nano_banana(tmp_path: Path) -> None:
    ref_dir = tmp_path / "refs"
    created = style_reference_service.save_style_reference(
        original_filename="gecmis_afis.png",
        raw_bytes=_make_image_bytes("PNG"),
        label="Final VIP Ornek",
        category="royal_blue_doodle",
        style_refs_dir=ref_dir,
    )
    recorded_calls: list[dict] = []
    fake_png = _make_image_bytes("PNG", color=(0, 28, 168))

    class _FakeModels:
        def generate_content(self, *, model, contents, config=None):
            recorded_calls.append({"model": model, "contents": contents})
            if model == "gemini-3.5-flash":
                return SimpleNamespace(
                    text="Award-winning #001CA8 electric royal blue poster with #FFDE00 and #E30613 highlight strips."
                )
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(
                                    inline_data=SimpleNamespace(data=fake_png, mime_type="image/png")
                                )
                            ]
                        )
                    )
                ]
            )

    fake_client = SimpleNamespace(models=_FakeModels())
    settings = Settings(
        llm_provider="gemini",
        gemini_api_key="dummy-test-key",
        gemini_text_model="gemini-3.5-flash",
        gemini_image_model="gemini-nano-banana-3",
        ai_drafts_dir=tmp_path / "drafts",
    )

    candidates = google_ai_service.generate_background_candidates(
        concept_code="agency_poster_post",
        layout="top_hero",
        theme="navy",
        user_idea_tr="Bursluluk kampanyası",
        count=1,
        agency_mode="vision_layout",
        art_preset="royal_blue_doodle",
        lock_brand_palette=True,
        style_reference_ids=[created["id"]],
        style_references_dir=ref_dir,
        settings=settings,
        client=fake_client,
        drafts_dir=tmp_path / "drafts",
        templates_dir=TEMPLATES_DIR,
    )

    assert len(recorded_calls) == 2
    director_contents = recorded_calls[0]["contents"]
    image_contents = recorded_calls[1]["contents"]

    assert isinstance(director_contents, list)
    assert isinstance(image_contents, list)
    assert any(getattr(part, "inline_data", None) is not None for part in director_contents)
    assert any(getattr(part, "inline_data", None) is not None for part in image_contents)

    image_prompt_text = next(x for x in image_contents if isinstance(x, str))
    assert "DO NOT copy any text, numbers" in image_prompt_text
    assert "bottom 14% center" in image_prompt_text.lower()
    assert candidates[0]["lock_brand_palette"] is True
    assert candidates[0]["style_reference_ids"] == [created["id"]]
    assert candidates[0]["style_references_count"] == 1


def test_style_reference_api_crud_sync_and_security(tmp_path: Path) -> None:
    client, _style_refs_dir = _setup_test_app(tmp_path)

    # Empty list
    res_empty = client.get("/api/v1/agency/style-references")
    assert res_empty.status_code == 200
    assert res_empty.json()["count"] == 0

    # Valid upload with category
    upload_res = client.post(
        "/api/v1/agency/style-references?label=Final%20VIP%20Kolaj&category=white_notebook_collage",
        files={"file": ("afis.png", _make_image_bytes("PNG"), "image/png")},
    )
    assert upload_res.status_code == 201
    created = upload_res.json()["reference"]
    ref_id = created["id"]
    assert created["category"] == "white_notebook_collage"
    assert created["url"].endswith(f"/{ref_id}/file")

    # List returns uploaded item
    list_res = client.get("/api/v1/agency/style-references?category=white_notebook_collage")
    assert list_res.status_code == 200
    assert list_res.json()["count"] == 1
    assert list_res.json()["references"][0]["id"] == ref_id

    # Sync archive works cleanly on empty archive without deleting manual upload
    sync_res = client.post("/api/v1/agency/style-references/sync-archive")
    assert sync_res.status_code == 200
    assert sync_res.json()["ok"] is True
    assert sync_res.json()["count"] == 1

    # Fetch image bytes
    file_res = client.get(created["url"])
    assert file_res.status_code == 200
    assert file_res.headers["content-type"].startswith("image/")

    # Invalid extension rejected
    bad_ext = client.post(
        "/api/v1/agency/style-references",
        files={"file": ("script.svg", b"<svg></svg>", "image/svg+xml")},
    )
    assert bad_ext.status_code == 422

    # Spoofed extension rejected
    spoof = client.post(
        "/api/v1/agency/style-references",
        files={"file": ("fake.png", b"not actually a png", "image/png")},
    )
    assert spoof.status_code == 422

    # Path traversal rejected
    trav = client.delete("/api/v1/agency/style-references/..%2Fsecret")
    assert trav.status_code in (403, 404)

    # Delete valid reference
    del_res = client.delete(f"/api/v1/agency/style-references/{ref_id}")
    assert del_res.status_code == 200
    assert del_res.json()["count"] == 0


def test_vision_layout_brand_palette_lock_and_mandatory_busy_scrim(tmp_path: Path) -> None:
    busy_img = _make_busy_image(tmp_path / "busy_mullions.png", bg_color=(247, 248, 250))

    # Local Pillow mode
    local_spec = vision_layout_service.analyze_image_for_layout(
        busy_img,
        headline="SINAVA DEĞİL, GELECEĞE HAZIRLAN",
        subtext="Güçlü rehberlik ve deneme takibi",
        lock_brand_palette=True,
        settings=Settings(llm_provider="mock"),
    )
    assert local_spec["scrim"]["direction"] != "none"
    assert local_spec["scrim"]["opacity"] >= 0.42
    assert local_spec["palette"]["text_color"] in ("#FFFFFF", "#001CA8")
    assert local_spec["palette"]["accent_color"] in ("#FFDE00", "#E30613")

    # Stubbed Gemini Vision returning banned terracotta palette & no scrim
    fake_json = """
    {
      "text_box": {"x_pct": 10.0, "y_pct": 10.0, "width_pct": 62.0, "align": "left"},
      "palette": {
        "text_color": "#2E1A12",
        "accent_color": "#C65D3B",
        "badge_bg": "#C65D3B",
        "badge_text": "#FFFFFF",
        "footer_tone": "dark"
      },
      "scrim": {"direction": "none", "opacity": 0.0, "color": "#C65D3B"},
      "subject_avoid_boxes": [],
      "confidence": 0.9,
      "reasoning_tr": "Test vision output"
    }
    """
    fake_client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=lambda **kwargs: SimpleNamespace(text=fake_json)
        )
    )
    locked_spec = vision_layout_service.analyze_image_for_layout(
        busy_img,
        headline="GELECEĞE HAZIRLAN",
        lock_brand_palette=True,
        settings=Settings(llm_provider="gemini", gemini_api_key="dummy"),
        client=fake_client,
    )
    assert locked_spec["palette"]["text_color"] in ("#FFFFFF", "#001CA8")
    assert locked_spec["palette"]["accent_color"] in ("#FFDE00", "#E30613")
    assert locked_spec["scrim"]["direction"] != "none"
    assert locked_spec["scrim"]["opacity"] >= 0.42


def test_centered_emblem_is_valid_layout_override_and_template_default() -> None:
    parsed = parse_layout_overrides(
        {
            "version": 1,
            "agencyMode": "ai_full_art",
            "artPreset": "royal_blue_doodle",
            "footerStyle": "centered_emblem",
            "logoTone": "light",
        }
    )
    assert parsed is not None
    assert parsed.footerStyle == "centered_emblem"

    manifest = json.loads((TEMPLATES_DIR / "agency_poster_post" / "template.json").read_text(encoding="utf-8"))
    footer_field = next(f for f in manifest["shared_fields"] if f["name"] == "footer_style")
    assert footer_field["default"] == "centered_emblem"
    assert "centered_emblem" in footer_field["options"]


def test_style_reference_thumbnail_cache_headers_and_traversal_protection(tmp_path: Path) -> None:
    client, _style_refs_dir = _setup_test_app(tmp_path)

    # 900x1125 büyük görsel yükle
    large_bytes = _make_image_bytes("PNG", size=(900, 1125))
    upload_res = client.post(
        "/api/v1/agency/style-references?label=Buyuk%20Afis&category=royal_blue_doodle",
        files={"file": ("buyuk_afis.png", large_bytes, "image/png")},
    )
    assert upload_res.status_code == 201
    created = upload_res.json()["reference"]
    ref_id = created["id"]
    assert created["url"] == f"/api/v1/agency/style-references/{ref_id}/file"
    assert created["thumbnail_url"] == f"/api/v1/agency/style-references/{ref_id}/file?thumb=1"

    # Liste yanıtında thumbnail_url ve tam çözünürlüklü url birlikte dönmeli
    list_res = client.get("/api/v1/agency/style-references")
    assert list_res.status_code == 200
    listed_item = list_res.json()["references"][0]
    assert listed_item["url"] == created["url"]
    assert listed_item["thumbnail_url"] == created["thumbnail_url"]

    # Thumbnail ucu 200, Cache-Control ve <= 360px küçültülmüş görsel döndürmeli
    thumb_res = client.get(created["thumbnail_url"])
    assert thumb_res.status_code == 200
    assert thumb_res.headers.get("cache-control") == "public, max-age=86400"
    assert thumb_res.headers["content-type"] in ("image/webp", "image/jpeg")

    with Image.open(BytesIO(thumb_res.content)) as thumb_img:
        assert thumb_img.width <= 360
        assert thumb_img.width == 360
        assert thumb_img.height == 450

    # Disk önbellek dosyasının tmp_path/data/tmp/style_ref_thumbs altında oluştuğunu doğrula
    thumbs_dir = tmp_path / "data" / "tmp" / "style_ref_thumbs"
    cached_files = list(thumbs_dir.glob(f"{ref_id}_w360_*"))
    assert len(cached_files) == 1

    # İkinci istek aynı önbellekten hızlıca 200 dönmeli
    thumb_res_2 = client.get(created["thumbnail_url"])
    assert thumb_res_2.status_code == 200
    assert thumb_res_2.content == thumb_res.content

    # Geçersiz / path-traversal ref_id istekleri reddedilmeli (400/403/404)
    trav_res = client.get("/api/v1/agency/style-references/..%2Fsecret/file?thumb=1")
    assert trav_res.status_code in (400, 403, 404)

    bad_id_res = client.get("/api/v1/agency/style-references/bad!id/file?thumb=1")
    assert bad_id_res.status_code in (400, 403, 404)

    missing_res = client.get("/api/v1/agency/style-references/ref_000000000000/file?thumb=1")
    assert missing_res.status_code == 404


def test_a04_brand_palette_lock_ignores_branch_tailwind_defaults(tmp_path: Path) -> None:
    """A-04: lock_brand_palette=True iken şube #1E3A8A/#F59E0B renkleri brand_dna.json paletini ezemez."""
    locked = google_ai_service.resolve_brand_palette_colors(
        ["#1E3A8A", "#F59E0B"],
        lock_brand_palette=True,
    )
    assert locked["royal_blue"] == "#001CA8"
    assert locked["secondary"] == "#FFDE00"
    assert locked["accent_red"] == "#E30613"
    assert "#1E3A8A" not in locked.values()
    assert "#F59E0B" not in locked.values()

    unlocked = google_ai_service.resolve_brand_palette_colors(
        ["#1E3A8A", "#F59E0B"],
        lock_brand_palette=False,
    )
    assert unlocked["primary"] == "#1E3A8A"
    assert unlocked["secondary"] == "#F59E0B"

    dark_img = tmp_path / "dark_poster.jpg"
    Image.new("RGB", (400, 500), (0, 28, 168)).save(dark_img, format="JPEG")
    spec = vision_layout_service.analyze_image_locally(
        dark_img,
        headline="HEDEFİN NET",
        lock_brand_palette=True,
        primary_color="#1E3A8A",
        secondary_color="#F59E0B",
    )
    assert spec["palette"]["accent_color"] == "#FFDE00"
    assert spec["scrim"]["color"] == "#001CA8"


def test_a09_mode_b_prompt_bans_in_scene_gibberish_and_uses_central_default_model(
    tmp_path: Path,
) -> None:
    """A-09: Mod B promptu sahne içi gibberish yazıyı yasaklamalı ve merkezi DEFAULT_GEMINI_TEXT_MODEL kullanmalı."""
    from app.config import DEFAULT_GEMINI_TEXT_MODEL

    det_prompt = google_ai_service.build_agency_poster_prompt(
        agency_mode="ai_full_art",
        art_preset="royal_blue_doodle",
        user_idea_tr="Defter tutan odaklanmış öğrenci",
        headline_tr="STRATEJİNİ KUR",
        subtext_tr="Doğru planla hedefe ulaş.",
    )
    assert "notebooks" in det_prompt.lower()
    assert "gibberish" in det_prompt.lower()

    captured_models: list[str] = []
    captured_instructions: list[str] = []

    class _FakeModels:
        def generate_content(self, **kwargs: Any) -> Any:
            captured_models.append(str(kwargs.get("model") or ""))
            contents = kwargs.get("contents")
            captured_instructions.append(str(contents))
            return SimpleNamespace(text="Clean electric blue studio poster prompt.")

    fake_client = SimpleNamespace(models=_FakeModels())
    expanded = google_ai_service.expand_agency_art_prompt(
        brief_tr="Elinde açık defter tutan öğrenci",
        headline_tr="STRATEJİNİ KUR",
        subtext_tr="Doğru planla hedefe ulaş.",
        agency_mode="ai_full_art",
        settings=Settings(
            _env_file=None,
            llm_provider="gemini",
            gemini_api_key="dummy",
            gemini_text_model="",
        ),
        client=fake_client,
    )
    assert captured_models == [DEFAULT_GEMINI_TEXT_MODEL]
    assert "gemini-3.5-flash" not in captured_models
    assert "gibberish" in captured_instructions[0].lower()
    assert "gibberish" in expanded.lower()

    vision_models: list[str] = []
    sample_img = tmp_path / "sample.jpg"
    Image.new("RGB", (400, 500), (0, 28, 168)).save(sample_img, format="JPEG")
    fake_vision_json = json.dumps(
        {
            "text_box": {"x_pct": 10, "y_pct": 10, "width_pct": 70, "align": "left"},
            "palette": {
                "text_color": "#FFFFFF",
                "accent_color": "#FFDE00",
                "badge_bg": "#E30613",
                "badge_text": "#FFFFFF",
                "footer_tone": "light",
            },
            "scrim": {"direction": "none", "opacity": 0.0, "color": "#001CA8"},
            "subject_avoid_boxes": [],
            "confidence": 0.9,
            "reasoning_tr": "Temiz üst boşluk.",
        },
        ensure_ascii=False,
    )

    class _FakeVisionModels:
        def generate_content(self, **kwargs: Any) -> Any:
            vision_models.append(str(kwargs.get("model") or ""))
            return SimpleNamespace(text=fake_vision_json)

    vision_layout_service.analyze_image_for_layout(
        sample_img,
        headline="STRATEJİNİ KUR",
        settings=Settings(
            _env_file=None,
            llm_provider="gemini",
            gemini_api_key="dummy",
            gemini_text_model="",
        ),
        client=SimpleNamespace(models=_FakeVisionModels()),
    )
    assert vision_models == [DEFAULT_GEMINI_TEXT_MODEL]
