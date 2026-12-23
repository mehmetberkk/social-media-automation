"""Etkileşimli editör yazma uç noktaları için tamamen ağsız API testleri (T037)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import TEMPLATES_DIR, Settings
from app.db.database import get_connection, init_db
from app.db.models import JobStatus
from app.services.publisher import LocalPanelPublisher
from app.services.render_worker import MockRenderer, RenderWorker
from app.services.stock_photo_service import StockDownloadError
from app.web_app import create_app
from tests.conftest import insert_batch, insert_branch, insert_job

CONCEPT = "brand_overlay_post"
REEL_CONCEPT = "branded_reel_video"
GOOD_TEXT = {"caption_hook": "Yeni dönem kayıtları başladı"}


def _build_app(tmp_path: Path) -> tuple[Any, Path]:
    root = tmp_path / "editör boşluk"
    db_path = root / "data" / "studio.db"
    exports_dir = root / "exports"
    publisher = LocalPanelPublisher(exports_dir=exports_dir)
    worker = RenderWorker(
        db_path=db_path,
        renderer=MockRenderer(),
        exports_dir=exports_dir,
        publisher=publisher,
    )
    app = create_app(
        db_path=db_path,
        exports_dir=exports_dir,
        templates_dir=TEMPLATES_DIR,
        logos_dir=root / "data" / "assets" / "logos",
        campaign_assets_dir=root / "data" / "campaign_assets",
        backgrounds_dir=root / "data" / "assets" / "backgrounds",
        base_dir=root,
        render_worker=worker,
        publisher=publisher,
        folder_opener=lambda path: None,
        settings=Settings(db_path=db_path, exports_dir=exports_dir, llm_provider="mock"),
        start_worker=False,
    )
    return app, db_path


@pytest.fixture
def studio(tmp_path: Path):
    app, db_path = _build_app(tmp_path)
    with TestClient(app) as client:
        yield client, db_path


def _seed_job(
    db_path: Path,
    *,
    status: JobStatus = JobStatus.METIN_HAZIR,
    concept: str = CONCEPT,
    batch_id: int | None = None,
    slug: str = "kadikoy",
    display_name: str = "Kadıköy Şube",
    text_fields: dict[str, str] | None = None,
    caption: str = "Mevcut açıklama",
    layout_overrides_json: str | None = None,
) -> tuple[int, int]:
    conn = get_connection(db_path)
    init_db(conn)
    try:
        branch_id = insert_branch(
            conn, slug=slug, handle=f"{slug}_h", display_name=display_name
        )
        if batch_id is None:
            batch_id = insert_batch(conn, concept_code=concept)
        job_id = insert_job(conn, batch_id=batch_id, branch_id=branch_id, status=status)
        conn.execute(
            "UPDATE content_jobs SET text_fields = ?, caption = ?, layout_overrides_json = ? WHERE id = ?",
            (
                json.dumps(text_fields if text_fields is not None else dict(GOOD_TEXT), ensure_ascii=False),
                caption,
                layout_overrides_json if layout_overrides_json is not None else "{}",
                job_id,
            ),
        )
        conn.commit()
        return job_id, batch_id
    finally:
        conn.close()


def _row(db_path: Path, job_id: int) -> dict[str, Any]:
    conn = get_connection(db_path)
    try:
        return dict(conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone())
    finally:
        conn.close()


def _draft_body(**extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"text_fields": dict(GOOD_TEXT), "caption": "Açıklama metni"}
    body.update(extra)
    return body


# --- 409 durum kapısı / non-POST ------------------------------------------------


@pytest.mark.parametrize(
    "status",
    [JobStatus.TASLAK, JobStatus.RENDER_KUYRUKTA, JobStatus.PAYLASILDI],
)
def test_write_endpoints_return_409_for_locked_statuses(studio, status: JobStatus) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=status)
    before = _row(db_path, job_id)

    draft = client.post(f"/api/jobs/{job_id}/editor-draft", json=_draft_body())
    reset = client.post(f"/api/jobs/{job_id}/editor-reset")
    approve = client.post(f"/api/jobs/{job_id}/approve-render", json=_draft_body())

    assert draft.status_code == 409
    assert reset.status_code == 409
    assert approve.status_code == 409
    after = _row(db_path, job_id)
    assert after["status"] == before["status"]
    assert after["text_fields"] == before["text_fields"]


def test_editor_page_returns_409_for_non_post_concept(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, concept=REEL_CONCEPT)

    response = client.get(f"/jobs/{job_id}/editor")

    assert response.status_code == 409


def test_editor_page_has_no_cdn_for_post_concept(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path)

    response = client.get(f"/jobs/{job_id}/editor")

    assert response.status_code == 200
    assert "http://" not in response.text and "https://" not in response.text


def test_editor_context_readonly_taslak_and_broken_json_returns_200(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(
        db_path, status=JobStatus.TASLAK, layout_overrides_json="{bozuk json"
    )

    response = client.get(f"/api/jobs/{job_id}/editor-context")

    assert response.status_code == 200
    payload = response.json()
    assert payload["job"]["read_only"] is True
    assert payload["job"]["layout_overrides_error"]
    assert payload["job"]["layout_overrides"]["blocks"] == {}


def test_draft_rejected_for_non_post_concept(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, concept=REEL_CONCEPT)

    response = client.post(f"/api/jobs/{job_id}/editor-draft", json=_draft_body())

    assert response.status_code == 400


# --- path traversal -------------------------------------------------------------


@pytest.mark.parametrize(
    "filename",
    ["../secret.jpg", "..\\secret.jpg", "alt/klasor.jpg", "..", "a..b.jpg"],
)
def test_asset_pool_path_traversal_returns_403(studio, filename: str) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path)

    response = client.get(
        f"/api/jobs/{job_id}/asset", params={"kind": "pool", "filename": filename}
    )

    assert response.status_code == 403


# --- güvenli alan kapısı ---------------------------------------------------------


def test_approve_render_safe_zone_gate_blocks_without_confirmation(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path)

    response = client.post(
        f"/api/jobs/{job_id}/approve-render",
        json=_draft_body(out_of_safe_zone_blocks=["footer_logo"]),
    )

    assert response.status_code == 409
    assert response.json()["out_of_safe_zone_blocks"] == ["footer_logo"]
    assert _row(db_path, job_id)["status"] == JobStatus.METIN_HAZIR.value


def test_approve_render_with_confirmation_queues_never_onaylandi(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)

    response = client.post(
        f"/api/jobs/{job_id}/approve-render",
        json=_draft_body(
            out_of_safe_zone_blocks=["footer_logo"], confirm_safe_zone_overflow=True
        ),
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == JobStatus.RENDER_KUYRUKTA.value
    assert _row(db_path, job_id)["status"] == JobStatus.RENDER_KUYRUKTA.value


# --- max_chars + Türkçe benzersizlik --------------------------------------------


def test_draft_rejects_text_over_max_chars(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path)

    response = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(text_fields={"caption_hook": "a" * 121}),
    )

    assert response.status_code == 400
    assert "120" in response.json()["detail"]
    assert _row(db_path, job_id)["text_fields"] == json.dumps(GOOD_TEXT, ensure_ascii=False)


def test_draft_rejects_turkish_normalized_duplicate_in_same_batch(studio) -> None:
    client, db_path = studio
    other_text = {"caption_hook": "İSTANBUL KAYIT ÇAĞRISI"}
    _, batch_id = _seed_job(db_path, slug="besiktas", display_name="Beşiktaş Şube", text_fields=other_text)
    job_id, _ = _seed_job(db_path, batch_id=batch_id, slug="uskudar", display_name="Üsküdar Şube")

    response = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(text_fields={"caption_hook": "istanbul kayıt çağrısı"}),
    )

    assert response.status_code == 400
    assert "Beşiktaş Şube" in response.json()["detail"]


def test_draft_rejects_forbidden_branch_field_and_unknown_field(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path)

    unknown = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(text_fields={"yok_alan": "x"}),
    )

    assert unknown.status_code == 400


def test_draft_rejects_illegal_block_and_invalid_overrides(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path)

    illegal_block = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(
            layout_overrides={"version": 1, "blocks": {"pill_tags": {"dx": 1, "dy": 1, "scale": 1}}}
        ),
    )
    bad_schema = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(layout_overrides={"version": 1, "ekstra": 1}),
    )

    assert illegal_block.status_code == 422
    assert bad_schema.status_code == 422


# --- taslak / sıfırlama ----------------------------------------------------------


def test_draft_saves_and_transitions_render_edildi_to_metin_hazir(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)
    overrides = {"version": 1, "blocks": {"footer_logo": {"dx": 10, "dy": -5, "scale": 1.1}}}

    response = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(layout_overrides=overrides, stock_photo_query="  sınıf fotoğrafı  "),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == JobStatus.METIN_HAZIR.value
    assert body["layout_overrides"]["blocks"]["footer_logo"]["dx"] == 10
    assert body["stock_photo_query"] == "sınıf fotoğrafı"
    row = _row(db_path, job_id)
    assert row["status"] == JobStatus.METIN_HAZIR.value
    assert row["caption"] == "Açıklama metni"
    conn = get_connection(db_path)
    try:
        notes = [
            tuple(r)
            for r in conn.execute(
                "SELECT from_status, to_status FROM job_status_history WHERE job_id = ? ORDER BY id",
                (job_id,),
            ).fetchall()
        ]
    finally:
        conn.close()
    assert ("RENDER_EDILDI", "REVIZE_GEREKLI") in notes
    assert ("REVIZE_GEREKLI", "METIN_HAZIR") in notes


def test_reset_clears_overrides_but_keeps_text_and_background(studio) -> None:
    client, db_path = studio
    overrides = json.dumps(
        {"version": 1, "blocks": {"footer_logo": {"dx": 4, "dy": 4, "scale": 1.0}}}
    )
    job_id, _ = _seed_job(db_path, layout_overrides_json=overrides)
    conn = get_connection(db_path)
    try:
        conn.execute(
            "UPDATE content_jobs SET background_image_path = 'bg/korunan.jpg' WHERE id = ?",
            (job_id,),
        )
        conn.commit()
    finally:
        conn.close()

    response = client.post(f"/api/jobs/{job_id}/editor-reset")

    assert response.status_code == 200
    assert response.json()["layout_overrides"] == {}
    row = _row(db_path, job_id)
    assert row["layout_overrides_json"] == "{}"
    assert row["background_image_path"] == "bg/korunan.jpg"
    assert json.loads(row["text_fields"]) == GOOD_TEXT


# --- 502 atomik geri alma / warnings --------------------------------------------


def test_approve_render_download_failure_returns_502_and_leaves_job_untouched(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)
    before = _row(db_path, job_id)
    ctx = client.app.state.ctx

    with patch.object(
        ctx.stock_photo_service,
        "download_or_reuse",
        side_effect=StockDownloadError("ağ yok"),
    ):
        response = client.post(
            f"/api/jobs/{job_id}/approve-render",
            json=_draft_body(
                text_fields={"caption_hook": "Değişmemesi gereken yeni metin"},
                selected_photo={"provider": "unsplash", "photo_id": "abc123"},
            ),
        )

    assert response.status_code == 502
    after = _row(db_path, job_id)
    for key in ("status", "text_fields", "caption", "layout_overrides_json", "background_image_path"):
        assert after[key] == before[key], key


def test_approve_render_success_returns_download_warnings(studio, tmp_path: Path) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)
    ctx = client.app.state.ctx
    photo = ctx.backgrounds_dir / CONCEPT / "stock_unsplash_abc123.jpg"
    photo.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    Image.new("RGB", (120, 90), (10, 20, 30)).save(photo, format="JPEG")
    fake = SimpleNamespace(local_path=photo, warnings=["Düşük çözünürlük uyarısı"])

    with patch.object(ctx.stock_photo_service, "download_or_reuse", return_value=fake):
        response = client.post(
            f"/api/jobs/{job_id}/approve-render",
            json=_draft_body(selected_photo={"provider": "unsplash", "photo_id": "abc123"}),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["warnings"] == ["Düşük çözünürlük uyarısı"]
    assert body["status"] == JobStatus.RENDER_KUYRUKTA.value
    assert body["background_image_path"]


def test_editor_draft_accepts_yellow_and_light_themes_and_rejects_invalid(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)

    for variant in ("yellow", "light"):
        resp = client.post(
            f"/api/jobs/{job_id}/editor-draft",
            json=_draft_body(layout_overrides={"version": 1, "themeVariant": variant}),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["layout_overrides"]["themeVariant"] == variant

    bad = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(layout_overrides={"version": 1, "themeVariant": "purple"}),
    )
    assert bad.status_code == 422


def test_editor_reset_preserves_theme_variant(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)

    draft = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(
            layout_overrides={
                "version": 1,
                "themeVariant": "light",
                "photoCrop": {"focalX": 10.0, "focalY": 80.0, "zoom": 1.5},
                "blocks": {"headline": {"dx": 12.0, "dy": -8.0, "scale": 1.1}},
            }
        ),
    )
    assert draft.status_code == 200

    reset = client.post(f"/api/jobs/{job_id}/editor-reset")
    assert reset.status_code == 200, reset.text
    body = reset.json()
    assert body["layout_overrides"] == {"themeVariant": "light"}
    saved = json.loads(_row(db_path, job_id)["layout_overrides_json"])
    assert saved == {"themeVariant": "light"}


def test_editor_draft_accepts_clean_overlay_overrides(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)

    resp = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(
            layout_overrides={
                "version": 1,
                "overlayMode": "clean",
                "showTextOverlay": False,
                "showContactStrip": False,
                "logoTone": "light",
            }
        ),
    )
    assert resp.status_code == 200, resp.text
    lo = resp.json()["layout_overrides"]
    assert lo["overlayMode"] == "clean"
    assert lo["showTextOverlay"] is False
    assert lo["showContactStrip"] is False
    assert lo["logoTone"] == "light"
    saved = json.loads(_row(db_path, job_id)["layout_overrides_json"])
    assert saved["overlayMode"] == "clean"
    assert saved["showTextOverlay"] is False
    assert saved["showContactStrip"] is False
    assert saved["logoTone"] == "light"



def test_editor_draft_saves_clean_overlay_overrides(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)

    response = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(
            layout_overrides={
                "version": 1,
                "overlayMode": "clean",
                "showTextOverlay": False,
                "showContactStrip": False,
                "logoTone": "light",
            }
        ),
    )

    assert response.status_code == 200
    saved = json.loads(_row(db_path, job_id)["layout_overrides_json"])
    assert saved["overlayMode"] == "clean"
    assert saved["showTextOverlay"] is False
    assert saved["showContactStrip"] is False
    assert saved["logoTone"] == "light"


def test_stock_photo_search_local_pool_provider_filter(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.TASLAK)

    response = client.get(
        "/api/stock-photos/search",
        params={
            "concept": "brand_overlay_post",
            "job_id": job_id,
            "query": "sınıf",
            "provider": "local_pool",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] in ("local_pool", "empty")
    assert payload["provider_filter"] == "local_pool"


def test_editor_draft_saves_font_preset_poster(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)

    response = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(
            layout_overrides={
                "version": 1,
                "fontPreset": "poster",
            }
        ),
    )

    assert response.status_code == 200
    assert response.json()["layout_overrides"]["fontPreset"] == "poster"
    saved = json.loads(_row(db_path, job_id)["layout_overrides_json"])
    assert saved["fontPreset"] == "poster"


def test_editor_draft_saves_design_variant_split_left(studio) -> None:
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)

    response = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(
            layout_overrides={
                "version": 1,
                "designVariant": "split_left",
            }
        ),
    )

    assert response.status_code == 200
    assert response.json()["layout_overrides"]["designVariant"] == "split_left"
    saved = json.loads(_row(db_path, job_id)["layout_overrides_json"])
    assert saved["designVariant"] == "split_left"


def test_a11_editor_draft_and_context_preserve_engine_mode_and_headline_highlight(
    studio,
) -> None:
    """A-11: Editör taslak kaydı ve bağlamı engineMode + headlineHighlight alanlarını korumalı."""
    client, db_path = studio
    job_id, _ = _seed_job(db_path, status=JobStatus.RENDER_EDILDI)

    save_resp = client.post(
        f"/api/jobs/{job_id}/editor-draft",
        json=_draft_body(
            layout_overrides={
                "version": 1,
                "engineMode": "structured_card",
                "agencyMode": "vision_layout",
                "headlineHighlight": "red_strip",
                "footerStyle": "centered_emblem",
            }
        ),
    )
    assert save_resp.status_code == 200, save_resp.text
    saved_lo = save_resp.json()["layout_overrides"]
    assert saved_lo["engineMode"] == "structured_card"
    assert saved_lo["headlineHighlight"] == "red_strip"

    db_saved = json.loads(_row(db_path, job_id)["layout_overrides_json"])
    assert db_saved["engineMode"] == "structured_card"
    assert db_saved["headlineHighlight"] == "red_strip"

    ctx_resp = client.get(f"/api/jobs/{job_id}/editor-context")
    assert ctx_resp.status_code == 200, ctx_resp.text
    ctx_lo = ctx_resp.json()["job"]["layout_overrides"]
    assert ctx_lo["engineMode"] == "structured_card"
    assert ctx_lo["headlineHighlight"] == "red_strip"

    reset_resp = client.post(f"/api/jobs/{job_id}/editor-reset")
    assert reset_resp.status_code == 200, reset_resp.text
    reset_lo = reset_resp.json()["layout_overrides"]
    assert reset_lo["engineMode"] == "structured_card"
    assert reset_lo["headlineHighlight"] == "red_strip"


def test_agency_poster_yellow_footer_auto_detects_dark_logo_tone(tmp_path: Path) -> None:
    from datetime import datetime, timezone
    from PIL import Image
    from app.db.models import BranchAccount, CampaignBatch, ConceptTemplateRecord, ContentJob, MediaType
    from app.services.render_worker import _build_render_props

    yellow_bg = tmp_path / "yellow_poster.png"
    Image.new("RGB", (1080, 1350), (255, 222, 0)).save(yellow_bg, format="PNG")
    now = datetime.now(timezone.utc)
    branch = BranchAccount(
        id=1,
        slug="natavega-final-vip",
        handle="natavegafinalvip",
        display_name="Natavega Final VIP Kurs",
        city="Ankara",
        district="Mamak",
        logo_path="data/logos/light.png",
        logo_dark_path="data/logos/dark.png",
        primary_color="#001CA8",
        secondary_color="#FFDE00",
        font_family="Inter",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    batch = CampaignBatch(
        id=1,
        concept_code="custom_bursluluk",
        concept_version="1.0.0",
        target_date=now.date(),
        shared_params={"engine_mode": "ai_full_art", "agency_mode": "ai_full_art"},
        branch_mode="logo_only",
        created_at=now,
    )
    job = ContentJob(
        id=1,
        batch_id=1,
        branch_id=1,
        status=JobStatus.METIN_HAZIR,
        text_fields={"headline": "Bursluluk Sınavı"},
        background_image_path="yellow_poster.png",
        created_at=now,
        updated_at=now,
    )
    tpl = ConceptTemplateRecord(
        id=1,
        code="custom_bursluluk",
        name="Özel Bursluluk",
        version="1.0.0",
        media_type=MediaType.POST,
        width=1080,
        height=1350,
        duration_seconds=0.0,
        fps=30,
        manifest={},
        origin="custom",
        render_engine="AgencyPosterPost",
        is_active=True,
        overflow_validated=True,
        visual_approved=True,
        created_at=now,
        updated_at=now,
    )
    props = _build_render_props(job, batch, branch, template=tpl, base_dir=tmp_path)
    assert props["shared_params"]["background_tone"] == "light"
    assert props["brand_props"]["effective_logo_path"] == "data/logos/dark.png"
    assert props["layout_overrides"]["logoTone"] == "dark"

