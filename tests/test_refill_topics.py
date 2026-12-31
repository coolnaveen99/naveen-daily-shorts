import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from pipeline import refill_topics as rt
from pipeline.common import ROOT, now_utc
from pipeline.docfetch import DocFetchError


def long(id="long-inkscape-vector", title="How to Draw Vector Icons in Inkscape", url="https://inkscape.org/doc/vector"):
    return {
        "id": id, "title": title, "category": "media", "playlist": "AI Builds & Tools",
        "brand": "Inkscape", "keywords": ["inkscape", "vector"],
        "sources": [url], "hashtags": ["#Inkscape"], "used": False,
    }


def short(id="blender-cube", title="Create a Rotating Cube in Blender", url="https://docs.blender.org/cube"):
    return {
        "id": id, "title": title, "category": "media", "playlist": "AI Builds & Tools",
        "series": "PC Tips in 60s", "brand": "Blender", "logo_file": "",
        "sources": [url], "hashtags": ["#Blender"], "used": False,
    }


class RefillTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "repo"
        (self.root / "data").mkdir(parents=True)
        shutil.copy(ROOT / "data" / "playlists.json", self.root / "data" / "playlists.json")
        rt.save(self.root, "long", {"topics": []})
        rt.save(self.root, "short", {"_note": "keep", "topics": []})
        (self.root / "data" / "posted.csv").write_text("date,headline,source_url,kind\n", encoding="utf-8")
        env = patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""})
        env.start()
        self.addCleanup(env.stop)

    def run_refill(self, proposals, fetch=None, dry_run=False):
        calls = []

        def write(prompt):
            calls.append(prompt)
            kind = "long" if "10-minute 16:9 tutorial" in prompt else "short"
            return {"topics": proposals.get(kind, [])}

        fetch = fetch or (lambda url, **kw: "Official documentation explaining each step in detail. " * 80)
        with contextlib.redirect_stdout(io.StringIO()):
            code = rt.refill(self.root, write=write, fetch=fetch, dry_run=dry_run)
        return code, calls

    def fill(self, kind, count):
        items = []
        for i in range(count):
            # Distinct titles and URLs.
            t = long(f"long-item-{i}", f"Existing subject alpha{i}", f"https://example.org/l/{i}") if kind == "long" else \
                short(f"item-{i}", f"Stored lesson beta{i}", f"https://example.org/s/{i}")
            items.append(t)
        rt.save(self.root, kind, {"topics": items})
        return items

    def test_counts_exclude_used_skipped_and_cooldown(self):
        a = long("long-a", "Alpha astronomy", "https://example.org/a")
        b = {**long("long-b", "Beta biology", "https://example.org/b"), "used": True}
        c = {**long("long-c", "Gamma geology", "https://example.org/c"), "skipped": True}
        d = {**long("long-d", "Delta design", "https://example.org/d"),
             "retry_after": (now_utc() + timedelta(hours=2)).isoformat()}
        e = {**long("long-e", "Epsilon electronics", "https://example.org/e"),
             "retry_after": (now_utc() - timedelta(hours=2)).isoformat()}
        self.assertEqual([t["id"] for t in rt.available("long", {"topics": [a, b, c, d, e]}, [])],
                         ["long-a", "long-e"])
        s1, s2 = short(), {**short("other", "Another completely different lesson", "https://example.org/o"), "used": True}
        self.assertEqual(rt.available("short", {"topics": [s1, s2]}, []), [s1])

    def test_enough_topics_does_not_call_gemini(self):
        self.fill("long", 25)
        self.fill("short", 30)
        before = [(self.root / rt.QUEUES[k]["file"]).read_bytes() for k in rt.QUEUES]
        code, calls = self.run_refill({})
        self.assertEqual(code, 0)
        self.assertEqual(calls, [])
        self.assertEqual(before, [(self.root / rt.QUEUES[k]["file"]).read_bytes() for k in rt.QUEUES])

    def test_adds_only_valid_unique_verified_topics(self):
        used = {**long("long-old", "Manage Audio Tracks inside Audacity", "https://audacity.org/audio"), "used": True}
        rt.save(self.root, "long", {"topics": [used]})
        (self.root / "data" / "posted.csv").write_text(
            "date,headline,source_url,kind\n"
            '2026-12-01,Organize photographs using digiKam,https://digikam.org/organize,short\n',
            encoding="utf-8")
        good = long()
        dup_existing = long("long-audacity-again", used["title"], "https://audacity.org/other")
        dup_posted = long("long-photos", "Organize photographs using digiKam", "https://digikam.org/new")
        forbidden = long("long-zeta", "Back up virtual machines with Proxmox", "https://proxmox.com/forbidden")
        empty = long("long-empty", "Write sheet music with MuseScore", "https://musescore.org/empty")
        invalid = {**long("long-invalid", "Edit subtitles with Subtitle Edit", "https://subtitles.org/edit"), "extra": 1}
        fetched = []

        def fetch(url, **kw):
            fetched.append(url)
            if url.endswith("/forbidden"):
                raise DocFetchError("HTTP Error 403: Forbidden")
            if url.endswith("/empty"):
                return "tiny"
            return "Official documentation explaining each step in detail. " * 80

        code, calls = self.run_refill(
            {"long": [good, dup_existing, dup_posted, forbidden, empty, invalid, dict(good)], "short": [short()]},
            fetch=fetch)
        self.assertEqual(code, 0)
        self.assertEqual(rt.load(self.root, "long")["topics"], [used, good])
        saved_short = rt.load(self.root, "short")
        self.assertEqual(saved_short["_note"], "keep")
        self.assertEqual(saved_short["topics"], [short()])
        self.assertIn(forbidden["sources"][0], fetched)
        self.assertIn("Organize photographs using digiKam", calls[0])

    def test_dry_run_and_total_failure_leave_data_unchanged(self):
        before = (self.root / "data" / "long_topics.json").read_bytes()
        code, _ = self.run_refill({"long": [long()], "short": [short()]}, dry_run=True)
        self.assertEqual(code, 0)
        self.assertEqual((self.root / "data" / "long_topics.json").read_bytes(), before)

        def fail(url, **kw):
            raise DocFetchError("HTTP Error 403")
        code, _ = self.run_refill({"long": [long()], "short": [short()]}, fetch=fail)
        self.assertEqual(code, 1)
        self.assertEqual((self.root / "data" / "long_topics.json").read_bytes(), before)

    def test_stops_at_target(self):
        self.fill("long", 24)
        self.fill("short", 30)
        names = [
            ("Inkscape", "Draw vector icons"), ("Blender", "Model furniture"),
            ("GIMP", "Retouch portraits"), ("Kdenlive", "Trim wedding recordings"),
            ("Audacity", "Remove microphone noise"), ("LibreOffice", "Format invoices"),
            ("PostgreSQL", "Create database indexes"), ("Redis", "Cache session records"),
            ("Terraform", "Provision cloud networks"), ("Ansible", "Automate server setup"),
            ("Firefox", "Manage browser extensions"), ("Thunderbird", "Sort email messages"),
        ]
        items = []
        for i, (brand, action) in enumerate(names):
            t = long(f"long-new-{i}", f"{action} with {brand}", f"https://example.net/{brand}")
            t["brand"] = brand
            t["keywords"] = [brand.lower()]
            items.append(t)
        code, _ = self.run_refill({"long": items})
        self.assertEqual(code, 0)
        self.assertEqual(len(rt.load(self.root, "long")["topics"]), 35)

    def test_schema_rejects_bad_values(self):
        bad = [
            {**long(), "used": True},
            {**long(), "sources": ["http://example.org/a"]},
            {**long(), "sources": ["https://127.0.0.1/a"]},
            {**long(), "sources": []},
            {**long(), "playlist": "Unknown"},
            {**long(), "hashtags": ["not a hashtag"]},
            {**long(), "keywords": "text"},
        ]
        self.assertTrue(rt.valid_topic("long", long(), self.root))
        for t in bad:
            self.assertFalse(rt.valid_topic("long", t, self.root), t)


class RefillGitTest(unittest.TestCase):
    def test_rebase_preserves_publish_changes_and_new_topics(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            remote, a, b = base / "remote.git", base / "a", base / "b"

            def git(cwd, *args, check=True):
                return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, check=check)

            git(base, "init", "-q", "--bare", "-b", "main", str(remote))
            git(base, "clone", "-q", str(remote), str(a))

            def identify(p):
                git(p, "config", "user.name", "coolnaveen99")
                git(p, "config", "user.email", "coolnaveen99@outlook.com")

            identify(a)
            (a / "data").mkdir()
            original = long("long-first")
            rt.save(a, "long", {"topics": [original]})
            (a / "data" / "posted.csv").write_text("date,headline\n", encoding="utf-8")
            git(a, "add", ".")
            git(a, "commit", "-qm", "initial")
            git(a, "push", "-q", "origin", "main")
            git(base, "clone", "-q", str(remote), str(b))
            identify(b)

            published = {**original, "used": True, "used_date": "2027-01-01"}
            rt.save(a, "long", {"topics": [published]})
            (a / "data" / "posted.csv").write_text("date,headline\n2027-01-01,Video\n", encoding="utf-8")
            git(a, "add", ".")
            git(a, "commit", "-qm", "publish")
            git(a, "push", "-q", "origin", "main")

            added = long("long-second", "Another tutorial about Blender", "https://blender.org/a")
            rt.save(b, "long", {"topics": [original, added]})
            git(b, "add", ".")
            git(b, "commit", "-qm", "refill")

            with patch.dict(os.environ, {"GITHUB_REF_NAME": "main"}), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(rt.continue_or_pull(b), 0)
            git(b, "push", "-q", "origin", "main")
            self.assertEqual(rt.load(b, "long")["topics"], [published, added])
            self.assertIn("2027-01-01,Video", (b / "data" / "posted.csv").read_text())

            # The reverse case: a publish commit rebases over a refill commit.
            git(a, "pull", "-q", "--rebase", "origin", "main")
            third = long("long-third", "Third tutorial about Inkscape drawing", "https://inkscape.org/c")
            rt.save(b, "long", {"topics": [published, added, third]})
            git(b, "add", ".")
            git(b, "commit", "-qm", "refill again")
            git(b, "push", "-q", "origin", "main")
            second_published = {**added, "used": True, "used_date": "2027-01-01"}
            rt.save(a, "long", {"topics": [published, second_published]})
            (a / "data" / "posted.csv").write_text(
                "date,headline\n2027-01-01,Video\n2027-01-01,Second\n", encoding="utf-8")
            git(a, "add", ".")
            git(a, "commit", "-qm", "publish again")
            with patch.dict(os.environ, {"GITHUB_REF_NAME": "main"}):
                self.assertEqual(rt.continue_or_pull(a), 0)
            self.assertEqual(rt.load(a, "long")["topics"], [published, second_published, third])
            self.assertIn("Second", (a / "data" / "posted.csv").read_text())
