#!/usr/bin/env python3
"""Tests for the tutorial/news mix, the tutorial picker and description limits."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import tutorials as tut  # noqa: E402
from pipeline.common import (  # noqa: E402
    MAX_DESCRIPTION,
    build_hashtags,
    clamp_description,
    fit_tags,
    next_mode,
    next_theme,
    tags_length,
)
from pipeline.docfetch import DocFetchError, html_to_text  # noqa: E402
from pipeline.pick_story import build_news_description  # noqa: E402

DAY = "2026-11-19"
DOC = "Install with: curl -fsSL https://ollama.com/install.sh | sh\nThen run `ollama run gemma3` to chat. Press Windows logo key\n+ V to open clipboard."


def row(topic: str, day: str = DAY, url: str = "") -> dict:
    return {"date": day, "topic": topic, "headline": topic, "source_url": url or f"https://x/{topic}"}


def topic(tid: str, cat: str, used: bool = False, used_date: str | None = None) -> dict:
    return {"id": tid, "title": f"Title {tid}", "category": cat, "playlist": "AI Builds & Tools",
            "series": "AI in 60s", "sources": [f"https://docs.example.com/{tid}"], "brand": "Ollama",
            "hashtags": ["#Ollama"], "used": used, "used_date": used_date}


class MixTests(unittest.TestCase):
    def simulate_day(self, slots: int = 10) -> list[str]:
        rows: list[dict] = []
        modes = []
        for i in range(slots):
            mode = next_mode(rows, DAY)
            modes.append(mode[0])
            rows.append(row("TUTORIAL" if mode == "TUTORIAL" else "TECH"))
        return modes

    def test_pattern_is_t_t_n(self):
        self.assertEqual("".join(self.simulate_day(10)), "TTNTTNTTNT")

    def test_about_70_percent_tutorials(self):
        modes = self.simulate_day(10)
        self.assertEqual(modes.count("T"), 7)
        self.assertEqual(modes.count("N"), 3)

    def test_new_day_starts_with_tutorial(self):
        rows = [row("TUTORIAL", "2026-11-18"), row("TUTORIAL", "2026-11-18")]
        self.assertEqual(next_mode(rows, DAY), "TUTORIAL")

    def test_empty_backlog_falls_back_to_news(self):
        self.assertEqual(next_mode([], DAY, tutorials_left=0), "NEWS")

    def test_news_theme_ignores_tutorial_rows(self):
        rows = [row("TECH"), row("TUTORIAL"), row("TUTORIAL")]
        self.assertNotEqual(next_theme(rows, DAY), "TECH")
        self.assertNotEqual(next_theme(rows, DAY), "TUTORIAL")


class PickerTests(unittest.TestCase):
    def test_skips_used_and_posted(self):
        data = {"topics": [topic("a", "local-ai", used=True), topic("b", "pc"), topic("c", "dev")]}
        rows = [row("TUTORIAL", url="https://docs.example.com/b")]
        self.assertEqual(tut.pick_tutorial_topic(data, rows)["id"], "c")

    def test_avoids_same_category_twice(self):
        data = {"topics": [topic("a", "local-ai", True, "2026-11-19"), topic("b", "local-ai"), topic("c", "pc")]}
        self.assertEqual(tut.pick_tutorial_topic(data, [])["id"], "c")

    def test_prefers_open_llm_when_gaming_paused(self):
        data = {"topics": [topic("a", "pc"), topic("b", "local-ai"), topic("c", "dev")]}
        self.assertEqual(tut.pick_tutorial_topic(data, [])["id"], "b")

    def test_empty_backlog_raises(self):
        with self.assertRaises(tut.SkipTutorial):
            tut.pick_tutorial_topic({"topics": [topic("a", "pc", used=True)]}, [])

    def test_mark_used_and_low_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.json"
            path.write_text(json.dumps({"topics": [topic("a", "pc"), topic("b", "dev")]}))
            err = io.StringIO()
            with redirect_stderr(err):
                left = tut.mark_used("a", "https://youtube.com/shorts/x", path=path, day=DAY)
            self.assertEqual(left, 1)
            saved = json.loads(path.read_text())["topics"][0]
            self.assertTrue(saved["used"])
            self.assertEqual(saved["used_date"], DAY)
            self.assertIn("backlog low", err.getvalue())

    def test_series_number_counts_used(self):
        data = {"topics": [topic("a", "pc", True, DAY), topic("b", "pc")]}
        self.assertEqual(tut.series_number(data, "AI in 60s"), 2)

    def test_fetch_failure_skips_topic(self):
        def bad_fetch(url, max_chars=0, anchor=None):
            raise DocFetchError("down")
        with self.assertRaises(DocFetchError):
            tut.fetch_sources(topic("a", "pc"), fetch=bad_fetch)

    def test_pick_tutorial_moves_past_unreachable_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.json"
            path.write_text(json.dumps({"topics": [topic("a", "pc"), topic("b", "dev")]}))

            def fetch(url, max_chars=0, anchor=None):
                if url.endswith("/a"):
                    raise DocFetchError("404")
                return DOC

            def write(prompt):
                self.assertIn("ollama run gemma3", prompt)
                return {"hook": "Run AI on your own laptop, free and offline.", "intro": "x",
                        "steps": [
                            {"label": "Install", "say": "Install Ollama with the official one line script from the docs page.", "command": "curl -fsSL https://ollama.com/install.sh | sh"},
                            {"label": "Run a model", "say": "Now run the Gemma 3 model and start chatting right away in your terminal.", "command": "ollama run gemma3"},
                            {"label": "Clipboard", "say": "Bonus tip, open clipboard history any time with this simple keyboard shortcut on Windows.", "command": "Windows logo key + V"},
                        ], "hashtags": ["#Gemma"], "tags": ["ollama"]}
            with patch.object(tut, "read_posted", return_value=[]), \
                 patch.object(tut, "resolve_logo", return_value=None), \
                 patch.object(tut, "how_to_playlist", return_value=None), \
                 patch.object(tut, "attach_backgrounds", side_effect=lambda s, **k: s):
                script = tut.pick_tutorial(path=path, fetch=fetch, write_fn=write)
            self.assertEqual(script["tutorial_id"], "b")
            self.assertEqual(script["topic"], "TUTORIAL")
            self.assertEqual(script["scenes"][1]["visual"], "terminal")
            hook = "Run AI on your own laptop, free and offline."
            self.assertEqual(script["scenes"][0]["hook_text"], hook)
            self.assertEqual(script["scenes"][0]["headline"], hook)
            self.assertLessEqual(len(script["title"]), 60)
            self.assertNotIn("#Shorts", script["title"])
            self.assertIn("#Shorts", script["description"])
            self.assertIn("Follow", script["scenes"][-1]["headline"])
            self.assertIn("1. Install", script["description"])
            self.assertIn("Command: ollama run gemma3", script["description"])
            self.assertIn("https://docs.example.com/b", script["description"])
            self.assertEqual(script["playlist"], "AI Builds & Tools")
            self.assertEqual(script["logo_credit"], "")


class GroundingTests(unittest.TestCase):
    def raw(self, cmd2: str, cmd3: str = "") -> dict:
        return {"hook": "Run AI on your own laptop, free and offline today.", "steps": [
            {"label": "Install", "say": "Install Ollama with the official script from the docs page right now.", "command": "$ curl -fsSL https://ollama.com/install.sh | sh"},
            {"label": "Run", "say": "Run the Gemma model and start chatting with it right inside your terminal.", "command": cmd2},
            {"label": "Chat", "say": "Ask it anything you like, and it all stays on your own computer offline.", "command": cmd3},
        ]}

    def test_command_must_be_in_source(self):
        self.assertTrue(tut.command_in_source("ollama  run gemma3", DOC))
        self.assertTrue(tut.command_in_source("Windows logo key + V", DOC))
        self.assertFalse(tut.command_in_source("ollama run llama9", DOC))

    def test_invented_command_is_dropped(self):
        script = tut.validate_tutorial(self.raw("ollama run llama9"), topic("a", "pc"), DOC, {"topics": []})
        self.assertEqual(script["steps"][1]["command"], "")
        self.assertNotIn("llama9", json.dumps(script["scenes"]))
        self.assertNotIn("llama9", script["description"])

    def test_two_invented_commands_reject(self):
        with self.assertRaises(ValueError):
            tut.validate_tutorial(self.raw("fake one", "fake two"), topic("a", "pc"), DOC, {"topics": []})

    def test_gemini_skip(self):
        with self.assertRaises(tut.SkipTutorial):
            tut.validate_tutorial({"skip": True}, topic("a", "pc"), DOC, {"topics": []})


class DescriptionTests(unittest.TestCase):
    def test_hashtags_shorts_first_max_15(self):
        tags = build_hashtags(["#Tech", "#TechTips"], [f"#t{i}" for i in range(30)])
        self.assertEqual(tags[0], "#Shorts")
        self.assertLessEqual(len(tags), 15)

    def test_tags_under_500(self):
        tags = fit_tags([f"long tag number {i}" for i in range(100)])
        self.assertLessEqual(tags_length(tags), 500)

    def test_description_clamped_keeps_hashtags(self):
        text = "x" * 6000 + "\n#Shorts #Tech"
        out = clamp_description(text)
        self.assertLessEqual(len(out), MAX_DESCRIPTION)
        self.assertTrue(out.endswith("#Shorts #Tech"))

    def test_angle_brackets_removed(self):
        self.assertNotIn("<", clamp_description("Settings > System <b>"))

    def test_news_description_has_key_points_and_source(self):
        scenes = [{"visual": "hook", "narration": "Hook."},
                  {"visual": "typography", "narration": "Point one."},
                  {"visual": "statement", "narration": "Point two."},
                  {"visual": "endcard", "narration": "Follow."}]
        out = build_news_description("Summary line.", scenes, "https://example.com/a", ["#Shorts", "#Tech"])
        self.assertIn("Key points:\n1. Point one.\n2. Point two.", out)
        self.assertIn("Official source: https://example.com/a", out)
        self.assertTrue(out.endswith("#Shorts #Tech"))


class DocFetchTests(unittest.TestCase):
    def test_html_keeps_code_and_joins_key_combo(self):
        html = "<html><nav>menu</nav><p>Press Windows logo key</p><p>+ V</p><pre><code>ollama run gemma3</code></pre></html>"
        text = html_to_text(html)
        self.assertNotIn("menu", text)
        self.assertIn("Windows logo key + V", text)
        self.assertIn("ollama run gemma3", text)


class BacklogFileTests(unittest.TestCase):
    def test_seed_backlog_is_valid(self):
        data = json.loads((ROOT / "data" / "tutorials.json").read_text())
        ids = [t["id"] for t in data["topics"]]
        self.assertGreaterEqual(len(ids), 30)
        self.assertEqual(len(ids), len(set(ids)))
        for t in data["topics"]:
            self.assertTrue(t["sources"] and all(u.startswith("https://") for u in t["sources"]), t["id"])
            self.assertTrue(t["logo_file"] == "" or (ROOT / t["logo_file"]).exists(), t["id"])
            self.assertIn(t["playlist"], json.loads((ROOT / "data" / "playlists.json").read_text())["news"])


if __name__ == "__main__":
    unittest.main()
