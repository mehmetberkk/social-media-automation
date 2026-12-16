"""Windows tek tık masaüstü başlatıcısı (app.launcher) ve studio.ico testleri."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from app import launcher, main as app_main
from scripts.windows.build_icon import build_studio_icon


def test_start_opens_browser_without_spawning_when_already_healthy(
    monkeypatch,
    tmp_path: Path,
) -> None:
    opened_urls: list[str] = []
    popen_calls: list[object] = []

    monkeypatch.setattr(launcher, "is_server_healthy", lambda host, port, **kw: True)
    monkeypatch.setattr(
        launcher,
        "resolve_launch_url",
        lambda base_url, **kw: f"{base_url.rstrip('/')}/studio",
    )
    monkeypatch.setattr(launcher, "open_studio_browser", lambda url: opened_urls.append(url) or True)
    monkeypatch.setattr(
        launcher.subprocess,
        "Popen",
        lambda *args, **kwargs: popen_calls.append((args, kwargs)),
    )

    rc = launcher.start_server(
        host="127.0.0.1",
        port=8000,
        base_dir=tmp_path,
        pid_file=tmp_path / "data" / "tmp" / "studio_server.pid",
        log_file=tmp_path / "data" / "logs" / "launcher.log",
        show_error=False,
    )

    assert rc == 0
    assert popen_calls == []
    assert opened_urls == ["http://127.0.0.1:8000/studio"]


def test_start_spawns_uvicorn_with_spaced_path_writes_pid_and_opens_browser(
    monkeypatch,
    tmp_path: Path,
) -> None:
    spaced_root = tmp_path / "proje bosluklu yol"
    pythonw = spaced_root / ".venv" / "Scripts" / "pythonw.exe"
    pythonw.parent.mkdir(parents=True, exist_ok=True)
    pythonw.write_bytes(b"")

    pid_file = spaced_root / "data" / "tmp" / "studio_server.pid"
    log_file = spaced_root / "data" / "logs" / "launcher.log"
    monkeypatch.setenv("GEMINI_API_KEY", "test-secret-never-log-me")

    captured: dict[str, object] = {}
    opened_urls: list[str] = []

    class FakeProc:
        def __init__(self) -> None:
            self.pid = 43210

        def poll(self) -> int | None:
            return None

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["cwd"] = kwargs.get("cwd")
        captured["shell"] = kwargs.get("shell")
        captured["creationflags"] = kwargs.get("creationflags")
        return FakeProc()

    monkeypatch.setattr(launcher, "is_server_healthy", lambda host, port, **kw: False)
    monkeypatch.setattr(launcher, "wait_for_health", lambda host, port, **kw: True)
    monkeypatch.setattr(
        launcher,
        "resolve_launch_url",
        lambda base_url, **kw: f"{base_url.rstrip('/')}/studio",
    )
    monkeypatch.setattr(launcher, "open_studio_browser", lambda url: opened_urls.append(url) or True)
    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)

    rc = launcher.start_server(
        host="127.0.0.1",
        port=8000,
        base_dir=spaced_root,
        pid_file=pid_file,
        log_file=log_file,
        timeout=5.0,
        show_error=False,
    )

    assert rc == 0
    assert captured["cmd"] == [
        str(pythonw),
        "-m",
        "uvicorn",
        "app.web_app:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
    ]
    assert captured["cwd"] == str(spaced_root)
    assert captured["shell"] is False
    if launcher.os.name == "nt":
        assert int(captured["creationflags"]) & launcher.CREATE_NO_WINDOW
    assert pid_file.read_text(encoding="utf-8").strip() == "43210"
    assert log_file.is_file()
    log_content = log_file.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY" not in log_content
    assert "test-secret-never-log-me" not in log_content
    assert opened_urls == ["http://127.0.0.1:8000/studio"]


def test_start_reports_error_and_cleans_up_when_health_times_out(
    monkeypatch,
    tmp_path: Path,
) -> None:
    spaced_root = tmp_path / "proje bosluklu yol"
    python_exe = spaced_root / ".venv" / "Scripts" / "python.exe"
    python_exe.parent.mkdir(parents=True, exist_ok=True)
    python_exe.write_bytes(b"")

    pid_file = spaced_root / "data" / "tmp" / "studio_server.pid"
    log_file = spaced_root / "data" / "logs" / "launcher.log"
    terminated_pids: list[int] = []
    dialogs: list[tuple[str, str]] = []

    class FakeProc:
        pid = 55111

        def poll(self) -> int | None:
            return None

    monkeypatch.setattr(launcher, "is_server_healthy", lambda host, port, **kw: False)
    monkeypatch.setattr(launcher, "wait_for_health", lambda host, port, **kw: False)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **kw: FakeProc())
    monkeypatch.setattr(
        launcher,
        "terminate_process",
        lambda pid, **kw: terminated_pids.append(pid) or True,
    )
    monkeypatch.setattr(
        launcher,
        "show_error_dialog",
        lambda title, message: dialogs.append((title, message)),
    )

    rc = launcher.start_server(
        base_dir=spaced_root,
        pid_file=pid_file,
        log_file=log_file,
        timeout=2.0,
        show_error=True,
    )

    assert rc == 1
    assert terminated_pids == [55111]
    assert not pid_file.exists()
    assert len(dialogs) == 1
    assert str(log_file) in dialogs[0][1]


def test_stop_terminates_running_pid_and_removes_pid_file(
    monkeypatch,
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "data" / "tmp" / "studio_server.pid"
    launcher.write_pid_file(9876, pid_file)
    terminated: list[int] = []

    monkeypatch.setattr(launcher, "is_process_running", lambda pid: pid == 9876)
    monkeypatch.setattr(
        launcher,
        "terminate_process",
        lambda pid, **kw: terminated.append(pid) or True,
    )

    rc = launcher.stop_server(pid_file=pid_file)

    assert rc == 0
    assert terminated == [9876]
    assert not pid_file.exists()


def test_stop_handles_missing_corrupt_and_stale_pid_without_crashing(
    monkeypatch,
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "data" / "tmp" / "studio_server.pid"

    # 1) Eksik dosya
    assert launcher.stop_server(pid_file=pid_file) == 0
    assert not pid_file.exists()

    # 2) Bozuk içerik
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text("bozuk-pid", encoding="utf-8")
    assert launcher.stop_server(pid_file=pid_file) == 0
    assert not pid_file.exists()

    # 3) Eski (stale) PID
    launcher.write_pid_file(44444, pid_file)
    monkeypatch.setattr(launcher, "is_process_running", lambda pid: False)
    assert launcher.stop_server(pid_file=pid_file) == 0
    assert not pid_file.exists()


def test_status_reports_running_and_stopped_states(
    monkeypatch,
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "studio_server.pid"
    launcher.write_pid_file(2468, pid_file)

    monkeypatch.setattr(launcher, "is_process_running", lambda pid: True)
    monkeypatch.setattr(launcher, "is_server_healthy", lambda host, port, **kw: True)
    monkeypatch.setattr(
        launcher,
        "resolve_launch_url",
        lambda base_url, **kw: f"{base_url.rstrip('/')}/studio",
    )

    running = launcher.get_server_status(pid_file=pid_file)
    assert running == {
        "running": True,
        "healthy": True,
        "pid": 2468,
        "url": "http://127.0.0.1:8000/studio",
        "host": "127.0.0.1",
        "port": 8000,
    }

    monkeypatch.setattr(launcher, "is_process_running", lambda pid: False)
    monkeypatch.setattr(launcher, "is_server_healthy", lambda host, port, **kw: False)
    stopped = launcher.get_server_status(pid_file=pid_file)
    assert stopped == {
        "running": False,
        "healthy": False,
        "pid": None,
        "url": None,
        "host": "127.0.0.1",
        "port": 8000,
    }


def test_main_dispatches_launcher_subcommands(monkeypatch) -> None:
    dispatched: list[list[str]] = []
    monkeypatch.setattr(
        launcher,
        "main",
        lambda argv=None: dispatched.append(list(argv or [])) or 0,
    )
    assert app_main.main(["status", "--json"]) == 0
    assert dispatched == [["status", "--json"]]


def test_build_studio_icon_creates_valid_ico_header(tmp_path: Path) -> None:
    out_ico = build_studio_icon(output_path=tmp_path / "studio.ico")
    repo_ico = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "img" / "studio.ico"

    for ico_path in (out_ico, repo_ico):
        assert ico_path.is_file()
        raw = ico_path.read_bytes()
        assert raw[:4] == b"\x00\x00\x01\x00"
        with Image.open(ico_path) as img:
            assert img.format == "ICO"
            assert (256, 256) in img.info.get("sizes", set())
