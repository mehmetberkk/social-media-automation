"""/api/v1 JSON API katmanı için entegrasyon testleri."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.db.models import ContentJob, JobStatus
from app.services.branch_service import get_branch
from app.web_app import create_app


class _FakeVariationService:
    """Testlerde LLM bağımlılığı olmadan deterministic metin varyasyonu üretir."""

    def generate_for_batch(self, conn: sqlite3.Connection, batch_id: int) -> None:
        rows = conn.execute(
            "SELECT * FROM content_jobs WHERE batch_id = ? ORDER BY id ASC",
            (batch_id,),
        ).fetchall()
        for row in rows:
            self.generate_for_job(conn, int(row["id"]))

    def generate_for_job(self, conn: sqlite3.Connection, job_id: int) -> SimpleNamespace:
        row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        job = ContentJob.from_row(row)
        branch = get_branch(conn, job.branch_id)
        now = datetime.now(timezone.utc)
        working = (
            job.transition_to(JobStatus.METIN_HAZIR, note="Test varyasyon", now=now)
            if job.status == JobStatus.TASLAK
            else job
        )
        text_fields = {"headline": f"{branch.display_name} Kayıtları"}
        caption = f"{branch.display_name} için güncel kampanya duyurusu."
        with conn:
            conn.execute(
                """
                UPDATE content_jobs
                SET status = ?, text_fields = ?, caption = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    working.status.value,
                    json.dumps(text_fields, ensure_ascii=False),
                    caption,
                    now.isoformat(),
                    job_id,
                ),
            )
        updated_row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        updated = ContentJob.from_row(updated_row)
        return SimpleNamespace(
            job=updated,
            branch_id=updated.branch_id,
            succeeded=True,
            error=None,
        )


def _setup_test_app(tmp_path: Path):
    templates_dir = tmp_path / "templates"
    promo_dir = templates_dir / "promo_post"
    promo_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "code": "promo_post",
        "name": "Tanıtım Postu",
        "version": "1.0.0",
        "description": "Test şablonu",
        "media_type": "post",
        "renderer_composition_id": "PromoPost",
        "width": 1080,
        "height": 1350,
        "fps": 30,
        "duration_frames": 1,
        "shared_fields": [
            {
                "name": "campaign_title",
                "label": "Kampanya Başlığı",
                "type": "text",
                "required": True,
                "max_chars": 60,
            }
        ],
        "text_fields": [
            {
                "name": "headline",
                "label": "Ana Başlık",
                "max_chars": 60,
                "required": True,
                "type": "text",
                "max_lines": 2,
            }
        ],
        "branch_bindings": [
            "display_name",
            "primary_color",
            "secondary_color",
            "logo_path",
        ],
        "editor": {
            "enabled": True,
            "editable_blocks": ["headline"],
            "photo_orientation": "portrait",
        },
        "overflow_validated": True,
    }
    (promo_dir / "template.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    opened_paths: list[Path] = []
    app = create_app(
        db_path=tmp_path / "test.db",
        exports_dir=tmp_path / "exports",
        templates_dir=templates_dir,
        logos_dir=tmp_path / "logos",
        campaign_assets_dir=tmp_path / "campaign_assets",
        backgrounds_dir=tmp_path / "backgrounds",
        base_dir=tmp_path,
        variation_service=_FakeVariationService(),  # type: ignore[arg-type]
        folder_opener=opened_paths.append,
        start_worker=False,
    )
    return app, opened_paths


def _create_sample_branch(client: TestClient, *, slug: str = "ankara", handle: str = "ankara_sube") -> dict:
    resp = client.post(
        "/api/v1/branches",
        data={
            "display_name": f"{slug.title()} Şubesi",
            "slug": slug,
            "ig_handle": handle,
            "city": "Ankara",
            "district": "Çankaya",
            "primary_color": "#1E3A8A",
            "secondary_color": "#F59E0B",
        },
        files={
            "logo_file": ("logo.png", b"\x89PNG\r\n\x1a\nfake-logo", "image/png"),
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["branch"]


def test_templates_list_and_approve(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    bg_dir = tmp_path / "backgrounds" / "promo_post"
    bg_dir.mkdir(parents=True, exist_ok=True)
    (bg_dir / "top_navy_01.png").write_bytes(b"\x89PNG\r\n\x1a\nimg1")

    with TestClient(app) as client:
        resp = client.get("/api/v1/templates")
        assert resp.status_code == 200
        templates = resp.json()["templates"]
        assert len(templates) == 1
        tpl = templates[0]
        assert tpl["code"] == "promo_post"
        assert tpl["pool_count"] == 1
        assert tpl["preview_url"] == "/api/v1/backgrounds/promo_post/top_navy_01.png"
        assert tpl["is_active"] is False
        assert tpl["visual_approved"] is False

        approve_resp = client.post("/api/v1/templates/promo_post/approve")
        assert approve_resp.status_code == 200
        approved = approve_resp.json()["template"]
        assert approved["is_active"] is True
        assert approved["visual_approved"] is True
        assert approved["approved_at"] is not None

        missing_resp = client.post("/api/v1/templates/nonexistent/approve")
        assert missing_resp.status_code == 404
        assert "detail" in missing_resp.json()


def test_backgrounds_upload_serve_traversal_and_delete(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    bg_dir = tmp_path / "backgrounds" / "promo_post"
    bg_dir.mkdir(parents=True, exist_ok=True)
    (bg_dir / ".gitkeep").write_text("", encoding="utf-8")

    with TestClient(app) as client:
        upload_resp = client.post(
            "/api/v1/templates/promo_post/backgrounds",
            files=[
                ("files", ("top_navy_01.png", b"\x89PNG\r\n\x1a\nimg-a", "image/png")),
                ("files", ("top_navy_01.png", b"\x89PNG\r\n\x1a\nimg-b", "image/png")),
            ],
        )
        assert upload_resp.status_code == 200, upload_resp.text
        body = upload_resp.json()
        assert body["count"] == 2
        assert len(body["uploaded"]) == 2
        assert body["uploaded"][0] == "top_navy_01.png"
        assert body["uploaded"][1] == "top_navy_01_1.png"
        assert body["backgrounds"][0]["preset"] == {
            "designVariant": "top_hero",
            "themeVariant": "navy",
            "logoTone": "light",
        }

        bad_ext = client.post(
            "/api/v1/templates/promo_post/backgrounds",
            files=[("files", ("script.exe", b"mz", "application/octet-stream"))],
        )
        assert bad_ext.status_code == 422

        list_resp = client.get("/api/v1/templates/promo_post/backgrounds")
        assert list_resp.status_code == 200
        assert list_resp.json()["count"] == 2

        img_resp = client.get("/api/v1/backgrounds/promo_post/top_navy_01.png")
        assert img_resp.status_code == 200
        assert img_resp.content == b"\x89PNG\r\n\x1a\nimg-a"

        traversal_get = client.get("/api/v1/backgrounds/promo_post/..%2Ftest.db")
        assert traversal_get.status_code == 403

        gitkeep_del = client.delete("/api/v1/templates/promo_post/backgrounds/.gitkeep")
        assert gitkeep_del.status_code == 403
        assert (bg_dir / ".gitkeep").exists()

        traversal_del = client.delete("/api/v1/templates/promo_post/backgrounds/..%2Ftest.db")
        assert traversal_del.status_code == 403

        del_resp = client.delete("/api/v1/templates/promo_post/backgrounds/top_navy_01_1.png")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] == "top_navy_01_1.png"
        assert del_resp.json()["count"] == 1


def test_branches_crud_and_toggle_active(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        branch = _create_sample_branch(client, slug="izmir", handle="izmir_sube")
        branch_id = branch["id"]
        assert branch["logo_url"] == f"/branches/{branch_id}/logo/light"
        assert branch["warnings"] == []

        list_resp = client.get("/api/v1/branches")
        assert list_resp.status_code == 200
        assert len(list_resp.json()["branches"]) == 1

        bad_resp = client.post(
            "/api/v1/branches",
            data={
                "display_name": "Hatalı Şube",
                "ig_handle": "hatali",
                "city_district": "İstanbul / Kadıköy",
                "primary_color": "not-hex",
                "secondary_color": "#F59E0B",
            },
        )
        assert bad_resp.status_code == 422
        assert "detail" in bad_resp.json()

        upd_resp = client.put(
            f"/api/v1/branches/{branch_id}",
            data={
                "display_name": "İzmir Merkez Şubesi",
                "slug": "izmir",
                "ig_handle": "izmir_sube",
                "city": "İzmir",
                "district": "Konak",
                "primary_color": "#112233",
                "secondary_color": "#445566",
            },
        )
        assert upd_resp.status_code == 200
        assert upd_resp.json()["branch"]["display_name"] == "İzmir Merkez Şubesi"

        toggle_off = client.post(f"/api/v1/branches/{branch_id}/toggle-active")
        assert toggle_off.status_code == 200
        assert toggle_off.json()["branch"]["is_active"] is False

        toggle_on = client.post(f"/api/v1/branches/{branch_id}/toggle-active")
        assert toggle_on.status_code == 200
        assert toggle_on.json()["branch"]["is_active"] is True


def test_batches_create_detail_save_enqueue_and_dashboard_actions(tmp_path: Path) -> None:
    app, opened_paths = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        client.post("/api/v1/templates/promo_post/approve")
        branch = _create_sample_branch(client, slug="bursa", handle="bursa_sube")
        branch_id = branch["id"]

        bad_batch = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "promo_post",
                "target_date": date.today().isoformat(),
                "branch_ids": [str(branch_id)],
            },
        )
        assert bad_batch.status_code == 422
        assert "detail" in bad_batch.json()
        assert "shared__campaign_title" in bad_batch.json()["field_errors"]

        create_resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "promo_post",
                "target_date": date.today().isoformat(),
                "shared__campaign_title": "Yaz Dönemi Erken Kayıt",
                "branch_ids": [str(branch_id)],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        created = create_resp.json()
        batch_id = created["batch_id"]
        assert len(created["jobs"]) == 1
        job_id = created["jobs"][0]["id"]
        assert created["jobs"][0]["status"] == "METIN_HAZIR"

        list_resp = client.get("/api/v1/batches")
        assert list_resp.status_code == 200
        assert list_resp.json()["batches"][0]["id"] == batch_id

        detail_resp = client.get(f"/api/v1/batches/{batch_id}")
        assert detail_resp.status_code == 200
        detail_job = detail_resp.json()["jobs"][0]
        assert detail_job["branch_name"] == "Bursa Şubesi"
        assert detail_job["editor_url"] == f"/jobs/{job_id}/editor"

        save_resp = client.post(
            f"/api/v1/batches/{batch_id}/jobs/{job_id}/save",
            json={
                "text_fields": {"headline": "Bursa Özel Kampanya Başlığı"},
                "caption": "Bursa şubemize özel fırsatlar başladı.",
            },
        )
        assert save_resp.status_code == 200
        assert save_resp.json()["job"]["text_fields"]["headline"] == "Bursa Özel Kampanya Başlığı"

        enq_resp = client.post(f"/api/v1/batches/{batch_id}/enqueue")
        assert enq_resp.status_code == 200
        assert enq_resp.json()["enqueued_job_ids"] == [job_id]
        assert enq_resp.json()["jobs"][0]["status"] == "RENDER_KUYRUKTA"

        # Medya dosyası oluşmuş ve RENDER_EDILDI durumuna geçmiş işi simüle et
        export_file = tmp_path / "exports" / "bursa_post.png"
        export_file.parent.mkdir(parents=True, exist_ok=True)
        export_file.write_bytes(b"\x89PNG\r\n\x1a\nrendered")
        with sqlite3.connect(tmp_path / "test.db") as conn:
            conn.execute(
                "UPDATE content_jobs SET status = ?, output_media_path = ?, output_dir = ? WHERE id = ?",
                (
                    JobStatus.RENDER_EDILDI.value,
                    str(export_file),
                    str(export_file.parent),
                    job_id,
                ),
            )

        dash_resp = client.get("/api/v1/dashboard", params={"all_dates": True})
        assert dash_resp.status_code == 200
        dash = dash_resp.json()
        assert dash["summary"]["total"] == 1
        assert dash["jobs"][0]["media_url"] == f"/jobs/{job_id}/media"

        dl_resp = client.get(f"/jobs/{job_id}/media", params={"download": 1})
        assert dl_resp.status_code == 200
        assert "attachment" in dl_resp.headers.get("content-disposition", "").lower()

        approve_resp = client.post(f"/api/v1/jobs/{job_id}/approve")
        assert approve_resp.status_code == 200
        assert approve_resp.json()["job"]["status"] == "ONAYLANDI"

        open_resp = client.post(f"/api/v1/jobs/{job_id}/open-folder")
        assert open_resp.status_code == 200
        assert opened_paths == [export_file.resolve()]

        pub_resp = client.post(f"/api/v1/jobs/{job_id}/mark-published")
        assert pub_resp.status_code == 200
        assert pub_resp.json()["job"]["status"] == "PAYLASILDI"
        assert pub_resp.json()["job"]["published_at"] is not None

        rev_resp = client.post(f"/api/v1/jobs/{job_id}/revise")
        assert rev_resp.status_code == 200
        assert rev_resp.json()["job"]["status"] == "REVIZE_GEREKLI"


def test_batch_approve_all_regenerate_retry_and_404(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        client.post("/api/v1/templates/promo_post/approve")
        branch = _create_sample_branch(client, slug="konya", handle="konya_sube")

        create_resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "promo_post",
                "target_date": date.today().isoformat(),
                "shared__campaign_title": "Bahar Kampanyası",
                "branch_ids": [str(branch["id"])],
            },
        )
        assert create_resp.status_code == 201
        batch_id = create_resp.json()["batch_id"]
        job_id = create_resp.json()["jobs"][0]["id"]

        regen_resp = client.post(f"/api/v1/batches/{batch_id}/jobs/{job_id}/regenerate")
        assert regen_resp.status_code == 200
        assert regen_resp.json()["ok"] is True

        with sqlite3.connect(tmp_path / "test.db") as conn:
            conn.execute(
                "UPDATE content_jobs SET status = ? WHERE id = ?",
                (JobStatus.RENDER_EDILDI.value, job_id),
            )
        approve_all_resp = client.post(f"/api/v1/batches/{batch_id}/approve-all")
        assert approve_all_resp.status_code == 200
        assert approve_all_resp.json()["approved_count"] == 1
        assert approve_all_resp.json()["jobs"][0]["status"] == "ONAYLANDI"

        with sqlite3.connect(tmp_path / "test.db") as conn:
            conn.execute(
                "UPDATE content_jobs SET status = ? WHERE id = ?",
                (JobStatus.HATA.value, job_id),
            )
        retry_batch_resp = client.post(f"/api/v1/batches/{batch_id}/jobs/{job_id}/retry")
        assert retry_batch_resp.status_code == 200
        assert retry_batch_resp.json()["job"]["status"] == "RENDER_KUYRUKTA"

        with sqlite3.connect(tmp_path / "test.db") as conn:
            conn.execute(
                "UPDATE content_jobs SET status = ? WHERE id = ?",
                (JobStatus.HATA.value, job_id),
            )
        retry_dash_resp = client.post(f"/api/v1/jobs/{job_id}/retry-render")
        assert retry_dash_resp.status_code == 200
        assert retry_dash_resp.json()["job"]["status"] == "RENDER_KUYRUKTA"

        assert client.get("/api/v1/batches/999999").status_code == 404
        assert client.post("/api/v1/jobs/999999/approve").status_code == 404
        assert client.post("/api/v1/branches/999999/toggle-active").status_code == 404


def test_studio_spa_routes_serve_offline_html(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        for route in ("/studio", "/studio/new"):
            resp = client.get(route)
            assert resp.status_code == 200
            assert "text/html" in resp.headers.get("content-type", "")
            html = resp.text
            assert '<div id="root">' in html
            assert "/static/studio/" in html
            assert "http://" not in html.lower()
            assert "https://" not in html.lower()


def test_studio_missing_bundle_returns_html_fallback_with_root_link(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from app import web_app

    app, _ = _setup_test_app(tmp_path)
    monkeypatch.setattr(web_app, "_STUDIO_INDEX_HTML", tmp_path / "missing" / "index.html")
    with TestClient(app) as client:
        html_resp = client.get("/studio", headers={"Accept": "text/html"})
        assert html_resp.status_code == 503
        assert "text/html" in html_resp.headers.get("content-type", "")
        assert "href='/'" in html_resp.text or 'href="/"' in html_resp.text

        json_resp = client.get("/studio", headers={"Accept": "application/json"})
        assert json_resp.status_code == 503
        assert "detail" in json_resp.json()

        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "/studio" in root_resp.text


def test_favicon_routes_do_not_return_404(tmp_path: Path) -> None:
    app, _ = _setup_test_app(tmp_path)
    with TestClient(app) as client:
        ico_resp = client.get("/favicon.ico")
        assert ico_resp.status_code == 200
        assert "image/svg+xml" in ico_resp.headers.get("content-type", "")
        assert "<svg" in ico_resp.text

        svg_resp = client.get("/static/img/favicon.svg")
        assert svg_resp.status_code == 200
        assert "image/svg+xml" in svg_resp.headers.get("content-type", "")


def test_a12_auto_render_regenerate_background_and_batch_visual_qa(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """A-12: auto_render=true, ai_full_art regenerate_background=true ve toplu batch Vision QA."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    from app.config import Settings
    from app.db.models import CampaignBatch, ContentJob, JobStatus
    from app.services import google_ai_service
    from app.services.branch_service import get_branch
    from app.services.render_worker import ensure_agency_job_background
    from app.services.template_registry import get_template, parse_template_manifest

    def _png_bytes() -> bytes:
        buf = BytesIO()
        Image.new("RGBA", (128, 128), (0, 28, 168, 255)).save(buf, format="PNG")
        return buf.getvalue()

    app, _ = _setup_test_app(tmp_path)
    db_path = tmp_path / "test.db"

    with TestClient(app) as client:
        # 2 şube ekle
        b1 = client.post(
            "/api/v1/branches",
            data={
                "display_name": "Final VIP Kadıköy",
                "handle": "@finalvipkadikoy_a12",
                "city": "İstanbul",
                "district": "Kadıköy",
                "phone": "0216 555 10 10",
                "address": "Caferağa Mah. No:10 Kadıköy",
                "primary_color": "#001CA8",
                "secondary_color": "#FFDE00",
            },
            files={"logo_file": ("logo1.png", _png_bytes(), "image/png")},
        )
        assert b1.status_code == 201, b1.text
        b2 = client.post(
            "/api/v1/branches",
            data={
                "display_name": "Final VIP Beşiktaş",
                "handle": "@finalvipbesiktas_a12",
                "city": "İstanbul",
                "district": "Beşiktaş",
                "phone": "0212 555 20 20",
                "address": "Sinanpaşa Mah. No:20 Beşiktaş",
                "primary_color": "#001CA8",
                "secondary_color": "#FFDE00",
            },
            files={"logo_file": ("logo2.png", _png_bytes(), "image/png")},
        )
        assert b2.status_code == 201, b2.text
        b1_id = b1.json()["branch"]["id"]
        b2_id = b2.json()["branch"]["id"]

        # Özel ai_full_art şablonu oluştur ve aktif et
        tpl_resp = client.post(
            "/api/v1/templates/custom",
            json={
                "name": "A12 Tam Sanat Afişi",
                "brief_tr": "Elektrik mavisi zeminde kırmızı vurgulu TYT yaz kampı duyuru afişi.",
                "activate_immediately": True,
                "recipe": {
                    "schema_version": 1,
                    "format": "POST",
                    "engine_mode": "ai_full_art",
                    "engine_rationale_tr": "Tam sanat afişi.",
                    "headline_highlight": "red_strip",
                    "footer_style": "centered_emblem",
                    "lock_brand_palette": True,
                    "style_reference_ids": [],
                    "art_preset": "royal_blue_doodle",
                    "art_direction_tr": "Kraliyet mavisi stüdyo zemini ve sarı doodle vurgular.",
                    "art_direction_en": "Royal blue studio backdrop with yellow doodle accents.",
                    "fields": [
                        {
                            "name": "campaign_topic",
                            "label": "Kampanya Konusu",
                            "type": "text",
                            "required": True,
                            "max_chars": 80,
                        }
                    ],
                    "sample_values": {"campaign_topic": "TYT Yaz Kampı Başlıyor"},
                },
            },
        )
        assert tpl_resp.status_code == 201, tpl_resp.text
        concept_code = tpl_resp.json()["template"]["code"]

        # 1) auto_render="true" ile parti açıldığında işler anında RENDER_KUYRUKTA olmalı
        create_resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": concept_code,
                "target_date": "2026-12-28",
                "auto_render": "true",
                "branch_ids": [str(b1_id), str(b2_id)],
                "shared__campaign_topic": "TYT Yaz Kampı Başlıyor",
                "shared__engine_mode": "ai_full_art",
                "shared__agency_mode": "ai_full_art",
                "shared__art_preset": "royal_blue_doodle",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        created = create_resp.json()
        assert created["auto_render"] is True
        assert len(created["auto_enqueued_job_ids"]) == 2
        assert all(j["status"] == "RENDER_KUYRUKTA" for j in created["jobs"])

        batch_id = created["batch_id"]
        job1_id = created["jobs"][0]["id"]
        job2_id = created["jobs"][1]["id"]

        # 2) Render edilmiş sahte 1080x1350 PNG + eski AI arka plan ata
        media1 = tmp_path / "out_job1.png"
        media2 = tmp_path / "out_job2.png"
        old_bg = tmp_path / "old_ai_bg.png"
        rich = Image.new("RGB", (1080, 1350), (0, 28, 168))
        d = ImageDraw.Draw(rich)
        d.rectangle([120, 260, 960, 760], fill=(255, 222, 0))
        d.rectangle([160, 320, 920, 680], fill=(227, 6, 19))
        d.rectangle([100, 1120, 980, 1290], fill=(255, 255, 255))
        rich.save(media1)
        rich.save(media2)
        rich.save(old_bg)

        with sqlite3.connect(db_path) as raw:
            raw.execute(
                """
                UPDATE content_jobs
                SET status = ?, output_media_path = ?, background_image_path = ?
                WHERE id = ?
                """,
                (JobStatus.RENDER_EDILDI.value, str(media1), str(old_bg), job1_id),
            )
            raw.execute(
                """
                UPDATE content_jobs
                SET status = ?, output_media_path = ?
                WHERE id = ?
                """,
                (JobStatus.RENDER_EDILDI.value, str(media2), job2_id),
            )

        # 3) Toplu batch Vision QA ($0 mock modda tüm render edilmiş işleri denetler)
        bulk_qa = client.post(f"/api/v1/batches/{batch_id}/visual-qa", params={"mode": "vision"})
        assert bulk_qa.status_code == 200, bulk_qa.text
        qa_body = bulk_qa.json()
        assert qa_body["ok"] is True
        assert qa_body["checked_count"] == 2
        assert qa_body["error_count"] == 0
        assert (
            qa_body["pass_count"] + qa_body["warn_count"] + qa_body["fail_count"]
            == 2
        )

        # 4) Yeni metin kaydet + regenerate_background=True ile retry çağır
        save_resp = client.post(
            f"/api/v1/batches/{batch_id}/jobs/{job1_id}/save",
            json={
                "text_fields": {
                    "headline": "YENİ METİNLE GÜÇLÜ BAŞLA",
                    "subheadline": "Birebir koçluk ve haftalık deneme analizi",
                },
                "caption": "Kadıköy şubemizde TYT yaz kampı başlıyor.",
            },
        )
        assert save_resp.status_code == 200, save_resp.text

        regen_resp = client.post(
            f"/api/v1/batches/{batch_id}/jobs/{job1_id}/retry",
            json={"regenerate_background": True},
        )
        assert regen_resp.status_code == 200, regen_resp.text
        regen_body = regen_resp.json()
        assert regen_body["regenerate_background"] is True
        assert regen_body["job"]["status"] == "RENDER_KUYRUKTA"
        assert regen_body["job"]["background_image_path"] is None

        # 5) ensure_agency_job_background eski görseli kullanmadan güncel başlıkla yeni görsel üretir
        drafts_dir = tmp_path / "ai_drafts_a12"
        drafts_dir.mkdir(parents=True, exist_ok=True)
        captured_calls: list[dict] = []

        def _fake_gen(**kwargs):
            captured_calls.append(kwargs)
            did = "draft_a12regen01"
            rich.save(drafts_dir / f"{did}.png", format="PNG")
            return [{"draft_id": did, "preview_url": f"/api/v1/ai/drafts/{did}"}]

        monkeypatch.setattr(google_ai_service, "generate_background_candidates", _fake_gen)

        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            batch_obj = CampaignBatch.from_row(
                conn.execute("SELECT * FROM campaign_batches WHERE id = ?", (batch_id,)).fetchone()
            )
            job_obj = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job1_id,)).fetchone()
            )
            branch_obj = get_branch(conn, job_obj.branch_id)
            tpl_obj = get_template(conn, batch_obj.concept_code)
            manifest_obj = parse_template_manifest(tpl_obj)

            new_bg = ensure_agency_job_background(
                conn,
                job=job_obj,
                batch=batch_obj,
                branch=branch_obj,
                template=tpl_obj,
                manifest=manifest_obj,
                settings=Settings(_env_file=None, llm_provider="gemini", gemini_api_key="dummy"),
                base_dir=tmp_path,
                campaign_assets_dir=tmp_path / "campaign_assets",
                ai_drafts_dir=drafts_dir,
                genai_client=object(),
            )
            assert new_bg is not None
            assert new_bg != str(old_bg)
            assert len(captured_calls) == 1
            assert captured_calls[0]["headline_tr"] == "YENİ METİNLE GÜÇLÜ BAŞLA"
            reloaded = ContentJob.from_row(
                conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job1_id,)).fetchone()
            )
            assert "_force_regenerate_background" not in reloaded.generated_props



