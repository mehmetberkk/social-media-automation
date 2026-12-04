"""Parti 2: Şube yönetimi, şema göçü ve 4 pilot eklenti konsept şablonu testleri."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from app.config import TEMPLATES_DIR
from app.db.database import get_connection, init_db
from app.db.models import OUTPUT_PROFILES, JobStatus, MediaType, get_output_profile
from app.services.branch_service import (
    BranchConflictError,
    BranchCreateInput,
    BranchNotFoundError,
    BranchSlugLockedError,
    BranchUpdateInput,
    BranchValidationError,
    activate_branch,
    create_branch,
    deactivate_branch,
    delete_branch,
    get_branch,
    get_branch_by_slug,
    list_batch_eligible_branches,
    list_branches,
    update_branch,
    validate_branch_for_generation,
    validate_branch_profile,
    validate_branches_for_batch,
)
from app.services.template_registry import (
    TemplateActivationError,
    TemplateManifestError,
    get_template,
    get_template_manifest,
    list_active_templates,
    list_templates,
    parse_template_manifest,
    set_template_active,
    set_template_overflow_validated,
    sync_templates,
    validate_template_layout_constraints,
)
from tests.conftest import insert_batch, insert_concept, insert_job


def _create_logo_file(root: Path, relative: str = "logolar/şube logosu.png") -> Path:
    logo_file = root / relative
    logo_file.parent.mkdir(parents=True, exist_ok=True)
    logo_file.write_bytes(b"PNG-MOCK-DATA")
    return logo_file


def _valid_manifest_dict(
    code: str = "deneme_post",
    *,
    name: str = "Deneme Postu",
    version: str = "1.0.0",
    media_type: str = "post_image",
    renderer_composition_id: str = "DenemePost",
    width: int = 1080,
    height: int = 1350,
    fps: int = 30,
    duration_frames: int = 1,
    shared_fields: list[dict] | None = None,
    text_fields: list[dict] | None = None,
    branch_bindings: list[str] | None = None,
    overflow_validated: bool = False,
    is_active: bool = False,
) -> dict:
    return {
        "code": code,
        "name": name,
        "version": version,
        "description": "Test eklenti şablonu",
        "media_type": media_type,
        "renderer_composition_id": renderer_composition_id,
        "width": width,
        "height": height,
        "fps": fps,
        "duration_frames": duration_frames,
        "shared_fields": shared_fields
        if shared_fields is not None
        else [
            {
                "name": "campaign_title",
                "label": "Kampanya Başlığı",
                "type": "text",
                "required": True,
                "max_chars": 40,
            }
        ],
        "text_fields": text_fields
        if text_fields is not None
        else [
            {
                "name": "headline",
                "label": "Başlık",
                "type": "text",
                "required": True,
                "max_chars": 48,
                "max_lines": 2,
            }
        ],
        "branch_bindings": branch_bindings
        if branch_bindings is not None
        else ["logo_path", "display_name", "primary_color"],
        "caption_rules": {
            "include_contact_block": False,
            "include_address": False,
            "include_brand_tagline": False,
            "max_hashtags": 5,
        },
        "reference_screenshots": [],
        "overflow_validated": overflow_validated,
        "is_active": is_active,
    }


def test_output_profiles_support_post_image_and_story_aliases() -> None:
    assert (OUTPUT_PROFILES["post_image"].width, OUTPUT_PROFILES["post_image"].height, OUTPUT_PROFILES["post_image"].extension) == (1080, 1350, "jpg")
    assert (OUTPUT_PROFILES["story_image"].width, OUTPUT_PROFILES["story_image"].height, OUTPUT_PROFILES["story_image"].extension) == (1080, 1920, "jpg")
    assert (OUTPUT_PROFILES["story_video"].width, OUTPUT_PROFILES["story_video"].height, OUTPUT_PROFILES["story_video"].extension) == (1080, 1920, "mp4")
    assert (OUTPUT_PROFILES["reels"].width, OUTPUT_PROFILES["reels"].height, OUTPUT_PROFILES["reels"].extension) == (1080, 1920, "mp4")
    assert get_output_profile("post_image") == OUTPUT_PROFILES[MediaType.POST]


def test_create_branch_with_new_brand_fields_and_slug_generation(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    logo_file = _create_logo_file(tmp_path / "varlık klasörü", "logo_light.png")
    dark_logo = _create_logo_file(tmp_path / "varlık klasörü", "logo_dark.png")

    created = create_branch(
        db_conn,
        BranchCreateInput(
            ig_handle=" @Kadikoy_Dershane ",
            display_name="Kadıköy Şube",
            city="İstanbul",
            district="Kadıköy",
            phone_primary="0216 111 22 33",
            phone_secondary="0216 444 55 66",
            address="Caferağa Mah. Moda Cad. No:10 Kadıköy/İstanbul",
            application_url="https://basvuru.ornek.edu.tr/kadikoy",
            brand_tagline="47 yıllık tecrübesiyle Türkiye'nin eğitim markası",
            logo_path=str(logo_file),
            logo_dark_path=str(dark_logo),
            primary_color="#112233",
            secondary_color="#AABBCC",
            default_hashtags=[" yks ", "#kadikoy", "#YKS", ""],
        ),
    )

    assert created.slug == "kadikoy-sube"
    assert created.handle == "kadikoy_dershane"
    assert created.ig_handle == "kadikoy_dershane"
    assert created.phone_primary == "0216 111 22 33"
    assert created.phone == "0216 111 22 33"
    assert created.phone_secondary == "0216 444 55 66"
    assert created.address == "Caferağa Mah. Moda Cad. No:10 Kadıköy/İstanbul"
    assert created.application_url == "https://basvuru.ornek.edu.tr/kadikoy"
    assert created.brand_tagline == "47 yıllık tecrübesiyle Türkiye'nin eğitim markası"
    assert created.logo_dark_path == str(dark_logo)
    assert created.default_hashtags == ["#yks", "#kadikoy"]
    assert created.is_active is True

    fetched = get_branch_by_slug(db_conn, "kadikoy-sube")
    assert fetched.id == created.id
    assert fetched.brand_tagline == created.brand_tagline


def test_legacy_branch_accounts_migration_adds_columns_without_data_loss(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "eski veritabanı" / "studio.db"
    conn = get_connection(db_file)
    try:
        conn.executescript(
            """
            CREATE TABLE branch_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                handle TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                city TEXT NOT NULL,
                district TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                logo_path TEXT,
                primary_color TEXT NOT NULL,
                secondary_color TEXT NOT NULL,
                font_family TEXT,
                tone_notes TEXT NOT NULL DEFAULT '',
                default_hashtags TEXT NOT NULL DEFAULT '[]',
                is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            INSERT INTO branch_accounts (
                slug, handle, display_name, city, district, phone, logo_path,
                primary_color, secondary_color, font_family, tone_notes,
                default_hashtags, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "eski-sube",
                "eski_sube",
                "Eski Şube",
                "Ankara",
                "Çankaya",
                "0312 000 00 00",
                None,
                "#112233",
                "#445566",
                "Inter",
                "Not",
                "[]",
                1,
                "2026-12-01T10:00:00+00:00",
                "2026-12-01T10:00:00+00:00",
            ),
        )
        conn.commit()

        init_db(conn)
        init_db(conn)

        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(branch_accounts)").fetchall()
        }
        assert {
            "logo_dark_path",
            "phone_primary",
            "phone_secondary",
            "address",
            "application_url",
            "brand_tagline",
        }.issubset(columns)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1

        loaded = get_branch_by_slug(conn, "eski-sube")
        assert loaded.display_name == "Eski Şube"
        assert loaded.logo_dark_path is None
        assert loaded.phone_primary == ""
        assert loaded.phone_secondary == ""
        assert loaded.address == ""
        assert loaded.application_url == ""
        assert loaded.brand_tagline == ""

        updated = update_branch(
            conn,
            loaded.id,
            BranchUpdateInput(
                phone_primary="0312 123 45 67",
                brand_tagline="Yeni slogan",
            ),
        )
        assert updated.phone_primary == "0312 123 45 67"
        assert updated.brand_tagline == "Yeni slogan"
    finally:
        conn.close()


def test_create_branch_rejects_duplicate_slug_and_handle(
    db_conn: sqlite3.Connection,
) -> None:
    create_branch(
        db_conn,
        BranchCreateInput(
            handle="@Kadikoy_Resmi",
            display_name="Kadıköy Şube",
            city="İstanbul",
            district="Kadıköy",
            primary_color="#112233",
            secondary_color="#445566",
        ),
    )

    with pytest.raises(BranchConflictError, match="slug"):
        create_branch(
            db_conn,
            BranchCreateInput(
                slug="kadikoy-sube",
                handle="@Farkli_Hesap",
                display_name="Kadıköy İkinci",
                city="İstanbul",
                district="Kadıköy",
                primary_color="#112233",
                secondary_color="#445566",
            ),
        )

    with pytest.raises(BranchConflictError, match="kullanıcı adı"):
        create_branch(
            db_conn,
            BranchCreateInput(
                slug="uskudar-sube",
                handle="kadikoy_resmi",
                display_name="Üsküdar Şube",
                city="İstanbul",
                district="Üsküdar",
                primary_color="#112233",
                secondary_color="#445566",
            ),
        )


def test_update_branch_allows_slug_change_without_jobs_but_locks_with_jobs(
    db_conn: sqlite3.Connection,
) -> None:
    branch = create_branch(
        db_conn,
        BranchCreateInput(
            handle="@besiktas_sube",
            display_name="Beşiktaş Şube",
            city="İstanbul",
            district="Beşiktaş",
            primary_color="#101010",
            secondary_color="#FAFAFA",
        ),
    )

    renamed = update_branch(
        db_conn,
        branch.id,
        BranchUpdateInput(slug="besiktas-merkez", phone_primary="0212 999 88 77"),
    )
    assert renamed.slug == "besiktas-merkez"
    assert renamed.phone_primary == "0212 999 88 77"

    insert_concept(db_conn)
    batch_id = insert_batch(db_conn)
    insert_job(db_conn, batch_id=batch_id, branch_id=branch.id, status=JobStatus.TASLAK)

    with pytest.raises(BranchSlugLockedError):
        update_branch(db_conn, branch.id, BranchUpdateInput(slug="yeni-slug"))

    updated_notes = update_branch(
        db_conn,
        branch.id,
        BranchUpdateInput(tone_notes="Akademik ve net dil", logo_path=None),
    )
    assert updated_notes.slug == "besiktas-merkez"
    assert updated_notes.tone_notes == "Akademik ve net dil"


def test_deactivate_and_delete_branch_protection(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    logo_file = _create_logo_file(tmp_path)
    b_with_job = create_branch(
        db_conn,
        BranchCreateInput(
            handle="@ankara_sube",
            display_name="Ankara Şube",
            city="Ankara",
            district="Çankaya",
            logo_path=str(logo_file),
            primary_color="#112233",
            secondary_color="#445566",
        ),
    )
    b_without_job = create_branch(
        db_conn,
        BranchCreateInput(
            handle="@izmir_sube",
            display_name="İzmir Şube",
            city="İzmir",
            district="Bornova",
            logo_path=str(logo_file),
            primary_color="#112233",
            secondary_color="#445566",
        ),
    )

    insert_concept(db_conn)
    batch_id = insert_batch(db_conn)
    job_id = insert_job(db_conn, batch_id=batch_id, branch_id=b_with_job.id)

    deactivated = deactivate_branch(db_conn, b_with_job.id)
    assert deactivated.is_active is False
    assert [b.id for b in list_branches(db_conn, active_only=True)] == [b_without_job.id]
    assert [b.id for b in list_batch_eligible_branches(db_conn)] == [b_without_job.id]

    job_row = db_conn.execute(
        "SELECT id FROM content_jobs WHERE id = ?", (job_id,)
    ).fetchone()
    assert job_row is not None

    with pytest.raises(BranchConflictError):
        delete_branch(db_conn, b_with_job.id)

    reactivated = activate_branch(db_conn, b_with_job.id)
    assert reactivated.is_active is True

    delete_branch(db_conn, b_without_job.id)
    with pytest.raises(BranchNotFoundError):
        get_branch(db_conn, b_without_job.id)


def test_validate_branch_for_generation_checks_logo_and_manifest_bindings(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    overlay_manifest = get_template_manifest(db_conn, "brand_overlay_post")

    workspace = tmp_path / "şube varlıkları"
    rel_logo = Path("logolar") / "kadikoy.png"
    rel_dark_logo = Path("logolar") / "kadikoy_dark.png"
    _create_logo_file(workspace, str(rel_logo))
    _create_logo_file(workspace, str(rel_dark_logo))

    missing_logo_branch = create_branch(
        db_conn,
        BranchCreateInput(
            handle="@eksik_logo",
            display_name="Eksik Logolu Şube",
            city="İstanbul",
            district="Maltepe",
            logo_path=str(workspace / "yok.png"),
            primary_color="#112233",
            secondary_color="#445566",
        ),
    )
    r_missing = validate_branch_for_generation(
        missing_logo_branch,
        overlay_manifest,
        shared_params={"background_tone": "dark", "show_phones": True, "show_url": True},
        base_dir=workspace,
    )
    assert r_missing.is_valid is False
    assert any("Logo dosyası diskte bulunamadı" in err for err in r_missing.errors)
    assert any("phone_primary" in err for err in r_missing.errors)
    assert any("application_url" in err for err in r_missing.errors)

    # Açık zeminli postta koyu logo yoksa uyarı/fallback verir, tek telefonlu şubeyi kabul eder
    fallback_branch = create_branch(
        db_conn,
        BranchCreateInput(
            handle="@tek_telefon",
            display_name="Tek Telefonlu Şube",
            city="İstanbul",
            district="Kartal",
            phone_primary="0216 333 44 55",
            phone_secondary="",
            address="Kartal Merkez Mah.",
            application_url="https://ornek.edu.tr/kartal",
            brand_tagline="47 yıllık tecrübe",
            logo_path=str(rel_logo),
            logo_dark_path=None,
            primary_color="#112233",
            secondary_color="#445566",
        ),
    )
    r_light_fallback = validate_branch_for_generation(
        fallback_branch,
        overlay_manifest,
        shared_params={"background_tone": "light", "show_phones": True, "show_url": True},
        base_dir=workspace,
    )
    assert r_light_fallback.is_valid is True
    assert r_light_fallback.errors == []
    assert any("logo_dark_path" in warn and "fallback" in warn for warn in r_light_fallback.warnings)

    # Koyu logo da varsa uyarı üretmeden geçer
    complete_branch = update_branch(
        db_conn,
        fallback_branch.id,
        BranchUpdateInput(logo_dark_path=str(rel_dark_logo)),
    )
    r_complete = validate_branch_for_generation(
        complete_branch,
        overlay_manifest,
        shared_params={"background_tone": "light", "show_phones": True, "show_url": True},
        base_dir=workspace,
    )
    assert r_complete.is_valid is True
    assert r_complete.errors == []
    assert r_complete.warnings == []

    # Pasif şube üretim için geçersizdir
    passive = deactivate_branch(db_conn, complete_branch.id)
    r_passive = validate_branch_for_generation(passive, overlay_manifest, base_dir=workspace)
    assert r_passive.is_valid is False
    assert any("pasif" in err.lower() for err in r_passive.errors)


def test_validate_branches_for_batch_blocks_invalid_and_duplicate_selections(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    sync_templates(db_conn, TEMPLATES_DIR)
    editorial_manifest = get_template_manifest(db_conn, "editorial_card_post")

    logo_file = _create_logo_file(tmp_path)
    ready = create_branch(
        db_conn,
        BranchCreateInput(
            handle="@hazir_sube",
            display_name="Hazır Şube",
            city="İstanbul",
            district="Kadıköy",
            logo_path=str(logo_file),
            primary_color="#112233",
            secondary_color="#445566",
        ),
    )
    incomplete = create_branch(
        db_conn,
        BranchCreateInput(
            handle="@eksik_sube",
            display_name="Eksik Şube",
            city="İstanbul",
            district="Pendik",
            logo_path=None,
            primary_color="#112233",
            secondary_color="#445566",
        ),
    )

    assert validate_branch_profile(ready).is_ready_for_batch is True
    assert validate_branch_profile(incomplete).status_label == "Eksik Profil"

    with pytest.raises(BranchValidationError):
        validate_branches_for_batch(db_conn, [])

    with pytest.raises(BranchValidationError):
        validate_branches_for_batch(db_conn, [ready.id, ready.id])

    with pytest.raises(BranchValidationError) as exc_info:
        validate_branches_for_batch(
            db_conn,
            [ready.id, incomplete.id],
            manifest=editorial_manifest,
        )
    assert incomplete.id in exc_info.value.issues_by_branch
    assert ready.id not in exc_info.value.issues_by_branch

    selected = validate_branches_for_batch(
        db_conn,
        [ready.id],
        manifest=editorial_manifest,
    )
    assert [b.id for b in selected] == [ready.id]


def test_sync_four_pilot_manifests_from_templates_dir_is_idempotent(
    db_conn: sqlite3.Connection,
) -> None:
    first_sync = sync_templates(db_conn, TEMPLATES_DIR)
    assert first_sync.errors == []
    assert first_sync.deactivated_codes == []
    assert {record.code for record in first_sync.synced} == {
        "brand_overlay_post",
        "editorial_card_post",
        "exam_schedule_post",
        "branded_reel_video",
    }

    second_sync = sync_templates(db_conn, TEMPLATES_DIR)
    assert second_sync.errors == []
    assert len(list_templates(db_conn)) == 4

    overlay = get_template(db_conn, "brand_overlay_post")
    assert overlay.media_type == MediaType.POST
    assert (overlay.width, overlay.height, overlay.fps, overlay.duration_seconds) == (
        1080,
        1350,
        30,
        None,
    )
    overlay_m = parse_template_manifest(overlay)
    assert overlay_m.renderer_composition_id == "BrandOverlayPost"
    assert overlay_m.duration_frames == 1
    assert overlay_m.caption_rules.include_contact_block is True
    assert overlay_m.caption_rules.include_address is True
    assert overlay_m.caption_rules.include_brand_tagline is True
    assert overlay_m.caption_rules.max_hashtags == 6
    assert "phone_secondary" in overlay_m.branch_bindings

    editorial = get_template_manifest(db_conn, "editorial_card_post")
    assert editorial.renderer_composition_id == "EditorialCardPost"
    assert {f.name for f in editorial.text_fields} == {
        "headline",
        "subheadline",
        "body_or_quote",
        "quote_author",
        "pill_tags",
    }

    schedule = get_template_manifest(db_conn, "exam_schedule_post")
    assert schedule.renderer_composition_id == "ExamSchedulePost"
    assert [f.name for f in schedule.shared_fields] == [
        "background_asset_path",
        "sections_json",
    ]

    reel = get_template(db_conn, "branded_reel_video")
    assert reel.media_type == MediaType.REELS
    assert (reel.width, reel.height, reel.fps, reel.duration_seconds) == (
        1080,
        1920,
        30,
        18.0,
    )
    reel_m = parse_template_manifest(reel)
    assert reel_m.renderer_composition_id == "BrandedReelVideo"
    assert reel_m.duration_frames == 540
    assert reel.is_active is False
    assert reel.overflow_validated is False


def test_sync_templates_rejects_invalid_manifests_and_supports_strict_mode(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    plugins_dir = tmp_path / "şablon eklentileri"
    plugins_dir.mkdir()

    # 1. Geçerli eklenti
    valid_dir = plugins_dir / "yeni_post"
    valid_dir.mkdir()
    (valid_dir / "template.json").write_text(
        json.dumps(_valid_manifest_dict("yeni_post"), ensure_ascii=False),
        encoding="utf-8",
    )

    # 2. Bozuk JSON
    bad_json_dir = plugins_dir / "bozuk_json"
    bad_json_dir.mkdir()
    (bad_json_dir / "template.json").write_text("{bad json", encoding="utf-8")

    # 3. Uyumsuz çözünürlük (post_image için 1080x1350 olmalı)
    bad_profile_dir = plugins_dir / "hatali_profil"
    bad_profile_dir.mkdir()
    (bad_profile_dir / "template.json").write_text(
        json.dumps(
            _valid_manifest_dict("hatali_profil", media_type="post_image", width=1080, height=1920),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 4. text_fields içinde yasaklı sabit marka alanı
    forbidden_field_dir = plugins_dir / "marka_ihlali"
    forbidden_field_dir.mkdir()
    (forbidden_field_dir / "template.json").write_text(
        json.dumps(
            _valid_manifest_dict(
                "marka_ihlali",
                text_fields=[
                    {
                        "name": "phone_primary",
                        "label": "Telefon",
                        "type": "text",
                        "required": True,
                        "max_chars": 20,
                    }
                ],
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 5. Bilinmeyen branch_bindings alanı
    bad_binding_dir = plugins_dir / "hatali_baglam"
    bad_binding_dir.mkdir()
    (bad_binding_dir / "template.json").write_text(
        json.dumps(
            _valid_manifest_dict(
                "hatali_baglam",
                branch_bindings=["logo_path", "bilinmeyen_alan"],
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 6. Seçeneksiz select shared_field + klasör uyuşmazlığı
    bad_select_dir = plugins_dir / "hatali_select"
    bad_select_dir.mkdir()
    (bad_select_dir / "template.json").write_text(
        json.dumps(
            _valid_manifest_dict(
                "hatali_select",
                shared_fields=[
                    {
                        "name": "background_tone",
                        "label": "Ton",
                        "type": "select",
                        "options": [],
                        "required": True,
                    }
                ],
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    with pytest.raises(TemplateManifestError):
        sync_templates(db_conn, plugins_dir, strict=True)

    result = sync_templates(db_conn, plugins_dir)
    assert [t.code for t in result.synced] == ["yeni_post"]
    assert len(result.errors) == 5
    assert [t.code for t in list_templates(db_conn)] == ["yeni_post"]


def test_template_activation_gate_version_bump_and_missing_folder_deactivation(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    plugins_dir = tmp_path / "templates"
    tpl_dir = plugins_dir / "kampanya_post"
    tpl_dir.mkdir(parents=True)
    manifest_file = tpl_dir / "template.json"
    manifest_file.write_text(
        json.dumps(_valid_manifest_dict("kampanya_post", version="1.0.0"), ensure_ascii=False),
        encoding="utf-8",
    )

    sync_templates(db_conn, plugins_dir)

    with pytest.raises(TemplateActivationError):
        set_template_active(db_conn, "kampanya_post", True)

    validated = set_template_overflow_validated(db_conn, "kampanya_post", True)
    assert validated.overflow_validated is True

    activated = set_template_active(db_conn, "kampanya_post", True)
    assert activated.is_active is True
    assert [t.code for t in list_active_templates(db_conn)] == ["kampanya_post"]

    # Aynı sürüm yeniden senkronlanınca doğrulama ve aktiflik korunur
    sync_templates(db_conn, plugins_dir)
    kept = get_template(db_conn, "kampanya_post")
    assert kept.is_active is True
    assert kept.overflow_validated is True

    # Sürüm 1.1.0'a çıkınca doğrulama ve aktiflik sıfırlanır
    manifest_file.write_text(
        json.dumps(_valid_manifest_dict("kampanya_post", version="1.1.0"), ensure_ascii=False),
        encoding="utf-8",
    )
    sync_templates(db_conn, plugins_dir)
    bumped = get_template(db_conn, "kampanya_post")
    assert bumped.version == "1.1.0"
    assert bumped.overflow_validated is False
    assert bumped.is_active is False

    # Yeniden doğrula ve aktifleştir, sonra klasörü sil: DB kaydı silinmeden pasife çekilir
    set_template_overflow_validated(db_conn, "kampanya_post", True)
    set_template_active(db_conn, "kampanya_post", True)
    shutil.rmtree(tpl_dir)

    after_delete = sync_templates(db_conn, plugins_dir)
    assert after_delete.deactivated_codes == ["kampanya_post"]
    still_in_db = get_template(db_conn, "kampanya_post")
    assert still_in_db.is_active is False
    assert list_active_templates(db_conn) == []


def test_template_layout_gate_blocks_overflow_and_safezone_violations(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    plugins_dir = tmp_path / "layout_gate_templates"
    bad_zone_dir = plugins_dir / "unsafe_reel"
    bad_zone_dir.mkdir(parents=True)
    unsafe_manifest = _valid_manifest_dict(
        "unsafe_reel",
        media_type="reels",
        width=1080,
        height=1920,
        duration_frames=450,
        overflow_validated=True,
        is_active=True,
        text_fields=[
            {
                "name": "headline",
                "label": "Aşırı Uzun Başlık",
                "type": "text",
                "required": True,
                "max_chars": 350,
                "max_lines": 2,
            }
        ],
    )
    unsafe_manifest["safe_zone"] = {"top": 100, "bottom": 120, "left": 20, "right": 20}
    (bad_zone_dir / "template.json").write_text(
        json.dumps(unsafe_manifest, ensure_ascii=False),
        encoding="utf-8",
    )

    sync_res = sync_templates(db_conn, plugins_dir)
    assert len(sync_res.errors) == 1
    assert "SafeZone" in sync_res.errors[0].error
    stored = get_template(db_conn, "unsafe_reel")
    assert stored.is_active is False
    assert stored.overflow_validated is False

    # Zorla overflow_validated=1 yapılsa bile aktivasyon kapısı engellemeli
    set_template_overflow_validated(db_conn, "unsafe_reel", True)
    with pytest.raises(TemplateActivationError, match="SafeZone"):
        set_template_active(db_conn, "unsafe_reel", True)

    after_fail = get_template(db_conn, "unsafe_reel")
    assert after_fail.is_active is False

    # Pilot şablonlar taşma ve SafeZone ön doğrulamasından geçmelidir
    sync_templates(db_conn, TEMPLATES_DIR)
    for code in (
        "brand_overlay_post",
        "editorial_card_post",
        "exam_schedule_post",
        "branded_reel_video",
    ):
        manifest = get_template_manifest(db_conn, code)
        check = validate_template_layout_constraints(manifest)
        assert check.is_valid is True, f"{code}: {check.errors}"
