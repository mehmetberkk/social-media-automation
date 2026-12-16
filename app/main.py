"""Yerel FastAPI/Uvicorn sunucusunu başlatan Windows masaüstü ve tarayıcı başlatıcısı."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from app.config import Settings, get_settings
from app.web_app import _STUDIO_INDEX_HTML, create_app


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Komut satırı başlatıcı argümanlarını ayrıştırır."""
    parser = argparse.ArgumentParser(
        prog="app.main",
        description="Yerel Dershane İçerik Stüdyosu masaüstü ve web başlatıcısı.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Dinlenecek yerel adres (varsayılan: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Tercih edilen sunucu portu; doluysa uygun boş port seçilir (varsayılan: 8000).",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Masaüstü penceresi yerine varsayılan web tarayıcısında aç.",
    )
    parser.add_argument(
        "--native",
        action="store_true",
        help="Yerel pywebview masaüstü penceresini açıkça dene.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Pencere veya tarayıcı açmadan yalnızca sunucuyu başlat.",
    )
    parser.add_argument(
        "--ui",
        choices=("studio", "classic"),
        default=None,
        help="Açılış arayüzünü seç (varsayılan: DEFAULT_UI / studio).",
    )
    return parser.parse_args(argv)


def is_port_available(host: str, port: int) -> bool:
    """Belirtilen yerel TCP portunun bağlanmaya uygun olup olmadığını döndürür."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def find_available_port(
    host: str,
    preferred_port: int,
    max_attempts: int = 20,
) -> int:
    """Tercih edilen portu veya sıradaki ilk uygun boş portu döndürür."""
    for offset in range(max_attempts):
        candidate = preferred_port + offset
        if is_port_available(host, candidate):
            return candidate

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def wait_for_server_ready(
    url: str,
    *,
    timeout: float = 15.0,
    interval: float = 0.15,
) -> bool:
    """Yerel sunucunun /health uç noktası HTTP 200 dönene kadar bekler."""
    health_url = f"{url.rstrip('/')}/health"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(interval)
    return False


def find_app_browser() -> Path | None:
    """Windows'ta --app modu destekli Edge veya Chrome yürütülebilir dosyasını bulur."""
    for name in ("msedge", "chrome"):
        found = shutil.which(name)
        if found:
            candidate = Path(found)
            if candidate.is_file():
                return candidate

    env_roots = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("LOCALAPPDATA", "")),
    ]
    relative_candidates = (
        Path("Microsoft/Edge/Application/msedge.exe"),
        Path("Google/Chrome/Application/chrome.exe"),
    )
    for root in env_roots:
        if not str(root):
            continue
        for rel in relative_candidates:
            candidate = root / rel
            if candidate.is_file():
                return candidate
    return None


def is_pywebview_supported(webview_module: object) -> bool:
    """pywebview sürümünün >= 4.x (Windows'ta kararlı) olup olmadığını kontrol eder."""
    raw_version = str(getattr(webview_module, "__version__", "") or "").strip()
    if not raw_version:
        return False
    major_part = raw_version.split(".", 1)[0]
    try:
        return int(major_part) >= 4
    except ValueError:
        return False


def _try_launch_pywebview(url: str, *, require_modern: bool = True) -> bool:
    try:
        import webview  # type: ignore[import-not-found]

        if require_modern and not is_pywebview_supported(webview):
            return False

        webview.create_window(
            "Yerel İçerik Stüdyosu",
            url,
            width=1280,
            height=840,
        )
        webview.start()
        return True
    except Exception:
        return False


def open_desktop_window(
    url: str,
    *,
    web_mode: bool = False,
    native_mode: bool = False,
) -> str:
    """Stüdyo arayüzünü Edge/Chrome --app penceresi, sağlıklı pywebview veya tarayıcıda açar."""
    if web_mode:
        webbrowser.open(url)
        return "web"

    if native_mode and _try_launch_pywebview(url, require_modern=False):
        return "pywebview"

    browser = find_app_browser()
    if browser is not None:
        subprocess.Popen([str(browser), f"--app={url}"], shell=False)
        return "app_browser"

    if _try_launch_pywebview(url, require_modern=True):
        return "pywebview"

    webbrowser.open(url)
    return "webbrowser"


def resolve_launch_url(
    base_url: str,
    settings: Settings | None = None,
    *,
    ui_override: str | None = None,
    studio_bundle_exists: bool | None = None,
) -> str:
    """Varsayılan açılış URL'ini (studio veya klasik /) yapılandırma ve bundle varlığına göre çözer."""
    active_settings = settings or get_settings()
    selected_ui = (ui_override or active_settings.default_ui or "studio").strip().lower()
    has_studio = (
        _STUDIO_INDEX_HTML.is_file()
        if studio_bundle_exists is None
        else studio_bundle_exists
    )
    clean_base = base_url.rstrip("/")
    if selected_ui == "studio" and has_studio:
        return f"{clean_base}/studio"
    return f"{clean_base}/"


def main(argv: Sequence[str] | None = None) -> int:
    """Uvicorn sunucusunu başlatır, hazır olmasını bekler ve kullanıcı penceresini açar."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in {"start", "stop", "status"}:
        from app.launcher import main as launcher_main

        return launcher_main(raw_argv)

    args = parse_args(raw_argv)
    active_settings = get_settings()
    port = find_available_port(args.host, args.port)
    base_url = f"http://{args.host}:{port}"
    launch_url = resolve_launch_url(
        base_url,
        active_settings,
        ui_override=args.ui,
    )

    config = uvicorn.Config(
        create_app(settings=active_settings),
        host=args.host,
        port=port,
        log_level="info",
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(
        target=server.run,
        name="studio-uvicorn",
        daemon=True,
    )
    server_thread.start()

    if not wait_for_server_ready(base_url):
        server.should_exit = True
        server_thread.join(timeout=5.0)
        return 1

    print(f"Yerel İçerik Stüdyosu çalışıyor: {launch_url}")

    mode = "headless"
    if not args.no_browser:
        mode = open_desktop_window(
            launch_url,
            web_mode=args.web,
            native_mode=args.native,
        )

    if mode == "pywebview":
        server.should_exit = True
        server_thread.join(timeout=5.0)
        return 0

    try:
        while server_thread.is_alive():
            server_thread.join(timeout=0.5)
    except KeyboardInterrupt:
        server.should_exit = True
        server_thread.join(timeout=5.0)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
