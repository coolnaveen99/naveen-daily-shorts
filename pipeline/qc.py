"""Reject a file before it spends YouTube upload quota."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path


class MediaQcError(RuntimeError):
    """The media file is missing, tiny, silent, or the wrong length."""


def assert_media_ok(path: Path, *, min_seconds: float = 3.0, max_seconds: float = 30 * 60) -> float:
    if not path.is_file():
        raise MediaQcError(f"missing file: {path}")
    size = path.stat().st_size
    if size < 20_000:
        raise MediaQcError(f"{path.name} is only {size} bytes")
    try:
        raw = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration:stream=codec_type", "-of", "json", str(path),
            ],
            text=True,
        )
        info = json.loads(raw)
    except (subprocess.CalledProcessError, json.JSONDecodeError, OSError) as exc:
        raise MediaQcError(f"ffprobe failed for {path.name}") from exc
    kinds = {s.get("codec_type") for s in (info.get("streams") or [])}
    if "video" not in kinds or "audio" not in kinds:
        raise MediaQcError(f"{path.name} needs both a video and an audio stream")
    try:
        dur = float((info.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError) as exc:
        raise MediaQcError("duration unreadable") from exc
    if dur < min_seconds or dur > max_seconds:
        raise MediaQcError(
            f"{path.name} duration {dur:.2f}s is outside {min_seconds:.0f}-{max_seconds:.0f}s"
        )
    mean, peak = _audio_levels(path)
    if mean is None or peak is None:
        raise MediaQcError(f"{path.name} loudness could not be measured")
    if mean < -38:
        raise MediaQcError(f"{path.name} mean loudness {mean:.1f} dB is too quiet")
    if peak > -0.1:
        raise MediaQcError(f"{path.name} peak {peak:.1f} dB is clipping")
    return dur


def _audio_levels(path: Path) -> tuple[float | None, float | None]:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    text = proc.stderr or ""
    mean = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", text)
    peak = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", text)
    return (float(mean.group(1)) if mean else None, float(peak.group(1)) if peak else None)
