"""Güvenli Silme Yönetimi (deletion_service + /api/v1 DELETE uçları) testleri."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.db.database import get_connection, init_db, migrate_concept_templates
from app.db.models import JobStatus
from app.services import deletion_service, style_reference_service, template_registry
from app.services.branch_service import BranchCreateInput, create_branch
from app.services.render_worker import MockRenderer, RenderWorker
from app.web_app import create_app


def _make_png_bytes(color: tuple[int, int, int] = (20, 60, 160), size: tuple[int, int] = (64, 80)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpg_bytes(color: tuple[int, int, int] = (200, 180, 40), size: tuple[int, int] = (64, 80)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


def _setup_deletion_app(tmp_path: Path):
    base_dir = tmp_path / "workspace"
    base_dir.mkdir(parents=True, exist_ok=True)
    db_path = base_dir / "data" / "studio.db"
    exports_dir = base_dir / "exports"
    data_exports_dir = base_dir / "data" / "exports"
    templates_dir = base_dir / "templates"
    logos_dir = base_dir / "data" / "assets" / "logos"
    backgrounds_dir = base_dir / "data" / "assets" / "backgrounds"
    previews_dir = base_dir / "data" / "assets" / "previews"
    style_refs_dir = base_dir / "data" / "assets" / "style_references"
    archive_dir = base_dir / "data" / "assets" / "agency_archive"
    backups_dir = base_dir / "_backups"
    git_dir = base_dir / ".git"
    campaign_assets_dir = base_dir / "data" / "campaign_assets"
    job_assets_dir = base_dir / "renderer" / "public" / "_job_assets"

    for d in (
        db_path.parent,
        exports_dir,
        data_exports_dir,
        templates_dir / "promo_post",
        logos_dir,
        backgrounds_dir / "promo_post",
        previews_dir,
        style_refs_dir,
        archive_dir,
        backups_dir,
        git_dir,
        campaign_assets_dir,
        job_assets_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)

    # Korumalı örnek dosyalar (ASLA silinemez)
    env_file = base_dir / ".env"
    env_file.write_text("STUDIO_LLM_PROVIDER=mock\n", encoding="utf-8")
    backup_file = backups_dir / "db_backup.bak"
    backup_file.write_bytes(b"backup-data")
    archive_file = archive_dir / "orig_poster.png"
    archive_file.write_bytes(_make_png_bytes((0, 28, 168)))
    git_file = git_dir / "config"
    git_file.write_text("[core]\n", encoding="utf-8")

    manifest = {
        "code": "promo_post",
        "name": "Tanıtım Postu",
        "version": "1.0.0",
        "description": "Silme testi şablonu",
        "media_type": "post",
        "renderer_composition_id": "PromoPost",
        "width": 1080,
        "height": 1350,
        "fps": 30,
        "duration_seconds": None,
        "duration_frames": 1,
        "shared_fields": [
            {
                "name": "campaign_title",
                "label": "Kampanya Başlığı",
                "type": "text",
                "required": False,
                "max_chars": 60,
            },
            {
                "name": "source_asset",
                "label": "Kaynak Dosya",
                "type": "asset_path",
                "required": False,
            },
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
        "branch_bindings": ["display_name", "primary_color", "secondary_color", "logo_path"],
        "editor": {"enabled": True, "editable_blocks": ["headline"], "photo_orientation": "portrait"},
        "overflow_validated": True,
    }
    template_file = templates_dir / "promo_post" / "template.json"
    template_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    worker = RenderWorker(
        db_path=db_path,
        renderer=MockRenderer(),
        exports_dir=exports_dir,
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
        base_dir=base_dir,
        render_worker=worker,
        start_worker=False,
    )

    return {
        "app": app,
        "base_dir": base_dir,
        "db_path": db_path,
        "exports_dir": exports_dir,
        "data_exports_dir": data_exports_dir,
        "templates_dir": templates_dir,
        "template_file": template_file,
        "logos_dir": logos_dir,
        "backgrounds_dir": backgrounds_dir,
        "style_refs_dir": style_refs_dir,
        "archive_file": archive_file,
        "backup_file": backup_file,
        "env_file": env_file,
        "git_file": git_file,
        "campaign_assets_dir": campaign_assets_dir,
        "job_assets_dir": job_assets_dir,
    }


def _seed_branch(conn: sqlite3.Connection, logos_dir: Path, slug: str, handle: str, *, logo_name: str, logo_dark_name: str | None = None) -> int:
    logo_path = logos_dir / logo_name
    if not logo_path.exists():
        logo_path.write_bytes(_make_png_bytes((255, 255, 255), (32, 32)))
    dark_rel = None
    if logo_dark_name:
        dark_path = logos_dir / logo_dark_name
        if not dark_path.exists():
            dark_path.write_bytes(_make_png_bytes((10, 10, 30), (32, 32)))
        dark_rel = str(dark_path)
    created = create_branch(
        conn,
        BranchCreateInput(
            slug=slug,
            handle=handle,
            display_name=f"{slug.title()} Şubesi",
            city="Ankara",
            district="Çankaya",
            phone_primary="0312 000 00 00",
            logo_path=str(logo_path),
            logo_dark_path=dark_rel,
            primary_color="#001CA8",
            secondary_color="#FFDE00",
        ),
    )
    return created.id


def _seed_batch(conn: sqlite3.Connection, *, shared_params: dict | None = None, target_date: str = "2026-12-22") -> int:
    now_iso = datetime.now(timezone.utc).isoformat()
    with conn:
        cur = conn.execute(
            """
            INSERT INTO campaign_batches (concept_code, concept_version, target_date, shared_params, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("promo_post", "1.0.0", target_date, json.dumps(shared_params or {}, ensure_ascii=False), now_iso),
        )
        return int(cur.lastrowid)


def _seed_job(
    conn: sqlite3.Connection,
    *,
    batch_id: int,
    branch_id: int,
    status: JobStatus = JobStatus.PAYLASILDI,
    output_dir: Path | None = None,
    output_media_path: Path | None = None,
    output_caption_path: Path | None = None,
    output_metadata_path: Path | None = None,
    background_image_path: Path | None = None,
    generated_props: dict | None = None,
) -> int:
    now_iso = datetime.now(timezone.utc).isoformat()
    with conn:
        cur = conn.execute(
            """
            INSERT INTO content_jobs (
                batch_id, branch_id, status, text_fields, caption, hashtags,
                generated_props_json, background_image_path,
                output_dir, output_media_path, output_caption_path, output_metadata_path,
                status_history, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                branch_id,
                status.value,
                json.dumps({"headline": f"Başlık {branch_id}"}, ensure_ascii=False),
                "Örnek açıklama",
                json.dumps(["#egitim"], ensure_ascii=False),
                json.dumps(generated_props or {}, ensure_ascii=False),
                str(background_image_path) if background_image_path else None,
                str(output_dir) if output_dir else None,
                str(output_media_path) if output_media_path else None,
                str(output_caption_path) if output_caption_path else None,
                str(output_metadata_path) if output_metadata_path else None,
                json.dumps([], ensure_ascii=False),
                now_iso,
                now_iso,
            ),
        )
        job_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO job_status_history (job_id, from_status, to_status, actor, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (job_id, None, status.value, "test", "seed", now_iso),
        )
        if status == JobStatus.PAYLASILDI:
            conn.execute(
                """
                INSERT INTO publication_records (job_id, adapter_name, output_dir, media_path, published_at, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (job_id, "local_panel", str(output_dir or ""), str(output_media_path or ""), now_iso, "{}"),
            )
        conn.execute(
            """
            INSERT INTO background_asset_usage (concept_code, filename, cycle_number, job_id, used_at, selection_source)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("promo_post", "shared_bg.jpg", 1, job_id, now_iso, "auto"),
        )
        return job_id


def test_safe_unlink_protects_forbidden_and_outside_paths(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)
    allowed = [env["exports_dir"], env["data_exports_dir"]]

    valid_file = env["exports_dir"] / "ok.jpg"
    valid_file.write_bytes(_make_jpg_bytes())
    assert deletion_service.safe_unlink(valid_file, allowed) is True
    assert not valid_file.exists()

    # Forbidden files MUST NEVER be unlinked even if a broad root is supplied
    broad_roots = [env["base_dir"], env["base_dir"] / "_backups", env["templates_dir"]]
    for protected in (env["backup_file"], env["archive_file"], env["template_file"], env["env_file"], env["git_file"]):
        assert deletion_service.safe_unlink(protected, broad_roots) is False
        assert protected.exists()

    # Outside allowed root
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(_make_jpg_bytes())
    assert deletion_service.safe_unlink(outside, allowed) is False
    assert outside.exists()

    # Directory target cannot be unlinked
    sub_dir = env["exports_dir"] / "subdir"
    sub_dir.mkdir()
    assert deletion_service.safe_unlink(sub_dir, allowed) is False
    assert sub_dir.is_dir()

    # .gitkeep protection
    gitkeep = env["exports_dir"] / ".gitkeep"
    gitkeep.write_text("", encoding="utf-8")
    assert deletion_service.safe_unlink(gitkeep, allowed) is False
    assert gitkeep.exists()

    # Symlink escape check (skip if OS forbids symlink creation without privilege)
    link_path = env["exports_dir"] / "escape_link.env"
    try:
        os.symlink(env["env_file"], link_path)
    except (OSError, NotImplementedError):
        pass
    else:
        assert deletion_service.safe_unlink(link_path, allowed) is False
        assert env["env_file"].exists()


def test_delete_single_job_including_paylasildi_preserves_pool_logo_and_shared_outputs(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)
    shared_bg = env["backgrounds_dir"] / "promo_post" / "shared_bg.jpg"
    shared_bg.write_bytes(_make_jpg_bytes())

    with TestClient(env["app"]) as client:
        with get_connection(env["db_path"]) as conn:
            init_db(conn)
            b1 = _seed_branch(conn, env["logos_dir"], "cankaya", "cankaya_edu", logo_name="cankaya_logo.png")
            b2 = _seed_branch(conn, env["logos_dir"], "batikent", "batikent_edu", logo_name="batikent_logo.png")
            batch_id = _seed_batch(conn)

            out_dir_1 = env["exports_dir"] / "2026-12-22" / "cankaya" / "promo_post-1"
            out_dir_1.mkdir(parents=True, exist_ok=True)
            media_1 = out_dir_1 / "output.jpg"
            caption_1 = out_dir_1 / "caption.txt"
            meta_1 = out_dir_1 / "metadata.json"
            shared_output = env["data_exports_dir"] / "shared_render.jpg"
            media_1.write_bytes(_make_jpg_bytes())
            caption_1.write_text("cap", encoding="utf-8")
            meta_1.write_text("{}", encoding="utf-8")
            shared_output.write_bytes(_make_jpg_bytes())

            j1 = _seed_job(
                conn,
                batch_id=batch_id,
                branch_id=b1,
                status=JobStatus.PAYLASILDI,
                output_dir=out_dir_1,
                output_media_path=media_1,
                output_caption_path=caption_1,
                output_metadata_path=meta_1,
                background_image_path=shared_bg,
            )
            j2 = _seed_job(
                conn,
                batch_id=batch_id,
                branch_id=b2,
                status=JobStatus.ONAYLANDI,
                output_media_path=shared_output,
                background_image_path=shared_bg,
            )
            # _job_assets artığı
            stage_dir = env["job_assets_dir"] / f"job_{j1}_abc123"
            stage_dir.mkdir(parents=True, exist_ok=True)
            stage_file = stage_dir / "01_bg.jpg"
            stage_file.write_bytes(_make_jpg_bytes())

        # Olmayan iş -> 404
        assert client.delete("/api/v1/jobs/99999").status_code == 404

        # PAYLASILDI düzenleme / auto-fix 409 sözleşmesi korunuyor
        assert client.post(f"/api/v1/jobs/{j1}/visual-qa/auto-fix").status_code == 409

        # PAYLASILDI iş silinebilir
        res = client.delete(f"/api/v1/jobs/{j1}")
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["deleted_id"] == j1
        assert body["removed_files_count"] >= 4

        assert not media_1.exists()
        assert not caption_1.exists()
        assert not meta_1.exists()
        assert not stage_file.exists()
        assert not out_dir_1.exists()

        # Havuz görseli, şube logosu ve diğer işin paylaşımlı çıktısı KORUNUR
        assert shared_bg.exists()
        assert (env["logos_dir"] / "cankaya_logo.png").exists()
        assert shared_output.exists()

        with get_connection(env["db_path"]) as conn:
            assert conn.execute("SELECT 1 FROM content_jobs WHERE id = ?", (j1,)).fetchone() is None
            assert conn.execute("SELECT 1 FROM job_status_history WHERE job_id = ?", (j1,)).fetchone() is None
            assert conn.execute("SELECT 1 FROM publication_records WHERE job_id = ?", (j1,)).fetchone() is None
            assert conn.execute("SELECT 1 FROM background_asset_usage WHERE job_id = ?", (j1,)).fetchone() is None
            assert conn.execute("SELECT 1 FROM content_jobs WHERE id = ?", (j2,)).fetchone() is not None


def test_queued_job_requires_force_and_bulk_delete(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)

    with TestClient(env["app"]) as client:
        with get_connection(env["db_path"]) as conn:
            init_db(conn)
            b1 = _seed_branch(conn, env["logos_dir"], "sube-a", "sube_a", logo_name="logo_a.png")
            b2 = _seed_branch(conn, env["logos_dir"], "sube-b", "sube_b", logo_name="logo_b.png")
            b3 = _seed_branch(conn, env["logos_dir"], "sube-c", "sube_c", logo_name="logo_c.png")
            batch_id = _seed_batch(conn)

            partial_file = env["exports_dir"] / "partial_queued.jpg"
            partial_file.write_bytes(_make_jpg_bytes())
            done_file = env["exports_dir"] / "done_job.jpg"
            done_file.write_bytes(_make_jpg_bytes())

            j_queued = _seed_job(
                conn,
                batch_id=batch_id,
                branch_id=b1,
                status=JobStatus.RENDER_KUYRUKTA,
                output_media_path=partial_file,
            )
            j_done = _seed_job(
                conn,
                batch_id=batch_id,
                branch_id=b2,
                status=JobStatus.ONAYLANDI,
                output_media_path=done_file,
            )
            j_queued_2 = _seed_job(
                conn,
                batch_id=batch_id,
                branch_id=b3,
                status=JobStatus.RENDER_KUYRUKTA,
            )

        # force=false -> 409
        r_conflict = client.delete(f"/api/v1/jobs/{j_queued}?force=false")
        assert r_conflict.status_code == 409
        assert "Aktif render" in r_conflict.json()["detail"]
        assert partial_file.exists()

        # Toplu silme (force=false): onaylıyı siler, kuyruktakini ve olmayanı atlar
        r_bulk = client.post(
            "/api/v1/jobs/bulk-delete",
            json={"job_ids": [j_done, j_queued, 98765], "force": False},
        )
        assert r_bulk.status_code == 200
        bulk_data = r_bulk.json()
        assert bulk_data["deleted_ids"] == [j_done]
        assert set(bulk_data["skipped_ids"]) == {j_queued, 98765}
        assert bulk_data["removed_files_count"] == 1
        assert not done_file.exists()
        assert partial_file.exists()

        # force=true -> kuyruktaki iş ve yarım çıktı temizlenir
        r_force = client.delete(f"/api/v1/jobs/{j_queued}?force=true")
        assert r_force.status_code == 200
        assert r_force.json()["forced"] is True
        assert not partial_file.exists()

        # bulk-delete force=true -> ikinci kuyruktaki iş de silinir
        r_bulk_force = client.post(
            "/api/v1/jobs/bulk-delete",
            json={"job_ids": [j_queued_2], "force": True},
        )
        assert r_bulk_force.status_code == 200
        assert r_bulk_force.json()["deleted_ids"] == [j_queued_2]


def test_delete_batch_cascades_and_cleans_only_unreferenced_campaign_assets(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)
    shared_bg = env["backgrounds_dir"] / "promo_post" / "pool_keep.jpg"
    shared_bg.write_bytes(_make_jpg_bytes())

    unique_asset = env["campaign_assets_dir"] / "only_batch1.mp4"
    unique_asset.write_bytes(b"unique-video")
    shared_asset = env["campaign_assets_dir"] / "shared_both.mp4"
    shared_asset.write_bytes(b"shared-video")

    with TestClient(env["app"]) as client:
        with get_connection(env["db_path"]) as conn:
            init_db(conn)
            b1 = _seed_branch(conn, env["logos_dir"], "kizilay", "kizilay_edu", logo_name="kizilay.png")
            batch_1 = _seed_batch(
                conn,
                shared_params={
                    "source_video_path": str(unique_asset),
                    "shared_clip": str(shared_asset),
                },
            )
            batch_2 = _seed_batch(
                conn,
                shared_params={"source_video_path": str(shared_asset)},
            )
            out_1 = env["exports_dir"] / "2026-12-22" / "kizilay" / "promo_post-10"
            out_1.mkdir(parents=True, exist_ok=True)
            media_1 = out_1 / "out.jpg"
            media_1.write_bytes(_make_jpg_bytes())

            j1 = _seed_job(
                conn,
                batch_id=batch_1,
                branch_id=b1,
                status=JobStatus.RENDER_KUYRUKTA,
                output_dir=out_1,
                output_media_path=media_1,
                background_image_path=shared_bg,
            )
            j2 = _seed_job(
                conn,
                batch_id=batch_2,
                branch_id=b1,
                status=JobStatus.METIN_HAZIR,
            )

        assert client.delete("/api/v1/batches/99999").status_code == 404

        # İçinde RENDER_KUYRUKTA iş var -> force=false iken 409
        assert client.delete(f"/api/v1/batches/{batch_1}?force=false").status_code == 409
        assert media_1.exists()
        assert unique_asset.exists()

        # force=true -> parti + tüm alt işler + çıktılar + benzersiz ham yükleme silinir
        res = client.delete(f"/api/v1/batches/{batch_1}?force=true")
        assert res.status_code == 200
        body = res.json()
        assert body["deleted_batch_id"] == batch_1
        assert body["deleted_job_ids"] == [j1]
        assert body["removed_campaign_assets_count"] == 1
        assert not media_1.exists()
        assert not unique_asset.exists()

        # Ortak ham yükleme, paylaşımlı havuz ve şube logosu KORUNUR
        assert shared_asset.exists()
        assert shared_bg.exists()
        assert (env["logos_dir"] / "kizilay.png").exists()

        with get_connection(env["db_path"]) as conn:
            assert conn.execute("SELECT 1 FROM campaign_batches WHERE id = ?", (batch_1,)).fetchone() is None
            assert conn.execute("SELECT 1 FROM content_jobs WHERE id = ?", (j1,)).fetchone() is None
            assert conn.execute("SELECT 1 FROM content_jobs WHERE id = ?", (j2,)).fetchone() is not None


def test_delete_branch_conflict_and_cascade_logo_cleanup(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)

    with TestClient(env["app"]) as client:
        with get_connection(env["db_path"]) as conn:
            init_db(conn)
            b1 = _seed_branch(
                conn,
                env["logos_dir"],
                "emek",
                "emek_edu",
                logo_name="emek_unique.png",
                logo_dark_name="shared_dark.png",
            )
            b2 = _seed_branch(
                conn,
                env["logos_dir"],
                "bahceli",
                "bahceli_edu",
                logo_name="bahceli_unique.png",
                logo_dark_name="shared_dark.png",
            )
            b_empty = _seed_branch(
                conn,
                env["logos_dir"],
                "bos-sube",
                "bos_sube",
                logo_name="bos_unique.png",
            )
            batch_id_1 = _seed_batch(conn, target_date="2026-12-22")
            batch_id_2 = _seed_batch(conn, target_date="2026-12-23")
            media_1 = env["exports_dir"] / "emek_1.jpg"
            media_2 = env["exports_dir"] / "emek_2.jpg"
            media_1.write_bytes(_make_jpg_bytes())
            media_2.write_bytes(_make_jpg_bytes())
            _seed_job(conn, batch_id=batch_id_1, branch_id=b1, status=JobStatus.ONAYLANDI, output_media_path=media_1)
            _seed_job(conn, batch_id=batch_id_2, branch_id=b1, status=JobStatus.PAYLASILDI, output_media_path=media_2)

        assert client.delete("/api/v1/branches/99999").status_code == 404

        # Bağlı işsiz şube doğrudan silinir ve logosu kalkar
        r_empty = client.delete(f"/api/v1/branches/{b_empty}?cascade=false")
        assert r_empty.status_code == 200
        assert r_empty.json()["removed_logos_count"] == 1
        assert not (env["logos_dir"] / "bos_unique.png").exists()

        # Bağlı işli şube cascade=false -> 409 + linked_jobs_count=2
        r_conflict = client.delete(f"/api/v1/branches/{b1}?cascade=false")
        assert r_conflict.status_code == 409
        assert r_conflict.json()["linked_jobs_count"] == 2
        assert media_1.exists()
        assert (env["logos_dir"] / "emek_unique.png").exists()

        # cascade=true -> şube, 2 iş, çıktıları ve benzersiz logo silinir; ortak logo korunur
        r_cascade = client.delete(f"/api/v1/branches/{b1}?cascade=true")
        assert r_cascade.status_code == 200
        c_body = r_cascade.json()
        assert c_body["deleted_jobs_count"] == 2
        assert c_body["removed_logos_count"] == 1
        assert not media_1.exists()
        assert not media_2.exists()
        assert not (env["logos_dir"] / "emek_unique.png").exists()
        assert (env["logos_dir"] / "shared_dark.png").exists()
        assert (env["logos_dir"] / "bahceli_unique.png").exists()

        with get_connection(env["db_path"]) as conn:
            assert conn.execute("SELECT 1 FROM branch_accounts WHERE id = ?", (b1,)).fetchone() is None
            assert conn.execute("SELECT COUNT(*) FROM content_jobs WHERE branch_id = ?", (b1,)).fetchone()[0] == 0
            assert conn.execute("SELECT 1 FROM branch_accounts WHERE id = ?", (b2,)).fetchone() is not None


def test_delete_background_asset_and_traversal_guards(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)
    bg_a = env["backgrounds_dir"] / "promo_post" / "bg_a.jpg"
    bg_b = env["backgrounds_dir"] / "promo_post" / "bg_b.png"
    gitkeep = env["backgrounds_dir"] / "promo_post" / ".gitkeep"
    bg_a.write_bytes(_make_jpg_bytes())
    bg_b.write_bytes(_make_png_bytes())
    gitkeep.write_text("", encoding="utf-8")

    with TestClient(env["app"]) as client:
        # Query param ile güvenli silme
        r1 = client.delete("/api/v1/backgrounds", params={"path": "promo_post/bg_a.jpg"})
        assert r1.status_code == 200
        assert r1.json()["ok"] is True
        assert not bg_a.exists()

        # JSON body ile güvenli silme
        r2 = client.request("DELETE", "/api/v1/backgrounds", json={"path": "data/assets/backgrounds/promo_post/bg_b.png"})
        assert r2.status_code == 200
        assert not bg_b.exists()

        # Olmayan görsel -> 404
        assert client.delete("/api/v1/backgrounds", params={"path": "promo_post/missing.jpg"}).status_code == 404

        # Path-traversal, klasör ve korumalı dizin girişimleri -> 400
        bad_paths = [
            "../../../.env",
            "../../_backups/db_backup.bak",
            "../agency_archive/orig_poster.png",
            "data/assets/agency_archive/orig_poster.png",
            "promo_post",
            "promo_post/.gitkeep",
            "promo_post/not_image.txt",
            str(env["env_file"]),
            str(env["backup_file"]),
            "",
        ]
        for bad in bad_paths:
            resp = client.delete("/api/v1/backgrounds", params={"path": bad})
            assert resp.status_code == 400, f"Beklenen 400, alınan {resp.status_code} ({bad!r})"

        # Korumalı dosyalar sağlam
        assert env["env_file"].exists()
        assert env["backup_file"].exists()
        assert env["archive_file"].exists()
        assert env["template_file"].exists()
        assert env["git_file"].exists()
        assert gitkeep.exists()


def test_delete_style_reference_never_touches_agency_archive(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)
    ref_file = env["style_refs_dir"] / "ref_abcd1234__royal_blue_sample.png"
    ref_file.write_bytes(_make_png_bytes((0, 28, 168)))
    manifest_path = env["style_refs_dir"] / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "total_references": 1,
                "references": [
                    {
                        "id": "ref_abcd1234",
                        "filename": ref_file.name,
                        "category": "royal_blue_doodle",
                        "label": "Sample Ref",
                        "is_sliced_single": True,
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    with TestClient(env["app"]) as client:
        res = client.delete("/api/v1/agency/style-references/ref_abcd1234")
        assert res.status_code == 200
        assert res.json()["ok"] is True
        assert not ref_file.exists()
        assert env["archive_file"].exists()
        updated_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert updated_manifest["total_references"] == 0
        assert updated_manifest["references"] == []
        # Traversal ref_id engeli
        bad = client.delete("/api/v1/agency/style-references/..%2Fagency_archive")
        assert bad.status_code in (403, 404)
        assert env["archive_file"].exists()


def _write_extra_template_manifest(
    templates_dir: Path,
    code: str,
    name: str,
    *,
    version: str = "1.0.0",
    is_active: bool = False,
) -> Path:
    tpl_dir = templates_dir / code
    tpl_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "code": code,
        "name": name,
        "version": version,
        "description": f"{name} açıklaması",
        "media_type": "post",
        "renderer_composition_id": "PromoPost",
        "width": 1080,
        "height": 1350,
        "fps": 30,
        "duration_seconds": None,
        "duration_frames": 1,
        "shared_fields": [
            {
                "name": "campaign_title",
                "label": "Kampanya Başlığı",
                "type": "text",
                "required": False,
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
        "branch_bindings": ["display_name", "primary_color", "secondary_color", "logo_path"],
        "editor": {"enabled": True, "editable_blocks": ["headline"], "photo_orientation": "portrait"},
        "overflow_validated": True,
        "is_active": is_active,
    }
    manifest_path = tpl_dir / "template.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


def test_delete_template_single_conflict_cascade_and_disk_safety(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)
    shared_bg = env["backgrounds_dir"] / "promo_post" / "keep_bg.jpg"
    shared_bg.write_bytes(_make_jpg_bytes())
    unique_asset = env["campaign_assets_dir"] / "promo_only.mp4"
    unique_asset.write_bytes(b"promo-video")

    with TestClient(env["app"]) as client:
        with get_connection(env["db_path"]) as conn:
            init_db(conn)
            # Tekrarlı migrasyon güvenli ve idempotent olmalı
            assert migrate_concept_templates(conn) == []
            b1 = _seed_branch(conn, env["logos_dir"], "kecioren", "kecioren_edu", logo_name="kecioren.png")
            batch_id = _seed_batch(
                conn,
                shared_params={"source_video_path": str(unique_asset)},
            )
            out_dir = env["exports_dir"] / "2026-12-22" / "kecioren" / "promo_post-99"
            out_dir.mkdir(parents=True, exist_ok=True)
            media = out_dir / "output.jpg"
            media.write_bytes(_make_jpg_bytes())
            _seed_job(
                conn,
                batch_id=batch_id,
                branch_id=b1,
                status=JobStatus.ONAYLANDI,
                output_dir=out_dir,
                output_media_path=media,
                background_image_path=shared_bg,
            )

        # Olmayan şablon -> 404
        assert client.delete("/api/v1/templates/nonexistent_tpl").status_code == 404

        # Bağlı parti + iş var, cascade=false -> 409 + linked counts
        r_conflict = client.delete("/api/v1/templates/promo_post?cascade=false")
        assert r_conflict.status_code == 409
        conflict = r_conflict.json()
        assert conflict["linked_batches_count"] == 1
        assert conflict["linked_jobs_count"] == 1
        assert media.exists()
        assert env["template_file"].exists()

        # cascade=true -> bağlı parti/iş/çıktı temizlenir, şablon soft-delete edilir
        r_del = client.delete("/api/v1/templates/promo_post?cascade=true")
        assert r_del.status_code == 200
        body = r_del.json()
        assert body["ok"] is True
        assert body["deleted_code"] == "promo_post"
        assert body["is_deleted"] is True
        assert body["deleted_at"] is not None
        assert body["deleted_batches_count"] == 1
        assert body["deleted_jobs_count"] == 1
        assert body["removed_campaign_assets_count"] == 1

        assert not media.exists()
        assert not unique_asset.exists()
        # Diskteki manifest ve korumalı dosyalar ASLA silinmez
        assert env["template_file"].exists()
        assert shared_bg.exists()
        assert env["env_file"].exists()
        assert env["backup_file"].exists()
        assert env["archive_file"].exists()

        # GET /api/v1/templates varsayılan olarak silinenleri gizler
        r_default = client.get("/api/v1/templates")
        assert r_default.status_code == 200
        assert r_default.json()["templates"] == []

        # include_deleted=true ile görünür ve is_deleted=True, is_active=False, is_selectable=False
        r_all = client.get("/api/v1/templates?include_deleted=true")
        assert r_all.status_code == 200
        items = r_all.json()["templates"]
        assert len(items) == 1
        assert items[0]["code"] == "promo_post"
        assert items[0]["is_deleted"] is True
        assert items[0]["is_active"] is False
        assert items[0]["is_selectable"] is False
        assert items[0]["deleted_at"] is not None

        # Silinen şablon onaylanamaz
        assert client.post("/api/v1/templates/promo_post/approve").status_code == 400

        with get_connection(env["db_path"]) as conn:
            assert conn.execute("SELECT COUNT(*) FROM campaign_batches WHERE concept_code = 'promo_post'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM content_jobs").fetchone()[0] == 0
            row = conn.execute(
                "SELECT is_deleted, is_active, deleted_at FROM concept_templates WHERE code = 'promo_post'"
            ).fetchone()
            assert row["is_deleted"] == 1
            assert row["is_active"] == 0
            assert row["deleted_at"] is not None


def test_bulk_delete_pending_templates_restart_persistence_and_restore(tmp_path: Path):
    env = _setup_deletion_app(tmp_path)
    pending_a_file = _write_extra_template_manifest(env["templates_dir"], "pending_a", "Bekleyen A")
    pending_b_file = _write_extra_template_manifest(env["templates_dir"], "pending_b", "Bekleyen B")
    pending_linked_file = _write_extra_template_manifest(
        env["templates_dir"], "pending_linked", "Bağlı Bekleyen"
    )

    with TestClient(env["app"]) as client:
        with get_connection(env["db_path"]) as conn:
            b1 = _seed_branch(conn, env["logos_dir"], "mamak", "mamak_edu", logo_name="mamak.png")
            now_iso = datetime.now(timezone.utc).isoformat()
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO campaign_batches (concept_code, concept_version, target_date, shared_params, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("pending_linked", "1.0.0", "2026-12-22", "{}", now_iso),
                )
                linked_batch_id = int(cur.lastrowid)
            _seed_job(conn, batch_id=linked_batch_id, branch_id=b1, status=JobStatus.METIN_HAZIR)

        # İlk bulk-delete (cascade=false): pending_a & pending_b silinir, pending_linked & missing atlanır
        r_bulk = client.post(
            "/api/v1/templates/bulk-delete",
            json={
                "concept_codes": ["pending_a", "pending_b", "pending_linked", "missing_tpl"],
                "cascade": False,
                "force": False,
            },
        )
        assert r_bulk.status_code == 200
        bulk = r_bulk.json()
        assert bulk["deleted_codes"] == ["pending_a", "pending_b"]
        assert set(bulk["skipped_codes"]) == {"pending_linked", "missing_tpl"}
        assert bulk["linked_summary"]["total_batches"] == 1
        assert bulk["linked_summary"]["total_jobs"] == 1
        assert bulk["linked_summary"]["by_code"]["pending_linked"] == {
            "linked_batches_count": 1,
            "linked_jobs_count": 1,
        }

        # Diskteki manifestlerin hiçbiri silinmedi
        assert pending_a_file.exists()
        assert pending_b_file.exists()
        assert pending_linked_file.exists()

        # Varsayılan liste silinen pending_a & pending_b'yi göstermez
        codes_visible = {t["code"] for t in client.get("/api/v1/templates").json()["templates"]}
        assert codes_visible == {"promo_post", "pending_linked"}

        # Manifest sürümü ve is_active değişse dahi sync_templates (restart) silinenleri ASLA geri açmaz
        _write_extra_template_manifest(
            env["templates_dir"],
            "pending_a",
            "Bekleyen A Yeniden",
            version="2.0.0",
            is_active=True,
        )
        with get_connection(env["db_path"]) as conn:
            before_row = conn.execute(
                "SELECT deleted_at FROM concept_templates WHERE code = 'pending_a'"
            ).fetchone()
            template_registry.sync_templates(conn, env["templates_dir"])
            after_row = conn.execute(
                "SELECT is_deleted, is_active, deleted_at FROM concept_templates WHERE code = 'pending_a'"
            ).fetchone()
            assert after_row["is_deleted"] == 1
            assert after_row["is_active"] == 0
            assert after_row["deleted_at"] == before_row["deleted_at"]

        # Yeniden uygulama örneği oluştur (tam restart simülasyonu)
        restarted_worker = RenderWorker(
            db_path=env["db_path"],
            renderer=MockRenderer(),
            exports_dir=env["exports_dir"],
        )
        restarted_app = create_app(
            db_path=env["db_path"],
            exports_dir=env["exports_dir"],
            templates_dir=env["templates_dir"],
            logos_dir=env["logos_dir"],
            campaign_assets_dir=env["campaign_assets_dir"],
            backgrounds_dir=env["backgrounds_dir"],
            previews_dir=env["base_dir"] / "data" / "assets" / "previews",
            style_references_dir=env["style_refs_dir"],
            base_dir=env["base_dir"],
            render_worker=restarted_worker,
            start_worker=False,
        )
        with TestClient(restarted_app) as restarted_client:
            restarted_visible = {
                t["code"] for t in restarted_client.get("/api/v1/templates").json()["templates"]
            }
            assert "pending_a" not in restarted_visible
            assert "pending_b" not in restarted_visible

            # cascade=true ile bağlı onay bekleyen de tek işlemde temizlenir
            r_bulk_cascade = restarted_client.post(
                "/api/v1/templates/bulk-delete",
                json={"concept_codes": ["pending_linked", "pending_a"], "cascade": True},
            )
            assert r_bulk_cascade.status_code == 200
            bc = r_bulk_cascade.json()
            assert bc["deleted_codes"] == ["pending_linked"]
            assert bc["skipped_codes"] == ["pending_a"]
            assert bc["deleted_batches_count"] == 1
            assert bc["deleted_jobs_count"] == 1

            # Restore: olmayan -> 404, var olan -> is_deleted=0, deleted_at=NULL
            assert restarted_client.post("/api/v1/templates/missing_tpl/restore").status_code == 404
            r_restore = restarted_client.post("/api/v1/templates/pending_b/restore")
            assert r_restore.status_code == 200
            restored = r_restore.json()
            assert restored["ok"] is True
            assert restored["restored_code"] == "pending_b"
            assert restored["is_deleted"] is False
            assert restored["deleted_at"] is None
            assert restored["template"]["is_deleted"] is False

            after_restore = {
                t["code"] for t in restarted_client.get("/api/v1/templates").json()["templates"]
            }
            assert after_restore == {"promo_post", "pending_b"}
