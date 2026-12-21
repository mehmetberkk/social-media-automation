"""Parti 5 FastAPI rotaları, HTMX akışları ve 4 tek-tık kart aksiyonu testleri."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import TEMPLATES_DIR, Settings
from app.db.database import get_connection, init_db
from app.db.models import BranchAccount, ContentJob, JobStatus
from app.services.branch_service import BranchCreateInput, create_branch
from app.services.publisher import LocalPanelPublisher
from app.services.render_worker import MockRenderer, RenderWorker
from app.services.template_registry import ConceptManifest
from app.services.variation_agent import (
    MockVariationProvider,
    VariationOutput,
    VariationProvider,
    VariationService,
)
from app.web_app import create_app


class _DuplicateVariationProvider(VariationProvider):
    """Tüm şubelere aynı metni döndürerek kopya çakışmasını tetikleyen sahte sağlayıcı."""

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
    ) -> VariationOutput:
        fields = {spec.name: "Sabit Ortak Metin" for spec in manifest.text_fields}
        return VariationOutput(
            text_fields=fields,
            caption_body="Tüm şubeler için birebir aynı açıklama metni.",
            hashtags=["#ortak"],
        )


class _FailingVariationProvider(VariationProvider):
    """LLM erişilemez/hata durumunu simüle eden sağlayıcı."""

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
    ) -> VariationOutput:
        raise ConnectionError("LLM erişilemiyor")


def _build_test_studio(
    tmp_path: Path,
    *,
    variation_provider: VariationProvider | None = None,
    failing_branch_ids: set[int] | None = None,
) -> tuple[Any, dict[str, Any]]:
    root = tmp_path / "studio boşluk"
    db_path = root / "data" / "studio.db"
    exports_dir = root / "exports"
    logos_dir = root / "data" / "assets" / "logos"
    campaign_assets_dir = root / "data" / "campaign_assets"
    opened_paths: list[Path] = []

    publisher = LocalPanelPublisher(exports_dir=exports_dir)
    renderer = MockRenderer(failing_branch_ids=failing_branch_ids)
    worker = RenderWorker(
        db_path=db_path,
        renderer=renderer,
        exports_dir=exports_dir,
        publisher=publisher,
    )
    variation_service = VariationService(variation_provider or MockVariationProvider())
    settings = Settings(db_path=db_path, exports_dir=exports_dir, llm_provider="mock")

    app = create_app(
        db_path=db_path,
        exports_dir=exports_dir,
        templates_dir=TEMPLATES_DIR,
        logos_dir=logos_dir,
        campaign_assets_dir=campaign_assets_dir,
        base_dir=root,
        variation_service=variation_service,
        render_worker=worker,
        publisher=publisher,
        folder_opener=lambda path: opened_paths.append(path),
        settings=settings,
        start_worker=True,
    )
    env = {
        "root": root,
        "db_path": db_path,
        "exports_dir": exports_dir,
        "logos_dir": logos_dir,
        "campaign_assets_dir": campaign_assets_dir,
        "renderer": renderer,
        "worker": worker,
        "opened_paths": opened_paths,
    }
    return app, env


def _seed_branch(
    db_path: Path,
    logos_dir: Path,
    root: Path,
    *,
    slug: str,
    handle: str,
    display_name: str,
    district: str,
    phone_primary: str = "0216 111 22 33",
    application_url: str = "https://basvuru.test/sube",
    with_dark_logo: bool = True,
) -> BranchAccount:
    logos_dir.mkdir(parents=True, exist_ok=True)
    light_file = logos_dir / f"{slug}_light.png"
    light_file.write_bytes(b"\x89PNG\r\n\x1a\nLIGHTLOGO")
    dark_rel: str | None = None
    if with_dark_logo:
        dark_file = logos_dir / f"{slug}_dark.png"
        dark_file.write_bytes(b"\x89PNG\r\n\x1a\nDARKLOGO")
        dark_rel = dark_file.relative_to(root).as_posix()

    conn = get_connection(db_path)
    init_db(conn)
    try:
        return create_branch(
            conn,
            BranchCreateInput(
                slug=slug,
                ig_handle=handle,
                display_name=display_name,
                city="İstanbul",
                district=district,
                phone_primary=phone_primary,
                application_url=application_url,
                brand_tagline="Başarıya giden yol",
                logo_path=light_file.relative_to(root).as_posix(),
                logo_dark_path=dark_rel,
                primary_color="#1E3A8A",
                secondary_color="#F59E0B",
                tone_notes="Samimi ve net",
                default_hashtags=[f"#{district.lower()}", "#yks2026"],
            ),
        )
    finally:
        conn.close()


def test_lifespan_syncs_templates_and_recovers_interrupted_jobs(tmp_path: Path) -> None:
    app, env = _build_test_studio(tmp_path)
    db_path: Path = env["db_path"]

    conn = get_connection(db_path)
    init_db(conn)
    try:
        branch = _seed_branch(
            db_path,
            env["logos_dir"],
            env["root"],
            slug="besiktas",
            handle="besiktas_egitim",
            display_name="Beşiktaş Şubesi",
            district="Beşiktaş",
        )
        conn.execute(
            """
            INSERT INTO concept_templates (
                code, name, version, media_type, width, height, duration_seconds, fps,
                manifest_json, is_active, overflow_validated, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "brand_overlay_post",
                "Hazır Tasarım",
                "1.0.0",
                "POST",
                1080,
                1350,
                None,
                30,
                "{}",
                0,
                0,
                "2026-12-02T10:00:00+00:00",
                "2026-12-02T10:00:00+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO campaign_batches (
                concept_code, concept_version, target_date, shared_params, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                "brand_overlay_post",
                "1.0.0",
                date.today().isoformat(),
                "{}",
                "2026-12-02T10:00:00+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO content_jobs (
                batch_id, branch_id, status, text_fields, caption, hashtags,
                generated_props_json, revision, render_started_at, status_history, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                1,
                branch.id,
                JobStatus.RENDER_KUYRUKTA.value,
                "{}",
                "test",
                "[]",
                "{}",
                0,
                "2026-12-02T10:01:00+00:00",
                "[]",
                "2026-12-02T10:00:00+00:00",
                "2026-12-02T10:00:00+00:00",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        resp = client.get("/batches/new")
        assert resp.status_code == 200
        assert "brand_overlay_post" in resp.text
        assert "editorial_card_post" in resp.text
        assert "exam_schedule_post" in resp.text
        assert "branded_reel_video" in resp.text

    check_conn = get_connection(db_path)
    try:
        row = check_conn.execute("SELECT status, error_message FROM content_jobs WHERE id = 1").fetchone()
        assert row["status"] == JobStatus.HATA.value
        assert "kapandı" in row["error_message"]
    finally:
        check_conn.close()


def test_branch_form_normalizes_uppercase_turkish_slug_and_shows_turkish_errors(
    tmp_path: Path,
) -> None:
    app, env = _build_test_studio(tmp_path)
    with TestClient(app) as client:
        ok_resp = client.post(
            "/branches",
            data={
                "display_name": "Yeşilbayır VIP Şubesi",
                "slug": "Yeşilbayır VIP",
                "ig_handle": "yesilbayir_vip",
                "city_district": "Ankara / Mamak",
                "primary_color": "#1E3A8A",
                "secondary_color": "#F59E0B",
                "is_active": "1",
                "is_active_present": "1",
            },
            follow_redirects=False,
        )
        assert ok_resp.status_code == 303

        conn = get_connection(env["db_path"])
        try:
            row = conn.execute(
                "SELECT slug FROM branch_accounts WHERE handle = ?",
                ("yesilbayir_vip",),
            ).fetchone()
            assert row is not None
            assert row["slug"] == "yesilbayir-vip"
        finally:
            conn.close()

        bad_resp = client.post(
            "/branches",
            data={
                "display_name": "Hatalı Renk Şube",
                "slug": "Mamakvip",
                "ig_handle": "hatali_renk",
                "city_district": "Ankara / Mamak",
                "primary_color": "mavi",
                "secondary_color": "#F59E0B",
            },
            follow_redirects=False,
        )
        assert bad_resp.status_code == 400
        assert "Birincil Renk" in bad_resp.text
        assert "#RRGGBB" in bad_resp.text
        assert "String should match pattern" not in bad_resp.text


def test_branch_crud_logo_upload_security_and_toggle(tmp_path: Path) -> None:
    app, env = _build_test_studio(tmp_path)
    logos_dir: Path = env["logos_dir"]
    db_path: Path = env["db_path"]

    with TestClient(app) as client:
        list_resp = client.get("/branches")
        assert list_resp.status_code == 200
        assert "Henüz kayıtlı şube bulunmuyor" in list_resp.text

        new_form = client.get("/branches/new")
        assert new_form.status_code == 200
        assert "Yeni Şube Ekle" in new_form.text

        create_resp = client.post(
            "/branches",
            data={
                "display_name": "Kadıköy Final VIP",
                "ig_handle": "@kadikoy_final_vip",
                "city_district": "İstanbul / Kadıköy",
                "primary_color": "#1E3A8A",
                "secondary_color": "#F59E0B",
                "tone_notes": "Sıcak ve akademik",
                "local_hashtags": "#kadikoy, #yks2026",
                "phone_primary": "0216 555 11 22",
                "phone_secondary": "0532 555 11 22",
                "address": "Söğütlüçeşme Cad. No:12",
                "application_url": "https://basvuru.test/kadikoy",
                "brand_tagline": "47 yıllık tecrübe",
                "is_active": "1",
                "is_active_present": "1",
            },
            files={
                "logo_file": ("logo_light.png", b"\x89PNG\r\n\x1a\nLIGHTBYTES", "image/png"),
                "logo_dark_file": ("logo_dark.png", b"\x89PNG\r\n\x1a\nDARKBYTES", "image/png"),
            },
            follow_redirects=False,
        )
        assert create_resp.status_code == 303
        assert create_resp.headers["location"] == "/branches"

        saved_files = list(logos_dir.iterdir())
        assert len(saved_files) == 2

        branches_html = client.get("/branches")
        assert branches_html.status_code == 200
        assert "Kadıköy Final VIP" in branches_html.text
        assert "@kadikoy_final_vip" in branches_html.text
        assert "0216 555 11 22" in branches_html.text

        light_logo = client.get("/branches/1/logo/light")
        assert light_logo.status_code == 200
        assert light_logo.content == b"\x89PNG\r\n\x1a\nLIGHTBYTES"

        dark_logo = client.get("/branches/1/logo/dark")
        assert dark_logo.status_code == 200
        assert dark_logo.content == b"\x89PNG\r\n\x1a\nDARKBYTES"

        edit_page = client.get("/branches/1/edit")
        assert edit_page.status_code == 200
        assert "Kadıköy Final VIP" in edit_page.text

        update_resp = client.post(
            "/branches/1",
            data={
                "display_name": "Kadıköy Final VIP Güncel",
                "ig_handle": "kadikoy_final_vip",
                "city_district": "İstanbul / Kadıköy",
                "primary_color": "#112233",
                "secondary_color": "#445566",
                "tone_notes": "Güncel ton",
                "local_hashtags": "#kadikoy",
                "phone_primary": "0216 999 88 77",
                "phone_secondary": "",
                "address": "Yeni Adres",
                "application_url": "https://basvuru.test/kadikoy2",
                "brand_tagline": "Yeni slogan",
                "is_active": "1",
                "is_active_present": "1",
            },
            follow_redirects=False,
        )
        assert update_resp.status_code == 303
        assert client.get("/branches/1/logo/light").status_code == 200

        toggle_off = client.post(
            "/branches/1/toggle-active",
            headers={"HX-Request": "true"},
        )
        assert toggle_off.status_code == 200
        assert "Pasif" in toggle_off.text
        assert "Aktife Al" in toggle_off.text

        toggle_on = client.post(
            "/branches/1/toggle-active",
            headers={"HX-Request": "true"},
        )
        assert toggle_on.status_code == 200
        assert "Aktif" in toggle_on.text
        assert "Pasife Al" in toggle_on.text

        # Path traversal koruması
        secret_file = env["root"] / "secret.txt"
        secret_file.write_text("GIZLI", encoding="utf-8")
        conn = get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    "UPDATE branch_accounts SET logo_path = ? WHERE id = 1",
                    ("../../secret.txt",),
                )
        finally:
            conn.close()

        traversal_resp = client.get("/branches/1/logo/light")
        assert traversal_resp.status_code == 403


def test_batch_dynamic_form_variation_edit_regenerate_and_enqueue(tmp_path: Path) -> None:
    app, env = _build_test_studio(tmp_path)
    b1 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="kadikoy",
        handle="kadikoy_sube",
        display_name="Kadıköy Şubesi",
        district="Kadıköy",
        with_dark_logo=True,
    )
    b2 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="ankara-mamak",
        handle="mamak_sube",
        display_name="Mamak Şubesi",
        district="Mamak",
        phone_primary="",
        with_dark_logo=False,
    )

    with TestClient(app) as client:
        new_resp = client.get("/batches/new")
        assert new_resp.status_code == 200

        overlay_fields = client.get(
            "/batches/template-fields",
            params={"concept_code": "brand_overlay_post"},
        )
        assert overlay_fields.status_code == 200
        assert 'name="shared__background_tone"' in overlay_fields.text
        assert 'name="shared__show_phones"' in overlay_fields.text
        assert 'name="shared_file__base_image_path"' in overlay_fields.text
        assert "phone_primary" in overlay_fields.text
        assert "address" in overlay_fields.text

        schedule_fields = client.get(
            "/batches/template-fields",
            params={"concept_code": "exam_schedule_post"},
        )
        assert schedule_fields.status_code == 200
        assert 'name="shared__sections_json"' in schedule_fields.text

        reel_fields = client.get(
            "/batches/template-fields",
            params={"concept_code": "branded_reel_video"},
        )
        assert reel_fields.status_code == 200
        assert 'name="shared_file__source_video_path"' in reel_fields.text
        assert 'name="shared__overlay_style"' in reel_fields.text

        today_str = date.today().isoformat()
        # show_phones açıkken telefonu boş şube 400 doğrulama hatası vermeli
        invalid_batch = client.post(
            "/batches",
            data={
                "concept_code": "brand_overlay_post",
                "target_date": today_str,
                "shared__base_image_path": "data/assets/ana_afis.jpg",
                "shared__background_tone": "dark",
                "shared__show_phones": "1",
                "shared__show_url": "1",
                "shared__logo_position": "bottom_center",
                "branch_ids": [str(b1.id), str(b2.id)],
            },
            follow_redirects=False,
        )
        assert invalid_batch.status_code == 400
        assert "phone_primary" in invalid_batch.text

        create_batch = client.post(
            "/batches",
            data={
                "concept_code": "brand_overlay_post",
                "target_date": today_str,
                "shared__background_tone": "dark",
                "shared__show_url": "1",
                "shared__logo_position": "bottom_center",
                "branch_ids": [str(b1.id), str(b2.id)],
            },
            files={
                "shared_file__base_image_path": (
                    "ana_afis.jpg",
                    b"\xff\xd8\xff\xe0BASEPOSTER",
                    "image/jpeg",
                )
            },
            follow_redirects=False,
        )
        assert create_batch.status_code == 303
        batch_url = create_batch.headers["location"]
        assert batch_url == "/batches/1"

        campaign_files = list(env["campaign_assets_dir"].iterdir())
        assert len(campaign_files) == 1

        detail_resp = client.get(batch_url)
        assert detail_resp.status_code == 200
        assert "Kadıköy Şubesi" in detail_resp.text
        assert "Mamak Şubesi" in detail_resp.text
        assert "Metin Hazır" in detail_resp.text

        # Tek şube metin düzenleme
        conn = get_connection(env["db_path"])
        try:
            job1_row = conn.execute(
                "SELECT id, text_fields FROM content_jobs WHERE batch_id = 1 AND branch_id = ?",
                (b1.id,),
            ).fetchone()
            job2_row = conn.execute(
                "SELECT id, text_fields FROM content_jobs WHERE batch_id = 1 AND branch_id = ?",
                (b2.id,),
            ).fetchone()
            job1_id = int(job1_row["id"])
            job2_id = int(job2_row["id"])
            old_job2_text = json.loads(job2_row["text_fields"])["caption_hook"]
        finally:
            conn.close()

        save_resp = client.post(
            f"/batches/1/jobs/{job1_id}/save",
            data={
                "field__caption_hook": "Kadıköy özel düzenlenmiş kanca cümlesi.",
                "caption": "Kadıköy manuel düzenlenmiş tam açıklama.",
            },
            headers={"HX-Request": "true"},
        )
        assert save_resp.status_code == 200
        assert "Metin kaydedildi" in save_resp.text

        # Sabit marka verilerinin SQLite'tan korunduğunu doğrula
        conn = get_connection(env["db_path"])
        try:
            saved_job1 = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job1_id,)).fetchone()
            )
            assert saved_job1.text_fields["caption_hook"] == "Kadıköy özel düzenlenmiş kanca cümlesi."
            assert saved_job1.generated_props["brand_props"]["display_name"] == "Kadıköy Şubesi"
            assert saved_job1.generated_props["brand_props"]["phone_primary"] == "0216 111 22 33"
        finally:
            conn.close()

        # Tek şube yeniden üretim (diğer şubeye dokunulmamalı)
        regen_resp = client.post(
            f"/batches/1/jobs/{job2_id}/regenerate",
            headers={"HX-Request": "true"},
        )
        assert regen_resp.status_code == 200
        assert "Yeni varyasyon üretildi" in regen_resp.text

        conn = get_connection(env["db_path"])
        try:
            job2_after = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job2_id,)).fetchone()
            )
            assert job2_after.text_fields["caption_hook"] != old_job2_text
            assert job2_after.status == JobStatus.METIN_HAZIR
        finally:
            conn.close()

        # Operatör onayı ile render kuyruğuna gönder
        enqueue_resp = client.post(
            "/batches/1/enqueue",
            data={"job_ids": [str(job1_id), str(job2_id)]},
            follow_redirects=False,
        )
        assert enqueue_resp.status_code == 303

        assert env["worker"].wait_idle(timeout=5.0)
        assert len(env["renderer"].calls) == 2

        status_resp = client.get("/batches/1/status")
        assert status_resp.status_code == 200
        assert "Render Edildi: 2" in status_resp.text
        assert "hx-trigger" not in status_resp.text


def test_batch_duplicate_collision_highlights_revise_card(tmp_path: Path) -> None:
    app, env = _build_test_studio(
        tmp_path,
        variation_provider=_DuplicateVariationProvider(),
    )
    b1 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="sube-1",
        handle="sube_bir",
        display_name="Şube Bir",
        district="Üsküdar",
    )
    b2 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="sube-2",
        handle="sube_iki",
        display_name="Şube İki",
        district="Maltepe",
    )

    with TestClient(app) as client:
        resp = client.post(
            "/batches",
            data={
                "concept_code": "editorial_card_post",
                "target_date": date.today().isoformat(),
                "shared__card_mode": "motivation",
                "shared__background_tone": "dark",
                "branch_ids": [str(b1.id), str(b2.id)],
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert "revise-highlight" in resp.text
        assert "Revize Gerekli" in resp.text


def test_dashboard_filters_media_preview_and_four_actions(tmp_path: Path) -> None:
    app, env = _build_test_studio(tmp_path)
    b1 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="kadikoy",
        handle="kadikoy_sube",
        display_name="Kadıköy Şubesi",
        district="Kadıköy",
    )
    b2 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="atasehir",
        handle="atasehir_sube",
        display_name="Ataşehir Şubesi",
        district="Ataşehir",
    )
    today_str = date.today().isoformat()

    with TestClient(app) as client:
        # 1) Bugün için Post partisi (b1 ve b2)
        client.post(
            "/batches",
            data={
                "concept_code": "editorial_card_post",
                "target_date": today_str,
                "shared__card_mode": "motivation",
                "shared__background_tone": "dark",
                "branch_ids": [str(b1.id), str(b2.id)],
            },
            follow_redirects=False,
        )
        client.post("/batches/1/enqueue", follow_redirects=False)
        assert env["worker"].wait_idle(timeout=5.0)

        # 2) Başka tarih için Reels partisi (b1)
        other_date = "2026-12-20"
        client.post(
            "/batches",
            data={
                "concept_code": "branded_reel_video",
                "target_date": other_date,
                "branch_ids": [str(b1.id)],
            },
            follow_redirects=False,
        )
        client.post("/batches/2/enqueue", follow_redirects=False)
        assert env["worker"].wait_idle(timeout=5.0)

        # Varsayılan ana sayfa (bugün): 2 post kartı görünür, other_date görünmez
        dash_today = client.get("/")
        assert dash_today.status_code == 200
        assert "@kadikoy_sube" in dash_today.text
        assert "@atasehir_sube" in dash_today.text
        assert "Post" in dash_today.text
        assert "<img src=\"/jobs/1/media" in dash_today.text
        assert "Caption Kopyala" in dash_today.text
        assert other_date not in dash_today.text

        # Tüm tarihler + konsept filtresi (Reels video oynatıcı kontrolü)
        dash_reels = client.get(
            "/",
            params={"target_date": "all", "concept_code": "branded_reel_video"},
        )
        assert dash_reels.status_code == 200
        assert "Reels" in dash_reels.text
        assert "<video controls" in dash_reels.text
        assert "/jobs/3/media" in dash_reels.text

        # Şube filtresi
        dash_b2 = client.get(
            "/",
            params={"target_date": today_str, "branch_id": str(b2.id)},
        )
        assert dash_b2.status_code == 200
        assert 'id="dashboard-card-2"' in dash_b2.text
        assert 'id="dashboard-card-1"' not in dash_b2.text

        # Medya sunumu MIME doğrulaması + traversal koruması
        jpg_resp = client.get("/jobs/1/media")
        assert jpg_resp.status_code == 200
        assert jpg_resp.headers["content-type"].startswith("image/jpeg")

        mp4_resp = client.get("/jobs/3/media")
        assert mp4_resp.status_code == 200
        assert mp4_resp.headers["content-type"].startswith("video/mp4")

        # Klasörde Göster (dosya varken medya dosyası seçilir)
        open_resp = client.post("/jobs/1/open-folder", headers={"HX-Request": "true"})
        assert open_resp.status_code == 200
        assert "Klasör açıldı" in open_resp.text
        assert len(env["opened_paths"]) == 1
        assert env["opened_paths"][0].name == "editorial_card_post.jpg"

        # Medya dosyası silinirse klasöre düşmeli
        media_file_1 = env["opened_paths"][0]
        media_file_1.unlink()
        open_dir_resp = client.post("/jobs/1/open-folder")
        assert open_dir_resp.status_code == 200
        assert len(env["opened_paths"]) == 2
        assert env["opened_paths"][1].is_dir()

        # Onaylanmadan Paylaşıldı İşaretle reddedilmeli (409)
        unapproved_pub = client.post("/jobs/2/mark-published", headers={"HX-Request": "true"})
        assert unapproved_pub.status_code == 409

        # Onayla (RENDER_EDILDI -> ONAYLANDI) ve ardından Paylaşıldı İşaretle (ONAYLANDI -> PAYLASILDI)
        approve_resp = client.post("/jobs/2/approve", headers={"HX-Request": "true"})
        assert approve_resp.status_code == 200
        assert "Onaylandı" in approve_resp.text
        assert 'hx-post="/jobs/2/mark-published"' in approve_resp.text

        pub_resp = client.post("/jobs/2/mark-published", headers={"HX-Request": "true"})
        assert pub_resp.status_code == 200
        assert "Paylaşıldı" in pub_resp.text
        assert "Paylaşım Zamanı:" in pub_resp.text

        conn = get_connection(env["db_path"])
        try:
            job2 = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 2").fetchone()
            )
            assert job2.status == JobStatus.PAYLASILDI
            assert job2.published_at is not None
            transitions = [(h.from_status, h.to_status) for h in job2.status_history[-2:]]
            assert transitions == [
                (JobStatus.RENDER_EDILDI, JobStatus.ONAYLANDI),
                (JobStatus.ONAYLANDI, JobStatus.PAYLASILDI),
            ]
        finally:
            conn.close()

        # Zaten PAYLASILDI işi tekrar işaretlenemez (409)
        dup_pub = client.post("/jobs/2/mark-published")
        assert dup_pub.status_code == 409

        # Durum filtreleri: published vs pending
        dash_pub = client.get("/", params={"target_date": today_str, "status": "published"})
        assert 'id="dashboard-card-2"' in dash_pub.text
        assert 'id="dashboard-card-1"' not in dash_pub.text

        # Revize İste
        revise_resp = client.post("/jobs/1/revise", follow_redirects=False)
        assert revise_resp.status_code == 303
        assert revise_resp.headers["location"] == "/batches/1#job-1"

        conn = get_connection(env["db_path"])
        try:
            job1 = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 1").fetchone()
            )
            assert job1.status == JobStatus.REVIZE_GEREKLI
        finally:
            conn.close()

        # Path traversal medya koruması + HATA durumu & Tekrar Render Et
        outside_file = env["root"] / "outside.jpg"
        outside_file.write_bytes(b"NOPE")
        conn = get_connection(env["db_path"])
        try:
            with conn:
                conn.execute(
                    "UPDATE content_jobs SET output_media_path = ?, status = ?, error_log = ? WHERE id = 3",
                    (str(outside_file), JobStatus.HATA.value, "Simüle render hatası"),
                )
        finally:
            conn.close()

        assert client.get("/jobs/3/media").status_code == 403

        dash_err = client.get("/", params={"target_date": "all", "status": "error"})
        assert dash_err.status_code == 200
        assert "Simüle render hatası" in dash_err.text
        assert "Tekrar Dene" in dash_err.text

        retry_resp = client.post("/jobs/3/retry-render", headers={"HX-Request": "true"})
        assert retry_resp.status_code == 200
        assert env["worker"].wait_idle(timeout=5.0)

        conn = get_connection(env["db_path"])
        try:
            job3 = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 3").fetchone()
            )
            assert job3.status == JobStatus.RENDER_EDILDI
        finally:
            conn.close()


def test_dashboard_approve_and_batch_approve_all(tmp_path: Path) -> None:
    app, env = _build_test_studio(tmp_path)
    b1 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="sube-a",
        handle="sube_a",
        display_name="Şube A",
        district="Kadıköy",
    )
    b2 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="sube-b",
        handle="sube_b",
        display_name="Şube B",
        district="Beşiktaş",
    )
    b3 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="sube-c",
        handle="sube_c",
        display_name="Şube C",
        district="Üsküdar",
    )
    today_str = date.today().isoformat()

    with TestClient(app) as client:
        client.post(
            "/batches",
            data={
                "concept_code": "editorial_card_post",
                "target_date": today_str,
                "shared__card_mode": "motivation",
                "shared__background_tone": "dark",
                "branch_ids": [str(b1.id), str(b2.id), str(b3.id)],
            },
            follow_redirects=False,
        )
        # Yalnızca ilk iki işi render et, üçüncüsü METIN_HAZIR kalsın
        client.post(
            "/batches/1/enqueue",
            data={"job_ids": ["1", "2"]},
            follow_redirects=False,
        )
        assert env["worker"].wait_idle(timeout=5.0)

        dash = client.get("/", params={"target_date": today_str})
        assert dash.status_code == 200
        assert 'hx-post="/jobs/1/approve"' in dash.text
        assert 'disabled\n      title="Paylaşıldı işaretlemek için önce onaylayın"' in dash.text
        assert 'hx-post="/jobs/1/mark-published"' not in dash.text

        # RENDER_EDILDI işi onaylanmadan mark-published 409 dönmeli
        assert client.post("/jobs/1/mark-published").status_code == 409
        # METIN_HAZIR işi onaylanamaz (409)
        assert client.post("/jobs/3/approve").status_code == 409

        # Parti görünümünde Tümünü Onayla düğmesi RENDER_EDILDI sayısını göstermeli
        batch_detail = client.get("/batches/1")
        assert batch_detail.status_code == 200
        assert "Tümünü Onayla (2)" in batch_detail.text

        approve_all_resp = client.post("/batches/1/approve-all", follow_redirects=False)
        assert approve_all_resp.status_code == 303
        assert approve_all_resp.headers["location"] == "/batches/1"

        conn = get_connection(env["db_path"])
        try:
            statuses = {
                int(row["id"]): row["status"]
                for row in conn.execute("SELECT id, status FROM content_jobs ORDER BY id ASC").fetchall()
            }
            assert statuses[1] == JobStatus.ONAYLANDI.value
            assert statuses[2] == JobStatus.ONAYLANDI.value
            assert statuses[3] == JobStatus.METIN_HAZIR.value
        finally:
            conn.close()

        # Onaylandıktan sonra artık panodan Paylaşıldı İşaretle aktif olur ve çalışır
        dash_after = client.get("/", params={"target_date": today_str})
        assert 'hx-post="/jobs/1/mark-published"' in dash_after.text
        assert client.post("/jobs/1/mark-published", headers={"HX-Request": "true"}).status_code == 200


def test_single_job_retry_isolated_and_rejects_non_error(tmp_path: Path) -> None:
    b1 = _seed_branch(
        tmp_path / "studio boşluk" / "data" / "studio.db",
        tmp_path / "studio boşluk" / "data" / "assets" / "logos",
        tmp_path / "studio boşluk",
        slug="kadikoy",
        handle="kadikoy_sube",
        display_name="Kadıköy Şubesi",
        district="Kadıköy",
    )
    b2 = _seed_branch(
        tmp_path / "studio boşluk" / "data" / "studio.db",
        tmp_path / "studio boşluk" / "data" / "assets" / "logos",
        tmp_path / "studio boşluk",
        slug="besiktas",
        handle="besiktas_sube",
        display_name="Beşiktaş Şubesi",
        district="Beşiktaş",
    )
    failing_ids: set[int] = {b1.id}
    app, env = _build_test_studio(tmp_path, failing_branch_ids=failing_ids)
    today_str = date.today().isoformat()

    with TestClient(app) as client:
        client.post(
            "/batches",
            data={
                "concept_code": "editorial_card_post",
                "target_date": today_str,
                "shared__card_mode": "motivation",
                "shared__background_tone": "dark",
                "branch_ids": [str(b1.id), str(b2.id)],
            },
            follow_redirects=False,
        )
        # Yalnızca job 1 (b1) render edilir ve HATA'ya düşer; job 2 (b2) METIN_HAZIR kalır
        client.post("/batches/1/enqueue", data={"job_ids": ["1"]}, follow_redirects=False)
        assert env["worker"].wait_idle(timeout=5.0)

        detail = client.get("/batches/1")
        assert detail.status_code == 200
        assert "Tekrar Dene" in detail.text
        assert "/batches/1/jobs/1/retry" in detail.text

        # HATA olmayan işe retry 409 dönmeli
        assert client.post("/batches/1/jobs/2/retry").status_code == 409
        assert client.post("/jobs/2/retry").status_code == 409
        assert client.post("/jobs/2/retry-render").status_code == 409

        # Hata nedenini düzelt ve tek işi tekrar dene (diğer iş etkilenmemeli)
        failing_ids.clear()
        retry_resp = client.post("/batches/1/jobs/1/retry", headers={"HX-Request": "true"})
        assert retry_resp.status_code == 200
        assert "İş yeniden render kuyruğuna alındı" in retry_resp.text
        assert env["worker"].wait_idle(timeout=5.0)

        conn = get_connection(env["db_path"])
        try:
            job1 = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 1").fetchone()
            )
            job2 = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 2").fetchone()
            )
            assert job1.status == JobStatus.RENDER_EDILDI
            assert job2.status == JobStatus.METIN_HAZIR
        finally:
            conn.close()


def test_published_revise_requires_ui_confirm_and_preserves_publication_records(
    tmp_path: Path,
) -> None:
    app, env = _build_test_studio(tmp_path)
    b1 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="kadikoy",
        handle="kadikoy_sube",
        display_name="Kadıköy Şubesi",
        district="Kadıköy",
    )
    b2 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="atasehir",
        handle="atasehir_sube",
        display_name="Ataşehir Şubesi",
        district="Ataşehir",
    )
    today_str = date.today().isoformat()

    with TestClient(app) as client:
        client.post(
            "/batches",
            data={
                "concept_code": "editorial_card_post",
                "target_date": today_str,
                "shared__card_mode": "motivation",
                "shared__background_tone": "dark",
                "branch_ids": [str(b1.id), str(b2.id)],
            },
            follow_redirects=False,
        )
        client.post("/batches/1/enqueue", follow_redirects=False)
        assert env["worker"].wait_idle(timeout=5.0)

        # job 1: ONAYLANDI -> PAYLASILDI, job 2: RENDER_EDILDI kalır
        assert client.post("/jobs/1/approve", follow_redirects=False).status_code == 303
        assert client.post("/jobs/1/mark-published", follow_redirects=False).status_code == 303

        dash = client.get("/", params={"target_date": today_str})
        assert dash.status_code == 200
        assert 'action="/jobs/1/revise"' in dash.text
        assert 'data-confirm-published-revise="true"' in dash.text
        assert "confirm(" in dash.text

        conn = get_connection(env["db_path"])
        try:
            pub_before = conn.execute(
                "SELECT * FROM publication_records WHERE job_id = 1"
            ).fetchall()
            assert len(pub_before) == 1
        finally:
            conn.close()

        revise_resp = client.post("/jobs/1/revise", follow_redirects=False)
        assert revise_resp.status_code == 303
        assert revise_resp.headers["location"] == "/batches/1#job-1"

        conn = get_connection(env["db_path"])
        try:
            job1 = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 1").fetchone()
            )
            assert job1.status == JobStatus.REVIZE_GEREKLI
            pub_after = conn.execute(
                "SELECT * FROM publication_records WHERE job_id = 1"
            ).fetchall()
            assert len(pub_after) == 1
            assert dict(pub_after[0]) == dict(pub_before[0])
        finally:
            conn.close()


def test_dashboard_disjoint_status_filters(tmp_path: Path) -> None:
    app, env = _build_test_studio(tmp_path)
    branches = [
        _seed_branch(
            env["db_path"],
            env["logos_dir"],
            env["root"],
            slug=f"sube-{idx}",
            handle=f"sube_{idx}",
            display_name=f"Şube {idx:02d}",
            district="Kadıköy",
        )
        for idx in range(1, 9)
    ]
    today_str = date.today().isoformat()
    all_statuses = [
        JobStatus.TASLAK,
        JobStatus.METIN_HAZIR,
        JobStatus.RENDER_KUYRUKTA,
        JobStatus.RENDER_EDILDI,
        JobStatus.ONAYLANDI,
        JobStatus.PAYLASILDI,
        JobStatus.HATA,
        JobStatus.REVIZE_GEREKLI,
    ]

    with TestClient(app) as client:
        # Tüm 8 durum için birer iş oluştur (worker idle iken doğrudan DB'ye yazılır)
        conn = get_connection(env["db_path"])
        try:
            now_iso = f"{today_str}T10:00:00+00:00"
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO campaign_batches (
                        concept_code, concept_version, target_date, shared_params, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    ("editorial_card_post", "1.0.0", today_str, "{}", now_iso),
                )
                batch_id = int(cur.lastrowid)
                for idx, (branch, st) in enumerate(zip(branches, all_statuses), start=1):
                    conn.execute(
                        """
                        INSERT INTO content_jobs (
                            batch_id, branch_id, status, text_fields, caption, hashtags,
                            generated_props_json, revision, status_history, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            batch_id,
                            branch.id,
                            st.value,
                            json.dumps({"headline": f"Başlık {idx}"}, ensure_ascii=False),
                            f"Açıklama {idx}",
                            "[]",
                            "{}",
                            0,
                            "[]",
                            now_iso,
                            now_iso,
                        ),
                    )
        finally:
            conn.close()

        pending_html = client.get("/", params={"target_date": today_str, "status": "pending"}).text
        published_html = client.get("/", params={"target_date": today_str, "status": "published"}).text
        error_html = client.get("/", params={"target_date": today_str, "status": "error"}).text

        def _present_ids(html: str) -> set[int]:
            return {idx for idx in range(1, 9) if f'id="dashboard-card-{idx}"' in html}

        pending_ids = _present_ids(pending_html)
        published_ids = _present_ids(published_html)
        error_ids = _present_ids(error_html)

        assert pending_ids == {1, 2, 3, 4, 5}
        assert published_ids == {6}
        assert error_ids == {7, 8}
        assert pending_ids.isdisjoint(published_ids)
        assert pending_ids.isdisjoint(error_ids)
        assert published_ids.isdisjoint(error_ids)


def test_offline_llm_failure_manual_entry_and_edit_validation(tmp_path: Path) -> None:
    app, env = _build_test_studio(tmp_path, variation_provider=_FailingVariationProvider())
    b1 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="kadikoy",
        handle="kadikoy_sube",
        display_name="Kadıköy Şubesi",
        district="Kadıköy",
    )
    b2 = _seed_branch(
        env["db_path"],
        env["logos_dir"],
        env["root"],
        slug="besiktas",
        handle="besiktas_sube",
        display_name="Beşiktaş Şubesi",
        district="Beşiktaş",
    )
    today_str = date.today().isoformat()

    with TestClient(app) as client:
        # 1) LLM erişilemezken parti oluşturma 500 vermemeli ve net Türkçe hata göstermeli
        create_resp = client.post(
            "/batches",
            data={
                "concept_code": "editorial_card_post",
                "target_date": today_str,
                "shared__card_mode": "motivation",
                "shared__background_tone": "dark",
                "branch_ids": [str(b1.id), str(b2.id)],
            },
            follow_redirects=False,
        )
        assert create_resp.status_code == 303
        assert create_resp.headers["location"] == "/batches/1"

        detail = client.get("/batches/1")
        assert detail.status_code == 200
        assert "LLM servisine erişilemedi" in detail.text
        assert 'name="field__headline"' in detail.text
        assert 'name="field__subheadline"' in detail.text
        assert 'name="field__body_or_quote"' in detail.text
        assert 'name="field__quote_author"' in detail.text
        assert 'name="field__pill_tags"' in detail.text
        assert 'name="caption"' in detail.text

        # 2) Tek iş yeniden üretim LLM başarısızlığında da net hata döner
        regen_fail = client.post(
            "/batches/1/jobs/1/regenerate",
            headers={"HX-Request": "true"},
        )
        assert regen_fail.status_code == 200
        assert "LLM servisine erişilemedi" in regen_fail.text

        # 3) Karakter sınırı ihlalinde kaydetme reddedilmeli (400 + Türkçe mesaj)
        over_limit = client.post(
            "/batches/1/jobs/1/save",
            data={
                "field__headline": "X" * 50,
                "field__subheadline": "Kadıköy alt başlık",
                "field__body_or_quote": "Kadıköy şubesi öğrencileri için net ve motive edici bir mesaj.",
                "field__quote_author": "Kadıköy Rehberlik",
                "field__pill_tags": "YKS, Kadıköy",
                "caption": "Kadıköy şubesi için benzersiz Instagram açıklaması.",
            },
            headers={"HX-Request": "true"},
        )
        assert over_limit.status_code == 400
        assert "en fazla 45 karakter olabilir" in over_limit.text

        # 4) Dinamik alanları elle doldurunca METIN_HAZIR olmalı ve hata temizlenmeli
        ok_save_1 = client.post(
            "/batches/1/jobs/1/save",
            data={
                "field__headline": "Kadıköy İpucu",
                "field__subheadline": "Haftalık çalışma planını kur",
                "field__body_or_quote": "Kadıköy şubemizde deneme analizleriyle eksiklerini hızla kapat.",
                "field__quote_author": "Kadıköy Rehberlik",
                "field__pill_tags": "YKS, Kadıköy",
                "caption": "Kadıköy şubesi öğrencileri için haftalık çalışma planı.",
            },
            headers={"HX-Request": "true"},
        )
        assert ok_save_1.status_code == 200
        assert "Metin kaydedildi" in ok_save_1.text

        conn = get_connection(env["db_path"])
        try:
            job1 = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 1").fetchone()
            )
            assert job1.status == JobStatus.METIN_HAZIR
            assert job1.error_message is None
            assert job1.text_fields["headline"] == "Kadıköy İpucu"
            assert job1.generated_props["brand_props"]["display_name"] == "Kadıköy Şubesi"
        finally:
            conn.close()

        # 5) Aynı parti içinde normalize kopya (büyük/küçük harf, İ/I, noktalama/boşluk farkı) reddedilmeli
        dup_field_resp = client.post(
            "/batches/1/jobs/2/save",
            data={
                "field__headline": "  KADIKÖY   İPUCU!! ",
                "field__subheadline": "Beşiktaş alt başlık",
                "field__body_or_quote": "Beşiktaş şubemizde birebir rehberlik desteği seni bekliyor.",
                "field__quote_author": "Beşiktaş Rehberlik",
                "field__pill_tags": "TYT, Beşiktaş",
                "caption": "Beşiktaş şubesi öğrencileri için tamamen özgün açıklama.",
            },
            headers={"HX-Request": "true"},
        )
        assert dup_field_resp.status_code == 400
        assert "normalize kopya tespit edildi" in dup_field_resp.text

        # 6) Alanlar farklı ama caption normalize kopya ise yine reddedilmeli
        dup_caption_resp = client.post(
            "/batches/1/jobs/2/save",
            data={
                "field__headline": "Beşiktaş Notu",
                "field__subheadline": "Beşiktaş alt başlık",
                "field__body_or_quote": "Beşiktaş şubemizde birebir rehberlik desteği seni bekliyor.",
                "field__quote_author": "Beşiktaş Rehberlik",
                "field__pill_tags": "TYT, Beşiktaş",
                "caption": "KADIKÖY ŞUBESİ ÖĞRENCİLERİ İÇİN HAFTALIK ÇALIŞMA PLANI!",
            },
            headers={"HX-Request": "true"},
        )
        assert dup_caption_resp.status_code == 400
        assert "normalize kopya tespit edildi" in dup_caption_resp.text

        conn = get_connection(env["db_path"])
        try:
            job2_rejected = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 2").fetchone()
            )
            assert job2_rejected.status == JobStatus.TASLAK
        finally:
            conn.close()

        # 7) Özgün alanlar ve özgün caption ile job 2 kaydedilebilmeli
        ok_save_2 = client.post(
            "/batches/1/jobs/2/save",
            data={
                "field__headline": "Beşiktaş Notu",
                "field__subheadline": "Beşiktaş alt başlık",
                "field__body_or_quote": "Beşiktaş şubemizde birebir rehberlik desteği seni bekliyor.",
                "field__quote_author": "Beşiktaş Rehberlik",
                "field__pill_tags": "TYT, Beşiktaş",
                "caption": "Beşiktaş şubesi öğrencileri için özgün haftalık rehberlik.",
            },
            headers={"HX-Request": "true"},
        )
        assert ok_save_2.status_code == 200
        assert "Metin kaydedildi" in ok_save_2.text

        conn = get_connection(env["db_path"])
        try:
            job2_ok = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = 2").fetchone()
            )
            assert job2_ok.status == JobStatus.METIN_HAZIR
        finally:
            conn.close()
