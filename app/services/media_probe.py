"""FFmpeg/FFprobe tabanlı yerel video meta veri okuma ve sentetik prova üreticisi."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.config import RENDERER_DIR

MIN_REEL_DURATION_SECONDS = 3.0
MAX_REEL_DURATION_SECONDS = 90.0
OUTRO_DURATION_SECONDS = 2.0
DEFAULT_REEL_FPS = 30
VIDEO_OVERLAY_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".webm"})


class MediaProbeError(RuntimeError):
    """FFprobe/FFmpeg çalıştırılırken veya video çözümlenirken oluşan hata."""


@dataclass(frozen=True)
class VideoMetadata:
    """Ham videodan okunan temel teknik özellikler."""

    duration_seconds: float
    fps: float
    width: int
    height: int
    has_audio: bool
    video_codec: str
    audio_codec: str | None


def _find_bundled_remotion_tool(tool_name: str, renderer_dir: Path | None = None) -> str | None:
    root = (Path(renderer_dir) if renderer_dir is not None else RENDERER_DIR) / "node_modules" / "@remotion"
    if not root.is_dir():
        return None
    exe_name = f"{tool_name}.exe" if os.name == "nt" else tool_name
    for compositor_dir in sorted(root.glob("compositor-*")):
        candidate = compositor_dir / exe_name
        if candidate.is_file():
            return str(candidate.resolve())
    return None


def find_ffprobe_bin(
    *,
    explicit_bin: str | None = None,
    renderer_dir: Path | None = None,
) -> str | None:
    """Sistem PATH veya Remotion paketli compositor içinden ffprobe yolunu döndürür."""
    if explicit_bin:
        return explicit_bin
    system_bin = shutil.which("ffprobe")
    if system_bin:
        return system_bin
    return _find_bundled_remotion_tool("ffprobe", renderer_dir=renderer_dir)


def find_ffmpeg_bin(
    *,
    explicit_bin: str | None = None,
    renderer_dir: Path | None = None,
) -> str | None:
    """Sistem PATH veya Remotion paketli compositor içinden ffmpeg yolunu döndürür."""
    if explicit_bin:
        return explicit_bin
    system_bin = shutil.which("ffmpeg")
    if system_bin:
        return system_bin
    return _find_bundled_remotion_tool("ffmpeg", renderer_dir=renderer_dir)


def _parse_fps_fraction(raw_rate: str | None) -> float:
    if not raw_rate or not isinstance(raw_rate, str):
        return float(DEFAULT_REEL_FPS)
    cleaned = raw_rate.strip()
    if "/" in cleaned:
        num_str, den_str = cleaned.split("/", 1)
        try:
            num = float(num_str)
            den = float(den_str)
            if den > 0 and num > 0:
                val = num / den
                if math.isfinite(val) and 1.0 <= val <= 120.0:
                    return round(val, 3)
        except ValueError:
            pass
    try:
        val = float(cleaned)
        if math.isfinite(val) and 1.0 <= val <= 120.0:
            return round(val, 3)
    except ValueError:
        pass
    return float(DEFAULT_REEL_FPS)


def probe_video_metadata(
    video_path: Path,
    *,
    ffprobe_bin: str | None = None,
    renderer_dir: Path | None = None,
    timeout_seconds: int = 30,
) -> VideoMetadata:
    """Verilen video dosyasının gerçek süre, FPS, çözünürlük ve ses bilgilerini okur."""
    target = Path(video_path)
    if not target.is_file() or target.stat().st_size == 0:
        raise MediaProbeError(f"Video dosyası bulunamadı veya boş: {target}")

    resolved_ffprobe = find_ffprobe_bin(
        explicit_bin=ffprobe_bin,
        renderer_dir=renderer_dir,
    )
    if not resolved_ffprobe:
        raise MediaProbeError("Video analizi için 'ffprobe' ikilisi bulunamadı.")

    cmd = [
        resolved_ffprobe,
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(target),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise MediaProbeError(f"ffprobe çalıştırılamadı: {exc}") from exc

    if proc.returncode != 0:
        stderr_tail = (proc.stderr or "").strip()[-400:]
        raise MediaProbeError(
            f"ffprobe video çözümlemesi başarısız (kod={proc.returncode}): {stderr_tail}"
        )

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaProbeError(f"ffprobe JSON çıktısı çözümlenemedi: {exc}") from exc

    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams:
        raise MediaProbeError(f"Video dosyasında medya akışı bulunamadı: {target}")

    video_streams = [
        s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"
    ]
    audio_streams = [
        s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"
    ]
    if not video_streams:
        raise MediaProbeError(f"Video dosyasında görüntü akışı bulunamadı: {target}")

    v_stream = video_streams[0]
    a_stream = audio_streams[0] if audio_streams else None

    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    duration_raw = v_stream.get("duration") or fmt.get("duration")
    try:
        duration_sec = float(duration_raw)
    except (TypeError, ValueError) as exc:
        raise MediaProbeError(f"Video süresi okunamadı: {duration_raw!r}") from exc

    if not math.isfinite(duration_sec) or duration_sec <= 0:
        raise MediaProbeError(f"Geçersiz video süresi: {duration_sec!r}")

    fps = _parse_fps_fraction(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate"))
    width = int(v_stream.get("width") or 0)
    height = int(v_stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise MediaProbeError(f"Geçersiz video çözünürlüğü: {width}x{height}")

    return VideoMetadata(
        duration_seconds=round(duration_sec, 3),
        fps=fps,
        width=width,
        height=height,
        has_audio=a_stream is not None,
        video_codec=str(v_stream.get("codec_name") or "").lower(),
        audio_codec=str(a_stream.get("codec_name") or "").lower() if a_stream else None,
    )


def clamp_reel_duration_seconds(
    duration_seconds: float,
    *,
    min_seconds: float = MIN_REEL_DURATION_SECONDS,
    max_seconds: float = MAX_REEL_DURATION_SECONDS,
) -> float:
    """Ham video süresini güvenli Reels sınırları ([3, 90] sn) içine kırpar."""
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        return min_seconds
    return round(max(min_seconds, min(max_seconds, duration_seconds)), 3)


def compute_reel_duration_frames(
    raw_duration_seconds: float,
    *,
    include_outro: bool = True,
    fps: int = DEFAULT_REEL_FPS,
    outro_seconds: float = OUTRO_DURATION_SECONDS,
) -> tuple[int, int, int]:
    """`(main_frames, outro_frames, total_frames)` değerlerini hesaplar."""
    safe_fps = max(1, int(fps))
    clamped_main_sec = clamp_reel_duration_seconds(raw_duration_seconds)
    main_frames = max(1, int(round(clamped_main_sec * safe_fps)))
    outro_frames = max(0, int(round(outro_seconds * safe_fps))) if include_outro else 0
    return main_frames, outro_frames, main_frames + outro_frames


def _write_soft_sine_wav(
    wav_path: Path,
    *,
    duration_seconds: float,
    sample_rate: int = 48000,
    frequency_hz: float = 330.0,
    amplitude: float = 0.04,
) -> Path:
    import struct
    import wave

    total_samples = max(1, int(round(duration_seconds * sample_rate)))
    fade_samples = min(total_samples // 4, int(sample_rate * 0.25))
    frames = bytearray()
    for i in range(total_samples):
        env = 1.0
        if fade_samples > 0:
            if i < fade_samples:
                env = i / fade_samples
            elif i > total_samples - fade_samples:
                env = (total_samples - i) / fade_samples
        sample_val = amplitude * env * math.sin(2.0 * math.pi * frequency_hz * i / sample_rate)
        pcm = max(-32767, min(32767, int(sample_val * 32767)))
        frames.extend(struct.pack("<h", pcm))

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return wav_path


def generate_synthetic_vertical_video(
    output_path: Path,
    *,
    duration_seconds: float = 3.0,
    width: int = 1080,
    height: int = 1920,
    fps: int = DEFAULT_REEL_FPS,
    ffmpeg_bin: str | None = None,
    renderer_dir: Path | None = None,
    timeout_seconds: int = 60,
) -> Path:
    """Örnek prova ve testler için temiz, yerel, sesli dikey MP4 (1080x1920, H.264+AAC) üretir."""
    from PIL import Image, ImageDraw

    target = Path(output_path)
    resolved_ffmpeg = find_ffmpeg_bin(
        explicit_bin=ffmpeg_bin,
        renderer_dir=renderer_dir,
    )
    if not resolved_ffmpeg:
        raise MediaProbeError("Sentetik örnek video üretimi için 'ffmpeg' ikilisi bulunamadı.")

    target.parent.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex[:8]
    tmp_path = target.parent / f".tmp_synth_{token}.mp4"
    tmp_wav = target.parent / f".tmp_synth_{token}.wav"
    safe_duration = clamp_reel_duration_seconds(duration_seconds)
    total_frames = max(1, int(round(safe_duration * fps)))

    # Önce temiz baz arka planı (koyu lacivert stüdyo gradyanı) oluştur
    base_img = Image.new("RGB", (width, height), (7, 26, 82))
    base_draw = ImageDraw.Draw(base_img)
    for y in range(0, height, 4):
        t = y / max(1, height - 1)
        r = int(7 + (14 - 7) * (1 - abs(t - 0.45)))
        g = int(22 + (46 - 22) * (1 - abs(t - 0.45)))
        b = int(68 + (128 - 68) * (1 - abs(t - 0.45)))
        base_draw.rectangle([(0, y), (width, y + 4)], fill=(r, g, b))

    # Yumuşak eğitim/stüdyo ışık çizgileri (merkez yüz bölgesi temiz bırakılır)
    base_draw.ellipse([(width - 420, 120), (width + 200, 740)], outline=(255, 212, 0), width=2)
    base_draw.ellipse([(-220, height - 760), (420, height - 120)], outline=(59, 130, 246), width=2)

    try:
        _write_soft_sine_wav(tmp_wav, duration_seconds=safe_duration)
        cmd = [
            resolved_ffmpeg,
            "-y",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-framerate",
            str(fps),
            "-i",
            "-",
            "-i",
            str(tmp_wav),
            "-shortest",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(tmp_path),
        ]
        stderr_file = target.parent / f".tmp_synth_{token}.log"
        with stderr_file.open("wb") as err_fh:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=err_fh,
            )
            assert proc.stdin is not None
            for idx in range(total_frames):
                phase = idx / max(1, total_frames - 1)
                frame = base_img.copy()
                d = ImageDraw.Draw(frame)
                # Merkezde temiz, yumuşak hareketli ışık bandı ve geometrik vurgu
                y_bar = int(height * 0.34 + 90 * math.sin(2.0 * math.pi * phase))
                d.rounded_rectangle(
                    [(120, y_bar), (width - 120, y_bar + 6)],
                    radius=3,
                    fill=(255, 212, 0),
                )
                cx = int(width * 0.5 + 170 * math.sin(2.0 * math.pi * phase))
                cy = int(height * 0.49)
                d.ellipse(
                    [(cx - 120, cy - 120), (cx + 120, cy + 120)],
                    outline=(147, 197, 253),
                    width=4,
                )
                d.ellipse(
                    [(cx - 56, cy - 56), (cx + 56, cy + 56)],
                    fill=(29, 78, 216),
                )
                bar_w = int((width - 200) * phase)
                if bar_w > 4:
                    d.rectangle(
                        [(100, int(height * 0.62)), (100 + bar_w, int(height * 0.62) + 4)],
                        fill=(255, 255, 255),
                    )
                frame.save(proc.stdin, format="JPEG", quality=88)
            proc.stdin.close()
            ret = proc.wait(timeout=timeout_seconds)
        stderr_bytes = stderr_file.read_bytes() if stderr_file.is_file() else b""
        stderr_file.unlink(missing_ok=True)
    except (subprocess.TimeoutExpired, OSError, BrokenPipeError) as exc:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        if tmp_wav.exists():
            tmp_wav.unlink(missing_ok=True)
        stderr_file_fallback = target.parent / f".tmp_synth_{token}.log"
        detail = ""
        if stderr_file_fallback.is_file():
            detail = stderr_file_fallback.read_text(encoding="utf-8", errors="replace").strip()[-400:]
            stderr_file_fallback.unlink(missing_ok=True)
        raise MediaProbeError(
            f"Sentetik video üretimi çalıştırılamadı: {exc} {detail}".strip()
        ) from exc
    finally:
        if tmp_wav.exists():
            tmp_wav.unlink(missing_ok=True)

    if ret != 0 or not tmp_path.is_file() or tmp_path.stat().st_size == 0:
        stderr_tail = stderr_bytes.decode("utf-8", errors="replace").strip()[-500:]
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise MediaProbeError(
            f"Sentetik video üretimi başarısız (kod={ret}): {stderr_tail}"
        )

    os.replace(tmp_path, target)
    return target
