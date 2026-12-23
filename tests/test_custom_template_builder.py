"""Uygulama İçi Şablon Oluşturucu (Custom Template Builder) kapsamlı $0 mock test paketi (T026–T029)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import TEMPLATES_DIR, Settings
from app.db.database import get_connection, init_db, migrate_concept_templates
from app.db.models import JobStatus, MediaType, slugify_custom_code
from app.services import custom_template_service, style_reference_service
from app.services.branch_service import BranchCreateInput, create_branch
from app.services.publisher import LocalPanelPublisher
from app.services.render_worker import MockRenderer, RenderWorker
from app.services.template_registry import get_template, list_templates, sync_templates
from app.web_app import create_app


def _make_png_bytes(
    color: tuple[int, int, int] = (0, 28, 168),
    size: tuple[int, int] = (120, 150),
) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpg_bytes(
    color: tuple[int, int, int] = (227, 6, 19),
    size: tuple[int, int] = (120, 150),
) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


def _build_custom_builder_env(
    tmp_path: Path,
    *,
    copy_all_builtins: bool = True,
    start_worker: bool = False,
) -> dict[str, Any]:
    root = tmp_path / "studio boşluk"
    db_path = root / "data" / "studio.db"
    exports_dir = root / "exports"
    templates_dir = root / "templates"
    logos_dir = root / "data" / "assets" / "logos"
    backgrounds_dir = root / "data" / "assets" / "backgrounds"
    previews_dir = root / "data" / "assets" / "previews"
    style_refs_dir = root / "data" / "assets" / "style_references"
    custom_previews_dir = root / "data" / "tmp" / "custom_template_previews"
    campaign_assets_dir = root / "data" / "campaign_assets"
    archive_dir = root / "data" / "assets" / "agency_archive"
    backups_dir = root / "_backups"

    for d in (
        db_path.parent,
        exports_dir,
        templates_dir,
        logos_dir,
        backgrounds_dir,
        previews_dir,
        style_refs_dir,
        custom_previews_dir,
        campaign_assets_dir,
        archive_dir,
        backups_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)

    # Korumalı örnek dosyalar (dokunulmazlık testi için)
    env_file = root / ".env"
    env_file.write_text("STUDIO_LLM_PROVIDER=mock\n", encoding="utf-8")
    backup_file = backups_dir / "snapshot.bak"
    backup_file.write_bytes(b"protected-backup")
    archive_file = archive_dir / "agency_ref.png"
    archive_file.write_bytes(_make_png_bytes((0, 28, 168)))

    if copy_all_builtins and TEMPLATES_DIR.is_dir():
        for item in TEMPLATES_DIR.iterdir():
            if item.is_dir() and (item / "template.json").is_file():
                shutil.copytree(item, templates_dir / item.name, dirs_exist_ok=True)
            elif item.is_file():
                shutil.copy2(item, templates_dir / item.name)

    mock_renderer = MockRenderer()
    publisher = LocalPanelPublisher(exports_dir=exports_dir)
    worker = RenderWorker(
        db_path=db_path,
        renderer=mock_renderer,
        exports_dir=exports_dir,
        publisher=publisher,
        base_dir=root,
        campaign_assets_dir=campaign_assets_dir,
        backgrounds_dir=backgrounds_dir,
        style_references_dir=style_refs_dir,
        templates_dir=templates_dir,
    )
    settings = Settings(
        db_path=db_path,
        exports_dir=exports_dir,
        templates_dir=templates_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        backgrounds_dir=backgrounds_dir,
        previews_dir=previews_dir,
        style_references_dir=style_refs_dir,
        custom_template_previews_dir=custom_previews_dir,
        llm_provider="mock",
    )
    app = create_app(
        db_path=db_path,
        exports_dir=exports_dir,
        templates_dir=templates_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        backgrounds_dir=backgrounds_dir,
        previews_dir=previews_dir,
        style_references_dir=style_refs_dir,
        custom_template_previews_dir=custom_previews_dir,
        base_dir=root,
        render_worker=worker,
        publisher=publisher,
        settings=settings,
        start_worker=start_worker,
    )
    return {
        "app": app,
        "root": root,
        "db_path": db_path,
        "exports_dir": exports_dir,
        "templates_dir": templates_dir,
        "logos_dir": logos_dir,
        "backgrounds_dir": backgrounds_dir,
        "previews_dir": previews_dir,
        "style_refs_dir": style_refs_dir,
        "custom_previews_dir": custom_previews_dir,
        "campaign_assets_dir": campaign_assets_dir,
        "env_file": env_file,
        "backup_file": backup_file,
        "archive_file": archive_file,
        "worker": worker,
        "mock_renderer": mock_renderer,
        "settings": settings,
    }


def _seed_branches(
    conn: sqlite3.Connection,
    logos_dir: Path,
    count: int = 2,
) -> list[int]:
    specs = [
        ("kadikoy-sube", "kadikoy_final", "Kadıköy Final VIP", "İstanbul", "Kadıköy"),
        ("besiktas-sube", "besiktas_final", "Beşiktaş Final VIP", "İstanbul", "Beşiktaş"),
        ("cankaya-sube", "cankaya_final", "Çankaya Final VIP", "Ankara", "Çankaya"),
    ]
    ids: list[int] = []
    for slug, handle, display_name, city, district in specs[:count]:
        light_logo = logos_dir / f"{slug}_light.png"
        dark_logo = logos_dir / f"{slug}_dark.png"
        light_logo.write_bytes(_make_png_bytes((255, 255, 255), (48, 48)))
        dark_logo.write_bytes(_make_png_bytes((0, 28, 168), (48, 48)))
        branch = create_branch(
            conn,
            BranchCreateInput(
                slug=slug,
                handle=handle,
                display_name=display_name,
                city=city,
                district=district,
                phone_primary="0216 555 00 11",
                application_url="https://finalvip.example.com",
                brand_tagline="final eğitim kurumları",
                logo_path=str(light_logo),
                logo_dark_path=str(dark_logo),
                primary_color="#001CA8",
                secondary_color="#FFDE00",
                tone_notes="Enerjik ve güven veren akademik üslup",
            ),
        )
        ids.append(branch.id)
    return ids


def _seed_style_reference(
    style_refs_dir: Path,
    *,
    filename: str = "ref_test_01.jpg",
    label: str = "Elektrik Mavi Örnek",
) -> str:
    saved = style_reference_service.save_style_reference(
        original_filename=filename,
        raw_bytes=_make_jpg_bytes((0, 28, 168), (240, 300)),
        label=label,
        category="royal_blue_doodle",
        style_refs_dir=style_refs_dir,
    )
    return str(saved["id"])


def _create_custom_template_via_api(
    client: TestClient,
    *,
    name: str,
    fmt: str = "POST",
    engine_preference: str = "auto",
    brief_tr: str = "Elektrik mavi zemin üzerinde kırmızı başlık şeritli haftalık deneme programı kartı.",
    activate_immediately: bool = True,
    with_preview: bool = True,
    style_reference_ids: list[str] | None = None,
    extra_recipe_patch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    draft_res = client.post(
        "/api/v1/templates/design-draft",
        json={
            "name": name,
            "format": fmt,
            "engine_preference": engine_preference,
            "brief_tr": brief_tr,
            "lock_brand_palette": True,
            "footer_style": "centered_emblem",
            "style_reference_ids": style_reference_ids or [],
        },
    )
    assert draft_res.status_code == 200, draft_res.text
    recipe = draft_res.json()["recipe"]
    if extra_recipe_patch:
        recipe.update(extra_recipe_patch)

    preview_filename: str | None = None
    if with_preview:
        prev_res = client.post(
            "/api/v1/templates/preview-draft",
            json={
                "name": name,
                "brief_tr": brief_tr,
                "recipe": recipe,
            },
        )
        assert prev_res.status_code == 200, prev_res.text
        preview_filename = prev_res.json()["preview_filename"]

    create_res = client.post(
        "/api/v1/templates/custom",
        json={
            "name": name,
            "brief_tr": brief_tr,
            "recipe": recipe,
            "preview_filename": preview_filename,
            "activate_immediately": activate_immediately,
        },
    )
    assert create_res.status_code == 201, create_res.text
    return create_res.json()["template"]


# ---------------------------------------------------------------------------
# T026 [US1]: Migrasyon, slug, tasarım mimarı, Gemini/mock, Q2→B, 422/403
# ---------------------------------------------------------------------------


def test_t026_concept_template_migrations_idempotent_and_slug_uniqueness(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "legacy.db"
    conn = get_connection(db_file)
    try:
        # Eski şema simülasyonu (5 yeni sütun yok)
        conn.executescript(
            """
            CREATE TABLE concept_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                version TEXT NOT NULL,
                media_type TEXT NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                duration_seconds REAL,
                fps INTEGER,
                manifest_json TEXT NOT NULL,
                manifest_path TEXT,
                is_active INTEGER NOT NULL DEFAULT 0,
                overflow_validated INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO concept_templates (
                code, name, version, media_type, width, height, manifest_json,
                is_active, overflow_validated, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
            """,
            ("legacy_post", "Eski Yerleşik", "1.0.0", "POST", 1080, 1350, "{}", now, now),
        )
        conn.commit()

        # İki kez çalıştırma idempotent olmalı
        migrate_concept_templates(conn)
        migrate_concept_templates(conn)
        init_db(conn)

        cols = {
            str(r["name"])
            for r in conn.execute("PRAGMA table_info(concept_templates)").fetchall()
        }
        assert {
            "origin",
            "recipe_json",
            "render_engine",
            "brief_tr",
            "preview_image_path",
        }.issubset(cols)
        row = conn.execute(
            "SELECT origin FROM concept_templates WHERE code = 'legacy_post'"
        ).fetchone()
        assert row["origin"] == "builtin"
    finally:
        conn.close()

    # Türkçe slug benzersizliği
    c1 = slugify_custom_code("Haftalık Deneme Sonuçları — Özel Şube!")
    assert c1 == "custom_haftalik_deneme_sonuclari_ozel_sube"
    c2 = slugify_custom_code("Haftalık Deneme Sonuçları — Özel Şube!", existing_codes=[c1])
    c3 = slugify_custom_code(
        "Haftalık Deneme Sonuçları — Özel Şube!", existing_codes=[c1, c2]
    )
    assert c2 == f"{c1}_2"
    assert c3 == f"{c1}_3"
    assert slugify_custom_code("!!!") == "custom_sablon"


def test_t026_design_draft_keyword_engines_and_revision_note(tmp_path: Path) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=False)
    with TestClient(env["app"]) as client:
        # 1. Liste / program / takvim -> structured_card
        res_card = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Haftalık Deneme Programı",
                "format": "POST",
                "engine_preference": "auto",
                "brief_tr": "Kırmızı başlık şeritli 3 maddelik haftalık deneme takvimi kartı olsun.",
            },
        )
        assert res_card.status_code == 200
        d_card = res_card.json()
        assert d_card["provider"] == "mock"
        assert d_card["fallback_used"] is False
        assert d_card["render_engine"] == "AgencyPosterPost"
        assert d_card["recipe"]["engine_mode"] == "structured_card"
        assert d_card["recipe"]["headline_highlight"] == "red_strip"

        # 2. Tam sanat / illüstrasyon -> ai_full_art
        res_art = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "24 Kasım İllüstrasyon",
                "format": "POST",
                "engine_preference": "auto",
                "brief_tr": "Öğretmenler günü için tam sanat illüstrasyon dergi kapağı afişi.",
            },
        )
        assert res_art.status_code == 200
        assert res_art.json()["recipe"]["engine_mode"] == "ai_full_art"

        # 3. Nötr Post -> vision_layout
        res_vis = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Kayıt Duyurusu",
                "format": "POST",
                "engine_preference": "auto",
                "brief_tr": "Modern eğitim duyurusu ve kısa mesaj alanı.",
            },
        )
        assert res_vis.status_code == 200
        assert res_vis.json()["recipe"]["engine_mode"] == "vision_layout"

        # 4. REELS -> video_overlay + BrandedReelVideo
        res_reels = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Motivasyon Reels",
                "format": "REELS",
                "engine_preference": "auto",
                "brief_tr": "Sarı tema ağırlıklı dikey video giydirmesi olsun.",
            },
        )
        assert res_reels.status_code == 200
        d_reels = res_reels.json()
        assert d_reels["render_engine"] == "BrandedReelVideo"
        assert d_reels["recipe"]["engine_mode"] == "video_overlay"
        assert d_reels["recipe"]["overlay_defaults"]["theme_variant"] == "yellow"

        # 5. Tek cümlelik revize notu (sarı şerit + tarih alanı ekle)
        rev_res = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Haftalık Deneme Programı",
                "format": "POST",
                "engine_preference": "auto",
                "brief_tr": "Haftalık deneme takvimi kartı.",
                "current_recipe": d_card["recipe"],
                "revision_note": "Başlık vurgusunu sarı şerit yap ve tarih alanı ekle",
            },
        )
        assert rev_res.status_code == 200
        revised_recipe = rev_res.json()["recipe"]
        assert revised_recipe["headline_highlight"] == "yellow_strip"
        assert any(f["name"] == "event_date" and f["type"] == "date" for f in revised_recipe["fields"])


def test_t026_gemini_multimodal_schema_sanitization_and_malformed_fallback(
    tmp_path: Path,
) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=False)
    ref_id = _seed_style_reference(env["style_refs_dir"])
    gemini_settings = env["settings"].model_copy(
        update={"llm_provider": "gemini", "gemini_api_key": "fake-key-for-unit-test"}
    )

    valid_gemini_recipe = {
        "schema_version": 1,
        "format": "POST",
        "engine_mode": "vision_layout",
        "engine_rationale_tr": "Gemini çok modlu analiz ile serbest tuval önerdi.",
        "headline_highlight": "red_strip",
        "footer_style": "centered_emblem",
        "lock_brand_palette": True,
        "style_reference_ids": [ref_id],
        "art_preset": "royal_blue_doodle",
        "art_direction_tr": "Elektrik mavi dinamik tasarım.",
        "art_direction_en": "Electric blue dynamic poster.",
        "fields": [
            {
                "name": "campaign_topic",
                "label": "Kampanya Konusu",
                "type": "text",
                "required": True,
                "max_chars": 70,
                "placeholder": "Örn: YKS Hazırlık",
            }
        ],
        "sample_values": json.dumps({"campaign_topic": "YKS 2027 Hazırlık"}, ensure_ascii=False),
        "overlay_defaults": {
            "overlay_style": "top_title_and_bottom",
            "include_outro": True,
            "keep_original_audio": True,
            "auto_hide_top_title": True,
            "theme_variant": "navy",
        },
    }

    captured_calls: list[dict[str, Any]] = []

    class _SuccessClient:
        class _Models:
            @staticmethod
            def generate_content(**kwargs: Any) -> Any:
                captured_calls.append(kwargs)
                return SimpleNamespace(text=json.dumps(valid_gemini_recipe, ensure_ascii=False))

        models = _Models()

    res_ok = custom_template_service.design_template_draft(
        name="Gemini Çok Modlu Kart",
        format="POST",
        engine_preference="auto",
        brief_tr="Stil referansına uyumlu elektrik mavi afiş olsun.",
        style_reference_ids=[ref_id],
        settings=gemini_settings,
        client=_SuccessClient(),
        style_references_dir=env["style_refs_dir"],
        templates_dir=env["templates_dir"],
    )
    assert res_ok["provider"] == "gemini"
    assert res_ok["fallback_used"] is False
    assert len(captured_calls) == 1
    call_cfg = captured_calls[0]["config"]
    schema_str = json.dumps(call_cfg.response_schema)
    assert "$defs" not in schema_str
    assert "additionalProperties" not in schema_str
    # Part.from_bytes ile görsel parçası gönderildiğini doğrula
    contents = captured_calls[0]["contents"]
    assert isinstance(contents, list)
    assert len(contents) >= 2
    assert getattr(contents[0], "inline_data", None) is not None

    # Bozuk JSON durumunda güvenli deterministik fallback
    class _MalformedClient:
        class _Models:
            @staticmethod
            def generate_content(**kwargs: Any) -> Any:
                return SimpleNamespace(text="{bozuk-json!!!")

        models = _Models()

    res_fb = custom_template_service.design_template_draft(
        name="Gemini Bozuk JSON Testi",
        format="POST",
        engine_preference="auto",
        brief_tr="Madde listeli program kartı olsun.",
        settings=gemini_settings,
        client=_MalformedClient(),
        style_references_dir=env["style_refs_dir"],
        templates_dir=env["templates_dir"],
    )
    assert res_fb["provider"] == "gemini"
    assert res_fb["fallback_used"] is True
    assert res_fb["fallback_reason"]
    assert res_fb["recipe"]["engine_mode"] == "structured_card"


def test_t026_q2_b_proof_routing_live_ai_vs_local_deterministic(tmp_path: Path) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=False)
    ai_drafts_dir = env["root"] / "data" / "tmp" / "ai_drafts"
    ai_drafts_dir.mkdir(parents=True, exist_ok=True)
    live_draft_file = ai_drafts_dir / "draft_live_001.png"
    live_draft_file.write_bytes(_make_png_bytes((0, 28, 168), (540, 675)))

    gemini_settings = env["settings"].model_copy(
        update={"llm_provider": "gemini", "gemini_api_key": "fake-key"}
    )

    # 1. Gemini modda ai_full_art ve vision_layout -> canlı AI görsel üretimini çağırır (1080x1350 composite)
    for mode in ("ai_full_art", "vision_layout"):
        recipe = custom_template_service.design_template_draft(
            name=f"Canlı {mode}",
            format="POST",
            engine_preference=mode,
            brief_tr="Modern elektrik mavi afiş tasarımı.",
            settings=env["settings"],
        )["recipe"]

        with patch(
            "app.services.custom_template_service.google_ai_service.generate_background_candidates",
            return_value=[{"draft_id": "draft_live_001", "preview_url": "/x", "prompt_used": "p"}],
        ) as mock_gen:
            proof = custom_template_service.generate_recipe_proof_preview(
                name=f"Canlı {mode}",
                brief_tr="Modern elektrik mavi afiş tasarımı.",
                recipe=recipe,
                settings=gemini_settings,
                custom_previews_dir=env["custom_previews_dir"],
                ai_drafts_dir=ai_drafts_dir,
                style_references_dir=env["style_refs_dir"],
                templates_dir=env["templates_dir"],
                base_dir=env["root"],
            )
            assert mock_gen.call_count == 1
            assert proof["proof_source"] == "live_gemini"
            assert proof["fallback_used"] is False
            assert (proof["width"], proof["height"]) == (1080, 1350)
            out_file = custom_template_service.resolve_custom_preview_path(
                proof["preview_filename"],
                custom_previews_dir=env["custom_previews_dir"],
            )
            with Image.open(out_file) as im:
                assert im.size == (1080, 1350)

    # Canlı AI servisi hata verirse yerel fallback
    vis_recipe = custom_template_service.design_template_draft(
        name="Hata Fallback",
        format="POST",
        engine_preference="vision_layout",
        brief_tr="Kırmızı şeritli afiş tasarımı.",
        settings=env["settings"],
    )["recipe"]
    with patch(
        "app.services.custom_template_service.google_ai_service.generate_background_candidates",
        side_effect=RuntimeError("API quota exhausted"),
    ):
        fb_proof = custom_template_service.generate_recipe_proof_preview(
            name="Hata Fallback",
            brief_tr="Kırmızı şeritli afiş tasarımı.",
            recipe=vis_recipe,
            settings=gemini_settings,
            custom_previews_dir=env["custom_previews_dir"],
            ai_drafts_dir=ai_drafts_dir,
            templates_dir=env["templates_dir"],
            base_dir=env["root"],
        )
        assert fb_proof["proof_source"] == "local_fallback"
        assert fb_proof["fallback_used"] is True
        assert "API quota" in (fb_proof["fallback_reason"] or "")

    # 2. Gemini modda structured_card ve video_overlay -> canlı AI çağrısı YAPILMAZ, yerel deterministik üretir
    for fmt, mode, exp_size in (
        ("POST", "structured_card", (1080, 1350)),
        ("REELS", "video_overlay", (1080, 1920)),
    ):
        local_recipe = custom_template_service.design_template_draft(
            name=f"Yerel {mode}",
            format=fmt,
            engine_preference=mode,
            brief_tr="Düzenli program kartı veya reels giydirmesi.",
            settings=env["settings"],
        )["recipe"]
        with patch(
            "app.services.custom_template_service.google_ai_service.generate_background_candidates"
        ) as mock_gen_unused:
            local_proof = custom_template_service.generate_recipe_proof_preview(
                name=f"Yerel {mode}",
                brief_tr="Düzenli program kartı veya reels giydirmesi.",
                recipe=local_recipe,
                settings=gemini_settings,
                custom_previews_dir=env["custom_previews_dir"],
                ai_drafts_dir=ai_drafts_dir,
                templates_dir=env["templates_dir"],
                base_dir=env["root"],
            )
            mock_gen_unused.assert_not_called()
            assert local_proof["proof_source"] == "local_deterministic"
            assert (local_proof["width"], local_proof["height"]) == exp_size

    # 3. Mock modda vision_layout dahil tüm modlar $0 local_mock üretir
    with patch(
        "app.services.custom_template_service.google_ai_service.generate_background_candidates"
    ) as mock_gen_mock_mode:
        mock_proof = custom_template_service.generate_recipe_proof_preview(
            name="Mock Modu",
            brief_tr="Elektrik mavi afiş tasarımı.",
            recipe=vis_recipe,
            settings=env["settings"],
            custom_previews_dir=env["custom_previews_dir"],
            templates_dir=env["templates_dir"],
            base_dir=env["root"],
        )
        mock_gen_mock_mode.assert_not_called()
        assert mock_proof["proof_source"] == "local_mock"
        assert (mock_proof["width"], mock_proof["height"]) == (1080, 1350)


def test_t026_validation_guards_and_preview_path_traversal_403(tmp_path: Path) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=False)
    with TestClient(env["app"]) as client:
        # >3 stil referansı -> 422
        r_refs = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Ref Limit",
                "format": "POST",
                "engine_preference": "auto",
                "brief_tr": "Dört stil referansı gönderildiğinde reddedilmeli.",
                "style_reference_ids": ["ref_1111", "ref_2222", "ref_3333", "ref_4444"],
            },
        )
        assert r_refs.status_code == 422

        # Kısa brief -> 422
        r_short = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Kısa Brief",
                "format": "POST",
                "engine_preference": "auto",
                "brief_tr": "kısa",
            },
        )
        assert r_short.status_code == 422

        # Format / motor uyuşmazlığı -> 422
        r_mismatch = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Uyumsuz",
                "format": "REELS",
                "engine_preference": "structured_card",
                "brief_tr": "Reels için structured_card seçilemez.",
            },
        )
        assert r_mismatch.status_code == 422

        # Geçerli taslak al ve yasaklı marka alanı dene -> 422
        base_recipe = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Guard Test",
                "format": "POST",
                "engine_preference": "auto",
                "brief_tr": "Geçerli bir tasarım tarifi metni.",
            },
        ).json()["recipe"]

        bad_brand_recipe = json.loads(json.dumps(base_recipe))
        bad_brand_recipe["fields"] = [
            {"name": "display_name", "label": "Şube Adı", "type": "text", "required": True}
        ]
        r_brand = client.post(
            "/api/v1/templates/custom",
            json={
                "name": "Yasaklı Marka Alanı",
                "brief_tr": "Geçerli tasarım tarifi metni.",
                "recipe": bad_brand_recipe,
                "activate_immediately": True,
            },
        )
        assert r_brand.status_code == 422

        bad_empty_fields = json.loads(json.dumps(base_recipe))
        bad_empty_fields["fields"] = []
        r_empty = client.post(
            "/api/v1/templates/preview-draft",
            json={
                "name": "Boş Alan",
                "brief_tr": "Geçerli tasarım tarifi metni.",
                "recipe": bad_empty_fields,
            },
        )
        assert r_empty.status_code == 422

        bad_dup_fields = json.loads(json.dumps(base_recipe))
        bad_dup_fields["fields"] = [
            {"name": "topic", "label": "Konu 1", "type": "text", "required": True},
            {"name": "topic", "label": "Konu 2", "type": "text", "required": False},
        ]
        r_dup = client.post(
            "/api/v1/templates/custom",
            json={
                "name": "Yinelenen Alan",
                "brief_tr": "Geçerli tasarım tarifi metni.",
                "recipe": bad_dup_fields,
                "activate_immediately": True,
            },
        )
        assert r_dup.status_code == 422

        # preview-draft üzerinden revision_note ile tek adımda reçete + prova güncelleme
        prev_rev = client.post(
            "/api/v1/templates/preview-draft",
            json={
                "name": "Prova Revize Test",
                "brief_tr": "Geçerli tasarım tarifi metni.",
                "recipe": base_recipe,
                "revision_note": "Başlık vurgusunu kırmızı şerit yap",
            },
        )
        assert prev_rev.status_code == 200
        assert prev_rev.json()["recipe"]["headline_highlight"] == "red_strip"
        assert prev_rev.json()["proof_source"] == "local_mock"

        # Path-traversal koruması -> 403 (URL-encoded + doğrudan servis kontrolü)
        for malicious in (
            "..%2F..%2F.env",
            "..%5C..%5C.env",
            "..\\..\\.env",
            "sub/file.jpg",
            "evil.exe",
        ):
            r_trav = client.get(f"/api/v1/templates/custom-previews/{malicious}")
            assert r_trav.status_code == 403, (malicious, r_trav.status_code)

        with pytest.raises(custom_template_service.CustomTemplatePreviewForbiddenError):
            custom_template_service.resolve_custom_preview_path(
                "../../.env",
                custom_previews_dir=env["custom_previews_dir"],
            )

        # Geçerli isim ama mevcut olmayan dosya -> 404
        assert client.get("/api/v1/templates/custom-previews/prev_missing999.jpg").status_code == 404

        # Gerçek prova üret ve GET ile sunulduğunu doğrula
        prev = client.post(
            "/api/v1/templates/preview-draft",
            json={"name": "Prova Test", "brief_tr": "Geçerli tarif.", "recipe": base_recipe},
        )
        assert prev.status_code == 200
        prev_url = prev.json()["preview_url"]
        fetched = client.get(prev_url)
        assert fetched.status_code == 200
        assert fetched.headers["content-type"].startswith("image/")
        assert len(fetched.content) > 1000


# ---------------------------------------------------------------------------
# T027 [US2]: 6 yerleşik şablon silinmişken tam bağımsızlık & Q1→A kampanya üretimi
# ---------------------------------------------------------------------------


def test_t027_builtin_independence_sync_lock_and_multibranch_custom_campaigns(
    tmp_path: Path,
) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=True, start_worker=True)
    ref_id = _seed_style_reference(env["style_refs_dir"])

    with TestClient(env["app"]) as client:
        # Tüm 6 yerleşik şablonun yüklendiğini doğrula
        initial_tpls = client.get("/api/v1/templates?include_deleted=true").json()["templates"]
        builtin_codes = [t["code"] for t in initial_tpls if t["origin"] == "builtin"]
        assert len(builtin_codes) == 6

        # 6 yerleşik şablonun tamamını soft-delete et
        for bcode in builtin_codes:
            del_res = client.delete(f"/api/v1/templates/{bcode}")
            assert del_res.status_code == 200, del_res.text

        live_after_del = client.get("/api/v1/templates").json()["templates"]
        assert live_after_del == []

        # 2 aktif şube ekle
        conn = get_connection(env["db_path"])
        try:
            branch_ids = _seed_branches(conn, env["logos_dir"], count=2)
        finally:
            conn.close()

        # Özel POST (structured_card + red_strip) ve özel REELS ve Onay Bekleyen şablon oluştur
        custom_post = _create_custom_template_via_api(
            client,
            name="Haftalık Deneme Kartı",
            fmt="POST",
            engine_preference="structured_card",
            brief_tr="Kırmızı başlık şeritli 3 maddelik haftalık deneme programı kartı olsun.",
            activate_immediately=True,
            style_reference_ids=[ref_id],
        )
        custom_reels = _create_custom_template_via_api(
            client,
            name="Dikey Duyuru Reels",
            fmt="REELS",
            engine_preference="video_overlay",
            brief_tr="Sarı temalı dikey video giydirmesi olsun.",
            activate_immediately=True,
        )
        custom_pending = _create_custom_template_via_api(
            client,
            name="Bekleyen Özel Şablon",
            fmt="POST",
            engine_preference="vision_layout",
            brief_tr="Onay bekleyen şablon seçilememeli.",
            activate_immediately=False,
        )
        assert custom_post["origin"] == "custom"
        assert custom_post["render_engine"] == "AgencyPosterPost"
        assert custom_post["is_selectable"] is True
        assert custom_reels["origin"] == "custom"
        assert custom_reels["render_engine"] == "BrandedReelVideo"
        assert custom_reels["is_selectable"] is True
        assert custom_pending["is_selectable"] is False

        # Yeniden başlatma simülasyonu: sync_templates() çalıştır
        conn = get_connection(env["db_path"])
        try:
            sync_res = sync_templates(conn, env["templates_dir"])
            all_after_sync = list_templates(conn, active_only=False, include_deleted=True)
        finally:
            conn.close()

        assert sync_res.errors == []
        by_code = {t.code: t for t in all_after_sync}
        # 6 yerleşik hala is_deleted=True ve is_active=False
        for bcode in builtin_codes:
            assert by_code[bcode].is_deleted is True
            assert by_code[bcode].is_active is False
        # Özel şablonlar korunur (asla pasife çekilmez)
        assert by_code[custom_post["code"]].is_deleted is False
        assert by_code[custom_post["code"]].is_active is True
        assert by_code[custom_reels["code"]].is_deleted is False
        assert by_code[custom_reels["code"]].is_active is True
        assert by_code[custom_pending["code"]].is_deleted is False

        # Onay bekleyen özel şablonla kampanya açmaya çalışmak 422 dönmeli
        pending_batch = client.post(
            "/api/v1/batches",
            data={
                "concept_code": custom_pending["code"],
                "target_date": "2026-12-25",
                "branch_ids": [str(bid) for bid in branch_ids],
                "shared__campaign_topic": "Test",
            },
        )
        assert pending_batch.status_code == 422

        # Onaylandıktan sonra seçilebilir olmalı
        approve_res = client.post(f"/api/v1/templates/{custom_pending['code']}/approve")
        assert approve_res.status_code == 200
        assert approve_res.json()["template"]["is_selectable"] is True

        # Özel POST ile çok şubeli kampanya oluştur (Q1→A ortak dinamik alanlar + şube çeşitlendirme)
        list_items_text = "Cumartesi 10:00 — TYT Genel Deneme\nPazar 10:00 — AYT Alan Denemesi\nSalı 16:30 — Birebir Analiz"
        post_batch_res = client.post(
            "/api/v1/batches",
            data={
                "concept_code": custom_post["code"],
                "target_date": "2026-12-26",
                "branch_mode": "branch_varied",
                "branch_ids": [str(bid) for bid in branch_ids],
                "shared__campaign_title": "Kış Kampı Deneme Maratonu",
                "shared__program_items": list_items_text,
                "shared__bullet_list": list_items_text,
                "shared__engine_mode": "structured_card",
                "shared__agency_mode": "vision_layout",
                "shared__headline_highlight": "red_strip",
                "shared__footer_style": "centered_emblem",
                "shared__lock_brand_palette": "true",
                "shared__art_preset": "royal_blue_doodle",
                "shared__style_reference_ids": ref_id,
            },
        )
        assert post_batch_res.status_code == 201, post_batch_res.text
        post_batch = post_batch_res.json()
        post_batch_id = post_batch["batch_id"]
        assert len(post_batch["jobs"]) == 2
        # Q1->A: ortak dinamik alanlar shared_params içinde korunur
        assert post_batch["batch"]["shared_params"]["campaign_title"] == "Kış Kampı Deneme Maratonu"
        assert post_batch["batch"]["shared_params"]["bullet_list"] == [
            "Cumartesi 10:00 — TYT Genel Deneme",
            "Pazar 10:00 — AYT Alan Denemesi",
            "Salı 16:30 — Birebir Analiz",
        ]
        # Şubeler arasında başlık ve caption çeşitlendirilir
        headlines = {j["text_fields"]["headline"] for j in post_batch["jobs"]}
        captions = {j["caption"] for j in post_batch["jobs"]}
        assert len(headlines) == 2
        assert len(captions) == 2

        # Enqueue & MockRenderer ile render et
        enq_post = client.post(f"/api/v1/batches/{post_batch_id}/enqueue", json={"job_ids": []})
        assert enq_post.status_code == 200
        assert env["worker"].wait_idle(timeout=5.0)

        rendered_post_detail = client.get(f"/api/v1/batches/{post_batch_id}").json()
        assert all(j["status"] == "RENDER_EDILDI" for j in rendered_post_detail["jobs"])

        # MockRenderer çağrılarında reçete ayarlarının AgencyPosterPost'a geçtiğini doğrula
        post_calls = [
            c for c in env["mock_renderer"].calls if c["composition_id"] == "AgencyPosterPost"
        ]
        assert len(post_calls) == 2
        for call in post_calls:
            assert call["props"]["shared_params"]["engine_mode"] == "structured_card"
            assert call["props"]["shared_params"]["headline_highlight"] == "red_strip"
            assert call["props"]["shared_params"]["footer_style"] == "centered_emblem"
            assert call["props"]["brand_props"]["display_name"]

        # Onayla ve ZIP olarak dışa aktar
        app_all_post = client.post(f"/api/v1/batches/{post_batch_id}/approve-all")
        assert app_all_post.status_code == 200
        assert app_all_post.json()["approved_count"] == 2

        zip_post = client.get(f"/api/v1/batches/{post_batch_id}/export.zip")
        assert zip_post.status_code == 200
        with zipfile.ZipFile(BytesIO(zip_post.content)) as zf:
            names = zf.namelist()
            assert len([n for n in names if n.endswith(".jpg")]) == 2

        # Özel REELS şablonu ile çok şubeli kampanya oluştur ve render/export et
        reels_batch_res = client.post(
            "/api/v1/batches",
            data={
                "concept_code": custom_reels["code"],
                "target_date": "2026-12-27",
                "branch_ids": [str(bid) for bid in branch_ids],
                "shared__campaign_topic": "2027 YKS Hızlandırma",
                "shared__key_message": "Düzenli takip ve birebir koçluk",
            },
        )
        assert reels_batch_res.status_code == 201, reels_batch_res.text
        reels_batch_id = reels_batch_res.json()["batch_id"]
        assert client.post(f"/api/v1/batches/{reels_batch_id}/enqueue", json={"job_ids": []}).status_code == 200
        assert env["worker"].wait_idle(timeout=5.0)

        reels_detail = client.get(f"/api/v1/batches/{reels_batch_id}").json()
        assert all(j["status"] == "RENDER_EDILDI" for j in reels_detail["jobs"])
        assert client.post(f"/api/v1/batches/{reels_batch_id}/approve-all").status_code == 200
        zip_reels = client.get(f"/api/v1/batches/{reels_batch_id}/export.zip")
        assert zip_reels.status_code == 200
        with zipfile.ZipFile(BytesIO(zip_reels.content)) as zf:
            assert len([n for n in zf.namelist() if n.endswith(".mp4")]) == 2

        # Stil referansı dosyası havuzdan silindikten sonra bile prova ve kampanya çökmeden çalışmalı
        for p in env["style_refs_dir"].glob("*.jpg"):
            p.unlink(missing_ok=True)
        resilient_preview = client.post(
            "/api/v1/templates/preview-draft",
            json={
                "name": custom_post["name"],
                "brief_tr": custom_post["brief_tr"],
                "recipe": custom_post["recipe"],
            },
        )
        assert resilient_preview.status_code == 200

        # Korumalı dosyalar değişmemiş olmalı
        assert env["env_file"].read_text(encoding="utf-8") == "STUDIO_LLM_PROVIDER=mock\n"
        assert env["backup_file"].read_bytes() == b"protected-backup"
        assert env["archive_file"].is_file()


# ---------------------------------------------------------------------------
# T028 [US3]: Düzenleme (Q3→B koşullu format kilidi), Çoğaltma, Silme / Geri Yükleme
# ---------------------------------------------------------------------------


def test_t028_edit_q3b_format_lock_duplicate_and_delete_restore(tmp_path: Path) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=True)
    with TestClient(env["app"]) as client:
        conn = get_connection(env["db_path"])
        try:
            branch_ids = _seed_branches(conn, env["logos_dir"], count=1)
        finally:
            conn.close()

        # Yerleşik şablon üzerinde doğrudan PUT -> 400
        builtin_tpl = next(
            t
            for t in client.get("/api/v1/templates").json()["templates"]
            if t["code"] == "agency_poster_post"
        )
        custom_post = _create_custom_template_via_api(
            client,
            name="Esnek Özel Şablon",
            fmt="POST",
            engine_preference="vision_layout",
            brief_tr="Bağlı işi yokken format değiştirilebilmeli.",
            activate_immediately=True,
        )
        builtin_put = client.put(
            f"/api/v1/templates/custom/{builtin_tpl['code']}",
            json={
                "name": "Yerleşik Değiştirilemez",
                "brief_tr": "Yerleşik üzerinde PUT engellenmeli.",
                "recipe": custom_post["recipe"],
            },
        )
        assert builtin_put.status_code == 400

        # Q3→B: linked_batches_count == 0 && linked_jobs_count == 0 iken POST -> REELS değişikliği 200
        assert custom_post["linked_batches_count"] == 0
        assert custom_post["linked_jobs_count"] == 0
        reels_recipe = json.loads(json.dumps(custom_post["recipe"]))
        reels_recipe["format"] = "REELS"
        reels_recipe["engine_mode"] = "video_overlay"
        put_to_reels = client.put(
            f"/api/v1/templates/custom/{custom_post['code']}",
            json={
                "name": "Esnek Özel Şablon Reels",
                "brief_tr": "Reels formatına çevrildi.",
                "recipe": reels_recipe,
                "activate_immediately": True,
            },
        )
        assert put_to_reels.status_code == 200, put_to_reels.text
        updated_reels = put_to_reels.json()["template"]
        assert updated_reels["version"] == "1.0.1"
        assert updated_reels["format"] == "REELS"
        assert updated_reels["width"] == 1080
        assert updated_reels["height"] == 1920
        assert updated_reels["render_engine"] == "BrandedReelVideo"
        assert updated_reels["is_editor_enabled"] is False

        # Tekrar POST'a çevir (hala bağlı kampanya yok -> 200)
        post_recipe = json.loads(json.dumps(custom_post["recipe"]))
        post_recipe["format"] = "POST"
        post_recipe["engine_mode"] = "vision_layout"
        put_to_post = client.put(
            f"/api/v1/templates/custom/{custom_post['code']}",
            json={
                "name": "Esnek Özel Şablon Post",
                "brief_tr": "Tekrar Post formatına çevrildi.",
                "recipe": post_recipe,
                "activate_immediately": True,
            },
        )
        assert put_to_post.status_code == 200
        assert put_to_post.json()["template"]["version"] == "1.0.2"
        assert put_to_post.json()["template"]["render_engine"] == "AgencyPosterPost"

        # Kampanya bağla -> linked_batches_count == 1 && linked_jobs_count == 1
        batch_res = client.post(
            "/api/v1/batches",
            data={
                "concept_code": custom_post["code"],
                "target_date": "2026-12-28",
                "branch_ids": [str(branch_ids[0])],
                "shared__campaign_topic": "Bağlı Kampanya Konusu",
            },
        )
        assert batch_res.status_code == 201

        # Aynı formatla alan/brief güncellemesi -> 200 OK (v1.0.3), geçmiş iş bozulmaz
        post_recipe["headline_highlight"] = "yellow_strip"
        same_fmt_put = client.put(
            f"/api/v1/templates/custom/{custom_post['code']}",
            json={
                "name": "Esnek Özel Şablon V3",
                "brief_tr": "Aynı formatta sarı vurgu şeridi güncellendi.",
                "recipe": post_recipe,
                "activate_immediately": True,
            },
        )
        assert same_fmt_put.status_code == 200
        assert same_fmt_put.json()["template"]["version"] == "1.0.3"
        assert same_fmt_put.json()["template"]["linked_batches_count"] == 1
        assert same_fmt_put.json()["template"]["linked_jobs_count"] == 1

        # Q3→B: Bağlı iş varken format değiştirme girişimi -> 409 Conflict (format_locked=True)
        locked_put = client.put(
            f"/api/v1/templates/custom/{custom_post['code']}",
            json={
                "name": "Kilitli Deneme",
                "brief_tr": "Bağlı iş varken Reels'e çevrilmemeli.",
                "recipe": reels_recipe,
            },
        )
        assert locked_put.status_code == 409
        locked_data = locked_put.json()
        assert locked_data["format_locked"] is True
        assert locked_data["linked_batches_count"] == 1
        assert locked_data["linked_jobs_count"] == 1

        # Çoğaltma: özel şablon -> (Kopya) ve (Kopya 2)
        dup1 = client.post(f"/api/v1/templates/{custom_post['code']}/duplicate")
        assert dup1.status_code == 201
        assert dup1.json()["template"]["origin"] == "custom"
        assert dup1.json()["template"]["name"].endswith("(Kopya)")

        dup2 = client.post(f"/api/v1/templates/{custom_post['code']}/duplicate")
        assert dup2.status_code == 201
        assert dup2.json()["template"]["name"].endswith("(Kopya 2)")

        # Soft-delete edilmiş yerleşik şablonu çoğaltma -> bağımsız özel şablon
        assert client.delete("/api/v1/templates/agency_poster_post").status_code == 200
        dup_deleted_builtin = client.post(
            "/api/v1/templates/agency_poster_post/duplicate",
            json={"activate_immediately": True},
        )
        assert dup_deleted_builtin.status_code == 201
        dup_tpl = dup_deleted_builtin.json()["template"]
        assert dup_tpl["origin"] == "custom"
        assert dup_tpl["is_deleted"] is False
        assert dup_tpl["is_active"] is True
        assert dup_tpl["code"].startswith("custom_")

        # Bağlı işi olan özel şablonu silme -> 409 cascade uyarısı (queued_jobs_count ile)
        bid = batch_res.json()["batch_id"]
        assert client.post(f"/api/v1/batches/{bid}/enqueue", json={"job_ids": []}).status_code == 200
        del_no_cascade = client.delete(f"/api/v1/templates/{custom_post['code']}")
        assert del_no_cascade.status_code == 409
        del_409_body = del_no_cascade.json()
        assert del_409_body["linked_batches_count"] == 1
        assert del_409_body["linked_jobs_count"] == 1
        assert del_409_body["queued_jobs_count"] == 1

        # Parti silmede aktif render için requires_force -> 409 doğrulaması
        del_batch_no_force = client.delete(f"/api/v1/batches/{bid}")
        assert del_batch_no_force.status_code == 409
        assert del_batch_no_force.json()["requires_force"] is True

        # Toplu silme: cascade=false iken bağlı kaydı raporlar ve atlar
        bulk_no_cascade = client.post(
            "/api/v1/templates/bulk-delete",
            json={
                "concept_codes": [custom_post["code"], dup1.json()["template"]["code"]],
                "cascade": False,
                "force": False,
            },
        )
        assert bulk_no_cascade.status_code == 200
        bulk_data = bulk_no_cascade.json()
        assert dup1.json()["template"]["code"] in bulk_data["deleted_codes"]
        assert custom_post["code"] in bulk_data["skipped_codes"]
        assert bulk_data["linked_summary"]["total_batches"] == 1

        # cascade=true&force=true ile bağlı parti/işlerle birlikte soft-delete -> 200
        del_forced = client.delete(
            f"/api/v1/templates/{custom_post['code']}?cascade=true&force=true"
        )
        assert del_forced.status_code == 200
        assert del_forced.json()["is_deleted"] is True
        assert del_forced.json()["forced"] is True

        # Geri yükleme (restore) -> recipe ve alanlar korunur
        restored = client.post(f"/api/v1/templates/{custom_post['code']}/restore")
        assert restored.status_code == 200
        r_tpl = restored.json()["template"]
        assert r_tpl["is_deleted"] is False
        assert r_tpl["origin"] == "custom"
        assert r_tpl["recipe"]["headline_highlight"] == "yellow_strip"

        # Kopya şablonun da restore edilebildiğini doğrula
        restored_dup = client.post(
            f"/api/v1/templates/{dup1.json()['template']['code']}/restore"
        )
        assert restored_dup.status_code == 200
        assert restored_dup.json()["is_deleted"] is False


# ---------------------------------------------------------------------------
# T029 [US4]: Özel POST editör (200) ve özel REELS (409 + overlay_defaults) sözleşmesi
# ---------------------------------------------------------------------------


def test_t029_custom_post_editor_200_and_custom_reels_409_overlay_defaults(
    tmp_path: Path,
) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=False, start_worker=True)
    with TestClient(env["app"]) as client:
        conn = get_connection(env["db_path"])
        try:
            branch_ids = _seed_branches(conn, env["logos_dir"], count=1)
        finally:
            conn.close()

        # 1. Özel POST şablonu -> /jobs/{id}/editor 200 OK ve reçete ayarları
        custom_post = _create_custom_template_via_api(
            client,
            name="Editör Test Postu",
            fmt="POST",
            engine_preference="vision_layout",
            brief_tr="Kırmızı şeritli ve ortalı amblemli editör uyumlu afiş.",
            activate_immediately=True,
        )
        post_batch = client.post(
            "/api/v1/batches",
            data={
                "concept_code": custom_post["code"],
                "target_date": "2026-12-29",
                "branch_ids": [str(branch_ids[0])],
                "shared__campaign_topic": "Editör Test Konusu",
                "shared__headline_highlight": "red_strip",
                "shared__footer_style": "floating_pill",
            },
        )
        assert post_batch.status_code == 201
        post_job_id = post_batch.json()["jobs"][0]["id"]

        editor_html = client.get(f"/jobs/{post_job_id}/editor")
        assert editor_html.status_code == 200

        editor_ctx = client.get(f"/api/jobs/{post_job_id}/editor-context")
        assert editor_ctx.status_code == 200
        ctx_data = editor_ctx.json()
        assert ctx_data["concept"]["composition_id"] == "AgencyPosterPost"
        assert ctx_data["concept"]["editor"]["enabled"] is True
        assert ctx_data["render_props"]["shared_params"]["headline_highlight"] == "red_strip"
        assert ctx_data["render_props"]["shared_params"]["footer_style"] == "floating_pill"

        # Editörde layout_overrides (agencyMode, artPreset, footerStyle, freeLayout) kaydet ve yeniden oku
        save_res = client.post(
            f"/api/jobs/{post_job_id}/editor-draft",
            json={
                "text_fields": {
                    "headline": "Güncellenmiş Özel Başlık",
                    "subheadline": "Düzenlenen alt mesaj",
                },
                "caption": "Düzenlenmiş açıklama metni.",
                "layout_overrides": {
                    "version": 1,
                    "agencyMode": "vision_layout",
                    "artPreset": "royal_blue_doodle",
                    "footerStyle": "solid_bar",
                    "freeLayout": {
                        "text_box": {"x_pct": 8, "y_pct": 10, "width_pct": 64, "align": "left"},
                        "palette": {
                            "text_color": "#FFFFFF",
                            "accent_color": "#FFDE00",
                            "badge_bg": "#E30613",
                            "badge_text": "#FFFFFF",
                            "footer_tone": "light",
                        },
                        "scrim": {"direction": "radial", "opacity": 0.35, "color": "#001CA8"},
                    },
                },
            },
        )
        assert save_res.status_code == 200, save_res.text

        ctx_after = client.get(f"/api/jobs/{post_job_id}/editor-context")
        assert ctx_after.status_code == 200
        ov_after = ctx_after.json()["job"]["layout_overrides"]
        assert ov_after["agencyMode"] == "vision_layout"
        assert ov_after["artPreset"] == "royal_blue_doodle"
        assert ov_after["footerStyle"] == "solid_bar"
        assert ov_after["freeLayout"]["text_box"]["x_pct"] == 8

        # 2. Özel REELS şablonu -> /jobs/{id}/editor 409 Conflict ve overlay_defaults props aktarımı
        custom_reels = _create_custom_template_via_api(
            client,
            name="Özel Reels Sözleşme Testi",
            fmt="REELS",
            engine_preference="video_overlay",
            brief_tr="Çerçeve bantlı ve sarı temalı özel Reels şablonu.",
            activate_immediately=True,
            extra_recipe_patch={
                "overlay_defaults": {
                    "overlay_style": "frame_band",
                    "include_outro": False,
                    "keep_original_audio": False,
                    "auto_hide_top_title": False,
                    "theme_variant": "yellow",
                }
            },
        )
        reels_batch = client.post(
            "/api/v1/batches",
            data={
                "concept_code": custom_reels["code"],
                "target_date": "2026-12-30",
                "branch_ids": [str(branch_ids[0])],
                "shared__campaign_topic": "Reels Kapanış Kampanyası",
            },
        )
        assert reels_batch.status_code == 201
        reels_batch_id = reels_batch.json()["batch_id"]
        reels_job_id = reels_batch.json()["jobs"][0]["id"]

        # Editör HTML 409, editor-context 400
        assert client.get(f"/jobs/{reels_job_id}/editor").status_code == 409
        assert client.get(f"/api/jobs/{reels_job_id}/editor-context").status_code == 400

        # Render worker props içinde overlay_defaults ve themeVariant'ın BrandedReelVideo'ya geçtiğini doğrula
        assert client.post(f"/api/v1/batches/{reels_batch_id}/enqueue", json={"job_ids": []}).status_code == 200
        assert env["worker"].wait_idle(timeout=5.0)

        reels_calls = [
            c
            for c in env["mock_renderer"].calls
            if c["job_id"] == reels_job_id and c["composition_id"] == "BrandedReelVideo"
        ]
        assert len(reels_calls) == 1
        r_props = reels_calls[0]["props"]
        assert r_props["shared_params"]["overlay_defaults"] == {
            "overlay_style": "frame_band",
            "include_outro": False,
            "keep_original_audio": False,
            "auto_hide_top_title": False,
            "theme_variant": "yellow",
        }
        assert r_props["layout_overrides"]["themeVariant"] == "yellow"


# ---------------------------------------------------------------------------
# Görsel Prova Lightbox: _raw.jpg saklama, bölgesel AI düzenleme ve $0 kadraj
# ---------------------------------------------------------------------------


def test_preview_edit_with_region_box_preserves_raw_and_blocks_traversal(
    tmp_path: Path,
) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=False)
    with TestClient(env["app"]) as client:
        conn = get_connection(env["db_path"])
        try:
            _seed_branches(conn, env["logos_dir"], count=1)
        finally:
            conn.close()

        draft_res = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Bölgesel Düzenleme Testi",
                "format": "POST",
                "engine_preference": "ai_full_art",
                "brief_tr": "Elektrik mavi zemin üzerinde tam sanat afiş tasarımı.",
            },
        )
        assert draft_res.status_code == 200
        recipe = draft_res.json()["recipe"]

        prev_res = client.post(
            "/api/v1/templates/preview-draft",
            json={
                "name": "Bölgesel Düzenleme Testi",
                "brief_tr": "Elektrik mavi zemin üzerinde tam sanat afiş tasarımı.",
                "recipe": recipe,
            },
        )
        assert prev_res.status_code == 200, prev_res.text
        prev_data = prev_res.json()
        assert prev_data["raw_preview_url"]
        assert prev_data["preview_image_path"]

        initial_stem = Path(prev_data["preview_filename"]).stem
        initial_raw = env["custom_previews_dir"] / f"{initial_stem}_raw.jpg"
        initial_final = env["custom_previews_dir"] / f"{initial_stem}.jpg"
        assert initial_raw.is_file()
        assert initial_final.is_file()
        assert initial_raw.read_bytes() != initial_final.read_bytes()

        # Geçerli preview_image_path + region_box ile preview-edit (mock $0)
        edit_res = client.post(
            "/api/v1/templates/preview-edit",
            json={
                "preview_image_path": prev_data["preview_image_path"],
                "recipe": recipe,
                "edit_instruction_tr": "Sağdaki öğrenciyi yukarı taşı ve alt logo alanını temizle",
                "region_box": {"x": 40.0, "y": 20.0, "width": 45.0, "height": 50.0},
            },
        )
        assert edit_res.status_code == 200, edit_res.text
        edit_data = edit_res.json()
        assert edit_data["preview_source"] == "mock_edit"
        assert edit_data["preview_image_path"] != prev_data["preview_image_path"]
        assert edit_data["raw_preview_url"]

        new_stem = Path(edit_data["preview_filename"]).stem
        new_raw = env["custom_previews_dir"] / f"{new_stem}_raw.jpg"
        new_final = env["custom_previews_dir"] / f"{new_stem}.jpg"
        assert new_raw.is_file()
        assert new_final.is_file()
        assert new_raw.read_bytes() != new_final.read_bytes()

        with Image.open(new_raw) as im_raw, Image.open(new_final) as im_final:
            assert im_raw.size == (1080, 1350)
            assert im_final.size == (1080, 1350)

        assert client.get(edit_data["preview_url"]).status_code == 200
        assert client.get(edit_data["raw_preview_url"]).status_code == 200

        # ../ path-traversal, harici mutlak yol ve var olmayan dosya -> 400
        for bad_path in (
            "../.env",
            "../../.env",
            "data/tmp/custom_template_previews/../../.env",
            str(env["env_file"]),
            "prev_missing_file_000.jpg",
        ):
            bad_res = client.post(
                "/api/v1/templates/preview-edit",
                json={
                    "preview_image_path": bad_path,
                    "recipe": recipe,
                    "edit_instruction_tr": "Alt alanı temizle",
                },
            )
            assert bad_res.status_code == 400, (bad_path, bad_res.status_code, bad_res.text)

        # Kısa talimat ve sınır dışı region_box -> 422
        assert (
            client.post(
                "/api/v1/templates/preview-edit",
                json={
                    "preview_image_path": prev_data["preview_image_path"],
                    "recipe": recipe,
                    "edit_instruction_tr": "ab",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/templates/preview-edit",
                json={
                    "preview_image_path": prev_data["preview_image_path"],
                    "recipe": recipe,
                    "edit_instruction_tr": "Bölgeyi düzenle",
                    "region_box": {"x": 80.0, "y": 10.0, "width": 40.0, "height": 20.0},
                },
            ).status_code
            == 422
        )

    # Gemini sağlayıcısı açıkken logosuz _raw.jpg ile Nano Banana hattının çağrıldığını doğrula
    gemini_settings = env["settings"].model_copy(
        update={"llm_provider": "gemini", "gemini_api_key": "fake-key"}
    )
    captured_prompts: list[str] = []
    captured_source_bytes: list[bytes] = []

    def _fake_nano_banana(source_bytes: bytes, edit_prompt: str, **kwargs: Any) -> bytes:
        captured_source_bytes.append(source_bytes)
        captured_prompts.append(edit_prompt)
        return _make_png_bytes((10, 40, 175), (540, 675))

    with patch(
        "app.services.custom_template_service.google_ai_service.edit_image_bytes_with_prompt",
        side_effect=_fake_nano_banana,
    ):
        ai_res = custom_template_service.edit_custom_template_preview(
            preview_image_path=prev_data["preview_image_path"],
            recipe=recipe,
            edit_instruction_tr="Alt kısmı sadeleştir",
            region_box={"x": 40.0, "y": 20.0, "width": 45.0, "height": 50.0},
            settings=gemini_settings,
            custom_previews_dir=env["custom_previews_dir"],
            base_dir=env["root"],
        )
    assert ai_res["preview_source"] == "ai_edit"
    assert len(captured_prompts) == 1
    assert "x=40.0%-85.0%" in captured_prompts[0]
    assert "y=20.0%-70.0%" in captured_prompts[0]
    assert "bottom 16%" in captured_prompts[0]
    assert captured_source_bytes[0] == initial_raw.read_bytes()


def test_preview_reframe_scale_offset_preserves_dimensions_and_rejects_invalid(
    tmp_path: Path,
) -> None:
    env = _build_custom_builder_env(tmp_path, copy_all_builtins=False)
    with TestClient(env["app"]) as client:
        conn = get_connection(env["db_path"])
        try:
            _seed_branches(conn, env["logos_dir"], count=1)
        finally:
            conn.close()

        draft_res = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Kadraj Testi",
                "format": "POST",
                "engine_preference": "vision_layout",
                "brief_tr": "Serbest tuval afişi, öğrenci görseli üstte hizalı olsun.",
            },
        )
        assert draft_res.status_code == 200
        recipe = draft_res.json()["recipe"]

        prev_res = client.post(
            "/api/v1/templates/preview-draft",
            json={
                "name": "Kadraj Testi",
                "brief_tr": "Serbest tuval afişi, öğrenci görseli üstte hizalı olsun.",
                "recipe": recipe,
            },
        )
        assert prev_res.status_code == 200, prev_res.text
        prev_data = prev_res.json()
        assert prev_data["raw_preview_url"]

        # $0 kadraj sırasında hiçbir AI görsel fonksiyonunun çağrılmadığını garantile
        with (
            patch(
                "app.services.custom_template_service.google_ai_service.edit_image_bytes_with_prompt",
                side_effect=AssertionError("AI çağrısı yapılmamalıdır"),
            ),
            patch(
                "app.services.custom_template_service.google_ai_service.generate_background_candidates",
                side_effect=AssertionError("AI çağrısı yapılmamalıdır"),
            ),
        ):
            reframe_res = client.post(
                "/api/v1/templates/preview-reframe",
                json={
                    "preview_image_path": prev_data["preview_image_path"],
                    "recipe": recipe,
                    "scale": 1.15,
                    "offset_x": 0.0,
                    "offset_y": -12.0,
                },
            )

        assert reframe_res.status_code == 200, reframe_res.text
        rf_data = reframe_res.json()
        assert rf_data["preview_source"] == "local_reframe"
        assert rf_data["preview_image_path"] != prev_data["preview_image_path"]
        assert rf_data["raw_preview_url"]

        rf_stem = Path(rf_data["preview_filename"]).stem
        rf_raw = env["custom_previews_dir"] / f"{rf_stem}_raw.jpg"
        rf_final = env["custom_previews_dir"] / f"{rf_stem}.jpg"
        assert rf_raw.is_file()
        assert rf_final.is_file()
        assert rf_raw.read_bytes() != rf_final.read_bytes()

        with Image.open(rf_raw) as im_raw, Image.open(rf_final) as im_final:
            assert im_raw.size == (1080, 1350)
            assert im_final.size == (1080, 1350)

        # Geçersiz yol / traversal -> 400
        for bad_path in (
            "../.env",
            "../../.env",
            str(env["env_file"]),
            "prev_missing_999.jpg",
        ):
            r_bad_path = client.post(
                "/api/v1/templates/preview-reframe",
                json={
                    "preview_image_path": bad_path,
                    "recipe": recipe,
                    "scale": 1.1,
                    "offset_x": 0.0,
                    "offset_y": 0.0,
                },
            )
            assert r_bad_path.status_code == 400, (bad_path, r_bad_path.status_code)

        # Sınır dışı scale / offset -> 422
        for bad_params in (
            {"scale": 0.85, "offset_x": 0.0, "offset_y": 0.0},
            {"scale": 1.75, "offset_x": 0.0, "offset_y": 0.0},
            {"scale": 1.1, "offset_x": 45.0, "offset_y": 0.0},
            {"scale": 1.1, "offset_x": 0.0, "offset_y": -45.0},
        ):
            r_bad_val = client.post(
                "/api/v1/templates/preview-reframe",
                json={
                    "preview_image_path": prev_data["preview_image_path"],
                    "recipe": recipe,
                    **bad_params,
                },
            )
            assert r_bad_val.status_code == 422, (bad_params, r_bad_val.status_code)


# ---------------------------------------------------------------------------
# Regresyon: Parti #3 (vision_layout) & Parti #4 (ai_full_art) eksik arka plan
# ---------------------------------------------------------------------------


def test_regression_batch_3_4_missing_background_never_passes_silently_and_ai_generation_wires_props(
    tmp_path: Path,
) -> None:
    from PIL import ImageDraw

    from app.services import background_pool, visual_qa_service
    from app.services.render_worker import _build_render_props

    # 1) base_image_path manuel arka plan olarak tanınmalı
    assert background_pool.has_manual_background_image({"base_image_path": "data/x.png"}) is True
    assert background_pool.has_manual_background_image({"base_image_path": "   "}) is False

    env = _build_custom_builder_env(tmp_path, copy_all_builtins=False, start_worker=False)

    # Mock modda $0: havuz boş + base_image_path boş iken RenderWorker işi HATA yapmalı
    with TestClient(env["app"]) as client:
        conn = get_connection(env["db_path"])
        try:
            branch_ids = _seed_branches(conn, env["logos_dir"], count=1)
        finally:
            conn.close()

        custom_tpl = _create_custom_template_via_api(
            client,
            name="Öğrenci motivasyon",
            fmt="POST",
            engine_preference="ai_full_art",
            brief_tr="Kraliyet mavisi zemin, kırmızı başlık şeridi ve masada kitaplarıyla öğrenci.",
            activate_immediately=True,
        )
        code = custom_tpl["code"]

        for mode in ("vision_layout", "ai_full_art"):
            res = client.post(
                "/api/v1/batches",
                data={
                    "concept_code": code,
                    "target_date": "2026-12-22",
                    "branch_ids": [str(branch_ids[0])],
                    "shared__engine_mode": mode,
                    "shared__agency_mode": mode,
                    "shared__campaign_topic": "Öğrenci Motivasyon Kampanyası",
                    "shared__headline_highlight": "red_strip",
                    "shared__footer_style": "centered_emblem",
                    "shared__base_image_path": "",
                },
            )
            assert res.status_code == 201, res.text
            job_id = res.json()["jobs"][0]["id"]

            # Arka plan yokken render edilmeye çalışıldığında HATA olarak kapanmalı (sessiz RENDER_EDILDI YOK)
            conn = get_connection(env["db_path"])
            try:
                env["worker"].enqueue_job(conn, job_id, by_operator=True)
            finally:
                conn.close()
            failed_job = env["worker"].process_job(job_id)
            assert failed_job.status == JobStatus.HATA, (mode, failed_job.status)
            assert failed_job.error_message and "Arka plan" in failed_job.error_message
            assert failed_job.output_media_path is None

            # Eski Parti #3/#4 gibi düz lacivert ekran kaydedilmişse visual-qa FAIL üretmeli
            flat_jpg = env["exports_dir"] / f"flat_{mode}_{job_id}.jpg"
            flat_jpg.parent.mkdir(parents=True, exist_ok=True)
            img = Image.new("RGB", (1080, 1350), (10, 26, 82))
            draw = ImageDraw.Draw(img)
            # Alt logo bandı dolu (eski QA'yı yanıltan durum)
            draw.rectangle([380, 1180, 700, 1300], fill=(255, 255, 255))
            if mode == "vision_layout":
                # Parti #3'teki gibi kırmızı şeritli metin alanı
                draw.rectangle([80, 140, 620, 420], fill=(227, 6, 19))
            img.save(flat_jpg, format="JPEG", quality=92)

            conn = get_connection(env["db_path"])
            try:
                with conn:
                    conn.execute(
                        "UPDATE content_jobs SET status = ?, output_media_path = ?, background_image_path = NULL WHERE id = ?",
                        (JobStatus.RENDER_EDILDI.value, str(flat_jpg), job_id),
                    )
            finally:
                conn.close()

            qa_res = client.post(f"/api/v1/jobs/{job_id}/visual-qa", params={"mode": "pixel"})
            assert qa_res.status_code == 200, qa_res.text
            qa_report = qa_res.json()["report"]
            assert qa_report["status"] == "FAIL", (mode, qa_report)
            issue_codes = {i["code"] for i in qa_report["issues"]}
            assert "MISSING_BACKGROUND" in issue_codes
            if mode == "ai_full_art":
                assert "EMPTY_AI_POSTER" in issue_codes

        # structured_card modu arka plan görseli olmadan geçerli kalmalı
        card_res = client.post(
            "/api/v1/batches",
            data={
                "concept_code": code,
                "target_date": "2026-12-22",
                "branch_ids": [str(branch_ids[0])],
                "shared__engine_mode": "structured_card",
                "shared__agency_mode": "vision_layout",
                "shared__campaign_topic": "Yapılandırılmış Kart Konusu",
            },
        )
        assert card_res.status_code == 201, card_res.text
        card_job_id = card_res.json()["jobs"][0]["id"]
        conn = get_connection(env["db_path"])
        try:
            env["worker"].enqueue_job(conn, card_job_id, by_operator=True)
        finally:
            conn.close()
        card_done = env["worker"].process_job(card_job_id)
        assert card_done.status == JobStatus.RENDER_EDILDI

        # manuel base_image_path varsa AI çağrılmadan background_image prop'una taşınmalı
        manual_bg = env["campaign_assets_dir"] / "manual_bg.png"
        manual_bg.write_bytes(_make_png_bytes((20, 60, 180), (1080, 1350)))
        manual_rel = manual_bg.relative_to(env["root"]).as_posix()
        manual_batch = client.post(
            "/api/v1/batches",
            data={
                "concept_code": code,
                "target_date": "2026-12-22",
                "branch_ids": [str(branch_ids[0])],
                "shared__engine_mode": "vision_layout",
                "shared__agency_mode": "vision_layout",
                "shared__campaign_topic": "Manuel Görselli Kampanya",
                "shared__base_image_path": manual_rel,
            },
        )
        assert manual_batch.status_code == 201, manual_batch.text
        manual_job = manual_batch.json()["jobs"][0]
        assert manual_job["background_image_path"] == manual_rel

        conn = get_connection(env["db_path"])
        try:
            from app.db.models import CampaignBatch, ContentJob

            j_obj = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = ?", (manual_job["id"],)).fetchone()
            )
            b_obj = CampaignBatch.from_row(
                conn.execute("SELECT * FROM campaign_batches WHERE id = ?", (j_obj.batch_id,)).fetchone()
            )
            br_obj = custom_template_service._pick_sample_branch_for_proof(conn)
            props = _build_render_props(j_obj, b_obj, br_obj)
            assert props["background_image"] == manual_rel
        finally:
            conn.close()

    # 2) Canlı Gemini modu simülasyonu ($0 mock patch): ai_full_art & vision_layout görsel üretip Remotion'a iletmeli
    ai_drafts_dir = env["root"] / "data" / "tmp" / "ai_drafts"
    ai_drafts_dir.mkdir(parents=True, exist_ok=True)
    rich_png = Image.new("RGB", (1080, 1350), (0, 28, 168))
    rich_draw = ImageDraw.Draw(rich_png)
    for x in range(80, 1000, 90):
        rich_draw.rectangle([x, 120, x + 55, 920], fill=(255, 222, 0))
    rich_draw.ellipse([260, 420, 820, 1020], fill=(227, 6, 19))
    rich_draw.rectangle([300, 1170, 780, 1290], fill=(255, 255, 255))

    gemini_env = _build_custom_builder_env(tmp_path / "gemini_sim", copy_all_builtins=False, start_worker=False)
    from pydantic import SecretStr

    gemini_settings = gemini_env["settings"].model_copy(
        update={
            "llm_provider": "gemini",
            "gemini_api_key": SecretStr("fake-key-for-unit-test"),
            "ai_drafts_dir": gemini_env["root"] / "data" / "tmp" / "ai_drafts",
        }
    )
    gemini_settings.ai_drafts_dir.mkdir(parents=True, exist_ok=True)

    captured_ai_calls: list[dict[str, Any]] = []

    def _fake_generate_candidates(**kwargs: Any) -> list[dict[str, Any]]:
        captured_ai_calls.append(kwargs)
        draft_id = f"draft_sim_{len(captured_ai_calls):04d}"
        draft_file = gemini_settings.ai_drafts_dir / f"{draft_id}.png"
        rich_png.save(draft_file, format="PNG")
        return [{"draft_id": draft_id, "preview_url": f"/api/v1/ai/drafts/{draft_id}", "prompt_used": "stub"}]

    from app.services import vision_layout_service as _vls

    _real_analyze_layout = _vls.analyze_image_for_layout

    def _fake_analyze_layout(image_path: Path, **kwargs: Any) -> dict[str, Any]:
        kwargs["settings"] = gemini_env["settings"]  # mock provider ($0, no HTTP)
        return _real_analyze_layout(image_path, **kwargs)

    with (
        patch(
            "app.services.render_worker.google_ai_service.generate_background_candidates",
            side_effect=_fake_generate_candidates,
        ),
        patch(
            "app.services.render_worker.vision_layout_service.analyze_image_for_layout",
            side_effect=_fake_analyze_layout,
        ),
        TestClient(gemini_env["app"]) as g_client,
    ):
        # Şablon oluşturmayı mock modda ($0) yap, ardından kampanya üretiminde gemini moduna geç
        gemini_env["app"].state.ctx.settings = gemini_env["settings"]
        conn = get_connection(gemini_env["db_path"])
        try:
            g_branch_ids = _seed_branches(conn, gemini_env["logos_dir"], count=1)
        finally:
            conn.close()

        g_tpl = _create_custom_template_via_api(
            g_client,
            name="Öğrenci motivasyon AI",
            fmt="POST",
            engine_preference="ai_full_art",
            brief_tr="Kraliyet mavisi zemin ve masada çalışan öğrenci afişi.",
            activate_immediately=True,
        )
        gemini_env["app"].state.ctx.settings = gemini_settings
        gemini_env["app"].state.ctx.render_worker.settings = gemini_settings
        gemini_env["app"].state.ctx.render_worker.ai_drafts_dir = gemini_settings.ai_drafts_dir

        for mode in ("vision_layout", "ai_full_art"):
            b_res = g_client.post(
                "/api/v1/batches",
                data={
                    "concept_code": g_tpl["code"],
                    "target_date": "2026-12-22",
                    "branch_ids": [str(g_branch_ids[0])],
                    "shared__engine_mode": mode,
                    "shared__agency_mode": mode,
                    "shared__campaign_topic": "Öğrenci Motivasyon Kampanyası",
                    "shared__headline_highlight": "red_strip",
                    "shared__footer_style": "centered_emblem",
                    "shared__base_image_path": "",
                },
            )
            assert b_res.status_code == 201, b_res.text
            g_job = b_res.json()["jobs"][0]
            assert g_job["background_image_path"], (mode, g_job)
            saved_bg = gemini_env["root"] / g_job["background_image_path"]
            assert saved_bg.is_file() and saved_bg.stat().st_size > 0
            assert "agency_generated" in g_job["background_image_path"]
            if mode == "vision_layout":
                assert isinstance(g_job["layout_overrides"].get("freeLayout"), dict)

            # Worker render çağrısında background_image prop'u dolu geçmeli (ikinci AI çağrısı YAPILMAMALI)
            calls_before = len(captured_ai_calls)
            conn = get_connection(gemini_env["db_path"])
            try:
                gemini_env["worker"].enqueue_job(conn, g_job["id"], by_operator=True)
            finally:
                conn.close()
            rendered_g = gemini_env["worker"].process_job(g_job["id"])
            assert rendered_g.status == JobStatus.RENDER_EDILDI
            assert len(captured_ai_calls) == calls_before
            last_render = gemini_env["mock_renderer"].calls[-1]
            assert last_render["props"].get("background_image") == g_job["background_image_path"]

            # Üretilmiş dolu JPG piksel QA'dan PASS almalı
            good_jpg = gemini_env["exports_dir"] / f"good_{mode}.jpg"
            rich_png.save(good_jpg, format="JPEG", quality=92)
            qa_good = visual_qa_service.check_job_media(
                good_jpg,
                "POST",
                None,
                background_path=g_job["background_image_path"],
                agency_mode=mode,
                engine_mode=mode,
                base_dir=gemini_env["root"],
            )
            assert qa_good["status"] == "PASS", qa_good

        assert [c["agency_mode"] for c in captured_ai_calls] == ["vision_layout", "ai_full_art"]


def test_a01_design_with_gemini_enforces_anti_cloning_and_guards_leaked_ref_text(
    tmp_path: Path,
) -> None:
    """A-01: _design_with_gemini sistem yönergesi klonlama yasağı içermeli ve sızan referans metnini temizlemeli."""
    refs_dir = tmp_path / "style_references"
    refs_dir.mkdir(parents=True, exist_ok=True)
    ref_img = Image.new("RGB", (480, 600), (0, 28, 168))
    ref_path = refs_dir / "royal_blue_doodle_denklemini_dogru_kur.jpg"
    ref_img.save(ref_path, format="JPEG")
    manifest_payload = {
        "references": [
            {
                "id": "ref_0db5263ee00d",
                "filename": ref_path.name,
                "category": "royal_blue_doodle",
                "label": "Denklemini Doğru Kur Doodle",
                "width": 480,
                "height": 600,
                "aspect_ratio": 0.8,
                "is_sliced_single": True,
                "is_hero": True,
            }
        ]
    }
    (refs_dir / "manifest.json").write_text(
        json.dumps(manifest_payload, ensure_ascii=False), encoding="utf-8"
    )

    captured_calls: list[dict[str, Any]] = []
    leaked_recipe_json = json.dumps(
        {
            "schema_version": 1,
            "format": "POST",
            "engine_mode": "ai_full_art",
            "engine_rationale_tr": "Tam sanat afişi seçildi.",
            "headline_highlight": "red_strip",
            "footer_style": "centered_emblem",
            "lock_brand_palette": True,
            "style_reference_ids": ["ref_0db5263ee00d"],
            "art_preset": "royal_blue_doodle",
            "art_direction_tr": "Denklemini doğru kur temalı gömülü başlık ve kırmızı kupa.",
            "art_direction_en": "Royal blue poster with study desk.",
            "fields": [
                {
                    "name": "headline_word",
                    "label": "Ana Başlık",
                    "type": "text",
                    "required": True,
                    "max_chars": 40,
                    "placeholder": "DENKLEMİNİ DOĞRU KUR",
                    "default": "DENKLEMİNİ DOĞRU KUR",
                },
                {
                    "name": "detail_text",
                    "label": "Açıklama",
                    "type": "textarea",
                    "required": False,
                    "max_chars": 160,
                    "placeholder": "Planlı çalışma",
                    "default": "Denklemini doğru kur ve ilerle",
                },
            ],
            "sample_values": json.dumps(
                {
                    "headline_word": "DENKLEMİNİ DOĞRU KUR",
                    "detail_text": "Denklemini doğru kur ile hedefe ulaş",
                },
                ensure_ascii=False,
            ),
            "overlay_defaults": {
                "overlay_style": "top_title_and_bottom",
                "include_outro": True,
                "keep_original_audio": True,
                "auto_hide_top_title": True,
                "theme_variant": "navy",
            },
        },
        ensure_ascii=False,
    )

    class _FakeModels:
        def generate_content(self, **kwargs: Any) -> Any:
            captured_calls.append(kwargs)
            return SimpleNamespace(text=leaked_recipe_json)

    fake_client = SimpleNamespace(models=_FakeModels())
    result = custom_template_service.design_template_draft(
        name="Öğrenci Motivasyon",
        format="POST",
        engine_preference="ai_full_art",
        brief_tr="Zeki öğrenci kitapları ile bir masada odaklanarak çalışıyor",
        lock_brand_palette=True,
        footer_style="centered_emblem",
        style_reference_ids=["ref_0db5263ee00d"],
        settings=Settings(_env_file=None, llm_provider="gemini", gemini_api_key="dummy"),
        client=fake_client,
        style_references_dir=refs_dir,
    )

    assert len(captured_calls) == 1
    sys_inst = str(captured_calls[0]["config"].system_instruction or "")
    assert "REFERANS KLONLAMA YASAĞI" in sys_inst
    assert "ASLA" in sys_inst

    recipe = result["recipe"]
    assert "denklemini" not in str(recipe["sample_values"]["headline_word"]).lower()
    assert "denklemini" not in str(recipe["sample_values"]["detail_text"]).lower()
    assert "denklemini" not in str(recipe["fields"][0]["default"]).lower()
    assert "denklemini" not in str(recipe["art_direction_tr"]).lower()
    assert "100% original scene" in recipe["art_direction_en"].lower()


def test_a03_custom_campaign_fields_forwarded_to_agency_generation_brief_and_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A-03: Özel şablonun kampanya shared_params alanları art_direction_tr varken de AI brief'ine aktarılmalı."""
    from app.db.database import init_db
    from app.services import google_ai_service
    from app.services.render_worker import _build_agency_generation_brief, ensure_agency_job_background
    from app.services.template_registry import parse_template_manifest

    env = _build_custom_builder_env(tmp_path)
    conn = get_connection(env["db_path"])
    init_db(conn)
    try:
        _seed_branches(conn, env["logos_dir"], count=1)
        tpl = custom_template_service.create_custom_template(
            conn,
            name="Özel Motivasyon Afişi",
            brief_tr="Elektrik mavisi zeminde kırmızı vurgulu motivasyon afişi",
            recipe={
                "schema_version": 1,
                "format": "POST",
                "engine_mode": "ai_full_art",
                "engine_rationale_tr": "Tam sanat afişi.",
                "headline_highlight": "red_strip",
                "footer_style": "centered_emblem",
                "lock_brand_palette": True,
                "style_reference_ids": [],
                "art_preset": "royal_blue_doodle",
                "art_direction_tr": "Kraliyet mavisi stüdyo zemini ve dinamik ok doodle'ları.",
                "art_direction_en": "Electric royal blue studio background with dynamic doodle arrows.",
                "fields": [
                    {
                        "name": "headline_highlight_word",
                        "label": "Vurgu Kelimesi",
                        "type": "text",
                        "required": True,
                        "max_chars": 25,
                    },
                    {
                        "name": "headline_suffix",
                        "label": "Başlık Devamı",
                        "type": "text",
                        "required": True,
                        "max_chars": 30,
                    },
                    {
                        "name": "cloud_text",
                        "label": "Bulut Metni",
                        "type": "textarea",
                        "required": False,
                        "max_chars": 150,
                    },
                ],
                "sample_values": {
                    "headline_highlight_word": "STRATEJİNİ",
                    "headline_suffix": "BUGÜN KUR",
                    "cloud_text": "Düzenli tekrar ve doğru analizle öne geç.",
                },
            },
            activate_immediately=True,
            custom_previews_dir=env["root"] / "data" / "tmp" / "custom_template_previews",
            previews_dir=env["root"] / "data" / "assets" / "previews",
            base_dir=env["root"],
        )
        code = tpl.code
        manifest = parse_template_manifest(tpl)
        shared_params = {
            "headline_highlight_word": "ZAMANINI",
            "headline_suffix": "AKILLI YÖNET",
            "cloud_text": "Haftalık deneme analiziyle eksiklerini anında kapat.",
            "engine_mode": "ai_full_art",
            "agency_mode": "ai_full_art",
            "lock_brand_palette": True,
            "art_preset": "royal_blue_doodle",
        }
        brief = _build_agency_generation_brief(tpl, manifest, shared_params)
        assert "Kraliyet mavisi stüdyo zemini" in brief
        assert "ZAMANINI" in brief
        assert "AKILLI YÖNET" in brief
        assert "Haftalık deneme analiziyle eksiklerini anında kapat." in brief

        # ensure_agency_job_background çağrısında özel alanların hem brief'e hem kopya ipuçlarına aktarıldığını doğrula
        captured: list[dict[str, Any]] = []
        drafts_dir = tmp_path / "ai_drafts"
        drafts_dir.mkdir(parents=True, exist_ok=True)
        fake_png = Image.new("RGB", (1080, 1350), (0, 28, 168))

        def _fake_generate(**kwargs: Any) -> list[dict[str, Any]]:
            captured.append(kwargs)
            did = "draft_a03test0001"
            fake_png.save(drafts_dir / f"{did}.png", format="PNG")
            return [{"draft_id": did, "preview_url": f"/api/v1/ai/drafts/{did}"}]

        monkeypatch.setattr(
            google_ai_service, "generate_background_candidates", _fake_generate
        )

        from app.db.models import CampaignBatch, ContentJob
        from app.services.branch_service import list_branches

        branch = list_branches(conn)[0]
        batch_id = conn.execute(
            "INSERT INTO campaign_batches (concept_code, concept_version, target_date, shared_params, created_at) "
            "VALUES (?, '1.0.0', '2026-12-24', ?, '2026-12-23T00:00:00+00:00')",
            (code, json.dumps(shared_params, ensure_ascii=False)),
        ).lastrowid
        job_id = conn.execute(
            "INSERT INTO content_jobs (batch_id, branch_id, status, text_fields, caption, hashtags, generated_props_json, created_at, updated_at) "
            "VALUES (?, ?, 'METIN_HAZIR', '{}', 'Test caption.', '[]', ?, '2026-12-23T00:00:00+00:00', '2026-12-23T00:00:00+00:00')",
            (
                batch_id,
                branch.id,
                json.dumps({"shared_params": shared_params, "text_fields": {}}, ensure_ascii=False),
            ),
        ).lastrowid
        conn.commit()
        batch = CampaignBatch.from_row(
            conn.execute("SELECT * FROM campaign_batches WHERE id = ?", (batch_id,)).fetchone()
        )
        job = ContentJob.from_row(
            conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
        )

        ensure_agency_job_background(
            conn,
            job=job,
            batch=batch,
            branch=branch,
            template=tpl,
            manifest=manifest,
            settings=Settings(_env_file=None, llm_provider="gemini", gemini_api_key="dummy"),
            base_dir=env["root"],
            campaign_assets_dir=env["root"] / "data" / "campaign_assets",
            ai_drafts_dir=drafts_dir,
            genai_client=object(),
        )
        assert len(captured) == 1
        assert captured[0]["headline_tr"] == "ZAMANINI AKILLI YÖNET"
        assert captured[0]["subtext_tr"] == "Haftalık deneme analiziyle eksiklerini anında kapat."
        assert "ZAMANINI" in captured[0]["user_idea_tr"]
        assert "Kraliyet mavisi stüdyo zemini" in captured[0]["user_idea_tr"]
    finally:
        conn.close()


def test_a02_dynamic_light_dark_luma_and_remotion_vs_mock_proof_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A-02: Dinamik alt luma açık/koyu tespiti + canlıda Remotion prova, mock'ta $0 Pillow."""
    from app.services import google_ai_service
    from app.services.render_worker import RenderError

    light_recipe = custom_template_service.CustomTemplateRecipe(
        format="POST",
        engine_mode="ai_full_art",
        engine_rationale_tr="Beyaz kareli defter kompozisyonu tam sanat afişi olarak üretilir.",
        art_preset="white_notebook_collage",
        art_direction_tr="Beyaz kareli defter zemini üzerinde öğrencilere yönelik ferah duyuru.",
        art_direction_en="Clean white grid notebook page background with red accent strip.",
        footer_style="centered_emblem",
        headline_highlight="red_strip",
        lock_brand_palette=True,
        fields=[
            {
                "name": "headline",
                "label": "Başlık",
                "type": "text",
                "required": True,
                "max_chars": 45,
            }
        ],
        sample_values={"headline": "DEFTERİNİ AÇ HEDEFİNİ KUR"},
    )
    dark_recipe = light_recipe.model_copy(update={"art_preset": "royal_blue_doodle"})

    # 1) Alt %14 gerçek piksel parlaklığı (luma) tespiti
    white_img = Image.new("RGB", (1080, 1350), (245, 245, 242))
    navy_img = Image.new("RGB", (1080, 1350), (0, 28, 168))
    assert custom_template_service.detect_light_footer_background(white_img, dark_recipe) is True
    assert custom_template_service.detect_light_footer_background(navy_img, light_recipe) is False

    previews_dir = tmp_path / "custom_previews"
    drafts_dir = tmp_path / "ai_drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)

    # 2) Mock modda ($0) hızlı Pillow yolu korunur ve açık tema algılanır
    mock_settings = Settings(_env_file=None, llm_provider="mock")
    mock_res = custom_template_service.generate_recipe_proof_preview(
        name="Beyaz Defter Prova",
        brief_tr="Beyaz defter sayfası üzerinde sade duyuru afişi.",
        recipe=light_recipe,
        settings=mock_settings,
        custom_previews_dir=previews_dir,
        ai_drafts_dir=drafts_dir,
    )
    assert mock_res["proof_renderer"] == "pillow"
    assert mock_res["detected_light_bg"] is True

    # 3) Canlı Gemini modunda white_notebook_collage için theme="light" geçilir ve Remotion still kullanılır
    captured_ai_calls: list[dict[str, Any]] = []

    def _fake_generate_bg(**kwargs: Any) -> list[dict[str, Any]]:
        captured_ai_calls.append(kwargs)
        did = "draft_a02light01"
        white_img.save(drafts_dir / f"{did}.png", format="PNG")
        return [{"draft_id": did, "preview_url": f"/api/v1/ai/drafts/{did}"}]

    monkeypatch.setattr(
        google_ai_service, "generate_background_candidates", _fake_generate_bg
    )

    remotion_calls: list[dict[str, Any]] = []

    class _FakeRemotionRenderer:
        produces_real_media = True

        def __init__(self, *, should_fail: bool = False) -> None:
            self.should_fail = should_fail

        def render_still_frame(
            self,
            *,
            job: Any,
            template: Any,
            props: dict[str, Any],
            output_path: Path,
            frame: int = 0,
        ) -> Path:
            remotion_calls.append(
                {
                    "job": job,
                    "template": template,
                    "props": props,
                    "frame": frame,
                }
            )
            if self.should_fail:
                raise RenderError("Simüle Remotion hatası")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            white_img.save(output_path, format="JPEG", quality=90)
            return output_path

    live_settings = Settings(_env_file=None, llm_provider="gemini", gemini_api_key="dummy")
    live_res = custom_template_service.generate_recipe_proof_preview(
        name="Beyaz Defter Canlı",
        brief_tr="Beyaz defter sayfası üzerinde sade duyuru afişi.",
        recipe=light_recipe,
        settings=live_settings,
        custom_previews_dir=previews_dir,
        ai_drafts_dir=drafts_dir,
        renderer=_FakeRemotionRenderer(should_fail=False),
    )
    assert len(captured_ai_calls) == 1
    assert captured_ai_calls[0]["theme"] == "light"  # sabit "navy" olmamalı
    assert live_res["proof_renderer"] == "remotion"
    assert live_res["detected_light_bg"] is True
    assert len(remotion_calls) == 1
    assert remotion_calls[0]["template"].render_engine == "AgencyPosterPost"
    assert remotion_calls[0]["props"]["layout_overrides"]["logoTone"] == "dark"

    # 4) Remotion geçici hata verirse dinamik açık/koyu Pillow kompozitine güvenli düşüş yapar
    fallback_res = custom_template_service.generate_recipe_proof_preview(
        name="Beyaz Defter Fallback",
        brief_tr="Beyaz defter sayfası üzerinde sade duyuru afişi.",
        recipe=light_recipe,
        settings=live_settings,
        custom_previews_dir=previews_dir,
        ai_drafts_dir=drafts_dir,
        renderer=_FakeRemotionRenderer(should_fail=True),
    )
    assert fallback_res["proof_renderer"] == "pillow"
    assert fallback_res["detected_light_bg"] is True
    assert (previews_dir / fallback_res["preview_filename"]).is_file()

    # 5) preview-reframe sonrası da dinamik açık/koyu algılama ve Remotion/Pillow kuralı korunur
    reframed = custom_template_service.reframe_custom_template_preview(
        preview_image_path=live_res["preview_filename"],
        recipe=light_recipe,
        scale=1.1,
        offset_x=0.0,
        offset_y=0.0,
        name="Beyaz Defter Reframe",
        settings=live_settings,
        custom_previews_dir=previews_dir,
        renderer=_FakeRemotionRenderer(should_fail=False),
    )
    assert reframed["proof_renderer"] == "remotion"
    assert reframed["preview_renderer"] == "remotion"
    assert reframed["detected_light_bg"] is True
    assert mock_res["preview_renderer"] == "pillow_fallback"
    assert live_res["preview_renderer"] == "remotion"
    assert fallback_res["preview_renderer"] == "pillow_fallback"


def test_invalid_art_preset_normalized_and_never_leaks_to_ui_or_db(
    tmp_path: Path,
) -> None:
    """Geçersiz AI art_preset anahtarları (ör. scholarship_coupon_banner) asla UI/DB yanıtına sızmamalı."""
    from app.services import art_direction_service

    valid_primary_ids = {
        p["id"]
        for p in art_direction_service.list_art_direction_presets()
        if p.get("is_primary", True)
    }

    env = _build_custom_builder_env(tmp_path, copy_all_builtins=True)
    gemini_settings = env["settings"].model_copy(
        update={"llm_provider": "gemini", "gemini_api_key": "fake-key-for-unit-test"}
    )

    def _make_fake_client(preset_key: str) -> Any:
        payload = {
            "schema_version": 1,
            "format": "POST",
            "engine_mode": "ai_full_art",
            "engine_rationale_tr": "Bilet ve rozet içerikli afiş için hazır afiş motoru seçildi.",
            "headline_highlight": "yellow_strip",
            "footer_style": "centered_emblem",
            "lock_brand_palette": True,
            "style_reference_ids": [],
            "art_preset": preset_key,
            "art_direction_tr": "Modern eğitim afişi.",
            "art_direction_en": "Modern education poster.",
            "fields": [
                {
                    "name": "headline",
                    "label": "Başlık",
                    "type": "text",
                    "required": True,
                    "max_chars": 60,
                    "placeholder": "BURSLULUK SINAVI",
                }
            ],
            "sample_values": json.dumps({"headline": "BURSLULUK SINAVI"}, ensure_ascii=False),
            "overlay_defaults": {
                "overlay_style": "top_title_and_bottom",
                "include_outro": True,
                "keep_original_audio": True,
                "auto_hide_top_title": True,
                "theme_variant": "navy",
            },
        }

        class _Client:
            class _Models:
                @staticmethod
                def generate_content(**kwargs: Any) -> Any:
                    return SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))

            models = _Models()

        return _Client()

    # 1. scholarship_coupon_banner -> red_yellow_campaign (valid preset in JSON)
    draft_coupon = custom_template_service.design_template_draft(
        name="Bursluluk Kupon Afişi",
        format="POST",
        engine_preference="auto",
        brief_tr="Bilet ve ödül rozeti olan bursluluk sınavı afişi.",
        settings=gemini_settings,
        client=_make_fake_client("scholarship_coupon_banner"),
        templates_dir=env["templates_dir"],
    )
    returned_preset = draft_coupon["recipe"]["art_preset"]
    assert returned_preset != "scholarship_coupon_banner"
    assert returned_preset == "red_yellow_campaign"
    assert returned_preset in valid_primary_ids

    # 2. Tamamen alakasız anahtar -> custom_free
    draft_unknown = custom_template_service.design_template_draft(
        name="Genel Bilgilendirme",
        format="POST",
        engine_preference="auto",
        brief_tr="Genel bilgilendirme görseli.",
        settings=gemini_settings,
        client=_make_fake_client("completely_invented_style_xyz"),
        templates_dir=env["templates_dir"],
    )
    assert draft_unknown["recipe"]["art_preset"] == "custom_free"
    assert draft_unknown["recipe"]["art_preset"] in valid_primary_ids

    # 3. API preview-draft üzerinden de geçersiz art_preset normalize edilir ve preview_renderer döner
    with TestClient(env["app"]) as client:
        dirty_recipe = dict(draft_coupon["recipe"])
        dirty_recipe["art_preset"] = "scholarship_coupon_banner"
        prev_res = client.post(
            "/api/v1/templates/preview-draft",
            json={
                "name": "Bursluluk Kupon Afişi",
                "brief_tr": "Bilet ve ödül rozeti olan bursluluk sınavı afişi.",
                "recipe": dirty_recipe,
            },
        )
        assert prev_res.status_code == 200, prev_res.text
        prev_body = prev_res.json()
        assert prev_body["recipe"]["art_preset"] != "scholarship_coupon_banner"
        assert prev_body["recipe"]["art_preset"] in valid_primary_ids
        assert prev_body["preview_renderer"] == "pillow_fallback"

        # 4. Bilet/kupon/rozet brief'inde deterministik mimar varsayılan olarak ai_full_art seçer
        auto_coupon = client.post(
            "/api/v1/templates/design-draft",
            json={
                "name": "Bursluluk Bilet Duyurusu",
                "format": "POST",
                "engine_preference": "auto",
                "brief_tr": "Öğrencinin bilet tuttuğu, ödül rozeti ve kupon grafikli bursluluk afişi.",
            },
        )
        assert auto_coupon.status_code == 200, auto_coupon.text
        assert auto_coupon.json()["recipe"]["engine_mode"] == "ai_full_art"

        # 5. scholarship_exam_post çoğaltıldığında teknik havuz metni yerine kullanıcı dostu özet ve ai_full_art gelir
        dup_res = client.post("/api/v1/templates/scholarship_exam_post/duplicate")
        assert dup_res.status_code == 201, dup_res.text
        dup_tpl = dup_res.json()["template"]
        assert "havuz görseli üzerine" not in (dup_tpl["brief_tr"] or "").lower()
        assert "iskeletiyle" not in (dup_tpl["brief_tr"] or "").lower()
        assert dup_tpl["recipe"]["engine_mode"] == "ai_full_art"
        assert dup_tpl["recipe"]["art_preset"] in valid_primary_ids

        # 6. vision_layout prova hiyerarşisi tüm 5 alanı (başlık, tarih, gün, sınıf, çağrı) özetler
        vis_recipe = dict(dup_tpl["recipe"])
        vis_recipe["engine_mode"] = "vision_layout"
        vis_parsed = custom_template_service.CustomTemplateRecipe.model_validate(vis_recipe)
        hierarchy = custom_template_service._extract_proof_hierarchy(
            vis_parsed, vis_parsed.sample_values, dup_tpl["name"]
        )
        assert hierarchy["headline"] == "2027 Bursluluk ve Kabul Sınavı"
        combined_text = " ".join(
            [
                hierarchy["headline"],
                hierarchy["subtext"],
                *hierarchy["meta_lines"],
                hierarchy["cta"],
            ]
        )
        assert "16 - 17 OCAK" in combined_text
        assert "Cumartesi - Pazar" in combined_text
        assert "4, 5, 6, 7, 9, 10 ve 11. Sınıflar" in combined_text
        assert "Başvuru için Hemen Bizi Arayın!" in combined_text

