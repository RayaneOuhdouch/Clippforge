"""FFmpeg helpers: probing and trimming.

Trimming supports:
  * fast stream-copy mode (-ss before -i, keyframe aligned, no re-encode)
  * precise re-encode mode (exact frame boundaries)
  * optional 9:16 vertical output for TikTok (crop/pad, NEVER upscales)
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path


class FFmpegError(RuntimeError):
    pass


def _find_tool(name: str) -> str:
    """Resolve ffmpeg/ffprobe from PATH or common install locations.

    Handles winget (Gyan.FFmpeg), chocolatey and manual installs even when
    the current shell's PATH was not refreshed after installation.
    """
    import glob
    import os
    import shutil

    found = shutil.which(name)
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA", "")
    progfiles = os.environ.get("ProgramFiles", "")
    patterns = [
        os.path.join(local, "Microsoft", "WinGet", "Packages",
                     "Gyan.FFmpeg*", "**", "bin", f"{name}.exe"),
        os.path.join(progfiles, "ffmpeg*", "bin", f"{name}.exe"),
        os.path.join("C:" + os.sep, "ffmpeg", "bin", f"{name}.exe"),
        os.path.join("C:" + os.sep, "ProgramData", "chocolatey", "lib",
                     "ffmpeg", "tools", "**", "bin", f"{name}.exe"),
    ]
    for pattern in patterns:
        if not pattern or not os.path.isabs(pattern.split("*")[0] or pattern):
            continue
        matches = glob.glob(pattern, recursive=True)
        if matches:
            return matches[0]
    return name  # fall back: subprocess will raise a clear FileNotFoundError


FFMPEG_EXE = _find_tool("ffmpeg")
FFPROBE_EXE = _find_tool("ffprobe")


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    if cmd[0] == "ffmpeg":
        cmd[0] = FFMPEG_EXE
    elif cmd[0] == "ffprobe":
        cmd[0] = FFPROBE_EXE
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise FFmpegError(
            f"{Path(cmd[0]).name} failed (exit {proc.returncode}):\n"
            f"{(proc.stderr or '')[-2000:]}"
        )
    return proc


def probe(path: str | Path) -> dict:
    """Return ffprobe metadata: duration, width, height, fps, codec info."""
    proc = _run(
        [
            "ffprobe",
            "-v", "error",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {})
    duration = float(fmt.get("duration", 0) or 0)
    width = height = 0
    fps = 0.0
    vcodec = acodec = ""
    for st in data.get("streams", []):
        if st.get("codec_type") == "video" and not vcodec:
            vcodec = st.get("codec_name", "")
            width = int(st.get("width", 0) or 0)
            height = int(st.get("height", 0) or 0)
            rate = st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1"
            try:
                num, den = rate.split("/")
                if float(den) != 0:
                    fps = float(num) / float(den)
            except (ValueError, ZeroDivisionError):
                fps = 0.0
        elif st.get("codec_type") == "audio" and not acodec:
            acodec = st.get("codec_name", "")
    return {
        "duration_seconds": duration,
        "width": width,
        "height": height,
        "fps": fps,
        "video_codec": vcodec,
        "audio_codec": acodec,
    }


def _reencode_cmd(src: str, out: str, start: float, duration: float, vertical: bool) -> list[str]:
    cmd = [
        "ffmpeg", "-y",
        "-ss", f"{start:.3f}", "-i", src, "-t", f"{duration:.3f}",
        "-map", "0:v:0?", "-map", "0:a:0?",
    ]
    if vertical:
        cmd.extend(["-vf", "crop=ih*9/16:ih,scale='min(1080,iw)':-2"])
    cmd.extend([
        "-c:v", "libx264", "-crf", "18", "-preset", "medium",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        out,
    ])
    return cmd


def trim_clip(
    source: str | Path,
    start: float,
    end: float,
    out_path: str | Path,
    *,
    precise: bool = False,
    vertical: bool = False,
) -> dict:
    """Trim [start, end) from source into out_path.

    precise=False -> stream copy when possible (fast, keyframe aligned).
    precise=True  -> re-encode for exact frame boundaries.
    vertical=True -> 9:16 crop/scale at source resolution; never upscales.
    """
    import logging
    logger = logging.getLogger("clipforge")

    src = str(source)
    out = str(out_path)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    duration = max(0.1, end - start)
    mode = "reencode" if (precise or vertical) else "copy"

    if mode == "copy":
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{start:.3f}", "-i", src, "-t", f"{duration:.3f}",
            "-map", "0:v:0?", "-map", "0:a:0?",
            "-c", "copy",
            "-avoid_negative_ts", "make_zero",
            "-movflags", "+faststart",
            out,
        ]
        try:
            _run(cmd)
        except FFmpegError as exc:
            logger.warning(
                "Fast trim failed (%s), retrying once with precise re-encode...",
                exc,
            )
            mode = "reencode"
            _run(_reencode_cmd(src, out, start, duration, vertical))
    else:
        _run(_reencode_cmd(src, out, start, duration, vertical))

    out_meta = probe(out)
    return {
        "mode": mode,
        "width": out_meta["width"],
        "height": out_meta["height"],
        "duration_seconds": out_meta["duration_seconds"] or duration,
        "size_bytes": Path(out).stat().st_size,
    }


def extract_frame(
    source: str | Path, at_seconds: float, out_path: str | Path
) -> None:
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            "ffmpeg", "-y",
            "-ss", f"{max(0.0, at_seconds):.3f}",
            "-i", str(source),
            "-frames:v", "1",
            "-q:v", "3",
            str(out_path),
        ]
    )