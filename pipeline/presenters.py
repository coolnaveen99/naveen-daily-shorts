#!/usr/bin/env python3
"""Cartoon presenters for Naveen Daily Shorts and long 16:9 tutorials.

Seven characters rotate equally. The saree teacher and the young teacher each
have five outfits; the five college women have one outfit each. A character
does not wear the same outfit as last time, and the last presenter is never
repeated. Voices are Indian English (en-IN). Background photos are no longer
used — the presenter stands on a navy canvas.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets" / "presenters"

SAREE = "saree"
YOUNG = "young"
WOMAN_DENIM = "woman-denim"
WOMAN_PINK = "woman-pink"
WOMAN_YELLOW = "woman-yellow"
WOMAN_STRIPED = "woman-striped"
WOMAN_TEAL = "woman-teal"
PRESENTER_ORDER = (
    SAREE,
    YOUNG,
    WOMAN_DENIM,
    WOMAN_PINK,
    WOMAN_YELLOW,
    WOMAN_STRIPED,
    WOMAN_TEAL,
)

# en-IN only. Female voices: Neerja and NeerjaExpressive (the only two
# en-IN female edge-tts voices). Male = Prabhat (Gurpreet is a second en-IN male).
VOICE_SAREE = {
    "name": "en-IN-NeerjaNeural",
    "fallback": "en-IN-NeerjaExpressiveNeural",
    "lang": "en-IN",
    "tutorial_rate": "+12%",
    "news_rate": "+15%",
    "long_rate": "+5%",
}
VOICE_YOUNG = {
    "name": "en-IN-PrabhatNeural",
    "fallback": "en-IN-GurpreetNeural",
    "lang": "en-IN",
    "tutorial_rate": "+12%",
    "news_rate": "+14%",
    "long_rate": "+5%",
}
# Alternate the two en-IN female voices across the five college women.
VOICE_NEERJA = VOICE_SAREE
VOICE_NEERJA_EXPRESSIVE = {
    "name": "en-IN-NeerjaExpressiveNeural",
    "fallback": "en-IN-NeerjaNeural",
    "lang": "en-IN",
    "tutorial_rate": "+12%",
    "news_rate": "+15%",
    "long_rate": "+5%",
}

PRESENTERS: dict[str, dict] = {
    SAREE: {
        "id": SAREE,
        "label": "Saree teacher",
        "gender": "female",
        "voice": VOICE_SAREE,
        "pitch": "+0Hz",
        "volume": "+0%",
        "outfits": (
            {"id": "green-gold", "file": "saree/green-gold.png", "label": "Green and gold saree"},
            {"id": "maroon-gold", "file": "saree/maroon-gold.png", "label": "Maroon and gold Kanchipuram"},
            {"id": "mustard-red", "file": "saree/mustard-red.png", "label": "Mustard yellow with red border"},
            {"id": "royal-silver", "file": "saree/royal-silver.png", "label": "Royal blue and silver"},
            {"id": "peach-green", "file": "saree/peach-green.png", "label": "Peach with green border"},
        ),
    },
    YOUNG: {
        "id": YOUNG,
        "label": "Young tech teacher",
        "gender": "male",
        "voice": VOICE_YOUNG,
        "pitch": "+6Hz",
        "volume": "+0%",
        "outfits": (
            {"id": "green-hoodie", "file": "young/green-hoodie.png", "label": "Green hoodie"},
            {"id": "navy-hoodie", "file": "young/navy-hoodie.png", "label": "Navy hoodie"},
            {"id": "denim-jacket", "file": "young/denim-jacket.png", "label": "White shirt and denim jacket"},
            {"id": "maroon-checked", "file": "young/maroon-checked.png", "label": "Maroon tee and checked overshirt"},
            {"id": "grey-hoodie", "file": "young/grey-hoodie.png", "label": "Grey hoodie"},
        ),
    },
    WOMAN_DENIM: {
        "id": WOMAN_DENIM,
        "label": "Woman in a denim jacket",
        "gender": "female",
        "voice": VOICE_NEERJA,
        "pitch": "-3Hz",
        "volume": "+0%",
        "outfits": (
            {"id": "denim-jacket", "file": "woman-denim/denim-jacket.png", "label": "Light wash denim jacket"},
        ),
    },
    WOMAN_PINK: {
        "id": WOMAN_PINK,
        "label": "Woman in a navy blazer",
        "gender": "female",
        "voice": VOICE_NEERJA_EXPRESSIVE,
        "pitch": "+4Hz",
        "volume": "+2%",
        "outfits": (
            {"id": "pink-hoodie", "file": "woman-pink/pink-hoodie.png", "label": "Navy blazer and pink top"},
        ),
    },
    WOMAN_YELLOW: {
        "id": WOMAN_YELLOW,
        "label": "Woman in a yellow kurti",
        "gender": "female",
        "voice": VOICE_NEERJA,
        "pitch": "+1Hz",
        "volume": "+0%",
        "outfits": (
            {"id": "yellow-kurti", "file": "woman-yellow/yellow-kurti.png", "label": "Yellow kurti"},
        ),
    },
    WOMAN_STRIPED: {
        "id": WOMAN_STRIPED,
        "label": "Woman in a striped tee",
        "gender": "female",
        "voice": VOICE_NEERJA_EXPRESSIVE,
        "pitch": "+7Hz",
        "volume": "+2%",
        "outfits": (
            {"id": "striped-tee", "file": "woman-striped/striped-tee.png", "label": "Black and white striped tee"},
        ),
    },
    WOMAN_TEAL: {
        "id": WOMAN_TEAL,
        "label": "Woman in a teal sweatshirt",
        "gender": "female",
        "voice": VOICE_NEERJA,
        "pitch": "-1Hz",
        "volume": "+0%",
        "outfits": (
            {"id": "teal-sweatshirt", "file": "woman-teal/teal-sweatshirt.png", "label": "Teal knit sweatshirt"},
        ),
    },
}


def presenter_ids() -> tuple[str, ...]:
    return PRESENTER_ORDER


def get_presenter(presenter_id: str) -> dict:
    if presenter_id not in PRESENTERS:
        raise KeyError(f"Unknown presenter: {presenter_id}")
    return PRESENTERS[presenter_id]


def outfit_ids(presenter_id: str) -> list[str]:
    return [o["id"] for o in get_presenter(presenter_id)["outfits"]]


def get_outfit(presenter_id: str, outfit_id: str) -> dict:
    for outfit in get_presenter(presenter_id)["outfits"]:
        if outfit["id"] == outfit_id:
            return outfit
    raise KeyError(f"Unknown outfit {outfit_id} for {presenter_id}")


def cutout_path(presenter_id: str, outfit_id: str) -> Path:
    rel = get_outfit(presenter_id, outfit_id)["file"]
    return ASSETS / rel


def load_cutout(presenter_id: str, outfit_id: str) -> Image.Image:
    path = cutout_path(presenter_id, outfit_id)
    if not path.exists():
        raise FileNotFoundError(f"Missing presenter cutout: {path}")
    return Image.open(path).convert("RGBA")


def next_presenter_id(last: str | None, prefer: str | None = None) -> str:
    if prefer in PRESENTERS:
        return prefer
    if last in PRESENTERS:
        idx = PRESENTER_ORDER.index(last)
        return PRESENTER_ORDER[(idx + 1) % len(PRESENTER_ORDER)]
    return PRESENTER_ORDER[0]


def next_outfit_id(presenter_id: str, last_outfit: str | None, prefer: str | None = None) -> str:
    """Rotate through every outfit, skipping the one worn last time."""
    ids = outfit_ids(presenter_id)
    if prefer in ids:
        return prefer
    if not ids:
        raise ValueError(f"Presenter {presenter_id} has no outfits")
    if last_outfit in ids and len(ids) > 1:
        return ids[(ids.index(last_outfit) + 1) % len(ids)]
    return ids[0]


def voice_for(presenter_id: str, *, kind: str = "tutorial") -> dict:
    """Return an edge-tts voice dict. kind is tutorial, news, or long."""
    voice = dict(get_presenter(presenter_id)["voice"])
    if kind == "long":
        voice["rate"] = voice.get("long_rate") or "+5%"
    elif kind == "news":
        voice["rate"] = voice.get("news_rate") or "+14%"
    else:
        voice["rate"] = voice.get("tutorial_rate") or "+12%"
    voice["pitch"] = get_presenter(presenter_id).get("pitch") or "+0Hz"
    voice["volume"] = get_presenter(presenter_id).get("volume") or "+0%"
    return voice


def strip_backgrounds(script: dict) -> dict:
    """Drop photo backgrounds and credits. Presenters stand on navy."""
    script["images"] = []
    script.pop("image_urls", None)
    for scene in script.get("scenes") or []:
        scene.pop("background", None)
        scene.pop("image_credit", None)
    return script


def assign_presenter(
    script: dict,
    state: dict | None = None,
    *,
    presenter_id: str | None = None,
    outfit_id: str | None = None,
    kind: str | None = None,
) -> dict:
    """Stamp the next presenter + outfit and matching en-IN voice. Never invents photos."""
    state = state or {}
    last_outfits = state.get("last_outfit") if isinstance(state.get("last_outfit"), dict) else {}
    pid = next_presenter_id(state.get("last_presenter"), prefer=presenter_id)
    oid = next_outfit_id(pid, last_outfits.get(pid), prefer=outfit_id)
    if kind is None:
        if script.get("kind") == "long" or script.get("mode") == "long":
            kind = "long"
        elif script.get("mode") == "tutorial" or script.get("tutorial_id"):
            kind = "tutorial"
        else:
            kind = "news"
    voice = voice_for(pid, kind=kind)
    pres = get_presenter(pid)
    outfit = get_outfit(pid, oid)
    path = cutout_path(pid, oid)
    script = strip_backgrounds(script)
    from pipeline.presenter_clips import clip_kinds_for
    kinds = clip_kinds_for(pid, oid)
    script["presenter"] = {
        "id": pid,
        "label": pres["label"],
        "gender": pres["gender"],
        "outfit": oid,
        "outfit_label": outfit["label"],
        "path": str(path),
        "has_clips": bool(kinds),
        "clip_kinds": list(kinds),
    }
    script["tts"] = {
        "engine": "edge-tts",
        "voice": voice["name"],
        "fallback": voice["fallback"],
        "rate": voice["rate"],
        "pitch": voice.get("pitch") or "+0Hz",
        "volume": voice.get("volume") or "+0%",
    }
    script["defaultAudioLanguage"] = voice["lang"]
    return script


def presenter_state_updates(script: dict) -> dict:
    """Fields to merge into data/state.json after a successful render."""
    info = script.get("presenter") or {}
    pid, oid = info.get("id"), info.get("outfit")
    if pid not in PRESENTERS or not oid:
        return {}
    return {
        "last_presenter": pid,
        "last_outfit": {pid: oid},
    }


def record_presenter(script: dict, state: dict | None = None) -> dict:
    """Merge last_presenter / last_outfit, keeping the other character's last outfit."""
    updates = presenter_state_updates(script)
    if not updates:
        return dict(state or {})
    out = dict(state or {})
    prev = dict(out.get("last_outfit") or {})
    prev.update(updates["last_outfit"])
    out["last_presenter"] = updates["last_presenter"]
    out["last_outfit"] = prev
    return out


def amplitude_envelope(samples: np.ndarray, sample_rate: int, fps: int, duration: float,
                       smooth: float = 0.12) -> np.ndarray:
    """Per-frame RMS amplitude in 0..1, lightly smoothed, for talking motion."""
    n = max(1, int(round(duration * fps)))
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    audio = np.asarray(samples, dtype=np.float32)
    if audio.size == 0 or sample_rate <= 0:
        return np.zeros(n, dtype=np.float32)
    peak = float(np.max(np.abs(audio))) or 1.0
    audio = audio / peak
    hop = sample_rate / float(fps)
    env = np.zeros(n, dtype=np.float32)
    win = max(1, int(sample_rate * 0.04))
    for i in range(n):
        c = int(i * hop)
        lo, hi = max(0, c - win // 2), min(audio.size, c + win // 2)
        chunk = audio[lo:hi]
        env[i] = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0
    # Normalise to a comfortable talking range and smooth.
    p95 = float(np.percentile(env, 95)) or 1.0
    env = np.clip(env / p95, 0.0, 1.0)
    if smooth > 0 and n > 1:
        k = max(1, int(round(smooth * fps)))
        kernel = np.ones(k, dtype=np.float32) / k
        pad = k // 2
        padded = np.pad(env, (pad, pad), mode="edge")
        env = np.convolve(padded, kernel, mode="valid")[:n]
    return env.astype(np.float32)


def motion_at(t: float, amp: float, *, seed: int = 0) -> dict:
    """Bob, scale pulse, slight tilt, and a cheap periodic blink squash."""
    amp = max(0.0, min(1.0, float(amp)))
    # A small idle sway so the figure is never frozen in silence.
    idle = 0.35 * math.sin(t * 2.2 + seed * 0.1)
    bob = -9.0 * amp + idle
    scale = 1.0 + 0.028 * amp
    tilt = (1.8 * amp + 0.6) * math.sin(t * 1.35 + seed)
    # Blink every ~3.6–4.4s for ~80ms.
    period = 3.8 + (seed % 7) * 0.08
    phase = (t + seed * 0.17) % period
    blink = 1.0
    if phase < 0.08:
        blink = 0.955
    return {"bob": bob, "scale": scale, "tilt": tilt, "blink": blink, "amp": amp}


def transform_cutout(im: Image.Image, *, scale: float, tilt: float, blink: float,
                     target_h: int) -> Image.Image:
    """Scale a cutout to target_h, apply talk pulse / tilt / blink squash."""
    if im.mode != "RGBA":
        im = im.convert("RGBA")
    w, h = im.size
    base = target_h / max(1, h)
    nw = max(1, int(w * base * scale))
    nh = max(1, int(h * base * scale * blink))
    out = im.resize((nw, nh), Image.Resampling.LANCZOS)
    if abs(tilt) > 0.05:
        out = out.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=True)
    return out


def paste_cutout(canvas: Image.Image, sprite: Image.Image, x: int, y: int) -> None:
    """Paste an RGBA sprite, clipped to the canvas."""
    if sprite.mode != "RGBA":
        sprite = sprite.convert("RGBA")
    cw, ch = canvas.size
    sw, sh = sprite.size
    dx, dy = x, y
    sx0, sy0 = 0, 0
    sx1, sy1 = sw, sh
    if dx < 0:
        sx0 = -dx
        dx = 0
    if dy < 0:
        sy0 = -dy
        dy = 0
    if dx + (sx1 - sx0) > cw:
        sx1 = sx0 + (cw - dx)
    if dy + (sy1 - sy0) > ch:
        sy1 = sy0 + (ch - dy)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    crop = sprite.crop((sx0, sy0, sx1, sy1))
    base = canvas.convert("RGBA")
    base.paste(crop, (dx, dy), crop)
    canvas.paste(base.convert(canvas.mode))


def overlay_canvas_size(target_h: int, *, pad_feather: bool = False) -> tuple[int, int]:
    """Transparent overlay size. Padded soft-mask clips need a taller/wider canvas."""
    from pipeline.presenter_clips import clip_edge_feather, clip_edge_pad
    pad = clip_edge_pad(clip_edge_feather(target_h)) if pad_feather else 0
    canvas_w = int(target_h * 0.95) + 80 + 2 * pad
    canvas_h = int(target_h) + 40 + 2 * pad
    return canvas_w, canvas_h


def write_overlay_video(
    cutout: Image.Image,
    envelope: np.ndarray,
    dest: Path,
    duration: float,
    fps: int = 30,
    target_h: int = 620,
    seed: int = 0,
    pack=None,
    scenes: list | None = None,
    *,
    start: float = 0.0,
    kinds=None,
    pad_feather: bool = False,
) -> tuple[int, int]:
    """Write a transparent talking-presenter track (qtrle) for ffmpeg overlay.

    `start`/`duration` select a time span so long videos can be written in
    short chunks. `kinds`, when provided, is the full-timeline kind track
    (index 0 is t=0 of the video, not of the chunk).

    Returns (width, height) of the overlay canvas. Fast enough for a 50-min job:
    only the sprite is composited, not a full 16:9 typography frame. When a
    clip pack is provided, pre-recorded gesture clips are used (still + bob
    remains the fallback).
    """
    import subprocess
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    start_i = max(0, int(round(start * fps)))
    n = max(1, int(round(duration * fps)))
    if kinds is None and pack is not None:
        from pipeline.presenter_clips import kind_track
        kinds = kind_track(scenes, envelope, fps, start + duration, pack)
    canvas_w, canvas_h = overlay_canvas_size(target_h, pad_feather=pad_feather)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{canvas_w}x{canvas_h}",
        "-r", str(fps), "-i", "pipe:0",
        "-c:v", "qtrle", "-pix_fmt", "argb",
        str(dest),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    err = b""
    try:
        from pipeline.presenter_clips import fit_clip_frame, sample_clip_frame
        for i in range(start_i, start_i + n):
            frame = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
            posed = None
            bob = 0.0
            if kinds is not None and pack is not None:
                rgb = sample_clip_frame(pack, kinds, fps, i)
                if rgb is not None:
                    posed = fit_clip_frame(rgb, target_h, pad_feather=pad_feather)
            if posed is None and cutout is not None:
                now = i / float(fps)
                amp = float(envelope[min(i, len(envelope) - 1)]) if envelope is not None and len(envelope) else 0.0
                motion = motion_at(now, amp, seed=seed)
                posed = transform_cutout(
                    cutout, scale=motion["scale"], tilt=motion["tilt"], blink=motion["blink"], target_h=target_h,
                )
                bob = motion["bob"]
            if posed is not None:
                x = (canvas_w - posed.size[0]) // 2
                y = int(canvas_h - posed.size[1] - 8 + bob)
                paste_cutout(frame, posed, x, y)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        proc.stdin = None
        err = proc.stderr.read() if proc.stderr else b""
        proc.wait()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        raise
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
            proc.stdin = None
        if proc.stderr is not None:
            proc.stderr.close()
            proc.stderr = None
    if proc.returncode != 0:
        raise RuntimeError(f"presenter overlay ffmpeg failed: {err.decode('utf-8', 'replace')[-1500:]}")
    return canvas_w, canvas_h
