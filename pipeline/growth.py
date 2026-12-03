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


_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?")


def _norm_words(text: str) -> list[str]:
    return [m.group().lower().replace("’", "'") for m in _WORD_RE.finditer(text or "")]


def _strip_first_words(text: str, n: int) -> str:
    if n <= 0:
        return text
    matches = list(_WORD_RE.finditer(text))
    if n >= len(matches):
        return ""
    out = text[matches[n].start():].lstrip(" ,;:.-–—")
    if out and out[0].islower():
        out = out[0].upper() + out[1:]
    return out


def _strip_last_words(text: str, n: int) -> str:
    if n <= 0:
        return text
    matches = list(_WORD_RE.finditer(text))
    if n >= len(matches):
        return ""
    out = text[: matches[-n].start()].rstrip(" ,;:.-–—")
    return out


def _collapse_immediate_phrase_repeats(text: str, min_words: int = 2) -> str:
    """Drop an immediately repeated phrase ('Here is how, here is how …')."""
    matches = list(_WORD_RE.finditer(text))
    words = [m.group().lower().replace("’", "'") for m in matches]
    if len(words) < min_words * 2:
        return text
    drop = [False] * len(words)
    i = 0
    while i < len(words):
        best = 0
        max_k = (len(words) - i) // 2
        for k in range(max_k, min_words - 1, -1):
            phrase = words[i : i + k]
            if phrase == words[i + k : i + 2 * k] and len(set(phrase)) >= 2:
                best = k
                break
        if best:
            for j in range(i, i + best):
                drop[j] = True
            i += best
            continue
        i += 1
    if not any(drop):
        return text
    # Delete the first copy, including punctuation up to the second copy.
    pieces: list[str] = []
    last = 0
    j = 0
    while j < len(matches):
        if drop[j]:
            run = j
            while run < len(matches) and drop[run]:
                run += 1
            # Keep text before this dropped run, including any sentence end mark.
            chunk = text[last : matches[j].start()].rstrip(" ,;:-–—")
            pieces.append(chunk)
            last = matches[run].start() if run < len(matches) else len(text)
            j = run
            continue
        j += 1
    pieces.append(text[last:])
    out = " ".join(part.strip() for part in pieces if part.strip())
    out = re.sub(r"\s+", " ", out).strip()
    out = re.sub(r"\s+([.!?])", r"\1", out)
    if drop[0] and out and out[0].islower():
        out = out[0].upper() + out[1:]
    return out


def trim_adjacent_overlap(
    left: str,
    right: str,
    min_words: int = 2,
    *,
    keep_left: bool = False,
) -> tuple[str, str]:
    """If the end of left repeats at the start of right, keep one copy.

    When keep_left is True (cross-scene), never empty the left side: strip the
    repeated prefix from the right instead so a hook or chapter is not blanked.
    """
    left = (left or "").strip()
    right = (right or "").strip()
    if not left or not right:
        return left, right
    aw, bw = _norm_words(left), _norm_words(right)
    if len(aw) < min_words or len(bw) < min_words:
        return left, right
    if aw == bw:
        # Short echoes ("Here is how." / "Here is how.") collapse; two long
        # identical chapter narrations are left intact so structure stays.
        if keep_left and len(aw) > 12:
            return left, right
        return left, ""
    if len(aw) <= len(bw) and bw[: len(aw)] == aw:
        if keep_left:
            return left, _strip_first_words(right, len(aw))
        return "", right
    if len(bw) <= len(aw) and aw[: len(bw)] == bw:
        return left, ""
    max_k = min(len(aw), len(bw))
    overlap = 0
    for k in range(max_k, min_words - 1, -1):
        if aw[-k:] == bw[:k]:
            overlap = k
            break
    if not overlap:
        return left, right
    if overlap == len(aw):
        if keep_left:
            return left, _strip_first_words(right, overlap)
        return "", right
    return _strip_last_words(left, overlap).rstrip(" ,;:"), right


def collapse_adjacent_repeats(text: str, *, min_words: int = 2) -> str:
    """Collapse adjacent duplicate sentences or phrases, ignoring case and punctuation."""
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    if not raw:
        return ""
    raw = _collapse_immediate_phrase_repeats(raw, min_words)
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", raw) if p.strip()]
    if not parts:
        return raw
    out = [parts[0]]
    for part in parts[1:]:
        prev, nxt = trim_adjacent_overlap(out[-1], part, min_words)
        out[-1] = prev
        if nxt:
            out.append(nxt)
    return re.sub(r"\s+", " ", " ".join(p for p in out if p)).strip()


def collapse_scene_narrations(scenes: list[dict], key: str = "narration") -> list[dict]:
    """Apply collapse_adjacent_repeats within and across scene narrations."""
    texts = [collapse_adjacent_repeats(str(s.get(key) or "")) for s in scenes]
    for i in range(len(texts) - 1):
        if not texts[i] or not texts[i + 1]:
            continue
        left, right = trim_adjacent_overlap(texts[i], texts[i + 1], keep_left=True)
        texts[i], texts[i + 1] = left, right
    for scene, spoken in zip(scenes, texts):
        if scene.get(key) is not None or spoken:
            scene[key] = spoken
    return scenes


def dedupe_spoken_script(script: dict) -> dict:
    """Last-line guard: collapse duplicate spoken phrases in script + scenes."""
    scenes = script.get("scenes")
    if isinstance(scenes, list) and scenes:
        collapse_scene_narrations(scenes)
        joined = " ".join((s.get("narration") or "").strip() for s in scenes).strip()
        if joined:
            script["script"] = collapse_adjacent_repeats(joined)
        elif script.get("script"):
            script["script"] = collapse_adjacent_repeats(script["script"])
    elif script.get("script"):
        script["script"] = collapse_adjacent_repeats(script["script"])
    return script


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
    # The first two seconds only fit one short sentence. A long hook is cut off.
    words = hook.split()
    if len(words) > 14:
        first = re.split(r"(?<=[.!?])\s+", hook)[0]
        hook = first if len(first.split()) <= 14 else " ".join(words[:12]).rstrip(" ,;:")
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
    return dedupe_spoken_script(script)


# Re-export for upload comments (documented channel id).
CHANNEL_ID = CHANNEL_ID
