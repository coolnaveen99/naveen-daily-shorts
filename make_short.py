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
#
# Layout A — split-stage command deck (Shorts only):
#   navy canvas        #0A1128
#   progress bar       y 298–308
#   header             y 326–460  64px ND logo + 2-line title + step pill N/M
#   upper photo card   y 480–902  radius 24, no text on the photo
#   lower stage card   y 940–1228 terminal (CLI) or numbered step + 1-line action
#   captions           y 1288–1400  2–3 word ALL CAPS, active word green
#   credit             y 1412      one tiny grey line, or omitted
SAFE_X0 = 54
SAFE_X1 = 918
SAFE_Y0 = 288
SAFE_Y1 = 1440
SAFE_W = SAFE_X1 - SAFE_X0  # 864
PROGRESS_Y0, PROGRESS_Y1 = 298, 308
HEADER_Y0, HEADER_Y1 = 326, 460
LOGO_SIZE = 64
END_LOGO_SIZE = 140
PHOTO_Y0, PHOTO_Y1 = 480, 902
STAGE_Y0, STAGE_Y1 = 940, 1228
CARD_RADIUS = 24
CAPTION_TOP = 1288
CAPTION_BOTTOM = 1400
CREDIT_Y = 1412
TITLE_MAX_LINES = 2
CAPTION_MAX_WORDS = 3
MIN_TEXT_CONTRAST = 7.0
FULLBLEED_BLUR = 40
FULLBLEED_MAX_BRIGHTNESS = 0.25
RESULT_FIRST_SECONDS = 2.0
# Layout A brand colours.
BRAND_NAVY = (10, 17, 40)       # #0A1128
BRAND_NAVY_DEEP = (7, 12, 30)
CARD_RGB = (19, 28, 49)         # #131C31
BORDER_RGB = (30, 58, 138)      # #1E3A8A
TERMINAL_RGB = (11, 17, 32)     # #0B1120
GREEN_RGB = (34, 197, 94)       # #22C55E
BLUE_RGB = (56, 189, 248)       # #38BDF8
WHITE_RGB = (255, 255, 255)
CREDIT_RGB = (148, 163, 184)    # #94A3B8
TRACK_RGB = (30, 41, 62)
PLATE_RGB = CARD_RGB            # caption plate; titles sit on navy
SAFE_ACCENT = GREEN_RGB         # 7.4:1 on the caption plate, 8.2:1 on navy
# Back-compat aliases (header = title band, photo card = CARD_*).
TITLE_Y0, TITLE_Y1 = HEADER_Y0, HEADER_Y1
CARD_Y0, CARD_Y1 = PHOTO_Y0, PHOTO_Y1
CONTENT_Y0, CONTENT_Y1 = HEADER_Y0, STAGE_Y1
LOWER_THIRD_Y = CREDIT_Y
BADGE_Y = 361
BADGE_SIZE = LOGO_SIZE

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
    ROOT / "fonts" / "JetBrainsMono" / "JetBrainsMono-VariableFont_wght.ttf",
    Path("/usr/share/fonts/truetype/sand-box/google/JetBrains Mono/JetBrainsMono-VariableFont_wght.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
)

MONT_PATH = _first_existing(
    ROOT / "fonts" / "Montserrat" / "Montserrat-VariableFont_wght.ttf",
    Path("/usr/share/fonts/truetype/sand-box/google/Montserrat/Montserrat-VariableFont_wght.ttf"),
)
INTER_PATH = _first_existing(
    ROOT / "fonts" / "Inter" / "Inter-VariableFont_opsz,wght.ttf",
    Path("/usr/share/fonts/truetype/sand-box/google/Inter/Inter-VariableFont_opsz,wght.ttf"),
)
JB_PATH = _first_existing(
    ROOT / "fonts" / "JetBrainsMono" / "JetBrainsMono-VariableFont_wght.ttf",
    Path("/usr/share/fonts/truetype/sand-box/google/JetBrains Mono/JetBrainsMono-VariableFont_wght.ttf"),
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


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """WCAG 2.x relative luminance."""
    def lin(channel: int) -> float:
        c = max(0.0, min(255.0, float(channel))) / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    """WCAG contrast ratio between two sRGB colours."""
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def contrast_ok(fg: tuple[int, int, int], bg: tuple[int, int, int], minimum: float = MIN_TEXT_CONTRAST) -> bool:
    return contrast_ratio(fg, bg) >= minimum


def readable_accent(accent, plate: tuple[int, int, int] = PLATE_RGB) -> tuple[int, int, int]:
    """Return the theme accent if it meets 7:1 on the plate, else brand green."""
    if isinstance(accent, str):
        accent_rgb = hex_to_rgb(accent)
    else:
        accent_rgb = tuple(int(c) for c in accent[:3])
    if contrast_ok(accent_rgb, plate):
        return accent_rgb
    return SAFE_ACCENT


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
    fnt = ImageFont.truetype(str(MONO_FONT), size=size)
    try:
        if JB_PATH and Path(MONO_FONT) == Path(JB_PATH):
            fnt.set_variation_by_axes([500])
    except Exception:
        pass
    return fnt


def _var_font(path: Path | None, size: int, weight: int, fallback_weight: str = "extrabold",
              opsz: float | None = None) -> ImageFont.FreeTypeFont:
    if path is None or not Path(path).exists():
        return font(fallback_weight, size)
    fnt = ImageFont.truetype(str(path), size=size)
    try:
        values = []
        for axis in fnt.get_variation_axes():
            name = axis.get("name") or b""
            if isinstance(name, bytes):
                name = name.decode("utf-8", "replace")
            name = str(name).lower()
            if "optical" in name:
                lo, hi = axis["minimum"], axis["maximum"]
                val = opsz if opsz is not None else min(hi, max(lo, size * 0.4))
                values.append(val)
            elif "weight" in name:
                values.append(float(weight))
            else:
                values.append(axis["default"])
        if values:
            fnt.set_variation_by_axes(values)
    except Exception:
        pass
    return fnt


def font_montserrat(size: int, weight: int = 800) -> ImageFont.FreeTypeFont:
    return _var_font(MONT_PATH, size, weight, fallback_weight="extrabold")


def font_inter(size: int, weight: int = 600) -> ImageFont.FreeTypeFont:
    return _var_font(INTER_PATH, size, weight, fallback_weight="semibold")


def font_mono(size: int, weight: int = 500) -> ImageFont.FreeTypeFont:
    return _var_font(JB_PATH, size, weight, fallback_weight="semibold")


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


_TITLE_STOP = {
    "the", "a", "an", "and", "or", "to", "of", "for", "in", "on", "your", "you",
    "with", "from", "this", "that", "is", "are", "be", "into", "at", "as", "it",
    "its", "if", "by", "how", "why", "what", "when", "then", "than", "but",
}


def fit_title_lines(text: str, weight: str, max_width: int, max_size: int, min_size: int,
                    max_lines: int = TITLE_MAX_LINES) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
    """At most `max_lines` of title; shrink the font, then ellipsize."""
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        fnt = font(weight, max_size)
        return fnt, [], max_size
    dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    for size in range(max_size, min_size - 1, -2):
        fnt = font(weight, size)
        lines = wrap_text(text, fnt, max_width)
        if len(lines) <= max_lines and all(text_size(dummy, line, fnt)[0] <= max_width for line in lines):
            return fnt, lines, size
    fnt = font(weight, min_size)
    lines = wrap_text(text, fnt, max_width)
    if len(lines) <= max_lines:
        return fnt, lines, min_size
    kept = lines[:max_lines]
    last = kept[-1]
    while last and text_size(dummy, last.rstrip() + "…", fnt)[0] > max_width:
        if " " in last:
            last = last.rsplit(" ", 1)[0]
        else:
            last = last[:-1]
    kept[-1] = (last.rstrip(" ,;:.") + "…") if last else "…"
    return fnt, kept, min_size


def pick_key_words(text: str) -> set[str]:
    """Words to paint in the brand accent (channel name, or the strongest content word)."""
    raw = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?", text or "")
    lower = [w.lower() for w in raw]
    if "naveen" in lower and "daily" in lower:
        return {"naveen", "daily"}
    scored = []
    for w in raw:
        lw = w.lower()
        if lw in _TITLE_STOP or len(lw) < 3:
            continue
        scored.append((int(w[:1].isupper()) * 2 + min(len(w), 12), w))
    if not scored:
        return set()
    scored.sort(reverse=True)
    return {scored[0][1].lower()}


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


def synthesise_edge(text: str, media_path: Path, voice_name: str, rate: str, pitch: str = "+0Hz", volume: str = "+0%") -> list["Word"]:
    """Speak `text` with the current edge-tts neural voice and word timings."""
    import edge_tts

    media_path.parent.mkdir(parents=True, exist_ok=True)

    async def _run() -> list[Word]:
        communicate = edge_tts.Communicate(
            text, voice_name, rate=rate, pitch=pitch, volume=volume,
            boundary="WordBoundary", connect_timeout=10, receive_timeout=60, max_retries=3,
        )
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
    episode_title: str = ""
    result_line: str = ""
    presenter: Image.Image | None = None
    presenter_id: str = ""
    amplitude: object = None  # np.ndarray of per-frame RMS, or None
    clip_pack: object = None  # pipeline.presenter_clips.ClipPack or None
    scenes: list | None = None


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
        if path.is_file():
            paths.append(path)
    for scene in data.get("scenes") or []:
        path = Path(scene.get("background") or "")
        if path.is_file():
            paths.append(path)
    for path in paths:
        key = str(path)
        if key in out:
            continue
        try:
            # Photos are shown only inside the framed card, so keep them sharp.
            out[key] = prepare_cover(Image.open(path), over_w, over_h)
        except Exception as exc:  # noqa: BLE001
            print(f"NOTE: could not open background {path}: {exc}")
    return out


def apply_text_scrim(im: Image.Image, strength: float = 0.64) -> Image.Image:
    """Darken a photo. Kept as a helper; the template no longer puts text on photos."""
    arr = np.asarray(im.convert("RGB")).astype(np.float32)
    h = arr.shape[0]
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    top = np.clip(1.0 - y / 0.28, 0.0, 1.0)
    bot = np.clip((y - 0.55) / 0.45, 0.0, 1.0)
    factor = 1.0 - strength * (0.70 + 0.20 * top + 0.16 * bot)
    out = (arr * factor).clip(0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def mean_brightness(im: Image.Image) -> float:
    arr = np.asarray(im.convert("RGB"), dtype=np.float32)
    return float(arr.mean() / 255.0)


def flatten_fullbleed(im: Image.Image, blur: int = FULLBLEED_BLUR,
                      max_brightness: float = FULLBLEED_MAX_BRIGHTNESS) -> Image.Image:
    """Safety path only: blur >= 40px and darken to <= 25% brightness."""
    out = im.convert("RGB").filter(ImageFilter.GaussianBlur(radius=max(blur, FULLBLEED_BLUR)))
    arr = np.asarray(out, dtype=np.float32)
    current = float(arr.mean() / 255.0)
    if current > max_brightness:
        arr *= max_brightness / max(current, 1e-6)
    return Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGB")


def brand_navy_canvas(width: int = WIDTH, height: int = HEIGHT) -> Image.Image:
    """Solid/near-solid brand navy with a subtle vertical gradient."""
    return build_gradient(width, height, BRAND_NAVY, BRAND_NAVY_DEEP)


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
    # Canvas is brand navy; photos are never used as the full-bleed background.
    gradient = brand_navy_canvas(WIDTH, HEIGHT)
    if logo_path and logo_path.exists():
        logo = load_logo(logo_path, LOGO_SIZE)
        logo_small = load_logo(logo_path, END_LOGO_SIZE)
    else:
        logo_missing_note.append("ND logo file was missing; used a generated ND badge instead.")
        logo = make_nd_badge(LOGO_SIZE, theme)
        logo_small = make_nd_badge(END_LOGO_SIZE, theme)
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


def draw_chrome(im: Image.Image, theme: dict, chrome: Chrome, include_lower_third: bool = False) -> None:
    """One badge row: ND logo + 'NAVEEN DAILY' on the left, topic tag on the right.

    Everything stays at y >= 288 and x <= 918. No second badge, no lower-third
    (the channel name lives in this row so it cannot collide with captions).
    """
    canvas = im.convert("RGBA")
    d = ImageDraw.Draw(canvas)

    logo = chrome.logo
    logo_x, logo_y = SAFE_X0, BADGE_Y
    # Scale down if a previously cached larger logo is passed in.
    if logo.size[1] > BADGE_SIZE or logo.size[0] > BADGE_SIZE:
        logo = logo.copy()
        logo.thumbnail((BADGE_SIZE, BADGE_SIZE), Image.Resampling.LANCZOS)
    canvas.paste(logo, (logo_x, logo_y), logo)

    tag = theme.get("tag") or theme["key"]
    tag_font = font("bold", 24)
    pad_x, pad_y = 16, 7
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

    name_font = font("extrabold", 28)
    name = "NAVEEN DAILY"
    nw, nh = text_size(d, name, name_font)
    name_x = logo_x + logo.size[0] + 16
    name_y = logo_y + (logo.size[1] - nh) // 2
    # Drop the wordmark if it would collide with the HOW-TO tag.
    if name_x + nw + 16 <= tag_x:
        _stroke_text(d, (name_x, name_y), name, name_font, (255, 255, 255), 255, stroke=2)

    im.paste(canvas.convert("RGB"))


def draw_standard_title(im: Image.Image, text: str, theme: dict, t_local: float,
                        kicker: str | None = None) -> None:
    """Max-2-line title on a solid dark plate in the upper safe band."""
    _, alpha = appear(t_local, 0.28)
    inner_w = SAFE_W - 40
    fnt, lines, size = fit_title_lines(text, "black", inner_w, 86, 40, TITLE_MAX_LINES)
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    line_h = text_size(d, "Ag", fnt)[1] + int(size * 0.16)
    kicker_h = 0
    kicker_font = font("bold", 22)
    if kicker:
        kicker_h = text_size(d, kicker.upper(), kicker_font)[1] + 12
    block_h = kicker_h + line_h * max(1, len(lines))
    pad = 22
    plate_top = TITLE_Y0
    plate_bot = min(TITLE_Y1, plate_top + block_h + pad * 2)
    # Solid plate — never transparent over a photo.
    d.rounded_rectangle((SAFE_X0, plate_top, SAFE_X1, plate_bot), radius=28, fill=(*PLATE_RGB, 255))
    y = plate_top + pad
    accent = readable_accent(theme.get("accent_rgb") or theme.get("accent"), PLATE_RGB)
    if kicker:
        d.text((SAFE_X0 + pad, y), kicker.upper(), font=kicker_font, fill=(*accent, alpha))
        y += kicker_h
    keys = pick_key_words(" ".join(lines))
    for line in lines:
        x = SAFE_X0 + pad
        words = line.split()
        space = text_size(d, " ", fnt)[0]
        for i, word in enumerate(words):
            tokens = {t.lower() for t in re.findall(r"[A-Za-z0-9']+", word)}
            fill = accent if (tokens & keys) else theme["text_rgb"]
            if not contrast_ok(fill, PLATE_RGB):
                fill = (255, 255, 255)
            _stroke_text(d, (x, y), word, fnt, fill, alpha, stroke=2)
            x += text_size(d, word, fnt)[0] + space
        y += line_h
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))


def draw_image_card(im: Image.Image, photo: Image.Image | None, theme: dict,
                    t_local: float, duration: float, motion: str) -> None:
    """Framed rounded card in the middle band. No typography is drawn on the photo."""
    x0, y0, x1, y1 = SAFE_X0, CARD_Y0, SAFE_X1, CARD_Y1
    w, h = x1 - x0, y1 - y0
    radius = 36
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    # Frame sits on navy; inner fill is deep navy if there is no photo.
    d.rounded_rectangle((x0 - 5, y0 - 5, x1 + 5, y1 + 5), radius=radius + 4, fill=(0, 0, 0, 255))
    d.rounded_rectangle((x0 - 5, y0 - 5, x1 + 5, y1 + 5), radius=radius + 4,
                        outline=rgba(theme["accent"], 220), width=5)
    im.paste(Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB"))
    inner = Image.new("RGB", (w, h), BRAND_NAVY_DEEP)
    if photo is not None:
        # Ken Burns inside the card only (cover-crop from the source photo).
        src = photo.convert("RGB")
        # Build a slightly oversized cover, then crop.
        scale = max((w * 1.12) / src.size[0], (h * 1.12) / src.size[1])
        nw, nh = max(w, int(src.size[0] * scale + 0.5)), max(h, int(src.size[1] * scale + 0.5))
        src = src.resize((nw, nh), Image.Resampling.LANCZOS)
        progress = 0 if duration <= 0 else max(0.0, min(1.0, t_local / duration))
        p = ease_in_out(progress)
        if motion == "zoom_out":
            zoom = lerp(1.10, 1.0, p)
        elif motion in {"slide_left", "slide_right", "slide_up"}:
            zoom = lerp(1.02, 1.08, p)
        else:
            zoom = lerp(1.0, 1.10, p)
        cw, ch = int(w * zoom), int(h * zoom)
        cw, ch = min(cw, nw), min(ch, nh)
        # Keep aspect of the card.
        if cw / ch > w / h:
            cw = int(ch * w / h)
        else:
            ch = int(cw * h / w)
        cw, ch = max(w, min(nw, cw)), max(h, min(nh, ch))
        cx, cy = nw / 2, nh / 2
        if motion == "slide_left":
            cx += lerp(-0.05, 0.05, p) * (nw - cw) / 2
        elif motion == "slide_right":
            cx += lerp(0.05, -0.05, p) * (nw - cw) / 2
        elif motion == "slide_up":
            cy += lerp(0.05, -0.04, p) * (nh - ch) / 2
        ix = int(max(0, min(nw - cw, cx - cw / 2)))
        iy = int(max(0, min(nh - ch, cy - ch / 2)))
        inner = src.crop((ix, iy, ix + cw, iy + ch)).resize((w, h), Image.Resampling.LANCZOS)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w, h), radius=radius, fill=255)
    im.paste(inner, (x0, y0), mask)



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
    """Paste a circular ND logo with a soft elliptical shadow (never a boxed square)."""
    w, h = logo.size
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse(
        (x - 2, y + 4, x + w + 2, y + h + 8),
        fill=(0, 0, 0, int(90 * alpha_k)),
    )
    overlay = Image.alpha_composite(overlay, sh.filter(ImageFilter.GaussianBlur(8)))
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
    """One tiny grey credit line under the caption slot. Never overlaps; drop if too long."""
    label = re.sub(r"\s+", " ", (text or "").strip())
    if not label:
        return
    # Long credits belong in the description, not on screen.
    if len(label) > 70:
        return
    fnt = font_inter(18, 500)
    dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    max_w = SAFE_W
    original = label
    while text_size(dummy, label, fnt)[0] > max_w and len(label) > 8:
        label = label[:-2].rstrip()
    if text_size(dummy, label, fnt)[0] > max_w:
        return
    if label != original:
        label = label.rstrip(" ,;:./") + "…"
        if text_size(dummy, label, fnt)[0] > max_w or len(label) < 10:
            return
    bbox = dummy.textbbox((0, 0), label, font=fnt)
    th = bbox[3] - bbox[1]
    # Sit under the caption slot and above the YouTube bottom overlay.
    if y < CAPTION_BOTTOM:
        y = CAPTION_BOTTOM + 8
    if y + th > SAFE_Y1 - 4:
        y = SAFE_Y1 - 4 - th
    if y < CAPTION_BOTTOM or y + th > SAFE_Y1:
        return
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.text((SAFE_X0 - bbox[0], y - bbox[1]), label, font=fnt, fill=(*CREDIT_RGB, 255))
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


def _wrap_words(text: str, fnt: ImageFont.FreeTypeFont, max_w: int,
                draw: ImageDraw.ImageDraw | None = None) -> list[str]:
    dummy = draw or ImageDraw.Draw(Image.new("RGB", (4, 4)))
    words = (text or "").split()
    if not words:
        return []
    lines, cur = [], words[0]
    for word in words[1:]:
        trial = f"{cur} {word}"
        if text_size(dummy, trial, fnt)[0] <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def fit_title_mont(text: str, max_width: int, max_size: int = 58, min_size: int = 36,
                   max_lines: int = TITLE_MAX_LINES) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
    dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    for size in range(max_size, min_size - 1, -1):
        fnt = font_montserrat(size, 800)
        lines = _wrap_words(text, fnt, max_width, dummy)
        if len(lines) <= max_lines and all(text_size(dummy, ln, fnt)[0] <= max_width for ln in lines):
            return fnt, lines, size
    fnt = font_montserrat(min_size, 800)
    lines = _wrap_words(text, fnt, max_width, dummy)[:max_lines]
    if lines:
        last = lines[-1]
        while last and text_size(dummy, last + "…", fnt)[0] > max_width:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        if last != (lines[-1] if lines else ""):
            lines[-1] = (last.rstrip() + "…") if last else "…"
    return fnt, lines or [text], min_size


def _rounded_rect(im: Image.Image, box: tuple[int, int, int, int], fill, radius: int,
                  outline=None, width: int = 3, shadow: bool = True) -> None:
    x0, y0, x1, y1 = box
    if shadow:
        sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        sd.rounded_rectangle((x0, y0 + 6, x1, y1 + 10), radius=radius, fill=(0, 0, 0, 90))
        sh = sh.filter(ImageFilter.GaussianBlur(6))
        im.paste(Image.alpha_composite(im.convert("RGBA"), sh).convert("RGB"))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=fill,
                        outline=outline, width=width if outline else 0)


def draw_progress(im: Image.Image, progress: float,
                  y0: int = PROGRESS_Y0, y1: int = PROGRESS_Y1) -> None:
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((SAFE_X0, y0, SAFE_X1, y1), radius=5, fill=TRACK_RGB)
    fill_x = int(SAFE_X0 + (SAFE_X1 - SAFE_X0) * max(0.0, min(1.0, progress)))
    if fill_x > SAFE_X0 + 8:
        d.rounded_rectangle((SAFE_X0, y0, fill_x, y1), radius=5, fill=GREEN_RGB)


def draw_pill(im: Image.Image, text: str, right: int, cy: int, fill=GREEN_RGB,
              ink=BRAND_NAVY, fnt: ImageFont.FreeTypeFont | None = None) -> int:
    d = ImageDraw.Draw(im)
    fnt = fnt or font_inter(26, 700)
    tw, th = text_size(d, text, fnt)
    pad_x, pad_y = 16, 8
    bw, bh = tw + pad_x * 2, th + pad_y * 2
    x1 = right
    x0 = x1 - bw
    y0 = cy - bh // 2
    d.rounded_rectangle((x0, y0, x1, y0 + bh), radius=bh // 2, fill=fill)
    bbox = d.textbbox((0, 0), text, font=fnt)
    tx = x0 + pad_x - bbox[0]
    ty = y0 + (bh - (bbox[3] - bbox[1])) // 2 - bbox[1]
    d.text((tx, ty), text, font=fnt, fill=ink)
    return x0


def draw_keyword_title(im: Image.Image, box: tuple[int, int, int, int], text: str,
                       keys: set[str] | None = None, size: int = 58, min_size: int = 36,
                       max_lines: int = TITLE_MAX_LINES,
                       fill=WHITE_RGB, accent=GREEN_RGB) -> None:
    x0, y0, x1, y1 = box
    d = ImageDraw.Draw(im)
    fnt, lines, _ = fit_title_mont(text, max(40, x1 - x0), size, min_size, max_lines)
    line_gap = max(4, int(fnt.size * 0.12))
    heights = []
    for ln in lines:
        bbox = d.textbbox((0, 0), ln, font=fnt)
        heights.append(bbox[3] - bbox[1])
    total = sum(heights) + line_gap * max(0, len(lines) - 1)
    y = y0 + max(0, ((y1 - y0) - total) // 2)
    keyset = {k.lower() for k in (keys or pick_key_words(text))}
    bbox0 = d.textbbox((0, 0), "Ag", font=fnt)
    space = text_size(d, " ", fnt)[0]
    for ln, lh in zip(lines, heights):
        x = x0
        for word in ln.split():
            tokens = {tok.lower() for tok in re.findall(r"[A-Za-z0-9']+", word)}
            color = accent if (tokens & keyset) else fill
            if not contrast_ok(color, BRAND_NAVY):
                color = WHITE_RGB
            bbox = d.textbbox((0, 0), word, font=fnt)
            d.text((x - bbox[0], y - bbox0[1]), word, font=fnt, fill=color)
            x += text_size(d, word, fnt)[0] + space
        y += lh + line_gap


def draw_a_header(im: Image.Image, title: str, keys: set[str] | None, pill: str | None,
                  chrome: "Chrome | None" = None, show_logo: bool = True) -> None:
    pill_left = SAFE_X1
    if pill:
        pill_left = draw_pill(im, pill, SAFE_X1, 393, fill=GREEN_RGB) - 16
    title_x0 = SAFE_X0
    if show_logo:
        logo = chrome.logo if chrome is not None else None
        if logo is None:
            logo = make_nd_badge(LOGO_SIZE, {"accent_rgb": GREEN_RGB, "tag_ink": "#0A1128"})
        elif logo.size[0] != LOGO_SIZE or logo.size[1] != LOGO_SIZE:
            logo = logo.resize((LOGO_SIZE, LOGO_SIZE), Image.Resampling.LANCZOS)
        paste_logo(im, logo, SAFE_X0, 361, 1.0)
        title_x0 = SAFE_X0 + LOGO_SIZE + 20
    draw_keyword_title(im, (title_x0, HEADER_Y0, pill_left, HEADER_Y1), title, keys=keys)


def _cover_kenburns(photo: Image.Image, w: int, h: int, t_local: float,
                    duration: float, motion: str) -> Image.Image:
    src = photo.convert("RGB")
    scale = max((w * 1.12) / src.size[0], (h * 1.12) / src.size[1])
    nw, nh = max(w, int(src.size[0] * scale + 0.5)), max(h, int(src.size[1] * scale + 0.5))
    src = src.resize((nw, nh), Image.Resampling.LANCZOS)
    progress = 0 if duration <= 0 else max(0.0, min(1.0, t_local / duration))
    p = ease_in_out(progress)
    if motion == "zoom_out":
        zoom = lerp(1.10, 1.0, p)
        pan_x, pan_y = 0.0, -0.04 * p
    elif motion == "slide_left":
        zoom, pan_x, pan_y = lerp(1.02, 1.08, p), lerp(-0.06, 0.06, p), 0.0
    elif motion == "slide_right":
        zoom, pan_x, pan_y = lerp(1.02, 1.08, p), lerp(0.06, -0.06, p), 0.0
    elif motion == "slide_up":
        zoom, pan_x, pan_y = lerp(1.02, 1.08, p), 0.0, lerp(0.06, -0.04, p)
    else:
        zoom, pan_x, pan_y = lerp(1.0, 1.10, p), 0.0, 0.0
    cw, ch = int(w * zoom), int(h * zoom)
    cw, ch = min(cw, nw), min(ch, nh)
    cx = (nw - cw) / 2 + pan_x * (nw - cw) / 2
    cy = (nh - ch) / 2 + pan_y * (nh - ch) / 2
    x0 = int(max(0, min(nw - cw, cx)))
    y0 = int(max(0, min(nh - ch, cy)))
    crop = src.crop((x0, y0, x0 + cw, y0 + ch))
    if crop.size != (w, h):
        crop = crop.resize((w, h), Image.Resampling.LANCZOS)
    return crop


def draw_photo_card(im: Image.Image, photo: Image.Image | None, t_local: float,
                    duration: float, motion: str) -> None:
    """Upper framed photo card. No typography is drawn on the photo."""
    x0, y0, x1, y1 = SAFE_X0, PHOTO_Y0, SAFE_X1, PHOTO_Y1
    w, h = x1 - x0, y1 - y0
    _rounded_rect(im, (x0, y0, x1, y1), CARD_RGB, CARD_RADIUS, outline=BORDER_RGB, width=3)
    if photo is None:
        return
    crop = _cover_kenburns(photo, w, h, t_local, duration, motion)
    mask = Image.new("L", (w, h), 0)
    inset = 3
    ImageDraw.Draw(mask).rounded_rectangle(
        (inset, inset, w - inset - 1, h - inset - 1),
        radius=max(0, CARD_RADIUS - inset),
        fill=255,
    )
    im.paste(crop, (x0, y0), mask)


def _draw_check(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int = 12) -> None:
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=GREEN_RGB)
    d.line((cx - 5, cy + 1, cx - 1, cy + 5), fill=BRAND_NAVY, width=3)
    d.line((cx - 1, cy + 5, cx + 6, cy - 4), fill=BRAND_NAVY, width=3)


def result_terminal_lines(result: str, command: str = "") -> list[tuple[str, tuple[int, int, int]]]:
    """Build terminal lines for a known outcome. Never invents a result."""
    lines: list[tuple[str, tuple[int, int, int]]] = []
    command = (command or "").strip()
    if command:
        lines.append((f"> {command}", CREDIT_RGB))
        lines.append(("", WHITE_RGB))
    text = (result or "").strip()
    if not text:
        return lines
    match = re.search(r"(https?://\S+)", text)
    if match:
        before = text[: match.start()].strip()
        url = match.group(1).rstrip(".,);")
        if before:
            lines.append((f"CHECK:{before}", GREEN_RGB))
            lines.append((f"   {url}", BLUE_RGB))
        else:
            lines.append((f"CHECK:{url}", BLUE_RGB))
    else:
        lines.append((f"CHECK:{text}", GREEN_RGB))
    return lines


def draw_terminal_card(im: Image.Image, lines: list[tuple[str, tuple[int, int, int]]],
                       badge: str | None = None, cmd_size: int = 34,
                       show_cursor: bool = False) -> None:
    x0, y0, x1, y1 = SAFE_X0, STAGE_Y0, SAFE_X1, STAGE_Y1
    _rounded_rect(im, (x0, y0, x1, y1), TERMINAL_RGB, CARD_RADIUS, outline=BORDER_RGB, width=3)
    d = ImageDraw.Draw(im)
    cy = y0 + 28
    r = 8
    for i, col in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
        cx = x0 + 28 + i * 28
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
    if badge:
        draw_pill(im, badge, x1 - 16, cy, fill=GREEN_RGB, ink=BRAND_NAVY, fnt=font_inter(20, 800))
    d.line((x0 + 16, y0 + 52, x1 - 16, y0 + 52), fill=(30, 45, 80), width=1)
    fnt = font_mono(cmd_size, 500)
    y = y0 + 72
    max_w = (x1 - x0) - 48
    for text, color in lines:
        check = text.startswith("CHECK:")
        body = text[6:].lstrip() if check else text
        indent = 36 if check else 0
        raw_lines = _wrap_words(body, fnt, max_w - indent, d) if body else [body]
        if not raw_lines:
            raw_lines = [body]
        for i, part in enumerate(raw_lines):
            if not part and not check:
                y += cmd_size // 2
                continue
            bbox = d.textbbox((0, 0), part or " ", font=fnt)
            lh = bbox[3] - bbox[1]
            if y + lh > y1 - 20:
                break
            if check and i == 0:
                _draw_check(d, x0 + 24 + 10, y + lh // 2, r=max(10, cmd_size // 3))
            d.text((x0 + 24 + indent - bbox[0], y - bbox[1]), part, font=fnt, fill=color)
            y += lh + 10
    if show_cursor and y + cmd_size < y1 - 16:
        bbox = d.textbbox((0, 0), "█", font=fnt)
        d.text((x0 + 24 - bbox[0], y - bbox[1]), "█", font=fnt, fill=WHITE_RGB)


def draw_action_card(im: Image.Image, step_n: int | None, action: str) -> None:
    """Non-CLI lower card: optional numbered step pill + one-line action."""
    x0, y0, x1, y1 = SAFE_X0, STAGE_Y0, SAFE_X1, STAGE_Y1
    _rounded_rect(im, (x0, y0, x1, y1), CARD_RGB, CARD_RADIUS, outline=BORDER_RGB, width=3)
    d = ImageDraw.Draw(im)
    text = re.sub(r"\s+", " ", (action or "").strip())
    pad = 28
    content_x = x0 + pad
    if step_n:
        label = f"STEP {int(step_n)}"
        fnt_p = font_inter(22, 800)
        tw, th = text_size(d, label, fnt_p)
        bh = th + 16
        bw = tw + 28
        px0, py0 = x0 + pad, y0 + pad
        d.rounded_rectangle((px0, py0, px0 + bw, py0 + bh), radius=bh // 2, fill=GREEN_RGB)
        bbox = d.textbbox((0, 0), label, font=fnt_p)
        d.text((px0 + 14 - bbox[0], py0 + (bh - (bbox[3] - bbox[1])) // 2 - bbox[1]),
               label, font=fnt_p, fill=BRAND_NAVY)
        text_top = py0 + bh + 22
    else:
        text_top = y0 + 36
    if not text:
        return
    max_w = (x1 - pad) - content_x
    fnt, lines, size = fit_title_mont(text, max_w, 44, 28, 2)
    # Prefer Inter for a 1-line action when it isn't a hook question, but Montserrat
    # ExtraBold stays readable for questions too.
    y = text_top
    line_gap = max(6, int(size * 0.16))
    for ln in lines:
        bbox = d.textbbox((0, 0), ln, font=fnt)
        if y + (bbox[3] - bbox[1]) > y1 - 20:
            break
        d.text((content_x - bbox[0], y - bbox[1]), ln, font=fnt, fill=WHITE_RGB)
        y += (bbox[3] - bbox[1]) + line_gap


def draw_end_stage(im: Image.Image, chrome: "Chrome") -> None:
    """Tight logo + wordmark card, matching Layout A-end."""
    box = (SAFE_X0, 600, SAFE_X1, 1120)
    _rounded_rect(im, box, CARD_RGB, CARD_RADIUS, outline=BORDER_RGB, width=3)
    logo = chrome.logo_small
    side = END_LOGO_SIZE
    if logo.size[0] != side or logo.size[1] != side:
        logo = logo.copy()
        logo.thumbnail((side, side), Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(im)
    name_f = font_montserrat(32, 800)
    name = "NAVEEN DAILY"
    nw, nh = text_size(d, name, name_f)
    stack = logo.size[1] + 22 + nh
    ly = 600 + (1120 - 600 - stack) // 2
    lx = SAFE_X0 + (SAFE_W - logo.size[0]) // 2
    paste_logo(im, logo, lx, ly, 1.0)
    bbox = d.textbbox((0, 0), name, font=name_f)
    d.text((SAFE_X0 + (SAFE_W - nw) // 2 - bbox[0], ly + logo.size[1] + 22 - bbox[1]),
           name, font=name_f, fill=WHITE_RGB)


def draw_static_caption(im: Image.Image, text: str, active: str | None = None, size: int = 64) -> None:
    """Fixed-slot ALL CAPS caption (end card uses a static line)."""
    d = ImageDraw.Draw(im)
    words = (text or "").upper().split()
    if not words:
        return
    fnt = font_montserrat(size, 800)
    space = text_size(d, " ", fnt)[0]
    widths = [text_size(d, w, fnt)[0] for w in words]
    total = sum(widths) + space * (len(words) - 1)
    while total > SAFE_W - 8 and size > 40:
        size -= 2
        fnt = font_montserrat(size, 800)
        space = text_size(d, " ", fnt)[0]
        widths = [text_size(d, w, fnt)[0] for w in words]
        total = sum(widths) + space * (len(words) - 1)
    pad_x, pad_y = 22, 12
    bw = min(SAFE_W, total + pad_x * 2)
    bbox = d.textbbox((0, 0), "Ag", font=fnt)
    th = bbox[3] - bbox[1]
    bh = th + pad_y * 2
    bx = SAFE_X0 + (SAFE_W - bw) // 2
    by = CAPTION_TOP + max(0, (CAPTION_BOTTOM - CAPTION_TOP - bh) // 2)
    if by + bh > CAPTION_BOTTOM:
        by = CAPTION_BOTTOM - bh
    if by < CAPTION_TOP:
        by = CAPTION_TOP
    d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=22, fill=CARD_RGB)
    x = bx + (bw - total) // 2
    ty = by + pad_y - bbox[1]
    active_l = (active or "").upper()
    for word, ww in zip(words, widths):
        color = GREEN_RGB if word == active_l or word.strip(".,?!") == active_l else WHITE_RGB
        if not contrast_ok(color, CARD_RGB):
            color = WHITE_RGB
        d.text((x, ty), word, font=fnt, fill=color)
        x += ww + space


def _sanitize_result_line(text: str) -> str:
    try:
        from pipeline.growth import has_meta_phrase, sanitize_spoken_text
    except Exception:
        label = re.sub(r"\s+", " ", (text or "").strip())
        return label if len(label.split()) <= 16 else ""
    label = sanitize_spoken_text(re.sub(r"\s+", " ", (text or "").strip()))
    if not label or has_meta_phrase(label) or len(label.split()) > 16:
        return ""
    return label


def prepare_short_layout(data: dict) -> dict:
    """Stamp Layout A fields onto each Shorts scene. Never invents a result."""
    scenes = data.get("scenes") or []
    title = (data.get("title") or data.get("headline") or "").strip()
    outcome = _sanitize_result_line(str(data.get("result") or ""))
    data["result"] = outcome
    body = [
        s for s in scenes
        if (s.get("visual") or "").lower() not in {"hook", "endcard"}
        and (s.get("id") or "") not in {"hook", "end"}
    ]
    step_m = len(body)
    body_i = 0
    for scene in scenes:
        visual = (scene.get("visual") or "").lower()
        sid = (scene.get("id") or "")
        is_end = visual == "endcard" or sid == "end"
        is_hook = visual == "hook" or sid == "hook"
        scene_result = _sanitize_result_line(str(scene.get("result") or ""))
        if is_end:
            scene["layout_progress"] = 1.0
            scene["layout_title"] = (
                scene.get("headline") or scene.get("narration")
                or "Follow Naveen Daily for a new tech trick every day"
            )
            scene["step_n"] = None
            scene["step_m"] = step_m or None
            scene["layout_result"] = ""
            scene["layout_action"] = ""
        elif is_hook:
            scene["layout_progress"] = 0.18 if step_m else 0.12
            scene["layout_title"] = (
                scene.get("hook_text") or scene.get("headline") or scene.get("narration") or title
            )
            scene["step_n"] = None
            scene["step_m"] = step_m or None
            scene["layout_result"] = scene_result or outcome
            scene["layout_action"] = scene["layout_title"]
        else:
            body_i += 1
            scene["step_n"] = body_i
            scene["step_m"] = step_m
            scene["layout_progress"] = body_i / max(1, step_m)
            scene["layout_title"] = title or scene.get("headline") or scene.get("narration") or ""
            scene["layout_action"] = scene.get("headline") or scene.get("narration") or ""
            scene["layout_result"] = scene_result
    return data


def _layout_fallbacks(scene: dict, chrome: "Chrome") -> dict:
    """Fill Layout A fields when prepare_short_layout was not called (tests)."""
    if scene.get("layout_title"):
        return scene
    visual = (scene.get("visual") or "").lower()
    title = chrome.episode_title or ""
    if visual == "hook":
        scene = dict(scene)
        scene.setdefault("layout_title", scene.get("hook_text") or scene.get("headline") or scene.get("narration") or title)
        scene.setdefault("layout_progress", 0.18)
        scene.setdefault("layout_result", scene.get("result") or chrome.result_line or "")
        scene.setdefault("layout_action", scene["layout_title"])
    elif visual == "endcard":
        scene = dict(scene)
        scene.setdefault(
            "layout_title",
            scene.get("headline") or scene.get("narration")
            or "Follow Naveen Daily for a new tech trick every day",
        )
        scene.setdefault("layout_progress", 1.0)
        scene.setdefault("layout_result", "")
        scene.setdefault("layout_action", "")
    else:
        scene = dict(scene)
        scene.setdefault("layout_title", title or scene.get("headline") or scene.get("narration") or "")
        scene.setdefault("layout_action", scene.get("headline") or scene.get("narration") or "")
        n, m = scene.get("step_n"), scene.get("step_m")
        scene.setdefault("layout_progress", (n / m) if n and m else 0.5)
        scene.setdefault("layout_result", scene.get("result") or "")
    return scene



def draw_talking_presenter(im: Image.Image, chrome: Chrome, scene: dict, t_local: float) -> None:
    """Place the presenter in the former photo-card band.

    Uses a pre-recorded gesture clip when the assigned outfit has a library;
    otherwise the still cutout with a cheap amplitude-driven talk pulse.
    """
    from pipeline.presenters import motion_at, transform_cutout, paste_cutout
    t_abs = float(scene.get("start") or 0.0) + max(0.0, t_local)
    band_h = PHOTO_Y1 - PHOTO_Y0
    target_h = max(80, band_h - 8)
    posed = None
    bob = 0.0
    pack = chrome.clip_pack
    if pack is not None:
        from pipeline.presenter_clips import fit_clip_frame, kind_track, sample_clip_frame
        env = chrome.amplitude
        duration = t_abs
        if chrome.scenes:
            duration = max(duration, max(float(s.get("end") or 0.0) for s in chrome.scenes))
        if env is not None and len(env) > 0:
            duration = max(duration, (len(env) - 1) / float(FPS))
        duration = max(duration, t_abs + 0.05)
        kinds = kind_track(chrome.scenes or [scene], env, FPS, duration, pack)
        idx = int(round(t_abs * FPS))
        idx = max(0, min(len(kinds) - 1, idx))
        rgb = sample_clip_frame(pack, kinds, FPS, idx)
        if rgb is not None:
            posed = fit_clip_frame(rgb, target_h)
    if posed is None:
        sprite = chrome.presenter
        if sprite is None:
            return
        amp = 0.0
        env = chrome.amplitude
        if env is not None and len(env) > 0:
            idx = int(round(t_abs * FPS))
            idx = max(0, min(int(len(env) - 1), idx))
            amp = float(env[idx])
        seed = sum(ord(c) for c in (chrome.presenter_id or "nd")) % 50
        motion = motion_at(t_abs, amp, seed=seed)
        posed = transform_cutout(
            sprite, scale=motion["scale"], tilt=motion["tilt"], blink=motion["blink"], target_h=target_h,
        )
        bob = motion["bob"]
    x = SAFE_X0 + (SAFE_W - posed.size[0]) // 2
    y = int(PHOTO_Y1 - posed.size[1] + bob)
    # Keep the figure inside the photo band (below the header, above the terminal).
    y = min(max(y, PHOTO_Y0), PHOTO_Y1 - 40)
    paste_cutout(im, posed, x, y)


def render_scene_frame(scene: dict, t_local: float, duration: float, theme: dict, chrome: Chrome) -> Image.Image:
    """Layout A: navy canvas, split-stage deck, result-first hook, no text on photos."""
    motion = scene.get("motion") or "zoom_in"
    visual = (scene.get("visual") or "typography").lower()
    scene = _layout_fallbacks(scene, chrome)
    im = brand_navy_canvas()

    title = scene.get("layout_title") or scene.get("headline") or scene.get("narration") or ""
    keys = pick_key_words(title)
    progress = float(scene.get("layout_progress") if scene.get("layout_progress") is not None else (1.0 if visual == "endcard" else 0.18))
    if visual == "endcard":
        progress = 1.0
    draw_progress(im, progress)

    step_n, step_m = scene.get("step_n"), scene.get("step_m")
    pill = f"{int(step_n)}/{int(step_m)}" if step_n and step_m and visual not in {"hook", "endcard"} else None
    draw_a_header(im, title, keys, pill, chrome=chrome, show_logo=(visual != "endcard"))

    if visual == "endcard":
        draw_end_stage(im, chrome)
        draw_static_caption(im, "FOLLOW DAILY", "FOLLOW")
        return im

    # Cartoon presenter in the former photo-card band. No background photos.
    draw_talking_presenter(im, chrome, scene, t_local)

    command = str(scene.get("command") or "").strip()
    outcome = str(scene.get("layout_result") or scene.get("result") or chrome.result_line or "").strip()
    # Result-first hook: when a result line exists, the hook (including the first
    # ~RESULT_FIRST_SECONDS) opens on that outcome with a WATCH THIS badge.
    # The result is never invented — if none was provided, the hook question is shown.
    if visual == "hook":
        if outcome:
            draw_terminal_card(im, result_terminal_lines(outcome, command), badge="WATCH THIS")
        else:
            draw_action_card(im, None, title)
    elif command:
        cursor = int(t_local * 2) % 2 == 0
        draw_terminal_card(im, [(f"> {command}", GREEN_RGB)], show_cursor=cursor)
    elif visual == "stats" and scene.get("stats"):
        # Keep rare non-tutorial visuals in the lower stage, never over the photo.
        draw_action_card(im, step_n, scene.get("layout_action") or title)
        # Overlay compact stats inside the already-drawn lower card if they fit.
        draw_stats(im, scene.get("stats") or [], theme, STAGE_Y0 + 88, t_local)
    elif visual == "cards" and scene.get("cards"):
        draw_action_card(im, step_n, scene.get("layout_action") or title)
        draw_cards(im, scene.get("cards") or [], theme, STAGE_Y0 + 88, t_local)
    else:
        draw_action_card(im, step_n, scene.get("layout_action") or scene.get("headline") or title)

    # Photo credits are omitted: Shorts no longer use background photos.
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


def caption_group_for(words: list[Word], current_idx: int, script: str, max_words: int = CAPTION_MAX_WORDS) -> list[Word]:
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
    # Keep groups at 2-3 words (Layout A ALL-CAPS slot). Never leave a 1-word leftover
    # when the sentence is long enough to split.
    if len(sent) <= max_words:
        return sent
    n = len(sent)
    sizes: list[int] = []
    remaining = n
    cap = max(2, max_words)
    while remaining > 0:
        if remaining <= cap:
            if remaining == 1 and sizes:
                sizes[-1] -= 1
                sizes.append(2)
                remaining = 0
            else:
                sizes.append(remaining)
                remaining = 0
        else:
            sizes.append(cap)
            remaining -= cap
    local = current_idx - a
    start = 0
    for size in sizes:
        if start <= local < start + size:
            return sent[start:start + size]
        start += size
    return sent[-sizes[-1]:]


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

    # Big, bold ALL-CAPS captions with the live word in brand green.
    dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    texts = [w.text.upper() for w in group]
    gap = 16
    def width_of(items, f):
        return sum(text_size(dummy, tx, f)[0] for tx in items) + gap * (len(items) - 1)

    size = 64
    fnt = font_montserrat(size, 800)
    while size > 44 and width_of(texts, fnt) > SAFE_W - 16:
        size -= 2
        fnt = font_montserrat(size, 800)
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
        fnt = font_montserrat(size, 800)
        pad_y = 10
        widths, lines, line_widths, block_w, block_h, line_h = measure(fnt, pad_x, pad_y)

    # Fixed caption slot in the lower-middle band, always above y=1440.
    slot_h = CAPTION_BOTTOM - CAPTION_TOP
    bx = (WIDTH - block_w) // 2
    bx = max(SAFE_X0, min(bx, SAFE_X1 - block_w))
    # Anchor to the same vertical position every frame (top of the slot, or
    # centred when the plate is shorter than the slot).
    by = CAPTION_TOP + max(0, (slot_h - block_h) // 2)
    if by + block_h > CAPTION_BOTTOM:
        by = CAPTION_BOTTOM - block_h
    if by < CAPTION_TOP:
        by = CAPTION_TOP

    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.rounded_rectangle((bx, by, bx + block_w, by + block_h), radius=22, fill=(*CARD_RGB, 255))

    y = by + pad_y - 4
    for li, idxs in enumerate(lines):
        lw = line_widths[li]
        x = bx + (block_w - lw) // 2
        for i in idxs:
            # group holds a slice; find if this word is the current one.
            active = words[g0 + i].start <= t < words[g0 + i].end + 0.08
            if active:
                fill = GREEN_RGB
            else:
                fill = WHITE_RGB
            if not contrast_ok(fill, CARD_RGB):
                fill = WHITE_RGB
            _stroke_text(d, (x, y), texts[i], fnt, fill, 255, stroke=2)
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
    d.rectangle((SAFE_X0, HEADER_Y0, SAFE_X1, HEADER_Y1), outline=(0, 229, 255, 220), width=3)
    d.rectangle((SAFE_X0, PHOTO_Y0, SAFE_X1, PHOTO_Y1), outline=(0, 200, 120, 220), width=3)
    d.rectangle((SAFE_X0, STAGE_Y0, SAFE_X1, STAGE_Y1), outline=(120, 180, 255, 220), width=3)
    d.rectangle((SAFE_X0, CAPTION_TOP, SAFE_X1, CAPTION_BOTTOM), outline=(255, 213, 0, 220), width=3)
    # Key lines
    for y, label in (
        (SAFE_Y0, "y=288 top 15%"),
        (HEADER_Y1, "y=460 header"),
        (PHOTO_Y1, "y=902 photo"),
        (STAGE_Y1, "y=1228 stage"),
        (CAPTION_BOTTOM, "y=1400 captions"),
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

    hide = (scene.get("visual") or "").lower() == "endcard"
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
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "18", "-profile:v", "high",
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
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
    parser.add_argument("--presenter", default=None, help="Force presenter id: saree or young")
    parser.add_argument("--outfit", default=None, help="Force an outfit id for that presenter")
    args = parser.parse_args(argv)

    data = json.loads(args.script_json.read_text())
    from pipeline.growth import dedupe_spoken_script
    from pipeline.presenters import assign_presenter
    if args.presenter or args.outfit or not (data.get("presenter") or {}).get("path"):
        kind = "tutorial" if (data.get("mode") == "tutorial" or data.get("tutorial_id")) else "news"
        data = assign_presenter(data, presenter_id=args.presenter, outfit_id=args.outfit, kind=kind)
    data = dedupe_spoken_script(data)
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
            pitch = voice_cfg.get("pitch") or "+0Hz"
            volume = voice_cfg.get("volume") or "+0%"
            last_err = None
            for name in candidates:
                try:
                    print(f"Synthesising voiceover with edge-tts {name} (rate {rate})…")
                    edge_words = synthesise_edge(script, edge_media, name, rate, pitch=pitch, volume=volume)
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

    prepare_short_layout(data)
    scenes = assign_scene_times(data["scenes"], words, script, audio_dur)
    for s in scenes:
        print(f"  scene {s.get('id')}: {s['start']:.2f}–{s['end']:.2f}s  {s.get('headline','')[:60]}")

    logo_notes: list[str] = []
    chrome = prepare_chrome(theme, args.logo, logo_notes)
    attach_brand(chrome, data)
    chrome.episode_title = data.get("title") or data.get("headline") or ""
    chrome.result_line = data.get("result") or ""
    pres = data.get("presenter") or {}
    chrome.presenter_id = pres.get("id") or ""
    chrome.scenes = scenes
    if pres.get("path") and Path(pres["path"]).exists():
        try:
            from pipeline.presenters import load_cutout
            chrome.presenter = load_cutout(pres["id"], pres["outfit"]) if pres.get("id") and pres.get("outfit") else Image.open(pres["path"]).convert("RGBA")
        except Exception as exc:  # noqa: BLE001
            print(f"NOTE: could not load presenter {pres}: {exc}")
            chrome.presenter = None
    if pres.get("id") and pres.get("outfit"):
        try:
            from pipeline.presenter_clips import load_clip_pack
            chrome.clip_pack = load_clip_pack(pres["id"], pres["outfit"])
            if chrome.clip_pack:
                print(f"Presenter clips {pres['id']}/{pres['outfit']}: {', '.join(chrome.clip_pack.kinds())}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"NOTE: presenter clips unavailable ({exc}); using still")
            chrome.clip_pack = None
    for note in logo_notes:
        print("NOTE:", note)

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    mp4_path = out_dir / f"{slug}.mp4"
    sheet_path = out_dir / f"{slug}-contact.png"
    meta_path = out_dir / f"{slug}.json"

    try:
        from pipeline.presenters import amplitude_envelope
        samples, sr = load_wav(wav_pad)
        chrome.amplitude = amplitude_envelope(samples, sr, FPS, audio_dur)
    except Exception as exc:  # noqa: BLE001
        print(f"NOTE: presenter amplitude unavailable ({exc}); using idle motion")
        chrome.amplitude = None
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
