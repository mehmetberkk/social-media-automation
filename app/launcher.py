"""Terminal açmadan çalışan Windows masaüstü stüdyo yaşam döngüsü yöneticisi."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import BASE_DIR, DATA_DIR
from app.main import resolve_launch_url

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_TIMEOUT_SEC = 20.0
PID_FILE = DATA_DIR / "tmp" / "studio_server.pid"
LOG_FILE = DATA_DIR / "logs" / "launcher.log"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def is_server_healthy(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    timeout: float = 1.5,
) -> bool:
    """Yerel /health uç noktasının HTTP 200 dönüp dönmediğini kontrol eder."""
    health_url = f"http://{host}:{port}/health"
    try:
        with urllib.request.urlopen(health_url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 0)) == 200
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def wait_for_health(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    interval: float = 0.25,
) -> bool:
    """Sunucu /health uç noktası 200 dönene kadar belirtilen süre boyunca bekler."""
    deadline = time.monotonic() + max(0.1, float(timeout))
    while time.monotonic() < deadline:
        if is_server_healthy(host, port, timeout=1.5):
            return True
        time.sleep(interval)
    return is_server_healthy(host, port, timeout=1.5)


def read_pid_file(pid_file: Path = PID_FILE) -> int | None:
    """PID dosyasından pozitif süreç kimliğini okur; bozuk veya eksikse None döner."""
    try:
        raw = pid_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not raw:
        return None
    try:
        pid = int(raw)
    except ValueError:
        return None
    return pid if pid > 0 else None


def write_pid_file(pid: int, pid_file: Path = PID_FILE) -> None:
    """Süreç kimliğini PID dosyasına yazar."""
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(f"{int(pid)}\n", encoding="utf-8")


def remove_pid_file(pid_file: Path = PID_FILE) -> None:
    """PID dosyasını varsa sessizce siler."""
    try:
        pid_file.unlink(missing_ok=True)
    except OSError:
        pass


def is_process_running(pid: int) -> bool:
    """Belirtilen PID değerine sahip sürecin halen çalışıp çalışmadığını denetler."""
    if pid <= 0:
        return False

    if os.name == "nt":
        kernel32 = getattr(getattr(ctypes, "windll", None), "kernel32", None)
        if kernel32 is not None:
            handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == _STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def terminate_process(pid: int, *, timeout: float = 5.0) -> bool:
    """Çalışan süreci güvenli şekilde sonlandırır; kapandıysa True döner."""
    if pid <= 0:
        return True
    if not is_process_running(pid):
        return True

    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return not is_process_running(pid)

    deadline = time.monotonic() + max(0.2, float(timeout))
    while time.monotonic() < deadline:
        if not is_process_running(pid):
            return True
        time.sleep(0.1)

    if os.name != "nt" and is_process_running(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return not is_process_running(pid)


def resolve_python_executable(
    base_dir: Path = BASE_DIR,
    *,
    prefer_pythonw: bool = True,
) -> Path:
    """Sanal ortamdaki Python yürütücüsünü boşluk güvenli Path olarak çözer."""
    scripts_dir = Path(base_dir) / ".venv" / "Scripts"
    candidates: list[Path] = []
    if prefer_pythonw:
        candidates.append(scripts_dir / "pythonw.exe")
    candidates.append(scripts_dir / "python.exe")

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def build_uvicorn_command(
    python_exe: Path,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> list[str]:
    """Uvicorn başlatma komutunu liste biçiminde üretir (shell=False uyumlu)."""
    return [
        str(python_exe),
        "-m",
        "uvicorn",
        "app.web_app:app",
        "--host",
        host,
        "--port",
        str(port),
    ]


def open_studio_browser(url: str) -> bool:
    """Varsayılan sistem tarayıcısında Stüdyo adresini açar."""
    return bool(webbrowser.open(url))


def show_error_dialog(title: str, message: str) -> None:
    """Windows üzerinde okunaklı hata mesaj kutusu gösterir; diğer ortamlarda stderr yazar."""
    if sys.platform == "win32":
        try:
            user32 = getattr(getattr(ctypes, "windll", None), "user32", None)
            if user32 is not None:
                user32.MessageBoxW(0, str(message), str(title), 0x10)
                return
        except Exception:
            pass
    print(f"{title}: {message}", file=sys.stderr)


def _append_launcher_log_header(
    log_file: Path,
    *,
    host: str,
    port: int,
    python_exe: Path,
) -> None:
    """Ortam sırlarını veya .env değerlerini yazmadan güvenli başlatma başlığı kaydeder."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = (
        f"[{stamp}] Yerel İçerik Stüdyosu başlatılıyor "
        f"(host={host}, port={port}, python={python_exe.name})\n"
    )
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(line)


def start_server(
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    base_dir: Path = BASE_DIR,
    pid_file: Path = PID_FILE,
    log_file: Path = LOG_FILE,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    open_browser: bool = True,
    ui_override: str | None = None,
    show_error: bool = True,
) -> int:
    """Sunucu kapalıysa arka planda başlatır, /health bekler ve tarayıcıda /studio açar."""
    resolved_base = Path(base_dir)
    resolved_pid_file = Path(pid_file)
    resolved_log_file = Path(log_file)
    base_url = f"http://{host}:{port}"
    launch_url = resolve_launch_url(base_url, ui_override=ui_override)

    if is_server_healthy(host, port):
        if open_browser:
            open_studio_browser(launch_url)
        print(f"Yerel İçerik Stüdyosu zaten çalışıyor: {launch_url}")
        return 0

    resolved_pid_file.parent.mkdir(parents=True, exist_ok=True)
    resolved_log_file.parent.mkdir(parents=True, exist_ok=True)

    python_exe = resolve_python_executable(resolved_base, prefer_pythonw=True)
    cmd = build_uvicorn_command(python_exe, host=host, port=port)
    _append_launcher_log_header(
        resolved_log_file,
        host=host,
        port=port,
        python_exe=python_exe,
    )

    creationflags = (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    proc: subprocess.Popen[Any] | None = None
    with resolved_log_file.open("a", encoding="utf-8") as log_handle:
        proc = subprocess.Popen(
            cmd,
            cwd=str(resolved_base),
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
            close_fds=True,
            shell=False,
        )

    write_pid_file(proc.pid, resolved_pid_file)

    if wait_for_health(host, port, timeout=timeout):
        if open_browser:
            open_studio_browser(launch_url)
        print(f"Yerel İçerik Stüdyosu başlatıldı (PID={proc.pid}): {launch_url}")
        return 0

    if proc.poll() is None:
        terminate_process(proc.pid)
    if read_pid_file(resolved_pid_file) == proc.pid:
        remove_pid_file(resolved_pid_file)

    error_message = (
        f"Yerel İçerik Stüdyosu {int(timeout)} saniye içinde başlatılamadı.\n"
        f"Ayrıntılar için günlük dosyasını inceleyin:\n{resolved_log_file}"
    )
    print(error_message, file=sys.stderr)
    if show_error:
        show_error_dialog("İçerik Stüdyosu Başlatılamadı", error_message)
    return 1


def stop_server(
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    pid_file: Path = PID_FILE,
) -> int:
    """PID dosyasındaki arka plan sunucusunu güvenle sonlandırır ve PID dosyasını siler."""
    resolved_pid_file = Path(pid_file)
    pid = read_pid_file(resolved_pid_file)
    if pid is None:
        remove_pid_file(resolved_pid_file)
        print("Çalışan stüdyo sunucusu bulunamadı (PID dosyası yok veya geçersiz).")
        return 0

    if not is_process_running(pid):
        remove_pid_file(resolved_pid_file)
        print(f"Stüdyo sunucusu zaten kapalıydı (eski PID={pid} temizlendi).")
        return 0

    stopped = terminate_process(pid)
    remove_pid_file(resolved_pid_file)
    if stopped:
        print(f"Yerel İçerik Stüdyosu durduruldu (PID={pid}, {host}:{port}).")
        return 0

    print(f"Uyarı: Süreç (PID={pid}) tam olarak sonlandırılamadı.", file=sys.stderr)
    return 1


def get_server_status(
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    pid_file: Path = PID_FILE,
    ui_override: str | None = None,
) -> dict[str, Any]:
    """Sunucunun sağlık, süreç ve aktif URL durumunu döndürür."""
    resolved_pid_file = Path(pid_file)
    pid = read_pid_file(resolved_pid_file)
    process_alive = is_process_running(pid) if pid is not None else False
    healthy = is_server_healthy(host, port)
    running = bool(healthy or process_alive)
    base_url = f"http://{host}:{port}"
    active_url = resolve_launch_url(base_url, ui_override=ui_override) if running else None
    return {
        "running": running,
        "healthy": healthy,
        "pid": pid if process_alive else None,
        "url": active_url,
        "host": host,
        "port": port,
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Başlatıcı alt komutlarını (`start`, `stop`, `status`) ayrıştırır."""
    parser = argparse.ArgumentParser(
        prog="app.launcher",
        description="Yerel Dershane İçerik Stüdyosu Windows yaşam döngüsü başlatıcısı.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for name in ("start", "stop", "status"):
        sub = subparsers.add_parser(name)
        sub.add_argument("--host", default=DEFAULT_HOST)
        sub.add_argument("--port", type=int, default=DEFAULT_PORT)
        if name == "start":
            sub.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC)
            sub.add_argument("--no-browser", action="store_true")
            sub.add_argument("--no-dialog", action="store_true")
            sub.add_argument("--ui", choices=("studio", "classic"), default=None)
        elif name == "status":
            sub.add_argument("--ui", choices=("studio", "classic"), default=None)
            sub.add_argument("--json", action="store_true")

    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI alt komutuna göre start/stop/status akışını çalıştırır."""
    args = parse_args(argv)
    if args.command == "start":
        return start_server(
            host=args.host,
            port=args.port,
            timeout=args.timeout,
            open_browser=not args.no_browser,
            ui_override=args.ui,
            show_error=not args.no_dialog,
        )
    if args.command == "stop":
        return stop_server(host=args.host, port=args.port)

    status = get_server_status(
        host=args.host,
        port=args.port,
        ui_override=args.ui,
    )
    if args.json:
        print(json.dumps(status, ensure_ascii=False))
    elif status["running"]:
        print(
            f"ÇALIŞIYOR (PID={status['pid'] or 'harici'}, "
            f"healthy={status['healthy']}, url={status['url']})"
        )
    else:
        print(f"KAPALI ({args.host}:{args.port})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
