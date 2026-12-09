"""Canlı Ollama entegrasyon, hata dayanıklılığı ve Remotion render doğrulama betiği.

Bu betik varsayılan çevrimdışı pytest paketinden bağımsızdır ve asıl studio.db'ye
dokunmadan geçici bir SQLite veritabanı (data/_live_ollama_test.db) üzerinde çalışır.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import sqlite3
import struct
import sys
import time
import zlib
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import httpx

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.config import DATA_DIR, EXPORTS_DIR, LOGOS_DIR  # noqa: E402
import app.db.database as db_module  # noqa: E402
from app.db.models import ContentJob, JobStatus  # noqa: E402
from app.services.branch_service import BranchCreateInput, create_branch  # noqa: E402
from app.services.render_worker import (  # noqa: E402
    RemotionRenderer,
    RenderWorker,
    validate_jpeg_output,
)
from app.services.template_registry import (  # noqa: E402
    FORBIDDEN_TEXT_FIELD_NAMES,
    approve_and_activate_template,
    get_template_manifest,
    sync_templates,
)
from app.services.variation_agent import (  # noqa: E402
    OllamaVariationProvider,
    VariationOutput,
    VariationProviderError,
    VariationService,
    normalize_for_dedup,
    validate_variation_output,
)

def _resolve_ollama_model() -> str:
    """Model seçimini CLI -> STUDIO_LLM_MODEL -> OLLAMA_MODEL -> varsayılan sırasıyla belirler."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--model", dest="model_flag", default=None)
    parser.add_argument("model_pos", nargs="?", default=None)
    args, _ = parser.parse_known_args(sys.argv[1:])

    cli_model = args.model_flag or args.model_pos
    if cli_model and cli_model.strip():
        return cli_model.strip()

    for env_key in ("STUDIO_LLM_MODEL", "OLLAMA_MODEL"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            return env_val

    return "qwen2.5:3b"


OLLAMA_BASE_URL = "http://localhost:11434"
OLLAMA_MODEL = _resolve_ollama_model()
OLLAMA_TIMEOUT_SEC = 120.0
TEST_DB_PATH = DATA_DIR / "_live_ollama_test.db"
TEST_LOGO_A = LOGOS_DIR / "_live_test_kadikoy.png"
TEST_LOGO_B = LOGOS_DIR / "_live_test_kizilay.png"
PILOT_CONCEPT_CODE = "editorial_card_post"

TR_SPECIAL_CHARS = set("ğĞşŞıİöÖüÜçÇ")
MOJIBAKE_SEQUENCES = ("Ã¼", "Ã¶", "Ã§", "Ä±", "Ä°", "ÅŸ", "ÄŸ", "Ãœ", "Ã–", "Ã‡", "Åž", "Äž", "\ufffd")


def _init_isolated_db(db_path: Path) -> sqlite3.Connection:
    """Geçici test veritabanını temiz bir şekilde başlatır."""
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    init_fn = getattr(db_module, "init_db", None)
    if init_fn is not None:
        sig = inspect.signature(init_fn)
        params = list(sig.parameters.values())
        if not params:
            init_fn()
        elif "db_path" in sig.parameters:
            init_fn(db_path=db_path)
        elif params[0].name in ("conn", "connection"):
            conn = db_module.get_connection(db_path)
            init_fn(conn)
            return conn
        else:
            init_fn(db_path)

    return db_module.get_connection(db_path)


def _create_temp_logo(path: Path, rgb: tuple[int, int, int]) -> str:
    """Geçici 256x256 PNG logo dosyası oluşturur ve BASE_DIR'e göreli yolunu döndürür."""
    path.parent.mkdir(parents=True, exist_ok=True)
    width, height = 256, 256

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    row = b"\x00" + bytes((*rgb, 255)) * width
    idat = zlib.compress(row * height)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    path.write_bytes(png_bytes)
    return path.relative_to(BASE_DIR).as_posix()


def _build_shared_params(manifest: Any) -> dict[str, Any]:
    """Manifestin shared_fields tanımlarından geçerli ortak parametreler üretir."""
    params: dict[str, Any] = {}
    for field in manifest.shared_fields:
        if field.default is not None:
            params[field.name] = field.default
        elif field.type == "select" and field.options:
            params[field.name] = "dark" if "dark" in field.options else field.options[0]
        elif field.type == "bool":
            params[field.name] = True
        elif field.type == "integer":
            params[field.name] = 1
        elif field.type == "date":
            params[field.name] = date.today().isoformat()
        elif field.type in ("text", "textarea"):
            if field.name == "card_mode":
                params[field.name] = "Eğitim Duyurusu"
            elif field.name == "exam_name":
                params[field.name] = "YKS 2026 Hazırlık"
            else:
                params[field.name] = "Yeni Dönem Kayıt ve Başarı Programı"
    if "background_tone" not in params:
        params["background_tone"] = "dark"
    return params


def _insert_row_by_schema(
    conn: sqlite3.Connection,
    table: str,
    values: dict[str, Any],
) -> int:
    """Tablo şemasını inceleyerek yalnızca mevcut sütunlarla INSERT yapar."""
    cols_info = conn.execute(f"PRAGMA table_info({table})").fetchall()
    col_names = [row["name"] for row in cols_info]
    filtered = {k: v for k, v in values.items() if k in col_names}
    placeholders = ", ".join("?" for _ in filtered)
    columns_sql = ", ".join(filtered.keys())
    with conn:
        cur = conn.execute(
            f"INSERT INTO {table} ({columns_sql}) VALUES ({placeholders})",
            tuple(filtered.values()),
        )
    return int(cur.lastrowid)


def _create_batch_and_jobs(
    conn: sqlite3.Connection,
    *,
    concept_code: str,
    concept_version: str,
    shared_params: dict[str, Any],
    branch_ids: list[int],
) -> tuple[int, list[int]]:
    """İzole DB'de CampaignBatch ve TASLAK ContentJob kayıtları oluşturur."""
    now_iso = datetime.now(timezone.utc).isoformat()
    today_iso = date.today().isoformat()
    shared_json = json.dumps(shared_params, ensure_ascii=False)

    batch_id = _insert_row_by_schema(
        conn,
        "campaign_batches",
        {
            "title": "Canlı Ollama Doğrulama Partisi",
            "name": "Canlı Ollama Doğrulama Partisi",
            "concept_code": concept_code,
            "concept_version": concept_version,
            "target_date": today_iso,
            "shared_params_json": shared_json,
            "shared_params": shared_json,
            "status": "TASLAK",
            "created_by": "live_verify",
            "created_at": now_iso,
            "updated_at": now_iso,
        },
    )

    job_ids: list[int] = []
    initial_history = json.dumps(
        [
            {
                "from_status": None,
                "to_status": JobStatus.TASLAK.value,
                "actor": "system",
                "note": "Canlı doğrulama işi oluşturuldu.",
                "at": now_iso,
                "timestamp": now_iso,
            }
        ],
        ensure_ascii=False,
    )
    for bid in branch_ids:
        job_id = _insert_row_by_schema(
            conn,
            "content_jobs",
            {
                "batch_id": batch_id,
                "branch_id": bid,
                "concept_code": concept_code,
                "status": JobStatus.TASLAK.value,
                "revision": 0,
                "text_fields": "{}",
                "caption": "",
                "hashtags": "[]",
                "generated_props_json": "{}",
                "status_history": initial_history,
                "created_at": now_iso,
                "updated_at": now_iso,
            },
        )
        job_ids.append(job_id)

    return batch_id, job_ids


def _has_mojibake(text: str) -> bool:
    return any(seq in text for seq in MOJIBAKE_SEQUENCES)


def _check_turkish_integrity(texts: list[str]) -> tuple[bool, str]:
    joined = " ".join(texts)
    if _has_mojibake(joined):
        return False, "Mojibake/karakter bozulması tespit edildi."
    found = sorted({ch for ch in joined if ch in TR_SPECIAL_CHARS})
    if not found:
        return False, "Türkçe özel karakterlerden (ğ, ş, ı, İ, ö, ü, ç) hiçbiri bulunamadı."
    return True, f"Bulunan Türkçe karakterler: {''.join(found)}"


def main() -> int:
    step_results: list[dict[str, str]] = []
    timings: dict[str, float] = {}
    raw_samples: list[dict[str, Any]] = []
    rendered_jpg_path: Path | None = None

    def record(step: str, status: str, duration: str, detail: str) -> None:
        step_results.append(
            {
                "step": step,
                "status": status,
                "duration": duration,
                "detail": detail,
            }
        )

    # ------------------------------------------------------------------
    # ADIM 1: Ön Sağlık Kontrolü
    # ------------------------------------------------------------------
    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{OLLAMA_BASE_URL}/api/tags")
            resp.raise_for_status()
            tags_payload = resp.json()
        models = [m.get("name", "") for m in tags_payload.get("models", []) if isinstance(m, dict)]
        if not any(name == OLLAMA_MODEL or name.startswith(f"{OLLAMA_MODEL}") for name in models):
            dur = time.monotonic() - t0
            msg = f"Ollama ayakta ancak '{OLLAMA_MODEL}' modeli yüklü değil. Yüklü modeller: {models}"
            record("1. Ön Sağlık Kontrolü", "FAIL", f"{dur:.2f}s", msg)
            _print_report(step_results, timings, raw_samples, rendered_jpg_path)
            return 1
        dur = time.monotonic() - t0
        timings["health_check_sec"] = dur
        record(
            "1. Ön Sağlık Kontrolü",
            "PASS",
            f"{dur:.2f}s",
            f"Ollama ayakta, '{OLLAMA_MODEL}' yüklü (timeout={OLLAMA_TIMEOUT_SEC:.0f}s).",
        )
    except Exception as exc:
        dur = time.monotonic() - t0
        msg = f"Ollama erişilemiyor ({OLLAMA_BASE_URL}/api/tags): {exc}"
        record("1. Ön Sağlık Kontrolü", "FAIL", f"{dur:.2f}s", msg)
        _print_report(step_results, timings, raw_samples, rendered_jpg_path)
        return 1

    conn: sqlite3.Connection | None = None
    branch_a = None
    branch_b = None
    manifest = None
    shared_params: dict[str, Any] = {}
    job_ids: list[int] = []

    try:
        # ------------------------------------------------------------------
        # ADIM 2: İki Şubeli Gerçek Ollama Varyasyon Testi
        # ------------------------------------------------------------------
        conn = _init_isolated_db(TEST_DB_PATH)
        logo_a_rel = _create_temp_logo(TEST_LOGO_A, (27, 54, 93))
        logo_b_rel = _create_temp_logo(TEST_LOGO_B, (139, 30, 63))

        branch_a = create_branch(
            conn,
            BranchCreateInput(
                handle="@kadikoy_test",
                display_name="Kadıköy Merkez Şube",
                city="İstanbul",
                district="Kadıköy",
                phone="0216 555 01 01",
                phone_primary="0216 555 01 01",
                primary_color="#1B365D",
                secondary_color="#F4B400",
                font_family="Inter",
                logo_path=logo_a_rel,
                tone_notes="Akademik, dinamik ve İstanbul Kadıköy odaklı",
                is_active=True,
            ),
        )
        branch_b = create_branch(
            conn,
            BranchCreateInput(
                handle="@kizilay_test",
                display_name="Kızılay VIP Şube",
                city="Ankara",
                district="Çankaya",
                phone="0312 555 02 02",
                phone_primary="0312 555 02 02",
                primary_color="#8B1E3F",
                secondary_color="#FFD166",
                font_family="Inter",
                logo_path=logo_b_rel,
                tone_notes="Disiplinli, VIP koçluk ve Ankara Çankaya odaklı",
                is_active=True,
            ),
        )

        sync_templates(conn)
        approve_and_activate_template(conn, PILOT_CONCEPT_CODE)
        manifest = get_template_manifest(conn, PILOT_CONCEPT_CODE)
        shared_params = _build_shared_params(manifest)

        batch_id, job_ids = _create_batch_and_jobs(
            conn,
            concept_code=PILOT_CONCEPT_CODE,
            concept_version=manifest.version,
            shared_params=shared_params,
            branch_ids=[branch_a.id, branch_b.id],
        )

        provider = OllamaVariationProvider(
            base_url=OLLAMA_BASE_URL,
            model=OLLAMA_MODEL,
            timeout_sec=OLLAMA_TIMEOUT_SEC,
        )
        service = VariationService(provider)

        t_var = time.monotonic()
        batch_result = service.generate_for_batch(conn, batch_id)
        var_dur = time.monotonic() - t_var
        timings["variation_batch_sec"] = var_dur

        checks_ok = True
        check_notes: list[str] = []

        # a) Her iki şube de METIN_HAZIR durumuna geçti mi?
        if len(batch_result.results) != 2 or batch_result.ready_count != 2:
            checks_ok = False
            check_notes.append(
                f"METIN_HAZIR sayısı beklenen 2 değil ({batch_result.ready_count}); "
                f"hatalar={[r.error for r in batch_result.results]}"
            )

        branches_by_id = {branch_a.id: branch_a, branch_b.id: branch_b}
        all_tr_texts: list[str] = []
        norm_headlines: list[str] = []
        norm_captions: list[str] = []

        for res in batch_result.results:
            job = res.job
            br = branches_by_id[res.branch_id]

            # b) Manifest JSON şeması ve max_chars doğrulaması
            try:
                validate_variation_output(
                    VariationOutput(
                        text_fields=job.text_fields,
                        caption_body=str(job.generated_props.get("caption_body") or job.caption),
                        hashtags=job.hashtags,
                    ),
                    manifest,
                )
            except Exception as exc:
                checks_ok = False
                check_notes.append(f"{br.slug} şema/max_chars hatası: {exc}")

            for fspec in manifest.text_fields:
                val = job.text_fields.get(fspec.name, "")
                if len(val) > fspec.max_chars:
                    checks_ok = False
                    check_notes.append(
                        f"{br.slug} '{fspec.name}' sınırı aştı: {len(val)}/{fspec.max_chars}"
                    )

            # c) Türkçe metin toplama
            all_tr_texts.extend(job.text_fields.values())
            all_tr_texts.append(job.caption)

            # d) Normalize edilmiş headline ve caption
            primary_name = (
                "headline"
                if any(f.name == "headline" for f in manifest.text_fields)
                else manifest.text_fields[0].name
            )
            norm_headlines.append(normalize_for_dedup(job.text_fields.get(primary_name, "")))
            norm_captions.append(
                normalize_for_dedup(str(job.generated_props.get("caption_body") or job.caption))
            )

            # e) Sabit marka alanları korunumu
            bp = job.generated_props.get("brand_props", {})
            expected_brand = {
                "display_name": br.display_name,
                "phone": br.phone,
                "phone_primary": br.phone_primary or br.phone,
                "primary_color": br.primary_color,
                "secondary_color": br.secondary_color,
                "font_family": br.font_family,
                "logo_path": br.logo_path,
            }
            for k, expected_val in expected_brand.items():
                if bp.get(k) != expected_val:
                    checks_ok = False
                    check_notes.append(
                        f"{br.slug} brand_props['{k}'] uyuşmazlığı: {bp.get(k)!r} != {expected_val!r}"
                    )

            leaked = set(job.text_fields.keys()) & FORBIDDEN_TEXT_FIELD_NAMES
            if leaked:
                checks_ok = False
                check_notes.append(f"{br.slug} text_fields içinde yasaklı marka alanları: {leaked}")

            raw_samples.append(
                {
                    "branch": br.display_name,
                    "slug": br.slug,
                    "status": job.status.value,
                    "attempts": res.attempts,
                    "text_fields": job.text_fields,
                    "caption_body": job.generated_props.get("caption_body", ""),
                    "hashtags": job.hashtags,
                }
            )

        # c) Türkçe karakter bütünlüğü
        tr_ok, tr_msg = _check_turkish_integrity(all_tr_texts)
        if not tr_ok:
            checks_ok = False
        check_notes.append(tr_msg)

        # d) %0 kopya kontrolü
        if len(norm_headlines) == 2 and norm_headlines[0] == norm_headlines[1]:
            checks_ok = False
            check_notes.append("İki şubenin normalize edilmiş headline değeri aynı!")
        if len(norm_captions) == 2 and norm_captions[0] == norm_captions[1]:
            checks_ok = False
            check_notes.append("İki şubenin normalize edilmiş caption değeri aynı!")
        if len(norm_headlines) == 2 and len(norm_captions) == 2:
            if norm_headlines[0] != norm_headlines[1] and norm_captions[0] != norm_captions[1]:
                check_notes.append("Headline & caption %0 kopya.")

        record(
            "2. İki Şubeli Gerçek Ollama Varyasyonu",
            "PASS" if checks_ok else "FAIL",
            f"{var_dur:.2f}s",
            " | ".join(check_notes),
        )

        # ------------------------------------------------------------------
        # ADIM 3: Hata ve Çevrimdışı Dayanıklılık Testi
        # ------------------------------------------------------------------
        t_err1 = time.monotonic()
        err1_ok = False
        err1_msg = ""
        try:
            closed_provider = OllamaVariationProvider(
                base_url="http://127.0.0.1:19999",
                model=OLLAMA_MODEL,
                timeout_sec=5.0,
            )
            closed_provider.generate(
                branch=branch_a,
                manifest=manifest,
                shared_params=shared_params,
            )
            err1_msg = "Kapalı port hata fırlatmadı!"
        except VariationProviderError as exc:
            err1_msg = str(exc)
            err1_ok = "bağlanılamadı" in err1_msg.lower()
        dur_err1 = time.monotonic() - t_err1
        record(
            "3a. Kapalı Port Dayanıklılık Testi",
            "PASS" if err1_ok else "FAIL",
            f"{dur_err1:.2f}s",
            err1_msg,
        )

        t_err2 = time.monotonic()
        err2_ok = False
        err2_msg = ""
        try:
            missing_model_provider = OllamaVariationProvider(
                base_url=OLLAMA_BASE_URL,
                model="olmayan-model:latest",
                timeout_sec=15.0,
            )
            missing_model_provider.generate(
                branch=branch_a,
                manifest=manifest,
                shared_params=shared_params,
            )
            err2_msg = "Olmayan model hata fırlatmadı!"
        except VariationProviderError as exc:
            err2_msg = str(exc)
            err2_ok = ("404" in err2_msg) and ("bulunamadı" in err2_msg.lower())
        dur_err2 = time.monotonic() - t_err2
        record(
            "3b. Olmayan Model (404) Testi",
            "PASS" if err2_ok else "FAIL",
            f"{dur_err2:.2f}s",
            err2_msg,
        )

        # ------------------------------------------------------------------
        # ADIM 4: Tek İş Gerçek Render Smoke Testi
        # ------------------------------------------------------------------
        t_ren = time.monotonic()
        try:
            job_a_id = job_ids[0]
            worker = RenderWorker(
                db_path=TEST_DB_PATH,
                renderer=RemotionRenderer(),
                exports_dir=EXPORTS_DIR,
            )
            queued_job = worker.enqueue_job(conn, job_a_id, by_operator=True)
            if queued_job.status != JobStatus.RENDER_KUYRUKTA:
                raise RuntimeError(f"Beklenen durum RENDER_KUYRUKTA, alınan: {queued_job.status}")

            rendered_job = worker.process_job(job_a_id)
            ren_dur = time.monotonic() - t_ren
            timings["remotion_render_sec"] = ren_dur

            if rendered_job.status != JobStatus.RENDER_EDILDI:
                raise RuntimeError(
                    f"Render sonrası durum RENDER_EDILDI değil ({rendered_job.status}): "
                    f"{rendered_job.error_message}"
                )
            if not rendered_job.output_media_path:
                raise RuntimeError("output_media_path boş döndü.")

            jpg_path = Path(rendered_job.output_media_path)
            rendered_jpg_path = jpg_path
            validate_jpeg_output(
                jpg_path,
                expected_width=manifest.width,
                expected_height=manifest.height,
            )

            export_dir = jpg_path.parent
            caption_file = export_dir / "caption.txt"
            metadata_file = export_dir / "metadata.json"
            missing_files = [
                p.name for p in (jpg_path, caption_file, metadata_file) if not p.is_file()
            ]
            if missing_files:
                raise RuntimeError(f"Export klasöründe eksik dosyalar: {missing_files}")

            record(
                "4. Tek İş Gerçek Render Smoke Testi",
                "PASS",
                f"{ren_dur:.2f}s",
                f"RENDER_EDILDI, Pillow JPEG ({manifest.width}x{manifest.height}) ve "
                f"caption.txt + metadata.json doğrulandı.",
            )
        except Exception as exc:
            ren_dur = time.monotonic() - t_ren
            record(
                "4. Tek İş Gerçek Render Smoke Testi",
                "FAIL",
                f"{ren_dur:.2f}s",
                str(exc),
            )
    except Exception as exc:
        record("Beklenmedik Hata", "FAIL", "0.00s", f"{type(exc).__name__}: {exc}")
    finally:
        # ------------------------------------------------------------------
        # ADIM 5: Temizlik
        # ------------------------------------------------------------------
        t_clean = time.monotonic()
        if conn is not None:
            conn.close()
        for target in (
            TEST_DB_PATH,
            Path(f"{TEST_DB_PATH}-wal"),
            Path(f"{TEST_DB_PATH}-shm"),
            TEST_LOGO_A,
            TEST_LOGO_B,
        ):
            if target.exists():
                target.unlink(missing_ok=True)
        clean_dur = time.monotonic() - t_clean
        record(
            "5. Geçici DB ve Logo Temizliği",
            "PASS" if not TEST_DB_PATH.exists() else "FAIL",
            f"{clean_dur:.2f}s",
            f"Silindi: {TEST_DB_PATH.name}, geçici logolar. Export klasörü görsel kontrol için korundu.",
        )

    _print_report(step_results, timings, raw_samples, rendered_jpg_path)
    failed = any(r["status"] == "FAIL" for r in step_results)
    return 1 if failed else 0


def _print_report(
    step_results: list[dict[str, str]],
    timings: dict[str, float],
    raw_samples: list[dict[str, Any]],
    rendered_jpg_path: Path | None,
) -> None:
    print("\n=== CANLI OLLAMA ENTEGRASYON DOĞRULAMA RAPORU ===")
    print(f"{'Adım':<38} | {'Durum':<6} | {'Süre':<8} | Detay")
    print("-" * 110)
    for row in step_results:
        print(f"{row['step']:<38} | {row['status']:<6} | {row['duration']:<8} | {row['detail']}")

    if timings:
        print("\n--- Üretim Süreleri ---")
        for k, v in timings.items():
            print(f"{k}: {v:.2f}s")

    if raw_samples:
        print("\n--- Ollama Ham Türkçe Metin Örnekleri ---")
        print(json.dumps(raw_samples, ensure_ascii=False, indent=2))

    if rendered_jpg_path is not None:
        print(f"\n--- Üretilen Gerçek JPG Dosyası ---\n{rendered_jpg_path.resolve()}")


if __name__ == "__main__":
    raise SystemExit(main())
