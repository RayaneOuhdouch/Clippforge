"""Optional source video acquisition using yt-dlp for authorized YouTube videos.

Safe execution using subprocess argument list (no shell injection).
Verifies output with ffprobe and registers into JobStore.
"""
from __future__ import annotations

import logging
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .ffmpeg_tools import FFmpegError, FFMPEG_EXE, probe
from .youtube import YouTubeURLError, parse_youtube_url, video_id_from_url

logger = logging.getLogger("clipforge.acquisition")

# Maximum wall-clock time to spend on a single acquisition attempt.
#
# This value was 240 s, which was the *reported* symptom of the "stuck at 94%"
# bug.  Diagnostics proved that assumption wrong in an important way: yt-dlp did
# NOT hang and did NOT fail — it completed with exit code 0, but needed 410.8 s
# because the selector resolved to a *progressive https* stream that YouTube
# throttles to ~48 KiB/s.  The 240 s cap was killing a download that was about
# to succeed, and the UI showed a frozen ~94% while it crawled.
#
# The real fix is below (prefer HLS/m3u8 + concurrent fragments, which measured
# 160-245 KiB/s and finished the same video in ~200 s).  The budget is still
# raised to 900 s so a genuinely slow/long video degrades gracefully instead of
# being killed mid-download — but with the fast selector the happy path is
# ~200 s, so users rarely approach the ceiling.
ACQUISITION_TIMEOUT_SECONDS = 900  # 15 minutes (safety ceiling, not the norm)

# yt-dlp format selector — ROOT CAUSE of the "stuck at 94% / never finishes" bug.
#
# The previous selector
#   bv*[height<=1080][tbr<=4000][ext=mp4]+ba[ext=m4a]/...
# resolved to format 399 — a 1080p AV01 *progressive https* stream
# (20.99 MiB).  Measured evidence for this exact URL:
#
#   stream                    protocol   MiB     KiB/s   ETA
#   399 1080p av01            https      20.99    48.3    445 s   <- was selected
#   136 720p avc1             https      20.06    53.2    386 s
#   609 720p vp9              m3u8/HLS   ~19.7    ~200     ~160 s
#   232 720p avc1             m3u8/HLS   39.10   245.4    163 s
#   605 360p vp9              m3u8/HLS   18.34   159.5    118 s
#
# YouTube throttles the progressive https path to ~48 KiB/s, so 399+140 took
# 410.8 s and was killed by the old 240 s timeout.  HLS/m3u8 streams are served
# as many small fragments and are NOT throttled the same way (3.4-5x faster),
# which is what makes them the preferred choice here.
#
# Order matters:
#   1. HLS/m3u8 up to 720p  — fast, unthrottled, plenty for highlight clips.
#   2. HLS/m3u8 up to 1080p — if a video has no <=720p HLS renditions.
#   3. Progressive mp4 up to 1080p — last resort for videos with no HLS at all
#      (slower, but still correct; the raised timeout covers it).
#   +ba keeps the separate audio stream; ffmpeg merges it into one MP4.
# 720p is a deliberate ceiling: ClipForge produces short vertical highlight
# clips and never upscales, so 1080p source only adds download time.
YTDLP_FORMAT = (
    # --- Preferred: HLS/m3u8 (fast, unthrottled, fragment-parallel) --------
    "bv*[height<=720][tbr<=3000][protocol^=m3u8]+ba[protocol^=m3u8]/"
    "bv*[height<=720][tbr<=3000][protocol^=m3u8]+ba/"
    "bv*[height<=720][tbr<=3000][protocol^=m3u8]+ba[ext=m4a]/"
    "bv*[height<=1080][tbr<=4000][protocol^=m3u8]+ba[protocol^=m3u8]/"
    "bv*[height<=1080][tbr<=4000][protocol^=m3u8]+ba/"
    # --- Fallback: progressive https (slower, only when no HLS exists) -----
    "bv*[height<=720][ext=mp4]+ba[ext=m4a]/"
    "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/"
    "bv*[height<=1080]+ba/"
    "bv*+ba/"
    "b[ext=mp4]/b"
)

# Parallel fragment downloads.  HLS/m3u8 media is split into many small
# fragments; downloading them concurrently opens several connections at once
# and is the main reason the measured throughput jumps from ~48 KiB/s to
# 160-245 KiB/s.  Ignored by yt-dlp for non-fragmented (progressive) streams,
# so it is safe to pass unconditionally.
YTDLP_CONCURRENT_FRAGMENTS = "8"

# Stall watchdog: if the output directory gains no new bytes for this long, the
# download is wedged and we abort with a clear error.
#
# This is the direct fix for "no visible completion or error".  Diagnostics
# reproduced yt-dlp parking on one HLS fragment indefinitely — the merged file
# was already complete on disk, yet the process emitted nothing further for
# 860 s until the old wall-clock deadline killed it.  During all that time the
# UI showed a single frozen stage, which is indistinguishable from a hang.
#
# 120 s is comfortably above the slowest *healthy* throughput measured for this
# video (~48 KiB/s on the throttled progressive path moves ~5.7 MB in 120 s),
# so a real download never trips it; only a genuinely dead connection does.
STALL_SECONDS = 120


# Matches yt-dlp's machine-readable progress line, e.g.
#   [download]  45.3% of ~  123.45MiB at    2.10MiB/s ETA 00:37
_PROGRESS_RE = re.compile(r"\[download\]\s+([\d.]+)%")


class AcquisitionError(RuntimeError):
    """Raised when source video acquisition fails."""

    def __init__(self, message: str, user_message: Optional[str] = None):
        super().__init__(message)
        self.user_message = user_message or message


def _locate_ytdlp() -> List[str]:
    """Return the yt-dlp command prefix: prefer C:\\ytdl\\yt-dlp.exe if present."""
    standalone_ytdl = Path(r"C:\ytdl\yt-dlp.exe")
    if standalone_ytdl.is_file():
        return [str(standalone_ytdl)]
    return [sys.executable, "-m", "yt_dlp"]


def _kill_process_tree(proc: "subprocess.Popen") -> None:
    """Best-effort termination of a yt-dlp process *and* its children.

    On Windows subprocess.run(timeout=…) only terminates the direct child and
    can leave an orphaned yt-dlp.exe / ffmpeg.exe running, holding file handles
    and continuing to write into the output directory.  taskkill /T kills the
    whole tree, which is what we need here.
    """
    if proc.poll() is not None:
        return
    try:
        proc.kill()
    except Exception:  # noqa: BLE001 - already dead / permission edge cases
        pass
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except Exception:  # noqa: BLE001
        pass


def acquire_youtube_source(
    url: str,
    output_dir: Path,
    progress_callback: Optional[Callable[[str], None]] = None,
    max_duration_seconds: int = 7200,  # 2 hours default safety cap
    max_filesize_mb: int = 2048,        # 2 GB default safety cap
) -> tuple[Path, dict]:
    """Acquires a video using yt-dlp and returns (file_path, probe_metadata).

    Uses argument list execution without shell interpolation.
    Passes --ffmpeg-location so yt-dlp can merge separate audio/video streams.
    """
    try:
        canonical_url = parse_youtube_url(url)
        video_id = video_id_from_url(canonical_url)
    except YouTubeURLError as exc:
        raise AcquisitionError(str(exc), user_message=str(exc)) from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    out_template = str(output_dir / f"{video_id}.%(ext)s")

    def note(msg: str) -> None:
        if progress_callback:
            progress_callback(msg)

    note("Preparing source media acquisition with yt-dlp\u2026")

    # Locate yt-dlp executable: prefer C:\ytdl\yt-dlp.exe if present, else
    # sys.executable -m yt_dlp.
    base_cmd = _locate_ytdlp()

    # Resolve the FFmpeg directory from the known executable path so yt-dlp
    # can use it to merge separate video+audio streams into a single MP4.
    # Without --ffmpeg-location, yt-dlp cannot find ffmpeg when it is not on
    # the backend process's PATH, and produces video-only .fNNN.mp4 partials.
    ffmpeg_path = Path(FFMPEG_EXE)
    ffmpeg_dir = str(ffmpeg_path.parent) if ffmpeg_path.is_file() else ""

    cmd = base_cmd.copy()

    # Inject --ffmpeg-location only when we have a resolved directory.
    if ffmpeg_dir:
        cmd += ["--ffmpeg-location", ffmpeg_dir]

    cmd += [
        "--no-playlist",
        "--no-part",
        "--retries", "3",
        "--socket-timeout", "30",
        "-f", YTDLP_FORMAT,
        # Download HLS/DASH fragments in parallel.  This is the single biggest
        # throughput win measured during diagnosis (48 KiB/s -> 160-245 KiB/s)
        # and is what keeps the acquisition inside its time budget.
        "--concurrent-fragments", YTDLP_CONCURRENT_FRAGMENTS,
        "--merge-output-format", "mp4",
        "--max-filesize", f"{max_filesize_mb}m",
        # --newline + a terse progress template give us clean, machine-readable
        # progress lines to surface real download % in the UI instead of a
        # frozen 94%.
        "--newline",
        "--progress-template",
        "download:[download] %(progress._percent_str)s",
        "-o", out_template,
        canonical_url,
    ]

    logger.info(
        "Executing yt-dlp acquisition for video %s (timeout=%ss)",
        video_id, ACQUISITION_TIMEOUT_SECONDS,
    )
    note("Acquiring source video (this may take a few minutes)\u2026")

    # ---------------------------------------------------------------------------
    # Run yt-dlp with a hard, reliably-enforced timeout and live progress.
    #
    # We use Popen + selectors rather than subprocess.run(timeout=…) so we can
    # (a) reliably kill the whole process tree on timeout (subprocess.run leaves
    #     orphaned yt-dlp/ffmpeg processes on Windows) and (b) decode the pipe
    #     as UTF-8.  text=True would otherwise use the Windows ANSI codepage
    #     (cp1252 here) and raise UnicodeDecodeError on titles such as
    #     "Şahidim (Eypio) - Yeraltı".
    # ---------------------------------------------------------------------------
    # -----------------------------------------------------------------------
    # Progress reporting.
    #
    # yt-dlp downloads the video and audio streams SEQUENTIALLY and restarts the
    # percentage for each one (video 0%->100%, then audio 0%->100%).  Feeding
    # that raw percentage straight to the UI makes the progress bar visibly run
    # BACKWARDS partway through (observed: 100% -> 62%).
    #
    # So we convert it into a single monotonic 0-100% figure that spans the
    # whole acquisition, assuming the common video+audio case (2 streams):
    #   stream 1 (video) -> 0..50%
    #   stream 2 (audio) -> 50..99%
    # A single progressive stream simply stops at ~50% and is then carried to
    # completion by the merge/validate notes below.  Either way the value never
    # decreases, which is what stops the bar from jittering or freezing.
    # -----------------------------------------------------------------------
    _prog = {"streams_done": 0, "last_raw": -1, "last_overall": -1,
             "postprocessing": False}

    def _consume(line: str) -> None:
        # Once yt-dlp hands off to ffmpeg it stops downloading and spends time
        # remuxing/merging, so bytes-on-disk can sit still for a while.  The
        # stall watchdog must not fire during that phase.
        if "[Merger]" in line or "[Fixup" in line or "[Metadata]" in line:
            _prog["postprocessing"] = True

        # "[download] Destination: …" marks the start of a new stream, which
        # means the previous stream just finished.
        if "[download] Destination:" in line:
            if _prog["last_raw"] >= 0:
                _prog["streams_done"] += 1
            _prog["last_raw"] = -1
            n = _prog["streams_done"] + 1
            note(f"Downloading source video… (stream {n})")
            return

        match = _PROGRESS_RE.search(line)
        if not match:
            return
        try:
            pct = int(float(match.group(1)))
        except ValueError:
            return
        _prog["last_raw"] = pct

        overall = min(99, int((_prog["streams_done"] * 100 + pct) / 2))
        if overall <= _prog["last_overall"]:
            return  # never report a value that moves backwards
        _prog["last_overall"] = overall
        # Surface real download % so the UI moves instead of freezing at 94%.
        note(f"Downloading source video… {overall}%")

    stdout_buf: List[str] = []
    stderr_tail: List[str] = []

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        raise AcquisitionError(
            f"Failed to run yt-dlp: {exc}",
            user_message=(
                "The download tool could not start. Check that yt-dlp is installed "
                "and try again, or upload your authorized source file."
            ),
        ) from exc

    # Drain stdout/stderr in background threads.  select() is unreliable on
    # Windows for pipe handles (SelectSelector supports sockets only), so reader
    # threads + a deadline are the portable way to stream progress and enforce a
    # hard timeout without deadlocking on a full pipe buffer.
    out_q: "queue.Queue[Optional[str]]" = queue.Queue()
    err_q: "queue.Queue[Optional[str]]" = queue.Queue()

    # A distinct EOF marker.  The reader threads used to put None to signal EOF,
    # but the wait loop below also uses None to mean "no line arrived within the
    # timeout".  A dedicated sentinel keeps those two cases unambiguous.
    EOF_SENTINEL = object()

    def _reader(stream, q: "queue.Queue[Optional[str]]") -> None:
        try:
            for line in iter(stream.readline, ""):
                q.put(line)
        finally:
            q.put(EOF_SENTINEL)  # EOF sentinel

    t_out = threading.Thread(target=_reader, args=(proc.stdout, out_q), daemon=True)
    t_err = threading.Thread(target=_reader, args=(proc.stderr, err_q), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + ACQUISITION_TIMEOUT_SECONDS
    timed_out = False
    open_streams = 2
    # Heartbeat: emit a note at least every ~12 s even when yt-dlp is silent
    # (e.g. while it is extracting the player data, or merging with ffmpeg).
    # Without this the UI can sit on one stage for a minute with no visible
    # change, which is exactly what reads as "stuck at 94%".
    start_time = time.monotonic()
    last_beat = start_time

    # -----------------------------------------------------------------------
    # STALL DETECTION — the missing piece behind "no visible completion or
    # error".
    #
    # Diagnosis showed yt-dlp does not always fail loudly.  It can sit on a
    # single HLS fragment making ZERO progress indefinitely (reproduced: the
    # merged output was already on disk, yet the process produced no further
    # output for 860 s until the deadline killed it).  yt-dlp's own
    # --socket-timeout only covers a dead socket, not an open connection that
    # simply stops delivering bytes, so a wall-clock deadline was the only
    # thing bounding the wait — and it bounded it to *minutes* of silence.
    #
    # So we watch the output directory directly: if the number of bytes on disk
    # stops growing for STALL_SECONDS, the download is wedged and we fail fast
    # with a clear, actionable message instead of hanging.
    # -----------------------------------------------------------------------
    def _bytes_on_disk() -> int:
        total = 0
        try:
            for f in output_dir.glob(f"{video_id}*"):
                try:
                    total += f.stat().st_size
                except OSError:
                    pass
        except OSError:
            pass
        return total

    last_bytes = _bytes_on_disk()
    last_growth = time.monotonic()
    stalled = False

    while open_streams:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        try:
            line = out_q.get(timeout=min(0.5, max(0.05, remaining)))
        except queue.Empty:
            line = None
        now = time.monotonic()
        if now - last_beat >= 12.0:
            last_beat = now
            shown = _prog["last_overall"]
            suffix = f" ({shown}%)" if shown > 0 else ""
            note(f"Acquiring source video… {int(now - start_time)}s elapsed{suffix}")
        # Sample output growth a few times a second-ish (this loop spins at
        # <=0.5 s), which is frequent enough to detect a stall promptly.
        # Skipped while yt-dlp is merging with ffmpeg (see _consume), because
        # the merge legitimately makes no download progress for a while.
        if not _prog["postprocessing"] and now - last_growth >= 1.0:
            current = _bytes_on_disk()
            if current != last_bytes:
                last_bytes = current
                last_growth = now
            elif now - last_growth >= STALL_SECONDS:
                stalled = True
                logger.warning(
                    "yt-dlp acquisition stalled: no new bytes for %.0fs "
                    "(%d bytes on disk)", STALL_SECONDS, current,
                )
                break
        if line is None:
            continue
        if line is EOF_SENTINEL:
            open_streams -= 1
        else:
            _consume(line)
            stdout_buf.append(line)
        # Opportunistically drain stderr so its pipe never fills up.
        while True:
            try:
                eline = err_q.get_nowait()
            except queue.Empty:
                break
            if eline is EOF_SENTINEL:
                open_streams -= 1
                continue
            stderr_tail.append(eline.rstrip("\n"))
            if len(stderr_tail) > 200:
                stderr_tail.pop(0)
            # Surface retry/network warnings as visible progress so a slow or
            # flaky connection explains itself instead of looking frozen.
            if "Retrying" in eline or "Got error" in eline:
                note("Download interrupted — retrying…")

    # Drain any remaining buffered stderr lines (best effort).
    while True:
        try:
            eline = err_q.get_nowait()
        except queue.Empty:
            break
        if eline is EOF_SENTINEL or eline is None:
            continue
        stderr_tail.append(eline.rstrip("\n"))

    if timed_out or stalled or proc.poll() is None:
        _kill_process_tree(proc)
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass
    t_out.join(timeout=5)
    t_err.join(timeout=5)

    if stalled:
        # A wedged connection is retryable, so say so explicitly instead of
        # leaving the user staring at a stage that never changes.
        raise AcquisitionError(
            f"Source video download stalled: no new data for {STALL_SECONDS}s "
            f"after {time.monotonic() - start_time:.0f}s.",
            user_message=(
                "The download stopped making progress and was cancelled. "
                "Please retry, or upload your authorized source file directly."
            ),
        )

    if timed_out:
        raise AcquisitionError(
            f"Source video download timed out after {ACQUISITION_TIMEOUT_SECONDS} seconds.",
            user_message=(
                f"Source acquisition timed out after {ACQUISITION_TIMEOUT_SECONDS // 60} minutes. "
                "The video may be very long or the network slow. Please retry or "
                "upload your authorized source file."
            ),
        )

    returncode = proc.returncode
    stderr_text = "\n".join(stderr_tail[-80:])
    stdout_text = "".join(stdout_buf)

    if returncode != 0:
        err = stderr_text or stdout_text or "Unknown error"
        logger.warning("yt-dlp returned code %d: %.2000s", returncode, err)
        err_lower = err.lower()
        if "private video" in err_lower or "sign in" in err_lower or "login" in err_lower:
            user_msg = "This video is restricted or private. Please provide an authorized local source file."
        elif "video unavailable" in err_lower or "http error 404" in err_lower:
            user_msg = "This YouTube video is unavailable. Please check the URL or upload your source file."
        elif "drm" in err_lower or "copyright" in err_lower or "403" in err_lower:
            user_msg = "Access restricted on this video. Please upload your authorized source file directly."
        elif any(term in err_lower for term in ("timed out", "timeout", "network", "connection")):
            user_msg = (
                "A network error prevented source acquisition. Please retry "
                "or upload your authorized source file."
            )
        elif "file is larger than max-filesize" in err_lower or "exceeds" in err_lower:
            user_msg = (
                f"Video file exceeds the {max_filesize_mb} MB download limit. "
                "Upload your authorized source file directly."
            )
        else:
            first_err_line = next(
                (line.strip() for line in err.splitlines() if "ERROR:" in line),
                "Download could not be completed.",
            )
            user_msg = f"Automatic download failed ({first_err_line}). Please upload the video file directly."
        raise AcquisitionError(err, user_message=user_msg)

    # Distinct, explicit stage messages.  The download finishing is a real state
    # change the UI must show, otherwise the bar sits at its last value with no
    # explanation — the other half of the "frozen at 94%" illusion.
    note("Download complete. Merging audio and video…")
    logger.info(
        "yt-dlp acquisition for video %s finished (exit 0) in %.1fs",
        video_id, time.monotonic() - start_time,
    )

    # ---------------------------------------------------------------------------
    # Locate downloaded file.
    # yt-dlp produces format-numbered partial files (e.g. videoId.f401.mp4)
    # when it downloads streams separately before merging.  The fully merged
    # output has no format number (e.g. videoId.mp4).  Prefer merged files.
    # ---------------------------------------------------------------------------
    video_extensions = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".ts"}

    def _is_format_numbered(p: Path) -> bool:
        """True for yt-dlp format-numbered partials like videoId.f401.mp4."""
        parts = p.stem.split(".")
        return len(parts) >= 2 and parts[-1].startswith("f") and parts[-1][1:].isdigit()

    all_files = [
        f
        for f in output_dir.glob(f"{video_id}.*")
        if f.is_file()
        and f.suffix.lower() in video_extensions
        and f.stat().st_size > 0
        and not f.name.endswith((".part", ".ytdl"))
    ]

    # Prefer merged (no format number) over unmerged format-numbered streams.
    merged = [f for f in all_files if not _is_format_numbered(f)]
    candidates = merged if merged else [f for f in all_files if _is_format_numbered(f)]

    if not candidates:
        raise AcquisitionError(
            "yt-dlp exited successfully but no nonempty video file was produced.",
            user_message=(
                "The download completed without producing a usable video. "
                "Please upload your authorized source file."
            ),
        )

    # Among candidates, prefer the largest merged MP4.
    target_file = next(
        (f for f in candidates if f.suffix.lower() == ".mp4"),
        max(candidates, key=lambda f: f.stat().st_size),
    )

    note("Validating downloaded video with ffprobe\u2026")
    try:
        meta = probe(target_file)
    except (FFmpegError, OSError, ValueError) as exc:
        target_file.unlink(missing_ok=True)
        raise AcquisitionError(
            f"Downloaded file failed ffprobe validation: {exc}",
            user_message=(
                "The acquired file could not be read as a video. "
                "Please upload your authorized source file instead."
            ),
        ) from exc

    dur = meta.get("duration_seconds", 0)
    if (
        dur <= 0
        or not meta.get("video_codec")
        or not meta.get("width")
        or not meta.get("height")
    ):
        target_file.unlink(missing_ok=True)
        raise AcquisitionError(
            "ffprobe did not find a valid video stream and duration.",
            user_message=(
                "The acquired file has no readable video stream. "
                "Please upload your authorized source file instead."
            ),
        )

    # Validate that the file has an audio stream.  A video-only format-numbered
    # stream (e.g. videoId.f401.mp4) passes the video check but has no audio —
    # this means the FFmpeg merge step failed silently.
    if not meta.get("audio_codec"):
        target_file.unlink(missing_ok=True)
        raise AcquisitionError(
            f"Acquired file '{target_file.name}' has no audio stream "
            f"(video-only unmerged stream). ffmpeg_dir used: '{ffmpeg_dir}'.",
            user_message=(
                "The acquired video has no audio track — the stream merge step failed. "
                "Please upload your authorized source file instead."
            ),
        )

    if dur > max_duration_seconds:
        logger.warning("Video duration %s exceeds cap %s", dur, max_duration_seconds)

    note("Source video acquired and verified successfully.")
    return target_file, meta
