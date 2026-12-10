"""StockPhotoService ve sağlayıcı adaptörleri için ağsız fixture testleri (T021)."""

from __future__ import annotations

import io
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app.config import Settings
from app.db.models import JobStatus
from app.services.stock_photo_service import (
    MAX_STOCK_CANDIDATES,
    PixabayProvider,
    StockCandidateNotFoundError,
    StockDownloadError,
    StockPhotoCandidate,
    StockPhotoService,
    UnsplashProvider,
    build_stock_filename,
    compute_low_resolution_warning,
    resolve_initial_search_query,
    sanitize_photo_id,
)
from tests.conftest import insert_batch, insert_branch, insert_concept, insert_job

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
UNSPLASH_SECRET = "unsplash-secret-key-987654"
PIXABAY_SECRET = "pixabay-secret-key-123456"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def _make_jpeg_bytes(width: int = 120, height: int = 90, color: tuple[int, int, int] = (20, 60, 140)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _make_png_bytes(width: int = 80, height: int = 100) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=(180, 120, 30))
    img.save(buf, format="PNG")
    return buf.getvalue()


def _seed_pool_images(concept_dir: Path, count: int) -> list[Path]:
    concept_dir.mkdir(parents=True, exist_ok=True)
    jpeg_bytes = _make_jpeg_bytes()
    created: list[Path] = []
    for idx in range(count):
        path = concept_dir / f"pool_{idx:02d}.jpg"
        path.write_bytes(jpeg_bytes)
        created.append(path)
    return created


def _make_settings(tmp_path: Path, *, max_bytes: int = 25 * 1024 * 1024, timeout_sec: float = 10.0) -> Settings:
    return Settings(
        db_path=tmp_path / "studio.db",
        exports_dir=tmp_path / "exports",
        unsplash_access_key=UNSPLASH_SECRET,
        pixabay_api_key=PIXABAY_SECRET,
        stock_search_timeout_sec=timeout_sec,
        stock_max_download_bytes=max_bytes,
    )


def test_search_merges_round_robin_caps_50_and_maps_orientation(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    unsplash_payload = _load_fixture("stock_unsplash_search.json")
    # Duplicate id inside same provider payload to verify (provider, photo_id) dedup
    unsplash_payload["results"].append(dict(unsplash_payload["results"][0]))
    pixabay_payload = _load_fixture("stock_pixabay_search.json")

    seen_requests: list[tuple[str, dict[str, str]]] = []

    def unsplash_handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(("unsplash", dict(request.url.params)))
        assert request.headers.get("Authorization") == f"Client-ID {UNSPLASH_SECRET}"
        return httpx.Response(200, json=unsplash_payload)

    def pixabay_handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(("pixabay", dict(request.url.params)))
        assert request.url.params.get("key") == PIXABAY_SECRET
        return httpx.Response(200, json=pixabay_payload)

    service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[
            UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(unsplash_handler)),
            PixabayProvider(PIXABAY_SECRET, transport=httpx.MockTransport(pixabay_handler)),
        ],
        backgrounds_dir=tmp_path / "backgrounds",
        download_transport=httpx.MockTransport(lambda req: httpx.Response(404)),
    )

    resp = service.search(
        db_conn,
        concept_code="editorial_card_post",
        query="  Students   Studying ",
        orientation="landscape",
        provider_filter="all",
        target_frame_width=820,
        target_frame_height=514,
    )

    assert resp.mode == "stock"
    assert resp.cache_hit is False
    assert resp.available_providers == ["unsplash", "pixabay"]
    assert len(resp.candidates) == MAX_STOCK_CANDIDATES

    # Round-robin order: unsplash, pixabay, unsplash, pixabay, ...
    assert [c.provider for c in resp.candidates[:6]] == [
        "unsplash",
        "pixabay",
        "unsplash",
        "pixabay",
        "unsplash",
        "pixabay",
    ]
    assert len({(c.provider, c.photo_id) for c in resp.candidates}) == MAX_STOCK_CANDIDATES

    # Orientation mapping check
    req_by_provider = dict(seen_requests)
    assert req_by_provider["unsplash"]["orientation"] == "landscape"
    assert req_by_provider["pixabay"]["orientation"] == "horizontal"

    # Low resolution warning check (u-study-003 is 640x420 < 820x514)
    low_res_item = next(c for c in resp.candidates if c.photo_id == "u-study-003")
    assert low_res_item.low_resolution_warning is True
    high_res_item = next(c for c in resp.candidates if c.photo_id == "u-study-001")
    assert high_res_item.low_resolution_warning is False

    # Portrait single-provider filter check
    resp_portrait = service.search(
        db_conn,
        concept_code="exam_schedule_post",
        query="exam hall",
        orientation="portrait",
        provider_filter="pixabay",
    )
    assert resp_portrait.mode == "stock"
    assert all(c.provider == "pixabay" for c in resp_portrait.candidates)
    assert seen_requests[-1][0] == "pixabay"
    assert seen_requests[-1][1]["orientation"] == "vertical"


def test_candidate_serialization_hides_download_urls_and_redacts_secrets(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    unsplash_payload = _load_fixture("stock_unsplash_search.json")

    def unsplash_ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=unsplash_payload)

    def pixabay_fail_with_secret_echo(request: httpx.Request) -> httpx.Response:
        # Simulate error message / body echoing query params with API key
        raise httpx.ConnectError(
            f"Connection failed for https://pixabay.com/api/?key={PIXABAY_SECRET}&q=study",
            request=request,
        )

    service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[
            UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(unsplash_ok)),
            PixabayProvider(PIXABAY_SECRET, transport=httpx.MockTransport(pixabay_fail_with_secret_echo)),
        ],
        backgrounds_dir=tmp_path / "backgrounds",
        download_transport=httpx.MockTransport(lambda req: httpx.Response(404)),
    )

    resp = service.search(
        db_conn,
        concept_code="editorial_card_post",
        query="study",
        orientation="landscape",
    )

    dumped_dict = resp.model_dump(mode="json")
    dumped_json = resp.model_dump_json()

    assert UNSPLASH_SECRET not in dumped_json
    assert PIXABAY_SECRET not in dumped_json
    for cand in dumped_dict["candidates"]:
        assert "download_url" not in cand
        assert "download_location" not in cand
    assert "download_url" not in dumped_json
    assert "download_location" not in dumped_json

    # Server-side cache still retains download_url and download_location
    cache_row = db_conn.execute(
        "SELECT results_json FROM stock_search_cache WHERE provider = 'unsplash'"
    ).fetchone()
    assert cache_row is not None
    cached_items = json.loads(cache_row["results_json"])
    assert cached_items[0]["download_url"].startswith("https://images.unsplash.com/")
    assert cached_items[0]["download_location"].startswith("https://api.unsplash.com/")


def test_search_cache_24_hour_hit_expiry_and_force_refresh(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    unsplash_payload = _load_fixture("stock_unsplash_search.json")
    call_count = 0
    current_time = [datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)]

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(200, json=unsplash_payload)

    service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(handler))],
        backgrounds_dir=tmp_path / "backgrounds",
        download_transport=httpx.MockTransport(lambda req: httpx.Response(404)),
        now_fn=lambda: current_time[0],
    )

    first = service.search(db_conn, concept_code="editorial_card_post", query="Library Study", orientation="landscape")
    assert first.cache_hit is False
    assert call_count == 1

    # Normalized query hit within 24 hours -> 0 extra HTTP requests
    current_time[0] += timedelta(hours=23)
    second = service.search(db_conn, concept_code="editorial_card_post", query="  library   study ", orientation="landscape")
    assert second.cache_hit is True
    assert call_count == 1

    # force_refresh=True bypasses cache
    forced = service.search(
        db_conn,
        concept_code="editorial_card_post",
        query="library study",
        orientation="landscape",
        force_refresh=True,
    )
    assert forced.cache_hit is False
    assert call_count == 2

    # After 24h TTL expires -> triggers HTTP call again
    current_time[0] += timedelta(hours=25)
    expired = service.search(db_conn, concept_code="editorial_card_post", query="library study", orientation="landscape")
    assert expired.cache_hit is False
    assert call_count == 3


def test_initial_search_query_priority_and_low_resolution_helper() -> None:
    assert (
        resolve_initial_search_query(
            stock_photo_query="saved query",
            generated_props={"stock_query_en": "llm query"},
            default_stock_queries=["manifest default"],
        )
        == "saved query"
    )
    assert (
        resolve_initial_search_query(
            stock_photo_query="   ",
            generated_props={"stock_query_en": "llm query"},
            default_stock_queries=["manifest default"],
        )
        == "llm query"
    )
    assert (
        resolve_initial_search_query(
            stock_photo_query=None,
            generated_props={},
            default_stock_queries=["manifest default"],
        )
        == "manifest default"
    )
    assert resolve_initial_search_query() == ""

    assert compute_low_resolution_warning(1200, 1500, target_frame_width=1080, target_frame_height=1350, zoom=1.0) is False
    assert compute_low_resolution_warning(1200, 1500, target_frame_width=1080, target_frame_height=1350, zoom=1.4) is True


def test_ssrf_protection_rejects_unknown_candidates_unsafe_urls_redirects_and_private_ips(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": []})))],
        backgrounds_dir=tmp_path / "backgrounds",
        download_transport=httpx.MockTransport(lambda r: httpx.Response(200, content=_make_jpeg_bytes())),
    )

    # Unknown candidate not present in server cache
    with pytest.raises(StockCandidateNotFoundError):
        service.download_or_reuse(
            db_conn,
            provider="unsplash",
            photo_id="never-searched-id",
            concept_code="editorial_card_post",
        )

    # Seed malicious URLs directly into server cache to verify defense-in-depth validation
    bad_urls = [
        "http://images.unsplash.com/photo.jpg",
        "file:///etc/passwd",
        "https://evil.example.com/payload.jpg",
        "https://127.0.0.1/internal.jpg",
        "https://images.unsplash.com:8443/photo.jpg",
    ]
    now_iso = datetime.now(timezone.utc).isoformat()
    expires_iso = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()

    for idx, bad_url in enumerate(bad_urls):
        cand = StockPhotoCandidate(
            provider="unsplash",
            photo_id=f"bad-{idx}",
            preview_url="https://images.unsplash.com/preview.jpg",
            download_url=bad_url,
        )
        with db_conn:
            db_conn.execute(
                """
                INSERT OR REPLACE INTO stock_search_cache (
                    provider, normalized_query, orientation, results_json, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("unsplash", f"q-{idx}", "landscape", json.dumps([cand.to_cache_dict()]), now_iso, expires_iso),
            )
        with pytest.raises(StockDownloadError):
            service.download_or_reuse(
                db_conn,
                provider="unsplash",
                photo_id=f"bad-{idx}",
                concept_code="editorial_card_post",
            )

    # Disallowed redirect target
    redirect_cand = StockPhotoCandidate(
        provider="unsplash",
        photo_id="redir-1",
        preview_url="https://images.unsplash.com/preview.jpg",
        download_url="https://images.unsplash.com/start.jpg",
    )
    with db_conn:
        db_conn.execute(
            """
            INSERT OR REPLACE INTO stock_search_cache (
                provider, normalized_query, orientation, results_json, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("unsplash", "q-redir", "landscape", json.dumps([redirect_cand.to_cache_dict()]), now_iso, expires_iso),
        )

    redirect_service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": []})))],
        backgrounds_dir=tmp_path / "backgrounds",
        download_transport=httpx.MockTransport(
            lambda r: httpx.Response(302, headers={"Location": "https://169.254.169.254/latest/meta-data/"})
        ),
    )
    with pytest.raises(StockDownloadError):
        redirect_service.download_or_reuse(
            db_conn,
            provider="unsplash",
            photo_id="redir-1",
            concept_code="editorial_card_post",
        )

    # Private DNS resolution rejection
    private_dns_service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": []})))],
        backgrounds_dir=tmp_path / "backgrounds",
        download_transport=httpx.MockTransport(lambda r: httpx.Response(200, content=_make_jpeg_bytes())),
        host_resolver=lambda host: ["10.0.0.5"],
    )
    with pytest.raises(StockDownloadError):
        private_dns_service.download_or_reuse(
            db_conn,
            provider="unsplash",
            photo_id="redir-1",
            concept_code="editorial_card_post",
        )


def test_atomic_download_sanitizes_photo_id_enforces_25mb_and_cleans_tmp_on_corrupt_image(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    assert sanitize_photo_id("abc/123:xyz?*") == "abc_123_xyz__"
    assert build_stock_filename("unsplash", "abc/123:xyz?*") == "unsplash_abc_123_xyz__.jpg"

    now_iso = datetime.now(timezone.utc).isoformat()
    expires_iso = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()

    def _seed_cache(photo_id: str, url: str) -> None:
        cand = StockPhotoCandidate(
            provider="pixabay",
            photo_id=photo_id,
            preview_url="https://cdn.pixabay.com/p.jpg",
            download_url=url,
            width=1920,
            height=1280,
        )
        with db_conn:
            db_conn.execute(
                """
                INSERT OR REPLACE INTO stock_search_cache (
                    provider, normalized_query, orientation, results_json, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("pixabay", f"q-{photo_id}", "landscape", json.dumps([cand.to_cache_dict()]), now_iso, expires_iso),
            )

    _seed_cache("oversize-hdr", "https://pixabay.com/get/oversize-hdr.jpg")
    _seed_cache("oversize-stream", "https://pixabay.com/get/oversize-stream.jpg")
    _seed_cache("corrupt/html:id", "https://pixabay.com/get/corrupt.jpg")
    _seed_cache("valid/id:99", "https://pixabay.com/get/valid.jpg")

    valid_bytes = _make_jpeg_bytes(320, 240)
    limit = len(valid_bytes) + 256  # Test 25 MB enforcement logic with deterministic small limit

    def download_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "oversize-hdr" in path:
            return httpx.Response(200, headers={"Content-Length": str(limit + 500)}, content=b"x" * (limit + 500))
        if "oversize-stream" in path:
            return httpx.Response(200, content=b"\xff\xd8\xff" + b"0" * (limit + 250))
        if "corrupt" in path:
            return httpx.Response(200, content=b"<html>not an image</html>")
        return httpx.Response(200, content=valid_bytes)

    backgrounds_dir = tmp_path / "backgrounds"
    service = StockPhotoService(
        settings=_make_settings(tmp_path, max_bytes=limit),
        providers=[PixabayProvider(PIXABAY_SECRET, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"hits": []})))],
        backgrounds_dir=backgrounds_dir,
        download_transport=httpx.MockTransport(download_handler),
    )

    for bad_id in ("oversize-hdr", "oversize-stream", "corrupt/html:id"):
        with pytest.raises(StockDownloadError):
            service.download_or_reuse(
                db_conn,
                provider="pixabay",
                photo_id=bad_id,
                concept_code="editorial_card_post",
            )

    concept_dir = backgrounds_dir / "editorial_card_post"
    assert list(concept_dir.glob("*.tmp")) == []
    assert list(concept_dir.glob("*.jpg")) == []

    # Valid download succeeds and uses sanitized Windows-safe filename
    result = service.download_or_reuse(
        db_conn,
        provider="pixabay",
        photo_id="valid/id:99",
        concept_code="editorial_card_post",
    )
    assert result.local_path.name == "pixabay_valid_id_99.jpg"
    assert result.local_path.is_file()
    assert list(concept_dir.glob("*.tmp")) == []


def test_cross_concept_deduplication_and_redownload_when_local_file_corrupt(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    unsplash_payload = _load_fixture("stock_unsplash_search.json")
    image_bytes = _make_jpeg_bytes(400, 300)
    download_calls = 0
    notify_calls = 0

    def search_handler(request: httpx.Request) -> httpx.Response:
        nonlocal notify_calls
        if "/download" in request.url.path:
            notify_calls += 1
            return httpx.Response(200, json={"url": "https://images.unsplash.com/ok"})
        return httpx.Response(200, json=unsplash_payload)

    def download_handler(request: httpx.Request) -> httpx.Response:
        nonlocal download_calls
        download_calls += 1
        return httpx.Response(200, content=image_bytes)

    backgrounds_dir = tmp_path / "backgrounds"
    service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(search_handler))],
        backgrounds_dir=backgrounds_dir,
        download_transport=httpx.MockTransport(download_handler),
    )

    service.search(db_conn, concept_code="editorial_card_post", query="students", orientation="landscape")

    # 1. First approval downloads once
    first = service.download_or_reuse(
        db_conn,
        provider="unsplash",
        photo_id="u-study-001",
        concept_code="editorial_card_post",
    )
    assert first.reused_local is False
    assert first.copied_from_concept is None
    assert download_calls == 1
    assert notify_calls == 1

    # 2. Second approval in same concept reuses local file, zero downloads, still notifies Unsplash
    second = service.download_or_reuse(
        db_conn,
        provider="unsplash",
        photo_id="u-study-001",
        concept_code="editorial_card_post",
    )
    assert second.reused_local is True
    assert second.copied_from_concept is None
    assert download_calls == 1
    assert notify_calls == 2

    # 3. Approval in ANOTHER concept copies locally without network download (SC-006)
    cross = service.download_or_reuse(
        db_conn,
        provider="unsplash",
        photo_id="u-study-001",
        concept_code="exam_schedule_post",
    )
    assert cross.reused_local is True
    assert cross.copied_from_concept == "editorial_card_post"
    assert cross.local_path == (backgrounds_dir / "exam_schedule_post" / "unsplash_u-study-001.jpg").resolve()
    assert cross.local_path.is_file()
    assert download_calls == 1
    assert notify_calls == 3

    # 4. If both local files are deleted/corrupted, re-download happens cleanly
    first.local_path.unlink()
    cross.local_path.write_bytes(b"corrupted-bytes")
    re_downloaded = service.download_or_reuse(
        db_conn,
        provider="unsplash",
        photo_id="u-study-001",
        concept_code="editorial_card_post",
    )
    assert re_downloaded.reused_local is False
    assert download_calls == 2
    assert notify_calls == 4


def test_unsplash_download_location_pending_notification_and_retry(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    insert_concept(db_conn, code="editorial_card_post", media_type="POST", width=1080, height=1350)
    branch_id = insert_branch(db_conn)
    batch_id = insert_batch(db_conn, concept_code="editorial_card_post")
    job_id = insert_job(db_conn, batch_id=batch_id, branch_id=branch_id, status=JobStatus.METIN_HAZIR)

    unsplash_payload = _load_fixture("stock_unsplash_search.json")
    image_bytes = _make_jpeg_bytes(300, 200)
    fail_notify = [True]
    notify_attempts = 0

    def unsplash_handler(request: httpx.Request) -> httpx.Response:
        nonlocal notify_attempts
        if "/download" in request.url.path:
            notify_attempts += 1
            if fail_notify[0]:
                return httpx.Response(503, text="Service Unavailable")
            return httpx.Response(200, json={"url": "https://images.unsplash.com/ok"})
        return httpx.Response(200, json=unsplash_payload)

    service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(unsplash_handler))],
        backgrounds_dir=tmp_path / "backgrounds",
        download_transport=httpx.MockTransport(lambda r: httpx.Response(200, content=image_bytes)),
    )

    service.search(db_conn, concept_code="editorial_card_post", query="library", orientation="landscape")
    res = service.download_or_reuse(
        db_conn,
        provider="unsplash",
        photo_id="u-study-001",
        concept_code="editorial_card_post",
        job_id=job_id,
    )

    # Workflow continues even when download_location fails
    assert res.local_path.is_file()
    assert res.asset.pending_notification is True
    assert len(res.warnings) == 1
    assert notify_attempts == 1

    job_row = db_conn.execute("SELECT status FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
    assert job_row["status"] == JobStatus.METIN_HAZIR.value

    history_rows = db_conn.execute(
        "SELECT note FROM job_status_history WHERE job_id = ?",
        (job_id,),
    ).fetchall()
    assert any("bildirim" in str(row["note"]).lower() for row in history_rows)

    # Next search() call retries pending_notification and clears it when endpoint recovers
    fail_notify[0] = False
    service.search(db_conn, concept_code="editorial_card_post", query="library", orientation="landscape")
    assert notify_attempts == 2

    asset_row = db_conn.execute(
        "SELECT pending_notification FROM stock_photo_assets WHERE id = ?",
        (res.asset.id,),
    ).fetchone()
    assert asset_row["pending_notification"] == 0


def test_offline_keyless_partial_quota_timeout_and_empty_pool_fallbacks(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    backgrounds_dir = tmp_path / "backgrounds"
    pool_dir = backgrounds_dir / "exam_schedule_post"
    # 65 images in pool -> local_pool mode MUST NOT truncate to 50
    _seed_pool_images(pool_dir, 65)
    # Add 1 corrupt file -> must be ignored safely
    (pool_dir / "broken.jpg").write_bytes(b"not-a-valid-image")

    # 1. No API keys configured -> local_pool with all 65 images
    keyless_service = StockPhotoService(
        settings=Settings(
            db_path=tmp_path / "studio.db",
            exports_dir=tmp_path / "exports",
            unsplash_access_key="",
            pixabay_api_key="",
        ),
        backgrounds_dir=backgrounds_dir,
    )
    keyless_resp = keyless_service.search(
        db_conn,
        concept_code="exam_schedule_post",
        query="students",
        orientation="portrait",
        job_id=7,
    )
    assert keyless_resp.mode == "local_pool"
    assert keyless_resp.available_providers == []
    assert "tanımlı değil" in (keyless_resp.status_message or "").lower()
    assert len(keyless_resp.candidates) == 65
    assert [c.local_filename for c in keyless_resp.candidates] == [f"pool_{i:02d}.jpg" for i in range(65)]
    assert keyless_resp.candidates[0].preview_url.startswith("/api/jobs/7/asset?kind=pool&filename=")

    # 2. Partial failure: Unsplash 429 quota, Pixabay succeeds
    pixabay_payload = _load_fixture("stock_pixabay_search.json")
    partial_service = StockPhotoService(
        settings=_make_settings(tmp_path),
        providers=[
            UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(lambda r: httpx.Response(429, text="Rate Limit"))),
            PixabayProvider(PIXABAY_SECRET, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=pixabay_payload))),
        ],
        backgrounds_dir=backgrounds_dir,
    )
    partial_resp = partial_service.search(
        db_conn,
        concept_code="exam_schedule_post",
        query="students",
        orientation="portrait",
    )
    assert partial_resp.mode == "stock"
    assert all(c.provider == "pixabay" for c in partial_resp.candidates)
    assert any("kota" in w.lower() for w in partial_resp.warnings)

    # 3. All providers timeout / fail -> local_pool fallback with Turkish message
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    timeout_service = StockPhotoService(
        settings=_make_settings(tmp_path, timeout_sec=0.5),
        providers=[
            UnsplashProvider(UNSPLASH_SECRET, transport=httpx.MockTransport(timeout_handler)),
            PixabayProvider(PIXABAY_SECRET, transport=httpx.MockTransport(timeout_handler)),
        ],
        backgrounds_dir=backgrounds_dir,
    )
    timeout_resp = timeout_service.search(
        db_conn,
        concept_code="exam_schedule_post",
        query="uncached timeout query",
        orientation="portrait",
    )
    assert timeout_resp.mode == "local_pool"
    assert len(timeout_resp.candidates) == 65
    assert "10 saniye" in (timeout_resp.status_message or "").lower()

    # 4. Empty pool + network failure -> mode == "empty"
    empty_resp = timeout_service.search(
        db_conn,
        concept_code="brand_overlay_post",
        query="uncached empty query",
        orientation="portrait",
    )
    assert empty_resp.mode == "empty"
    assert empty_resp.candidates == []
    assert "yok" in (empty_resp.status_message or "").lower()
