#!/usr/bin/env python3
"""Growth helpers for Naveen Daily Shorts: hooks, titles, CTAs, voices, comments."""

from __future__ import annotations

import hashlib
import re

from pipeline.common import CHANNEL_HANDLE, CHANNEL_ID, load_playlist_ids

TITLE_LIMIT = 60
FORCE_SSL_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
COMMENT_SCOPE_HINT = "needs force-ssl scope"

SUBSCRIBE_CTAS = (
    "Follow for a new tech trick daily.",
    "Follow Naveen Daily for a new tech trick every day.",
    "Save this, and follow for the next tutorial.",
    "Follow Naveen Daily for more tech tutorials.",
)

COMMENT_PROMPTS = (
    "Tried this? Comment if it worked — or tell me what to cover next.",
    "Which step helped most? Drop it below and I'll make a follow-up.",
    "Want a part 2? Comment the tool I should do next.",
    "Did this save you time? Reply yes, or tell me where you got stuck.",
)

VOICES = (
    {
        "name": "en-IN-NeerjaExpressiveNeural",
        "fallback": "en-IN-NeerjaNeural",
        "lang": "en-IN",
        "tutorial_rate": "+12%",
        "news_rate": "+15%",
    },
    {
        "name": "en-IN-PrabhatNeural",
        "fallback": "en-IN-NeerjaNeural",
        "lang": "en-IN",
        "tutorial_rate": "+12%",
        "news_rate": "+14%",
    },
    {
        "name": "en-US-JennyNeural",
        "fallback": "en-US-AriaNeural",
        "lang": "en-US",
        "tutorial_rate": "+10%",
        "news_rate": "+12%",
    },
)

HOOK_MOTIONS = ("zoom_in", "zoom_out", "slide_left")
BODY_MOTIONS = ("slide_up", "slide_right", "slide_left", "zoom_in")
END_MOTIONS = ("zoom_in", "zoom_out")

WEAK_HOOK_PREFIXES = (
    "hey guys",
    "hey everyone",
    "hi guys",
    "hi everyone",
    "hello everyone",
    "welcome back",
    "welcome to",
    "in this video",
    "in this short",
    "today we are going to",
    "today we'll",
    "today we will",
    "today i",
    "so i wanted",
    "what's up",
)

_OLD_ENDINGS = re.compile(
    r"\s*(?:Save this and follow Naveen Daily for more\.|"
    r"Follow Naveen Daily for daily tech news\.)\s*$",
    re.I,
)

_SCOPE_HINTS = (
    "insufficientpermissions",
    "insufficient permission",
    "insufficient authentication scopes",
    "requested scope",
    "access_denied",
    "force-ssl",
    "forcessl",
    "invalid_scope",
)


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def stable_index(seed: str, n: int) -> int:
    if n <= 0:
        return 0
    digest = hashlib.sha1((seed or "").encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % n


def first_sentence(text: str) -> str:
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if p.strip()]
    return parts[0] if parts else ""


def normalize_hook(text: str, fallback: str = "") -> str:
    """One punchy sentence: strip weak intros, keep a question or bold promise."""
    hook = re.sub(r"\s+", " ", str(text or "")).strip().strip("\"'")
    low = hook.lower()
    for prefix in WEAK_HOOK_PREFIXES:
        if low.startswith(prefix):
            hook = hook[len(prefix):].lstrip(" ,:-")
            if hook:
                hook = hook[0].upper() + hook[1:]
            break
    hook = hook.strip()
    if not hook:
        hook = re.sub(r"\s+", " ", fallback or "").strip()
    if hook and hook[-1] not in ".!?":
        hook += "."
    return hook


def format_short_title(text: str, limit: int = TITLE_LIMIT) -> str:
    """Keyword-first title, no #Shorts (that belongs in the description), under 60 chars."""
    title = re.sub(r"\s+", " ", str(text or "")).strip()
    title = re.sub(r"\s*#shorts\b", "", title, flags=re.I)
    title = title.replace("<", "").replace(">", "").strip(" -–—|,")
    if len(title) <= limit:
        return title
    cut = title[:limit].rsplit(" ", 1)[0].rstrip(" ,;:.-–—")
    return (cut or title[:limit]).strip()


def pick_presentation(seed: str, *, tutorial: bool = False) -> dict:
    """Stable voice, layout, motion and CTA choices for a topic/story seed."""
    voice = dict(VOICES[stable_index(f"{seed}:voice", len(VOICES))])
    voice["rate"] = voice["tutorial_rate"] if tutorial else voice["news_rate"]
    cta = SUBSCRIBE_CTAS[stable_index(f"{seed}:cta", len(SUBSCRIBE_CTAS))]
    return {
        "voice": voice,
        "cta": cta,
        "motions": {
            "hook": HOOK_MOTIONS[stable_index(f"{seed}:hm", len(HOOK_MOTIONS))],
            "body": BODY_MOTIONS[stable_index(f"{seed}:bm", len(BODY_MOTIONS))],
            "end": END_MOTIONS[stable_index(f"{seed}:em", len(END_MOTIONS))],
        },
    }


def cta_headline(cta: str) -> str:
    return re.sub(r"\s+", " ", (cta or "").strip()).rstrip(".")


def loop_ending(hook: str, cta: str) -> str:
    """Short spoken close: a subscribe CTA, then a line that flows back into the hook."""
    cta = (cta or SUBSCRIBE_CTAS[0]).strip()
    core = (hook or "").rstrip(".!? ").strip()
    if not core:
        return cta
    if (hook or "").endswith("?"):
        return f"{cta} The first second has the answer."
    return f"{cta} That's how — {core}."


def strip_known_endings(script: str) -> str:
    return _OLD_ENDINGS.sub("", (script or "").rstrip()).rstrip()


def fit_script_ending(script: str, hook: str, cta: str, max_words: int) -> tuple[str, str]:
    """Replace a canned close with a loop-friendly CTA, staying inside the word cap."""
    body = strip_known_endings(script)
    for ending in (loop_ending(hook, cta), cta):
        candidate = f"{body} {ending}".strip()
        if word_count(candidate) <= max_words:
            return candidate, ending
    return f"{body} {cta}".strip(), cta


def replace_first_sentence(script: str, hook: str) -> str:
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", (script or "").strip()) if p.strip()]
    if not parts:
        return hook
    parts[0] = hook
    return " ".join(parts)


def playlist_watch_url(name: str | None, path=None) -> str | None:
    if not name:
        return None
    pid = load_playlist_ids(path).get(name.strip())
    if not pid:
        return None
    return f"https://www.youtube.com/playlist?list={pid}"


def series_line(playlist: str | None, path=None) -> str:
    url = playlist_watch_url(playlist, path=path)
    return f"More in this series: {url}" if url else ""


def build_engagement_comment(script: dict, path=None) -> str:
    seed = str(script.get("tutorial_id") or script.get("slug") or script.get("title") or "")
    question = COMMENT_PROMPTS[stable_index(f"{seed}:comment", len(COMMENT_PROMPTS))]
    lines = [question]
    url = playlist_watch_url(script.get("playlist"), path=path)
    if url:
        lines.append(f"Full series: {url}")
    lines.append(f"Follow {CHANNEL_HANDLE} for a new tech trick daily.")
    return "\n\n".join(lines)


def needs_force_ssl_scope(exc: BaseException) -> bool:
    content = ""
    raw = getattr(exc, "content", b"") or b""
    if isinstance(raw, bytes):
        content = raw.decode("utf-8", "replace")
    else:
        content = str(raw)
    blob = f"{content} {exc}".lower()
    return any(token in blob for token in _SCOPE_HINTS)


def apply_scenes_growth(scenes: list[dict], hook: str, ending: str, cta: str, motions: dict,
                        subhead: str | None = None) -> list[dict]:
    if not scenes:
        scenes = [{"id": "hook", "narration": hook, "visual": "hook"}]
    scenes[0]["id"] = scenes[0].get("id") or "hook"
    scenes[0]["narration"] = hook
    scenes[0]["headline"] = hook
    scenes[0]["hook_text"] = hook
    scenes[0]["visual"] = "hook"
    scenes[0]["motion"] = motions.get("hook") or "zoom_in"
    if subhead and subhead.strip() and subhead.strip().rstrip(".") not in hook:
        scenes[0]["subhead"] = subhead.strip()
    scenes[-1]["id"] = "end"
    scenes[-1]["narration"] = ending
    scenes[-1]["headline"] = cta_headline(cta)
    scenes[-1]["visual"] = "endcard"
    scenes[-1]["motion"] = motions.get("end") or "zoom_in"
    for scene in scenes[1:-1]:
        scene["motion"] = motions.get("body") or scene.get("motion") or "slide_up"
    return scenes


def finalize_script(script: dict, *, tutorial: bool, seed: str, max_words: int) -> dict:
    """Apply hook, title cap, looping CTA, voice rotation and a comment draft."""
    pres = pick_presentation(seed, tutorial=tutorial)
    scenes = list(script.get("scenes") or [])
    raw_hook = ""
    if scenes:
        raw_hook = scenes[0].get("narration") or scenes[0].get("hook_text") or ""
    if not raw_hook:
        raw_hook = first_sentence(script.get("script") or "")
    hook = normalize_hook(raw_hook, fallback=first_sentence(script.get("script") or ""))
    spoken = replace_first_sentence(script.get("script") or hook, hook)
    spoken, ending = fit_script_ending(spoken, hook, pres["cta"], max_words)
    subhead = script.get("headline") if tutorial else None
    script["script"] = spoken
    script["title"] = format_short_title(script.get("title") or script.get("headline") or hook)
    voice = pres["voice"]
    script["tts"] = {
        "engine": "edge-tts",
        "voice": voice["name"],
        "fallback": voice["fallback"],
        "rate": voice["rate"],
    }
    script["defaultAudioLanguage"] = voice["lang"]
    script["scenes"] = apply_scenes_growth(
        scenes, hook, ending, pres["cta"], pres["motions"], subhead=subhead
    )
    script["comment"] = build_engagement_comment(script)
    return script


# Re-export for upload comments (documented channel id).
CHANNEL_ID = CHANNEL_ID
