"""Parti 6 uçtan uca stüdyo iş akışı ve masaüstü başlatıcı testleri."""

from __future__ import annotations

import json
import socket
import urllib.error
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import TEMPLATES_DIR, Settings
from app.db.database import get_connection
from app.db.models import ContentJob, JobStatus
from app.main import (
    find_available_port,
    is_pywebview_supported,
    open_desktop_window,
    parse_args,
    wait_for_server_ready,
)
from app.services.publisher import LocalPanelPublisher
from app.services.render_worker import MockRenderer, RenderWorker
from app.services.variation_agent import (
    MockVariationProvider,
    VariationService,
    normalize_for_dedup,
)
from app.web_app import create_app


def _build_e2e_app(tmp_path: Path) -> tuple[Any, dict[str, Any]]:
    root = tmp_path / "e2e boşluklu stüdyo"
    db_path = root / "data" / "studio.db"
    exports_dir = root / "exports"
    logos_dir = root / "data" / "assets" / "logos"
    campaign_assets_dir = root / "data" / "campaign_assets"
    opened_paths: list[Path] = []

    publisher = LocalPanelPublisher(exports_dir=exports_dir)
    renderer = MockRenderer()
    worker = RenderWorker(
        db_path=db_path,
        renderer=renderer,
        exports_dir=exports_dir,
        publisher=publisher,
    )
    variation_service = VariationService(MockVariationProvider())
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
    return app, {
        "root": root,
        "db_path": db_path,
        "exports_dir": exports_dir,
        "logos_dir": logos_dir,
        "campaign_assets_dir": campaign_assets_dir,
        "renderer": renderer,
        "worker": worker,
        "opened_paths": opened_paths,
    }


def test_e2e_full_studio_lifecycle(tmp_path: Path) -> None:
    app, env = _build_e2e_app(tmp_path)
    today_str = date.today().isoformat()

    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}

        # 1) İki aktif şube ekle + logo yükle
        for branch_data, slug_hint in (
            (
                {
                    "display_name": "Natavega Şubesi",
                    "slug": "natavega",
                    "ig_handle": "natavega_egitim",
                    "city_district": "Ankara / Mamak",
                    "primary_color": "#1E3A8A",
                    "secondary_color": "#F59E0B",
                    "tone_notes": "Akademik ve sıcak",
                    "local_hashtags": "#mamak, #natavega",
                    "phone_primary": "0312 444 11 01",
                    "address": "Natavega Karşısı Mamak/Ankara",
                    "application_url": "https://basvuru.test/natavega",
                    "brand_tagline": "Geleceği birlikte kuruyoruz",
                    "is_active": "1",
                    "is_active_present": "1",
                },
                "natavega",
            ),
            (
                {
                    "display_name": "Yeşilbayır Şubesi",
                    "slug": "yesilbayir",
                    "ig_handle": "yesilbayir_egitim",
                    "city_district": "Ankara / Mamak",
                    "primary_color": "#0F766E",
                    "secondary_color": "#F97316",
                    "tone_notes": "Enerjik ve motive edici",
                    "local_hashtags": "#yesilbayir, #yks2026",
                    "phone_primary": "0312 444 11 02",
                    "address": "Yeşilbayır Mah. Mamak/Ankara",
                    "application_url": "https://basvuru.test/yesilbayir",
                    "brand_tagline": "Disiplinle başarıya",
                    "is_active": "1",
                    "is_active_present": "1",
                },
                "yesilbayir",
            ),
        ):
            res = client.post(
                "/branches",
                data=branch_data,
                files={
                    "logo_file": (
                        f"{slug_hint}_logo.png",
                        b"\x89PNG\r\n\x1a\nLOGO",
                        "image/png",
                    )
                },
                follow_redirects=False,
            )
            assert res.status_code == 303

        # 2) Kayıtlı 4 pilottan ikisiyle batch oluştur -> %0 kopya metin varyasyonu
        batch_1_resp = client.post(
            "/batches",
            data={
                "concept_code": "brand_overlay_post",
                "target_date": today_str,
                "shared__background_tone": "dark",
                "shared__show_phones": "1",
                "shared__show_url": "1",
                "shared__logo_position": "bottom_center",
                "branch_ids": ["1", "2"],
            },
            files={
                "shared_file__base_image_path": (
                    "kayit_afis.jpg",
                    b"\xff\xd8\xff\xe0POSTER",
                    "image/jpeg",
                )
            },
            follow_redirects=False,
        )
        assert batch_1_resp.status_code == 303
        assert batch_1_resp.headers["location"] == "/batches/1"

        sections_payload = json.dumps(
            [{"title": "TYT-AYT", "rows": [{"label": "Deneme 1", "date": "15 Aralık"}]}],
            ensure_ascii=False,
        )
        batch_2_resp = client.post(
            "/batches",
            data={
                "concept_code": "exam_schedule_post",
                "target_date": today_str,
                "shared__sections_json": sections_payload,
                "branch_ids": ["1", "2"],
            },
            follow_redirects=False,
        )
        assert batch_2_resp.status_code == 303
        assert batch_2_resp.headers["location"] == "/batches/2"

        conn = get_connection(env["db_path"])
        try:
            b1_jobs = [
                ContentJob.from_row(r)
                for r in conn.execute(
                    "SELECT * FROM content_jobs WHERE batch_id = 1 ORDER BY id ASC"
                ).fetchall()
            ]
            assert len(b1_jobs) == 2
            assert all(j.status == JobStatus.METIN_HAZIR for j in b1_jobs)
            assert normalize_for_dedup(b1_jobs[0].caption) != normalize_for_dedup(
                b1_jobs[1].caption
            )
            assert normalize_for_dedup(
                b1_jobs[0].text_fields["caption_hook"]
            ) != normalize_for_dedup(b1_jobs[1].text_fields["caption_hook"])
        finally:
            conn.close()

        # 3) İlk şubenin metnini elle düzenle, ardından batch 1'i onayla ve render kuyruğuna gönder
        job_natavega_id = b1_jobs[0].id
        job_yesilbayir_id = b1_jobs[1].id

        save_res = client.post(
            f"/batches/1/jobs/{job_natavega_id}/save",
            data={
                "field__caption_hook": "Natavega özel kayıt dönemi başladı!",
                "caption": "Natavega Şubesi erken kayıt avantajlarını kaçırmayın.",
            },
            headers={"HX-Request": "true"},
        )
        assert save_res.status_code == 200

        enqueue_res = client.post(
            "/batches/1/enqueue",
            data={"job_ids": [str(job_natavega_id), str(job_yesilbayir_id)]},
            follow_redirects=False,
        )
        assert enqueue_res.status_code == 303
        assert env["worker"].wait_idle(timeout=5.0)

        # 4) exports/YYYY-AA-GG/<sube_slug>/<concept_code>-<job_id>/ altında medya, caption.txt ve metadata.json
        for slug, job_id in (("natavega", job_natavega_id), ("yesilbayir", job_yesilbayir_id)):
            export_dir = env["exports_dir"] / today_str / slug / f"brand_overlay_post-{job_id}"
            assert (export_dir / "brand_overlay_post.jpg").is_file()
            assert (export_dir / "caption.txt").is_file()
            meta_file = export_dir / "metadata.json"
            assert meta_file.is_file()
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            assert meta["branch_slug"] == slug
            assert meta["status"] == JobStatus.RENDER_EDILDI.value

        # 5) Dağıtım panosunda kartları ve medya önizlemesini doğrula
        dash_res = client.get("/", params={"concept_code": "brand_overlay_post"})
        assert dash_res.status_code == 200
        assert "@natavega_egitim" in dash_res.text
        assert "@yesilbayir_egitim" in dash_res.text

        media_res = client.get(f"/jobs/{job_natavega_id}/media")
        assert media_res.status_code == 200
        assert media_res.headers["content-type"].startswith("image/jpeg")

        # 6) Natavega'yı revizeye gönderip yeniden render et; Yeşilbayır'ı Paylaşıldı işaretle
        revise_res = client.post(
            f"/jobs/{job_natavega_id}/revise",
            follow_redirects=False,
        )
        assert revise_res.status_code == 303

        re_save = client.post(
            f"/batches/1/jobs/{job_natavega_id}/save",
            data={
                "field__caption_hook": "Natavega revize edilmiş başlık!",
                "caption": "Natavega revize edilmiş açıklama.",
            },
            headers={"HX-Request": "true"},
        )
        assert re_save.status_code == 200

        re_enqueue = client.post(
            "/batches/1/enqueue",
            data={"job_ids": [str(job_natavega_id)]},
            follow_redirects=False,
        )
        assert re_enqueue.status_code == 303
        assert env["worker"].wait_idle(timeout=5.0)

        pub_blocked = client.post(
            f"/jobs/{job_yesilbayir_id}/mark-published",
            headers={"HX-Request": "true"},
        )
        assert pub_blocked.status_code == 409

        approve_res = client.post(
            f"/jobs/{job_yesilbayir_id}/approve",
            headers={"HX-Request": "true"},
        )
        assert approve_res.status_code == 200

        pub_res = client.post(
            f"/jobs/{job_yesilbayir_id}/mark-published",
            headers={"HX-Request": "true"},
        )
        assert pub_res.status_code == 200
        assert "Paylaşıldı" in pub_res.text

        conn = get_connection(env["db_path"])
        try:
            nat_job = ContentJob.from_row(
                conn.execute(
                    "SELECT * FROM content_jobs WHERE id = ?", (job_natavega_id,)
                ).fetchone()
            )
            yes_job = ContentJob.from_row(
                conn.execute(
                    "SELECT * FROM content_jobs WHERE id = ?", (job_yesilbayir_id,)
                ).fetchone()
            )
            assert nat_job.status == JobStatus.RENDER_EDILDI
            assert nat_job.revision == 2
            assert yes_job.status == JobStatus.PAYLASILDI
            assert yes_job.published_at is not None
        finally:
            conn.close()

        yes_meta = json.loads(
            (
                env["exports_dir"]
                / today_str
                / "yesilbayir"
                / f"brand_overlay_post-{job_yesilbayir_id}"
                / "metadata.json"
            ).read_text(encoding="utf-8")
        )
        assert yes_meta["status"] == JobStatus.PAYLASILDI.value
        assert yes_meta["published_at"] is not None


def test_main_cli_arg_parsing() -> None:
    defaults = parse_args([])
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8000
    assert defaults.web is False
    assert defaults.native is False
    assert defaults.no_browser is False

    custom = parse_args(
        ["--host", "0.0.0.0", "--port", "9010", "--web", "--native", "--no-browser"]
    )
    assert custom.host == "0.0.0.0"
    assert custom.port == 9010
    assert custom.web is True
    assert custom.native is True
    assert custom.no_browser is True


def test_open_desktop_window_prefers_app_browser_and_guards_old_pywebview(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class _OldWebview:
        __version__ = "3.4"

    class _ModernWebview:
        __version__ = "5.1"

    assert is_pywebview_supported(_OldWebview()) is False
    assert is_pywebview_supported(_ModernWebview()) is True

    fake_edge = tmp_path / "msedge.exe"
    fake_edge.write_bytes(b"MZ")
    launched: list[list[str]] = []

    monkeypatch.setattr("app.main.find_app_browser", lambda: fake_edge)
    monkeypatch.setattr(
        "app.main.subprocess.Popen",
        lambda cmd, shell=False: launched.append(list(cmd)),
    )

    mode = open_desktop_window("http://127.0.0.1:8000")
    assert mode == "app_browser"
    assert launched == [[str(fake_edge), "--app=http://127.0.0.1:8000"]]


def test_sc001_sc010_ten_branch_batch_timing_baseline(tmp_path: Path) -> None:
    """SC-001 (<3 dk metin) ve SC-010 (<30 dk render) için 10 şubelik çevrimdışı zamanlama doğrulaması."""
    import time

    app, env = _build_e2e_app(tmp_path)
    today_str = date.today().isoformat()

    with TestClient(app) as client:
        branch_ids: list[str] = []
        for idx in range(1, 11):
            res = client.post(
                "/branches",
                data={
                    "display_name": f"Şube {idx} Eğitim Merkezi",
                    "slug": f"sube-{idx}",
                    "ig_handle": f"sube_{idx}_egitim",
                    "city_district": f"Ankara / İlçe {idx}",
                    "primary_color": "#1E3A8A",
                    "secondary_color": "#F59E0B",
                    "phone_primary": f"0312 400 00 {idx:02d}",
                    "is_active": "1",
                    "is_active_present": "1",
                },
                files={
                    "logo_file": (
                        f"logo_{idx}.png",
                        b"\x89PNG\r\n\x1a\nLOGO",
                        "image/png",
                    )
                },
                follow_redirects=False,
            )
            assert res.status_code == 303
            branch_ids.append(str(idx))

        t0 = time.monotonic()
        batch_resp = client.post(
            "/batches",
            data={
                "concept_code": "branded_reel_video",
                "target_date": today_str,
                "branch_ids": branch_ids,
            },
            follow_redirects=False,
        )
        variation_elapsed = time.monotonic() - t0
        assert batch_resp.status_code == 303
        assert variation_elapsed < 180.0

        t1 = time.monotonic()
        enq_resp = client.post(
            "/batches/1/enqueue",
            data={},
            follow_redirects=False,
        )
        assert enq_resp.status_code == 303
        assert env["worker"].wait_idle(timeout=15.0) is True
        render_elapsed = time.monotonic() - t1
        assert render_elapsed < 1800.0

        conn = get_connection(env["db_path"])
        try:
            rendered_count = conn.execute(
                "SELECT COUNT(*) FROM content_jobs WHERE batch_id = 1 AND status = ?",
                (JobStatus.RENDER_EDILDI.value,),
            ).fetchone()[0]
            assert rendered_count == 10
        finally:
            conn.close()


def test_find_available_port_skips_occupied_port() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        occupied_port = int(blocker.getsockname()[1])
        chosen = find_available_port("127.0.0.1", occupied_port, max_attempts=10)
        assert chosen != occupied_port
        assert chosen > 0


def test_wait_for_server_ready_checks_health_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class _FakeResponse:
        status = 200

        def __enter__(self) -> _FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _flaky_then_ok(url: str, timeout: float = 1.5) -> _FakeResponse:
        calls.append(url)
        if len(calls) < 2:
            raise urllib.error.URLError("henüz hazır değil")
        return _FakeResponse()

    monkeypatch.setattr("app.main.urllib.request.urlopen", _flaky_then_ok)
    assert wait_for_server_ready("http://127.0.0.1:8765", timeout=2.0, interval=0.01) is True
    assert calls == ["http://127.0.0.1:8765/health", "http://127.0.0.1:8765/health"]

    def _always_fail(url: str, timeout: float = 1.5) -> _FakeResponse:
        raise urllib.error.URLError("bağlantı reddedildi")

    monkeypatch.setattr("app.main.urllib.request.urlopen", _always_fail)
    assert (
        wait_for_server_ready("http://127.0.0.1:59999", timeout=0.1, interval=0.02)
        is False
    )


def test_e2e_past_date_batch_warns_but_allows_creation(tmp_path: Path) -> None:
    app, _ = _build_e2e_app(tmp_path)
    with TestClient(app) as client:
        res = client.post(
            "/branches",
            data={
                "display_name": "Geçmiş Tarih Şubesi",
                "slug": "gecmis-sube",
                "ig_handle": "gecmis_sube",
                "city_district": "Ankara / Çankaya",
                "primary_color": "#1E3A8A",
                "secondary_color": "#F59E0B",
                "phone_primary": "0312 000 00 00",
                "is_active": "1",
                "is_active_present": "1",
            },
            files={
                "logo_file": ("logo.png", b"\x89PNG\r\n\x1a\nLOGO", "image/png"),
            },
            follow_redirects=False,
        )
        assert res.status_code == 303

        sections_payload = json.dumps(
            [{"title": "TYT-AYT", "rows": [{"label": "Deneme 1", "date": "1 Ocak 2020"}]}],
            ensure_ascii=False,
        )
        past_resp = client.post(
            "/batches",
            data={
                "concept_code": "exam_schedule_post",
                "target_date": "2020-01-01",
                "shared__sections_json": sections_payload,
                "branch_ids": ["1"],
            },
            follow_redirects=True,
        )
        assert past_resp.status_code == 200
        assert "/batches/1" in str(past_resp.url)


def test_e2e_duplicate_branch_selection_is_rejected(tmp_path: Path) -> None:
    app, _ = _build_e2e_app(tmp_path)
    with TestClient(app) as client:
        res = client.post(
            "/branches",
            data={
                "display_name": "Mükerrer Test Şubesi",
                "slug": "mukerrer-sube",
                "ig_handle": "mukerrer_sube",
                "city_district": "İstanbul / Kadıköy",
                "primary_color": "#1E3A8A",
                "secondary_color": "#F59E0B",
                "phone_primary": "0216 000 00 00",
                "is_active": "1",
                "is_active_present": "1",
            },
            files={
                "logo_file": ("logo.png", b"\x89PNG\r\n\x1a\nLOGO", "image/png"),
            },
            follow_redirects=False,
        )
        assert res.status_code == 303

        dup_resp = client.post(
            "/batches",
            data={
                "concept_code": "editorial_card_post",
                "target_date": date.today().isoformat(),
                "shared__headline": "Mükerrer Test",
                "branch_ids": ["1", "1"],
            },
            follow_redirects=False,
        )
        assert dup_resp.status_code in (400, 422)
