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
from app.services.publisher import LocalPanelPublisher, PublisherAdapter
from app.services.template_registry import CaptionRules, ConceptManifest, get_template, sync_templates
from app.services.variation_agent import (
    HttpLLMVariationProvider,
    MockVariationProvider,
    VariationOutput,
    VariationProvider,
    VariationProviderError,
    VariationService,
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
    assert set(saved.text_fields.keys()) == {"caption_hook"}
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

    expected_dir = exports_root / "2026-12-15" / branch.slug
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
