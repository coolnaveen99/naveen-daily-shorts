#!/usr/bin/env python3
"""Pre-recorded talking/gesture clips for cartoon presenters.

Clips are generated once (Grok Imagine), ingested (audio stripped, loop
crossfade pre-baked, lean H.264) and composited at render time. If a
character/outfit has no clips, the still + amplitude bob is used instead.
"""

from __future__ import annotations

import io
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
CLIPS_ROOT = ROOT / "assets" / "presenters" / "clips"

CLIP_KINDS = ("talking", "pointing", "idle", "wave")
CLIP_SIZE = (480, 640)  # library size; sources are cropped/scaled to this
# Fallback when a requested kind is missing.
KIND_FALLBACK = {
    "pointing": ("talking", "idle"),
    "wave": ("talking", "idle"),
    "talking": ("idle",),
    "idle": ("talking",),
}
LOOP_FADE_FRAMES = 8  # ~0.33 s at 24 fps
KIND_XFADE_S = 0.25
SILENCE_HOLD_S = 0.25
SPEAK_THRESH = 0.12
HOOK_VISUALS = {"hook", "title", "intro"}
WAVE_VISUALS = {"hook", "title", "intro", "recap", "outro", "cta"}
END_VISUALS = {"endcard", "end"}
# Soft rectangular fade so the opaque clip plate does not show as a hard navy box.
# Colour-keying is unsafe: the navy hoodie and royal-blue saree sit too close to the plate.
CLIP_EDGE_FEATHER_FRAC = 0.08
CLIP_EDGE_FEATHER_MIN = 16
CLIP_EDGE_FEATHER_MAX = 48


def clip_dir(presenter_id: str, outfit_id: str) -> Path:
    return CLIPS_ROOT / presenter_id / outfit_id


def clip_path(presenter_id: str, outfit_id: str, kind: str) -> Path:
    return clip_dir(presenter_id, outfit_id) / f"{kind}.mp4"


def clip_kinds_for(presenter_id: str, outfit_id: str) -> tuple[str, ...]:
    return tuple(k for k in CLIP_KINDS if clip_path(presenter_id, outfit_id, k).is_file())


def outfit_has_clips(presenter_id: str, outfit_id: str) -> bool:
    return bool(clip_kinds_for(presenter_id, outfit_id))


def clip_outfit_ids(presenter_id: str, all_outfit_ids: list[str]) -> list[str]:
    return [oid for oid in all_outfit_ids if outfit_has_clips(presenter_id, oid)]


# ---------------------------------------------------------------------------
# Ingest: strip audio, bake a loopable crossfade, encode lean H.264
# ---------------------------------------------------------------------------

def _probe_video(path: Path) -> dict:
    import json
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
    )
    info = json.loads(raw)
    video = next(s for s in info["streams"] if s.get("codec_type") == "video" and s.get("codec_name") != "mjpeg")
    fps_txt = video.get("avg_frame_rate") or "24/1"
    num, den = fps_txt.split("/") if "/" in fps_txt else (fps_txt, "1")
    fps = float(num) / float(den or 1) if float(den or 1) else 24.0
    return {
        "width": int(video["width"]),
        "height": int(video["height"]),
        "fps": fps,
        "duration": float(info["format"].get("duration") or 0),
        "nb_frames": int(video["nb_frames"]) if str(video.get("nb_frames", "N/A")).isdigit() else None,
    }


def read_mp4_frames(path: Path) -> tuple[list[Image.Image], float]:
    """Decode an mp4 into RGB PIL frames. Audio is ignored."""
    meta = _probe_video(path)
    w, h, fps = meta["width"], meta["height"], meta["fps"]
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-i", str(path), "-an", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, check=True)
    raw = proc.stdout
    stride = w * h * 3
    if stride <= 0 or len(raw) < stride:
        raise RuntimeError(f"no video frames in {path}")
    n = len(raw) // stride
    frames = [
        Image.frombytes("RGB", (w, h), raw[i * stride:(i + 1) * stride])
        for i in range(n)
    ]
    return frames, fps


def blend_frames(a: Image.Image, b: Image.Image, t: float) -> Image.Image:
    t = 0.0 if t < 0 else 1.0 if t > 1 else float(t)
    if a.size != b.size:
        b = b.resize(a.size, Image.Resampling.LANCZOS)
    aa = np.asarray(a.convert("RGB"), dtype=np.float32)
    bb = np.asarray(b.convert("RGB"), dtype=np.float32)
    out = (aa * (1.0 - t) + bb * t).clip(0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def bake_loop_frames(frames: list[Image.Image], fade: int = LOOP_FADE_FRAMES) -> list[Image.Image]:
    """Return a slightly shorter clip that loops: last frames crossfade into the start.

    Output starts at source frame `fade` and ends on a blend that meets it, so
    concatenating the result with itself has no hard cut.
    """
    t = len(frames)
    c = min(int(fade), max(1, t // 6))
    if t <= 2 * c + 2:
        return list(frames)
    out = [frames[i] for i in range(c, t - c)]
    for j in range(c):
        alpha = (j + 1) / c
        out.append(blend_frames(frames[t - c + j], frames[j], alpha))
    return out


def encode_rgb_frames(frames: list[Image.Image], dest: Path, fps: float, crf: int = 28) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not frames:
        raise ValueError("no frames to encode")
    w, h = frames[0].size
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
        "-r", str(fps), "-i", "pipe:0",
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-crf", str(crf), "-preset", "medium", "-movflags", "+faststart",
        str(dest),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    err = b""
    try:
        for fr in frames:
            if fr.size != (w, h):
                fr = fr.resize((w, h), Image.Resampling.LANCZOS)
            proc.stdin.write(fr.convert("RGB").tobytes())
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
        raise RuntimeError(f"clip encode failed: {err.decode('utf-8', 'replace')[-1500:]}")
    return dest


def scale_to_clip_size(
    im: Image.Image,
    size: tuple[int, int] = CLIP_SIZE,
    *,
    crop_top: int | None = None,
) -> Image.Image:
    """Crop a taller frame to the library aspect, then scale to `size`.

    9:16 sources are cropped to 3:4 starting at `crop_top` (kept high enough
    that hair stays in frame) and resized to 480×640. Sources already at
    `size` are returned unchanged.
    """
    im = im.convert("RGB")
    tw, th = size
    w, h = im.size
    if (w, h) == (tw, th):
        return im
    target_aspect = tw / float(th)
    if w / float(h) < target_aspect - 0.01:
        # Taller than 3:4 (e.g. 720×1280): crop height, keep full width.
        ch = max(1, int(round(w / target_aspect)))
        if ch < h:
            top = 0 if crop_top is None else int(crop_top)
            top = max(0, min(top, h - ch))
            im = im.crop((0, top, w, top + ch))
    elif w / float(h) > target_aspect + 0.01:
        cw = max(1, int(round(h * target_aspect)))
        left = max(0, (w - cw) // 2)
        im = im.crop((left, 0, left + cw, h))
    if im.size != (tw, th):
        im = im.resize((tw, th), Image.Resampling.LANCZOS)
    return im


def ingest_clip(
    src: Path,
    dest: Path,
    *,
    fade: int = LOOP_FADE_FRAMES,
    crf: int = 28,
    target_size: tuple[int, int] | None = CLIP_SIZE,
    crop_top: int | None = None,
    process_frame=None,
) -> dict:
    """Strip audio, bake a loop crossfade, write a lean H.264 file.

    Frames are optionally processed (e.g. watermark removal) then cropped
    and scaled to `target_size`. Existing 480×640 library clips are a no-op
    for the scale step.
    """
    frames, fps = read_mp4_frames(Path(src))
    out: list[Image.Image] = []
    for fr in frames:
        if process_frame is not None:
            fr = process_frame(fr)
        if target_size is not None:
            fr = scale_to_clip_size(fr, target_size, crop_top=crop_top)
        out.append(fr)
    looped = bake_loop_frames(out, fade=fade)
    encode_rgb_frames(looped, dest, fps, crf=crf)
    return {
        "src": str(src),
        "dest": str(dest),
        "src_frames": len(frames),
        "out_frames": len(looped),
        "fps": fps,
        "bytes": Path(dest).stat().st_size,
        "size": list(looped[0].size) if looped else None,
    }


# ---------------------------------------------------------------------------
# Runtime loading and playback
# ---------------------------------------------------------------------------

@dataclass
class Clip:
    kind: str
    fps: float
    # JPEG bytes per frame — keeps a 4-clip pack in tens of MB, not hundreds.
    encoded: list[bytes] = field(default_factory=list)
    _cache: dict = field(default_factory=dict, repr=False)

    @property
    def n(self) -> int:
        return len(self.encoded)

    @property
    def duration(self) -> float:
        return self.n / self.fps if self.fps else 0.0

    def frame(self, local_t: float) -> Image.Image:
        if not self.encoded:
            raise RuntimeError(f"empty clip {self.kind}")
        idx = int(local_t * self.fps) % self.n
        if idx < 0:
            idx = 0
        got = self._cache.get(idx)
        if got is None:
            got = Image.open(io.BytesIO(self.encoded[idx])).convert("RGB")
            self._cache[idx] = got
        return got


@dataclass
class ClipPack:
    presenter_id: str
    outfit_id: str
    clips: dict[str, Clip] = field(default_factory=dict)

    def kinds(self) -> tuple[str, ...]:
        return tuple(k for k in CLIP_KINDS if k in self.clips)

    def has(self, kind: str | None) -> bool:
        return bool(kind) and kind in self.clips

    def resolve(self, kind: str | None) -> str | None:
        if kind is None:
            return None
        if kind in self.clips:
            return kind
        for alt in KIND_FALLBACK.get(kind, ()):
            if alt in self.clips:
                return alt
        return next(iter(self.clips), None)


_PACK_CACHE: dict[tuple[str, str], ClipPack] = {}


def _jpeg_bytes(im: Image.Image, quality: int = 90) -> bytes:
    buf = io.BytesIO()
    im.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def load_clip_pack(presenter_id: str, outfit_id: str, *, force: bool = False) -> ClipPack | None:
    key = (presenter_id, outfit_id)
    if not force and key in _PACK_CACHE:
        return _PACK_CACHE[key]
    kinds = clip_kinds_for(presenter_id, outfit_id)
    if not kinds:
        return None
    pack = ClipPack(presenter_id, outfit_id, {})
    for kind in kinds:
        frames, fps = read_mp4_frames(clip_path(presenter_id, outfit_id, kind))
        pack.clips[kind] = Clip(kind=kind, fps=fps or 24.0, encoded=[_jpeg_bytes(fr) for fr in frames])
    _PACK_CACHE[key] = pack
    return pack


# ---------------------------------------------------------------------------
# Segment selection
# ---------------------------------------------------------------------------

def speaking_mask(
    envelope: np.ndarray | None,
    fps: float,
    n_frames: int | None = None,
    *,
    hold: float = SILENCE_HOLD_S,
    thresh: float = SPEAK_THRESH,
) -> np.ndarray:
    """True while the presenter should use a mouth-moving clip.

    Gaps of silence shorter than `hold` stay marked as speaking so the
    figure does not flicker into idle on brief pauses.
    """
    if envelope is None:
        n = n_frames or 1
        return np.zeros(n, dtype=bool)
    env = np.asarray(envelope, dtype=np.float32).reshape(-1)
    n = int(n_frames) if n_frames is not None else len(env)
    if n <= 0:
        return np.zeros(0, dtype=bool)
    if len(env) < n:
        env = np.pad(env, (0, n - len(env)), mode="edge")
    elif len(env) > n:
        env = env[:n]
    raw = env >= float(thresh)
    hold_n = max(1, int(round(hold * fps)))
    out = raw.copy()
    i = 0
    while i < n:
        if not raw[i]:
            j = i
            while j < n and not raw[j]:
                j += 1
            if (j - i) < hold_n:
                out[i:j] = True
            i = j
        else:
            i += 1
    return out


def _scene_at(scenes: list[dict] | None, t: float) -> dict | None:
    if not scenes:
        return None
    for sc in scenes:
        start = float(sc.get("start") or 0.0)
        end = float(sc.get("end") or start)
        if start <= t < end or (end == start and abs(t - start) < 1e-6):
            return sc
    last = scenes[-1]
    if t >= float(last.get("end") or 0.0) - 1e-6:
        return last
    first = scenes[0]
    if t < float(first.get("start") or 0.0):
        return first
    return None


_STEP_WORDS = frozenset({
    "click", "open", "type", "press", "run", "install", "tap", "select",
    "paste", "copy", "start", "stop", "drag", "save",
})


def _narration_does_a_step(scene: dict | None) -> bool:
    """Point when the spoken line is an action, even if no shell command survived."""
    if scene is None:
        return False
    if str(scene.get("command") or "").strip():
        return True
    text = f"{scene.get('narration') or ''} {scene.get('say') or ''}".lower()
    words = {chunk.strip(".,!?:;") for chunk in text.split()}
    return bool(words & _STEP_WORDS)


def clip_kind_at(t: float, scenes: list[dict] | None, speaking: bool) -> str | None:
    """Pick a clip kind for time t. None means do not draw a presenter (end card)."""
    sc = _scene_at(scenes, t)
    visual = (sc.get("visual") or "").lower() if sc else ""
    sid = (sc.get("id") or "").lower() if sc else ""
    if visual in END_VISUALS or sid in END_VISUALS:
        return None
    if not speaking:
        return "idle"
    if visual in HOOK_VISUALS or sid in HOOK_VISUALS:
        return "wave"
    if visual in WAVE_VISUALS or sid in WAVE_VISUALS:
        return "wave"
    if _narration_does_a_step(sc):
        return "pointing"
    return "talking"


def kind_track(
    scenes: list[dict] | None,
    envelope: np.ndarray | None,
    fps: float,
    duration: float,
    pack: ClipPack | None = None,
) -> list[str | None]:
    n = max(1, int(round(duration * fps)))
    speaking = speaking_mask(envelope, fps, n)
    out: list[str | None] = []
    for i in range(n):
        raw = clip_kind_at(i / fps, scenes, bool(speaking[i]))
        if pack is not None:
            out.append(pack.resolve(raw) if raw is not None else None)
        else:
            out.append(raw)
    return out


def sample_clip_frame(
    pack: ClipPack,
    kinds: list[str | None],
    fps: float,
    frame_i: int,
    *,
    xfade: float = KIND_XFADE_S,
) -> Image.Image | None:
    """RGB frame for render-frame i, with a short crossfade on kind changes."""
    if frame_i < 0 or frame_i >= len(kinds):
        return None
    cur = kinds[frame_i]
    if cur is None or not pack.has(cur):
        return None
    start = frame_i
    while start > 0 and kinds[start - 1] == cur:
        start -= 1
    local_t = (frame_i - start) / float(fps)
    frame = pack.clips[cur].frame(local_t)
    xfade_n = max(1, int(round(xfade * fps)))
    if start > 0 and (frame_i - start) < xfade_n:
        prev = kinds[start - 1]
        if prev and pack.has(prev):
            prev_start = start - 1
            while prev_start > 0 and kinds[prev_start - 1] == prev:
                prev_start -= 1
            prev_t = (frame_i - prev_start) / float(fps)
            incoming_a = (frame_i - start + 1) / xfade_n
            frame = blend_frames(pack.clips[prev].frame(prev_t), frame, incoming_a)
    return frame


def soft_edge_alpha(size: tuple[int, int], feather: int) -> Image.Image:
    """White interior, feathered transparent border. Never keys interior colour."""
    w, h = size
    feather = int(max(0, min(feather, w // 4, h // 4)))
    if feather <= 0:
        return Image.new("L", (w, h), 255)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rectangle(
        [feather, feather, w - 1 - feather, h - 1 - feather], fill=255
    )
    return mask.filter(ImageFilter.GaussianBlur(radius=feather / 2))


def clip_edge_feather(target_h: int) -> int:
    return max(
        CLIP_EDGE_FEATHER_MIN,
        min(CLIP_EDGE_FEATHER_MAX, int(round(target_h * CLIP_EDGE_FEATHER_FRAC))),
    )


def clip_edge_pad(feather: int) -> int:
    """Extra border so the gaussian fade does not eat pixels of the figure."""
    return 2 * max(0, int(feather))


def fit_clip_frame(
    rgb: Image.Image,
    target_h: int,
    *,
    feather: int | None = None,
    pad_feather: bool = False,
) -> Image.Image:
    """Scale a clip frame to target_h and apply a soft edge mask.

    H.264 clips are opaque, and a global navy key would eat the navy hoodie
    (and the royal-blue saree). A rectangular fade is cheap and safe: the
    plate edge blends into the canvas, the garment is untouched.

    When `pad_feather` is true, the fade is applied on a padded border so
    hands that reach the source frame edge stay fully opaque. Shorts keep
    the unpadded mask (the plate is smaller in the mid band).
    """
    if target_h <= 0:
        target_h = rgb.size[1]
    w, h = rgb.size
    scale = target_h / max(1, h)
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    im = rgb.convert("RGB").resize((nw, nh), Image.Resampling.LANCZOS)
    if feather is None:
        feather = clip_edge_feather(nh)
    if pad_feather and feather > 0:
        pad = clip_edge_pad(feather)
        fill = im.getpixel((0, 0))
        padded = Image.new("RGB", (nw + 2 * pad, nh + 2 * pad), fill)
        padded.paste(im, (pad, pad))
        im = padded
    im = im.convert("RGBA")
    if feather > 0:
        im.putalpha(soft_edge_alpha(im.size, feather))
    return im
