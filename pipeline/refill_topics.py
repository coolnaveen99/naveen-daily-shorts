#!/usr/bin/env python3
"""Refill long-video and tutorial-Short queues with verified evergreen topics."""

from __future__ import annotations

import argparse
import contextlib
import io
import ipaddress
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from pipeline.common import (
    KIND_LONG, KIND_SHORT, ROOT, normalize_url, read_posted,
)
from pipeline.dedup import find_duplicate, long_conflict
from pipeline.docfetch import fetch_doc_text

QUEUES = {
    "long": {
        "file": "data/long_topics.json",
        "threshold": 25,
        "target": 35,
        "kind": KIND_LONG,
        "fields": {"id", "title", "category", "playlist", "brand", "keywords", "sources", "hashtags", "used"},
    },
    "short": {
        "file": "data/tutorials.json",
        "threshold": 30,
        "target": 40,
        "kind": KIND_SHORT,
        "fields": {"id", "title", "category", "playlist", "series", "brand", "logo_file", "sources", "hashtags", "used"},
    },
}
CATEGORIES = {
    "local-ai": ("AI Builds & Tools", "AI in 60s"),
    "ai-tools": ("AI Builds & Tools", "AI in 60s"),
    "dev": ("AI Builds & Tools", "Dev in 60s"),
    "api": ("AI Builds & Tools", "Dev in 60s"),
    "web": ("AI Builds & Tools", "Dev in 60s"),
    "data": ("AI Builds & Tools", "Dev in 60s"),
    "cloud": ("AI Builds & Tools", "Dev in 60s"),
    "linux": ("AI Builds & Tools", "Dev in 60s"),
    "cli": ("AI Builds & Tools", "Dev in 60s"),
    "office": ("AI Builds & Tools", "PC Tips in 60s"),
    "pc": ("AI Builds & Tools", "PC Tips in 60s"),
    "productivity": ("AI Builds & Tools", "PC Tips in 60s"),
    "media": ("AI Builds & Tools", "PC Tips in 60s"),
    "apple": ("AI Builds & Tools", "PC Tips in 60s"),
    "phone": ("Mobile & Gadgets", "Phone Tips in 60s"),
    "security": ("Cybersecurity", "Stay Safe in 60s"),
    "career": ("Career & Jobs", "Career in 60s"),
}
LOGOS = {
    "python": "python.png", "git": "git.png", "github": "github.png",
    "docker": "docker.png", "curl": "curl.png", "ollama": "ollama.png",
    "hugging face": "huggingface.png", "android": "android.png",
    "apple": "apple.png", "google": "google.png", "microsoft": "microsoft.png",
    "vs code": "vscode.png", "visual studio code": "vscode.png",
    "lm studio": "lmstudio-ai.png", "postman": "postmanlabs.png",
    "gemini": "google-gemini.png",
}
MAX_ROUNDS = 4
TIME_BUDGET_SECONDS = 15 * 60


def load(root: Path, kind: str) -> dict:
    return json.loads((root / QUEUES[kind]["file"]).read_text(encoding="utf-8"))


def save(root: Path, kind: str, data: dict) -> None:
    (root / QUEUES[kind]["file"]).write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def posted(root: Path) -> list[dict]:
    return read_posted(root / "data" / "posted.csv")


def available(kind: str, data: dict, rows: list[dict]) -> list[dict]:
    from pipeline.long_video import long_candidates
    from pipeline.tutorials import unused_topics

    with contextlib.redirect_stdout(io.StringIO()):
        if kind == "long":
            return long_candidates(data, rows)
        return unused_topics(data, rows)


def public_https(url) -> bool:
    if not isinstance(url, str) or len(url) > 500 or re.search(r"\s", url):
        return False
    try:
        p = urlparse(url)
        host = (p.hostname or "").lower()
        if p.scheme != "https" or not host or "." not in host or p.username or p.password:
            return False
        if p.port not in (None, 443):
            return False
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            return True
    except ValueError:
        return False


def valid_topic(kind: str, t, root: Path = ROOT) -> bool:
    if not isinstance(t, dict) or set(t) != QUEUES[kind]["fields"]:
        return False
    if t.get("used") is not False:
        return False
    for key in ("id", "title", "category", "playlist", "brand"):
        value = t.get(key)
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            return False
        if any(ord(c) < 32 for c in value) or "<" in value or ">" in value:
            return False
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", t["id"]) or len(t["id"]) > 80:
        return False
    if kind == "long" and not t["id"].startswith("long-"):
        return False
    if not 10 <= len(t["title"]) <= 100 or len(t["brand"]) > 60:
        return False
    if t["category"] not in CATEGORIES:
        return False
    try:
        playlists = json.loads((root / "data" / "playlists.json").read_text(encoding="utf-8"))["news"]
    except (OSError, ValueError, KeyError):
        return False
    if t["playlist"] not in playlists:
        return False

    def strings(key: str, low: int, high: int) -> bool:
        v = t.get(key)
        return isinstance(v, list) and low <= len(v) <= high and all(
            isinstance(x, str) and x.strip() and len(x) <= (500 if key == "sources" else 100)
            for x in v
        )

    if not strings("sources", 1, 4) or not all(public_https(u) for u in t["sources"]):
        return False
    if not strings("hashtags", 1, 7) or not all(re.fullmatch(r"#[A-Za-z0-9]+", h) for h in t["hashtags"]):
        return False
    if kind == "long" and not strings("keywords", 1, 8):
        return False
    if kind == "short":
        if t["series"] not in {s for _, s in CATEGORIES.values()}:
            return False
        logo = t["logo_file"]
        if not isinstance(logo, str):
            return False
        if logo and logo not in {f"assets/logos/{v}" for v in LOGOS.values()}:
            return False
        if logo and not (root / logo).is_file():
            return False
    return True


def short_logo(brand: str, short_topics: list[dict], root: Path) -> str:
    key = brand.strip().lower()
    if key in LOGOS and (root / "assets" / "logos" / LOGOS[key]).is_file():
        return f"assets/logos/{LOGOS[key]}"
    # Reuse only known, validated logos from existing tutorials of the same brand.
    for t in short_topics:
        logo = t.get("logo_file") or ""
        if (t.get("brand") or "").lower() == key and logo in {f"assets/logos/{v}" for v in LOGOS.values()}:
            if (root / logo).is_file():
                return logo
    return ""


def normalize(kind: str, raw, short_topics: list[dict], root: Path):
    """Fill fields determined by local settings, leaving generated fields for validation."""
    if not isinstance(raw, dict):
        return raw
    t = dict(raw)
    category = t.get("category")
    if isinstance(category, str) and category in CATEGORIES:
        playlist, series = CATEGORIES[category]
        t.setdefault("playlist", playlist)
        if kind == "short":
            t.setdefault("series", series)
    if kind == "short" and isinstance(t.get("brand"), str):
        # Gemini never chooses local filesystem paths.
        t["logo_file"] = short_logo(t["brand"], short_topics, root)
    return t


def duplicate(kind: str, t: dict, topics: list[dict], rows: list[dict]) -> bool:
    title, urls = t["title"], t["sources"]
    if any(x.get("id") == t["id"] for x in topics):
        return True
    vk = QUEUES[kind]["kind"]
    comparison = []
    for row in rows:
        for u in [row.get("source_url") or ""]:
            comparison.append({"headline": row.get("headline") or "", "source_url": u, "kind": vk})
        comparison.append({"headline": row.get("headline") or "", "source_url": "", "kind": vk})
    for x in topics:
        sources = x.get("sources") or [""]
        for u in sources:
            comparison.append({"headline": x.get("title") or "", "source_url": u, "kind": vk})

    # Remove identical rows to keep the comparison fast on a growing backlog.
    seen = set()
    unique = []
    for r in comparison:
        key = (r["headline"], r["source_url"])
        if key not in seen:
            seen.add(key)
            unique.append(r)

    if kind == "long":
        if long_conflict(title, urls, unique):
            return True
    else:
        normalized = {normalize_url(u) for u in urls}
        if any(normalize_url(r["source_url"]) in normalized for r in unique if r["source_url"]):
            return True
        if find_duplicate(title, urls, unique, kinds={vk}, days=None, threshold=0.6, min_shared=3):
            return True
    return False


def build_prompt(kind: str, count: int, queues: dict, rows: list[dict], rejected: list[str]) -> str:
    if kind == "long":
        example = {
            "id": "long-pillow-images", "title": "How to Batch Process Photos with Python Pillow",
            "category": "media", "playlist": "AI Builds & Tools", "brand": "Pillow",
            "keywords": ["pillow", "photos", "thumbnails"],
            "sources": ["https://pillow.readthedocs.io/en/stable/handbook/tutorial.html"],
            "hashtags": ["#Pillow", "#Python"], "used": False,
        }
        fmt = "10-minute 16:9 tutorial. Sources combined must contain several thousand characters of detailed instructions."
    else:
        example = {
            "id": "openssl-checksum", "title": "Verify a Download with an OpenSSL Checksum",
            "category": "security", "playlist": "Cybersecurity", "series": "Stay Safe in 60s",
            "brand": "OpenSSL", "logo_file": "",
            "sources": ["https://docs.openssl.org/master/man1/openssl-dgst/"],
            "hashtags": ["#OpenSSL", "#Cybersecurity"], "used": False,
        }
        fmt = "short tutorial of about one minute that teaches one specific task."
    existing = []
    for q in ("long", "short"):
        existing.extend(t.get("title") or "" for t in queues[q]["topics"])
    existing.extend(r.get("headline") or "" for r in rows)
    unique = list(dict.fromkeys(x for x in existing if x))
    # Keep the prompt bounded as the channel grows; local checks still cover everything.
    unique = unique[-800:]
    mapping = "\n".join(f"- {c}: playlist \"{p}\", series \"{s}\"" for c, (p, s) in CATEGORIES.items())
    return f"""Propose {count} new, distinct, evergreen how-to topics for "Naveen Daily", a practical tech YouTube channel.
Each topic becomes a {fmt}

Use real, official documentation URLs that you are confident exist. Prefer stable,
server-rendered documentation or official raw GitHub README files, such as
docs.python.org, readthedocs.io, Git, GNU manuals, and similar project docs.
Avoid JavaScript-only pages, support.google.com, PDF files, homepages, search pages,
news articles, and sites that often block automated requests. Use 1 to 3 HTTPS sources per topic.
Mix programming, Linux, office apps, privacy, mobile, media and productivity topics.
Do not propose news, gambling, or video-game topics.
Do not repeat or rephrase any existing topic or reuse its sources.

Return ONLY a JSON object: {{"topics": [...]}}.
Every topic must have EXACTLY the fields in this example (the example is only a schema;
do not propose that same topic):
{json.dumps(example, ensure_ascii=False)}
id: unique lowercase words separated by hyphens{" and starting with long-" if kind == "long" else ""}.
title: 10-100 characters. used: always false.
hashtags: 1-7 items, each starting with # followed only by letters and digits.
{"logo_file: always an empty string." if kind == "short" else "keywords: 2-5 lowercase keywords."}

Allowed categories and their playlist/series:
{mapping}

Existing topics (do not duplicate):
""" + "\n".join(f"- {x}" for x in unique) + (
        "\n\nThese proposals were rejected earlier in this run; propose different topics:\n"
        + "\n".join(f"- {x}" for x in rejected[-60:]) if rejected else ""
    )


def gemini_writer():
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise SystemExit("GEMINI_API_KEY is not set")
    from google import genai
    from pipeline.long_video import long_models
    from pipeline.pick_story import _extract_json, generate_script

    client = genai.Client(api_key=key)

    def write(prompt: str) -> dict:
        response, model = generate_script(client, prompt, models=long_models(), timeout_ms=120_000)
        print(f"Topic proposals written with {model}", flush=True)
        return _extract_json((response.text or "").strip())

    return write


def refill(root: Path = ROOT, write=None, fetch=fetch_doc_text, dry_run: bool = False,
           manifest: Path | None = None) -> int:
    rows = posted(root)
    queues = {k: load(root, k) for k in QUEUES}
    added = {k: [] for k in QUEUES}
    failed = False
    started = time.monotonic()
    cache: dict[str, str | Exception] = {}

    def get(url: str, kind: str):
        key = kind + ":" + url
        if key not in cache:
            try:
                text = fetch(url, max_chars=12000 if kind == "long" else 9000)
                body = text.strip()
                minimum = 1200 if kind == "long" else 600
                if len(body) < minimum:
                    raise ValueError(f"only {len(body)} chars of text")
                low = body[:1000].lower()
                if any(s in low for s in ("access denied", "403 forbidden", "just a moment...", "page not found")):
                    raise ValueError("blocked or missing page")
                cache[key] = body
            except Exception as exc:  # noqa: BLE001
                cache[key] = exc
        return cache[key]

    for kind, cfg in QUEUES.items():
        data = queues[kind]
        before = len(available(kind, data, rows))
        print(f"{kind}: {before} available before refill (threshold {cfg['threshold']})", flush=True)
        if before >= cfg["threshold"]:
            print(f"{kind}: enough topics; skipping refill", flush=True)
            continue
        if write is None:
            write = gemini_writer()
        rejected: list[str] = []
        for attempt in range(1, MAX_ROUNDS + 1):
            need = cfg["target"] - before - len(added[kind])
            if need <= 0 or time.monotonic() - started > TIME_BUDGET_SECONDS:
                break
            count = min(20, need + 4)
            print(f"{kind}: requesting {count} topics (round {attempt}/{MAX_ROUNDS})", flush=True)
            try:
                response = write(build_prompt(kind, count, queues, rows, rejected))
                proposals = response.get("topics") if isinstance(response, dict) else None
                if not isinstance(proposals, list):
                    raise ValueError("Gemini response has no topics list")
            except Exception as exc:  # noqa: BLE001
                print(f"WARNING: {kind}: could not get topic proposals: {exc}", flush=True)
                continue

            candidates = []
            for raw in proposals[:30]:
                t = normalize(kind, raw, queues["short"]["topics"], root)
                if not valid_topic(kind, t, root):
                    label = str(raw.get("title") or raw.get("id") or "unknown") if isinstance(raw, dict) else "unknown"
                    print(f"{kind}: rejected invalid topic: {label[:120]}", flush=True)
                    rejected.append(label[:120])
                    continue
                if duplicate(kind, t, data["topics"], rows) or duplicate(kind, t, candidates, []):
                    print(f"{kind}: rejected duplicate: {t['title']}", flush=True)
                    rejected.append(t["title"])
                    continue
                candidates.append(t)

            urls = list(dict.fromkeys(u for t in candidates for u in t["sources"]))
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda u: get(u, kind), urls))

            for t in candidates:
                if len(added[kind]) >= cfg["target"] - before:
                    break
                good = []
                for u in t["sources"]:
                    result = get(u, kind)
                    if isinstance(result, Exception):
                        print(f"{kind}: rejected source {u}: {result}", flush=True)
                    else:
                        good.append(u)
                if not good:
                    rejected.append(t["title"])
                    continue
                # Keep only the sources that passed verification.
                t = {**t, "sources": good}
                minimum_total = 2500 if kind == "long" else 600
                if sum(len(get(u, kind)) for u in good) < minimum_total:
                    print(f"{kind}: rejected topic with too little documentation: {t['title']}", flush=True)
                    rejected.append(t["title"])
                    continue
                if not valid_topic(kind, t, root) or duplicate(kind, t, data["topics"], rows):
                    rejected.append(t["title"])
                    continue
                data["topics"].append(t)
                added[kind].append(t)
                print(f"{kind}: added {t['id']}: {t['title']}", flush=True)

        after = len(available(kind, data, rows))
        print(f"{kind}: {after} available after refill ({len(added[kind])} added)", flush=True)
        if not added[kind]:
            failed = True
        if added[kind] and not dry_run:
            save(root, kind, data)

    if manifest:
        manifest.write_text(json.dumps(added, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### Topic refill\n\n")
            for k in QUEUES:
                f.write(f"- {k}: {len(added[k])} added; {len(available(k, queues[k], rows))} available after refill.\n")
    if failed:
        print("ERROR: at least one low queue received no verified topics", flush=True)
        return 1
    return 0


_MISSING = object()


def merge_values(base, upstream, local):
    """Three-way merge. Conflicts prefer the commit being replayed."""
    if local == upstream:
        return local
    if local == base:
        return upstream
    if upstream == base:
        return local
    if isinstance(upstream, dict) and isinstance(local, dict) and (isinstance(base, dict) or base is _MISSING):
        b = base if isinstance(base, dict) else {}
        out = {}
        for k in list(upstream) + [k for k in local if k not in upstream]:
            v = merge_values(b.get(k, _MISSING), upstream.get(k, _MISSING), local.get(k, _MISSING))
            if v is not _MISSING:
                out[k] = v
        return out
    if (isinstance(upstream, list) and isinstance(local, list)
            and (isinstance(base, list) or base is _MISSING)):
        b = base if isinstance(base, list) else []
        if all(isinstance(x, dict) and "id" in x for x in b + upstream + local):
            bi = {x["id"]: x for x in b}
            ui = {x["id"]: x for x in upstream}
            li = {x["id"]: x for x in local}
            out = []
            for k in list(ui) + [k for k in li if k not in ui]:
                v = merge_values(bi.get(k, _MISSING), ui.get(k, _MISSING), li.get(k, _MISSING))
                if v is not _MISSING:
                    out.append(v)
            return out
    return local


def resolve_rebase_conflicts(root: Path = ROOT) -> int:
    """Resolve conflicts limited to the published topic/state data during a rebase."""
    def git(*args, check=True):
        return subprocess.run(["git", *args], cwd=root, text=True, capture_output=True, check=check)

    files = git("diff", "--name-only", "--diff-filter=U").stdout.split()
    allowed = {"data/long_topics.json", "data/tutorials.json", "data/state.json", "data/posted.csv"}
    if not files or any(f not in allowed for f in files):
        return 1
    results = {}
    for f in files:
        stages = []
        for stage in (1, 2, 3):
            p = git("show", f":{stage}:{f}", check=False)
            if p.returncode:
                return 1
            stages.append(p.stdout)
        if f.endswith(".csv"):
            import csv
            base, upstream, local = [list(csv.DictReader(io.StringIO(s))) for s in stages]
            fields = csv.DictReader(io.StringIO(stages[1])).fieldnames
            if not fields or any(k not in fields for r in local for k in r):
                return 1
            merged = list(upstream)
            for row in local:
                if row not in base and row not in merged:
                    merged.append(row)
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
            w.writeheader()
            w.writerows(merged)
            results[f] = buf.getvalue()
        else:
            base, upstream, local = [json.loads(s) for s in stages]
            results[f] = json.dumps(merge_values(base, upstream, local), indent=2, ensure_ascii=False) + "\n"
    for f, content in results.items():
        (root / f).write_text(content, encoding="utf-8")
        git("add", "--", f)
    return 0


def continue_or_pull(root: Path = ROOT) -> int:
    branch = os.environ.get("GITHUB_REF_NAME") or "main"
    p = subprocess.run(["git", "pull", "--rebase", "--autostash", "origin", branch], cwd=root)
    if p.returncode == 0:
        return 0
    for _ in range(5):
        if resolve_rebase_conflicts(root):
            return 1
        env = {**os.environ, "GIT_EDITOR": "true"}
        p = subprocess.run(["git", "-c", "core.editor=true", "rebase", "--continue"], cwd=root, env=env)
        if p.returncode == 0:
            return 0
    return 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Generate and verify topics without writing data files")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--pull-rebase", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.pull_rebase:
        return continue_or_pull()
    return refill(dry_run=args.dry_run, manifest=args.manifest)


if __name__ == "__main__":
    raise SystemExit(main())
