"""FastAPI uygulama fabrikası, lifespan yaşam döngüsü ve güvenli medya sunumu."""

from __future__ import annotations

import json
import mimetypes
import sqlite3
import subprocess
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import (
    BACKGROUNDS_DIR,
    BASE_DIR,
    CUSTOM_TEMPLATE_PREVIEWS_DIR,
    DATA_DIR,
    EXPORTS_DIR,
    LOGOS_DIR,
    PREVIEWS_DIR,
    STYLE_REFERENCES_DIR,
    TEMPLATES_DIR,
    Settings,
    ensure_directories,
    get_settings,
)
from app.db.database import get_connection, initialize_database
from app.db.models import JobStatus, MediaType
from app.services.branch_service import BranchNotFoundError, get_branch
from app.services.publisher import LocalPanelPublisher, PublisherAdapter
from app.services.render_worker import RemotionRenderer, RenderWorker
from app.services.stock_photo_service import StockPhotoService
from app.services.template_registry import sync_templates
from app.services.variation_agent import VariationService, create_variation_provider

_APP_DIR = Path(__file__).resolve().parent
_WEB_DIR = _APP_DIR / "web"
_TEMPLATES_HTML_DIR = _WEB_DIR / "templates"
_STATIC_DIR = _WEB_DIR / "static"
_FAVICON_SVG = _STATIC_DIR / "img" / "favicon.svg"
_STUDIO_INDEX_HTML = _STATIC_DIR / "studio" / "index.html"
_EDITOR_STATIC_DIR = _APP_DIR / "static" / "editor"

_MEDIA_MIME_TYPES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}

_STATUS_LABELS: dict[str, str] = {
    JobStatus.TASLAK.value: "Taslak",
    JobStatus.METIN_HAZIR.value: "Metin Hazır",
    JobStatus.RENDER_KUYRUKTA.value: "Render Kuyrukta",
    JobStatus.RENDER_EDILDI.value: "Render Edildi",
    JobStatus.ONAYLANDI.value: "Onaylandı",
    JobStatus.PAYLASILDI.value: "Paylaşıldı",
    JobStatus.REVIZE_GEREKLI.value: "Revize Gerekli",
    JobStatus.HATA.value: "Hata",
}

_STATUS_CSS_CLASSES: dict[str, str] = {
    JobStatus.TASLAK.value: "badge-taslak",
    JobStatus.METIN_HAZIR.value: "badge-metin-hazir",
    JobStatus.RENDER_KUYRUKTA.value: "badge-kuyrukta",
    JobStatus.RENDER_EDILDI.value: "badge-render-edildi",
    JobStatus.ONAYLANDI.value: "badge-onaylandi",
    JobStatus.PAYLASILDI.value: "badge-paylasildi",
    JobStatus.REVIZE_GEREKLI.value: "badge-revize",
    JobStatus.HATA.value: "badge-hata",
}


def default_folder_opener(target: Path) -> None:
    """Windows Gezgini'ni hedef dosya seçili veya hedef klasör açık biçimde başlatır."""
    resolved = target.resolve()
    if resolved.is_file():
        subprocess.Popen(["explorer", "/select,", str(resolved)])
    else:
        subprocess.Popen(["explorer", str(resolved)])


@dataclass
class AppContext:
    """Uygulama genelinde paylaşılan yol, servis ve şablon motoru bağlamı."""

    db_path: Path
    exports_dir: Path
    templates_dir: Path
    logos_dir: Path
    campaign_assets_dir: Path
    backgrounds_dir: Path
    previews_dir: Path
    base_dir: Path
    variation_service: VariationService
    render_worker: RenderWorker
    publisher: PublisherAdapter
    stock_photo_service: StockPhotoService
    folder_opener: Callable[[Path], None]
    jinja: Jinja2Templates
    settings: Settings
    start_worker: bool = True
    style_references_dir: Path = STYLE_REFERENCES_DIR
    custom_template_previews_dir: Path = CUSTOM_TEMPLATE_PREVIEWS_DIR


def get_ctx(request: Request) -> AppContext:
    """Aktif FastAPI uygulamasının AppContext nesnesini döndürür."""
    return request.app.state.ctx


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    """İstek ömrü boyunca WAL etkin SQLite bağlantısı sağlar ve güvenle kapatır."""
    ctx = get_ctx(request)
    conn = get_connection(ctx.db_path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def open_db(ctx: AppContext) -> Iterator[sqlite3.Connection]:
    """Çağrıldığı iş parçacığında SQLite bağlantısı açar ve blok çıkışında kapatır."""
    conn = get_connection(ctx.db_path)
    try:
        yield conn
    finally:
        conn.close()


def media_type_badge(media_type: MediaType | str | None) -> str:
    """Medya tipini kullanıcı dostu kısa Türkçe rozet etiketine dönüştürür."""
    raw = media_type.value if isinstance(media_type, MediaType) else str(media_type or "")
    if raw == MediaType.POST.value:
        return "Post"
    if raw == MediaType.REELS.value:
        return "Reels"
    if raw in (MediaType.VIDEO_STORY.value, MediaType.STATIC_STORY.value):
        return "Hikaye"
    return raw or "İçerik"


def status_label(status: JobStatus | str | None) -> str:
    """İş durumunu Türkçe gösterim etiketine çevirir."""
    raw = status.value if isinstance(status, JobStatus) else str(status or "")
    return _STATUS_LABELS.get(raw, raw)


def status_css_class(status: JobStatus | str | None) -> str:
    """İş durumu için CSS rozet sınıfını döndürür."""
    raw = status.value if isinstance(status, JobStatus) else str(status or "")
    return _STATUS_CSS_CLASSES.get(raw, "badge-taslak")


def format_dt(value: datetime | str | None) -> str:
    """ISO tarih/saat bilgisini okunabilir DD.MM.YYYY HH:MM biçimine çevirir."""
    if not value:
        return ""
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            return value
    else:
        dt = value
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%d.%m.%Y %H:%M")


def is_video_path(path_value: str | Path | None) -> bool:
    """Verilen dosya yolunun video uzantılı olup olmadığını döndürür."""
    if not path_value:
        return False
    return Path(str(path_value)).suffix.lower() in {".mp4", ".mov", ".webm"}


def to_json_pretty(value: Any) -> str:
    """JSON form alanları için okunaklı string temsili üretir."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)


def _create_jinja_templates() -> Jinja2Templates:
    templates = Jinja2Templates(directory=str(_TEMPLATES_HTML_DIR))
    templates.env.filters["media_type_badge"] = media_type_badge
    templates.env.filters["status_label"] = status_label
    templates.env.filters["status_css_class"] = status_css_class
    templates.env.filters["format_dt"] = format_dt
    templates.env.filters["is_video_path"] = is_video_path
    templates.env.filters["to_json_pretty"] = to_json_pretty
    return templates


def _guess_media_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _MEDIA_MIME_TYPES:
        return _MEDIA_MIME_TYPES[ext]
    guessed = mimetypes.guess_type(str(path))[0]
    return guessed or "application/octet-stream"


def create_app(
    *,
    db_path: Path | None = None,
    exports_dir: Path | None = None,
    templates_dir: Path | None = None,
    logos_dir: Path | None = None,
    campaign_assets_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    previews_dir: Path | None = None,
    style_references_dir: Path | None = None,
    custom_template_previews_dir: Path | None = None,
    base_dir: Path | None = None,
    variation_service: VariationService | None = None,
    render_worker: RenderWorker | None = None,
    publisher: PublisherAdapter | None = None,
    stock_photo_service: StockPhotoService | None = None,
    folder_opener: Callable[[Path], None] | None = None,
    settings: Settings | None = None,
    start_worker: bool = True,
) -> FastAPI:
    """Test ve üretim için bağımlılıkları enjekte edilebilir FastAPI uygulaması üretir."""
    active_settings = settings or get_settings()
    resolved_base_dir = Path(base_dir) if base_dir is not None else BASE_DIR
    resolved_db_path = Path(db_path) if db_path is not None else active_settings.db_path
    resolved_exports_dir = (
        Path(exports_dir) if exports_dir is not None else active_settings.exports_dir
    )
    resolved_templates_dir = (
        Path(templates_dir) if templates_dir is not None else TEMPLATES_DIR
    )
    resolved_logos_dir = Path(logos_dir) if logos_dir is not None else LOGOS_DIR
    resolved_campaign_assets_dir = (
        Path(campaign_assets_dir)
        if campaign_assets_dir is not None
        else DATA_DIR / "campaign_assets"
    )
    resolved_backgrounds_dir = (
        Path(backgrounds_dir)
        if backgrounds_dir is not None
        else BACKGROUNDS_DIR
    )
    resolved_previews_dir = (
        Path(previews_dir)
        if previews_dir is not None
        else (
            resolved_base_dir / "data" / "assets" / "previews"
            if base_dir is not None
            else PREVIEWS_DIR
        )
    )
    resolved_style_refs_dir = (
        Path(style_references_dir)
        if style_references_dir is not None
        else (
            resolved_base_dir / "data" / "assets" / "style_references"
            if base_dir is not None
            else STYLE_REFERENCES_DIR
        )
    )
    resolved_custom_template_previews_dir = (
        Path(custom_template_previews_dir)
        if custom_template_previews_dir is not None
        else (
            resolved_base_dir / "data" / "tmp" / "custom_template_previews"
            if base_dir is not None
            else CUSTOM_TEMPLATE_PREVIEWS_DIR
        )
    )

    active_publisher = publisher or LocalPanelPublisher(exports_dir=resolved_exports_dir)
    active_variation = variation_service or VariationService(
        create_variation_provider(active_settings)
    )
    active_worker = render_worker or RenderWorker(
        db_path=resolved_db_path,
        renderer=RemotionRenderer(base_dir=resolved_base_dir),
        exports_dir=resolved_exports_dir,
        publisher=active_publisher
        if isinstance(active_publisher, LocalPanelPublisher)
        else LocalPanelPublisher(exports_dir=resolved_exports_dir),
        settings=active_settings,
        base_dir=resolved_base_dir,
        campaign_assets_dir=resolved_campaign_assets_dir,
        backgrounds_dir=resolved_backgrounds_dir,
        style_references_dir=resolved_style_refs_dir,
        templates_dir=resolved_templates_dir,
    )
    active_stock_service = stock_photo_service or StockPhotoService(
        settings=active_settings,
        backgrounds_dir=resolved_backgrounds_dir,
    )
    active_opener = folder_opener or default_folder_opener

    ctx = AppContext(
        db_path=resolved_db_path,
        exports_dir=resolved_exports_dir,
        templates_dir=resolved_templates_dir,
        logos_dir=resolved_logos_dir,
        campaign_assets_dir=resolved_campaign_assets_dir,
        backgrounds_dir=resolved_backgrounds_dir,
        previews_dir=resolved_previews_dir,
        base_dir=resolved_base_dir,
        variation_service=active_variation,
        render_worker=active_worker,
        publisher=active_publisher,
        stock_photo_service=active_stock_service,
        folder_opener=active_opener,
        jinja=_create_jinja_templates(),
        settings=active_settings,
        start_worker=start_worker,
        style_references_dir=resolved_style_refs_dir,
        custom_template_previews_dir=resolved_custom_template_previews_dir,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        ensure_directories(ctx.settings)
        for directory in (
            ctx.db_path.parent,
            ctx.exports_dir,
            ctx.logos_dir,
            ctx.campaign_assets_dir,
            ctx.backgrounds_dir,
            ctx.previews_dir,
            ctx.style_references_dir,
            ctx.custom_template_previews_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

        conn = initialize_database(
            ctx.db_path,
            exports_dir=ctx.exports_dir,
        )
        try:
            sync_templates(conn, templates_dir=ctx.templates_dir)
        finally:
            conn.close()

        if ctx.start_worker:
            ctx.render_worker.start()
        try:
            yield
        finally:
            ctx.render_worker.stop()

    app = FastAPI(title="Yerel İçerik Stüdyosu", lifespan=lifespan)
    app.state.ctx = ctx

    _EDITOR_STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app.mount(
        "/static/editor",
        StaticFiles(directory=str(_EDITOR_STATIC_DIR)),
        name="editor_static",
    )

    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/health")
    def healthcheck() -> dict[str, str]:
        """Yerel sunucu hazırlık kontrolü uç noktası."""
        return {"status": "ok"}

    @app.get("/favicon.ico", include_in_schema=False)
    def serve_favicon() -> Response:
        """Tarayıcıların otomatik /favicon.ico isteğini yerel SVG ikonu ile yanıtlar."""
        if _FAVICON_SVG.is_file():
            return FileResponse(path=_FAVICON_SVG, media_type="image/svg+xml")
        return Response(status_code=204)

    @app.get("/studio")
    @app.get("/studio/{path:path}")
    def serve_studio_spa(request: Request, path: str = "") -> Response:
        """React Stüdyo SPA kabuğunu (/studio ve alt rotaları) sunar."""
        _ = path
        if not _STUDIO_INDEX_HTML.is_file():
            detail = (
                "React Stüdyo derlemesi bulunamadı. "
                "Lütfen 'frontend' klasöründe 'npm run build' komutunu çalıştırın."
            )
            accept = (request.headers.get("accept") or "").lower()
            if "text/html" in accept and "application/json" not in accept:
                return HTMLResponse(
                    status_code=503,
                    content=(
                        "<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'/>"
                        "<title>Stüdyo Hazır Değil</title></head>"
                        "<body style='font-family:sans-serif;padding:2rem;max-width:600px;margin:auto;'>"
                        "<h1>Stüdyo arayüzü henüz hazır değil</h1>"
                        f"<p>{detail}</p>"
                        "<p><a href='/'>Klasik Panele Dön</a></p>"
                        "</body></html>"
                    ),
                )
            return JSONResponse(
                status_code=503,
                content={"detail": detail},
            )
        return FileResponse(path=_STUDIO_INDEX_HTML, media_type="text/html")

    @app.get("/jobs/{job_id}/media")
    def serve_job_media(
        job_id: int,
        request: Request,
        download: bool = False,
    ) -> FileResponse:
        """Render edilmiş görsel veya videoyu path traversal korumasıyla sunar."""
        active_ctx = get_ctx(request)
        with open_db(active_ctx) as conn:
            row = conn.execute(
                "SELECT output_media_path FROM content_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        if row is None or not row["output_media_path"]:
            raise HTTPException(status_code=404, detail="İş medyası bulunamadı.")

        raw_path = Path(str(row["output_media_path"]))
        candidate = (
            raw_path if raw_path.is_absolute() else active_ctx.base_dir / raw_path
        ).resolve()
        exports_root = active_ctx.exports_dir.resolve()
        if not candidate.is_relative_to(exports_root):
            raise HTTPException(status_code=403, detail="Yetkisiz medya yolu.")
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Medya dosyası diskte bulunamadı.")

        if download:
            return FileResponse(
                path=candidate,
                media_type=_guess_media_type(candidate),
                filename=candidate.name,
                content_disposition_type="attachment",
            )
        return FileResponse(
            path=candidate,
            media_type=_guess_media_type(candidate),
            filename=candidate.name,
        )

    @app.get("/branches/{branch_id}/logo/{variant}")
    def serve_branch_logo(
        branch_id: int,
        variant: Literal["light", "dark"],
        request: Request,
    ) -> FileResponse:
        """Şubeye ait açık veya koyu zemin logosunu path traversal korumasıyla sunar."""
        active_ctx = get_ctx(request)
        with open_db(active_ctx) as conn:
            try:
                branch = get_branch(conn, branch_id)
            except BranchNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

        raw_logo = branch.logo_path if variant == "light" else branch.logo_dark_path
        if not raw_logo or not raw_logo.strip():
            raise HTTPException(status_code=404, detail="Şube logosu tanımlı değil.")

        raw_path = Path(raw_logo.strip())
        candidate = (
            raw_path if raw_path.is_absolute() else active_ctx.base_dir / raw_path
        ).resolve()
        logos_root = active_ctx.logos_dir.resolve()
        if not candidate.is_relative_to(logos_root):
            raise HTTPException(status_code=403, detail="Yetkisiz logo yolu.")
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Logo dosyası diskte bulunamadı.")

        return FileResponse(
            path=candidate,
            media_type=_guess_media_type(candidate),
            filename=candidate.name,
        )

    from app.routes import api_v1, batches, branches, dashboard, editor

    app.include_router(dashboard.router)
    app.include_router(batches.router)
    app.include_router(branches.router)
    app.include_router(editor.router)
    app.include_router(api_v1.router)

    return app


def __getattr__(name: str) -> Any:
    """`uvicorn app.web_app:app` çağrısı için uygulamayı import yan etkisi olmadan üretir."""
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
