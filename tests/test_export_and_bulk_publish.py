"""Toplu dağıtım paketi (ZIP), path-traversal koruması ve toplu PAYLASILDI testleri."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.db.database import get_connection
from app.db.models import JobStatus
from app.web_app import create_app


def _write_manifest(
    templates_dir: Path,
    *,
    code: str,
    name: str,
    media_type: str = "post",
    width: int = 1080,
    height: int = 1350,
) -> None:
    tpl_dir = templates_dir / code
    tpl_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "code": code,
        "name": name,
        "version": "1.0.0",
        "description": "Test şablonu",
        "media_type": media_type,
        "renderer_composition_id": "TestComp",
        "width": width,
        "height": height,
        "fps": 30,
        "duration_frames": 1 if media_type == "post" else 150,
        "shared_fields": [],
        "text_fields": [
            {
                "name": "headline",
                "label": "Başlık",
                "max_chars": 80,
                "required": True,
                "type": "text",
                "max_lines": 2,
            }
        ],
        "branch_bindings": ["display_name", "primary_color", "secondary_color"],
        "overflow_validated": True,
    }
    (tpl_dir / "template.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _setup_export_app(tmp_path: Path):
    templates_dir = tmp_path / "templates"
    _write_manifest(templates_dir, code="promo_post", name="Tanıtım Postu", media_type="post")
    _write_manifest(
        templates_dir,
        code="yks_reels",
        name="YKS Reels",
        media_type="reels",
        width=1080,
        height=1920,
    )

    db_path = tmp_path / "studio_export_test.db"
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)

    app = create_app(
        db_path=db_path,
        exports_dir=exports_dir,
        templates_dir=templates_dir,
        logos_dir=tmp_path / "logos",
        campaign_assets_dir=tmp_path / "campaign_assets",
        backgrounds_dir=tmp_path / "backgrounds",
        base_dir=tmp_path,
        start_worker=False,
    )
    return app, db_path, exports_dir


def _insert_branch(
    db_path: Path,
    *,
    slug: str,
    display_name: str,
    handle: str,
    city: str = "İstanbul",
    district: str = "Kadıköy",
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO branch_accounts (
                slug, handle, display_name, city, district, phone, logo_path,
                primary_color, secondary_color, font_family, tone_notes,
                default_hashtags, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                slug,
                handle,
                display_name,
                city,
                district,
                "0216 000 00 00",
                None,
                "#112233",
                "#445566",
                "Inter",
                "Samimi",
                json.dumps(["#yks"], ensure_ascii=False),
                1,
                now,
                now,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def _insert_batch(
    db_path: Path,
    *,
    concept_code: str = "promo_post",
    target_date: str = "2026-12-14",
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO campaign_batches (
                concept_code, concept_version, target_date, shared_params, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (concept_code, "1.0.0", target_date, "{}", now),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def _insert_job(
    db_path: Path,
    *,
    batch_id: int,
    branch_id: int,
    status: JobStatus,
    media_path: str | None = None,
    caption: str = "",
    hashtags: list[str] | None = None,
    text_fields: dict[str, str] | None = None,
    published_at: str | None = None,
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO content_jobs (
                batch_id, branch_id, status, text_fields, caption, hashtags,
                output_media_path, published_at, revision, status_history,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                branch_id,
                status.value,
                json.dumps(text_fields or {}, ensure_ascii=False),
                caption,
                json.dumps(hashtags or [], ensure_ascii=False),
                media_path,
                published_at,
                0,
                "[]",
                now,
                now,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def _create_media_file(exports_dir: Path, rel_path: str, payload: bytes = b"FAKEJPEGDATA") -> Path:
    target = exports_dir / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return target


def test_batch_zip_export_default_and_include_rendered(tmp_path: Path) -> None:
    app, db_path, exports_dir = _setup_export_app(tmp_path)
    with TestClient(app) as client:
        b1 = _insert_branch(
            db_path,
            slug="kadikoy-sube",
            display_name="Kadıköy Şubesi",
            handle="kadikoy_sube",
        )
        b2 = _insert_branch(
            db_path,
            slug="sisli-merkez",
            display_name="Şişli Öğrenci Merkezi",
            handle="sisli_merkez",
        )
        b3 = _insert_branch(
            db_path,
            slug="cankaya-sube",
            display_name="Çankaya Şubesi",
            handle="cankaya_sube",
        )
        b4 = _insert_branch(
            db_path,
            slug="izmir-sube",
            display_name="İzmir Şubesi",
            handle="izmir_sube",
        )

        batch_id = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-14")

        m1 = _create_media_file(exports_dir, "2026-12-14/kadikoy-sube/out1.jpg", b"\xff\xd8\xff\xe0JPG1")
        m2 = _create_media_file(exports_dir, "2026-12-14/sisli-merkez/out2.jpg", b"\xff\xd8\xff\xe0JPG2")
        m3 = _create_media_file(exports_dir, "2026-12-14/cankaya-sube/out3.jpg", b"\xff\xd8\xff\xe0JPG3")

        _insert_job(
            db_path,
            batch_id=batch_id,
            branch_id=b1,
            status=JobStatus.ONAYLANDI,
            media_path=str(m1),
            caption="Kadıköy şubemizde bursluluk sınavı başlıyor!",
            hashtags=["#kadikoy", "bursluluk"],
            text_fields={"hook": "Erken kayıt fırsatını kaçırma!"},
        )
        _insert_job(
            db_path,
            batch_id=batch_id,
            branch_id=b2,
            status=JobStatus.PAYLASILDI,
            media_path=str(m2),
            caption="Şişli öğrencileri için özel deneme programı.",
            hashtags=["#sisli", "#yks"],
            published_at="2026-12-14T10:30:00+00:00",
        )
        _insert_job(
            db_path,
            batch_id=batch_id,
            branch_id=b3,
            status=JobStatus.RENDER_EDILDI,
            media_path=str(m3),
            caption="Çankaya render edildi ama henüz onaylanmadı.",
        )
        _insert_job(
            db_path,
            batch_id=batch_id,
            branch_id=b4,
            status=JobStatus.TASLAK,
            media_path=None,
            caption="Taslak iş",
        )

        # 1. Default export (only ONAYLANDI + PAYLASILDI)
        resp = client.get(f"/api/v1/batches/{batch_id}/export.zip")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/zip")
        assert (
            f'filename="parti-{batch_id}-promo_post-20261214.zip"'
            in resp.headers["content-disposition"]
        )

        with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
            assert zf.testzip() is None
            names = set(zf.namelist())
            assert "kadikoy-sube/kadikoy-sube_promo_post_20261214.jpg" in names
            assert "kadikoy-sube/aciklama.txt" in names
            assert "sisli-merkez/sisli-merkez_promo_post_20261214.jpg" in names
            assert "sisli-merkez/aciklama.txt" in names
            assert "dagitim_ozeti.csv" in names
            assert "eksik_dosyalar.txt" not in names
            # RENDER_EDILDI and TASLAK excluded by default
            assert not any(n.startswith("cankaya-sube/") for n in names)
            assert not any(n.startswith("izmir-sube/") for n in names)

            # aciklama.txt must be UTF-8 WITHOUT BOM
            cap_bytes = zf.read("kadikoy-sube/aciklama.txt")
            assert not cap_bytes.startswith(b"\xef\xbb\xbf")
            cap_text = cap_bytes.decode("utf-8")
            assert "Erken kayıt fırsatını kaçırma!" in cap_text
            assert "Kadıköy şubemizde bursluluk sınavı başlıyor!" in cap_text
            assert "#kadikoy #bursluluk" in cap_text
            assert "@kadikoy_sube" in cap_text

            # dagitim_ozeti.csv must be UTF-8-SIG (with BOM) and preserve Turkish chars
            csv_bytes = zf.read("dagitim_ozeti.csv")
            assert csv_bytes.startswith(b"\xef\xbb\xbf")
            rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
            assert len(rows) == 2
            assert list(rows[0].keys()) == [
                "job_id",
                "branch_name",
                "handle",
                "concept_code",
                "status",
                "media_file",
                "caption_file",
                "published_at",
            ]
            branch_names = {r["branch_name"] for r in rows}
            assert "Kadıköy Şubesi" in branch_names
            assert "Şişli Öğrenci Merkezi" in branch_names

        # 2. include_rendered=true includes RENDER_EDILDI too (still excludes TASLAK)
        resp_inc = client.get(f"/api/v1/batches/{batch_id}/export.zip?include_rendered=true")
        assert resp_inc.status_code == 200
        with zipfile.ZipFile(io.BytesIO(resp_inc.content), "r") as zf:
            assert zf.testzip() is None
            names = set(zf.namelist())
            assert "cankaya-sube/cankaya-sube_promo_post_20261214.jpg" in names
            assert "cankaya-sube/aciklama.txt" in names
            assert not any(n.startswith("izmir-sube/") for n in names)

        # 3. Nonexistent batch -> 404 Turkish JSON
        resp_404 = client.get("/api/v1/batches/999999/export.zip")
        assert resp_404.status_code == 404
        assert "detail" in resp_404.json()


def test_multi_job_branch_collision_safety_and_reels_mp4(tmp_path: Path) -> None:
    app, db_path, exports_dir = _setup_export_app(tmp_path)
    with TestClient(app) as client:
        branch_id = _insert_branch(
            db_path,
            slug="besiktas-sube",
            display_name="Beşiktaş Şubesi",
            handle="besiktas_sube",
        )
        batch_post = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-14")
        batch_reels = _insert_batch(db_path, concept_code="yks_reels", target_date="2026-12-14")

        m_post = _create_media_file(exports_dir, "2026-12-14/besiktas-sube/post.jpg", b"JPGDATA")
        m_reels = _create_media_file(exports_dir, "2026-12-14/besiktas-sube/reels.mp4", b"MP4DATA" * 100)

        j1 = _insert_job(
            db_path,
            batch_id=batch_post,
            branch_id=branch_id,
            status=JobStatus.ONAYLANDI,
            media_path=str(m_post),
            caption="Post açıklaması",
        )
        j2 = _insert_job(
            db_path,
            batch_id=batch_reels,
            branch_id=branch_id,
            status=JobStatus.ONAYLANDI,
            media_path=str(m_reels),
            caption="Reels açıklaması",
        )

        resp = client.get(f"/api/v1/dashboard/export.zip?all_dates=true&branch_id={branch_id}")
        assert resp.status_code == 200
        assert 'filename="dagitim-besiktas-sube-' in resp.headers["content-disposition"]

        with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
            assert zf.testzip() is None
            names = set(zf.namelist())
            assert f"besiktas-sube/besiktas-sube_promo_post_20261214_is{j1}.jpg" in names
            assert f"besiktas-sube/besiktas-sube_promo_post_20261214_is{j1}_aciklama.txt" in names
            assert f"besiktas-sube/besiktas-sube_yks_reels_20261214_is{j2}.mp4" in names
            assert f"besiktas-sube/besiktas-sube_yks_reels_20261214_is{j2}_aciklama.txt" in names

            csv_rows = list(
                csv.DictReader(io.StringIO(zf.read("dagitim_ozeti.csv").decode("utf-8-sig")))
            )
            assert len(csv_rows) == 2
            assert {r["media_file"] for r in csv_rows} == {
                f"besiktas-sube/besiktas-sube_promo_post_20261214_is{j1}.jpg",
                f"besiktas-sube/besiktas-sube_yks_reels_20261214_is{j2}.mp4",
            }


def test_missing_media_report_and_zero_valid_jobs_error(tmp_path: Path) -> None:
    app, db_path, exports_dir = _setup_export_app(tmp_path)
    with TestClient(app) as client:
        b1 = _insert_branch(db_path, slug="sube-bir", display_name="Şube Bir", handle="sube1")
        b2 = _insert_branch(db_path, slug="sube-iki", display_name="Şube İki", handle="sube2")
        batch_partial = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-14")

        m1 = _create_media_file(exports_dir, "2026-12-14/sube-bir/valid.jpg", b"VALIDJPG")
        missing_path = exports_dir / "2026-12-14/sube-iki/deleted.jpg"

        _insert_job(
            db_path,
            batch_id=batch_partial,
            branch_id=b1,
            status=JobStatus.ONAYLANDI,
            media_path=str(m1),
            caption="Geçerli iş",
        )
        missing_job_id = _insert_job(
            db_path,
            batch_id=batch_partial,
            branch_id=b2,
            status=JobStatus.ONAYLANDI,
            media_path=str(missing_path),
            caption="Silinmiş medya işi",
        )

        resp = client.get(f"/api/v1/batches/{batch_partial}/export.zip")
        assert resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
            assert zf.testzip() is None
            names = set(zf.namelist())
            assert "sube-bir/sube-bir_promo_post_20261214.jpg" in names
            assert "eksik_dosyalar.txt" in names
            report = zf.read("eksik_dosyalar.txt").decode("utf-8")
            assert f"İş #{missing_job_id}" in report
            assert "Şube İki" in report

        # All missing -> 400 Turkish JSON
        batch_all_missing = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-15")
        _insert_job(
            db_path,
            batch_id=batch_all_missing,
            branch_id=b2,
            status=JobStatus.ONAYLANDI,
            media_path=str(missing_path),
        )
        resp_empty = client.get(f"/api/v1/batches/{batch_all_missing}/export.zip")
        assert resp_empty.status_code == 400
        assert "medya" in resp_empty.json()["detail"].lower()

        # Zero eligible jobs -> 400 Turkish JSON
        batch_only_draft = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-16")
        _insert_job(db_path, batch_id=batch_only_draft, branch_id=b1, status=JobStatus.TASLAK)
        resp_no_jobs = client.get(f"/api/v1/batches/{batch_only_draft}/export.zip")
        assert resp_no_jobs.status_code == 400
        assert "detail" in resp_no_jobs.json()


def test_path_traversal_protection(tmp_path: Path) -> None:
    app, db_path, exports_dir = _setup_export_app(tmp_path)
    secret_file = tmp_path / "gizli_anahtar.txt"
    secret_file.write_text("TOP_SECRET_VALUE", encoding="utf-8")

    with TestClient(app) as client:
        b1 = _insert_branch(db_path, slug="guvenli-sube", display_name="Güvenli Şube", handle="guvenli")
        b2 = _insert_branch(db_path, slug="saldiri-sube", display_name="Saldırı Şube", handle="saldiri")
        batch_id = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-14")

        valid_media = _create_media_file(exports_dir, "2026-12-14/guvenli-sube/ok.jpg", b"SAFEJPG")
        _insert_job(
            db_path,
            batch_id=batch_id,
            branch_id=b1,
            status=JobStatus.ONAYLANDI,
            media_path=str(valid_media),
        )
        traversal_job_id = _insert_job(
            db_path,
            batch_id=batch_id,
            branch_id=b2,
            status=JobStatus.ONAYLANDI,
            media_path=str(exports_dir / ".." / "gizli_anahtar.txt"),
        )

        resp = client.get(f"/api/v1/batches/{batch_id}/export.zip")
        assert resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
            assert zf.testzip() is None
            names = set(zf.namelist())
            assert not any(n.startswith("saldiri-sube/") for n in names)
            assert "eksik_dosyalar.txt" in names
            report = zf.read("eksik_dosyalar.txt").decode("utf-8")
            assert f"İş #{traversal_job_id}" in report
            assert "Güvenlik" in report
            for name in names:
                assert b"TOP_SECRET_VALUE" not in zf.read(name)

        # Only traversal job in a batch -> 400 JSON
        batch_only_bad = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-15")
        _insert_job(
            db_path,
            batch_id=batch_only_bad,
            branch_id=b2,
            status=JobStatus.ONAYLANDI,
            media_path=str(secret_file),
        )
        resp_bad = client.get(f"/api/v1/batches/{batch_only_bad}/export.zip")
        assert resp_bad.status_code == 400


def test_dashboard_filtered_zip_export(tmp_path: Path) -> None:
    app, db_path, exports_dir = _setup_export_app(tmp_path)
    with TestClient(app) as client:
        b1 = _insert_branch(db_path, slug="ankara-sube", display_name="Ankara Şubesi", handle="ankara")
        b2 = _insert_branch(db_path, slug="bursa-sube", display_name="Bursa Şubesi", handle="bursa")

        batch_d1 = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-10")
        batch_d2 = _insert_batch(db_path, concept_code="yks_reels", target_date="2026-12-11")

        m1 = _create_media_file(exports_dir, "2026-12-10/ankara-sube/a.jpg", b"ANKARAJPG")
        m2 = _create_media_file(exports_dir, "2026-12-11/bursa-sube/b.mp4", b"BURSAMP4")

        _insert_job(db_path, batch_id=batch_d1, branch_id=b1, status=JobStatus.ONAYLANDI, media_path=str(m1))
        _insert_job(db_path, batch_id=batch_d2, branch_id=b2, status=JobStatus.PAYLASILDI, media_path=str(m2))

        # Date + concept filter
        resp = client.get("/api/v1/dashboard/export.zip?date=2026-12-10&concept_code=promo_post")
        assert resp.status_code == 200
        assert 'filename="dagitim-paketi-20261210.zip"' in resp.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
            assert zf.testzip() is None
            names = set(zf.namelist())
            assert "ankara-sube/ankara-sube_promo_post_20261210.jpg" in names
            assert not any(n.startswith("bursa-sube/") for n in names)

        # Single branch filter
        resp_branch = client.get(f"/api/v1/dashboard/export.zip?all_dates=true&branch_id={b2}")
        assert resp_branch.status_code == 200
        assert 'filename="dagitim-bursa-sube-' in resp_branch.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(resp_branch.content), "r") as zf:
            names = set(zf.namelist())
            assert "bursa-sube/bursa-sube_yks_reels_20261211.mp4" in names
            assert not any(n.startswith("ankara-sube/") for n in names)

        # Empty filter match -> 400 JSON
        resp_none = client.get("/api/v1/dashboard/export.zip?date=2026-01-01")
        assert resp_none.status_code == 400
        assert "detail" in resp_none.json()


def test_bulk_mark_published_all_state_machine(tmp_path: Path) -> None:
    app, db_path, _exports_dir = _setup_export_app(tmp_path)
    with TestClient(app) as client:
        branches = [
            _insert_branch(
                db_path,
                slug=f"sube-{idx}",
                display_name=f"Şube {idx}",
                handle=f"sube_{idx}",
            )
            for idx in range(1, 7)
        ]
        batch_id = _insert_batch(db_path, concept_code="promo_post", target_date="2026-12-14")

        j_app_1 = _insert_job(db_path, batch_id=batch_id, branch_id=branches[0], status=JobStatus.ONAYLANDI)
        j_app_2 = _insert_job(db_path, batch_id=batch_id, branch_id=branches[1], status=JobStatus.ONAYLANDI)
        j_rendered = _insert_job(db_path, batch_id=batch_id, branch_id=branches[2], status=JobStatus.RENDER_EDILDI)
        j_pub = _insert_job(
            db_path,
            batch_id=batch_id,
            branch_id=branches[3],
            status=JobStatus.PAYLASILDI,
            published_at="2026-12-14T08:00:00+00:00",
        )
        j_err = _insert_job(db_path, batch_id=batch_id, branch_id=branches[4], status=JobStatus.HATA)
        j_draft = _insert_job(db_path, batch_id=batch_id, branch_id=branches[5], status=JobStatus.TASLAK)

        resp = client.post(f"/api/v1/batches/{batch_id}/mark-published-all")
        assert resp.status_code == 200
        body = resp.json()
        assert body["updated_count"] == 2
        assert body["skipped_count"] == 4
        assert set(body["updated_job_ids"]) == {j_app_1, j_app_2}
        assert len(body["skipped_reasons"]) == 4
        assert body["batch"]["id"] == batch_id

        # Verify SQLite state & publication_records
        conn = get_connection(db_path)
        try:
            statuses = {
                int(r["id"]): (r["status"], r["published_at"])
                for r in conn.execute(
                    "SELECT id, status, published_at FROM content_jobs WHERE batch_id = ?",
                    (batch_id,),
                ).fetchall()
            }
            assert statuses[j_app_1][0] == JobStatus.PAYLASILDI.value
            assert statuses[j_app_1][1] is not None
            assert statuses[j_app_2][0] == JobStatus.PAYLASILDI.value
            assert statuses[j_app_2][1] is not None
            assert statuses[j_rendered][0] == JobStatus.RENDER_EDILDI.value
            assert statuses[j_pub][0] == JobStatus.PAYLASILDI.value
            assert statuses[j_err][0] == JobStatus.HATA.value
            assert statuses[j_draft][0] == JobStatus.TASLAK.value

            pub_count = conn.execute(
                "SELECT COUNT(*) FROM publication_records WHERE job_id IN (?, ?)",
                (j_app_1, j_app_2),
            ).fetchone()[0]
            assert pub_count == 2
        finally:
            conn.close()

        # Second call: 0 ONAYLANDI remaining -> safe idempotent 0 updated
        resp_again = client.post(f"/api/v1/batches/{batch_id}/mark-published-all")
        assert resp_again.status_code == 200
        assert resp_again.json()["updated_count"] == 0
        assert resp_again.json()["skipped_count"] == 6

        # Nonexistent batch -> 404
        resp_404 = client.post("/api/v1/batches/999999/mark-published-all")
        assert resp_404.status_code == 404


def test_format_caption_text_does_not_duplicate_embedded_hashtags() -> None:
    from app.services.export_service import format_caption_text

    caption_with_tags = (
        "Bursluluk sınavı başvuruları başladı.\n\n"
        "#bursluluksinavi #egitimbursu #finalvip"
    )
    rendered = format_caption_text(
        caption=caption_with_tags,
        hashtags=["#bursluluksinavi", "#egitimbursu", "finalvip", "#yenietiket"],
        text_fields={},
        branch_handle="natavegafinalvip",
    )
    assert rendered.count("#bursluluksinavi") == 1
    assert rendered.count("#egitimbursu") == 1
    assert rendered.count("#finalvip") == 1
    assert rendered.count("#yenietiket") == 1
    assert "@natavegafinalvip" in rendered
