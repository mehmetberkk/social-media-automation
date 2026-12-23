"""Parti 3: Ajan metin varyasyonu, kopya koruması ve yerel yayın adaptörü testleri."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.config import Settings, TEMPLATES_DIR
from app.db.database import get_connection, init_db
from app.db.models import (
    BranchAccount,
    ContentJob,
    InvalidTransitionError,
    JobStatus,
)
from app.services.branch_service import BranchCreateInput, create_branch
from app.services.publisher import LocalPanelPublisher, PublisherAdapter, build_job_export_dir
from app.services.template_registry import (
    DEFAULT_SAFE_ZONES,
    SAFE_ZONES_PATH,
    CaptionRules,
    ConceptManifest,
    get_template,
    sync_templates,
)
from app.services.variation_agent import (
    GeminiVariationProvider,
    HttpLLMVariationProvider,
    MockVariationProvider,
    OllamaVariationProvider,
    VariationOutput,
    VariationProvider,
    VariationProviderError,
    VariationSchemaError,
    VariationService,
    build_ollama_json_schema,
    compose_caption,
    create_variation_provider,
    normalize_for_dedup,
)
from tests.conftest import insert_batch, insert_job


def _create_sample_branches(
    conn: sqlite3.Connection,
    tmp_path: Path,
    count: int = 3,
) -> list[BranchAccount]:
    specs = [
        ("Kadıköy Şube", "kadikoy_sube", "İstanbul", "Kadıköy", "0216 111 11 11", "0216 111 11 12"),
        ("Çankaya Şube", "cankaya_sube", "Ankara", "Çankaya", "0312 222 22 22", ""),
        ("Bornova Şube", "bornova_sube", "İzmir", "Bornova", "0232 333 33 33", "0232 333 33 34"),
    ]
    logo_dir = tmp_path / "şube logoları"
    logo_dir.mkdir(parents=True, exist_ok=True)
    branches: list[BranchAccount] = []
    for idx in range(count):
        name, handle, city, district, p1, p2 = specs[idx]
        logo_file = logo_dir / f"{handle}.png"
        logo_file.write_bytes(b"PNG")
        branches.append(
            create_branch(
                conn,
                BranchCreateInput(
                    handle=f"@{handle}",
                    display_name=name,
                    city=city,
                    district=district,
                    phone_primary=p1,
                    phone_secondary=p2,
                    address=f"{district} Merkez Cad. No:{idx + 1}",
                    application_url=f"https://basvuru.ornek.edu.tr/{handle}",
                    brand_tagline="47 yıllık tecrübesiyle Türkiye'nin eğitim markası",
                    logo_path=str(logo_file),
                    primary_color="#112233",
                    secondary_color="#445566",
                    tone_notes="Disiplinli ve motive edici",
                    default_hashtags=[f"#{district.lower()}", "#dershane"],
                ),
            )
        )
    return branches


class _BrandSpoofingStubProvider(VariationProvider):
    """Sabit marka alanlarını değiştirmeye çalışan sahte sağlayıcı."""

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, object],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
    ) -> VariationOutput:
        return VariationOutput(
            text_fields={
                "caption_hook": f"{branch.district} için özgün kayıt fırsatı.",
                "phone_primary": "0999 999 99 99",
                "address": "SAHTE ADRES",
                "logo_path": "/sahte/logo.png",
                "display_name": "SAHTE ŞUBE",
            },
            caption_body=f"{branch.district} şubemizde yeni dönem kayıtları başladı.",
            hashtags=["#yenidonem", "sinav"],
        )


class _DuplicateResolverStubProvider(VariationProvider):
    """İkinci şubede ilk denemede kopya üretir, avoid_texts gelince özgün metne geçer."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, tuple[str, ...]]] = []

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, object],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
    ) -> VariationOutput:
        self.calls.append((branch.slug, attempt, tuple(avoid_texts)))
        if branch.slug == "cankaya-sube" and attempt == 1:
            return VariationOutput(
                text_fields={
                    "headline": "Aynı Başlık!",
                    "body_or_quote": "Kopya gövde",
                },
                caption_body="Ortak açıklama cümlesi.",
                hashtags=["#ortak"],
            )
        if branch.slug == "cankaya-sube" and attempt >= 2:
            assert "Aynı Başlık!" in avoid_texts
            return VariationOutput(
                text_fields={
                    "headline": "Çankaya Özel Başlık",
                    "body_or_quote": "Çankaya'ya özel çalışma planı.",
                },
                caption_body="Çankaya şubesine özel açıklama cümlesi.",
                hashtags=["#cankaya"],
            )
        return VariationOutput(
            text_fields={
                "headline": "aynı başlık",
                "body_or_quote": "İlk şube metni.",
            },
            caption_body="Kadıköy şubesine özel açıklama.",
            hashtags=["#kadikoy"],
        )


class _PersistentDuplicateStubProvider(VariationProvider):
    """İkinci şubede her denemede Türkçe büyük/küçük harf ve noktalama farklı kopya üretir."""

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, object],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
    ) -> VariationOutput:
        if branch.slug == "cankaya-sube":
            return VariationOutput(
                text_fields={
                    "headline": "BAŞARIYA DOĞRU!",
                    "body_or_quote": "Çankaya metni",
                },
                caption_body=f"Çankaya özgün gövde deneme {attempt}.",
                hashtags=["#cankaya"],
            )
        if branch.slug == "bornova-sube":
            return VariationOutput(
                text_fields={
                    "headline": "Bornova ile hedefe ulaş!",
                    "body_or_quote": "Bornova metni",
                },
                caption_body="Bornova için benzersiz açıklama.",
                hashtags=["#bornova"],
            )
        return VariationOutput(
            text_fields={
                "headline": "başarıya   doğru...",
                "body_or_quote": f"{branch.district} metni",
            },
            caption_body=f"{branch.district} için benzersiz açıklama.",
            hashtags=[f"#{branch.slug}"],
        )


def test_mock_variation_provider_produces_unique_branch_copy_and_respects_max_chars(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branches = _create_sample_branches(db_conn, tmp_path, count=3)
    batch_id = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-10",
    )
    for branch in branches:
        insert_job(db_conn, batch_id=batch_id, branch_id=branch.id)

    service = VariationService(MockVariationProvider())
    result = service.generate_for_batch(db_conn, batch_id)

    assert result.ready_count == 3
    assert result.revision_required_count == 0
    assert result.error_count == 0

    headlines = [normalize_for_dedup(item.job.text_fields["headline"]) for item in result.results]
    captions = [normalize_for_dedup(item.job.caption) for item in result.results]
    assert len(set(headlines)) == 3
    assert len(set(captions)) == 3

    for item in result.results:
        assert len(item.job.text_fields["headline"]) <= 45
        assert len(item.job.text_fields["body_or_quote"]) <= 160
        assert item.job.generated_props["brand_props"]["slug"] == item.branch_slug
        assert item.job.generated_props["text_fields"] == item.job.text_fields


def test_brand_isolation_ignores_spoofed_brand_fields_from_llm(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branches = _create_sample_branches(db_conn, tmp_path, count=1)
    branch = branches[0]
    batch_id = insert_batch(
        db_conn,
        concept_code="brand_overlay_post",
        concept_version="1.0.0",
        target_date="2026-12-10",
    )
    job_id = insert_job(db_conn, batch_id=batch_id, branch_id=branch.id)

    service = VariationService(_BrandSpoofingStubProvider())
    result = service.generate_for_batch(db_conn, batch_id)
    assert result.ready_count == 1

    saved = ContentJob.from_row(
        db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
    )
    assert set(saved.text_fields.keys()) == {"caption_hook", "headline", "subheadline"}
    assert "phone_primary" not in saved.text_fields
    assert "SAHTE" not in saved.caption
    assert "0216 111 11 11" in saved.caption
    assert branch.address in saved.caption
    assert saved.generated_props["brand_props"]["phone_primary"] == "0216 111 11 11"
    assert saved.generated_props["brand_props"]["logo_path"] == branch.logo_path
    assert saved.generated_props["brand_props"]["display_name"] == "Kadıköy Şube"


def test_duplicate_detection_retries_and_marks_unresolved_job_as_revize_gerekli(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branches = _create_sample_branches(db_conn, tmp_path, count=3)

    # 1. Senaryo: Çakışma retry ile çözülüyor
    batch_ok = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-11",
    )
    for branch in branches[:2]:
        insert_job(db_conn, batch_id=batch_ok, branch_id=branch.id)

    resolver_provider = _DuplicateResolverStubProvider()
    res_ok = VariationService(resolver_provider, max_duplicate_retries=2).generate_for_batch(
        db_conn, batch_ok
    )
    assert res_ok.ready_count == 2
    assert res_ok.results[1].attempts == 2
    assert res_ok.results[1].duplicate_detected is True
    assert res_ok.results[1].job.text_fields["headline"] == "Çankaya Özel Başlık"

    # 2. Senaryo: Varsayılan 3 yeniden deneme (toplam 4 deneme) sonunda da çözülemiyor -> REVIZE_GEREKLI
    batch_fail = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-12",
    )
    for branch in branches:
        insert_job(db_conn, batch_id=batch_fail, branch_id=branch.id)

    service_default = VariationService(_PersistentDuplicateStubProvider())
    assert service_default.max_duplicate_retries == 3
    res_fail = service_default.generate_for_batch(db_conn, batch_fail)

    assert res_fail.ready_count == 2
    assert res_fail.revision_required_count == 1
    by_slug = {item.branch_slug: item for item in res_fail.results}
    assert by_slug["kadikoy-sube"].job.status == JobStatus.METIN_HAZIR
    assert by_slug["bornova-sube"].job.status == JobStatus.METIN_HAZIR
    cankaya_item = by_slug["cankaya-sube"]
    assert cankaya_item.attempts == 4
    assert cankaya_item.job.status == JobStatus.REVIZE_GEREKLI
    assert cankaya_item.job.error_log is not None
    assert "kopya" in cankaya_item.job.error_log.lower()

    history_rows = db_conn.execute(
        "SELECT from_status, to_status, actor FROM job_status_history WHERE job_id = ?",
        (cankaya_item.job.id,),
    ).fetchall()
    assert len(history_rows) == 1
    assert history_rows[0]["to_status"] == JobStatus.REVIZE_GEREKLI.value
    assert history_rows[0]["actor"] == "system"


def test_http_llm_provider_supports_gemini_openai_and_ollama_via_mock_transport(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    manifest = ConceptManifest.model_validate(
        get_template(db_conn, "brand_overlay_post").manifest
    )

    payload_json = json.dumps(
        {
            "text_fields": {"caption_hook": "Kadıköy'de yeni dönem kayıtları başladı."},
            "caption_body": "Erken kayıt fırsatları için hemen arayın.",
            "hashtags": ["#kadikoy", "#yks"],
        },
        ensure_ascii=False,
    )

    # Gemini
    gemini_transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": f"```json\n{payload_json}\n```"}]}}
                ]
            },
        )
    )
    gemini_out = HttpLLMVariationProvider(
        provider="gemini",
        api_key="test-key",
        model="gemini-2.0-flash",
        transport=gemini_transport,
    ).generate(branch=branch, manifest=manifest, shared_params={})
    assert gemini_out.text_fields["caption_hook"] == "Kadıköy'de yeni dönem kayıtları başladı."

    # OpenAI compatible
    openai_transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={"choices": [{"message": {"content": payload_json}}]},
        )
    )
    openai_out = HttpLLMVariationProvider(
        provider="openai_compatible",
        api_key="test-key",
        model="gpt-4o-mini",
        base_url="http://localhost:8000/v1",
        transport=openai_transport,
    ).generate(branch=branch, manifest=manifest, shared_params={})
    assert openai_out.caption_body == "Erken kayıt fırsatları için hemen arayın."

    # Ollama + factory check
    ollama_transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={"message": {"content": payload_json}},
        )
    )
    ollama_out = HttpLLMVariationProvider(
        provider="ollama",
        model="llama3.1",
        transport=ollama_transport,
    ).generate(branch=branch, manifest=manifest, shared_params={})
    assert ollama_out.hashtags == ["#kadikoy", "#yks"]

    # HTTP hata durumu
    error_transport = httpx.MockTransport(
        lambda request: httpx.Response(503, json={"error": "unavailable"})
    )
    with pytest.raises(VariationProviderError):
        HttpLLMVariationProvider(
            provider="ollama",
            model="llama3.1",
            transport=error_transport,
        ).generate(branch=branch, manifest=manifest, shared_params={})

    assert isinstance(create_variation_provider(Settings(_env_file=None)), MockVariationProvider)


def test_compose_caption_respects_caption_rules_and_phone_variants(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    dual_phone_branch, single_phone_branch = _create_sample_branches(
        db_conn, tmp_path, count=2
    )

    full_caption = compose_caption(
        "Yeni dönem başlıyor.",
        dual_phone_branch,
        CaptionRules(
            include_contact_block=True,
            include_address=True,
            include_brand_tagline=True,
            max_hashtags=3,
        ),
        ["#yks2026", "#egitim", "#fazla"],
    )
    assert "Yeni dönem başlıyor." in full_caption
    assert dual_phone_branch.brand_tagline in full_caption
    assert "📞 0216 111 11 11 | 0216 111 11 12" in full_caption
    assert f"🌐 {dual_phone_branch.application_url}" in full_caption
    assert f"📍 {dual_phone_branch.address}" in full_caption
    assert full_caption.count("#") == 3

    single_caption = compose_caption(
        "Sadece tek telefonlu şube.",
        single_phone_branch,
        CaptionRules(
            include_contact_block=True,
            include_address=False,
            include_brand_tagline=False,
            max_hashtags=2,
        ),
        ["#ankara"],
    )
    assert "📞 0312 222 22 22" in single_caption
    assert "|" not in single_caption
    assert "📍" not in single_caption
    assert single_phone_branch.brand_tagline not in single_caption

    minimal_caption = compose_caption(
        "Sadece gövde ve etiket.",
        dual_phone_branch,
        CaptionRules(
            include_contact_block=False,
            include_address=False,
            include_brand_tagline=False,
            max_hashtags=1,
        ),
    )
    assert "📞" not in minimal_caption
    assert "🌐" not in minimal_caption
    assert "📍" not in minimal_caption
    assert minimal_caption.endswith("#kadıköy")


def test_local_panel_publisher_delivers_files_and_enforces_mark_published_state_machine(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    template = get_template(db_conn, "brand_overlay_post")
    batch_id = insert_batch(
        db_conn,
        concept_code="brand_overlay_post",
        concept_version="1.0.0",
        target_date="2026-12-15",
    )
    job_id = insert_job(db_conn, batch_id=batch_id, branch_id=branch.id)

    VariationService(MockVariationProvider()).generate_for_batch(db_conn, batch_id)

    exports_root = tmp_path / "çıktı klasörü"
    publisher = LocalPanelPublisher(exports_dir=exports_root, conn=db_conn)
    assert isinstance(publisher, PublisherAdapter)

    # İzinsiz durumdan (METIN_HAZIR) mark_published reddedilmelidir
    with pytest.raises(InvalidTransitionError):
        publisher.mark_published(db_conn, job_id)

    # İşin onaylı duruma ilerletilmesi
    row = db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
    job = ContentJob.from_row(row)
    job = job.transition_to(JobStatus.RENDER_KUYRUKTA, by_operator=True)
    job = job.transition_to(JobStatus.RENDER_EDILDI)
    job = job.transition_to(JobStatus.ONAYLANDI, by_operator=True)
    db_conn.execute(
        "UPDATE content_jobs SET status = ?, status_history = ? WHERE id = ?",
        (
            job.status.value,
            json.dumps([e.model_dump(mode="json") for e in job.status_history], ensure_ascii=False),
            job_id,
        ),
    )
    db_conn.commit()

    deliver_time = datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc)
    delivered = publisher.deliver(job, branch, template, conn=db_conn, now=deliver_time)

    expected_dir = exports_root / "2026-12-15" / branch.slug / f"brand_overlay_post-{job_id}"
    assert delivered.output_dir == expected_dir
    assert delivered.caption_path == expected_dir / "caption.txt"
    assert delivered.metadata_path == expected_dir / "metadata.json"
    assert delivered.caption_path.read_text(encoding="utf-8") == job.caption

    meta = json.loads(delivered.metadata_path.read_text(encoding="utf-8"))
    assert meta["job_id"] == job_id
    assert meta["branch_slug"] == branch.slug
    assert meta["concept_code"] == "brand_overlay_post"
    assert meta["status"] == JobStatus.ONAYLANDI.value

    db_after_deliver = ContentJob.from_row(
        db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
    )
    assert db_after_deliver.output_dir == str(expected_dir)

    publish_time = datetime(2026, 12, 15, 11, 45, tzinfo=timezone.utc)
    published_job = publisher.mark_published(db_conn, job_id, now=publish_time)
    assert published_job.status == JobStatus.PAYLASILDI
    assert published_job.published_at == publish_time

    meta_after_publish = json.loads(delivered.metadata_path.read_text(encoding="utf-8"))
    assert meta_after_publish["status"] == JobStatus.PAYLASILDI.value
    assert meta_after_publish["published_at"] == publish_time.isoformat()

    pub_record = db_conn.execute(
        "SELECT * FROM publication_records WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    assert pub_record is not None
    assert pub_record["adapter_name"] == "local_panel"
    assert pub_record["output_dir"] == str(expected_dir)
    assert pub_record["published_at"] == publish_time.isoformat()

    pub_history = db_conn.execute(
        """
        SELECT from_status, to_status, actor
        FROM job_status_history
        WHERE job_id = ?
        ORDER BY id DESC LIMIT 1
        """,
        (job_id,),
    ).fetchone()
    assert pub_history is not None
    assert pub_history["from_status"] == JobStatus.ONAYLANDI.value
    assert pub_history["to_status"] == JobStatus.PAYLASILDI.value
    assert pub_history["actor"] == "operator"


def test_legacy_content_jobs_migration_adds_new_columns_safely(tmp_path: Path) -> None:
    db_file = tmp_path / "eski_jobs.db"
    conn = get_connection(db_file)
    try:
        conn.executescript(
            """
            CREATE TABLE content_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER NOT NULL,
                branch_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'TASLAK',
                text_fields TEXT NOT NULL DEFAULT '{}',
                caption TEXT NOT NULL DEFAULT '',
                hashtags TEXT NOT NULL DEFAULT '[]',
                revision INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                output_media_path TEXT,
                output_caption_path TEXT,
                output_metadata_path TEXT,
                published_at TEXT,
                status_history TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            INSERT INTO content_jobs (
                batch_id, branch_id, status, created_at, updated_at
            ) VALUES (1, 1, 'TASLAK', '2026-12-01T10:00:00+00:00', '2026-12-01T10:00:00+00:00')
            """
        )
        conn.commit()

        init_db(conn)
        init_db(conn)

        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(content_jobs)").fetchall()
        }
        assert {"generated_props_json", "output_dir", "error_log", "render_started_at"}.issubset(cols)
        loaded = ContentJob.from_row(
            conn.execute("SELECT * FROM content_jobs WHERE id = 1").fetchone()
        )
        assert loaded.generated_props == {}
        assert loaded.output_dir is None
        assert loaded.error_log is None
    finally:
        conn.close()


def test_local_panel_publisher_isolates_same_day_multiple_concepts_per_branch(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    t1 = get_template(db_conn, "brand_overlay_post")
    t2 = get_template(db_conn, "editorial_card_post")

    b1 = insert_batch(db_conn, concept_code="brand_overlay_post", concept_version="1.0.0", target_date="2026-12-22")
    b2 = insert_batch(db_conn, concept_code="editorial_card_post", concept_version="1.0.0", target_date="2026-12-22")
    j1 = insert_job(db_conn, batch_id=b1, branch_id=branch.id)
    j2 = insert_job(db_conn, batch_id=b2, branch_id=branch.id)

    VariationService(MockVariationProvider()).generate_for_batch(db_conn, b1)
    VariationService(MockVariationProvider()).generate_for_batch(db_conn, b2)

    exports_root = tmp_path / "exports"
    publisher = LocalPanelPublisher(exports_dir=exports_root, conn=db_conn)
    job1 = ContentJob.from_row(db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (j1,)).fetchone())
    job2 = ContentJob.from_row(db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (j2,)).fetchone())

    res1 = publisher.deliver(job1, branch, t1, target_date="2026-12-22", conn=db_conn)
    res2 = publisher.deliver(job2, branch, t2, target_date="2026-12-22", conn=db_conn)

    assert res1.output_dir == build_job_export_dir(exports_root, "2026-12-22", branch.slug, "brand_overlay_post", j1)
    assert res2.output_dir == build_job_export_dir(exports_root, "2026-12-22", branch.slug, "editorial_card_post", j2)
    assert res1.output_dir != res2.output_dir
    assert res1.caption_path.read_text(encoding="utf-8") == job1.caption
    assert res2.caption_path.read_text(encoding="utf-8") == job2.caption
    assert not list(res1.output_dir.glob(".tmp_*"))
    assert not list(res2.output_dir.glob(".tmp_*"))


def test_safe_zones_json_is_single_source_of_truth() -> None:
    raw = json.loads(SAFE_ZONES_PATH.read_text(encoding="utf-8"))
    assert raw["post_image"] == {"width": 1080, "height": 1350, "top": 60, "bottom": 60, "left": 60, "right": 60}
    assert raw["story_image"] == {"width": 1080, "height": 1920, "top": 250, "bottom": 340, "left": 60, "right": 60}
    assert raw["story_video"] == {"width": 1080, "height": 1920, "top": 250, "bottom": 340, "left": 60, "right": 60}
    assert raw["reels"] == {"width": 1080, "height": 1920, "top": 250, "bottom": 420, "left": 60, "right": 60}
    assert DEFAULT_SAFE_ZONES["POST" if False else list(DEFAULT_SAFE_ZONES.keys())[0]] is not None
    from app.db.models import MediaType
    assert DEFAULT_SAFE_ZONES[MediaType.POST].model_dump() == {"top": 60, "bottom": 60, "left": 60, "right": 60}
    assert DEFAULT_SAFE_ZONES[MediaType.STATIC_STORY].model_dump() == {"top": 250, "bottom": 340, "left": 60, "right": 60}
    assert DEFAULT_SAFE_ZONES[MediaType.VIDEO_STORY].model_dump() == {"top": 250, "bottom": 340, "left": 60, "right": 60}
    assert DEFAULT_SAFE_ZONES[MediaType.REELS].model_dump() == {"top": 250, "bottom": 420, "left": 60, "right": 60}


def test_ollama_provider_valid_json_sends_schema_and_preserves_db_brand_isolation(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    batch_id = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-23",
    )
    job_id = insert_job(db_conn, batch_id=batch_id, branch_id=branch.id)

    captured_requests: list[tuple[str, dict[str, object]]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append((str(request.url), body))
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "text_fields": {
                                "headline": "Kadıköy YKS Kampı Başlıyor",
                                "subheadline": "Hedef odaklı etüt programı",
                                "body_or_quote": "Kadıköy merkezde birebir soru çözümü ve deneme analiziyle sınava hazırlan.",
                                "quote_author": "Kadıköy Rehberlik",
                                "phone_primary": "0999 000 00 00",
                                "address": "SAHTE ADRES",
                                "logo_path": "/sahte/logo.png",
                                "primary_color": "#FFFFFF",
                                "display_name": "SAHTE MARKA",
                            },
                            "caption_body": "Yeni dönem erken kayıt görüşmeleri için şubemize bekliyoruz.",
                            "hashtags": ["#kadikoy", "yks2026"],
                        },
                        ensure_ascii=False,
                    ),
                }
            },
        )

    provider = OllamaVariationProvider(
        transport=httpx.MockTransport(_handler),
    )
    result = VariationService(provider).generate_for_batch(db_conn, batch_id)

    assert result.ready_count == 1
    assert result.error_count == 0
    assert len(captured_requests) == 1

    url, req_body = captured_requests[0]
    assert url == "http://localhost:11434/api/chat"
    assert req_body["model"] == "qwen2.5:7b"
    assert req_body["stream"] is False
    assert isinstance(req_body["format"], dict)
    manifest = ConceptManifest.model_validate(
        get_template(db_conn, "editorial_card_post").manifest
    )
    assert req_body["format"] == build_ollama_json_schema(manifest)
    assert "$defs" in req_body["format"]
    text_fields_schema = next(iter(req_body["format"]["$defs"].values()))
    assert text_fields_schema["properties"]["headline"]["maxLength"] == 45

    system_msg = req_body["messages"][0]["content"]
    user_msg = req_body["messages"][1]["content"]
    assert "SQLite" in system_msg
    assert "max_chars" in system_msg
    assert branch.phone_primary not in user_msg
    assert branch.address not in user_msg

    saved = ContentJob.from_row(
        db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_id,)).fetchone()
    )
    assert set(saved.text_fields.keys()) == {
        "headline",
        "subheadline",
        "body_or_quote",
        "quote_author",
        "pill_tags",
    }
    assert "SAHTE" not in saved.caption
    assert "#kadıköy" in saved.caption
    assert saved.generated_props["brand_props"]["phone_primary"] == branch.phone_primary
    assert saved.generated_props["brand_props"]["address"] == branch.address
    assert saved.generated_props["brand_props"]["logo_path"] == branch.logo_path
    assert saved.generated_props["brand_props"]["primary_color"] == branch.primary_color
    assert saved.generated_props["brand_props"]["display_name"] == branch.display_name

    assert Settings(_env_file=None).llm_timeout_sec == 60.0
    monkeypatch.setenv("STUDIO_LLM_TIMEOUT", "75")
    factory_provider = create_variation_provider(
        Settings(_env_file=None, llm_provider="ollama")
    )
    assert isinstance(factory_provider, OllamaVariationProvider)
    assert factory_provider.model == "qwen2.5:7b"
    assert factory_provider.base_url == "http://localhost:11434"
    assert factory_provider.timeout_sec == 75.0


def test_ollama_provider_rejects_schema_and_max_chars_violations_then_marks_hata_after_retries(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    manifest = ConceptManifest.model_validate(
        get_template(db_conn, "editorial_card_post").manifest
    )

    # Doğrudan generate() çağrısında max_chars aşımı VariationSchemaError fırlatmalı
    too_long_provider = OllamaVariationProvider(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "text_fields": {
                                    "headline": "A" * 46,
                                    "body_or_quote": "Kısa geçerli gövde metni.",
                                },
                                "caption_body": "Geçerli açıklama.",
                                "hashtags": ["#yks"],
                            },
                            ensure_ascii=False,
                        )
                    }
                },
            )
        )
    )
    with pytest.raises(VariationSchemaError, match="45"):
        too_long_provider.generate(branch=branch, manifest=manifest, shared_params={})

    # VariationService içinde max_chars aşımı retry sonrası HATA olmalı
    batch_len = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-24",
    )
    job_len = insert_job(db_conn, batch_id=batch_len, branch_id=branch.id)

    seen_retry_reasons: list[str | None] = []

    def _long_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][1]["content"])
        seen_retry_reasons.append(user_payload.get("retry_reason"))
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "text_fields": {
                                "headline": "Bu başlık kesinlikle 45 karakter sınırını aşmaktadır!",
                                "body_or_quote": "Gövde metni.",
                            },
                            "caption_body": "Açıklama gövdesi.",
                            "hashtags": ["#kadikoy"],
                        },
                        ensure_ascii=False,
                    )
                }
            },
        )

    res_len = VariationService(
        OllamaVariationProvider(transport=httpx.MockTransport(_long_handler)),
        max_schema_retries=2,
    ).generate_for_batch(db_conn, batch_len)

    assert res_len.error_count == 1
    assert res_len.results[0].attempts == 3
    assert res_len.results[0].job.status == JobStatus.HATA
    assert seen_retry_reasons[0] is None
    assert seen_retry_reasons[1] is not None and "45" in seen_retry_reasons[1]
    assert seen_retry_reasons[2] is not None and "45" in seen_retry_reasons[2]

    saved_len = ContentJob.from_row(
        db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_len,)).fetchone()
    )
    assert saved_len.status == JobStatus.HATA
    assert saved_len.error_log is not None and "45" in saved_len.error_log

    # Şema dışı / geçersiz JSON yanıtı da retry sonrası HATA olmalı
    batch_bad_json = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-25",
    )
    insert_job(db_conn, batch_id=batch_bad_json, branch_id=branch.id)

    res_bad_json = VariationService(
        OllamaVariationProvider(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json={"message": {"content": "JSON olmayan metin yanıtı"}},
                )
            )
        ),
        max_schema_retries=2,
    ).generate_for_batch(db_conn, batch_bad_json)

    assert res_bad_json.error_count == 1
    assert res_bad_json.results[0].attempts == 3
    assert res_bad_json.results[0].job.status == JobStatus.HATA


def test_ollama_provider_duplicate_retry_resolves_or_marks_revize_gerekli(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branches = _create_sample_branches(db_conn, tmp_path, count=2)

    # 1. Senaryo: Çakışma retry sırasında retry_reason + forbidden_texts ile çözülüyor
    batch_ok = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-26",
    )
    for branch in branches:
        insert_job(db_conn, batch_id=batch_ok, branch_id=branch.id)

    call_log: list[dict[str, object]] = []

    def _resolving_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][1]["content"])
        call_log.append(user_payload)
        district = user_payload["branch_context"]["district"]
        if district == "Kadıköy":
            payload = {
                "text_fields": {
                    "headline": "Yeni Dönem Başlıyor",
                    "body_or_quote": "Kadıköy şubesine özel çalışma planı.",
                },
                "caption_body": "Kadıköy şubemizde kayıtlar sürüyor.",
                "hashtags": ["#kadikoy"],
            }
        elif not user_payload.get("forbidden_texts"):
            payload = {
                "text_fields": {
                    "headline": "yeni dönem başlıyor!",
                    "body_or_quote": "Çankaya ilk deneme gövde.",
                },
                "caption_body": "Çankaya ilk açıklama.",
                "hashtags": ["#cankaya"],
            }
        else:
            assert "yeni dönem başlıyor!" in user_payload["forbidden_texts"]
            assert user_payload.get("retry_reason")
            payload = {
                "text_fields": {
                    "headline": "Çankaya'da Hedef Zirve",
                    "body_or_quote": "Çankaya öğrencileri için birebir koçluk.",
                },
                "caption_body": "Çankaya şubemizde derece hedefleyenlere özel program.",
                "hashtags": ["#cankaya"],
            }
        return httpx.Response(
            200,
            json={"message": {"content": json.dumps(payload, ensure_ascii=False)}},
        )

    res_ok = VariationService(
        OllamaVariationProvider(transport=httpx.MockTransport(_resolving_handler))
    ).generate_for_batch(db_conn, batch_ok)
    assert res_ok.ready_count == 2
    assert res_ok.results[1].attempts == 2
    assert res_ok.results[1].duplicate_detected is True
    assert res_ok.results[1].job.text_fields["headline"] == "Çankaya'da Hedef Zirve"
    assert len(call_log) == 3

    # 2. Senaryo: En fazla 3 retry (toplam 4 deneme) sonunda çözülmezse REVIZE_GEREKLI
    batch_fail = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-27",
    )
    for branch in branches:
        insert_job(db_conn, batch_id=batch_fail, branch_id=branch.id)

    def _persistent_dup_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][1]["content"])
        district = user_payload["branch_context"]["district"]
        payload = {
            "text_fields": {
                "headline": "Ortak Başlık",
                "body_or_quote": f"{district} gövde metni.",
            },
            "caption_body": f"{district} şubesi için benzersiz açıklama deneme {user_payload['attempt']}.",
            "hashtags": ["#egitim"],
        }
        return httpx.Response(
            200,
            json={"message": {"content": json.dumps(payload, ensure_ascii=False)}},
        )

    service = VariationService(
        OllamaVariationProvider(transport=httpx.MockTransport(_persistent_dup_handler))
    )
    assert service.max_duplicate_retries == 3
    res_fail = service.generate_for_batch(db_conn, batch_fail)
    assert res_fail.ready_count == 1
    assert res_fail.revision_required_count == 1
    assert res_fail.results[1].attempts == 4
    assert res_fail.results[1].job.status == JobStatus.REVIZE_GEREKLI


def test_ollama_provider_connection_timeout_and_404_raise_clear_turkish_errors(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    manifest = ConceptManifest.model_validate(
        get_template(db_conn, "brand_overlay_post").manifest
    )

    def _connect_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    connect_provider = OllamaVariationProvider(
        transport=httpx.MockTransport(_connect_error)
    )
    with pytest.raises(VariationProviderError, match="bağlanılamadı"):
        connect_provider.generate(branch=branch, manifest=manifest, shared_params={})

    batch_id = insert_batch(
        db_conn,
        concept_code="brand_overlay_post",
        concept_version="1.0.0",
        target_date="2026-12-28",
    )
    insert_job(db_conn, batch_id=batch_id, branch_id=branch.id)
    service_res = VariationService(connect_provider).generate_for_batch(db_conn, batch_id)
    assert service_res.error_count == 1
    assert service_res.results[0].attempts == 1
    assert service_res.results[0].job.status == JobStatus.HATA
    assert "çevrimdışı manuel metin girişini" in (service_res.results[0].error or "").lower()

    def _timeout_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Timed out", request=request)

    timeout_provider = OllamaVariationProvider(
        model="qwen2.5:7b",
        timeout_sec=60.0,
        transport=httpx.MockTransport(_timeout_error),
    )
    with pytest.raises(VariationProviderError, match="zaman aşımına uğradı"):
        timeout_provider.generate(branch=branch, manifest=manifest, shared_params={})

    not_found_provider = OllamaVariationProvider(
        model="qwen2.5:7b",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                404,
                json={"error": "model 'qwen2.5:7b' not found"},
            )
        ),
    )
    with pytest.raises(VariationProviderError, match="ollama pull qwen2.5:7b"):
        not_found_provider.generate(branch=branch, manifest=manifest, shared_params={})


def test_ollama_provider_rejects_placeholder_ana_baslik_and_raw_topic_caption(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    manifest = ConceptManifest.model_validate(
        get_template(db_conn, "editorial_card_post").manifest
    )
    shared_params = {"occasion_name": "2026 YKS Erken Kayıt Kampanyası"}

    # Doğrudan generate() çağrısında "Ana Başlık" yer tutucusu VariationSchemaError fırlatmalı
    captured_options: list[dict[str, object]] = []
    captured_system: list[str] = []

    def _direct_placeholder_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_options.append(body["options"])
        captured_system.append(body["messages"][0]["content"])
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "text_fields": {
                                "headline": "Ana Başlık",
                                "subheadline": "Kısa alt başlık",
                                "body_or_quote": "Kadıköy şubemizde deneme kulübü ve etüt desteği.",
                                "quote_author": "Kadıköy Rehberlik",
                                "pill_tags": "YKS • Etüt",
                            },
                            "caption_body": (
                                "Kadıköy şubemizde yeni dönem kayıtları başladı. "
                                "Detaylı bilgi almak için hemen kayıt olun."
                            ),
                            "hashtags": ["#kadikoy", "#yks2026"],
                        },
                        ensure_ascii=False,
                    )
                }
            },
        )

    direct_provider = OllamaVariationProvider(
        model="qwen2.5:3b",
        transport=httpx.MockTransport(_direct_placeholder_handler),
    )
    with pytest.raises(VariationSchemaError, match="Ana Başlık"):
        direct_provider.generate(
            branch=branch,
            manifest=manifest,
            shared_params=shared_params,
        )

    assert captured_options == [
        {
            "temperature": 0.7,
            "top_p": 0.9,
            "repeat_penalty": 1.1,
            "num_ctx": 4096,
        }
    ]
    assert "Ana Başlık" in captured_system[0]
    assert "Bakırköy" in captured_system[0]
    assert "kayıt olun" in captured_system[0]

    # VariationService içinde önce "Ana Başlık", sonra ham kampanya adı caption reddedilip 3. denemede düzelmeli
    batch_ok = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-29",
    )
    batch_cols = {
        r["name"] for r in db_conn.execute("PRAGMA table_info(campaign_batches)").fetchall()
    }
    sp_col = "shared_params_json" if "shared_params_json" in batch_cols else "shared_params"
    db_conn.execute(
        f"UPDATE campaign_batches SET {sp_col} = ? WHERE id = ?",
        (json.dumps(shared_params, ensure_ascii=False), batch_ok),
    )
    db_conn.commit()
    job_ok = insert_job(db_conn, batch_id=batch_ok, branch_id=branch.id)

    attempt_payloads: list[dict[str, object]] = []

    def _retry_recovery_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][1]["content"])
        attempt_payloads.append(user_payload)
        call_num = len(attempt_payloads)
        if call_num == 1:
            content = {
                "text_fields": {
                    "headline": "Ana Başlık",
                    "body_or_quote": "Kadıköy şubemizde birebir rehberlik ve etüt programı.",
                },
                "caption_body": (
                    "Kadıköy şubemizde yeni dönem kayıtları başladı. "
                    "Erken kayıt için şubemizden bilgi alın."
                ),
                "hashtags": ["#kadikoy"],
            }
        elif call_num == 2:
            content = {
                "text_fields": {
                    "headline": "Kadıköy'de YKS Erken Kayıt",
                    "body_or_quote": "Birebir soru çözümü ve düzenli deneme analizleriyle sınava hazırlanın.",
                },
                "caption_body": "2026 YKS Erken Kayıt Kampanyası",
                "hashtags": ["#kadikoy"],
            }
        else:
            content = {
                "text_fields": {
                    "headline": "Kadıköy'de YKS Erken Kayıt",
                    "body_or_quote": "Birebir soru çözümü ve düzenli deneme analizleriyle sınava hazırlanın.",
                },
                "caption_body": (
                    "Kadıköy şubemizde 2026 YKS hazırlık grupları için erken kayıt dönemi başladı. "
                    "Sınırlı kontenjan fırsatları için şubemizden bilgi alın ve hemen kayıt olun."
                ),
                "hashtags": ["#kadikoy", "#erkenkayit"],
            }
        return httpx.Response(
            200,
            json={"message": {"content": json.dumps(content, ensure_ascii=False)}},
        )

    res_ok = VariationService(
        OllamaVariationProvider(
            model="qwen2.5:3b",
            transport=httpx.MockTransport(_retry_recovery_handler),
        ),
        max_schema_retries=2,
    ).generate_for_batch(db_conn, batch_ok)

    assert res_ok.ready_count == 1
    assert res_ok.error_count == 0
    assert res_ok.results[0].attempts == 3
    assert attempt_payloads[0].get("retry_reason") is None
    assert "Ana Başlık" in str(attempt_payloads[1].get("retry_reason"))
    assert "2026 YKS Erken Kayıt Kampanyası" in str(attempt_payloads[2].get("retry_reason"))

    saved_ok = ContentJob.from_row(
        db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_ok,)).fetchone()
    )
    assert saved_ok.status == JobStatus.METIN_HAZIR
    assert saved_ok.text_fields["headline"] == "Kadıköy'de YKS Erken Kayıt"

    # Tüm retry denemelerinde "Ana Başlık" dönerse HATA durumuna düşmeli
    batch_fail = insert_batch(
        db_conn,
        concept_code="editorial_card_post",
        concept_version="1.0.0",
        target_date="2026-12-30",
    )
    db_conn.execute(
        f"UPDATE campaign_batches SET {sp_col} = ? WHERE id = ?",
        (json.dumps(shared_params, ensure_ascii=False), batch_fail),
    )
    db_conn.commit()
    job_fail = insert_job(db_conn, batch_id=batch_fail, branch_id=branch.id)

    res_fail = VariationService(
        OllamaVariationProvider(
            model="qwen2.5:3b",
            transport=httpx.MockTransport(_direct_placeholder_handler),
        ),
        max_schema_retries=2,
    ).generate_for_batch(db_conn, batch_fail)

    assert res_fail.error_count == 1
    assert res_fail.results[0].attempts == 3
    assert res_fail.results[0].job.status == JobStatus.HATA

    saved_fail = ContentJob.from_row(
        db_conn.execute("SELECT * FROM content_jobs WHERE id = ?", (job_fail,)).fetchone()
    )
    assert saved_fail.status == JobStatus.HATA
    assert saved_fail.error_log is not None and "Ana Başlık" in saved_fail.error_log


def test_structured_prompts_include_branch_profile_and_all_five_concepts(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    from app.services.variation_agent import _build_structured_variation_prompts

    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]

    for concept_code in (
        "brand_overlay_post",
        "editorial_card_post",
        "scholarship_exam_post",
        "exam_schedule_post",
        "branded_reel_video",
    ):
        manifest = ConceptManifest.model_validate(
            get_template(db_conn, concept_code).manifest
        )
        system_prompt, user_prompt = _build_structured_variation_prompts(
            branch=branch,
            manifest=manifest,
            shared_params={"exam_name": "2027 Bursluluk Sınavı"},
            avoid_texts=(),
            attempt=1,
            retry_reason=None,
        )
        payload = json.loads(user_prompt)
        assert concept_code in system_prompt
        assert payload["branch_context"]["city"] == branch.city
        assert payload["branch_context"]["district"] == branch.district
        assert payload["branch_context"]["handle"] == branch.handle
        assert payload["branch_context"]["has_phone"] is True
        assert payload["branch_context"]["has_address"] is True
        assert branch.phone_primary not in user_prompt
        assert branch.address not in user_prompt
        assert payload["branch_context"]["tone_notes"] == branch.tone_notes
        assert "include_contact_block" in payload["caption_rules"]
        assert len(payload["text_fields"]) >= 1
        assert all("max_chars" in f for f in payload["text_fields"])


def test_validate_variation_output_rejects_broken_turkish_and_leaks(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    from app.services.variation_agent import validate_variation_output

    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    manifest = ConceptManifest.model_validate(
        get_template(db_conn, "brand_overlay_post").manifest
    )

    valid_base = VariationOutput(
        text_fields={
            "headline": "KADIKÖY'DE BAŞARIYA ODAKLAN!",
            "subheadline": "Düzenli deneme analizi ve birebir rehberlikle sınav hedeflerine emin adımlarla ilerle.",
            "caption_hook": "Kadıköy şubemizde erken kayıt dönemini kaçırmayın.",
        },
        caption_body=(
            "Kadıköy şubemizde yeni dönem hazırlık grupları için kayıtlarımız başladı. "
            "Detaylı bilgi almak ve kontenjan ayırtmak için şubemize başvurun."
        ),
        hashtags=["#kadikoy", "#yks2026"],
        stock_query_en="students studying classroom",
    )
    validated = validate_variation_output(
        valid_base,
        manifest,
        shared_params={},
        branch=branch,
        strict_turkish_quality=True,
    )
    assert validated.text_fields["headline"] == "KADIKÖY'DE BAŞARIYA ODAKLAN!"

    bad_cases = [
        ("hava suyunu hedef alan", {"headline": "Hava suyunu hedef alan sistem"}, {}),
        ("ham telefon", {}, {"caption_body": "Detaylar için 0216 111 11 11 arayın. Hemen kayıt olun."}),
        ("URL sızıntısı", {}, {"caption_body": "Başvurular https://ornek.edu.tr üzerinden alınır. Hemen katılın."}),
        ("@handle sızıntısı", {}, {"caption_body": "Bizi @kadikoy_sube hesabından takip edin. Hemen bilgi alın."}),
        ("tek cümle caption", {}, {"caption_body": "Kadıköy şubemizde yeni dönem kayıtları başladı."}),
        ("yarım kesilmiş başlık", {"headline": "KADIKÖY'DE HEDEFİNE DOĞRU..."}, {}),
        ("ton sıfatı kopyası", {"headline": branch.tone_notes}, {}),
    ]
    for _label, tf_override, top_override in bad_cases:
        candidate = valid_base.model_copy(
            update={
                "text_fields": {**valid_base.text_fields, **tf_override},
                **top_override,
            }
        )
        with pytest.raises(VariationSchemaError):
            validate_variation_output(
                candidate,
                manifest,
                shared_params={},
                branch=branch,
                strict_turkish_quality=True,
            )


def _contains_schema_key(node: object, forbidden_keys: set[str]) -> bool:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in forbidden_keys or _contains_schema_key(value, forbidden_keys):
                return True
    elif isinstance(node, list):
        return any(_contains_schema_key(item, forbidden_keys) for item in node)
    return False


def test_gemini_provider_ignores_ollama_llm_model_and_uses_gemini_text_model() -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="gemini",
        llm_model="qwen2.5:3b",
        gemini_text_model="gemini-2.5-flash",
    )
    provider = create_variation_provider(settings)
    assert isinstance(provider, GeminiVariationProvider)
    assert provider.model == "gemini-2.5-flash"

    direct_fallback = GeminiVariationProvider(settings=settings, model="qwen2.5:3b")
    assert direct_fallback.model == "gemini-2.5-flash"

    empty_fallback = GeminiVariationProvider(settings=settings, model="")
    assert empty_fallback.model == "gemini-2.5-flash"


def test_gemini_provider_sanitizes_response_schema_against_additional_properties(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    from google.genai import _transformers

    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _create_sample_branches(db_conn, tmp_path, count=1)[0]
    manifest = ConceptManifest.model_validate(
        get_template(db_conn, "scholarship_exam_post").manifest
    )

    captured_calls: list[dict[str, object]] = []

    class _FakeModels:
        def generate_content(self, *, model, contents, config):
            captured_calls.append(
                {
                    "model": model,
                    "contents": contents,
                    "config": config,
                }
            )
            payload = {
                "text_fields": {
                    "headline": "KADIKÖY BURSLULUK SINAVI",
                    "exam_date": "18-19 Ocak",
                    "exam_days": "Cumartesi - Pazar",
                    "target_grades": "4-11. Sınıflar",
                    "badge_text": "%100'e Varan Burs",
                    "cta_text": "Hemen Başvur",
                    "caption_hook": "Kadıköy şubemizde bursluluk sınavı başvuruları başladı.",
                },
                "caption_body": (
                    "Kadıköy şubemizde düzenlenecek bursluluk sınavı ile eğitim fırsatlarını keşfedin. "
                    "Kontenjan dolmadan bilgi alın ve hemen başvurun."
                ),
                "hashtags": ["#kadikoy", "#bursluluk"],
                "stock_query_en": "students exam classroom",
            }
            return type("_Resp", (), {"text": json.dumps(payload, ensure_ascii=False)})()

    fake_client = type("_FakeClient", (), {"models": _FakeModels()})()
    provider = GeminiVariationProvider(
        settings=Settings(_env_file=None, llm_provider="gemini", gemini_text_model="gemini-2.5-flash"),
        model="gemini-2.5-flash",
        client=fake_client,
    )

    result = provider.generate(
        branch=branch,
        manifest=manifest,
        shared_params={"exam_name": "2027 Bursluluk Sınavı"},
    )
    assert result.text_fields["headline"] == "KADIKÖY BURSLULUK SINAVI"
    assert len(captured_calls) == 1

    config = captured_calls[0]["config"]
    sent_schema = config.response_schema
    assert isinstance(sent_schema, dict)
    forbidden = {"additionalProperties", "additional_properties", "$defs", "$ref"}
    assert not _contains_schema_key(sent_schema, forbidden)

    sdk_schema = _transformers.t_schema(None, sent_schema)
    sdk_dumped = sdk_schema.model_dump(exclude_none=True)
    assert not _contains_schema_key(
        sdk_dumped, {"additionalProperties", "additional_properties"}
    )


def test_a08_agency_and_custom_guides_messaging_angle_and_ngram_near_duplicate_retry(
    db_conn,
    tmp_path: Path,
) -> None:
    """A-08: Ajans/custom few-shot kılavuzu, şube açısı ve >%75 n-gram kopya yeniden denemesi."""
    from app.services.template_registry import get_template_manifest, sync_templates
    from app.services.variation_agent import (
        _build_structured_variation_prompts,
        compute_text_similarity,
    )

    sync_templates(db_conn)
    seeded_branches = _create_sample_branches(db_conn, tmp_path, count=2)
    agency_manifest = get_template_manifest(db_conn, "agency_poster_post")
    sys_prompt_b1, user_prompt_b1 = _build_structured_variation_prompts(
        branch=seeded_branches[0],
        manifest=agency_manifest,
        shared_params={"creative_brief": "Sınav motivasyonu"},
        avoid_texts=(),
        attempt=1,
        retry_reason=None,
    )
    sys_prompt_b2, user_prompt_b2 = _build_structured_variation_prompts(
        branch=seeded_branches[1],
        manifest=agency_manifest,
        shared_params={"creative_brief": "Sınav motivasyonu"},
        avoid_texts=(),
        attempt=1,
        retry_reason=None,
    )
    assert "NETİ UNUT, EKSİĞİ KAPAT" in sys_prompt_b1
    assert "BU ŞUBE İÇİN ÖNERİLEN MESAJ AÇISI" in sys_prompt_b1
    b1_ctx = json.loads(user_prompt_b1)["branch_context"]
    b2_ctx = json.loads(user_prompt_b2)["branch_context"]
    assert b1_ctx["messaging_angle"] != b2_ctx["messaging_angle"]

    # custom_* şablonları için de custom_template rehberi devreye girmeli
    custom_manifest = agency_manifest.model_copy(update={"code": "custom_deneme_kampi"})
    custom_sys, _ = _build_structured_variation_prompts(
        branch=seeded_branches[0],
        manifest=custom_manifest,
        shared_params={"campaign_topic": "Hızlandırma Kampı"},
        avoid_texts=(),
        attempt=1,
        retry_reason=None,
    )
    assert "STRATEJİNİ KUR, HEDEFİNE ULAŞ" in custom_sys

    # > %75 benzerlik tespiti (sadece ilçe adı değişen aynı cümle iskeleti)
    sim_high = compute_text_similarity(
        "Mamak şubemizde birebir rehberlik ve deneme analiziyle hedefe ulaş",
        "Çankaya şubemizde birebir rehberlik ve deneme analiziyle hedefe ulaş",
    )
    assert sim_high > 0.75
    sim_low = compute_text_similarity(
        "NETİ UNUT, EKSİĞİ KAPAT",
        "ZAMANINI DEĞİL, ODAĞINI YÖNET",
    )
    assert sim_low < 0.25

    # İkinci şube ilk denemede >%75 benzer başlık döndürdüğünde VariationService yeniden denemeli
    class _NearDuplicateStubProvider(VariationProvider):
        def generate(
            self,
            *,
            branch: BranchAccount,
            manifest: ConceptManifest,
            shared_params: Mapping[str, Any],
            avoid_texts: Sequence[str] = (),
            attempt: int = 1,
        ) -> VariationOutput:
            if branch.id == seeded_branches[0].id:
                return VariationOutput(
                    text_fields={
                        "headline": "Mamak ile birebir rehberlik ve analiz",
                        "subheadline": "Planlı çalışma ile netlerini yükselt.",
                        "caption_hook": "Mamak şubemizde yeni dönem kayıtları başladı.",
                    },
                    caption_body="Mamak şubemizde birebir rehberlik ve düzenli deneme analizleriyle yanınızdayız. Detaylı bilgi için hemen bize ulaşın.",
                    hashtags=["#mamak"],
                )
            if attempt == 1:
                return VariationOutput(
                    text_fields={
                        "headline": "Çankaya ile birebir rehberlik ve analiz",
                        "subheadline": "Planlı çalışma ile hedeflerine odaklan.",
                        "caption_hook": "Çankaya şubemizde yeni dönem kayıtları başladı.",
                    },
                    caption_body="Çankaya şubemizde birebir rehberlik ve düzenli deneme analizleriyle yanınızdayız. Detaylı bilgi için hemen bize ulaşın.",
                    hashtags=["#cankaya"],
                )
            return VariationOutput(
                text_fields={
                    "headline": "Çankaya: Stratejini Kur, Hızını Artır",
                    "subheadline": "Zaman yönetimi ve soru çözüm seanslarıyla fark yarat.",
                    "caption_hook": "Çankaya şubemizde hızlandırma programı başlıyor.",
                },
                caption_body="Sınav temposunu yakalamak için Çankaya şubemizde özgün soru çözüm grupları açıldı. Kontenjan dolmadan yerinizi ayırtın.",
                hashtags=["#cankaya"],
            )

    batch_id = insert_batch(
        db_conn,
        concept_code="brand_overlay_post",
    )
    db_conn.execute(
        "UPDATE campaign_batches SET shared_params = ? WHERE id = ?",
        (json.dumps({"campaign_topic": "Yeni Dönem"}, ensure_ascii=False), batch_id),
    )
    db_conn.commit()
    for br in seeded_branches:
        insert_job(db_conn, batch_id=batch_id, branch_id=br.id)
    res = VariationService(_NearDuplicateStubProvider(), max_duplicate_retries=2).generate_for_batch(
        db_conn, batch_id
    )
    assert res.ready_count == 2
    assert res.results[1].duplicate_detected is True
    assert res.results[1].attempts == 2
    assert res.results[1].job.text_fields["headline"] == "Çankaya: Stratejini Kur, Hızını Artır"
