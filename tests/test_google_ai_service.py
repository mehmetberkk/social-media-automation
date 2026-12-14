"""Google AI servis katmanı, /api/v1/ai uçları ve Gemini varyasyon sağlayıcısı için sıfır maliyetli mock testler."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.db.models import BranchAccount
from app.services import google_ai_service
from app.services.background_pool import parse_background_preset
from app.services.google_ai_service import (
    MANDATORY_NEGATIVE_PROMPT,
    GoogleAIConfigError,
    build_poster_prompt,
    create_genai_client,
    edit_background_draft,
    generate_background_candidates,
    get_ai_status,
    save_draft_to_pool,
)
from app.services.template_registry import (
    CaptionRules,
    ConceptManifest,
    TextFieldSpec,
)
from app.services.variation_agent import (
    GeminiVariationProvider,
    create_variation_provider,
)
from app.web_app import create_app


def _make_png_bytes(color: tuple[int, int, int] = (14, 31, 84)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (108, 135), color=color).save(buf, format="PNG")
    return buf.getvalue()


class _FakeModelsAPI:
    def __init__(
        self,
        *,
        text_reply: str = "Clean studio navy backdrop with bright classroom below.",
        image_bytes: bytes | None = None,
        raise_on_text: Exception | None = None,
        raise_on_image: Exception | None = None,
    ) -> None:
        self.text_reply = text_reply
        self.image_bytes = image_bytes or _make_png_bytes()
        self.raise_on_text = raise_on_text
        self.raise_on_image = raise_on_image
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: Any, config: Any = None) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        modalities = getattr(config, "response_modalities", None) or []
        if "IMAGE" in modalities:
            if self.raise_on_image is not None:
                raise self.raise_on_image
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(
                                    inline_data=SimpleNamespace(data=self.image_bytes)
                                )
                            ]
                        )
                    )
                ]
            )

        if self.raise_on_text is not None:
            raise self.raise_on_text
        return SimpleNamespace(text=self.text_reply)


class _FakeGenAIClient:
    def __init__(self, models_api: _FakeModelsAPI) -> None:
        self.models = models_api


def _build_test_client(
    tmp_path: Path,
    *,
    gemini_api_key: str = "dummy-test-key",
    use_vertexai: bool = False,
    cloud_project: str = "",
) -> TestClient:
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "studio.db",
        exports_dir=tmp_path / "exports",
        ai_drafts_dir=tmp_path / "ai_drafts",
        gemini_api_key=gemini_api_key,
        google_genai_use_vertexai=use_vertexai,
        google_cloud_project=cloud_project,
        gemini_text_model="gemini-2.5-flash",
        gemini_image_model="gemini-2.5-flash-image",
    )
    app = create_app(
        db_path=tmp_path / "studio.db",
        exports_dir=tmp_path / "exports",
        backgrounds_dir=tmp_path / "backgrounds",
        logos_dir=tmp_path / "logos",
        campaign_assets_dir=tmp_path / "campaign_assets",
        settings=settings,
        start_worker=False,
    )
    return TestClient(app)


def test_get_ai_status_modes_and_no_key_leak() -> None:
    unconfigured = Settings(_env_file=None, gemini_api_key="", google_genai_use_vertexai=False)
    status_unconf = get_ai_status(unconfigured)
    assert status_unconf["configured"] is False
    assert status_unconf["mode"] == "unconfigured"
    assert "gemini_api_key" not in status_unconf

    ai_studio = Settings(_env_file=None, gemini_api_key="secret-token-value")
    status_studio = get_ai_status(ai_studio)
    assert status_studio["configured"] is True
    assert status_studio["mode"] == "ai_studio"
    assert "secret-token-value" not in json.dumps(status_studio)

    vertex = Settings(
        _env_file=None,
        google_genai_use_vertexai=True,
        google_cloud_project="my-gcp-proj",
        google_cloud_location="europe-west1",
    )
    status_vertex = get_ai_status(vertex)
    assert status_vertex["configured"] is True
    assert status_vertex["mode"] == "vertex_ai"


def test_create_genai_client_unconfigured_raises() -> None:
    unconfigured = Settings(_env_file=None, gemini_api_key="", google_genai_use_vertexai=False)
    with pytest.raises(GoogleAIConfigError):
        create_genai_client(unconfigured)


def test_build_poster_prompt_llm_and_deterministic_fallback() -> None:
    settings = Settings(_env_file=None, gemini_api_key="dummy-test-key")
    fake_models = _FakeModelsAPI(
        text_reply="Editorial 4:5 poster scene with clean top half and modern study desk."
    )
    prompt_ok = build_poster_prompt(
        "brand_overlay_post",
        "top_hero",
        "navy",
        "YKS çalışma kampı",
        settings=settings,
        client=_FakeGenAIClient(fake_models),
    )
    assert "#0E1F54" in prompt_ok
    assert MANDATORY_NEGATIVE_PROMPT in prompt_ok

    failing_models = _FakeModelsAPI(raise_on_text=RuntimeError("network down"))
    prompt_fallback = build_poster_prompt(
        "split_left",
        "split_left",
        "yellow",
        "Bursluluk sınavı",
        settings=settings,
        client=_FakeGenAIClient(failing_models),
    )
    assert "Left 55%" in prompt_fallback
    assert "#FFD100" in prompt_fallback
    assert MANDATORY_NEGATIVE_PROMPT in prompt_fallback


def test_generate_and_edit_service_4_5_aspect_ratio(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        gemini_api_key="dummy-test-key",
        ai_drafts_dir=tmp_path / "drafts",
    )
    fake_models = _FakeModelsAPI()
    fake_client = _FakeGenAIClient(fake_models)

    candidates = generate_background_candidates(
        concept_code="brand_overlay_post",
        layout="top_hero",
        theme="navy",
        user_idea_tr="Sınav motivasyon afişi",
        count=1,
        settings=settings,
        client=fake_client,
        drafts_dir=tmp_path / "drafts",
    )
    assert len(candidates) == 1
    draft_id = candidates[0]["draft_id"]
    draft_file = tmp_path / "drafts" / f"{draft_id}.png"
    assert draft_file.is_file()
    assert MANDATORY_NEGATIVE_PROMPT in candidates[0]["prompt_used"]

    image_call = [
        c
        for c in fake_models.calls
        if "IMAGE" in (getattr(c["config"], "response_modalities", None) or [])
    ][0]
    assert image_call["config"].image_config.aspect_ratio == "4:5"

    edited = edit_background_draft(
        draft_id=draft_id,
        instruction_tr="Işığı biraz daha sıcak yap",
        concept_code="brand_overlay_post",
        layout="top_hero",
        theme="navy",
        settings=settings,
        client=fake_client,
        drafts_dir=tmp_path / "drafts",
    )
    assert edited["draft_id"] != draft_id
    assert edited["source_draft_id"] == draft_id
    assert (tmp_path / "drafts" / f"{edited['draft_id']}.png").is_file()


@pytest.mark.parametrize(
    ("layout", "theme", "expected_prefix"),
    [
        ("top_hero", "navy", "top_navy_"),
        ("split_left", "yellow", "split_yellow_"),
        ("center_stage", "light", "center_light_"),
        ("bottom_band", "navy", "bottom_navy_"),
    ],
)
def test_save_draft_to_pool_matches_background_preset(
    tmp_path: Path,
    layout: str,
    theme: str,
    expected_prefix: str,
) -> None:
    drafts_dir = tmp_path / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    draft_id = "draft_preset_check"
    (drafts_dir / f"{draft_id}.png").write_bytes(_make_png_bytes())

    saved = save_draft_to_pool(
        draft_id=draft_id,
        concept_code="brand_overlay_post",
        layout=layout,
        theme=theme,
        label="Örnek Kampanya",
        drafts_dir=drafts_dir,
        backgrounds_dir=tmp_path / "backgrounds",
    )
    assert saved["filename"].startswith(expected_prefix)
    preset = parse_background_preset(saved["filename"])
    assert preset is not None
    assert preset["designVariant"] == layout
    assert preset["themeVariant"] == theme
    assert Path(saved["path"]).is_file()


def test_api_ai_endpoints_flow_and_error_handling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_models = _FakeModelsAPI()
    monkeypatch.setattr(
        google_ai_service,
        "create_genai_client",
        lambda _settings=None: _FakeGenAIClient(fake_models),
    )

    with _build_test_client(tmp_path) as client:
        status_resp = client.get("/api/v1/ai/status")
        assert status_resp.status_code == 200
        status_body = status_resp.json()
        assert status_body["configured"] is True
        assert status_body["mode"] == "ai_studio"
        assert "dummy-test-key" not in status_resp.text

        gen_resp = client.post(
            "/api/v1/ai/backgrounds/generate",
            json={
                "concept_code": "brand_overlay_post",
                "layout": "split_left",
                "theme": "yellow",
                "user_idea_tr": "Birebir rehberlik odaklı çalışma sahnesi",
                "count": 1,
            },
        )
        assert gen_resp.status_code == 200
        gen_data = gen_resp.json()
        assert gen_data["ok"] is True
        draft_id = gen_data["candidates"][0]["draft_id"]

        draft_resp = client.get(f"/api/v1/ai/drafts/{draft_id}")
        assert draft_resp.status_code == 200
        assert draft_resp.headers["content-type"].startswith("image/png")

        # Path-traversal reddi
        for bad_id in ("..%2F..%2Fetc%2Fpasswd", "subdir/draft_1", "bad$id"):
            bad_resp = client.get(f"/api/v1/ai/drafts/{bad_id}")
            assert bad_resp.status_code == 403

        edit_resp = client.post(
            "/api/v1/ai/backgrounds/edit",
            json={
                "draft_id": draft_id,
                "instruction_tr": "Arka plan kontrastını güçlendir",
                "concept_code": "brand_overlay_post",
                "layout": "split_left",
                "theme": "yellow",
            },
        )
        assert edit_resp.status_code == 200
        edited_id = edit_resp.json()["candidate"]["draft_id"]
        assert edited_id != draft_id

        save_resp = client.post(
            "/api/v1/ai/backgrounds/save-to-pool",
            json={
                "draft_id": edited_id,
                "concept_code": "brand_overlay_post",
                "layout": "split_left",
                "theme": "yellow",
                "label": "Rehberlik",
            },
        )
        assert save_resp.status_code == 200
        save_data = save_resp.json()
        assert save_data["filename"].startswith("split_yellow_")
        assert save_data["preset"]["designVariant"] == "split_left"
        assert save_data["preset"]["themeVariant"] == "yellow"

        missing_edit = client.post(
            "/api/v1/ai/backgrounds/edit",
            json={
                "draft_id": "draft_missing_9999",
                "instruction_tr": "Renk düzelt",
                "concept_code": "brand_overlay_post",
                "layout": "top_hero",
                "theme": "navy",
            },
        )
        assert missing_edit.status_code == 404


def test_api_ai_unconfigured_returns_400_and_external_error_returns_502(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _build_test_client(tmp_path / "unconf", gemini_api_key="") as unconf_client:
        res_400 = unconf_client.post(
            "/api/v1/ai/backgrounds/generate",
            json={
                "concept_code": "brand_overlay_post",
                "layout": "top_hero",
                "theme": "navy",
                "user_idea_tr": "Deneme sınavı",
            },
        )
        assert res_400.status_code == 400
        assert "detail" in res_400.json()

    failing_models = _FakeModelsAPI(raise_on_image=RuntimeError("upstream quota exceeded"))
    monkeypatch.setattr(
        google_ai_service,
        "create_genai_client",
        lambda _settings=None: _FakeGenAIClient(failing_models),
    )
    with _build_test_client(tmp_path / "err") as err_client:
        res_502 = err_client.post(
            "/api/v1/ai/backgrounds/generate",
            json={
                "concept_code": "brand_overlay_post",
                "layout": "top_hero",
                "theme": "navy",
                "user_idea_tr": "Deneme sınavı",
            },
        )
        assert res_502.status_code == 502
        assert "detail" in res_502.json()


def test_gemini_variation_provider_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="gemini",
        gemini_api_key="dummy-test-key",
        gemini_text_model="gemini-2.5-flash",
    )
    provider = create_variation_provider(settings)
    assert isinstance(provider, GeminiVariationProvider)

    fake_json = json.dumps(
        {
            "text_fields": {
                "headline": "KADIKÖY'DE HEDEFİNİ BÜYÜT",
                "subheadline": "Düzenli deneme analizi ve birebir rehberlikle sınava güvenle hazırlan.",
            },
            "caption_body": (
                "Kadıköy şubemizde yeni dönem kayıtları başladı. "
                "Erken kayıt fırsatları için şubemizden hemen bilgi alın."
            ),
            "hashtags": ["#yks2026", "#kadikoyegitim"],
            "stock_query_en": "students studying library desk",
        },
        ensure_ascii=False,
    )
    fake_models = _FakeModelsAPI(text_reply=fake_json)
    monkeypatch.setattr(
        google_ai_service,
        "create_genai_client",
        lambda _settings=None: _FakeGenAIClient(fake_models),
    )

    now = datetime.now(timezone.utc)
    branch = BranchAccount(
        id=1,
        slug="kadikoy-sube",
        handle="kadikoy_dershane",
        display_name="Kadıköy Şube",
        city="İstanbul",
        district="Kadıköy",
        phone="0216 000 00 00",
        primary_color="#0E1F54",
        secondary_color="#FFD100",
        font_family="Inter",
        tone_notes="Akademik ve motive edici",
        default_hashtags=["#kadikoy"],
        created_at=now,
        updated_at=now,
    )
    manifest = ConceptManifest(
        code="brand_overlay_post",
        name="Marka Afiş",
        version="1.0.0",
        media_type="POST",
        width=1080,
        height=1350,
        fps=30,
        duration_frames=1,
        renderer_composition_id="BrandOverlayPost",
        text_fields=[
            TextFieldSpec(name="headline", label="Ana Başlık", required=True, max_chars=50),
            TextFieldSpec(name="subheadline", label="Alt Başlık", required=False, max_chars=120),
        ],
        caption_rules=CaptionRules(required=True, max_hashtags=5),
    )

    output = provider.generate(
        branch=branch,
        manifest=manifest,
        shared_params={"exam_name": "YKS 2026"},
    )
    assert output.text_fields["headline"] == "KADIKÖY'DE HEDEFİNİ BÜYÜT"
    assert output.stock_query_en == "students studying library desk"


def test_build_poster_prompt_concept_style_hints_and_negative_rules() -> None:
    # Deterministic fallback when user_idea_tr is empty
    p_scholarship = build_poster_prompt(
        "scholarship_exam_post", "top_hero", "navy", ""
    )
    p_editorial = build_poster_prompt(
        "editorial_card_post", "center_stage", "light", ""
    )
    p_brand = build_poster_prompt(
        "brand_overlay_post", "bottom_band", "yellow", ""
    )

    assert "scholarship and exam campaign" in p_scholarship.lower()
    assert "editorial guidance, motivation" in p_editorial.lower()
    assert "corporate education academy" in p_brand.lower()

    for prompt_text, expected_hex in (
        (p_scholarship, "#0E1F54"),
        (p_editorial, "#F7F8FA"),
        (p_brand, "#FFD100"),
    ):
        assert MANDATORY_NEGATIVE_PROMPT in prompt_text
        assert expected_hex in prompt_text

    # Mocked Gemini client receives distinct concept style direction
    fake_models = _FakeModelsAPI(
        text_reply="Bright airy modern scene with clean negative space."
    )
    fake_client = _FakeGenAIClient(fake_models)

    res_editorial = build_poster_prompt(
        "editorial_card_post",
        "split_left",
        "navy",
        "Sakin okuma ve rehberlik köşesi",
        client=fake_client,
    )
    res_brand = build_poster_prompt(
        "brand_overlay_post",
        "top_hero",
        "light",
        "Modern eğitim kampüsü dış cephesi",
        client=fake_client,
    )

    assert len(fake_models.calls) == 2
    editorial_instruction = fake_models.calls[0]["contents"]
    brand_instruction = fake_models.calls[1]["contents"]
    assert "Concept code: editorial_card_post" in editorial_instruction
    assert "Editorial guidance, motivation" in editorial_instruction
    assert "Concept code: brand_overlay_post" in brand_instruction
    assert "Corporate education academy announcement" in brand_instruction
    assert MANDATORY_NEGATIVE_PROMPT in res_editorial
    assert "#0E1F54" in res_editorial
    assert MANDATORY_NEGATIVE_PROMPT in res_brand
    assert "#F7F8FA" in res_brand


@pytest.mark.parametrize(
    "concept_code,extra_form_data",
    [
        (
            "editorial_card_post",
            {
                "shared__card_mode": "motivation",
                "shared__background_tone": "dark",
            },
        ),
        (
            "brand_overlay_post",
            {
                "shared__background_tone": "dark",
                "shared__show_phones": "true",
                "shared__show_url": "true",
                "shared__logo_position": "bottom_center",
            },
        ),
    ],
)
def test_save_draft_to_pool_presets_and_batch_auto_assignment(
    tmp_path: Path,
    concept_code: str,
    extra_form_data: dict[str, str],
) -> None:
    from app import config as app_config
    from app.db.database import get_connection
    from app.services.template_registry import approve_and_activate_template

    drafts_dir = tmp_path / "ai_drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    backgrounds_dir = tmp_path / "backgrounds"

    presets_to_test = [
        ("top_hero", "navy", "top_hero", "navy", "light"),
        ("split_left", "yellow", "split_left", "yellow", "dark"),
        ("center_stage", "light", "center_stage", "light", "dark"),
        ("bottom_band", "navy", "bottom_band", "navy", "light"),
    ]

    for idx, (layout, theme, exp_design, exp_theme, exp_logo_tone) in enumerate(
        presets_to_test, start=1
    ):
        draft_id = f"draft_{concept_code}_{idx}"
        (drafts_dir / f"{draft_id}.png").write_bytes(_make_png_bytes())
        saved = save_draft_to_pool(
            draft_id,
            concept_code=concept_code,
            layout=layout,
            theme=theme,
            label=f"varyant_{idx}",
            drafts_dir=drafts_dir,
            backgrounds_dir=backgrounds_dir,
        )
        assert saved["ok"] is True
        assert saved["preset"] == {
            "designVariant": exp_design,
            "themeVariant": exp_theme,
            "logoTone": exp_logo_tone,
        }
        assert parse_background_preset(saved["filename"]) == saved["preset"]

    db_path = tmp_path / f"batch_{concept_code}.db"
    app = create_app(
        db_path=db_path,
        base_dir=tmp_path,
        backgrounds_dir=backgrounds_dir,
        exports_dir=tmp_path / "exports",
        campaign_assets_dir=tmp_path / "campaign_assets",
        logos_dir=tmp_path / "logos",
        templates_dir=app_config.TEMPLATES_DIR,
        start_worker=False,
    )

    with TestClient(app) as client:
        conn = get_connection(db_path)
        try:
            approve_and_activate_template(conn, concept_code)
            now_iso = datetime.now(timezone.utc).isoformat()
            for slug, name in [
                ("sube-a", "Şube A"),
                ("sube-b", "Şube B"),
                ("sube-c", "Şube C"),
                ("sube-d", "Şube D"),
            ]:
                logo_file = tmp_path / "logos" / f"{slug}.png"
                logo_file.parent.mkdir(parents=True, exist_ok=True)
                logo_file.write_bytes(_make_png_bytes())
                conn.execute(
                    """
                    INSERT INTO branch_accounts (
                        slug, display_name, handle, phone, phone_primary, city, district,
                        address, application_url, logo_path, primary_color, secondary_color,
                        is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        slug,
                        name,
                        slug.replace("-", "_"),
                        "0212 000 00 00",
                        "0212 000 00 00",
                        "İstanbul",
                        "Kadıköy",
                        "Adres",
                        "https://example.com",
                        str(logo_file),
                        "#0B1F3A",
                        "#F5B800",
                        now_iso,
                        now_iso,
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        resp = client.post(
            "/batches",
            data={
                "concept_code": concept_code,
                "target_date": "2026-12-20",
                "branch_ids": ["1", "2", "3", "4"],
                **extra_form_data,
            },
            follow_redirects=False,
        )
        assert resp.status_code == 303

        conn = get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT id, background_image_path, layout_overrides_json "
                "FROM content_jobs ORDER BY id ASC"
            ).fetchall()
        finally:
            conn.close()

        assert len(rows) == 4
        filenames = [Path(r["background_image_path"]).name for r in rows]
        assert len(set(filenames)) == 4

        variants = [
            json.loads(r["layout_overrides_json"])["designVariant"] for r in rows
        ]
        for idx in range(1, len(variants)):
            assert variants[idx] != variants[idx - 1]

        for r, expected_name in zip(rows, filenames):
            expected_preset = parse_background_preset(expected_name)
            assert expected_preset is not None
            overrides = json.loads(r["layout_overrides_json"])
            assert overrides["designVariant"] == expected_preset["designVariant"]
            assert overrides["themeVariant"] == expected_preset["themeVariant"]
            assert overrides["logoTone"] == expected_preset["logoTone"]
            assert overrides["overlayMode"] == "clean"


def test_gemini_variation_1shot_repair_and_batch_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db.database import get_connection, init_db
    from app.db.models import JobStatus
    from app.services.template_registry import ConceptManifest, TextFieldSpec, CaptionRules, sync_templates
    from app.services.variation_agent import (
        VariationProviderError,
        VariationService,
    )
    from tests.conftest import insert_batch, insert_branch, insert_job

    class _SequencedModelsAPI:
        def __init__(self, replies: list[str]) -> None:
            self._replies = list(replies)
            self.calls: list[dict[str, Any]] = []

        def generate_content(self, *, model: str, contents: Any, config: Any = None) -> Any:
            self.calls.append({"model": model, "contents": contents, "config": config})
            reply = self._replies.pop(0)
            return SimpleNamespace(text=reply)

    db_path = tmp_path / "gemini_repair.db"
    conn = get_connection(db_path)
    init_db(conn)
    try:
        sync_templates(conn, Path("templates"))
        b1_id = insert_branch(conn, slug="kadikoy-test", handle="kadikoy_test", display_name="Kadıköy Test", city="İstanbul", district="Kadıköy")
        b2_id = insert_branch(conn, slug="bornova-test", handle="bornova_test", display_name="Bornova Test", city="İzmir", district="Bornova")
        batch_id = insert_batch(
            conn,
            concept_code="brand_overlay_post",
            concept_version="1.0.0",
            target_date="2026-12-28",
        )
        j1_id = insert_job(conn, batch_id=batch_id, branch_id=b1_id)
        j2_id = insert_job(conn, batch_id=batch_id, branch_id=b2_id)

        bad_first = json.dumps(
            {
                "text_fields": {
                    "headline": "KADIKÖY'DE YENİ DÖNEM!",
                    "subheadline": "Planlı çalışma ve birebir rehberlikle hedeflerine ulaş.",
                    "caption_hook": "Kadıköy şubemizde yerini al.",
                },
                "caption_body": "Tek cümlelik eksik açıklama.",
                "hashtags": ["#yks2026"],
                "stock_query_en": "students studying classroom",
            },
            ensure_ascii=False,
        )
        repaired_first = json.dumps(
            {
                "text_fields": {
                    "headline": "KADIKÖY'DE HEDEFİNE ODAKLAN!",
                    "subheadline": "Planlı çalışma ve birebir rehberlikle sınav sürecinde güçlü adım at.",
                    "caption_hook": "Kadıköy şubemizde yeni dönem kayıtları başladı.",
                },
                "caption_body": (
                    "Kadıköy şubemizde birebir rehberlik ve deneme analizleriyle yeni dönem başladı. "
                    "Avantajlı kontenjanlar için şubemizden hemen bilgi alın."
                ),
                "hashtags": ["#kadikoy", "#yks2026"],
                "stock_query_en": "students studying classroom",
            },
            ensure_ascii=False,
        )
        always_broken = json.dumps(
            {
                "text_fields": {
                    "headline": "hava suyunu hedef alan program",
                    "subheadline": "Birebir rehberlik ve planlı çalışma fırsatı.",
                    "caption_hook": "Bornova şubemizde yeni dönem.",
                },
                "caption_body": "Hava suyunu hedef alan cümle. İkinci cümle.",
                "hashtags": ["#bornova"],
            },
            ensure_ascii=False,
        )
        seq_models = _SequencedModelsAPI([bad_first, repaired_first, always_broken, always_broken])
        provider = GeminiVariationProvider(
            settings=Settings(_env_file=None, llm_provider="gemini", gemini_api_key="dummy-key"),
            client=_FakeGenAIClient(seq_models),
        )
        res = VariationService(provider, max_schema_retries=0).generate_for_batch(conn, batch_id)
        assert res.ready_count == 1
        assert res.error_count == 1
        assert res.results[0].job.id == j1_id
        assert res.results[0].job.status == JobStatus.METIN_HAZIR
        assert res.results[1].job.id == j2_id
        assert res.results[1].job.status == JobStatus.HATA
        assert len(seq_models.calls) == 4
        assert "Tek cümle" not in res.results[0].job.caption
    finally:
        conn.close()

    # Eksik GEMINI_API_KEY ile sessiz mock fallback yapılmamalı, VariationProviderError fırlatılmalı
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("STUDIO_GEMINI_API_KEY", raising=False)
    missing_key_provider = create_variation_provider(
        Settings(_env_file=None, llm_provider="gemini", gemini_api_key="", llm_api_key="")
    )
    assert isinstance(missing_key_provider, GeminiVariationProvider)
    branch_stub = BranchAccount(
        id=1,
        slug="test-sube",
        handle="test_sube",
        display_name="Test Şube",
        city="Ankara",
        district="Çankaya",
        phone="0312 000 00 00",
        primary_color="#0E1F54",
        secondary_color="#FFD100",
        font_family="Inter",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    manifest_stub = ConceptManifest(
        code="brand_overlay_post",
        name="Kurumsal Duyuru",
        version="1.0.0",
        media_type="post_image",
        width=1080,
        height=1350,
        fps=30,
        duration_frames=1,
        renderer_composition_id="BrandOverlayPost",
        text_fields=[TextFieldSpec(name="headline", label="Ana Başlık", required=True, max_chars=50)],
        caption_rules=CaptionRules(required=True, max_hashtags=5),
    )
    with pytest.raises(VariationProviderError):
        missing_key_provider.generate(branch=branch_stub, manifest=manifest_stub, shared_params={})


def test_api_v1_ai_status_exposes_llm_provider_and_default_ui(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "studio.db",
        exports_dir=tmp_path / "exports",
        ai_drafts_dir=tmp_path / "ai_drafts",
        llm_provider="gemini",
        default_ui="studio",
        gemini_api_key="super-secret-api-key",
        gemini_text_model="gemini-2.5-flash",
    )
    app = create_app(
        db_path=tmp_path / "studio.db",
        exports_dir=tmp_path / "exports",
        backgrounds_dir=tmp_path / "backgrounds",
        logos_dir=tmp_path / "logos",
        campaign_assets_dir=tmp_path / "campaign_assets",
        settings=settings,
        start_worker=False,
    )
    with TestClient(app) as client:
        resp = client.get("/api/v1/ai/status")
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["llm_provider"] == "gemini"
        assert payload["default_ui"] == "studio"
        assert payload["configured"] is True
        assert "super-secret-api-key" not in json.dumps(payload)
