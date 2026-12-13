"""Şube listesi, marka profili ekleme/düzenleme, logo yükleme ve aktif/pasif yönetimi."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.db.models import slugify_tr
from app.routes._uploads import (
    LOGO_EXTENSIONS,
    UploadValidationError,
    has_uploaded_file,
    save_upload_file,
)
from app.services.branch_service import (
    BranchCreateInput,
    BranchNotFoundError,
    BranchServiceError,
    BranchUpdateInput,
    activate_branch,
    create_branch,
    deactivate_branch,
    get_branch,
    list_branches,
    update_branch,
    validate_branch_profile,
)
from app.web_app import AppContext, get_ctx, open_db

router = APIRouter(prefix="/branches", tags=["branches"])

_BRANCH_FIELD_LABELS_TR: dict[str, str] = {
    "slug": "Kısa Ad (slug)",
    "handle": "Instagram Kullanıcı Adı",
    "ig_handle": "Instagram Kullanıcı Adı",
    "display_name": "Görünen Ad",
    "city": "İl",
    "district": "İlçe",
    "phone": "Telefon",
    "phone_primary": "Birincil Telefon",
    "phone_secondary": "İkincil Telefon",
    "address": "Adres",
    "application_url": "Başvuru Web Adresi",
    "brand_tagline": "Marka Sloganı",
    "primary_color": "Birincil Renk",
    "secondary_color": "İkincil Renk",
    "logo_path": "Logo Dosyası",
    "logo_dark_path": "Koyu Zemin Logosu",
    "tone_notes": "İletişim Tonu",
    "default_hashtags": "Varsayılan Hashtag'ler",
}


def format_branch_validation_error(exc: Exception) -> str:
    """Pydantic veya doğrulama hatalarını kullanıcı dostu Türkçe mesaja çevirir."""
    if not isinstance(exc, ValidationError):
        return str(exc)

    messages: list[str] = []
    for err in exc.errors():
        loc = err.get("loc") or ()
        field_key = str(loc[-1]) if loc else ""
        label = _BRANCH_FIELD_LABELS_TR.get(field_key, field_key or "Form")
        err_type = str(err.get("type") or "")
        raw_msg = str(err.get("msg") or "")

        if err_type == "value_error":
            cleaned = raw_msg.removeprefix("Value error, ").strip()
            messages.append(f"{label}: {cleaned}" if cleaned and not cleaned.startswith(label) else cleaned)
        elif err_type == "string_pattern_mismatch":
            if field_key in ("primary_color", "secondary_color"):
                messages.append(f"{label}: geçerli bir #RRGGBB hex renk kodu olmalıdır (ör. #1E3A8A).")
            elif field_key == "slug":
                messages.append(f"{label}: yalnızca küçük harf, rakam ve tire (-) içerebilir.")
            else:
                messages.append(f"{label}: geçersiz biçim.")
        elif err_type == "string_too_short":
            messages.append(f"{label}: boş bırakılamaz.")
        elif err_type == "string_too_long":
            ctx_info = err.get("ctx") or {}
            max_len = ctx_info.get("max_length")
            if max_len:
                messages.append(f"{label}: en fazla {max_len} karakter olabilir.")
            else:
                messages.append(f"{label}: çok uzun.")
        elif err_type == "missing":
            messages.append(f"{label}: zorunlu alandır.")
        else:
            messages.append(f"{label}: geçersiz değer.")

    return " ".join(dict.fromkeys(messages)) or "Form bilgileri doğrulanamadı; lütfen alanları kontrol edin."


def _form_str(form: Any, key: str, default: str = "") -> str:
    value = form.get(key)
    return value.strip() if isinstance(value, str) else default


def _form_upload(form: Any, *keys: str) -> UploadFile | None:
    for key in keys:
        value = form.get(key)
        if isinstance(value, (UploadFile, StarletteUploadFile)) and has_uploaded_file(value):
            return value
    return None


def parse_city_district(
    city_district: str,
    *,
    city: str = "",
    district: str = "",
) -> tuple[str, str]:
    """Tek veya ayrı İl / İlçe girdisinden (city, district) ikilisini ayrıştırır."""
    clean_city = city.strip()
    clean_district = district.strip()
    if clean_city and clean_district:
        return clean_city, clean_district

    combined = city_district.strip()
    if not combined:
        if clean_city:
            return clean_city, clean_city
        if clean_district:
            return clean_district, clean_district
        raise ValueError("İl / İlçe alanı boş bırakılamaz.")

    for sep in ("/", ",", "-"):
        if sep in combined:
            parts = [part.strip() for part in combined.split(sep, 1)]
            if parts[0] and parts[1]:
                return parts[0], parts[1]

    return combined, combined


def parse_hashtags(raw: str) -> list[str]:
    """Virgül, satır sonu veya boşlukla ayrılmış hashtag metnini listeye dönüştürür."""
    if not raw.strip():
        return []
    tokens = re.split(r"[\s,;]+", raw.strip())
    return [token for token in tokens if token]


def _branch_to_form_values(branch: Any) -> dict[str, Any]:
    city_district = (
        branch.city
        if branch.city == branch.district
        else f"{branch.city} / {branch.district}"
    )
    return {
        "display_name": branch.display_name,
        "slug": branch.slug,
        "ig_handle": branch.handle,
        "city_district": city_district,
        "primary_color": branch.primary_color,
        "secondary_color": branch.secondary_color,
        "tone_notes": branch.tone_notes,
        "local_hashtags": ", ".join(branch.default_hashtags),
        "phone_primary": branch.phone_primary or branch.phone,
        "phone_secondary": branch.phone_secondary,
        "address": branch.address,
        "application_url": branch.application_url,
        "brand_tagline": branch.brand_tagline,
        "is_active": branch.is_active,
    }


def _default_form_values() -> dict[str, Any]:
    return {
        "display_name": "",
        "slug": "",
        "ig_handle": "",
        "city_district": "",
        "primary_color": "#1E3A8A",
        "secondary_color": "#F59E0B",
        "tone_notes": "",
        "local_hashtags": "",
        "phone_primary": "",
        "phone_secondary": "",
        "address": "",
        "application_url": "",
        "brand_tagline": "",
        "is_active": True,
    }


def _extract_submitted_values(form: Any) -> dict[str, Any]:
    return {
        "display_name": _form_str(form, "display_name"),
        "slug": _form_str(form, "slug"),
        "ig_handle": _form_str(form, "ig_handle") or _form_str(form, "handle"),
        "city_district": _form_str(form, "city_district"),
        "primary_color": _form_str(form, "primary_color", "#1E3A8A"),
        "secondary_color": _form_str(form, "secondary_color", "#F59E0B"),
        "tone_notes": _form_str(form, "tone_notes"),
        "local_hashtags": _form_str(form, "local_hashtags") or _form_str(form, "default_hashtags"),
        "phone_primary": _form_str(form, "phone_primary") or _form_str(form, "phone"),
        "phone_secondary": _form_str(form, "phone_secondary"),
        "address": _form_str(form, "address"),
        "application_url": _form_str(form, "application_url"),
        "brand_tagline": _form_str(form, "brand_tagline"),
        "is_active": form.get("is_active") is not None,
    }


@router.get("", response_class=HTMLResponse)
def list_branches_page(
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> HTMLResponse:
    """Kayıtlı tüm şubeleri durum rozeti ve logo önizlemesiyle listeler."""
    with open_db(ctx) as conn:
        branches = list_branches(conn, active_only=False)
        items = [
            {
                "branch": branch,
                "validation": validate_branch_profile(branch, base_dir=ctx.base_dir),
            }
            for branch in branches
        ]
    return ctx.jinja.TemplateResponse(
        request=request,
        name="branches/list.html",
        context={
            "active_nav": "branches",
            "items": items,
        },
    )


@router.get("/new", response_class=HTMLResponse)
def new_branch_page(
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> HTMLResponse:
    """Yeni şube ekleme formunu gösterir."""
    return ctx.jinja.TemplateResponse(
        request=request,
        name="branches/form.html",
        context={
            "active_nav": "branches",
            "mode": "create",
            "branch": None,
            "values": _default_form_values(),
            "error_message": None,
        },
    )


def _parse_is_active_flag(form: Any, *, default: bool) -> bool:
    raw = form.get("is_active")
    if raw is None:
        if "is_active_present" in form:
            return False
        return default
    if isinstance(raw, str):
        return raw.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(raw)


async def create_branch_from_form(ctx: AppContext, form: Any, values: dict[str, Any]) -> Any:
    """Form verilerinden ve yüklenen logolardan yeni şube oluşturur."""
    city, district = parse_city_district(
        values["city_district"],
        city=_form_str(form, "city"),
        district=_form_str(form, "district"),
    )
    raw_slug_hint = values["slug"] or values["display_name"]
    try:
        slug_prefix = slugify_tr(raw_slug_hint) if raw_slug_hint else "branch"
    except ValueError:
        slug_prefix = "branch"

    logo_upload = _form_upload(form, "logo_file", "logo_path")
    logo_dark_upload = _form_upload(form, "logo_dark_file", "logo_dark_path")

    logo_path: str | None = None
    logo_dark_path: str | None = None
    if logo_upload is not None:
        logo_path = await save_upload_file(
            logo_upload,
            ctx.logos_dir,
            prefix=f"{slug_prefix}_light",
            allowed_extensions=LOGO_EXTENSIONS,
            base_dir=ctx.base_dir,
        )
    if logo_dark_upload is not None:
        logo_dark_path = await save_upload_file(
            logo_dark_upload,
            ctx.logos_dir,
            prefix=f"{slug_prefix}_dark",
            allowed_extensions=LOGO_EXTENSIONS,
            base_dir=ctx.base_dir,
        )

    payload = BranchCreateInput(
        slug=values["slug"] or None,
        ig_handle=values["ig_handle"],
        display_name=values["display_name"],
        city=city,
        district=district,
        phone=values["phone_primary"],
        phone_primary=values["phone_primary"],
        phone_secondary=values["phone_secondary"],
        address=values["address"],
        application_url=values["application_url"],
        brand_tagline=values["brand_tagline"],
        logo_path=logo_path,
        logo_dark_path=logo_dark_path,
        primary_color=values["primary_color"],
        secondary_color=values["secondary_color"],
        tone_notes=values["tone_notes"],
        default_hashtags=parse_hashtags(values["local_hashtags"]),
        is_active=_parse_is_active_flag(form, default=True),
    )
    with open_db(ctx) as conn:
        return create_branch(conn, payload)


async def update_branch_from_form(
    ctx: AppContext,
    branch_id: int,
    existing: Any,
    form: Any,
    values: dict[str, Any],
) -> Any:
    """Form verilerinden ve opsiyonel logolardan mevcut şubeyi günceller."""
    city, district = parse_city_district(
        values["city_district"],
        city=_form_str(form, "city"),
        district=_form_str(form, "district"),
    )
    raw_slug_hint = values["slug"] or existing.slug
    try:
        slug_prefix = slugify_tr(raw_slug_hint)
    except ValueError:
        slug_prefix = existing.slug

    logo_upload = _form_upload(form, "logo_file", "logo_path")
    logo_dark_upload = _form_upload(form, "logo_dark_file", "logo_dark_path")

    logo_path = existing.logo_path
    logo_dark_path = existing.logo_dark_path
    if logo_upload is not None:
        logo_path = await save_upload_file(
            logo_upload,
            ctx.logos_dir,
            prefix=f"{slug_prefix}_light",
            allowed_extensions=LOGO_EXTENSIONS,
            base_dir=ctx.base_dir,
        )
    if logo_dark_upload is not None:
        logo_dark_path = await save_upload_file(
            logo_dark_upload,
            ctx.logos_dir,
            prefix=f"{slug_prefix}_dark",
            allowed_extensions=LOGO_EXTENSIONS,
            base_dir=ctx.base_dir,
        )

    patch = BranchUpdateInput(
        slug=values["slug"] or existing.slug,
        ig_handle=values["ig_handle"],
        display_name=values["display_name"],
        city=city,
        district=district,
        phone=values["phone_primary"],
        phone_primary=values["phone_primary"],
        phone_secondary=values["phone_secondary"],
        address=values["address"],
        application_url=values["application_url"],
        brand_tagline=values["brand_tagline"],
        logo_path=logo_path,
        logo_dark_path=logo_dark_path,
        primary_color=values["primary_color"],
        secondary_color=values["secondary_color"],
        tone_notes=values["tone_notes"],
        default_hashtags=parse_hashtags(values["local_hashtags"]),
        is_active=_parse_is_active_flag(form, default=existing.is_active),
    )
    with open_db(ctx) as conn:
        return update_branch(conn, branch_id, patch)


def perform_toggle_branch_active(ctx: AppContext, branch_id: int) -> tuple[Any, Any]:
    """Şubenin aktiflik durumunu değiştirir ve (şube, validation) ikilisini döndürür."""
    with open_db(ctx) as conn:
        try:
            current = get_branch(conn, branch_id)
        except BranchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        updated = (
            deactivate_branch(conn, branch_id)
            if current.is_active
            else activate_branch(conn, branch_id)
        )
    validation = validate_branch_profile(updated, base_dir=ctx.base_dir)
    return updated, validation


@router.post("", response_model=None)
async def create_branch_submit(
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Yeni şube kaydı oluşturur ve yüklenen logoları LOGOS_DIR altına kaydeder."""
    form = await request.form()
    values = _extract_submitted_values(form)

    try:
        await create_branch_from_form(ctx, form, values)
    except (BranchServiceError, ValidationError, UploadValidationError, ValueError) as exc:
        return ctx.jinja.TemplateResponse(
            request=request,
            name="branches/form.html",
            context={
                "active_nav": "branches",
                "mode": "create",
                "branch": None,
                "values": values,
                "error_message": format_branch_validation_error(exc),
            },
            status_code=400,
        )

    return RedirectResponse(url="/branches", status_code=303)


@router.get("/{branch_id}/edit", response_class=HTMLResponse)
def edit_branch_page(
    branch_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> HTMLResponse:
    """Mevcut şube profilini düzenleme formunu gösterir."""
    with open_db(ctx) as conn:
        try:
            branch = get_branch(conn, branch_id)
        except BranchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return ctx.jinja.TemplateResponse(
        request=request,
        name="branches/form.html",
        context={
            "active_nav": "branches",
            "mode": "edit",
            "branch": branch,
            "values": _branch_to_form_values(branch),
            "error_message": None,
        },
    )


@router.post("/{branch_id}", response_model=None)
async def update_branch_submit(
    branch_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Şube marka bilgilerini ve opsiyonel yeni logo dosyalarını günceller."""
    with open_db(ctx) as conn:
        try:
            existing = get_branch(conn, branch_id)
        except BranchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    form = await request.form()
    values = _extract_submitted_values(form)

    try:
        await update_branch_from_form(ctx, branch_id, existing, form, values)
    except (BranchServiceError, ValidationError, UploadValidationError, ValueError) as exc:
        return ctx.jinja.TemplateResponse(
            request=request,
            name="branches/form.html",
            context={
                "active_nav": "branches",
                "mode": "edit",
                "branch": existing,
                "values": values,
                "error_message": format_branch_validation_error(exc),
            },
            status_code=400,
        )

    return RedirectResponse(url="/branches", status_code=303)


@router.post("/{branch_id}/toggle-active", response_model=None)
def toggle_branch_active(
    branch_id: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """Şubeyi pasife alır veya yeniden aktif eder."""
    updated, validation = perform_toggle_branch_active(ctx, branch_id)

    if request.headers.get("HX-Request") == "true":
        return ctx.jinja.TemplateResponse(
            request=request,
            name="branches/_branch_row.html",
            context={
                "branch": updated,
                "validation": validation,
            },
        )
    return RedirectResponse(url="/branches", status_code=303)
