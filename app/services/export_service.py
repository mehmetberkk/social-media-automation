"""Standart kütüphane tabanlı toplu dağıtım paketi (ZIP) oluşturma servisi."""

from __future__ import annotations

import csv
import io
import re
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

_SAFE_SEGMENT_RE = re.compile(r"[^a-z0-9_-]+")
_PRECOMPRESSED_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp"}
)

CSV_COLUMNS: tuple[str, ...] = (
    "job_id",
    "branch_name",
    "handle",
    "concept_code",
    "status",
    "media_file",
    "caption_file",
    "published_at",
)


class ExportError(Exception):
    """Dışa aktarım sırasında kullanıcıya dönülecek kontrollü hata."""

    def __init__(self, detail: str, *, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class ExportJobRecord:
    """ZIP arşivine eklenecek tek bir işin düzleştirilmiş kaydı."""

    job_id: int
    branch_slug: str
    branch_name: str
    branch_handle: str
    concept_code: str
    target_date: str
    status: str
    media_path: str | None
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    text_fields: dict[str, str] = field(default_factory=dict)
    published_at: str | None = None


@dataclass(frozen=True)
class ExportArchiveResult:
    """Üretilen geçici ZIP dosyasının ve özet sayaçlarının sonucu."""

    temp_path: Path
    filename: str
    packed_count: int
    missing_count: int


def sanitize_archive_segment(value: str | None, fallback: str = "icerik") -> str:
    """Arşiv klasör ve dosya adları için yalnızca güvenli ASCII karakterleri döndürür."""
    cleaned = str(value or "").strip().lower()
    normalized = _SAFE_SEGMENT_RE.sub("-", cleaned).strip("-_")
    return normalized or fallback


def compact_date_str(value: str | date | None) -> str:
    """Tarih değerini YYYYMMDD biçimine dönüştürür."""
    if isinstance(value, date):
        return value.strftime("%Y%m%d")
    raw = str(value or "").strip()
    digits = re.sub(r"[^0-9]", "", raw)
    if len(digits) >= 8:
        return digits[:8]
    return date.today().strftime("%Y%m%d")


def validate_media_path(
    raw_path: str | None,
    *,
    exports_dir: Path,
    base_dir: Path,
) -> tuple[Path | None, str | None]:
    """Medya dosya yolunu path-traversal ve disk varlığı açısından doğrular."""
    if not raw_path or not str(raw_path).strip():
        return None, "Medya dosya yolu kayıtlı değil."

    cleaned = str(raw_path).strip()
    if "\x00" in cleaned:
        return None, "Geçersiz dosya yolu (null karakter içeriyor)."

    exports_root = exports_dir.resolve()
    raw = Path(cleaned)
    try:
        candidate = (raw if raw.is_absolute() else base_dir / raw).resolve()
    except OSError:
        return None, "Medya dosya yolu çözümlenemedi."

    if not candidate.is_relative_to(exports_root):
        return None, "Güvenlik engeli: medya yolu izin verilen çıktı dizini dışında."

    if not candidate.is_file():
        return None, "Medya dosyası diskte bulunamadı."

    try:
        if candidate.stat().st_size <= 0:
            return None, "Medya dosyası boş (0 bayt)."
    except OSError:
        return None, "Medya dosyası okunamadı."

    return candidate, None


def format_caption_text(
    *,
    caption: str,
    hashtags: list[str],
    text_fields: dict[str, str],
    branch_handle: str,
) -> str:
    """Kopyalamaya hazır, BOM'suz UTF-8 paylaşım açıklaması metni oluşturur."""
    sections: list[str] = []

    caption_clean = str(caption or "").strip()
    hook_raw = ""
    for key in ("hook", "kanca", "hook_line"):
        candidate = str((text_fields or {}).get(key) or "").strip()
        if candidate:
            hook_raw = candidate
            break

    if hook_raw and hook_raw.casefold() not in caption_clean.casefold():
        sections.append(hook_raw)

    if caption_clean:
        sections.append(caption_clean)

    existing_caption_tags = {
        m.group(0).casefold()
        for m in re.finditer(r"#[^\s#]+", caption_clean)
    }

    normalized_tags: list[str] = []
    seen_tags: set[str] = set()
    for tag in hashtags or []:
        t = str(tag or "").strip()
        if not t:
            continue
        formatted = f"#{t.lstrip('#')}"
        key = formatted.casefold()
        if key not in seen_tags and key not in existing_caption_tags:
            seen_tags.add(key)
            normalized_tags.append(formatted)

    if normalized_tags:
        sections.append(" ".join(normalized_tags))

    handle_clean = str(branch_handle or "").strip().lstrip("@")
    if handle_clean:
        sections.append(f"@{handle_clean}")

    if not sections:
        return ""
    return "\n\n".join(sections) + "\n"


def cleanup_temp_file(path: Path) -> None:
    """Yanıt tamamlandıktan sonra geçici ZIP dosyasını güvenle temizler."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def build_distribution_zip(
    records: list[ExportJobRecord],
    *,
    exports_dir: Path,
    base_dir: Path,
    archive_filename: str,
    empty_message: str = "İndirilebilecek uygun içerik bulunamadı.",
) -> ExportArchiveResult:
    """İş listesini disk destekli geçici ZIP dosyasına paketler."""
    if not records:
        raise ExportError(empty_message, status_code=400)

    slug_counts = Counter(
        sanitize_archive_segment(rec.branch_slug, fallback=f"sube-{rec.job_id}")
        for rec in records
    )

    tmp_handle = tempfile.NamedTemporaryFile(
        mode="wb",
        prefix="studio_export_",
        suffix=".zip",
        delete=False,
    )
    temp_path = Path(tmp_handle.name)
    tmp_handle.close()

    packed_count = 0
    missing_lines: list[str] = []
    csv_rows: list[list[str]] = []
    used_arcnames: set[str] = set()

    try:
        with zipfile.ZipFile(
            temp_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            allowZip64=True,
        ) as zf:
            for rec in records:
                slug = sanitize_archive_segment(
                    rec.branch_slug, fallback=f"sube-{rec.job_id}"
                )
                concept = sanitize_archive_segment(
                    rec.concept_code, fallback="icerik"
                )
                ymd = compact_date_str(rec.target_date)
                handle_clean = str(rec.branch_handle or "").strip().lstrip("@")
                handle_display = f"@{handle_clean}" if handle_clean else ""
                published_str = str(rec.published_at or "").strip()

                media_file, error_reason = validate_media_path(
                    rec.media_path,
                    exports_dir=exports_dir,
                    base_dir=base_dir,
                )
                if media_file is None:
                    missing_lines.append(
                        f"- İş #{rec.job_id} | Şube: {rec.branch_name} ({slug}) | "
                        f"Konsept: {rec.concept_code} | Beklenen: {rec.media_path or '(yok)'} | "
                        f"Neden: {error_reason}"
                    )
                    csv_rows.append(
                        [
                            str(rec.job_id),
                            rec.branch_name,
                            handle_display,
                            rec.concept_code,
                            rec.status,
                            "EKSIK",
                            "",
                            published_str,
                        ]
                    )
                    continue

                ext = media_file.suffix.lower().lstrip(".") or "jpg"
                use_job_suffix = slug_counts[slug] > 1

                if use_job_suffix:
                    media_filename = f"{slug}_{concept}_{ymd}_is{rec.job_id}.{ext}"
                    caption_filename = (
                        f"{slug}_{concept}_{ymd}_is{rec.job_id}_aciklama.txt"
                    )
                else:
                    media_filename = f"{slug}_{concept}_{ymd}.{ext}"
                    caption_filename = "aciklama.txt"

                media_arcname = f"{slug}/{media_filename}"
                caption_arcname = f"{slug}/{caption_filename}"

                if media_arcname in used_arcnames or caption_arcname in used_arcnames:
                    media_arcname = f"{slug}/{slug}_{concept}_{ymd}_is{rec.job_id}.{ext}"
                    caption_arcname = (
                        f"{slug}/{slug}_{concept}_{ymd}_is{rec.job_id}_aciklama.txt"
                    )

                used_arcnames.add(media_arcname)
                used_arcnames.add(caption_arcname)

                compress_type = (
                    zipfile.ZIP_STORED
                    if media_file.suffix.lower() in _PRECOMPRESSED_EXTENSIONS
                    else zipfile.ZIP_DEFLATED
                )
                zf.write(media_file, arcname=media_arcname, compress_type=compress_type)

                caption_content = format_caption_text(
                    caption=rec.caption,
                    hashtags=rec.hashtags,
                    text_fields=rec.text_fields,
                    branch_handle=rec.branch_handle,
                )
                zf.writestr(
                    caption_arcname,
                    caption_content.encode("utf-8"),
                    compress_type=zipfile.ZIP_DEFLATED,
                )

                packed_count += 1
                csv_rows.append(
                    [
                        str(rec.job_id),
                        rec.branch_name,
                        handle_display,
                        rec.concept_code,
                        rec.status,
                        media_arcname,
                        caption_arcname,
                        published_str,
                    ]
                )

            if packed_count == 0:
                raise ExportError(
                    "Seçili kriterlere uyan işlerin hiçbirinde indirilebilir geçerli medya dosyası bulunamadı.",
                    status_code=400,
                )

            csv_buffer = io.StringIO()
            writer = csv.writer(csv_buffer, lineterminator="\r\n")
            writer.writerow(CSV_COLUMNS)
            writer.writerows(csv_rows)
            zf.writestr(
                "dagitim_ozeti.csv",
                csv_buffer.getvalue().encode("utf-8-sig"),
                compress_type=zipfile.ZIP_DEFLATED,
            )

            if missing_lines:
                report_text = (
                    "Aşağıdaki işlerin medya dosyaları diskte bulunamadığı veya güvenlik "
                    "doğrulamasından geçemediği için arşive dahil edilmedi:\n\n"
                    + "\n".join(missing_lines)
                    + "\n"
                )
                zf.writestr(
                    "eksik_dosyalar.txt",
                    report_text.encode("utf-8"),
                    compress_type=zipfile.ZIP_DEFLATED,
                )
    except Exception:
        cleanup_temp_file(temp_path)
        raise

    return ExportArchiveResult(
        temp_path=temp_path,
        filename=archive_filename,
        packed_count=packed_count,
        missing_count=len(missing_lines),
    )
