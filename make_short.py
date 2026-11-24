#!/usr/bin/env python3
"""Render a vertical YouTube Short from a JSON script.

Usage:
  python make_short.py tests/sample_short.json

The JSON must include a voiceover `script` and a `scenes` list. Optional
`topic` selects a colour theme from themes.json (default: TECH).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pipeline.images import is_text_heavy_image, prepare_cover, soften_text_background

ROOT = Path(__file__).resolve().parent
DEFAULT_THEMES = ROOT / "themes.json"
DEFAULT_OUT = ROOT / "out"
DEFAULT_WORK = ROOT / "work"
DEFAULT_VOICE_PATH = ROOT / "voices" / "en_US-lessac-medium.onnx"
DEFAULT_LOGO = ROOT / "assets" / "logo.jpg"
VENV_BIN = ROOT / ".venv" / "bin"
PIPER_BIN = VENV_BIN / "piper"
WHISPER_DIR = ROOT / "work" / "whisper"

WIDTH, HEIGHT = 1080, 1920
OVERSIZE = 1.18
FPS = 30

# YouTube Shorts on-screen overlay. Keep ALL text and branding out of:
#   top 15%    (y < 288)   Shorts header / close / search / title
#   right 15%  (x > 918)   like, comment, share, remix
#   bottom 25% (y > 1440)  title, channel, share bar, nav
# Headlines and cards live in y 460–1080.
# Image credit sits in a single pill around y 1090.
# 'NAVEEN DAILY' lower-third and burned-in captions live in y 1150–1350.
SAFE_X0 = 108
SAFE_X1 = 918
SAFE_Y0 = 288
SAFE_Y1 = 1440
SAFE_W = SAFE_X1 - SAFE_X0  # 810
CONTENT_Y0 = 460   # below the top logo
CONTENT_Y1 = 1080
CREDIT_Y = 1090
LOWER_THIRD_Y = 1150
CAPTION_TOP = 1230
CAPTION_BOTTOM = 1350

def _first_existing(*paths: Path) -> Path | None:
    for path in paths:
        if path.exists():
            return path
    return None


def _resolve_font_dir() -> Path:
    return _first_existing(
        ROOT / "fonts" / "Poppins",
        Path("/usr/share/fonts/truetype/sand-box/google/Poppins"),
        Path("/usr/share/fonts/truetype/poppins"),
        Path("/usr/share/fonts/truetype/google/Poppins"),
    ) or (ROOT / "fonts" / "Poppins")


FONT_DIR = _resolve_font_dir()
FONTS = {
    "black": FONT_DIR / "Poppins-Black.ttf",
    "extrabold": FONT_DIR / "Poppins-ExtraBold.ttf",
    "bold": FONT_DIR / "Poppins-Bold.ttf",
    "semibold": FONT_DIR / "Poppins-SemiBold.ttf",
    "regular": FONT_DIR / "Poppins-Regular.ttf",
}
FALLBACK_FONT = _first_existing(
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    FONTS["bold"],
    FONTS["regular"],
) or Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")

MONO_FONT = _first_existing(
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
)

TRANSITION = 0.35  # seconds of cross-fade between scenes
END_PAD = 0.40     # seconds of hold after the last word
DEFAULT_VOICE = {
    "engine": "edge-tts",
    "name": "en-IN-NeerjaExpressiveNeural",
    "fallback": "en-IN-NeerjaNeural",
    "rate": "+15%",
}
TTS_ENGINE = "edge-tts en-IN-NeerjaExpressiveNeural"

NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "fifty": "50", "hundred": "100",
}
SPELLING = {
    "license": "licence",
    "center": "centre",
    "colors": "colours",
    "favor": "favour",
    "openai": "open ai",
}
# Whisper often slightly misspells proper names.
ALIASES = {
    "naveen": {"navine", "navin", "naveene"},
    "olala": {"alala", "lala"},
    "why": {"quiet"},
}


# ---------------------------------------------------------------------------
# Colour / font helpers
# ---------------------------------------------------------------------------

def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.strip().lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def rgba(value: str, alpha: int) -> tuple[int, int, int, int]:
    r, g, b = hex_to_rgb(value)
    return (r, g, b, max(0, min(255, alpha)))


def luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = [c / 255 for c in rgb]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ink(bg_hex: str) -> str:
    return "#111111" if luminance(hex_to_rgb(bg_hex)) >= 0.55 else "#FFFFFF"


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 3 * t * t - 2 * t * t * t


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    path = FONTS.get(weight, FONTS["bold"])
    if not path.exists():
        path = FALLBACK_FONT
    return ImageFont.truetype(str(path), size=size)


def mono_font(size: int) -> ImageFont.FreeTypeFont:
    if MONO_FONT is None:
        return font("semibold", size)
    return ImageFont.truetype(str(MONO_FONT), size=size)


def text_size(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont) -> tuple[int, int]:
    x0, y0, x1, y1 = draw.textbbox((0, 0), text, font=fnt)
    return x1 - x0, y1 - y0


def wrap_text(text: str, fnt: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """Wrap `text` so each line fits inside max_width pixels."""
    dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        trial = f"{current} {word}"
        w, _ = text_size(dummy, trial, fnt)
        if w <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    # If a single word is wider than max_width, leave it; caller should pick a smaller font.
    return lines


def fit_wrapped(text: str, weight: str, max_width: int, max_size: int, min_size: int, max_lines: int = 5) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
    for size in range(max_size, min_size - 1, -2):
        fnt = font(weight, size)
        lines = wrap_text(text, fnt, max_width)
        if len(lines) <= max_lines:
            dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
            if all(text_size(dummy, line, fnt)[0] <= max_width for line in lines):
                return fnt, lines, size
    fnt = font(weight, min_size)
    return fnt, wrap_text(text, fnt, max_width), min_size


# ---------------------------------------------------------------------------
# Theme / logo
# ---------------------------------------------------------------------------

def load_config(path: Path) -> tuple[dict, dict]:
    """Return (themes_map, voice_cfg). Accepts a bare theme map or a file
    with top-level `voice` and `themes` keys."""
    data = json.loads(path.read_text())
    voice = {}
    if "themes" in data and isinstance(data["themes"], dict):
        voice = dict(data.get("voice") or {})
        data = data["themes"]
    elif "voice" in data and isinstance(data["voice"], dict):
        voice = dict(data["voice"])
        data = {k: v for k, v in data.items() if k != "voice"}
    return data, voice


def load_themes(path: Path) -> dict:
    themes, _voice = load_config(path)
    return themes


def resolve_voice(file_voice: dict | None, script_tts: dict | None) -> dict:
    """Script JSON `tts` overrides themes.json `voice`, which overrides defaults.

    Default voice is en-IN-NeerjaExpressiveNeural (Indian English female news reader).
    """
    cfg = dict(DEFAULT_VOICE)
    if file_voice:
        cfg.update({k: v for k, v in file_voice.items() if v is not None})
    script_tts = script_tts or {}
    if script_tts.get("engine"):
        cfg["engine"] = script_tts["engine"]
    name = script_tts.get("voice") or script_tts.get("name")
    if name:
        cfg["name"] = name
    if script_tts.get("fallback"):
        cfg["fallback"] = script_tts["fallback"]
    if script_tts.get("rate"):
        cfg["rate"] = script_tts["rate"]
    return cfg


def resolve_theme(themes: dict, topic: str | None) -> dict:
    default_key = "TECH"
    for key, value in themes.items():
        if value.get("default"):
            default_key = key
            break
    key = (topic or default_key).strip().upper()
    if key in ("QUICK TAKE", "QUICKTAKES", "QUICK_TAKES"):
        key = "QUICK"
    if key not in themes:
        print(f"Unknown topic {topic!r}, falling back to {default_key}", file=sys.stderr)
        key = default_key
    theme = dict(themes[key])
    theme["key"] = key
    theme["gradient_rgb"] = [hex_to_rgb(c) for c in theme["gradient"]]
    theme["text_rgb"] = hex_to_rgb(theme["text"])
    theme["accent_rgb"] = hex_to_rgb(theme["accent"])
    theme["tag_ink"] = contrast_ink(theme["accent"])
    return theme


def load_logo(path: Path, size: int) -> Image.Image:
    """Circle-crop the ND logo and scale it, knocking out the white square."""
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).ellipse((1, 1, w - 2, h - 2), fill=255)
    # Soften the rim so a white fringe does not show on dark gradients.
    mask = mask.filter(ImageFilter.GaussianBlur(radius=0.6))
    im.putalpha(mask)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def make_nd_badge(size: int, theme: dict) -> Image.Image:
    """Fallback badge if the logo file is missing."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((1, 1, size - 2, size - 2), fill=(*theme["accent_rgb"], 255))
    fnt = font("black", int(size * 0.42))
    text = "ND"
    tw, th = text_size(d, text, fnt)
    ink = hex_to_rgb(theme["tag_ink"])
    d.text(((size - tw) / 2, (size - th) / 2 - size * 0.04), text, font=fnt, fill=ink)
    return im


def build_gradient(width: int, height: int, c1: tuple[int, int, int], c2: tuple[int, int, int]) -> Image.Image:
    """Vertical navy-to-accent-style gradient with a slight diagonal wash."""
    y = np.linspace(0, 1, height)[:, None]
    x = np.linspace(0, 1, width)[None, :]
    t = np.clip(0.78 * y + 0.22 * x, 0, 1)
    t = t ** 0.95
    arr = (np.array(c1)[None, None, :] * (1 - t)[..., None] + np.array(c2)[None, None, :] * t[..., None]).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def add_vignette(im: Image.Image, strength: float = 0.42) -> Image.Image:
    w, h = im.size
    yy, xx = np.ogrid[:h, :w]
    cx, cy = w / 2, h / 2
    nx = (xx - cx) / (w * 0.62)
    ny = (yy - cy) / (h * 0.62)
    r = np.sqrt(nx * nx + ny * ny)
    factor = 1 - strength * np.clip(r - 0.55, 0, 1) ** 1.4
    arr = np.asarray(im).astype(np.float32)
    arr *= factor[..., None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")


# ---------------------------------------------------------------------------
# TTS + word alignment
# ---------------------------------------------------------------------------

def load_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise RuntimeError(f"Expected 16-bit WAV, got sampwidth={sw}")
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch == 2:
        audio = audio.reshape(-1, 2).mean(axis=1)
    return audio, sr


def resample(audio: np.ndarray, orig: int, target: int = 16000) -> np.ndarray:
    if orig == target:
        return audio.astype(np.float32)
    n = int(round(len(audio) * target / orig))
    t_old = np.linspace(0, 1, len(audio), endpoint=False)
    t_new = np.linspace(0, 1, n, endpoint=False)
    return np.interp(t_new, t_old, audio).astype(np.float32)


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def pad_wav(src: Path, dest: Path, end_pad: float, start_pad: float = 0.0) -> None:
    """Pad with silence and write a 48 kHz stereo WAV ready for AAC muxing later."""
    # Keep original sample rate here; ffmpeg will resample on encode.
    audio, sr = load_wav(src)
    lead = np.zeros(int(round(start_pad * sr)), dtype=np.float32)
    tail = np.zeros(int(round(end_pad * sr)), dtype=np.float32)
    out = np.concatenate([lead, audio, tail])
    pcm = np.clip(out * 32767, -32768, 32767).astype(np.int16)
    with wave.open(str(dest), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def transcode_to_wav(src: Path, dest: Path, sample_rate: int = 24000) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-i", str(src),
        "-ac", "1", "-ar", str(sample_rate),
        str(dest),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg transcode failed: {proc.stderr.decode('utf-8', 'replace')[-1500:]}")


def synthesise_edge(text: str, media_path: Path, voice_name: str, rate: str) -> list["Word"]:
    """Speak `text` with edge-tts and return WordBoundary timings in seconds."""
    import edge_tts

    media_path.parent.mkdir(parents=True, exist_ok=True)

    async def _run() -> list[Word]:
        communicate = edge_tts.Communicate(text, voice_name, rate=rate, boundary="WordBoundary")
        audio = b""
        words: list[Word] = []
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio += chunk["data"]
            elif chunk["type"] == "WordBoundary":
                token = (chunk.get("text") or "").strip()
                if not token:
                    continue
                start = float(chunk.get("offset", 0)) / 10_000_000
                end = start + float(chunk.get("duration", 0)) / 10_000_000
                if end <= start:
                    end = start + 0.05
                words.append(Word(text=token, start=start, end=end))
        if not audio:
            raise RuntimeError(f"edge-tts returned no audio for {voice_name}")
        media_path.write_bytes(audio)
        return words

    return asyncio.run(_run())


def words_from_edge(script: str, edge_words: list["Word"]) -> list["Word"]:
    """Prefer official script tokens; keep edge-tts timings when counts match."""
    tokens = re.findall(r"[A-Za-z0-9]+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?", script)
    if len(tokens) == len(edge_words):
        return [Word(text=tok, start=w.start, end=w.end) for tok, w in zip(tokens, edge_words)]
    print(f"edge-tts word count {len(edge_words)} != script tokens {len(tokens)}; aligning…")
    return align_script_to_whisper(script, edge_words)


def synthesise(text: str, wav_path: Path, voice: Path, length_scale: float, sentence_silence: float) -> None:
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    piper = str(PIPER_BIN if PIPER_BIN.exists() else shutil.which("piper") or "piper")
    cmd = [
        piper,
        "--model", str(voice),
        "--length-scale", str(length_scale),
        "--sentence-silence", str(sentence_silence),
        "--output_file", str(wav_path),
    ]
    proc = subprocess.run(cmd, input=text.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(f"piper failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace')}")


def _norm_token(tok: str) -> str:
    t = tok.lower()
    t = t.replace("’", "'")
    t = re.sub(r"[^a-z0-9.]+", "", t)
    t = NUMBER_WORDS.get(t, t)
    t = SPELLING.get(t, t)
    if t.endswith("."):
        t = t[:-1]
    return t


@dataclass
class Word:
    text: str
    start: float
    end: float


def whisper_words(wav_path: Path) -> list[Word]:
    """Return Whisper word timings. Audio is loaded as float32 to avoid a
    faster-whisper / PyAV compatibility issue on this box.
    """
    from faster_whisper import WhisperModel

    audio, sr = load_wav(wav_path)
    audio16 = resample(audio, sr, 16000)
    model = WhisperModel("base", device="cpu", compute_type="int8", download_root=str(WHISPER_DIR))
    segments, _info = model.transcribe(audio16, word_timestamps=True, language="en")
    words: list[Word] = []
    for seg in segments:
        if not seg.words:
            continue
        for w in seg.words:
            token = w.word.strip()
            if not token:
                continue
            words.append(Word(text=token, start=float(w.start), end=float(w.end)))
    return words


def _similar(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in ALIASES and b in ALIASES[a]:
        return 0.96
    if b in ALIASES and a in ALIASES[b]:
        return 0.96
    if a in b or b in a:
        return 0.82
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio()


def align_script_to_whisper(script: str, whispered: list[Word]) -> list[Word]:
    """Align official script tokens to Whisper timings so captions stay accurate
    even when Whisper mishears a name or two.
    """
    raw_tokens = re.findall(r"[A-Za-z0-9]+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?", script)
    if not raw_tokens:
        return whispered
    s_norm = [_norm_token(t) for t in raw_tokens]
    w_norm = [_norm_token(w.text) for w in whispered]

    # Needleman–Wunsch with extra merge/split bonuses.
    n, m = len(s_norm), len(w_norm)
    MATCH, GAP = 3.0, -1.2
    dp = np.full((n + 1, m + 1), -1e9, dtype=np.float32)
    ptr = np.zeros((n + 1, m + 1), dtype=np.int8)  # 1=diag, 2=up (script gap), 3=left (whisper gap), 4=script-merge2, 5=whisper-merge2, 6=whisper-merge3
    dp[0, 0] = 0
    for i in range(1, n + 1):
        dp[i, 0] = i * GAP
        ptr[i, 0] = 2
    for j in range(1, m + 1):
        dp[0, j] = j * GAP
        ptr[0, j] = 3

    def score(a: str, b: str) -> float:
        sim = _similar(a, b)
        if sim >= 0.99:
            return MATCH
        if sim >= 0.75:
            return MATCH * sim
        if sim >= 0.55:
            return 0.4
        return GAP * 0.5

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            candidates = []
            candidates.append((dp[i - 1, j - 1] + score(s_norm[i - 1], w_norm[j - 1]), 1))
            candidates.append((dp[i - 1, j] + GAP, 2))
            candidates.append((dp[i, j - 1] + GAP, 3))
            if i >= 2:
                merged = s_norm[i - 2] + s_norm[i - 1]
                if _similar(merged, w_norm[j - 1]) >= 0.8:
                    candidates.append((dp[i - 2, j - 1] + MATCH * 1.1, 4))
            if j >= 2:
                merged = w_norm[j - 2] + w_norm[j - 1]
                if _similar(s_norm[i - 1], merged) >= 0.8:
                    candidates.append((dp[i - 1, j - 2] + MATCH * 1.1, 5))
            if j >= 3:
                merged = w_norm[j - 3] + w_norm[j - 2] + w_norm[j - 1]
                if _similar(s_norm[i - 1], merged) >= 0.72:
                    candidates.append((dp[i - 1, j - 3] + MATCH, 6))
            best, kind = max(candidates, key=lambda x: x[0])
            dp[i, j] = best
            ptr[i, j] = kind

    # Backtrack: map each script index to a [j0, j1) whisper span.
    spans: list[tuple[int, int] | None] = [None] * n
    i, j = n, m
    while i > 0 or j > 0:
        kind = int(ptr[i, j])
        if kind == 1 and i > 0 and j > 0:
            spans[i - 1] = (j - 1, j)
            i, j = i - 1, j - 1
        elif kind == 4 and i >= 2 and j > 0:
            spans[i - 1] = (j - 1, j)
            spans[i - 2] = (j - 1, j)
            i, j = i - 2, j - 1
        elif kind == 5 and i > 0 and j >= 2:
            spans[i - 1] = (j - 2, j)
            i, j = i - 1, j - 2
        elif kind == 6 and i > 0 and j >= 3:
            spans[i - 1] = (j - 3, j)
            i, j = i - 1, j - 3
        elif kind == 2 and i > 0:
            i -= 1
        elif kind == 3 and j > 0:
            j -= 1
        else:
            break

    # Fill any unaligned script tokens from neighbouring aligned spans.
    for idx in range(n):
        if spans[idx] is not None:
            continue
        prev = next((spans[k] for k in range(idx - 1, -1, -1) if spans[k] is not None), None)
        nxt = next((spans[k] for k in range(idx + 1, n) if spans[k] is not None), None)
        if prev and nxt:
            # sit in the gap between
            spans[idx] = (prev[1], max(prev[1] + 1, nxt[0])) if prev[1] < nxt[0] else prev
        elif prev:
            spans[idx] = prev
        elif nxt:
            spans[idx] = nxt
        else:
            spans[idx] = (0, 1)

    aligned: list[Word] = []
    for idx, tok in enumerate(raw_tokens):
        j0, j1 = spans[idx]  # type: ignore[misc]
        j0 = max(0, min(m - 1, j0))
        j1 = max(j0 + 1, min(m, j1))
        group = whispered[j0:j1]
        # If several script words share one whisper word, split the duration.
        sharers = [k for k, sp in enumerate(spans) if sp == spans[idx]]
        start = group[0].start
        end = group[-1].end
        if len(sharers) > 1 and end > start:
            pos = sharers.index(idx)
            sl = (end - start) / len(sharers)
            start = start + pos * sl
            end = start + sl
        if aligned and start < aligned[-1].end:
            start = aligned[-1].end
            if end <= start:
                end = start + 0.05
        aligned.append(Word(text=tok, start=start, end=end))

    # Guarantee monotonic, positive durations.
    for i in range(1, len(aligned)):
        if aligned[i].start < aligned[i - 1].end:
            aligned[i].start = aligned[i - 1].end
        if aligned[i].end <= aligned[i].start:
            aligned[i].end = aligned[i].start + 0.05
    return aligned


def assign_scene_times(scenes: list[dict], words: list[Word], script: str, audio_dur: float) -> list[dict]:
    """Attach start/end times to each scene from its narration words."""
    # Build a pointer into the aligned word list by walking narrations in order.
    cursor = 0
    timed = []
    for scene in scenes:
        narration = scene.get("narration") or ""
        tokens = re.findall(r"[A-Za-z0-9]+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?", narration)
        if not tokens:
            timed.append({**scene, "start": cursor and words[min(cursor, len(words) - 1)].end or 0.0, "end": audio_dur})
            continue
        # Find the best sequential match starting at cursor.
        start_idx = cursor
        # Allow a small rewind in case of overlap, but prefer moving forward.
        window = words[cursor:]
        # Take the next len(tokens) aligned words (they were produced from the same script).
        take = min(len(tokens), len(words) - start_idx)
        # Try to snap start_idx so the first token fuzzy-matches.
        target = _norm_token(tokens[0])
        snapped = None
        for k in range(start_idx, min(len(words), start_idx + 8)):
            if _similar(_norm_token(words[k].text), target) >= 0.75:
                snapped = k
                break
        if snapped is not None:
            start_idx = snapped
            take = min(len(tokens), len(words) - start_idx)
        end_idx = start_idx + take - 1
        start = words[start_idx].start if start_idx < len(words) else (timed[-1]["end"] if timed else 0.0)
        end = words[end_idx].end if end_idx < len(words) else audio_dur
        cursor = end_idx + 1
        timed.append({**scene, "start": start, "end": end})

    # Close gaps so the picture never stalls on a black cut; extend each
    # scene forward to the next start (the gap is usually sentence silence).
    for i, scene in enumerate(timed):
        if i + 1 < len(timed):
            scene["end"] = max(scene["end"], timed[i + 1]["start"])
        else:
            scene["end"] = max(scene["end"], audio_dur)
        if i == 0:
            scene["start"] = 0.0
    # Final safety: strictly increasing, minimum 0.6s.
    for i, scene in enumerate(timed):
        if i > 0 and scene["start"] < timed[i - 1]["end"]:
            scene["start"] = timed[i - 1]["end"]
        if scene["end"] - scene["start"] < 0.6:
            scene["end"] = scene["start"] + 0.6
    if timed:
        timed[-1]["end"] = max(timed[-1]["end"], audio_dur)
    return timed


# ---------------------------------------------------------------------------
# Frame drawing
# ---------------------------------------------------------------------------

@dataclass
class Chrome:
    logo: Image.Image
    logo_small: Image.Image
    gradient_large: Image.Image  # oversized, for Ken Burns crops
    brand_logo: Image.Image | None = None    # official tool logo, unaltered, for the title card
    brand_badge: Image.Image | None = None   # same logo, small corner badge
    brand_credit: str = ""                    # e.g. "Logo: Ollama"
    shot: Image.Image | None = None           # optional official product screenshot (template fallback only)
    shot_credit: str = ""
    backgrounds: dict = field(default_factory=dict)  # path -> oversized cover photo


def load_brand_logo(path: Path, box: int) -> Image.Image | None:
    """Scale an official logo to fit a square box. Aspect ratio and pixels are kept as-is."""
    try:
        im = Image.open(path).convert("RGBA")
    except Exception as exc:  # noqa: BLE001
        print(f"NOTE: could not open brand logo {path}: {exc}")
        return None
    im.thumbnail((box, box), Image.Resampling.LANCZOS)
    if im.size[0] < box and im.size[1] < box:
        scale = box / max(im.size)
        im = im.resize((max(1, int(im.size[0] * scale)), max(1, int(im.size[1] * scale))), Image.Resampling.LANCZOS)
    return im



def load_backgrounds(data: dict) -> dict:
    """Prepare full-screen, slightly oversized cover photos for Ken Burns crops."""
    over_w, over_h = int(WIDTH * OVERSIZE), int(HEIGHT * OVERSIZE)
    out: dict[str, Image.Image] = {}
    paths: list[Path] = []
    for img in data.get("images") or []:
        path = Path(img.get("path") or "")
        if path.exists():
            paths.append(path)
    for scene in data.get("scenes") or []:
        path = Path(scene.get("background") or "")
        if path.exists():
            paths.append(path)
    for path in paths:
        key = str(path)
        if key in out:
            continue
        try:
            cover = prepare_cover(Image.open(path), over_w, over_h)
            if is_text_heavy_image(cover):
                print(f"NOTE: softening text-heavy background {path}", flush=True)
                cover = soften_text_background(cover)
            out[key] = cover
        except Exception as exc:  # noqa: BLE001
            print(f"NOTE: could not open background {path}: {exc}")
    return out


def apply_text_scrim(im: Image.Image, strength: float = 0.64) -> Image.Image:
    """Darken a photo so bold white captions and hook text stay readable."""
    arr = np.asarray(im.convert("RGB")).astype(np.float32)
    h = arr.shape[0]
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    top = np.clip(1.0 - y / 0.28, 0.0, 1.0)
    bot = np.clip((y - 0.55) / 0.45, 0.0, 1.0)
    factor = 1.0 - strength * (0.70 + 0.20 * top + 0.16 * bot)
    out = (arr * factor).clip(0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def _stroke_text(d: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, fnt,
                 fill, alpha: int, stroke: int = 3) -> None:
    """Draw text with a dark outline so it stays readable on busy photos."""
    x, y = xy
    outline = (0, 0, 0, int(alpha * 0.92))
    for dx in range(-stroke, stroke + 1):
        for dy in range(-stroke, stroke + 1):
            if dx or dy:
                d.text((x + dx, y + dy), text, font=fnt, fill=outline)
    if len(fill) == 3:
        fill = (*fill, alpha)
    d.text((x, y), text, font=fnt, fill=fill)


def _text_plate(d: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int,
                alpha: int = 210, radius: int = 28, pad: int = 20) -> None:
    d.rounded_rectangle(
        (x0 - pad, y0 - pad, x1 + pad, y1 + pad),
        radius=radius,
        fill=(0, 0, 0, int(alpha)),
    )


def draw_hook_promise(im: Image.Image, text: str, theme: dict, y: int, t_local: float) -> int:
    """Large first-2-seconds hook line on a dark plate, inside the safe content band."""
    dy, alpha = appear(t_local, 0.28)
    fnt, lines, size = fit_wrapped(text, "extrabold", SAFE_W - 16, 110, 56, 4)
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    dummy_h = text_size(d, "Ag", fnt)[1]
    line_gap = int(size * 0.18)
    y_cursor = int(y + dy)
    max_w = 0
    for line in lines:
        max_w = max(max_w, text_size(d, line, fnt)[0])
    block_bottom = y_cursor + (dummy_h + line_gap) * len(lines) - line_gap
    plate_a = int(220 * (alpha / 255))
    _text_plate(d, SAFE_X0, y_cursor, SAFE_X0 + max(max_w, 200), block_bottom, alpha=plate_a, radius=32, pad=22)
    bar_w = int(220 * ease_out_cubic(min(1.0, t_local / 0.4)))
    d.rectangle((SAFE_X0, y_cursor - 24, SAFE_X0 + bar_w, y_cursor - 10), fill=rgba(theme["accent"], alpha))
    for line in lines:
        _stroke_text(d, (SAFE_X0, y_cursor), line, fnt, theme["text_rgb"], alpha, stroke=3)
        y_cursor += dummy_h + line_gap
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))
    return y_cursor


def attach_brand(chrome: "Chrome", data: dict) -> None:
    logo_path = data.get("logo_path")
    if logo_path and Path(logo_path).exists():
        chrome.brand_logo = load_brand_logo(Path(logo_path), 230)
        chrome.brand_badge = load_brand_logo(Path(logo_path), 92)
        if chrome.brand_logo is not None:
            chrome.brand_credit = data.get("logo_credit") or ""
    chrome.backgrounds = load_backgrounds(data)
    if not chrome.backgrounds:
        for img in data.get("images") or []:
            p = Path(img.get("path") or "")
            if p.exists():
                try:
                    shot = Image.open(p).convert("RGB")
                    shot.thumbnail((SAFE_W, 420), Image.Resampling.LANCZOS)
                    chrome.shot = shot
                    chrome.shot_credit = f"Image: {img.get('credit')}" if img.get("credit") else ""
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"NOTE: could not open product image {p}: {exc}")


def prepare_chrome(theme: dict, logo_path: Path | None, logo_missing_note: list[str]) -> Chrome:
    over_w, over_h = int(WIDTH * 1.18), int(HEIGHT * 1.18)
    c1, c2 = theme["gradient_rgb"]
    gradient = add_vignette(build_gradient(over_w, over_h, c1, c2), 0.38)
    if logo_path and logo_path.exists():
        logo = load_logo(logo_path, 150)
        logo_small = load_logo(logo_path, 260)
    else:
        logo_missing_note.append("ND logo file was missing; used a generated ND badge instead.")
        logo = make_nd_badge(150, theme)
        logo_small = make_nd_badge(260, theme)
    return Chrome(logo=logo, logo_small=logo_small, gradient_large=gradient)


def crop_kenburns(base: Image.Image, t: float, duration: float, motion: str) -> Image.Image:
    """Crop the oversized gradient with a slow zoom / pan.

    `zoom` is a crop tightness: 1.0 uses the widest 9:16 window that fits on
    the oversized canvas; higher values zoom in.
    """
    bw, bh = base.size
    progress = 0 if duration <= 0 else max(0.0, min(1.0, t / duration))
    p = ease_in_out(progress)
    if motion == "zoom_out":
        zoom, pan_x, pan_y = lerp(1.14, 1.0, p), 0.0, -0.04 * p
    elif motion == "slide_left":
        zoom, pan_x, pan_y = lerp(1.04, 1.10, p), lerp(-0.07, 0.07, p), 0.0
    elif motion == "slide_right":
        zoom, pan_x, pan_y = lerp(1.04, 1.10, p), lerp(0.07, -0.07, p), 0.0
    elif motion == "slide_up":
        zoom, pan_x, pan_y = lerp(1.04, 1.10, p), 0.0, lerp(0.07, -0.04, p)
    else:  # zoom_in / default
        zoom, pan_x, pan_y = lerp(1.0, 1.14, p), 0.03 * p, 0.02 * p

    vis_w = int(bw / zoom)
    vis_h = int(bh / zoom)
    if vis_w / vis_h > WIDTH / HEIGHT:
        vis_w = int(vis_h * WIDTH / HEIGHT)
    else:
        vis_h = int(vis_w * HEIGHT / WIDTH)
    vis_w = max(WIDTH, min(bw, vis_w))
    vis_h = max(HEIGHT, min(bh, vis_h))
    # Re-assert aspect after clamping.
    if vis_w / vis_h > WIDTH / HEIGHT:
        vis_w = int(vis_h * WIDTH / HEIGHT)
    else:
        vis_h = int(vis_w * HEIGHT / WIDTH)
    cx = bw / 2 + pan_x * max(0, bw - vis_w) / 2
    cy = bh / 2 + pan_y * max(0, bh - vis_h) / 2
    x0 = int(cx - vis_w / 2)
    y0 = int(cy - vis_h / 2)
    x0 = max(0, min(bw - vis_w, x0))
    y0 = max(0, min(bh - vis_h, y0))
    crop = base.crop((x0, y0, x0 + vis_w, y0 + vis_h))
    return crop.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)


def draw_orbs(im: Image.Image, theme: dict, t: float, seed: int = 7) -> None:
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    acc = theme["accent_rgb"]
    rng = np.random.default_rng(seed)
    for i in range(10):
        bx = float(rng.uniform(0.08, 0.92))
        by = float(rng.uniform(0.12, 0.78))
        r = float(rng.uniform(40, 160))
        speed = float(rng.uniform(0.08, 0.22))
        phase = float(rng.uniform(0, math.tau))
        x = bx * WIDTH + math.sin(t * speed + phase) * 36
        y = by * HEIGHT + math.cos(t * speed * 0.8 + phase) * 28
        alpha = 28 + int(18 * (0.5 + 0.5 * math.sin(t * 0.6 + phase)))
        d.ellipse((x - r, y - r, x + r, y + r), fill=(*acc, alpha))
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


def appear(t_local: float, hold: float = 0.45) -> tuple[float, int]:
    """Return (vertical offset px, alpha 0-255) for an entry animation."""
    k = ease_out_cubic(t_local / hold) if hold > 0 else 1.0
    return (1 - k) * 48, int(255 * min(1.0, k))


def draw_chrome(im: Image.Image, theme: dict, chrome: Chrome, include_lower_third: bool = True) -> None:
    """Logo (top-left), topic tag (top-right, ends before x=918), NAVEEN DAILY lower-third.

    All branding stays out of YouTube's top 15%, right 15% and bottom 25%.
    The lower-third sits at the top of the y 1150–1350 band.
    """
    canvas = im.convert("RGBA")
    d = ImageDraw.Draw(canvas)

    logo = chrome.logo
    logo_x, logo_y = SAFE_X0, SAFE_Y0 + 6  # y >= 288
    canvas.paste(logo, (logo_x, logo_y), logo)

    # Topic tag, top-right but ending before the like/share column (x=918).
    tag = theme.get("tag") or theme["key"]
    tag_font = font("bold", 26)
    pad_x, pad_y = 18, 8
    tw, th = text_size(d, tag, tag_font)
    tag_h = th + pad_y * 2
    tag_w = tw + pad_x * 2
    tag_x = SAFE_X1 - tag_w
    tag_y = logo_y + (logo.size[1] - tag_h) // 2
    if tag_y < SAFE_Y0:
        tag_y = SAFE_Y0
    d.rounded_rectangle((tag_x, tag_y, tag_x + tag_w, tag_y + tag_h), radius=tag_h // 2, fill=rgba(theme["accent"], 255))
    ink = hex_to_rgb(theme["tag_ink"])
    d.text((tag_x + pad_x, tag_y + pad_y - 3), tag, font=tag_font, fill=ink)

    if include_lower_third:
        lt_y = LOWER_THIRD_Y
        bar_h = 7
        label_font = font("extrabold", 32)
        label = "NAVEEN DAILY"
        letters = list(label)
        spacing = 5
        widths = [text_size(d, ch, label_font)[0] for ch in letters]
        total = sum(widths) + spacing * (len(letters) - 1)
        plate_w = min(SAFE_W, max(total + 36, 280))
        d.rounded_rectangle((SAFE_X0 - 12, lt_y - 8, SAFE_X0 + plate_w, lt_y + 72), radius=22, fill=(0, 0, 0, 200))
        d.rectangle((SAFE_X0, lt_y, SAFE_X0 + 120, lt_y + bar_h), fill=rgba(theme["accent"], 255))
        x = SAFE_X0
        y = lt_y + 16
        for ch, w in zip(letters, widths):
            _stroke_text(d, (x, y), ch, label_font, theme["text_rgb"], 255, stroke=2)
            x += w + spacing
        d.rectangle((SAFE_X0, y + 44, SAFE_X0 + min(total, SAFE_W), y + 47), fill=rgba(theme["text"], 70))

    im.paste(canvas.convert("RGB"))


def draw_headline_block(im: Image.Image, text: str, theme: dict, y: int, t_local: float,
                        max_size: int = 78, min_size: int = 44, max_lines: int = 5,
                        accent_bar: bool = True) -> int:
    """Draw wrapped headline inside the safe width. Returns the bottom y."""
    dy, alpha = appear(t_local)
    fnt, lines, size = fit_wrapped(text, "extrabold", SAFE_W, max_size, min_size, max_lines)
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    dummy_h = text_size(d, "Ag", fnt)[1]
    line_gap = int(size * 0.22)
    y_cursor = int(y + dy)
    max_w = 0
    for line in lines:
        max_w = max(max_w, text_size(d, line, fnt)[0])
    block_bottom = y_cursor + (dummy_h + line_gap) * max(1, len(lines)) - line_gap
    plate_a = int(215 * (alpha / 255))
    if lines:
        _text_plate(d, SAFE_X0, y_cursor, SAFE_X0 + max(max_w, 200), block_bottom, alpha=plate_a, radius=28, pad=18)
    if accent_bar:
        bar_w = int(160 * ease_out_cubic(min(1.0, t_local / 0.5)))
        d.rectangle((SAFE_X0, y_cursor - 22, SAFE_X0 + bar_w, y_cursor - 12), fill=rgba(theme["accent"], alpha))
    for line in lines:
        _stroke_text(d, (SAFE_X0, y_cursor), line, fnt, theme["text_rgb"], alpha, stroke=3)
        y_cursor += dummy_h + line_gap
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))
    return y_cursor


def draw_kicker(im: Image.Image, text: str, theme: dict, y: int, t_local: float) -> int:
    dy, alpha = appear(t_local, 0.35)
    fnt = font("bold", 26)
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    label = text.upper()
    tw, th = text_size(d, label, fnt)
    yy = int(y + dy)
    plate_a = int(200 * (alpha / 255))
    _text_plate(d, SAFE_X0, yy, SAFE_X0 + tw, yy + th, alpha=plate_a, radius=16, pad=12)
    _stroke_text(d, (SAFE_X0, yy), label, fnt, theme["accent_rgb"], alpha, stroke=2)
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))
    return y + 44


def draw_subhead(im: Image.Image, text: str, theme: dict, y: int, t_local: float) -> int:
    dy, alpha = appear(max(0.0, t_local - 0.08), 0.4)
    fnt, lines, size = fit_wrapped(text, "semibold", SAFE_W, 40, 28, 3)
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    line_h = text_size(d, "Ag", fnt)[1] + int(size * 0.2)
    y_cursor = int(y + dy)
    max_w = 0
    for line in lines:
        max_w = max(max_w, text_size(d, line, fnt)[0])
    if lines:
        block_bottom = y_cursor + line_h * len(lines) - int(size * 0.2)
        plate_a = int(200 * (alpha / 255))
        _text_plate(d, SAFE_X0, y_cursor, SAFE_X0 + max(max_w, 160), block_bottom, alpha=plate_a, radius=20, pad=14)
    for line in lines:
        _stroke_text(d, (SAFE_X0, y_cursor), line, fnt, theme["text_rgb"], int(alpha * 0.95), stroke=2)
        y_cursor += line_h
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))
    return y_cursor


def draw_stats(im: Image.Image, stats: list[dict], theme: dict, y: int, t_local: float) -> None:
    if not stats:
        return
    gap = 28
    box_w = (SAFE_W - gap * (len(stats) - 1)) // len(stats)
    box_h = 340
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    for i, stat in enumerate(stats):
        delay = 0.12 * i
        k = ease_out_cubic(max(0.0, t_local - delay) / 0.45)
        alpha = int(255 * k)
        dx = int((1 - k) * (40 if i == 0 else -40))
        x = SAFE_X0 + i * (box_w + gap) + dx
        box = (x, y, x + box_w, y + box_h)
        d.rounded_rectangle(box, radius=28, fill=(0, 0, 0, int(90 * k)))
        d.rounded_rectangle((x, y, x + box_w, y + 10), radius=6, fill=rgba(theme["accent"], alpha))
        value = str(stat.get("value", ""))
        label = str(stat.get("label", ""))
        vfont, vlines, vsize = fit_wrapped(value, "black", box_w - 40, 100, 64, 1)
        vw, vh = text_size(d, vlines[0], vfont)
        vx = x + (box_w - vw) // 2
        # Centre the number in the upper 60% of the card.
        vy = y + int((box_h * 0.62 - vh) / 2) + 8
        d.text((vx, vy), vlines[0], font=vfont, fill=(*theme["text_rgb"], alpha))
        lfont, llines, _ = fit_wrapped(label, "semibold", box_w - 40, 28, 22, 3)
        line_h = 34
        block_h = line_h * len(llines)
        ly = y + box_h - 28 - block_h
        for line in llines:
            lw, _ = text_size(d, line, lfont)
            d.text((x + (box_w - lw) // 2, ly), line, font=lfont, fill=(*theme["text_rgb"], int(alpha * 0.9)))
            ly += line_h
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


def draw_cards(im: Image.Image, cards: list[dict], theme: dict, y: int, t_local: float) -> None:
    if not cards:
        return
    gap = 24
    box_h = 210
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    for i, card in enumerate(cards):
        delay = 0.14 * i
        k = ease_out_cubic(max(0.0, t_local - delay) / 0.45)
        alpha = int(255 * k)
        dy = int((1 - k) * 50)
        x = SAFE_X0
        top = y + i * (box_h + gap) + dy
        d.rounded_rectangle((x, top, SAFE_X1, top + box_h), radius=32, fill=(0, 0, 0, int(95 * k)))
        d.rectangle((x, top + 18, x + 10, top + box_h - 18), fill=rgba(theme["accent"], alpha))
        title = str(card.get("title", ""))
        body = str(card.get("body", ""))
        tfont, tlines, _ = fit_wrapped(title, "black", SAFE_W - 80, 80, 52, 1)
        d.text((x + 40, top + 28), tlines[0], font=tfont, fill=(*theme["text_rgb"], alpha))
        bfont, blines, _ = fit_wrapped(body, "semibold", SAFE_W - 80, 34, 26, 2)
        by = top + 120
        for line in blines:
            d.text((x + 40, by), line, font=bfont, fill=(*theme["text_rgb"], int(alpha * 0.9)))
            by += 40
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


def draw_endcard(im: Image.Image, scene: dict, theme: dict, chrome: Chrome, t_local: float) -> None:
    k = ease_out_cubic(min(1.0, t_local / 0.55))
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    # Logo in the upper-middle, still under the top chrome and above the CTA plate.
    logo = chrome.logo_small
    max_logo = 220
    if logo.size[0] > max_logo or logo.size[1] > max_logo:
        logo = logo.copy()
        logo.thumbnail((max_logo, max_logo), Image.Resampling.LANCZOS)
    lx = (WIDTH - logo.size[0]) // 2
    ly = CONTENT_Y0 + 20
    faded = logo.copy()
    faded.putalpha(Image.eval(faded.getchannel("A"), lambda a: int(a * k)))
    overlay.paste(faded, (lx, ly), faded)

    d = ImageDraw.Draw(overlay)
    headline = scene.get("headline") or "Follow Naveen Daily for a new tech trick every day"
    fnt, lines, size = fit_wrapped(headline, "extrabold", SAFE_W - 24, 60, 40, 3)
    line_h = text_size(d, "Ag", fnt)[1] + int(size * 0.22)
    y = ly + logo.size[1] + 36
    max_w = 0
    for line in lines:
        max_w = max(max_w, text_size(d, line, fnt)[0])
    block_bottom = y + line_h * max(1, len(lines)) - int(size * 0.22)
    # Keep the CTA plate above the credit strip.
    if block_bottom > CREDIT_Y - 24:
        overflow = block_bottom - (CREDIT_Y - 24)
        y = max(ly + logo.size[1] + 16, y - overflow)
        block_bottom = y + line_h * max(1, len(lines)) - int(size * 0.22)
    plate_a = int(230 * k)
    _text_plate(
        d,
        (WIDTH - max(max_w, 240)) // 2,
        y,
        (WIDTH + max(max_w, 240)) // 2,
        block_bottom,
        alpha=plate_a,
        radius=32,
        pad=24,
    )
    for line in lines:
        tw, _ = text_size(d, line, fnt)
        x = (WIDTH - tw) // 2
        x = max(SAFE_X0, min(x, SAFE_X1 - tw))
        _stroke_text(d, (x, y), line, fnt, theme["text_rgb"], int(255 * k), stroke=3)
        y += line_h
    bar_w = int(180 * k)
    bx = (WIDTH - bar_w) // 2
    d.rectangle((bx, y + 8, bx + bar_w, y + 16), fill=rgba(theme["accent"], int(255 * k)))
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


def paste_logo(im: Image.Image, logo: Image.Image, x: int, y: int, alpha_k: float = 1.0) -> None:
    """Paste a logo on a soft shadow; the logo pixels themselves are not changed."""
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    w, h = logo.size
    d.rounded_rectangle((x - 6, y - 6, x + w + 6, y + h + 6), radius=18, fill=(0, 0, 0, int(70 * alpha_k)))
    lg = logo
    if alpha_k < 1.0:
        lg = logo.copy()
        lg.putalpha(Image.eval(lg.getchannel("A"), lambda a: int(a * alpha_k)))
    overlay.paste(lg, (x, y), lg)
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


def wrap_mono(text: str, fnt: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """Wrap a command by characters (commands have long tokens), keeping explicit newlines."""
    d = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    out: list[str] = []
    for raw in text.split("\n"):
        line = ""
        for ch in raw:
            if text_size(d, line + ch, fnt)[0] > max_width and line:
                out.append(line)
                line = "  " + ch if ch != " " else "  "
            else:
                line += ch
        out.append(line)
    return out


def draw_terminal(im: Image.Image, command: str, theme: dict, y: int, t_local: float, max_bottom: int) -> int:
    """Monospace 'terminal' card showing the exact command from the official doc."""
    k = ease_out_cubic(max(0.0, t_local - 0.12) / 0.45)
    alpha = int(255 * k)
    pad = 30
    inner_w = SAFE_W - pad * 2
    size = 44
    lines: list[str] = []
    for size in (44, 40, 36, 32, 28):
        fnt = mono_font(size)
        lines = wrap_mono(command, fnt, inner_w - 40)
        line_h = int(size * 1.35)
        if 70 + line_h * len(lines) + pad <= max_bottom - y and len(lines) <= 6:
            break
    fnt = mono_font(size)
    line_h = int(size * 1.35)
    lines = lines[:7]
    box_h = 64 + line_h * len(lines) + pad
    dy = int((1 - k) * 40)
    top = y + dy
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.rounded_rectangle((SAFE_X0, top, SAFE_X1, top + box_h), radius=26, fill=(8, 12, 16, int(235 * k)))
    d.rounded_rectangle((SAFE_X0, top, SAFE_X1, top + box_h), radius=26, outline=rgba(theme["accent"], int(160 * k)), width=3)
    for i, col in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
        cx = SAFE_X0 + 34 + i * 34
        d.ellipse((cx - 10, top + 22, cx + 10, top + 42), fill=(*col, alpha))
    ty = top + 64
    for i, line in enumerate(lines):
        prefix = "> " if i == 0 else "  "
        d.text((SAFE_X0 + pad, ty), prefix, font=fnt, fill=(*theme["accent_rgb"], alpha))
        pw = text_size(d, "> ", fnt)[0]
        d.text((SAFE_X0 + pad + pw, ty), line, font=fnt, fill=(235, 255, 240, alpha))
        ty += line_h
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))
    return top + box_h


def draw_small_credit(im: Image.Image, text: str, y: int = CREDIT_Y) -> None:
    """One truncated credit pill in the reserved strip above the lower-third."""
    label = re.sub(r"\s+", " ", (text or "").strip())
    if not label:
        return
    fnt = font("regular", 20)
    dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    while text_size(dummy, label, fnt)[0] > SAFE_W - 40 and len(label) > 10:
        label = label[:-2].rstrip()
    if text_size(dummy, label, fnt)[0] > SAFE_W - 40:
        label = label[:-1] + "…"
    tw, th = text_size(dummy, label, fnt)
    pad_x, pad_y = 14, 7
    bw = min(SAFE_W, tw + pad_x * 2)
    bh = th + pad_y * 2
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.rounded_rectangle((SAFE_X0, y, SAFE_X0 + bw, y + bh), radius=bh // 2, fill=(0, 0, 0, 205))
    d.text((SAFE_X0 + pad_x, y + pad_y), label, font=fnt, fill=(255, 255, 255, 235))
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


def _scene_photo(scene: dict, chrome: Chrome) -> Image.Image | None:
    key = scene.get("background") or ""
    if key and key in chrome.backgrounds:
        return chrome.backgrounds[key]
    if key:
        for stored, im in chrome.backgrounds.items():
            if Path(stored) == Path(key) or Path(stored).name == Path(key).name:
                return im
    return None


def render_scene_frame(scene: dict, t_local: float, duration: float, theme: dict, chrome: Chrome) -> Image.Image:
    motion = scene.get("motion") or "zoom_in"
    photo = _scene_photo(scene, chrome)
    if photo is None and chrome.backgrounds:
        photo = next(iter(chrome.backgrounds.values()))
    visual = (scene.get("visual") or "typography").lower()
    if photo is not None:
        strength = 0.74 if visual == "endcard" else 0.64
        im = apply_text_scrim(crop_kenburns(photo, t_local, duration, motion), strength=strength)
    else:
        im = crop_kenburns(chrome.gradient_large, t_local, duration, motion)
        draw_orbs(im, theme, t_local + hash(scene.get("id") or "") % 20, seed=11 + (hash(scene.get("id") or "x") % 50))
    include_lt = True

    if visual == "hook":
        y = CONTENT_Y0 + 20
        hook_text = scene.get("hook_text") or scene.get("headline") or scene.get("narration") or ""
        # On photo backgrounds the official logo stays a small corner badge, not a hero mark.
        if chrome.brand_logo is not None and not chrome.backgrounds:
            k = ease_out_cubic(min(1.0, t_local / 0.4))
            paste_logo(im, chrome.brand_logo, SAFE_X0 + 6, y + 6, k)
            y += chrome.brand_logo.size[1] + 60
        if scene.get("kicker"):
            y = draw_kicker(im, scene["kicker"], theme, y, t_local) + 14
        y = draw_hook_promise(im, hook_text, theme, y, t_local)
        if scene.get("subhead"):
            draw_subhead(im, scene["subhead"], theme, y + 16, max(0.0, t_local - 0.12))
    elif visual == "terminal":
        y = CONTENT_Y0 + 10
        if scene.get("kicker"):
            y = draw_kicker(im, scene["kicker"], theme, y, t_local) + 10
        y = draw_headline_block(im, scene.get("headline") or "", theme, y, t_local, max_size=76, min_size=46, max_lines=3)
        y += 24
        if scene.get("command"):
            draw_terminal(im, scene["command"], theme, y, t_local, CONTENT_Y1 - 50)
        elif chrome.shot is not None:
            shot = chrome.shot
            im.paste(shot, (SAFE_X0, min(y, CONTENT_Y1 - 50 - shot.size[1])))
    elif visual == "statement":
        y = CONTENT_Y0 + 20
        if scene.get("kicker"):
            y = draw_kicker(im, scene["kicker"], theme, y, t_local)
            y += 20
        draw_headline_block(im, scene.get("headline") or "", theme, y, t_local, max_size=68, min_size=42, max_lines=6)
    elif visual == "stats":
        y = CONTENT_Y0
        if scene.get("headline"):
            y = draw_headline_block(im, scene["headline"], theme, y, t_local, max_size=52, min_size=36, max_lines=3)
            y += 28
        draw_stats(im, scene.get("stats") or [], theme, y, t_local)
    elif visual == "cards":
        y = CONTENT_Y0
        if scene.get("headline"):
            y = draw_headline_block(im, scene["headline"], theme, y, t_local, max_size=52, min_size=36, max_lines=3)
            y += 24
        draw_cards(im, scene.get("cards") or [], theme, y, t_local)
    elif visual == "endcard":
        draw_endcard(im, scene, theme, chrome, t_local)
    else:  # typography
        y = CONTENT_Y0 + 10
        if scene.get("kicker"):
            y = draw_kicker(im, scene["kicker"], theme, y, t_local)
            y += 10
        y = draw_headline_block(im, scene.get("headline") or "", theme, y, t_local, max_size=92, min_size=48, max_lines=4)
        if scene.get("subhead"):
            y += 16
            draw_subhead(im, scene["subhead"], theme, y, max(0.0, t_local - 0.1))

    credit = scene.get("image_credit") or chrome.shot_credit or chrome.brand_credit
    if credit:
        label = credit if str(credit).lower().startswith(("image:", "logo:")) else f"Image: {credit}"
        draw_small_credit(im, label, CREDIT_Y)

    draw_chrome(im, theme, chrome, include_lower_third=include_lt)
    if chrome.brand_badge is not None and visual != "endcard":
        # Small corner badge right of the ND logo (top band, inside safe area).
        paste_logo(im, chrome.brand_badge, SAFE_X0 + 150 + 26, SAFE_Y0 + 6 + (150 - chrome.brand_badge.size[1]) // 2)
    return im


def sentence_spans(script: str, words: list[Word]) -> list[tuple[int, int]]:
    """Return [start, end) word-index spans for each sentence in the script."""
    sentences = [s for s in re.split(r"(?<=[.?!])\s+", script.strip()) if s]
    counts = [len(re.findall(r"[A-Za-z0-9]+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?", s)) for s in sentences]
    spans = []
    i = 0
    for n in counts:
        spans.append((i, min(len(words), i + n)))
        i += n
    if not spans:
        spans = [(0, len(words))]
    if i < len(words):
        if spans:
            spans[-1] = (spans[-1][0], len(words))
        else:
            spans.append((0, len(words)))
    return spans


def caption_group_for(words: list[Word], current_idx: int, script: str, max_words: int = 5) -> list[Word]:
    """Pick a caption chunk that stays inside the current sentence."""
    spans = sentence_spans(script, words)
    span = spans[0]
    for a, b in spans:
        if a <= current_idx < b:
            span = (a, b)
            break
        if current_idx >= b:
            span = (a, b)
    a, b = span
    sent = words[a:b]
    if not sent:
        return words[max(0, current_idx - 2): current_idx + 3]
    # If the whole sentence is short, show it all (wrapped later).
    # Keep groups short so captions can stay large and bold.
    if len(sent) <= max_words:
        return sent
    # Otherwise chunk inside the sentence, keeping the live word visible.
    local = current_idx - a
    g0 = (local // max_words) * max_words
    return sent[g0:g0 + max_words]


def draw_captions(im: Image.Image, words: list[Word], t: float, theme: dict, hide: bool = False, script: str = "") -> None:
    if hide or not words:
        return
    current_idx = None
    for i, w in enumerate(words):
        if w.start <= t < w.end + 0.14:
            current_idx = i
    if current_idx is None:
        earlier = [i for i, w in enumerate(words) if w.end <= t]
        current_idx = earlier[-1] if earlier else 0

    group = caption_group_for(words, current_idx, script or " ".join(w.text for w in words))
    if not group:
        return
    # Map group words back to indices in `words` for the active-word check.
    # `group` is a slice of `words`, so identity is preserved.
    g0 = words.index(group[0])

    # Big, bold captions with the live word in the theme accent colour.
    dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    gap = 18
    def width_of(items, f):
        return sum(text_size(dummy, w.text, f)[0] for w in items) + gap * (len(items) - 1)

    size = 66
    fnt = font("black", size)
    while size > 50 and width_of(group, fnt) > SAFE_W - 16:
        size -= 2
        fnt = font("black", size)

    texts = [w.text for w in group]
    widths = [text_size(dummy, tx, fnt)[0] for tx in texts]
    total = sum(widths) + gap * (len(widths) - 1)
    # Wrap to two lines if still too wide.
    lines: list[list[int]] = [[]]
    running = 0
    for i, w in enumerate(widths):
        add = w if not lines[-1] else w + gap
        if running + add > SAFE_W - 20 and lines[-1]:
            lines.append([i])
            running = w
        else:
            lines[-1].append(i)
            running += add

    pad_x, pad_y = 20, 12
    max_box = CAPTION_BOTTOM - CAPTION_TOP

    def measure(f, pdx, pdy):
        ws = [text_size(dummy, tx, f)[0] for tx in texts]
        lh = text_size(dummy, "Ag", f)[1] + 8
        lns: list[list[int]] = [[]]
        running = 0
        for i, w in enumerate(ws):
            add = w if not lns[-1] else w + gap
            if running + add > SAFE_W - 20 and lns[-1]:
                lns.append([i])
                running = w
            else:
                lns[-1].append(i)
                running += add
        lws = [sum(ws[i] for i in idxs) + gap * (len(idxs) - 1) for idxs in lns]
        bw = min(SAFE_W, max(max(lws) + pdx * 2, 200))
        bh = lh * len(lns) + pdy * 2
        return ws, lns, lws, bw, bh, lh

    widths, lines, line_widths, block_w, block_h, line_h = measure(fnt, pad_x, pad_y)
    while block_h > max_box and size > 48:
        size -= 2
        fnt = font("black", size)
        pad_y = 10
        widths, lines, line_widths, block_w, block_h, line_h = measure(fnt, pad_x, pad_y)

    # Keep the caption block inside x 108–918 and y 1230–1350.
    bx = (WIDTH - block_w) // 2
    bx = max(SAFE_X0, min(bx, SAFE_X1 - block_w))
    by = CAPTION_BOTTOM - block_h
    if by < CAPTION_TOP:
        by = CAPTION_TOP
    if by + block_h > CAPTION_BOTTOM:
        by = CAPTION_BOTTOM - block_h

    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.rounded_rectangle((bx, by, bx + block_w, by + block_h), radius=24, fill=(0, 0, 0, 220))

    y = by + pad_y - 4
    for li, idxs in enumerate(lines):
        lw = line_widths[li]
        x = bx + (block_w - lw) // 2
        for i in idxs:
            w = group[i]
            # group holds a slice; find if this word is the current one.
            active = words[g0 + i].start <= t < words[g0 + i].end + 0.08
            fill = theme["accent_rgb"] if active else theme["text_rgb"]
            _stroke_text(d, (x, y), w.text, fnt, fill, 255, stroke=3)
            x += widths[i] + gap
        y += line_h

    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


# ---------------------------------------------------------------------------
# Encode / contact sheet / metadata
# ---------------------------------------------------------------------------

def overlay_safe_guides(im: Image.Image) -> Image.Image:
    """Debug overlay of YouTube Shorts safe zones. Never baked into the MP4."""
    canvas = im.convert("RGBA")
    d = ImageDraw.Draw(canvas)
    # Forbidden regions, lightly tinted.
    d.rectangle((0, 0, WIDTH, SAFE_Y0), fill=(255, 80, 80, 55))          # top 15%
    d.rectangle((SAFE_X1, 0, WIDTH, HEIGHT), fill=(255, 80, 80, 55))     # right 15%
    d.rectangle((0, SAFE_Y1, WIDTH, HEIGHT), fill=(255, 80, 80, 55))     # bottom 25%
    # Allowed bands.
    d.rectangle((SAFE_X0, CONTENT_Y0, SAFE_X1, CONTENT_Y1), outline=(0, 229, 255, 220), width=3)
    d.rectangle((SAFE_X0, LOWER_THIRD_Y, SAFE_X1, CAPTION_BOTTOM), outline=(255, 213, 0, 220), width=3)
    # Key lines
    for y, label in (
        (SAFE_Y0, "y=288 top 15%"),
        (CONTENT_Y1, "y=1080 content"),
        (LOWER_THIRD_Y, "y=1150 lower-third"),
        (CAPTION_BOTTOM, "y=1350 captions"),
        (SAFE_Y1, "y=1440 bottom 25%"),
    ):
        d.line((0, y, WIDTH, y), fill=(255, 255, 255, 180), width=2)
    d.line((SAFE_X1, 0, SAFE_X1, HEIGHT), fill=(255, 255, 255, 180), width=2)
    d.line((SAFE_X0, 0, SAFE_X0, HEIGHT), fill=(255, 255, 255, 120), width=2)
    label_font = font("bold", 22)
    d.text((SAFE_X0 + 8, SAFE_Y0 + 8), "SAFE text area  x<=918  288<=y<=1440", font=label_font, fill=(255, 255, 255, 240))
    return canvas.convert("RGB")


def find_scene_at(scenes: list[dict], t: float) -> tuple[int, dict]:
    for i, s in enumerate(scenes):
        if t < s["end"] or i == len(scenes) - 1:
            return i, s
    return len(scenes) - 1, scenes[-1]


def render_frame_at(t: float, scenes: list[dict], theme: dict, chrome: Chrome, words: list[Word], script: str = "") -> Image.Image:
    # Identify primary scene and possible incoming scene for a cross-fade.
    idx, scene = find_scene_at(scenes, t)
    t_local = t - scene["start"]
    duration = max(0.01, scene["end"] - scene["start"])
    frame = render_scene_frame(scene, t_local, duration, theme, chrome)

    if idx + 1 < len(scenes):
        nxt = scenes[idx + 1]
        fade_start = nxt["start"] - TRANSITION
        if fade_start < scene["start"]:
            fade_start = scene["start"] + max(0.0, duration - TRANSITION)
        if t >= fade_start and t < nxt["start"] + 0.001:
            # blend toward the incoming scene (which starts at t_local=0..transition)
            alpha = (t - fade_start) / max(0.001, nxt["start"] - fade_start)
            alpha = max(0.0, min(1.0, alpha))
            incoming = render_scene_frame(nxt, max(0.0, t - nxt["start"] + TRANSITION * 0.15), max(0.01, nxt["end"] - nxt["start"]), theme, chrome)
            frame = Image.blend(frame, incoming, alpha)

    hide = (scene.get("visual") or "").lower() == "endcard" and t >= scene["start"] + 0.15
    draw_captions(frame, words, t, theme, hide=hide, script=script)
    return frame


def encode_video(out_mp4: Path, duration: float, scenes: list[dict], theme: dict,
                 chrome: Chrome, words: list[Word], wav_path: Path, script: str = "") -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS),
        "-i", "pipe:0",
        "-i", str(wav_path),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "18",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-t", f"{duration:.3f}",
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    n_frames = int(round(duration * FPS))
    try:
        for i in range(n_frames):
            t = i / FPS
            frame = render_frame_at(t, scenes, theme, chrome, words, script=script)
            proc.stdin.write(frame.tobytes())
            if i % 30 == 0:
                print(f"  rendered {i}/{n_frames} ({t:.1f}s)", flush=True)
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
        stderr = proc.stderr.read() if proc.stderr else b""
        stdout = proc.stdout.read() if proc.stdout else b""
        proc.wait()
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {stderr.decode('utf-8', 'replace')[-2000:]}")
    except BrokenPipeError as exc:
        stderr = proc.stderr.read() if proc.stderr else b""
        raise RuntimeError(f"ffmpeg pipe broke: {stderr.decode('utf-8', 'replace')[-2000:]}") from exc


def make_contact_sheet(out_png: Path, scenes: list[dict], theme: dict, chrome: Chrome,
                       words: list[Word], duration: float, script: str = "") -> list[float]:
    """Three frames: hook, a middle scene, end card."""
    hook = scenes[0]
    end = scenes[-1]
    mid_candidates = [s for s in scenes if s is not hook and s is not end]
    mid = mid_candidates[len(mid_candidates) // 2] if mid_candidates else scenes[len(scenes) // 2]
    times = [
        hook["start"] + min(1.1, 0.45 * (hook["end"] - hook["start"])),
        mid["start"] + 0.45 * (mid["end"] - mid["start"]),
        end["start"] + min(1.2, 0.55 * (end["end"] - end["start"])),
    ]
    times = [max(0.0, min(duration - 1 / FPS, t)) for t in times]
    labels = ["HOOK", "MIDDLE", "END CARD"]
    frames = [render_frame_at(t, scenes, theme, chrome, words, script=script) for t in times]

    thumb_w, thumb_h = 540, 960
    gap, header = 24, 64
    sheet = Image.new("RGB", (gap + 3 * (thumb_w + gap), header + thumb_h + gap), (8, 8, 16))
    d = ImageDraw.Draw(sheet)
    title_font = font("bold", 28)
    for i, (fr, lab, t) in enumerate(zip(frames, labels, times)):
        thumb = fr.resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
        x = gap + i * (thumb_w + gap)
        d.text((x, 16), f"{lab}  {t:.1f}s", font=title_font, fill=(255, 255, 255))
        sheet.paste(thumb, (x, header))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png, "PNG")
    # Debug contact sheet with YouTube overlay guides (not used in the video).
    debug_frames = [overlay_safe_guides(fr) for fr in frames]
    debug_sheet = Image.new("RGB", sheet.size, (8, 8, 16))
    dd = ImageDraw.Draw(debug_sheet)
    title_font = font("bold", 28)
    for i, (fr, lab, t) in enumerate(zip(debug_frames, labels, times)):
        thumb = fr.resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
        x = gap + i * (thumb_w + gap)
        dd.text((x, 16), f"{lab}  {t:.1f}s", font=title_font, fill=(255, 255, 255))
        debug_sheet.paste(thumb, (x, header))
    debug_path = out_png.with_name(out_png.stem + "-debug.png")
    debug_sheet.save(debug_path, "PNG")
    # Also write the three full-res QA frames, plain and with guides.
    qa_dir = out_png.parent
    names = ["qa-hook.png", "qa-middle.png", "qa-end.png"]
    for fr, name in zip(frames, names):
        fr.save(qa_dir / name, "PNG")
        overlay_safe_guides(fr).save(qa_dir / name.replace(".png", "-guides.png"), "PNG")
    return times


def probe(path: Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,width,height,r_frame_rate,pix_fmt",
        "-show_entries", "format=duration,bit_rate",
        "-of", "json",
        str(path),
    ]
    audio_cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels",
        "-of", "json",
        str(path),
    ]
    video = json.loads(subprocess.check_output(cmd))
    audio = json.loads(subprocess.check_output(audio_cmd))
    vs = video["streams"][0]
    fmt = video["format"]
    num, den = vs["r_frame_rate"].split("/")
    fps = float(num) / float(den)
    as_ = audio["streams"][0] if audio.get("streams") else {}
    return {
        "duration": float(fmt.get("duration", 0)),
        "width": int(vs["width"]),
        "height": int(vs["height"]),
        "fps": fps,
        "video_codec": vs.get("codec_name"),
        "pix_fmt": vs.get("pix_fmt"),
        "audio_codec": as_.get("codec_name"),
        "sample_rate": int(as_["sample_rate"]) if as_.get("sample_rate") else None,
        "channels": as_.get("channels"),
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def script_hash(text: str, tts: dict) -> str:
    key = json.dumps({"text": text, "tts": tts}, sort_keys=True)
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def write_output_json(path: Path, data: dict, theme: dict, probe_info: dict, extra: dict) -> None:
    payload = {
        "slug": data.get("slug"),
        "topic": theme["key"],
        "theme": {
            "key": theme["key"],
            "tag": theme.get("tag"),
            "gradient": theme.get("gradient"),
            "text": theme.get("text"),
            "accent": theme.get("accent"),
        },
        "title": data.get("title"),
        "description": data.get("description"),
        "tags": data.get("tags"),
        "playlist": theme.get("playlist") or data.get("playlist"),
        "source_urls": data.get("source_urls") or [],
        "script": data.get("script"),
        "tts": extra.get("tts"),
        "duration": probe_info.get("duration"),
        "video": probe_info,
        "contact_sheet_times": extra.get("contact_sheet_times"),
        "scenes": [
            {"id": s.get("id"), "start": s.get("start"), "end": s.get("end"), "headline": s.get("headline")}
            for s in extra.get("scenes") or []
        ],
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a Naveen Daily YouTube Short from a JSON script.")
    parser.add_argument("script_json", type=Path, help="Path to the Short's JSON script")
    parser.add_argument("--themes", type=Path, default=DEFAULT_THEMES)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--piper-voice", type=Path, default=DEFAULT_VOICE_PATH, help="Piper ONNX voice, used only as a fallback")
    parser.add_argument("--voice", dest="tts_voice", default=None, help="Override TTS voice name (default: Neerja from themes.json)")
    parser.add_argument("--output-name", default=None, help="Output file stem (default: JSON slug)")
    parser.add_argument("--logo", type=Path, default=DEFAULT_LOGO)
    parser.add_argument("--skip-tts", action="store_true", help="Reuse a cached WAV if present")
    args = parser.parse_args(argv)

    data = json.loads(args.script_json.read_text())
    themes, file_voice = load_config(args.themes)
    theme = resolve_theme(themes, data.get("topic"))
    # Playlist always follows the theme table.
    data["playlist"] = theme["playlist"]
    slug = args.output_name or data.get("slug") or args.script_json.stem
    script = (data.get("script") or "").strip()
    if not script:
        raise SystemExit("JSON is missing a 'script' field")
    if not data.get("scenes"):
        raise SystemExit("JSON is missing a 'scenes' list")

    tts_opts = dict(data.get("tts") or {})
    if args.tts_voice:
        tts_opts["voice"] = args.tts_voice
    voice_cfg = resolve_voice(file_voice, tts_opts)
    length_scale = float(tts_opts.get("length_scale", 1.12))
    sentence_silence = float(tts_opts.get("sentence_silence", 0.28))

    work = args.work_dir / slug
    work.mkdir(parents=True, exist_ok=True)
    wav_raw = work / "voice-raw.wav"
    wav_pad = work / "voice.wav"
    words_json = work / "words.json"
    edge_media = work / "voice-edge.mp3"

    h = script_hash(script, {"voice": voice_cfg, "length_scale": length_scale, "sentence_silence": sentence_silence})
    stamp = work / "tts.stamp"

    need_tts = not (args.skip_tts and wav_raw.exists())
    if stamp.exists() and stamp.read_text().strip() == h and wav_raw.exists():
        need_tts = False
        print("Reusing cached voiceover")

    timing_source = "cached"
    tts_meta = {"engine": voice_cfg.get("engine"), "voice": voice_cfg.get("name"), "rate": voice_cfg.get("rate")}

    if need_tts:
        used = None
        edge_words = None
        engine = (voice_cfg.get("engine") or "edge-tts").lower()
        if engine in ("edge-tts", "edge", "neerja"):
            candidates = [voice_cfg.get("name") or DEFAULT_VOICE["name"]]
            fb = voice_cfg.get("fallback")
            if fb and fb not in candidates:
                candidates.append(fb)
            rate = voice_cfg.get("rate") or DEFAULT_VOICE["rate"]
            last_err = None
            for name in candidates:
                try:
                    print(f"Synthesising voiceover with edge-tts {name} (rate {rate})…")
                    edge_words = synthesise_edge(script, edge_media, name, rate)
                    transcode_to_wav(edge_media, wav_raw)
                    used = {"engine": "edge-tts", "voice": name, "rate": rate, "timing": "WordBoundary"}
                    break
                except Exception as exc:
                    last_err = exc
                    print(f"edge-tts {name} failed: {exc}", file=sys.stderr)
            if used is None:
                print(f"edge-tts failed from this box ({last_err}); falling back to piper.", file=sys.stderr)
        if used is None:
            piper_path = args.piper_voice if hasattr(args, "piper_voice") else DEFAULT_VOICE_PATH
            if not piper_path.exists():
                raise SystemExit(f"No TTS available: edge-tts failed and piper voice not found: {piper_path}")
            print(f"Synthesising voiceover with piper-tts {piper_path.name}…")
            synthesise(script, wav_raw, piper_path, length_scale, sentence_silence)
            used = {"engine": "piper-tts", "voice": piper_path.name, "length_scale": length_scale, "sentence_silence": sentence_silence, "timing": "faster-whisper"}
            edge_words = None
        tts_meta = used
        stamp.write_text(h)
        if edge_words is not None:
            (work / "edge-words.json").write_text(json.dumps([w.__dict__ for w in edge_words], indent=2))
    else:
        # Reconstruct timing source from cache if possible.
        cached_edge = work / "edge-words.json"
        if cached_edge.exists():
            raw = json.loads(cached_edge.read_text())
            edge_words = [Word(**w) for w in raw]
            tts_meta["timing"] = "WordBoundary (cached)"
        else:
            edge_words = None

    pad_wav(wav_raw, wav_pad, end_pad=END_PAD)
    audio_dur = wav_duration(wav_pad)
    n_script_words = len(re.findall(r"[A-Za-z0-9]+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?", script))
    # WPM against the unpadded raw voiceover so the end hold doesn't deflate the pace.
    raw_dur = wav_duration(wav_raw)
    wpm = (n_script_words / (raw_dur / 60.0)) if raw_dur > 0 else 0.0
    print(f"Voiceover duration (raw {raw_dur:.2f}s, with pad {audio_dur:.2f}s), {wpm:.1f} wpm")
    tts_meta["wpm"] = round(wpm, 1)
    tts_meta["raw_duration"] = round(raw_dur, 3)

    if edge_words:
        print("Using edge-tts WordBoundary timings for captions.")
        words = words_from_edge(script, edge_words)
        timing_source = "edge-tts WordBoundary"
    else:
        print("Aligning words with faster-whisper (base, CPU)…")
        whispered = whisper_words(wav_raw)
        words = align_script_to_whisper(script, whispered)
        timing_source = "faster-whisper"
    tts_meta["timing"] = timing_source
    for w in words:
        w.end = min(audio_dur, w.end)
        w.start = min(w.start, w.end)
    words_json.write_text(json.dumps([w.__dict__ for w in words], indent=2))
    print("Aligned words (first 16):")
    for w in words[:16]:
        print(f"  {w.start:5.2f}-{w.end:5.2f}  {w.text}")

    scenes = assign_scene_times(data["scenes"], words, script, audio_dur)
    for s in scenes:
        print(f"  scene {s.get('id')}: {s['start']:.2f}–{s['end']:.2f}s  {s.get('headline','')[:60]}")

    logo_notes: list[str] = []
    chrome = prepare_chrome(theme, args.logo, logo_notes)
    attach_brand(chrome, data)
    for note in logo_notes:
        print("NOTE:", note)

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    mp4_path = out_dir / f"{slug}.mp4"
    sheet_path = out_dir / f"{slug}-contact.png"
    meta_path = out_dir / f"{slug}.json"

    print(f"Rendering {mp4_path}…")
    encode_video(mp4_path, audio_dur, scenes, theme, chrome, words, wav_pad, script=script)

    times = make_contact_sheet(sheet_path, scenes, theme, chrome, words, audio_dur, script=script)
    info = probe(mp4_path)
    print("ffprobe:", json.dumps(info, indent=2))
    write_output_json(
        meta_path,
        data,
        theme,
        info,
        extra={
            "tts": tts_meta,
            "contact_sheet_times": times,
            "scenes": scenes,
            "notes": logo_notes,
        },
    )
    print(f"Wrote {mp4_path}")
    print(f"Wrote {sheet_path}")
    print(f"Wrote {meta_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
