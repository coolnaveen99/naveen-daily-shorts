"""Remember which uploads were watched, then break theme ties toward them.

This is the feedback step used by open-source Shorts pipelines such as
autopilot-shorts: upload, read view counts, let that steer the next pick.
It never overrides the least-used rule. It only breaks a tie.
"""
from __future__ import annotations

import json
from pathlib import Path

from pipeline.common import ROOT

LEARN_PATH = ROOT / "data" / "learn.json"


def load_scores(path: Path = LEARN_PATH) -> dict[str, float]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    scores = data.get("scores") or {}
    return {str(k): float(v) for k, v in scores.items()}


def average_by(rows: list[dict], views: dict[str, int], field: str) -> dict[str, float]:
    buckets: dict[str, list[int]] = {}
    for row in rows:
        vid = (row.get("video_id") or "").strip()
        key = (row.get(field) or "").strip()
        if not vid or not key or vid not in views:
            continue
        buckets.setdefault(key, []).append(int(views[vid]))
    return {key: sum(vals) / len(vals) for key, vals in buckets.items() if vals}


def pull_views(youtube, video_ids: list[str]) -> dict[str, int]:
    ids = [vid for vid in video_ids if vid][:40]
    if not ids:
        return {}
    resp = youtube.videos().list(part="statistics", id=",".join(ids)).execute()
    views = {}
    for item in resp.get("items") or []:
        views[item["id"]] = int((item.get("statistics") or {}).get("viewCount") or 0)
    return views


def refresh(youtube, rows: list[dict], path: Path = LEARN_PATH, field: str = "topic") -> dict[str, float]:
    views = pull_views(youtube, [r.get("video_id") or "" for r in rows])
    scores = average_by(rows, views, field)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"views": views, "scores": scores}, indent=2), encoding="utf-8")
    return scores
