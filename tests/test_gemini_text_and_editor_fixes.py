"""Canlı E2E düzeltmeleri: tarih/yıl enjeksiyonu, olgusal alan kilidi, kopya ayrımı ve editör testleri."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import BASE_DIR, TEMPLATES_DIR, Settings
from app.db.database import get_connection, init_db
from app.db.models import BranchAccount, ContentJob, JobStatus
from app.services.branch_service import BranchCreateInput, create_branch
from app.services.publisher import LocalPanelPublisher
from app.services.render_worker import MockRenderer, RenderWorker
from app.services.template_registry import (
    ConceptManifest,
    approve_and_activate_template,
    get_template,
    sync_templates,
)
from app.services.variation_agent import (
    GeminiVariationProvider,
    VariationOutput,
    VariationProvider,
    VariationSchemaError,
    VariationService,
    _build_structured_variation_prompts,
    validate_variation_output,
)
from app.web_app import create_app
from tests.conftest import insert_batch, insert_branch, insert_job


def _build_studio_app(tmp_path: Path) -> tuple[Any, Path]:
    root = tmp_path / "studio_fixes"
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
        folder_opener=lambda _p: None,
        settings=Settings(db_path=db_path, exports_dir=exports_dir, llm_provider="mock"),
        start_worker=False,
    )
    return app, db_path


def _seed_branches(conn: sqlite3.Connection, tmp_path: Path) -> list[BranchAccount]:
    logo_dir = tmp_path / "logos"
    logo_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("Kadıköy Final", "kadikoy_final", "İstanbul", "Kadıköy", "0216 111 11 11", "Akademik ve sıcak"),
        ("Çankaya Final", "cankaya_final", "Ankara", "Çankaya", "0312 222 22 22", "Disiplinli ve dinamik"),
    ]
    branches: list[BranchAccount] = []
    for idx, (name, handle, city, district, phone, tone) in enumerate(specs, start=1):
        logo = logo_dir / f"{handle}.png"
        logo.write_bytes(b"PNG")
        branches.append(
            create_branch(
                conn,
                BranchCreateInput(
                    handle=f"@{handle}",
                    display_name=name,
                    city=city,
                    district=district,
                    phone_primary=phone,
                    address=f"{district} Cad. No:{idx}",
                    application_url=f"https://ornek.edu.tr/{handle}",
                    brand_tagline="Eğitimde Güvenin Adresi",
                    logo_path=str(logo),
                    primary_color="#071A52",
                    secondary_color="#FFD400",
                    tone_notes=tone,
                    default_hashtags=[f"#{district.lower()}"],
                ),
            )
        )
    return branches


def test_prompt_includes_current_year_and_past_year_is_caught_and_repaired(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branch = _seed_branches(db_conn, tmp_path)[0]
    manifest = ConceptManifest.model_validate(
        get_template(db_conn, "scholarship_exam_post").manifest
    )

    fixed_today = date(2026, 12, 16)
    system_prompt, user_prompt = _build_structured_variation_prompts(
        branch=branch,
        manifest=manifest,
        shared_params={"campaign_topic": "2027 Bursluluk Sınavı"},
        avoid_texts=(),
        attempt=1,
        retry_reason=None,
        today=fixed_today,
    )
    assert "Bugünün tarihi: 2026-12-16, aktif yıl: 2026" in system_prompt
    assert "2025" in system_prompt
    user_payload = json.loads(user_prompt)
    assert user_payload["current_date"] == "2026-12-16"
    assert user_payload["current_year"] == 2026

    past_year_output = VariationOutput(
        text_fields={
            "headline": "2025 BURSLULUK SINAVI BAŞLIYOR",
            "exam_date": "16 - 17 OCAK",
            "exam_days": "Cumartesi - Pazar",
            "target_grades": "4-11. Sınıflar",
            "badge_text": "Kadıköy Burs Fırsatı",
            "cta_text": "Hemen Başvurun!",
            "caption_hook": "Kadıköy şubemizde bursluluk sınavı heyecanı başlıyor.",
        },
        caption_body=(
            "Kadıköy şubemizde düzenlenecek bursluluk sınavı ile avantajlı kayıt fırsatını yakalayın. "
            "Detaylı bilgi için şubemize başvurun ve kontenjanınızı ayırtın."
        ),
        hashtags=["#kadikoy", "#yks2026"],
        stock_query_en="students studying exam",
    )

    # Brief içinde geçmiş yıl yoksa validate_variation_output reddetmeli
    with pytest.raises(VariationSchemaError, match="2025"):
        validate_variation_output(
            past_year_output,
            manifest,
            shared_params={"campaign_topic": "Bursluluk Sınavı"},
            branch=branch,
            strict_turkish_quality=True,
            current_year=2026,
        )

    # Brief içinde açıkça 2025 varsa izin verilmeli
    allowed = validate_variation_output(
        past_year_output,
        manifest,
        shared_params={"campaign_topic": "2025 Mezuniyet Buluşması"},
        branch=branch,
        strict_turkish_quality=True,
        current_year=2026,
    )
    assert "2025" in allowed.text_fields["headline"]

    # GeminiVariationProvider ilk yanıtta geçmiş yıl alırsa onarım çağrısıyla aktif yıla düzeltmeli
    calls: list[dict[str, Any]] = []

    class _PastYearThenRepairedModels:
        def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            calls.append({"model": model, "contents": contents})
            if len(calls) == 1:
                payload = {
                    "text_fields": {
                        "headline": "KADIKÖY BURSLULUK SINAVI",
                        "exam_date": "16 - 17 OCAK 2025",
                        "exam_days": "Cumartesi - Pazar",
                        "target_grades": "4-11. Sınıflar",
                        "badge_text": "Kadıköy Burs Fırsatı",
                        "cta_text": "Hemen Başvurun!",
                        "caption_hook": "Kadıköy şubemizde bursluluk sınavı başvuruları başladı.",
                    },
                    "caption_body": (
                        "Kadıköy şubemizde 2025 bursluluk sınavı için başvurular açıldı. "
                        "Detaylı bilgi almak için hemen şubemize ulaşın."
                    ),
                    "hashtags": ["#kadikoy", "#bursluluk2025"],
                    "stock_query_en": "students exam classroom",
                }
            else:
                assert "2025" in contents
                payload = {
                    "text_fields": {
                        "headline": "KADIKÖY BURSLULUK SINAVI",
                        "exam_date": "16 - 17 OCAK",
                        "exam_days": "Cumartesi - Pazar",
                        "target_grades": "4-11. Sınıflar",
                        "badge_text": "Kadıköy Burs Fırsatı",
                        "cta_text": "Hemen Başvurun!",
                        "caption_hook": "Kadıköy şubemizde bursluluk sınavı başvuruları başladı.",
                    },
                    "caption_body": (
                        f"Kadıköy şubemizde {date.today().year} dönemi bursluluk sınavı için başvurular açıldı. "
                        "Detaylı bilgi almak için hemen şubemize ulaşın."
                    ),
                    "hashtags": ["#kadikoy", f"#bursluluk{date.today().year}"],
                    "stock_query_en": "students exam classroom",
                }
            return type("_Resp", (), {"text": json.dumps(payload, ensure_ascii=False)})()

    fake_client = type("_FakeClient", (), {"models": _PastYearThenRepairedModels()})()
    provider = GeminiVariationProvider(
        settings=Settings(
            _env_file=None,
            llm_provider="gemini",
            gemini_api_key=SecretStr("test-key"),
            gemini_text_model="gemini-2.5-flash",
        ),
        model="gemini-2.5-flash",
        client=fake_client,
    )
    repaired = provider.generate(
        branch=branch,
        manifest=manifest,
        shared_params={"campaign_topic": "Bursluluk Sınavı"},
    )
    assert len(calls) == 2
    assert "2025" not in repaired.text_fields["exam_date"]
    assert "2025" not in repaired.caption_body
    assert str(date.today().year) in repaired.caption_body


def test_multi_branch_batch_locks_factual_fields_and_differentiates_creative_fields(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    branches = _seed_branches(db_conn, tmp_path)

    class _DriftingFactualProvider(VariationProvider):
        """İkinci şubeye yanlışlıkla farklı sınav ayı uyduran sahte sağlayıcı."""

        def __init__(self) -> None:
            self.seen_shared_params: list[dict[str, Any]] = []

        def generate(
            self,
            *,
            branch: BranchAccount,
            manifest: ConceptManifest,
            shared_params: Mapping[str, Any],
            avoid_texts: Sequence[str] = (),
            attempt: int = 1,
        ) -> VariationOutput:
            self.seen_shared_params.append(dict(shared_params))
            if branch.slug == "kadikoy-final":
                return VariationOutput(
                    text_fields={
                        "headline": "KADIKÖY BURSLULUK SINAVI",
                        "exam_date": "16 - 17 OCAK",
                        "exam_days": "Cumartesi - Pazar",
                        "target_grades": "4, 5, 6, 7, 9, 10 ve 11. Sınıflar",
                        "badge_text": "Kadıköy'e Özel %100 Burs",
                        "cta_text": "Başvuru için Hemen Bizi Arayın!",
                        "caption_hook": "Kadıköy şubemizde sıcak akademik rehberlikle sınava hazırlanın.",
                    },
                    caption_body=(
                        "Kadıköy şubemizde 16-17 Ocak bursluluk sınavı için kayıtlarımız devam ediyor. "
                        "Kontenjan dolmadan yerinizi ayırtmak için hemen başvurun."
                    ),
                    hashtags=["#kadikoy", "#bursluluk"],
                )
            # 2. şube bilerek farklı tarih/gün/sınıf döndürmeye çalışır
            return VariationOutput(
                text_fields={
                    "headline": "ÇANKAYA BURSLULUK FIRSATI",
                    "exam_date": "22 - 23 ŞUBAT",
                    "exam_days": "Pazartesi - Salı",
                    "target_grades": "Sadece 12. Sınıflar",
                    "badge_text": "Çankaya Derece Bursu",
                    "cta_text": "Farklı Çağrı Metni",
                    "caption_hook": "Çankaya şubemizde disiplinli kadromuzla başarıya odaklanın.",
                },
                caption_body=(
                    "Çankaya şubemizde disiplinli çalışma programımızla bursluluk sınavına hazırız. "
                    "Başvuru ve detaylı bilgi için hemen şubemize ulaşın."
                ),
                hashtags=["#cankaya", "#bursluluk"],
            )

    batch_id = insert_batch(
        db_conn,
        concept_code="scholarship_exam_post",
        concept_version="1.0.0",
        target_date="2026-12-16",
    )
    # 1) shared_params boş olsa bile ilk şubedeki olgusal alanlar ikinci şubeye kilitlenmeli
    for b in branches:
        insert_job(db_conn, batch_id=batch_id, branch_id=b.id)

    provider = _DriftingFactualProvider()
    res = VariationService(provider).generate_for_batch(db_conn, batch_id)
    assert res.ready_count == 2
    assert res.error_count == 0

    j1, j2 = res.results[0].job, res.results[1].job
    for factual_key in ("exam_date", "exam_days", "target_grades", "cta_text"):
        assert j1.text_fields[factual_key] == j2.text_fields[factual_key]
    assert j2.text_fields["exam_date"] == "16 - 17 OCAK"
    assert j2.text_fields["exam_days"] == "Cumartesi - Pazar"
    assert j2.text_fields["target_grades"] == "4, 5, 6, 7, 9, 10 ve 11. Sınıflar"
    assert provider.seen_shared_params[1]["exam_date"] == "16 - 17 OCAK"

    # Yaratıcı alanlar her şube için özgün olmalı
    assert j1.text_fields["headline"] != j2.text_fields["headline"]
    assert j1.text_fields["caption_hook"] != j2.text_fields["caption_hook"]
    assert j1.text_fields["badge_text"] != j2.text_fields["badge_text"]
    assert j1.caption != j2.caption


def test_shared_factual_fields_do_not_trigger_400_while_creative_duplicates_do(
    tmp_path: Path,
) -> None:
    app, db_path = _build_studio_app(tmp_path)
    with TestClient(app) as client:
        conn = get_connection(db_path)
        init_db(conn)
        try:
            branches = _seed_branches(conn, tmp_path)
            approve_and_activate_template(conn, "scholarship_exam_post")
            batch_id = insert_batch(
                conn,
                concept_code="scholarship_exam_post",
                concept_version="1.0.0",
                target_date="2026-12-16",
            )
            shared_factual = {
                "exam_date": "16 - 17 OCAK",
                "exam_days": "Cumartesi - Pazar",
                "target_grades": "4, 5, 6, 7, 9, 10 ve 11. Sınıflar",
                "cta_text": "Başvuru için Hemen Bizi Arayın!",
            }
            j1_id = insert_job(conn, batch_id=batch_id, branch_id=branches[0].id, status=JobStatus.METIN_HAZIR)
            j2_id = insert_job(conn, batch_id=batch_id, branch_id=branches[1].id, status=JobStatus.METIN_HAZIR)
            conn.execute(
                "UPDATE content_jobs SET text_fields = ?, caption = ? WHERE id = ?",
                (
                    json.dumps(
                        {
                            **shared_factual,
                            "headline": "KADIKÖY BURSLULUK SINAVI",
                            "caption_hook": "Kadıköy şubemizde bursluluk başvuruları başladı.",
                            "badge_text": "Kadıköy Özel Burs",
                        },
                        ensure_ascii=False,
                    ),
                    "Kadıköy şubemizde bursluluk sınavı heyecanı başlıyor. Hemen başvurun.",
                    j1_id,
                ),
            )
            conn.execute(
                "UPDATE content_jobs SET text_fields = ?, caption = ? WHERE id = ?",
                (
                    json.dumps(
                        {
                            **shared_factual,
                            "headline": "ÇANKAYA BURSLULUK SINAVI",
                            "caption_hook": "Çankaya şubemizde erken başvuru fırsatı başladı.",
                            "badge_text": "Çankaya Derece Bursu",
                        },
                        ensure_ascii=False,
                    ),
                    "Çankaya şubemizde bursluluk sınavı kayıtları açıldı. Kontenjanı kaçırmayın.",
                    j2_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # 1) Ortak olgusal alanlar aynıyken approve-render HTTP 400 dönmemeli -> 200 RENDER_KUYRUKTA
        ok_resp = client.post(
            f"/api/jobs/{j2_id}/approve-render",
            json={
                "text_fields": {
                    **shared_factual,
                    "headline": "ÇANKAYA BURSLULUK SINAVI",
                    "caption_hook": "Çankaya şubemizde erken başvuru fırsatı başladı.",
                    "badge_text": "Çankaya Derece Bursu",
                },
                "caption": "Çankaya şubemizde bursluluk sınavı kayıtları açıldı. Kontenjanı kaçırmayın.",
                "layout_overrides": {
                    "version": 1,
                    "designVariant": "top_hero",
                    "themeVariant": "navy",
                    "overlayMode": "themed",
                },
                "out_of_safe_zone_blocks": [],
                "confirm_safe_zone_overflow": False,
            },
        )
        assert ok_resp.status_code == 200, ok_resp.text
        assert ok_resp.json()["status"] == JobStatus.RENDER_KUYRUKTA.value

        # Job 2'yi tekrar METIN_HAZIR yapıp yaratıcı alan kopyalarının hala reddedildiğini doğrula
        conn = get_connection(db_path)
        try:
            conn.execute(
                "UPDATE content_jobs SET status = ? WHERE id = ?",
                (JobStatus.METIN_HAZIR.value, j2_id),
            )
            conn.commit()
        finally:
            conn.close()

        # 2) Aynı headline (Türkçe İ/i farkıyla) yakalanmaya devam etmeli -> HTTP 400
        dup_headline = client.post(
            f"/api/jobs/{j2_id}/approve-render",
            json={
                "text_fields": {
                    **shared_factual,
                    "headline": "kadıköy bursluluk sınavı!",
                    "caption_hook": "Çankaya şubemizde erken başvuru fırsatı başladı.",
                    "badge_text": "Çankaya Derece Bursu",
                },
                "caption": "Çankaya şubemizde bursluluk sınavı kayıtları açıldı. Kontenjanı kaçırmayın.",
            },
        )
        assert dup_headline.status_code == 400
        assert "Kadıköy Final" in dup_headline.json()["detail"]

        # 3) Aynı caption_body / caption yakalanmaya devam etmeli -> HTTP 400
        dup_caption = client.post(
            f"/api/jobs/{j2_id}/approve-render",
            json={
                "text_fields": {
                    **shared_factual,
                    "headline": "ÇANKAYA BURSLULUK SINAVI",
                    "caption_hook": "Çankaya şubemizde erken başvuru fırsatı başladı.",
                    "badge_text": "Çankaya Derece Bursu",
                },
                "caption": "KADIKÖY ŞUBEMİZDE BURSLULUK SINAVI HEYECANI BAŞLIYOR. HEMEN BAŞVURUN!",
            },
        )
        assert dup_caption.status_code == 400
        assert "Kadıköy Final" in dup_caption.json()["detail"]


def test_default_top_hero_navy_themed_no_false_positive_safezone_409_and_no_view_transition(
    tmp_path: Path,
) -> None:
    app, db_path = _build_studio_app(tmp_path)
    with TestClient(app) as client:
        conn = get_connection(db_path)
        init_db(conn)
        try:
            branch = _seed_branches(conn, tmp_path)[0]
            batch_id = insert_batch(conn, concept_code="scholarship_exam_post")
            job_id = insert_job(conn, batch_id=batch_id, branch_id=branch.id, status=JobStatus.METIN_HAZIR)
            conn.execute(
                "UPDATE content_jobs SET text_fields = ?, caption = ? WHERE id = ?",
                (
                    json.dumps(
                        {
                            "headline": "KADIKÖY BURSLULUK SINAVI",
                            "exam_date": "16 - 17 OCAK",
                            "exam_days": "Cumartesi - Pazar",
                            "target_grades": "4-11. Sınıflar",
                            "badge_text": "1.YE TABLET HEDİYE!",
                            "cta_text": "Başvuru için Hemen Bizi Arayın!",
                            "caption_hook": "Kadıköy şubemizde bursluluk sınavı başlıyor.",
                        },
                        ensure_ascii=False,
                    ),
                    "Kadıköy şubemizde bursluluk sınavı başlıyor. Hemen kayıt olun.",
                    job_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # Varsayılan top_hero + navy + themed yerleşiminde yanlış pozitif 409 oluşmamalı
        approve_ok = client.post(
            f"/api/jobs/{job_id}/approve-render",
            json={
                "text_fields": {
                    "headline": "KADIKÖY BURSLULUK SINAVI",
                    "exam_date": "16 - 17 OCAK",
                    "exam_days": "Cumartesi - Pazar",
                    "target_grades": "4-11. Sınıflar",
                    "badge_text": "1.YE TABLET HEDİYE!",
                    "cta_text": "Başvuru için Hemen Bizi Arayın!",
                    "caption_hook": "Kadıköy şubemizde bursluluk sınavı başlıyor.",
                },
                "caption": "Kadıköy şubemizde bursluluk sınavı başlıyor. Hemen kayıt olun.",
                "layout_overrides": {
                    "version": 1,
                    "designVariant": "top_hero",
                    "themeVariant": "navy",
                    "overlayMode": "themed",
                },
                "out_of_safe_zone_blocks": ["media_block"],
                "confirm_safe_zone_overflow": False,
            },
        )
        assert approve_ok.status_code == 200, approve_ok.text
        assert approve_ok.json()["status"] == JobStatus.RENDER_KUYRUKTA.value

        # Editör HTML ve CSS içinde cross-document @view-transition opt-in bulunmamalı
        editor_html = client.get(f"/jobs/{job_id}/editor")
        assert editor_html.status_code == 200
        assert "@view-transition" not in editor_html.text

    css_text = (BASE_DIR / "app" / "web" / "static" / "css" / "studio_theme.css").read_text(
        encoding="utf-8"
    )
    assert "@view-transition" not in css_text
    assert "view-transition-name" not in css_text

    scholarship_tsx = (
        BASE_DIR / "renderer" / "src" / "concepts" / "ScholarshipExamPost.tsx"
    ).read_text(encoding="utf-8")
    assert "paddingTop: 12" in scholarship_tsx
    assert 'padding: "28px 60px 60px 60px"' in scholarship_tsx

    editor_tsx = (BASE_DIR / "renderer" / "src" / "editor" / "StudioEditorApp.tsx").read_text(
        encoding="utf-8"
    )
    assert "SAFE_ZONE_TOLERANCE_PX = 2.0" in editor_tsx


def test_api_v1_scholarship_batch_preserves_shared_factual_fields_through_approve_render(
    tmp_path: Path,
) -> None:
    app, db_path = _build_studio_app(tmp_path)
    with TestClient(app) as client:
        conn = get_connection(db_path)
        init_db(conn)
        try:
            branches = _seed_branches(conn, tmp_path)
            approve_and_activate_template(conn, "scholarship_exam_post")
        finally:
            conn.close()

        resp = client.post(
            "/api/v1/batches",
            data={
                "concept_code": "scholarship_exam_post",
                "target_date": "2026-12-16",
                "branch_mode": "branch_varied",
                "branch_ids": [str(branches[0].id), str(branches[1].id)],
                "shared__campaign_topic": "2027 Bursluluk ve Kabul Sınavı",
                "shared__shared_exam_date": "16 - 17 OCAK",
                "shared__shared_exam_days": "Cumartesi - Pazar",
                "shared__shared_target_grades": "4, 5, 6, 7, 9, 10 ve 11. Sınıflar",
                "shared__shared_cta_text": "Başvuru için Hemen Bizi Arayın!",
            },
        )
        assert resp.status_code == 201, resp.text
        jobs = resp.json()["jobs"]
        assert len(jobs) == 2

        j1, j2 = jobs[0], jobs[1]
        for key in ("exam_date", "exam_days", "target_grades", "cta_text"):
            assert j1["text_fields"][key] == j2["text_fields"][key]
        assert j1["text_fields"]["exam_date"] == "16 - 17 OCAK"
        assert j1["text_fields"]["headline"] != j2["text_fields"]["headline"]
        assert j1["text_fields"]["caption_hook"] != j2["text_fields"]["caption_hook"]
        assert j1["text_fields"]["badge_text"] != j2["text_fields"]["badge_text"]
        assert j1["caption"] != j2["caption"]

        for job in (j1, j2):
            app_resp = client.post(
                f"/api/jobs/{job['id']}/approve-render",
                json={
                    "text_fields": job["text_fields"],
                    "caption": job["caption"],
                    "layout_overrides": {
                        "version": 1,
                        "designVariant": "top_hero",
                        "themeVariant": "navy",
                        "overlayMode": "themed",
                    },
                    "out_of_safe_zone_blocks": [],
                    "confirm_safe_zone_overflow": False,
                },
            )
            assert app_resp.status_code == 200, app_resp.text
            assert app_resp.json()["status"] == JobStatus.RENDER_KUYRUKTA.value

