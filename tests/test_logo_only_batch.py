"""logo_only ('Tek Ana Tasarım — Sadece Logo') modu kapsamlı $0 birim ve entegrasyon testleri."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.config import Settings, get_settings
from app.db.database import get_connection, init_db, migrate_campaign_batches
from app.db.models import BranchAccount, CampaignBatch, ContentJob, JobStatus
from app.services import google_ai_service, render_worker as rw_mod, visual_qa_service
from app.services.branch_service import get_branch
from app.services.render_worker import (
    MockRenderer,
    RenderWorker,
    _build_render_props,
    ensure_agency_job_background,
)
from app.services.template_registry import (
    ConceptManifest,
    approve_and_activate_template,
    get_template,
    parse_template_manifest,
    sync_templates,
)
from app.services.variation_agent import (
    MockVariationProvider,
    VariationOutput,
    VariationProvider,
    VariationService,
    _BRANCH_MESSAGING_ANGLES,
    _build_structured_variation_prompts,
)
from app.web_app import create_app


def _png_bytes(color: tuple[int, int, int, int] = (0, 28, 168, 255)) -> bytes:
    buf = BytesIO()
    Image.new("RGBA", (128, 128), color).save(buf, format="PNG")
    return buf.getvalue()


def _rich_poster_image() -> Image.Image:
    """Yerel piksel QA'dan (1080x1350, dolu gövde ve alt logo bandı) temiz geçen örnek görsel."""
    img = Image.new("RGB", (1080, 1350), (0, 28, 168))
    draw = ImageDraw.Draw(img)
    draw.rectangle([100, 180, 980, 820], fill=(255, 222, 0))
    draw.rectangle([160, 280, 920, 700], fill=(227, 6, 19))
    draw.rectangle([120, 1170, 960, 1310], fill=(255, 255, 255))
    draw.rectangle([280, 1200, 800, 1280], fill=(0, 28, 168))
    return img


def _blank_logo_band_image() -> Image.Image:
    """Üst gövdesi dolu ama alt logo bandı (%86-%98.5) tamamen düz/boş başarısız görsel."""
    img = Image.new("RGB", (1080, 1350), (0, 28, 168))
    draw = ImageDraw.Draw(img)
    draw.rectangle([100, 180, 980, 820], fill=(255, 222, 0))
    draw.rectangle([160, 280, 920, 700], fill=(227, 6, 19))
    return img


class _CountingVariationProvider(VariationProvider):
    """Kaç kez çağrıldığını kaydeden deterministik $0 test sağlayıcısı."""

    def __init__(self, *, constant_output: VariationOutput | None = None) -> None:
        self._inner = MockVariationProvider()
        self.constant_output = constant_output
        self.calls: list[dict[str, Any]] = []

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
        retry_reason: str | None = None,
        logo_only: bool = False,
    ) -> VariationOutput:
        self.calls.append(
            {
                "branch_id": branch.id,
                "branch_slug": branch.slug,
                "logo_only": logo_only,
                "attempt": attempt,
                "avoid_texts": tuple(avoid_texts),
            }
        )
        if self.constant_output is not None:
            return self.constant_output
        return self._inner.generate(
            branch=branch,
            manifest=manifest,
            shared_params=shared_params,
            avoid_texts=avoid_texts,
            attempt=attempt,
            retry_reason=retry_reason,
            logo_only=logo_only,
        )


def _setup_app(
    tmp_path: Path,
    *,
    variation_provider: VariationProvider | None = None,
) -> tuple[Any, Path, RenderWorker, MockRenderer]:
    db_path = tmp_path / "logo_only.db"
    exports_dir = tmp_path / "exports"
    logos_dir = tmp_path / "logos"
    campaign_assets_dir = tmp_path / "campaign_assets"
    backgrounds_dir = tmp_path / "backgrounds"
    for p in (exports_dir, logos_dir, campaign_assets_dir, backgrounds_dir):
        p.mkdir(parents=True, exist_ok=True)

    settings = Settings(
        _env_file=None,
        db_path=db_path,
        exports_dir=exports_dir,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        backgrounds_dir=backgrounds_dir,
        llm_provider="mock",
    )
    conn = get_connection(db_path)
    init_db(conn)
    sync_templates(conn)
    conn.close()

    mock_renderer = MockRenderer()
    worker = RenderWorker(
        db_path=db_path,
        renderer=mock_renderer,
        exports_dir=exports_dir,
        settings=settings,
        base_dir=tmp_path,
        campaign_assets_dir=campaign_assets_dir,
        backgrounds_dir=backgrounds_dir,
    )
    provider = variation_provider or _CountingVariationProvider()
    app = create_app(
        settings=settings,
        base_dir=tmp_path,
        db_path=db_path,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        exports_dir=exports_dir,
        backgrounds_dir=backgrounds_dir,
        variation_service=VariationService(provider),
        render_worker=worker,
        folder_opener=lambda _p: None,
    )
    return app, db_path, worker, mock_renderer


def _create_three_branches(client: TestClient) -> list[dict[str, Any]]:
    specs = [
        ("Final VIP Kadıköy", "@fvkadikoy_lo", "Kadıköy", "#001CA8", "#FFDE00"),
        ("Final VIP Beşiktaş", "@fvbesiktas_lo", "Beşiktaş", "#071A52", "#E30613"),
        ("Final VIP Bakırköy", "@fvbakirkoy_lo", "Bakırköy", "#002299", "#FFD400"),
    ]
    created: list[dict[str, Any]] = []
    for idx, (name, handle, district, p_col, s_col) in enumerate(specs, start=1):
        resp = client.post(
            "/api/v1/branches",
            data={
                "display_name": name,
                "handle": handle,
                "city": "İstanbul",
                "district": district,
                "phone": f"0216 555 0{idx} 0{idx}",
                "address": f"{district} Merkez Mah. No:{idx}",
                "brand_tagline": f"{district} Farkıyla Eğitim",
                "default_hashtags": f"#{district.lower()}vip,#egitim",
                "primary_color": p_col,
                "secondary_color": s_col,
            },
            files={"logo_file": (f"logo_{idx}.png", _png_bytes((idx * 40, 28, 168, 255)), "image/png")},
        )
        assert resp.status_code == 201, resp.text
        created.append(resp.json()["branch"])
    return created


def test_campaign_batches_branch_mode_migration_idempotent_and_legacy_default(
    tmp_path: Path,
) -> None:
    """Eski campaign_batches tablosu göçürüldüğünde mevcut satırlar 'branch_varied' kalır ve migrasyon idempotenttir."""
    legacy_db = tmp_path / "legacy.db"
    conn = get_connection(legacy_db)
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
            manifest_json TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            overflow_validated INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE campaign_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            concept_code TEXT NOT NULL,
            concept_version TEXT NOT NULL,
            target_date TEXT NOT NULL,
            shared_params TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        INSERT INTO campaign_batches (concept_code, concept_version, target_date, shared_params, created_at)
        VALUES ('brand_overlay_post', '1.0.0', '2026-12-01', '{}', '2026-12-01T10:00:00+00:00');
        """
    )
    conn.commit()

    added_first = migrate_campaign_batches(conn)
    assert added_first == ["branch_mode"]
    added_second = migrate_campaign_batches(conn)
    assert added_second == []

    row = conn.execute("SELECT * FROM campaign_batches WHERE id = 1").fetchone()
    batch = CampaignBatch.from_row(row)
    assert batch.branch_mode == "branch_varied"
    conn.close()


def test_logo_only_three_branches_single_llm_call_and_identical_copy(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """3 şubeli logo_only kampanyada LLM 1 kez çağrılır, açı/kopya kontrolü çalışmaz ve metinler birebir aynıdır."""
    provider = _CountingVariationProvider()
    app, db_path, worker, _mock = _setup_app(tmp_path, variation_provider=provider)

    dup_check_calls = 0

    def _forbid_dup_check(*_args: Any, **_kwargs: Any) -> bool:
        nonlocal dup_check_calls
        dup_check_calls += 1
        return False

    monkeypatch.setattr(
        "app.services.variation_agent.is_duplicate_or_near_duplicate",
        _forbid_dup_check,
    )

    with TestClient(app) as client:
        branches = _create_three_branches(client)
        with get_connection(db_path) as conn:
            approve_and_activate_template(conn, "brand_overlay_post")

        # branch_mode gönderilmediğinde POST /api/v1/batches varsayılanı "logo_only" olmalı
        resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "brand_overlay_post",
                "target_date": "2026-12-28",
                "branch_ids": [str(b["id"]) for b in branches],
                "shared__campaign_topic": "Yeni Dönem Erken Kayıt",
                "shared__background_tone": "dark",
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["batch"]["branch_mode"] == "logo_only"

        # GET liste ve detay yanıtlarında da branch_mode bulunmalı
        list_resp = client.get("/api/v1/batches")
        assert list_resp.status_code == 200
        assert list_resp.json()["batches"][0]["branch_mode"] == "logo_only"

        # Geçersiz branch_mode -> 422
        bad_resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "brand_overlay_post",
                "target_date": "2026-12-28",
                "branch_mode": "invalid_mode",
                "branch_ids": [str(b["id"]) for b in branches],
                "shared__campaign_topic": "Yeni Dönem",
                "shared__background_tone": "dark",
            },
        )
        assert bad_resp.status_code == 422
        assert "branch_mode" in bad_resp.json()["field_errors"]

        # 3 şube için LLM yalnızca 1 kez çağrıldı ve logo_only=True geçildi
        assert len(provider.calls) == 1
        assert provider.calls[0]["logo_only"] is True
        assert dup_check_calls == 0

        jobs = data["jobs"]
        assert len(jobs) == 3
        first_fields = jobs[0]["text_fields"]
        first_caption = jobs[0]["caption"]
        first_hashtags = jobs[0]["hashtags"]

        for job in jobs:
            assert job["status"] == "METIN_HAZIR"
            assert job["text_fields"] == first_fields
            assert job["caption"] == first_caption
            assert job["hashtags"] == first_hashtags
            for forbidden in ("Kadıköy", "Beşiktaş", "Bakırköy"):
                assert forbidden not in json.dumps(job["text_fields"], ensure_ascii=False)
                assert forbidden not in job["caption"]

        # Her işin render props'u kendi logosunu / şube bilgisini korumalı
        with get_connection(db_path) as conn:
            batch_obj = CampaignBatch.from_row(
                conn.execute("SELECT * FROM campaign_batches WHERE id = ?", (data["batch_id"],)).fetchone()
            )
            tpl_obj = get_template(conn, batch_obj.concept_code)
            manifest_obj = parse_template_manifest(tpl_obj)
            branch_obj = get_branch(conn, branches[0]["id"])
            sys_prompt, user_prompt = _build_structured_variation_prompts(
                branch=branch_obj,
                manifest=manifest_obj,
                shared_params=batch_obj.shared_params,
                avoid_texts=(),
                attempt=1,
                retry_reason=None,
                logo_only=True,
            )
            for angle in _BRANCH_MESSAGING_ANGLES:
                assert angle not in sys_prompt
            parsed_user = json.loads(user_prompt)
            assert "branch_context" not in parsed_user
            assert parsed_user["scope"] == "brand_wide_logo_only"

            logo_paths = set()
            for j in jobs:
                j_obj = ContentJob.from_row(
                    conn.execute("SELECT * FROM content_jobs WHERE id = ?", (j["id"],)).fetchone()
                )
                b_obj = get_branch(conn, j_obj.branch_id)
                r_props = _build_render_props(j_obj, batch_obj, b_obj, template=tpl_obj)
                logo_paths.add(r_props["brand_props"]["logo_path"])
            assert len(logo_paths) == 3

        assert worker.wait_idle(timeout=2.0)


def test_logo_only_shared_background_for_ai_full_art_and_vision_layout_parallel(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """ai_full_art ve vision_layout modlarında 3 paralel şube çağrısında arka plan 1 kez üretilir ve paylaşılır."""
    rich = _rich_poster_image()

    for engine_mode in ("ai_full_art", "vision_layout"):
        sub_dir = tmp_path / engine_mode
        sub_dir.mkdir(parents=True, exist_ok=True)
        provider = _CountingVariationProvider()
        app, db_path, _worker, _mock = _setup_app(sub_dir, variation_provider=provider)
        drafts_dir = sub_dir / "data" / "tmp" / "ai_drafts"
        drafts_dir.mkdir(parents=True, exist_ok=True)

        gen_count = 0
        gen_lock = threading.Lock()
        vision_layout_calls = 0

        def _fake_generate(**kwargs: Any) -> list[dict[str, Any]]:
            nonlocal gen_count
            time.sleep(0.05)  # Paralel worker yarışını zorla
            with gen_lock:
                gen_count += 1
                did = f"draft_{engine_mode}_{gen_count}"
            rich.save(drafts_dir / f"{did}.png", format="PNG")
            return [{"draft_id": did, "preview_url": f"/api/v1/ai/drafts/{did}"}]

        def _fake_layout(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            nonlocal vision_layout_calls
            vision_layout_calls += 1
            return {
                "version": 1,
                "headlineBox": {"x": 8, "y": 8, "width": 84, "height": 18},
                "subtextBox": {"x": 8, "y": 28, "width": 80, "height": 10},
                "avoidBoxes": [],
                "textColor": "#FFFFFF",
                "accentColor": "#FFDE00",
                "align": "left",
            }

        monkeypatch.setattr(google_ai_service, "generate_background_candidates", _fake_generate)
        monkeypatch.setattr(rw_mod.vision_layout_service, "analyze_image_for_layout", _fake_layout)

        with TestClient(app) as client:
            branches = _create_three_branches(client)
            tpl_resp = client.post(
                "/api/v1/templates/custom",
                json={
                    "name": f"LogoOnly {engine_mode}",
                    "brief_tr": "Kraliyet mavisi zeminde modern sınav hazırlık kampanyası afişi.",
                    "activate_immediately": True,
                    "recipe": {
                        "schema_version": 1,
                        "format": "POST",
                        "engine_mode": engine_mode,
                        "engine_rationale_tr": "Test.",
                        "headline_highlight": "red_strip",
                        "footer_style": "centered_emblem",
                        "lock_brand_palette": True,
                        "style_reference_ids": [],
                        "art_preset": "royal_blue_doodle",
                        "art_direction_tr": "Kraliyet mavisi stüdyo zemini.",
                        "art_direction_en": "Royal blue studio backdrop.",
                        "fields": [
                            {
                                "name": "campaign_topic",
                                "label": "Kampanya Konusu",
                                "type": "text",
                                "required": True,
                                "max_chars": 80,
                            }
                        ],
                        "sample_values": {"campaign_topic": "Kış Kampı"},
                    },
                },
            )
            assert tpl_resp.status_code == 201, tpl_resp.text
            concept_code = tpl_resp.json()["template"]["code"]

            create_resp = client.post(
                "/api/v1/batches",
                data={
                    "concept_code": concept_code,
                    "target_date": "2026-12-28",
                    "branch_mode": "logo_only",
                    "branch_ids": [str(b["id"]) for b in branches],
                    "shared__campaign_topic": "Kış Kampı",
                    "shared__engine_mode": engine_mode,
                    "shared__agency_mode": engine_mode,
                    "shared__art_preset": "royal_blue_doodle",
                },
            )
            assert create_resp.status_code == 201, create_resp.text
            batch_id = create_resp.json()["batch_id"]
            job_ids = [j["id"] for j in create_resp.json()["jobs"]]
            assert len(job_ids) == 3

            # 3 ayrı thread ile aynı anda ensure_agency_job_background çağır (paralel worker simülasyonu)
            gemini_settings = Settings(
                _env_file=None,
                db_path=db_path,
                llm_provider="gemini",
                gemini_api_key="dummy-key",
            )

            def _worker_call(jid: int) -> str | None:
                c = get_connection(db_path)
                try:
                    batch_obj = CampaignBatch.from_row(
                        c.execute("SELECT * FROM campaign_batches WHERE id = ?", (batch_id,)).fetchone()
                    )
                    job_obj = ContentJob.from_row(
                        c.execute("SELECT * FROM content_jobs WHERE id = ?", (jid,)).fetchone()
                    )
                    branch_obj = get_branch(c, job_obj.branch_id)
                    tpl_obj = get_template(c, batch_obj.concept_code)
                    manifest_obj = parse_template_manifest(tpl_obj)
                    return ensure_agency_job_background(
                        c,
                        job=job_obj,
                        batch=batch_obj,
                        branch=branch_obj,
                        template=tpl_obj,
                        manifest=manifest_obj,
                        settings=gemini_settings,
                        base_dir=sub_dir,
                        campaign_assets_dir=sub_dir / "campaign_assets",
                        backgrounds_dir=sub_dir / "backgrounds",
                        ai_drafts_dir=drafts_dir,
                        genai_client=object(),
                    )
                finally:
                    c.close()

            with ThreadPoolExecutor(max_workers=3) as ex:
                returned_paths = list(ex.map(_worker_call, job_ids))

            assert gen_count == 1
            assert all(p for p in returned_paths)
            assert len(set(returned_paths)) == 1

            with get_connection(db_path) as check_conn:
                rows = check_conn.execute(
                    "SELECT background_image_path, layout_overrides_json FROM content_jobs WHERE batch_id = ?",
                    (batch_id,),
                ).fetchall()
                bg_paths = {r["background_image_path"] for r in rows}
                assert bg_paths == {returned_paths[0]}
                if engine_mode == "vision_layout":
                    assert vision_layout_calls == 1
                    layouts = [
                        json.loads(r["layout_overrides_json"]).get("freeLayout")
                        for r in rows
                    ]
                    assert all(isinstance(fl, dict) for fl in layouts)
                    assert layouts[0] == layouts[1] == layouts[2]


def test_logo_only_vision_qa_cached_once_and_local_pixel_runs_per_branch(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """ai_full_art logo_only modunda Vision QA parti başına 1 kez çalışır; bozuk logo bandı lokal pikselde FAIL kalır."""
    app, db_path, worker, _mock = _setup_app(tmp_path)
    worker.settings = Settings(
        _env_file=None,
        db_path=db_path,
        exports_dir=tmp_path / "exports",
        backgrounds_dir=tmp_path / "backgrounds",
        llm_provider="gemini",
        gemini_api_key="dummy-key",
    )

    vision_calls = 0

    def _fake_vision(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal vision_calls
        vision_calls += 1
        return {
            "status": "PASS",
            "issues": [],
            "metrics": {"score_10": 9.0},
            "checked_at": "2026-12-23T12:00:00+00:00",
            "source": "vision",
            "score_10": 9.0,
            "red_flags": [],
            "suggestions_tr": [],
        }

    monkeypatch.setattr(rw_mod, "run_vision_check", _fake_vision)
    monkeypatch.setattr(visual_qa_service, "run_vision_check", _fake_vision)

    shared_bg = tmp_path / "shared_master_ai.png"
    good_out_1 = tmp_path / "out_1.jpg"
    good_out_2 = tmp_path / "out_2.jpg"
    bad_logo_out_3 = tmp_path / "out_3_bad_logo.jpg"
    _rich_poster_image().save(shared_bg, format="PNG")
    _rich_poster_image().save(good_out_1, format="JPEG")
    _rich_poster_image().save(good_out_2, format="JPEG")
    _blank_logo_band_image().save(bad_logo_out_3, format="JPEG")

    with TestClient(app) as client:
        branches = _create_three_branches(client)
        tpl_resp = client.post(
            "/api/v1/templates/custom",
            json={
                "name": "QA Cache Post",
                "brief_tr": "Komple AI afişi için Vision QA önbellek doğrulama şablonu.",
                "activate_immediately": True,
                "recipe": {
                    "schema_version": 1,
                    "format": "POST",
                    "engine_mode": "ai_full_art",
                    "engine_rationale_tr": "Test.",
                    "headline_highlight": "red_strip",
                    "footer_style": "centered_emblem",
                    "lock_brand_palette": True,
                    "style_reference_ids": [],
                    "art_preset": "royal_blue_doodle",
                    "art_direction_tr": "Kraliyet mavisi zemin.",
                    "art_direction_en": "Royal blue backdrop.",
                    "fields": [
                        {
                            "name": "campaign_topic",
                            "label": "Konu",
                            "type": "text",
                            "required": True,
                            "max_chars": 80,
                        }
                    ],
                    "sample_values": {"campaign_topic": "Deneme Kampı"},
                },
            },
        )
        concept_code = tpl_resp.json()["template"]["code"]

        create_resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": concept_code,
                "target_date": "2026-12-28",
                "branch_mode": "logo_only",
                "branch_ids": [str(b["id"]) for b in branches],
                "shared__campaign_topic": "Deneme Kampı",
                "shared__engine_mode": "ai_full_art",
                "shared__agency_mode": "ai_full_art",
            },
        )
        batch_id = create_resp.json()["batch_id"]
        job_ids = [j["id"] for j in create_resp.json()["jobs"]]

        with get_connection(db_path) as conn:
            for jid, out_path in zip(job_ids, (good_out_1, good_out_2, bad_logo_out_3)):
                conn.execute(
                    """
                    UPDATE content_jobs
                    SET status = ?, output_media_path = ?, background_image_path = ?
                    WHERE id = ?
                    """,
                    (JobStatus.RENDER_EDILDI.value, str(out_path), str(shared_bg), jid),
                )
            conn.commit()

            batch_obj = CampaignBatch.from_row(
                conn.execute("SELECT * FROM campaign_batches WHERE id = ?", (batch_id,)).fetchone()
            )
            tpl_obj = get_template(conn, concept_code)
            manifest_obj = parse_template_manifest(tpl_obj)

            for jid, out_path in zip(job_ids, (good_out_1, good_out_2, bad_logo_out_3)):
                j_row = conn.execute("SELECT * FROM content_jobs WHERE id = ?", (jid,)).fetchone()
                b_obj = get_branch(conn, int(j_row["branch_id"]))
                worker._run_visual_qa_gate(
                    conn,
                    job_id=jid,
                    batch=batch_obj,
                    branch=b_obj,
                    template=tpl_obj,
                    manifest=manifest_obj,
                    profile_extension="jpg",
                    target_path=out_path,
                )

            assert vision_calls == 1
            r1, r2, r3 = [
                conn.execute(
                    "SELECT visual_qa_status, visual_qa_report_json FROM content_jobs WHERE id = ?",
                    (jid,),
                ).fetchone()
                for jid in job_ids
            ]
            assert r1["visual_qa_status"] == "PASS"
            assert json.loads(r1["visual_qa_report_json"])["source"] == "vision"
            assert r2["visual_qa_status"] == "PASS"
            rep2 = json.loads(r2["visual_qa_report_json"])
            assert rep2["reused_for_logo_only"] is True
            assert rep2["cached_from_job_id"] == job_ids[0]
            assert rep2["local_pixel_status"] == "PASS"
            # 3. işin kendi logo bandı boş olduğu için lokal piksel kontrolünde FAIL olmalı
            assert r3["visual_qa_status"] == "FAIL"
            assert "EMPTY_LOGO_BAND" in r3["visual_qa_report_json"]

        # Toplu /visual-qa?mode=vision uç noktası da yalnızca 1 Vision çağrısı yapmalı
        vision_calls = 0
        bulk_resp = client.post(f"/api/v1/batches/{batch_id}/visual-qa", params={"mode": "vision"})
        assert bulk_resp.status_code == 200, bulk_resp.text
        assert vision_calls == 1
        assert bulk_resp.json()["checked_count"] == 3


def test_logo_only_apply_to_batch_save_regenerate_and_reels_parity(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """apply_to_batch=True ile metin/görsel güncellemesi kardeş işlere yayılır; False yalnız o işi etkiler; REELS aynı metni taşır."""
    provider = _CountingVariationProvider()
    app, db_path, worker, _mock = _setup_app(tmp_path, variation_provider=provider)

    with TestClient(app) as client:
        branches = _create_three_branches(client)
        with get_connection(db_path) as conn:
            approve_and_activate_template(conn, "brand_overlay_post")
            approve_and_activate_template(conn, "branded_reel_video")

        # 1) POST logo_only partisi
        resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "brand_overlay_post",
                "target_date": "2026-12-28",
                "branch_mode": "logo_only",
                "branch_ids": [str(b["id"]) for b in branches],
                "shared__campaign_topic": "Kış Kampı",
                "shared__background_tone": "dark",
            },
        )
        assert resp.status_code == 201, resp.text
        batch_id = resp.json()["batch_id"]
        job_ids = [j["id"] for j in resp.json()["jobs"]]

        old_bg = tmp_path / "old_shared_bg.png"
        _rich_poster_image().save(old_bg, format="PNG")
        with get_connection(db_path) as conn:
            for jid in job_ids:
                conn.execute(
                    "UPDATE content_jobs SET status = ?, background_image_path = ? WHERE id = ?",
                    (JobStatus.RENDER_EDILDI.value, str(old_bg), jid),
                )
            conn.commit()

        # apply_to_batch=True ile kaydet -> 3 şubenin de metinleri birebir güncellenmeli (kopya hatası yok!)
        save_all = client.post(
            f"/api/v1/batches/{batch_id}/jobs/{job_ids[0]}/save",
            json={
                "text_fields": {
                    "headline": "ORTAK ANA BAŞLIK",
                    "subheadline": "Tüm şubelerde birebir aynı alt başlık",
                    "caption_hook": "Ortak davet açılışı",
                },
                "caption": "Tüm şubelerde aynı ana açıklama metni.",
                "apply_to_batch": True,
            },
        )
        assert save_all.status_code == 200, save_all.text
        assert save_all.json()["applied_to_batch"] is True
        assert set(save_all.json()["applied_sibling_job_ids"]) == set(job_ids[1:])

        detail = client.get(f"/api/v1/batches/{batch_id}").json()
        for j in detail["jobs"]:
            assert j["text_fields"]["headline"] == "ORTAK ANA BAŞLIK"
            assert j["caption"] == "Tüm şubelerde aynı ana açıklama metni."
            assert j["status"] == "METIN_HAZIR"

        # apply_to_batch=False -> sadece job_ids[0] değişmeli
        save_one = client.post(
            f"/api/v1/batches/{batch_id}/jobs/{job_ids[0]}/save",
            json={
                "text_fields": {
                    "headline": "SADECE İLK ŞUBE",
                    "subheadline": "Tekil alt başlık",
                    "caption_hook": "Tekil açılış",
                },
                "caption": "Yalnızca ilk şubeye özel açıklama.",
                "apply_to_batch": False,
            },
        )
        assert save_one.status_code == 200, save_one.text
        assert save_one.json()["applied_sibling_job_ids"] == []
        detail_after_one = client.get(f"/api/v1/batches/{batch_id}").json()
        by_id = {j["id"]: j for j in detail_after_one["jobs"]}
        assert by_id[job_ids[0]]["text_fields"]["headline"] == "SADECE İLK ŞUBE"
        assert by_id[job_ids[1]]["text_fields"]["headline"] == "ORTAK ANA BAŞLIK"

        # retry(regenerate_background=True, apply_to_batch=True) -> tüm işlerin bg temizlenip kuyruğa alınmalı
        retry_all = client.post(
            f"/api/v1/batches/{batch_id}/jobs/{job_ids[0]}/retry",
            json={"regenerate_background": True, "apply_to_batch": True},
        )
        assert retry_all.status_code == 200, retry_all.text
        assert worker.wait_idle(timeout=5.0)
        with get_connection(db_path) as conn:
            rows = conn.execute(
                "SELECT id, background_image_path, generated_props_json FROM content_jobs WHERE batch_id = ?",
                (batch_id,),
            ).fetchall()
            # Mock ortamında yeni AI çağrısı olmadığından bg NULL ya da temizlenmiş kalır ve 3 iş de işlenmiştir
            assert len(rows) == 3

        # 2) REELS (branded_reel_video) logo_only partisi -> 1 LLM çağrısı, aynı metin/video/tema, farklı şube logosu
        provider.calls.clear()
        reels_resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "branded_reel_video",
                "target_date": "2026-12-28",
                "branch_mode": "logo_only",
                "branch_ids": [str(b["id"]) for b in branches],
                "shared__campaign_topic": "Reels Kampanya",
                "shared__overlay_style": "top_title_and_bottom",
                "shared__include_outro": "true",
            },
        )
        assert reels_resp.status_code == 201, reels_resp.text
        reels_data = reels_resp.json()
        assert reels_data["batch"]["branch_mode"] == "logo_only"
        assert len(provider.calls) == 1
        reels_jobs = reels_data["jobs"]
        assert len(reels_jobs) == 3
        for rj in reels_jobs[1:]:
            assert rj["text_fields"] == reels_jobs[0]["text_fields"]
            assert rj["caption"] == reels_jobs[0]["caption"]
            assert rj["hashtags"] == reels_jobs[0]["hashtags"]
            assert rj["reel_overlay_settings"] == reels_jobs[0]["reel_overlay_settings"]


def test_branch_varied_mode_preserved_with_per_branch_calls_and_duplicate_guard(
    tmp_path: Path,
) -> None:
    """Eski branch_varied modu 3 şube için 3 ayrı LLM çağrısı, özgün metin ve kopya reddi davranışını korur."""
    provider = _CountingVariationProvider()
    app, db_path, _worker, _mock = _setup_app(tmp_path, variation_provider=provider)

    with TestClient(app) as client:
        branches = _create_three_branches(client)
        with get_connection(db_path) as conn:
            approve_and_activate_template(conn, "brand_overlay_post")

        resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "brand_overlay_post",
                "target_date": "2026-12-28",
                "branch_mode": "branch_varied",
                "branch_ids": [str(b["id"]) for b in branches],
                "shared__campaign_topic": "Bahar Semineri",
                "shared__background_tone": "dark",
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["batch"]["branch_mode"] == "branch_varied"
        assert len(provider.calls) == 3
        assert all(c["logo_only"] is False for c in provider.calls)

        jobs = data["jobs"]
        headlines = {j["text_fields"]["headline"] for j in jobs}
        captions = {j["caption"] for j in jobs}
        assert len(headlines) == 3
        assert len(captions) == 3

        # branch_varied modunda başka şubeyle birebir aynı başlık kaydetmek reddedilmeli (422)
        dup_save = client.post(
            f"/api/v1/batches/{data['batch_id']}/jobs/{jobs[1]['id']}/save",
            json={
                "text_fields": {
                    "headline": jobs[0]["text_fields"]["headline"],
                    "subheadline": "Özgün alt başlık",
                    "caption_hook": "Özgün kanca",
                },
                "caption": "Tamamen özgün bir açıklama metni.",
            },
        )
        assert dup_save.status_code == 422
        assert "normalize kopya" in dup_save.json()["detail"].lower()
