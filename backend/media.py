"""Decode uploads into one predictable format before serving or analysing them."""

import subprocess
from pathlib import Path

import av
import imageio_ffmpeg

from .config import MAX_SECONDS
from .models import ClipError


def container(header: bytes):
    if header[4:8] == b"ftyp":
        return "mov"
    if header.startswith(b"\x1aE\xdf\xa3"):
        return "matroska"
    raise ClipError("Choose an MP4, MOV or WebM video.")


def ffmpeg(*args, timeout=2 * MAX_SECONDS):
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            *map(str, args),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=timeout,
    )


def normalize(folder: Path):
    """Cap decoded length even for MediaRecorder blobs without duration metadata."""
    source = folder / "upload"
    clip = folder / "clip.mp4"
    with source.open("rb") as f:
        fmt = container(f.read(16))
    try:
        ffmpeg(
            "-protocol_whitelist",
            "file",
            "-f",
            fmt,
            "-max_pixels",
            "10000000",
            "-threads",
            2,
            "-i",
            source,
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-t",
            MAX_SECONDS + 1,
            "-vf",
            "fps=24,scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
            "-c:v",
            "libx264",
            "-threads",
            2,
            "-preset",
            "veryfast",
            "-crf",
            23,
            "-pix_fmt",
            "yuv420p",
            "-maxrate",
            "4500k",
            "-bufsize",
            "9M",
            "-c:a",
            "aac",
            "-ar",
            16000,
            "-ac",
            1,
            "-movflags",
            "+faststart",
            clip,
        )
        with av.open(str(clip)) as video:
            duration = (video.duration or 0) / av.time_base
            if not video.streams.video or duration < 0.4:
                raise ClipError("No usable video. Record at least half a second.")
            if duration > MAX_SECONDS + 0.02:
                raise ClipError(
                    f"This clip is longer than {MAX_SECONDS // 60} minutes. Trim it and try again."
                )
            has_audio = bool(video.streams.audio)
        ffmpeg(
            "-i",
            clip,
            "-vf",
            "fps=1:start_time=0:round=up,scale=512:512:force_original_aspect_ratio=decrease",
            "-q:v",
            3,
            "-threads",
            1,
            "-start_number",
            0,
            folder / "frame_%03d.jpg",
        )
        if not (folder / "frame_000.jpg").is_file():
            raise ClipError("We could not extract any frames from the video.")
        return round(min(duration, MAX_SECONDS), 3), has_audio
    except (subprocess.SubprocessError, av.FFmpegError) as exc:
        raise ClipError(
            "This video could not be decoded. Try a shorter MP4 in H.264 format."
        ) from exc
    finally:
        source.unlink(missing_ok=True)
