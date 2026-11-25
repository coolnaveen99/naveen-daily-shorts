#!/usr/bin/env python3
"""Ingest Grok Imagine presenter clips into assets/presenters/clips/.

Reads a manifest of `character outfit type path` lines. Existing library
files are skipped unless --force is set, except for regenerated sources
listed in FORCE_REPLACE, which are always re-ingested.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.presenter_clips import CLIP_KINDS, clip_path, ingest_clip  # noqa: E402

DEFAULT_MANIFEST = Path("/workspace/nds-audit/presenter/clips/manifest.txt")

# Regenerated after a hands QA fail; always replace the library copies.
FORCE_REPLACE = {
    ("young", "green-hoodie", "talking"),
    ("young", "green-hoodie", "wave"),
}


def parse_manifest(path: Path) -> list[tuple[str, str, str, Path]]:
    rows: list[tuple[str, str, str, Path]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 3)
        if len(parts) != 4:
            raise ValueError(f"{path}:{lineno}: expected 'character outfit type path', got {raw!r}")
        pid, oid, kind, src = parts
        if kind not in CLIP_KINDS:
            raise ValueError(f"{path}:{lineno}: unknown clip kind {kind!r}")
        rows.append((pid, oid, kind, Path(src)))
    return rows


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    p.add_argument("--force", action="store_true", help="Re-ingest even if the library file exists")
    a = p.parse_args(argv)
    if not a.manifest.is_file():
        print(f"MISSING manifest {a.manifest}", file=sys.stderr)
        return 1
    rows = parse_manifest(a.manifest)
    if not rows:
        print(f"empty manifest {a.manifest}", file=sys.stderr)
        return 1
    n_ok = n_skip = 0
    for pid, oid, kind, src in rows:
        dest = clip_path(pid, oid, kind)
        force = a.force or (pid, oid, kind) in FORCE_REPLACE
        if dest.is_file() and not force:
            print(f"skip {pid}/{oid}/{kind} (exists)")
            n_skip += 1
            continue
        if not src.is_file():
            print(f"MISSING {pid}/{oid}/{kind} {src}", file=sys.stderr)
            return 1
        info = ingest_clip(src, dest)
        kb = info["bytes"] / 1024
        print(
            f"{pid}/{oid}/{kind}: {info['src_frames']} -> {info['out_frames']} frames "
            f"@ {info['fps']:.2f} fps, {kb:.0f} KB"
        )
        n_ok += 1
    print(f"ingested {n_ok}, skipped {n_skip}, total {len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
