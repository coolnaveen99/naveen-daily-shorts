#!/usr/bin/env python3
"""Ingest the five college-presenter characters into assets/presenters/.

Cleans the Gemini sparkle watermark from stills and clip frames, writes
864×1152 PNG cutouts + navy JPGs, and ingests clips at the library size
(480×640, audio stripped, loop crossfade, CRF 28). denim-jacket-pointing
is not ingested as pointing (it does not point; pointing falls back to
talking). Missing idle clips are built from the closed-mouth tail of talking.
"""

from __future__ import annotations

import sys
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.presenter_clips import (  # noqa: E402
    CLIP_SIZE,
    bake_loop_frames,
    encode_rgb_frames,
    ingest_clip,
    read_mp4_frames,
    scale_to_clip_size,
)

CUTOUT_SIZE = (864, 1152)
SRC_STILLS = Path("/workspace/nds-audit/presenter/college")
SRC_CLIPS = SRC_STILLS / "clips"
ASSETS = ROOT / "assets" / "presenters"

# crop_top keeps hair in a 3:4 window (hair_top - 40px) on 720×1280 sources.
CHARACTERS = (
    {
        "id": "woman-denim",
        "outfit": "denim-jacket",
        "label": "Woman in a denim jacket",
        "outfit_label": "Light wash denim jacket",
        "crop_top": 39,
        "skip_kinds": ("pointing",),  # source does not point
    },
    {
        "id": "woman-pink",
        "outfit": "pink-hoodie",
        "label": "Woman in a navy blazer",
        "outfit_label": "Navy blazer and pink top",
        "crop_top": 40,
        "skip_kinds": (),
    },
    {
        "id": "woman-yellow",
        "outfit": "yellow-kurti",
        "label": "Woman in a yellow kurti",
        "outfit_label": "Yellow kurti",
        "crop_top": 69,
        "skip_kinds": (),
    },
    {
        "id": "woman-striped",
        "outfit": "striped-tee",
        "label": "Woman in a striped tee",
        "outfit_label": "Black and white striped tee",
        "crop_top": 29,
        "skip_kinds": (),
    },
    {
        "id": "woman-teal",
        "outfit": "teal-sweatshirt",
        "label": "Woman in a teal sweatshirt",
        "outfit_label": "Teal knit sweatshirt",
        "crop_top": 56,
        "skip_kinds": (),
    },
)


def _cv2():
    import cv2  # optional, used only at ingest time
    return cv2


def _sparkle_template_bgr() -> "np.ndarray":
    """Build a synthetic 4-point Gemini sparkle on navy, plus the still crop if present."""
    cv2 = _cv2()
    # Procedural star works at any scale and does not depend on a QA file.
    size = 96
    canvas = np.zeros((size, size, 3), dtype=np.uint8)
    canvas[:] = (58, 26, 11)  # BGR navy-ish
    cx = cy = size // 2
    pts = []
    for i in range(8):
        ang = i * np.pi / 4 - np.pi / 2
        r = 42 if i % 2 == 0 else 14
        pts.append((int(cx + r * np.cos(ang)), int(cy + r * np.sin(ang))))
    cv2.fillConvexPoly(canvas, np.array(pts, dtype=np.int32), (185, 175, 165))
    return canvas


# Per-outfit Gemini diamond-sparkle templates (80×80 crops) and the
# correlation threshold that catches that outfit's watermark without
# inpainting hands, faces or garment edges. Striped-tee clips have no
# reliable fabric sparkle; they only use the navy-plate blob detector.
SPARKLE_TEMPLATES = Path(__file__).resolve().parent / "sparkle_templates"
OUTFIT_SPARKLE = {
    "denim-jacket": ("denim", 0.70),
    "pink-hoodie": ("pink", 0.80),
    "yellow-kurti": ("yellow", 0.96),
    "teal-sweatshirt": ("teal", 0.80),
}

_TEMPLATE_CACHE: dict[str, np.ndarray] = {}


def _load_sparkle_template(name: str) -> np.ndarray | None:
    if name in _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE[name]
    path = SPARKLE_TEMPLATES / f"{name}.png"
    if not path.is_file():
        return None
    tmpl = np.asarray(Image.open(path).convert("L"))
    _TEMPLATE_CACHE[name] = tmpl
    return tmpl


def sparkle_mask(im: Image.Image, *, outfit: str | None = None) -> np.ndarray:
    """Mask Gemini 4-point sparkles on navy or on the figure."""
    cv2 = _cv2()
    bgr = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hits: list[tuple[float, int, int, int, int]] = []

    plans: list[tuple[str, float]] = []
    if outfit in OUTFIT_SPARKLE:
        plans.append(OUTFIT_SPARKLE[outfit])
    elif outfit is None:
        # Stills/unknown: only the high-confidence outfit templates.
        plans.extend(OUTFIT_SPARKLE.values())

    # Clip frames are 720×1280; stills are 1792×2400 (≈2.5×).
    if max(h, w) >= 1600:
        scales = (1.8, 2.0, 2.2, 2.4, 2.6, 2.8)
    else:
        scales = (0.8, 0.9, 1.0, 1.15, 1.3)
    for name, thresh in plans:
        tmpl = _load_sparkle_template(name)
        if tmpl is None:
            continue
        for sc in scales:
            tw = max(20, int(tmpl.shape[1] * sc))
            th = max(20, int(tmpl.shape[0] * sc))
            if th >= h or tw >= w:
                continue
            t = cv2.resize(
                tmpl, (tw, th),
                interpolation=cv2.INTER_AREA if sc < 1 else cv2.INTER_CUBIC,
            )
            res = cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED)
            for _ in range(3):
                _, maxv, _, maxl = cv2.minMaxLoc(res)
                if maxv < thresh:
                    break
                x, y = int(maxl[0]), int(maxl[1])
                hits.append((float(maxv), x, y, tw, th))
                cv2.circle(res, maxl, max(tw, th) // 2, 0, -1)

    # Isolated pale stars sitting on navy (typical still / background mark).
    a = np.asarray(im.convert("RGB"), dtype=np.int16)
    luma = 0.3 * a[:, :, 0] + 0.59 * a[:, :, 1] + 0.11 * a[:, :, 2]
    sat = a.max(2) - a.min(2)
    seed = np.median(a[: max(8, h // 40), :].reshape(-1, 3), 0)
    dist = np.linalg.norm(a.astype(np.float32) - seed, axis=2)
    navy = dist < 45
    pale = (luma > 85) & (luma < 210) & (sat < 55)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(pale.astype(np.uint8), 8)
    for i in range(1, num):
        n = int(stats[i, cv2.CC_STAT_AREA])
        if n < 50 or n > 6000:
            continue
        x1, y1 = int(stats[i, cv2.CC_STAT_LEFT]), int(stats[i, cv2.CC_STAT_TOP])
        bw, bh = int(stats[i, cv2.CC_STAT_WIDTH]), int(stats[i, cv2.CC_STAT_HEIGHT])
        if bw < 18 or bh < 18 or bw > 180 or bh > 180:
            continue
        ar = bw / bh
        if ar < 0.55 or ar > 1.8:
            continue
        fill = n / (bw * bh)
        if fill < 0.15 or fill > 0.7:
            continue
        pad = 8
        ry1, ry2 = max(0, y1 - pad), min(h, y1 + bh + pad)
        rx1, rx2 = max(0, x1 - pad), min(w, x1 + bw + pad)
        ring = np.ones((ry2 - ry1, rx2 - rx1), dtype=bool)
        ring[y1 - ry1:y1 - ry1 + bh, x1 - rx1:x1 - rx1 + bw] = False
        navy_frac = float(navy[ry1:ry2, rx1:rx2][ring].mean()) if ring.any() else 0.0
        if navy_frac < 0.7:
            continue
        hits.append((0.99, x1, y1, bw, bh))

    hits.sort(reverse=True)
    mask = np.zeros((h, w), dtype=np.uint8)
    used = 0
    for _score, x, y, tw, th in hits:
        if tw * th > 30_000:
            continue
        cx, cy = int(x + tw / 2), int(y + th / 2)
        # A tight ellipse covers the diamond without smearing a wide garment patch.
        rad = max(28, min(48, int(max(tw, th) * 0.45)))
        cv2.ellipse(mask, (cx, cy), (rad, rad), 0, 0, 360, 255, -1)
        used += 1
        if used >= 4:
            break
    if mask.any():
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))
        if mask.mean() > 255 * 0.025:
            return np.zeros((h, w), dtype=np.uint8)
    return mask


def remove_sparkles(im: Image.Image, *, outfit: str | None = None) -> Image.Image:
    """Inpaint Gemini sparkle watermarks. Safe to run when none are present."""
    cv2 = _cv2()
    mask = sparkle_mask(im, outfit=outfit)
    if not mask.any():
        return im.convert("RGB")
    bgr = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
    out = cv2.inpaint(bgr, mask, 3, cv2.INPAINT_TELEA)
    return Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))


def _rembg_session():
    import os
    os.environ.setdefault("U2NET_HOME", "/tmp/u2net")
    from rembg import new_session
    session = getattr(_rembg_session, "_session", None)
    if session is None:
        session = new_session("u2net")
        _rembg_session._session = session
    return session


def make_cutout(rgb: Image.Image, size: tuple[int, int] = CUTOUT_SIZE, feather: float = 1.5) -> Image.Image:
    """RGBA silhouette at the library cutout size (rembg, ingest-time only).

    Colour-key / flood-fill is unsafe on the navy blazer and the yellow
    character's jeans, and GrabCut left a vignette halo on several stills.
    """
    from rembg import remove
    rgb = rgb.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    out = remove(rgb, session=_rembg_session()).convert("RGBA")
    alpha = np.asarray(out)[:, :, 3].copy()
    # Drop almost-clear fringe so leftover plate dust does not show.
    alpha[alpha < 10] = 0
    alpha_im = Image.fromarray(alpha, "L")
    if feather and feather > 0:
        alpha_im = alpha_im.filter(ImageFilter.GaussianBlur(radius=feather / 2))
    out.putalpha(alpha_im)
    return out



def write_stills(char: dict) -> tuple[Path, Path]:
    src = SRC_STILLS / f"{char['outfit']}.png"
    if not src.is_file():
        raise FileNotFoundError(src)
    cleaned = remove_sparkles(Image.open(src), outfit=char["outfit"])
    dest_dir = ASSETS / char["id"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    jpg = dest_dir / f"{char['outfit']}.jpg"
    png = dest_dir / f"{char['outfit']}.png"
    # Navy still at library size (no watermark).
    still = cleaned.resize(CUTOUT_SIZE, Image.Resampling.LANCZOS)
    still.convert("RGB").save(jpg, quality=92, optimize=True)
    make_cutout(cleaned).save(png, optimize=True)
    return png, jpg


def ingest_one(char: dict, kind: str, src: Path) -> dict:
    dest = ASSETS / "clips" / char["id"] / char["outfit"] / f"{kind}.mp4"
    info = ingest_clip(
        src,
        dest,
        target_size=CLIP_SIZE,
        crop_top=char["crop_top"],
        process_frame=lambda fr, _o=char["outfit"]: remove_sparkles(fr, outfit=_o),
    )
    return info


def make_idle_from_talking(char: dict, talking_src: Path) -> dict:
    """Hold the closed-mouth tail of talking as a loopable idle."""
    frames, fps = read_mp4_frames(talking_src)
    if not frames:
        raise RuntimeError(f"no frames in {talking_src}")
    # Last ~1.6s is a closed-mouth settle on these sources.
    n = max(8, int(round(fps * 1.6)))
    tail = frames[-n:]
    last = tail[-1]
    # Prefer a fully closed mouth: use the last source frame held for ~5s.
    cleaned = scale_to_clip_size(
        remove_sparkles(last, outfit=char["outfit"]), CLIP_SIZE, crop_top=char["crop_top"]
    )
    processed = [cleaned] * max(24, int(round(fps * 5)))
    dest = ASSETS / "clips" / char["id"] / char["outfit"] / "idle.mp4"
    looped = bake_loop_frames(processed)
    encode_rgb_frames(looped, dest, fps, crf=28)
    return {
        "src": str(talking_src),
        "dest": str(dest),
        "src_frames": len(frames),
        "out_frames": len(looped),
        "fps": fps,
        "bytes": dest.stat().st_size,
        "size": list(looped[0].size),
        "kind": "idle-from-talking",
    }


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    force = "--force" in argv
    stills_only = "--stills-only" in argv
    n_ok = n_skip = 0
    for char in CHARACTERS:
        png, jpg = write_stills(char)
        print(f"cutout {char['id']}/{char['outfit']}: {png.stat().st_size // 1024} KB png, {jpg.stat().st_size // 1024} KB jpg")
        if stills_only:
            n_ok += 1
            continue
        skip = set(char.get("skip_kinds") or ())
        talking_src = SRC_CLIPS / f"{char['outfit']}-talking.mp4"
        for kind in ("talking", "pointing", "idle", "wave"):
            if kind in skip:
                print(f"skip {char['id']}/{char['outfit']}/{kind} (reclassified; fallback covers it)")
                n_skip += 1
                continue
            src = SRC_CLIPS / f"{char['outfit']}-{kind}.mp4"
            dest = ASSETS / "clips" / char["id"] / char["outfit"] / f"{kind}.mp4"
            if dest.is_file() and not force:
                print(f"skip {char['id']}/{char['outfit']}/{kind} (exists)")
                n_skip += 1
                continue
            if not src.is_file():
                if kind == "idle" and talking_src.is_file():
                    info = make_idle_from_talking(char, talking_src)
                    print(
                        f"{char['id']}/{char['outfit']}/idle: built from talking "
                        f"{info['out_frames']} frames, {info['bytes'] / 1024:.0f} KB"
                    )
                    n_ok += 1
                    continue
                print(f"MISSING {src}", file=sys.stderr)
                return 1
            info = ingest_one(char, kind, src)
            print(
                f"{char['id']}/{char['outfit']}/{kind}: {info['src_frames']} -> {info['out_frames']} "
                f"frames {info.get('size')}, {info['bytes'] / 1024:.0f} KB"
            )
            n_ok += 1
    print(f"ingested {n_ok}, skipped {n_skip}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
