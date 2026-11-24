#!/usr/bin/env python3
"""Growth helpers for Naveen Daily Shorts: hooks, titles, CTAs, voices, comments."""

from __future__ import annotations

import hashlib
import re

from pipeline.common import CHANNEL_HANDLE, CHANNEL_ID, load_playlist_ids

TITLE_LIMIT = 60
FORCE_SSL_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
COMMENT_SCOPE_HINT = "needs force-ssl scope"

# Every spoken and on-screen CTA must name the channel. No nameless variants.
CANONICAL_CTA = "Follow Naveen Daily for a new tech trick every day."
SUBSCRIBE_CTAS = (
    "Follow Naveen Daily for a new tech trick every day.",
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

# Prompt / template leakage and hook-loop filler that must never be spoken.
_META_PATTERN = re.compile(
    r"(?:"
    r"the\s+first\s+second\s+(?:is|has|holds|contains)\s+the\s+answer"
    r"|(?:the\s+)?answer\s+(?:is|has|lives|sits)\s+in\s+the\s+first\s+second"
    r"|in\s+the\s+first\s+second\s+is\s+the\s+answer"
    r"|that'?s\s+how\s*[—–-]\s*[^.!?]*"
    r"|loops?\s+back\s+to\s+the\s+hook"
    r"|(?:a\s+)?punchy\s+spoken\s+first\s+line(?:\s+of\s+max(?:imum)?\s+\d+\s+words)?"
    r"|spoken\s+first\s+line(?:\s+of\s+max(?:imum)?\s+\d+\s+words)?"
    r"|max(?:imum)?\s+\d+\s+words"
    r"|do\s+not\s+write\s+an?\s+(?:ending|subscribe(?:\s+line)?)"
    r"|one\s+is\s+added\s+automatically(?:\s+so\s+the\s+last\s+line\s+loops?\s+back\s+to\s+the\s+hook)?"
    r"|subscribe\s+line"
    r"|hook\s+instructions?"
    r"|this\s+is\s+the\s+hook"
    r"|write\s+(?:a\s+|the\s+)?hook\b"
    r"|(?:^|[.!?]\s+)(?:hook|cta|ending|narration)\s*:\s*"
    r")"
    r"[^.!?]*",
    re.I,
)

_META_LABEL = re.compile(
    r"^\s*(?:hook|cta|ending|narration|subscribe(?:\s+line)?)\s*:\s*",
    re.I,
)

_TRAILING_ENDINGS = re.compile(
    r"\s*(?:"
    r"Save this and follow Naveen Daily for more\.|"
    r"Follow Naveen Daily for daily tech news\.|"
    r"Follow Naveen Daily for a new tech trick every day\.|"
    r"Follow Naveen Daily for more tech tutorials\.|"
    r"Follow for a new tech trick daily\.|"
    r"Save this, and follow for the next tutorial\.|"
    r"Save this \+ follow for more\.|"
    r"The first second (?:has|is|holds) the answer\.|"
    r"That'?s how\s*[—–-]\s*[^.!?]+[.!]?"
    r")\s*$",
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


def has_meta_phrase(text: str) -> bool:
    """True when spoken copy still contains hook/answer/timing prompt leakage."""
    blob = re.sub(r"\s+", " ", text or "").strip()
    if not blob:
        return False
    if _META_LABEL.search(blob):
        return True
    return bool(_META_PATTERN.search(blob))


def sanitize_spoken_text(text: str) -> str:
    """Strip meta phrases about hooks, answers, and seconds from spoken copy."""
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    if not raw:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", raw)
    kept: list[str] = []
    for part in parts:
        part = _META_LABEL.sub("", part).strip()
        if not part:
            continue
        if has_meta_phrase(part):
            cleaned = _META_PATTERN.sub(" ", part)
            cleaned = _META_LABEL.sub("", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;:.-–—")
            if not cleaned or has_meta_phrase(cleaned) or word_count(cleaned) < 2:
                continue
            part = cleaned
        if part and part[-1] not in ".!?":
            part += "."
        kept.append(part)
    return " ".join(kept)


def named_cta(cta: str | None = None) -> str:
    """Return one clean CTA sentence that names Naveen Daily."""
    text = re.sub(r"\s+", " ", (cta or "").strip())
    if text and "naveen daily" in text.lower() and not has_meta_phrase(text):
        # A usable CTA is a single short sentence, not a hook echo.
        if text.count(".") + text.count("!") + text.count("?") <= 1 and word_count(text) <= 16:
            if text[-1] not in ".!?":
                text += "."
            return text
    return CANONICAL_CTA


def normalize_hook(text: str, fallback: str = "") -> str:
    """One punchy sentence: strip weak intros, keep a question or bold promise."""
    hook = sanitize_spoken_text(re.sub(r"\s+", " ", str(text or "")).strip().strip("\"'"))
    low = hook.lower()
    for prefix in WEAK_HOOK_PREFIXES:
        if low.startswith(prefix):
            hook = hook[len(prefix):].lstrip(" ,:-")
            hook = sanitize_spoken_text(hook)
            if hook:
                hook = hook[0].upper() + hook[1:]
            break
    hook = hook.strip()
    if not hook:
        hook = sanitize_spoken_text(re.sub(r"\s+", " ", fallback or "").strip())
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
    cta = named_cta(SUBSCRIBE_CTAS[stable_index(f"{seed}:cta", len(SUBSCRIBE_CTAS))])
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
    return re.sub(r"\s+", " ", named_cta(cta)).strip().rstrip(".")


def loop_ending(hook: str, cta: str) -> str:
    """Spoken close: exactly one clean CTA line that names Naveen Daily."""
    # hook is unused: we no longer echo the hook or add "first second" filler.
    return named_cta(cta)


def strip_known_endings(script: str) -> str:
    text = (script or "").rstrip()
    prev = None
    while prev != text:
        prev = text
        text = _TRAILING_ENDINGS.sub("", text).rstrip()
    return text


def fit_script_ending(script: str, hook: str, cta: str, max_words: int) -> tuple[str, str]:
    """Append exactly one named CTA, staying inside the word cap."""
    body = strip_known_endings(sanitize_spoken_text(script))
    ending = named_cta(cta)
    def _join(prefix: str) -> str:
        return f"{prefix} {ending}".strip() if prefix else ending

    candidate = _join(body)
    if word_count(candidate) <= max_words:
        return candidate, ending
    words = re.findall(r"\S+", body)
    keep = max(0, max_words - word_count(ending))
    trimmed = " ".join(words[:keep]).strip()
    return _join(trimmed), ending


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
    for scene in scenes:
        if scene.get("narration"):
            scene["narration"] = sanitize_spoken_text(scene["narration"])
        if scene.get("headline"):
            scene["headline"] = sanitize_spoken_text(scene["headline"])
        if scene.get("subhead"):
            scene["subhead"] = sanitize_spoken_text(scene["subhead"])
    scenes[0]["id"] = scenes[0].get("id") or "hook"
    scenes[0]["narration"] = hook
    scenes[0]["headline"] = hook
    scenes[0]["hook_text"] = hook
    scenes[0]["visual"] = "hook"
    scenes[0]["motion"] = motions.get("hook") or "zoom_in"
    if subhead and subhead.strip() and subhead.strip().rstrip(".") not in hook:
        scenes[0]["subhead"] = sanitize_spoken_text(subhead.strip())
    scenes[-1]["id"] = "end"
    scenes[-1]["narration"] = ending
    scenes[-1]["headline"] = cta_headline(cta)
    scenes[-1]["visual"] = "endcard"
    scenes[-1]["motion"] = motions.get("end") or "zoom_in"
    for scene in scenes[1:-1]:
        scene["motion"] = motions.get("body") or scene.get("motion") or "slide_up"
    return scenes


def finalize_script(script: dict, *, tutorial: bool, seed: str, max_words: int) -> dict:
    """Apply hook, title cap, a single named CTA, voice rotation and a comment draft."""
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
