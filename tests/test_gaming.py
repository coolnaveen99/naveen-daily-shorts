import unittest
from datetime import datetime, timezone

from pipeline.pick_story import (
    GTA6_WEEKLY_CAP,
    game_family,
    gta6_count,
    is_gta6_text,
    rank_feed_items,
)


def _row(day, headline):
    return {"date": day, "headline": headline, "source_url": "", "kind": "short"}


def _item(title, minutes=0, summary=""):
    # published: later is newer. Use a fixed base so tests are stable.
    ts = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc).timestamp() - minutes * 60
    return {
        "title": title,
        "summary": summary,
        "link": f"https://example.com/{minutes}",
        "published": datetime.fromtimestamp(ts, tz=timezone.utc),
    }


class Gta6WeeklyCapTest(unittest.TestCase):
    def test_detects_gta6_spellings(self):
        self.assertTrue(is_gta6_text("GTA 6 Criminal Profile System Divides Fans"))
        self.assertTrue(is_gta6_text("Grand Theft Auto VI trailer date"))
        self.assertTrue(is_gta6_text("gta-6 map leak"))
        self.assertTrue(is_gta6_text("GTAVI winter update"))
        self.assertFalse(is_gta6_text("GTA 5 Online money guide"))
        self.assertFalse(is_gta6_text("GTA Vice City remaster rumor"))
        self.assertFalse(is_gta6_text("Fortnite Chapter 6"))

    def test_weekly_cap_is_one(self):
        self.assertEqual(GTA6_WEEKLY_CAP, 1)
        now = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)  # 15:30 IST
        rows = [_row("2026-11-23", "GTA 6 Criminal Profile System Divides Fans")]
        self.assertEqual(gta6_count(rows, now=now), 1)
        # Older than 7 IST days does not count.
        old = [_row("2026-11-16", "GTA 6 map size confirmed")]
        self.assertEqual(gta6_count(old, now=now), 0)
        # GTA 5 does not count toward the GTA 6 cap.
        five = [_row("2026-11-24", "GTA 5 Online winter event")]
        self.assertEqual(gta6_count(five, now=now), 0)

    def test_gta6_dropped_when_cap_reached_in_any_theme(self):
        now = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)
        rows = [_row("2026-11-23", "Grand Theft Auto VI new wanted system")]
        items = [
            _item("GTA 6 leak shows new cars", minutes=1),
            _item("Steam Deck OLED sale starts today", minutes=5),
        ]
        kept = rank_feed_items("TECH", items, rows, now=now)
        titles = [i["title"] for i in kept]
        self.assertEqual(titles, ["Steam Deck OLED sale starts today"])


class GamingDiversityTest(unittest.TestCase):
    def test_family_aliases(self):
        self.assertEqual(game_family("GTA 6 Criminal Profile System"), "gta")
        self.assertEqual(game_family("GTA 5 Online money changes"), "gta")
        self.assertEqual(game_family("Fortnite remix season trailer"), "fortnite")
        self.assertEqual(game_family("Call of Duty Warzone ranked"), "call-of-duty")
        self.assertEqual(game_family("Elden Ring Nightreign date"), "elden-ring")
        self.assertEqual(game_family("Xbox Game Pass additions in May"), "xbox")

    def test_prefers_less_covered_game_over_newer_repeat(self):
        now = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)
        rows = [
            _row("2026-11-23", "Fortnite remix season is live"),
            _row("2026-11-24", "Fortnite shop update"),
        ]
        # Fortnite item is newer, but Elden Ring has zero recent posts.
        items = [
            _item("Fortnite adds a new mythic weapon", minutes=1),
            _item("Elden Ring patch notes are out", minutes=20),
        ]
        kept = rank_feed_items("GAMING", items, rows, now=now)
        self.assertEqual(kept[0]["title"], "Elden Ring patch notes are out")
        # Other themes keep recency order (no diversity rerank).
        tech = rank_feed_items("TECH", items, rows, now=now)
        self.assertEqual(tech[0]["title"], "Fortnite adds a new mythic weapon")


if __name__ == "__main__":
    unittest.main()
