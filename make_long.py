#!/usr/bin/env python3
"""Render a long-form 16:9 tutorial (1920x1080, 30 fps) from a long script JSON.

Reuses the Shorts toolkit (make_short.py): edge-tts voices with WordBoundary
timings, Poppins fonts, logo loading, and cartoon presenters (no background photos). Each step is one slide (navy canvas + chapter rail +
step text + verified command); narration is synthesised per slide so chapter
times are exact. Word-timed captions are burned in with libass, a progress bar
is drawn by ffmpeg, and a 1280x720 thumbnail is written next to the MP4.

Static slides + libx264 -tune stillimage keep a 9-minute render to a few
minutes on a GitHub runner.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

import make_short as ms
from pipeline.images import prepare_cover

ROOT = Path(__file__).resolve().parent
W, H = 1920, 1080
FPS = 30
GAP = 0.45  # silence after each slide's narration
CAPTION_ZONE = 170  # bottom pixels kept free for burned-in captions
PRESENTER_RESERVE = 780  # right (or left) column; room for padded gesture overlay
OVERLAY_TARGET_H = 520
OVERLAY_CHUNK_S = 20.0  # mux presenter in short segments so RAM stays bounded
FONT_DIR = ROOT / "fonts" / "Poppins"


def hex_rgb(value: str) -> tuple[int, int, int]:
    return ms.hex_to_rgb(value)


# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------

def _scene_hash(text: str, voice: dict) -> str:
    raw = json.dumps([text, voice.get("name"), voice.get("rate")], sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def synth_scene(idx: int, text: str, voice: dict, work: Path) -> tuple[Path, list[dict]]:
    h = _scene_hash(text, voice)
    wav = work / f"scene-{idx:03d}-{h}.wav"
    words_path = work / f"scene-{idx:03d}-{h}.json"
    if wav.exists() and words_path.exists():
        return wav, json.loads(words_path.read_text())
    names = [voice.get("name") or ms.DEFAULT_VOICE["name"]]
    if voice.get("fallback") and voice["fallback"] not in names:
        names.append(voice["fallback"])
    last = None
    for attempt in range(3):
        for name in names:
            try:
                mp3 = work / f"scene-{idx:03d}-{h}.mp3"
                words = ms.synthesise_edge(
                    text, mp3, name, voice.get("rate") or "+5%",
                    pitch=voice.get("pitch") or "+0Hz", volume=voice.get("volume") or "+0%",
                )
                raw = work / f"scene-{idx:03d}-{h}-raw.wav"
                ms.transcode_to_wav(mp3, raw)
                ms.pad_wav(raw, wav, end_pad=GAP)
                data = [{"text": w.text, "start": w.start, "end": w.end} for w in words]
                words_path.write_text(json.dumps(data))
                return wav, data
            except Exception as exc:  # noqa: BLE001
                last = exc
                print(f"edge-tts scene {idx} with {name} failed: {exc}", file=sys.stderr, flush=True)
    raise RuntimeError(f"TTS failed for scene {idx}: {last}")


def concat_wavs(paths: list[Path], dest: Path) -> float:
    chunks = []
    sr = None
    for p in paths:
        audio, rate = ms.load_wav(p)
        sr = sr or rate
        if rate != sr:
            audio = ms.resample(audio, rate, sr)
        chunks.append(audio)
    out = np.concatenate(chunks) if chunks else np.zeros(1, dtype=np.float32)
    pcm = np.clip(out * 32767, -32768, 32767).astype(np.int16)
    with wave.open(str(dest), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr or 24000)
        w.writeframes(pcm.tobytes())
    return len(out) / float(sr or 24000)


# ---------------------------------------------------------------------------
# Captions (ASS)
# ---------------------------------------------------------------------------

def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def caption_events(scenes: list[dict], max_words: int = 8) -> list[tuple[float, float, str]]:
    events = []
    for sc in scenes:
        words = sc.get("words") or []
        offset = sc["start"]
        group: list[dict] = []
        for i, w in enumerate(words):
            group.append(w)
            end_sentence = i + 1 < len(words) and words[i + 1]["start"] - w["end"] > 0.35
            if len(group) >= max_words or end_sentence or i == len(words) - 1:
                start = offset + group[0]["start"]
                nxt = words[i + 1]["start"] + offset if i + 1 < len(words) else offset + group[-1]["end"] + 0.3
                end = min(nxt, offset + group[-1]["end"] + 0.6)
                events.append((start, max(end, start + 0.4), " ".join(x["text"] for x in group)))
                group = []
    return events


def write_ass(path: Path, events: list[tuple[float, float, str]], accent: str) -> None:
    r, g, b = hex_rgb(accent)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Poppins SemiBold,50,&H00FFFFFF,&H00{b:02X}{g:02X}{r:02X},&H00000000,&H64000000,0,0,0,0,100,100,0,0,3,14,0,2,160,160,48,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Cap,,0,0,0,,{_ass_escape(t)}" for s, e, t in events]
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Slides
# ---------------------------------------------------------------------------

def background(scene: dict, palette: dict, cache: dict) -> Image.Image:
    """Navy canvas only — long videos no longer use background photos."""
    # Prefer the shared Shorts navy so the presenter cutouts sit on a matching field.
    c1 = getattr(ms, "BRAND_NAVY", (10, 17, 40))
    c2 = getattr(ms, "BRAND_NAVY_DEEP", (7, 12, 30))
    return ms.build_gradient(W, H, c1, c2)


def _panel(im: Image.Image, box: tuple[int, int, int, int], color: str, alpha: int, radius: int = 28) -> None:
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=radius, fill=(*hex_rgb(color), alpha))
    im.alpha_composite(layer)


def draw_text_block(draw, x, y, text, weight, max_w, max_size, min_size, color, max_lines=4, spacing=1.15):
    fnt, lines, size = ms.fit_wrapped(text, weight, max_w, max_size, min_size, max_lines=max_lines)
    for line in lines[:max_lines]:
        draw.text((x, y), line, font=fnt, fill=color)
        y += int(size * spacing)
    return y


def draw_command(im: Image.Image, x: int, y: int, w: int, command: str, accent: str) -> int:
    fnt = ms.mono_font(40)
    lines = ms.wrap_mono(command, fnt, w - 80)[:5]
    h = 70 + 52 * len(lines)
    _panel(im, (x, y, x + w, y + h), "#0D1117", 235, radius=18)
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((x, y, x + w, y + h), radius=18, outline=hex_rgb(accent), width=3)
    for i, c in enumerate(("#FF5F56", "#FFBD2E", "#27C93F")):
        draw.ellipse((x + 24 + i * 30, y + 18, x + 42 + i * 30, y + 36), fill=hex_rgb(c))
    ty = y + 52
    for line in lines:
        draw.text((x + 40, ty), line, font=fnt, fill=(230, 237, 243))
        ty += 52
    return y + h



def typography_panel(layout: str, top: int, bottom: int, inset: int = 120) -> tuple[int, int, int, int]:
    """Title and recap typography sit opposite the presenter column.

    Chapter slides already shift their text when the host is on the left
    (`sidebar-right`). The intro and recap cards used to always reserve the
    right column, so a left-side presenter covered the headline.
    """
    if layout == "sidebar-right":
        return PRESENTER_RESERVE, top, W - inset, bottom
    return inset, top, W - PRESENTER_RESERVE, bottom


def render_slide(scene: dict, script: dict, chapters: list[str], logo: Image.Image | None, cache: dict) -> Image.Image:
    pres = script.get("presentation") or {}
    palette = pres.get("palette") or {"bg": "#0A1F44", "accent": "#FFB300", "accent2": "#4FC3F7"}
    layout = pres.get("layout") or "sidebar-left"
    accent, accent2 = palette["accent"], palette["accent2"]
    im = background(scene, palette, cache).convert("RGBA")

    def finish(img: Image.Image) -> Image.Image:
        d = ImageDraw.Draw(img)
        d.text((60, 40), "NAVEEN DAILY", font=ms.font("black", 34), fill=hex_rgb(accent))
        if logo is not None:
            img.alpha_composite(logo, (W - logo.size[0] - 60, 36))
        return img.convert("RGB")

    visual = scene.get("visual")

    if visual == "title":
        x0, y0, x1, y1 = typography_panel(layout, 260, 820)
        _panel(im, (x0, y0, x1, y1), palette["bg"], 190, radius=36)
        draw = ImageDraw.Draw(im)
        tx = x0 + 60
        max_w = max(200, x1 - tx - 40)
        draw.text((tx, 310), "FULL STEP-BY-STEP TUTORIAL", font=ms.font("bold", 40), fill=hex_rgb(accent))
        draw_text_block(draw, tx, 380, scene.get("headline") or "", "black", max_w, 96, 56, (255, 255, 255), max_lines=3)
        n_ch = len(chapters)
        ch_label = f"{n_ch} chapter{'s' if n_ch != 1 else ''}  ·  official docs only"
        draw.text((tx, 730), ch_label, font=ms.font("semibold", 36), fill=hex_rgb(accent2))
        return finish(im)

    if visual == "recap":
        x0, y0, x1, y1 = typography_panel(layout, 150, H - CAPTION_ZONE - 20)
        _panel(im, (x0, y0, x1, y1), palette["bg"], 200, radius=36)
        draw = ImageDraw.Draw(im)
        tx = x0 + 60
        draw.text((tx, 190), "RECAP", font=ms.font("bold", 40), fill=hex_rgb(accent))
        y = 260
        bullets = scene.get("bullets") or chapters
        size = 46 if len(bullets) <= 7 else 38
        for i, b in enumerate(bullets[:9], 1):
            draw.text((tx, y), f"•  {i}. {b}", font=ms.font("semibold", size), fill=(255, 255, 255))
            y += int(size * 1.45)
        return finish(im)

    current = scene.get("chapter") or ""
    if layout in ("sidebar-left", "sidebar-right"):
        rail_w = 560
        rx = 0 if layout == "sidebar-left" else W - rail_w
        _panel(im, (rx, 0, rx + rail_w, H), palette["bg"], 215, radius=0)
        draw = ImageDraw.Draw(im)
        draw.text((rx + 50, 120), "CHAPTERS", font=ms.font("bold", 30), fill=hex_rgb(accent2))
        y = 175
        names = chapters + ["Common mistakes", "Recap"]
        size = 32 if len(names) <= 10 else 27
        for i, name in enumerate(names, 1):
            active = name == current
            col = hex_rgb(accent) if active else (200, 205, 215)
            fnt = ms.font("bold" if active else "regular", size)
            label = name if len(name) <= 26 else name[:25] + "…"
            draw.text((rx + 50, y), ("> " if active else "   ") + label, font=fnt, fill=col)
            y += int(size * 1.75)
        if layout == "sidebar-left":
            cx = rail_w + 90
            cw = (W - PRESENTER_RESERVE) - cx
        else:
            # Host sits in the left column; content starts after it.
            cx = PRESENTER_RESERVE
            cw = (W - rail_w - 90) - cx
    else:
        cx, cw = 140, (W - PRESENTER_RESERVE) - 140
        _panel(im, (100, 110, W - 100, 180), palette["bg"], 200, radius=20)
        draw = ImageDraw.Draw(im)
        idx = (chapters.index(current) + 1) if current in chapters else None
        label = f"Chapter {idx}/{len(chapters)} · {current}" if idx else current
        draw.text((140, 122), label, font=ms.font("semibold", 36), fill=hex_rgb(accent2))

    y = 260 if layout != "card-bottom" else 250
    draw.text((cx, y), scene.get("kicker") or "", font=ms.font("bold", 38), fill=hex_rgb(accent))
    y += 70
    y = draw_text_block(draw, cx, y, scene.get("headline") or "", "extrabold", cw, 84, 52, (255, 255, 255), max_lines=3)
    y += 30
    if scene.get("command"):
        draw_command(im, cx, y, min(cw, 1300), scene["command"], accent)
    elif visual == "mistake":
        draw = ImageDraw.Draw(im)
        draw.text((cx, y), "Avoid this - here is the fix", font=ms.font("semibold", 40), fill=hex_rgb(accent2))
    return finish(im)


def render_thumbnail(script: dict, scenes: list[dict], logo_path: str | None, dest: Path) -> Path:
    pres = script.get("presentation") or {}
    palette = pres.get("palette") or {"bg": "#0A1F44", "accent": "#FFB300", "accent2": "#4FC3F7"}
    im = ms.build_gradient(1280, 720, getattr(ms, "BRAND_NAVY", (10, 17, 40)), getattr(ms, "BRAND_NAVY_DEEP", (7, 12, 30)))
    im = im.convert("RGBA")
    pres = script.get("presenter") or {}
    if pres.get("id") and pres.get("outfit"):
        try:
            from pipeline.presenters import load_cutout, transform_cutout, paste_cutout
            cut = load_cutout(pres["id"], pres["outfit"])
            posed = transform_cutout(cut, scale=1.0, tilt=-2.0, blink=1.0, target_h=620)
            paste_cutout(im, posed, 1280 - posed.size[0] - 20, 720 - posed.size[1] + 20)
        except Exception as exc:  # noqa: BLE001
            print(f"NOTE: thumbnail presenter skipped ({exc})", flush=True)
    shade = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    for x in range(1280):
        a = int(max(0, 220 - x * 0.22))
        sd.line([(x, 0), (x, 720)], fill=(0, 0, 0, a))
    im.alpha_composite(shade)
    draw = ImageDraw.Draw(im)
    text = (script.get("thumb_text") or script.get("brand") or "Tutorial").upper()
    fnt, lines, size = ms.fit_wrapped(text, "black", 820, 150, 80, max_lines=3)
    y = 360 - (len(lines) * int(size * 1.05)) // 2
    for i, line in enumerate(lines):
        col = hex_rgb(palette["accent"]) if i == len(lines) - 1 else (255, 255, 255)
        for dx, dy in ((4, 4), (0, 0)):
            draw.text((60 + dx, y + dy), line, font=fnt, fill=(0, 0, 0) if dx else col)
        y += int(size * 1.05)
    draw.rounded_rectangle((60, 40, 420, 110), radius=18, fill=hex_rgb(palette["accent"]))
    draw.text((84, 50), "FULL GUIDE", font=ms.font("black", 44), fill=(10, 10, 10))
    if logo_path:
        logo = ms.load_brand_logo(Path(logo_path), 200)
        if logo is not None:
            im.alpha_composite(logo, (1280 - logo.size[0] - 60, 60))
    im.convert("RGB").save(dest, "JPEG", quality=88, optimize=True)
    return dest


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def overlay_chunk_ranges(total: float, chunk_s: float = OVERLAY_CHUNK_S) -> list[tuple[float, float]]:
    """Split a timeline into [start, length] chunks. The last chunk may be shorter."""
    if total <= 0:
        return [(0.0, 0.0)]
    chunk_s = max(0.2, float(chunk_s))
    out: list[tuple[float, float]] = []
    t = 0.0
    while t < total - 1e-6:
        length = min(chunk_s, total - t)
        out.append((round(t, 3), round(length, 3)))
        t += length
    return out


def overlay_position(layout: str, ow: int, oh: int) -> tuple[int, int]:
    """Place the overlay inside the reserved column, above the caption zone."""
    oy = max(80, H - CAPTION_ZONE - 8 - oh)
    if layout == "sidebar-right":
        ox = 24
    else:
        ox = max(W - PRESENTER_RESERVE + 16, W - ow - 24)
    return ox, oy


def _ffmpeg(cmd: list[str], cwd: Path | None = None) -> None:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.decode('utf-8', 'replace')[-2000:]}")


def encode_slides_video(work: Path, duration: float) -> Path:
    """Still-image concat to all-intra H.264 so later -ss cuts are frame-accurate."""
    dest = work / "slides.mp4"
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", "slides.txt",
        "-t", f"{max(duration, 0.04):.3f}",
        "-filter_complex", f"[0:v]fps={FPS},format=yuv420p[v]",
        "-map", "[v]", "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
        "-crf", "22", "-r", str(FPS), "-g", "1", "-keyint_min", "1",
        "-pix_fmt", "yuv420p",
        str(dest),
    ]
    _ffmpeg(cmd, cwd=work)
    return dest


def mux_presenter_chunks(
    work: Path,
    slides_mp4: Path,
    *,
    total: float,
    ox: int,
    oy: int,
    cut,
    env,
    pack,
    scenes: list,
    seed: int,
    target_h: int,
    kinds=None,
    chunk_s: float = OVERLAY_CHUNK_S,
    pad_feather: bool = True,
) -> Path:
    """Composite the presenter in ~20s chunks and concat with stream copy.

    Each chunk writes a short qtrle overlay, overlays it onto the matching
    slides segment, then deletes the qtrle so a 10-minute video never holds
    a gigabyte-scale intermediate. Alpha is taken from qtrle ARGB (not VP9).
    """
    from pipeline.presenters import write_overlay_video

    parts_dir = work / "mux-parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    for i, (start, length) in enumerate(overlay_chunk_ranges(total, chunk_s)):
        ov = parts_dir / f"ov-{i:03d}.mov"
        part = parts_dir / f"part-{i:03d}.mp4"
        write_overlay_video(
            cut, env, ov, length, fps=FPS, target_h=target_h, seed=seed,
            pack=pack, scenes=scenes, start=start, kinds=kinds,
            pad_feather=pad_feather,
        )
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(slides_mp4),
            "-i", str(ov),
            "-filter_complex",
            f"[1:v]format=rgba[ov];[0:v][ov]overlay=x={ox}:y={oy}:format=auto[v]",
            "-map", "[v]", "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-r", str(FPS), "-g", str(FPS), "-pix_fmt", "yuv420p",
            str(part),
        ]
        _ffmpeg(cmd, cwd=work)
        try:
            ov.unlink()
        except OSError:
            pass
        parts.append(part)
        print(f"  overlay chunk {i + 1}/{len(overlay_chunk_ranges(total, chunk_s))} "
              f"{start:.1f}–{start + length:.1f}s", flush=True)
    lst = parts_dir / "parts.txt"
    lst.write_text("".join(f"file '{part.name}'\n" for part in parts))
    body = work / "video-body.mp4"
    _ffmpeg(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(lst),
            "-c", "copy",
            str(body),
        ],
        cwd=parts_dir,
    )
    return body


def burn_captions_audio(
    work: Path,
    video: Path,
    voice_wav: Path,
    dest: Path,
    total: float,
    accent_hex: str,
) -> None:
    acc = accent_hex.lstrip("#")
    graph = (
        f"color=c=0x{acc}:s={W}x10:r={FPS}[bar];"
        f"[0:v][bar]overlay=x='-W+W*t/{total:.3f}':y=H-10:shortest=1[pb];"
        f"[pb]subtitles=captions.ass:fontsdir={FONT_DIR}[v];"
        f"[1:a]loudnorm=I=-16:TP=-1.5:LRA=11[a]"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video),
        "-i", str(voice_wav),
        "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
        "-t", f"{total:.3f}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-profile:v", "high",
        "-r", str(FPS), "-g", str(FPS * 4), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-shortest", "-movflags", "+faststart",
        str(dest.resolve()),
    ]
    _ffmpeg(cmd, cwd=work)


def render_long(script: dict, out_dir: Path, work_dir: Path, name: str) -> dict:
    work = work_dir / name
    work.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    scenes = [dict(s) for s in script.get("scenes") or []]
    if not (script.get("presenter") or {}).get("path"):
        from pipeline.presenters import assign_presenter
        script = assign_presenter(script, kind="long")
    from pipeline.growth import collapse_scene_narrations
    collapse_scene_narrations(scenes)
    scenes = [
        s for s in scenes
        if (s.get("narration") or "").strip() or s.get("visual") in {"title", "recap"}
    ]
    script["scenes"] = scenes
    if script.get("script") is not None:
        script["script"] = " ".join((s.get("narration") or "") for s in scenes)
    voice = script.get("tts") or (script.get("presentation") or {}).get("voice") or ms.DEFAULT_VOICE
    voice = dict(voice)
    if not voice.get("name") and voice.get("voice"):
        voice["name"] = voice["voice"]  # assign_presenter stores the edge-tts name under "voice"
    print(f"Long TTS voice: {voice.get('name')} (presenter {(script.get('presenter') or {}).get('id')})", flush=True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda iv: synth_scene(iv[0], iv[1]["narration"], voice, work), enumerate(scenes)))
    t = 0.0
    wavs = []
    for sc, (wav, words) in zip(scenes, results):
        dur = ms.wav_duration(wav)
        sc["start"], sc["end"], sc["words"] = round(t, 3), round(t + dur, 3), words
        t += dur
        wavs.append(wav)
    voice_wav = work / "voice.wav"
    total = concat_wavs(wavs, voice_wav)
    print(f"Narration: {len(scenes)} slides, {total / 60:.1f} min", flush=True)

    chapters = []
    for sc in scenes:
        c = sc.get("chapter")
        if c and c not in chapters and c not in ("Intro", "Common mistakes", "Recap"):
            chapters.append(c)
    logo = ms.load_brand_logo(Path(script["logo_path"]), 110) if script.get("logo_path") else None
    cache: dict = {}
    concat = []
    for i, sc in enumerate(scenes):
        png = work / f"slide-{i:03d}.png"
        render_slide(sc, script, chapters, logo, cache).save(png)
        concat.append(f"file '{png.name}'\nduration {sc['end'] - sc['start']:.3f}")
    concat.append(f"file 'slide-{len(scenes) - 1:03d}.png'")
    (work / "slides.txt").write_text("\n".join(concat) + "\n")

    accent = ((script.get("presentation") or {}).get("palette") or {}).get("accent", "#FFB300")
    write_ass(work / "captions.ass", caption_events(scenes), accent)
    mp4 = out_dir / f"{name}.mp4"
    acc = accent.lstrip("#")

    slides_mp4 = encode_slides_video(work, total)
    body = slides_mp4
    pres = script.get("presenter") or {}
    if pres.get("id") and pres.get("outfit"):
        try:
            from pipeline.presenters import (
                amplitude_envelope, load_cutout, overlay_canvas_size,
            )
            from pipeline.presenter_clips import kind_track, load_clip_pack
            cut = load_cutout(pres["id"], pres["outfit"])
            samples, sr = ms.load_wav(voice_wav)
            env = amplitude_envelope(samples, sr, FPS, total)
            seed = sum(ord(c) for c in (pres.get("id") or "nd")) % 50
            pack = load_clip_pack(pres["id"], pres["outfit"])
            kinds = kind_track(scenes, env, FPS, total, pack) if pack else None
            if pack:
                print(f"Presenter clips {pres['id']}/{pres['outfit']}: {', '.join(pack.kinds())}", flush=True)
            ow, oh = overlay_canvas_size(OVERLAY_TARGET_H, pad_feather=bool(pack))
            layout = ((script.get("presentation") or {}).get("layout") or "sidebar-left")
            ox, oy = overlay_position(layout, ow, oh)
            print(f"Presenter overlay {pres['id']}/{pres['outfit']} at ({ox},{oy}) "
                  f"in {len(overlay_chunk_ranges(total))} chunks", flush=True)
            body = mux_presenter_chunks(
                work, slides_mp4, total=total, ox=ox, oy=oy,
                cut=cut, env=env, pack=pack, scenes=scenes, seed=seed,
                target_h=OVERLAY_TARGET_H, kinds=kinds,
                pad_feather=bool(pack),
            )
        except Exception as exc:  # noqa: BLE001
            print(f"NOTE: presenter overlay skipped ({exc})", flush=True)
            body = slides_mp4

    burn_captions_audio(work, body, voice_wav, mp4, total, acc)
    thumb = render_thumbnail(script, scenes, script.get("logo_path"), out_dir / f"{name}-thumb.jpg")
    info = {
        "mp4": str(mp4),
        "thumbnail": str(thumb),
        "duration": round(total, 2),
        "size_mb": round(mp4.stat().st_size / 1e6, 1),
        "scenes": [{k: v for k, v in sc.items() if k != "words"} for sc in scenes],
    }
    (out_dir / f"{name}.json").write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n")
    return info


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Render a long 16:9 tutorial.")
    p.add_argument("script", type=Path)
    p.add_argument("--out-dir", type=Path, default=ROOT / "out")
    p.add_argument("--work-dir", type=Path, default=ROOT / "work")
    p.add_argument("--output-name", default=None)
    p.add_argument("--presenter", default=None, help="Force presenter id: saree or young")
    p.add_argument("--outfit", default=None, help="Force an outfit id for that presenter")
    a = p.parse_args(argv)
    script = json.loads(a.script.read_text(encoding="utf-8"))
    from pipeline.presenters import assign_presenter
    if a.presenter or a.outfit or not (script.get("presenter") or {}).get("path"):
        script = assign_presenter(script, presenter_id=a.presenter, outfit_id=a.outfit, kind="long")
    name = a.output_name or script.get("slug") or a.script.stem
    info = render_long(script, a.out_dir, a.work_dir, name)
    print(json.dumps({k: info[k] for k in ("mp4", "thumbnail", "duration", "size_mb")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
