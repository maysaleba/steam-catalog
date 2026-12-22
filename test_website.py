import gzip
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from buildWebsite import ASSETS, build
from exportSteam import (CHUNK_SIZE, chunks, export, home_summary, low_cards, meta_summary,
                         new_discounts_order, popular_order)
from verifySteam import verify


def _card(title, steam_rank, **extra):
    card = {
        "appid": str(steam_rank),
        "title": title,
        "steam_rank": steam_rank,
        "sale_started": "2026-12-18T00:00:00+08:00",
        "review_percent": None,
        "review_count": 0,
        "discount": 50,
        "low_status": "not_low",
    }
    card.update(extra)
    return card


class HomeSummaryTests(unittest.TestCase):
    def test_home_summary_selects_trending_and_new(self):
        cards = [
            _card("Alpha", 1, popular_rank=2, review_percent=90, review_count=100),
            _card("Alpha", 2, popular_rank=3),  # duplicate title is skipped
            _card("Beta", 3),                    # unranked, unreviewed
            _card("Gamma", 4, review_percent=80, sale_started=None),
        ]
        summary = home_summary(cards, count=2)
        self.assertEqual(summary["count"], 2)
        self.assertEqual([c["title"] for c in summary["trending"]], ["Alpha", "Beta"])
        self.assertEqual([c["title"] for c in summary["new"]], ["Alpha"])

    def test_home_summary_orders_new_by_sale_start_then_score(self):
        cards = [
            _card("Old", 1, review_percent=99, sale_started="2026-12-10T00:00:00Z"),
            _card("New", 2, review_percent=70, sale_started="2026-12-19T00:00:00Z"),
        ]
        summary = home_summary(cards, count=2)
        self.assertEqual([c["title"] for c in summary["new"]], ["New", "Old"])


class ChunkExportTests(unittest.TestCase):
    def test_chunks_follow_sorts_and_low_subset(self):
        cards = [
            _card("Alpha", 1, discount=50, review_percent=90, review_count=100,
                  low_status="new_low", sale_started="2026-12-18T01:00:00Z", image_url="a.jpg"),
            _card("Beta", 2, discount=20, sale_started=None, image_url="b.jpg"),
            _card("Gamma", 3, popular_rank=1, discount=60, sale_started="2026-12-19T01:00:00Z",
                  image_url="g.jpg"),
        ]
        popular = popular_order(cards)
        self.assertEqual([c["title"] for c in popular], ["Gamma", "Alpha", "Beta"])
        self.assertEqual([c["title"] for c in new_discounts_order(cards)], ["Gamma", "Alpha", "Beta"])
        self.assertEqual([len(part) for part in chunks(cards, 2)], [2, 1])
        self.assertEqual([c["title"] for c in low_cards(cards)], ["Alpha"])
        meta = meta_summary(cards, popular)
        self.assertEqual(meta, {"total": 3, "chunkSize": CHUNK_SIZE, "lastRank": 3, "cover": "g.jpg"})


class WebsiteTests(unittest.TestCase):
    def test_export_and_stale_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with closing(sqlite3.connect(folder / "itad-ph.sqlite")) as db:
                db.executescript("""CREATE TABLE prices(appid,snapshot,low_php,badge,source);
                    INSERT INTO prices VALUES ('7','today',25,'matches_low','itad');""")
            with closing(sqlite3.connect(folder / "hltb.sqlite")) as db:
                db.executescript("CREATE TABLE playtimes(appid,MainStory,MainExtra,Completionist);")
            with closing(sqlite3.connect(folder / "prices-ph.sqlite")) as db:
                db.executescript("CREATE TABLE detected(appid,first_seen,last_seen); INSERT INTO detected VALUES ('7','yesterday','today');")
            urls = [ASSETS + "7/a.jpg", "https://example.org/b.jpg"]
            game = dict(appid="7", title="Game", steam_rank=3, discount=50, final_price_php=25,
                        review_count=0, store_status="matched", steam_deck_status="Verified",
                        genres=["Action"], screenshots=urls)
            data = dict(complete=True, country="PH", count=1, games=[game], started="today",
                        generated="now", scanned=3, search_total=3)
            source = folder / "sales.json"
            source.write_text(json.dumps(data))
            build(folder)
            output = folder / "steam.sqlite"
            with closing(sqlite3.connect(output)) as db:
                row = db.execute("""SELECT screenshots,low_status,MainStory,sale_started FROM game_details
                    JOIN genres USING(steam_rank) WHERE genre='Action' AND appid='7'""").fetchone()
                self.assertEqual(json.loads(row[0]), urls)
                self.assertEqual(row[1:], ("matches_low", None, "yesterday"))
            previous = output.read_bytes()
            source.write_text(json.dumps(dict(data, started="tomorrow")))
            with self.assertRaises(ValueError):
                build(folder)
            self.assertEqual(output.read_bytes(), previous)

    def test_archived_games_export_as_no_deal_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with closing(sqlite3.connect(folder / "itad-ph.sqlite")) as db:
                db.executescript("""CREATE TABLE prices(appid,snapshot,low_php,badge,source);
                    INSERT INTO prices VALUES ('7','today',25,'matches_low','itad');""")
            with closing(sqlite3.connect(folder / "hltb.sqlite")) as db:
                db.executescript("CREATE TABLE playtimes(appid,MainStory,MainExtra,Completionist);")
            with closing(sqlite3.connect(folder / "prices-ph.sqlite")) as db:
                db.executescript("CREATE TABLE detected(appid,first_seen,last_seen); INSERT INTO detected VALUES ('7','yesterday','today');")
            with closing(sqlite3.connect(folder / "games.sqlite")) as db:
                db.executescript("""CREATE TABLE games(appid TEXT PRIMARY KEY, first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL, title TEXT NOT NULL, url TEXT, image_url TEXT,
                    landscape_url TEXT, short_description TEXT, publisher TEXT, release_date TEXT,
                    steam_deck_status TEXT, tag_ids TEXT, genres TEXT, screenshots TEXT,
                    review_count INTEGER, review_percent INTEGER);
                    INSERT INTO games VALUES ('99','2026-01-01','2026-01-02','Old Game',
                      'https://store.steampowered.com/app/99/','https://img/99.jpg',NULL,
                      'Old description','Pub','1 Jan, 2020','Playable','[]','["Action"]',
                      '["https://img/99-shot.jpg"]',0,0);""")
            game = dict(appid="7", title="Game", steam_rank=3, discount=50, final_price_php=25,
                        review_count=0, store_status="matched", steam_deck_status="Verified",
                        genres=["Action"], screenshots=[])
            data = dict(complete=True, country="PH", count=1, games=[game], started="today",
                        generated="now", scanned=3, search_total=3)
            (folder / "sales.json").write_text(json.dumps(data))
            build(folder)
            data_dir = folder / "data"
            export(folder / "steam.sqlite", data_dir)
            verify(data_dir)
            catalog = json.loads(gzip.decompress((data_dir / "catalog.json.gz").read_bytes()))
            self.assertEqual([c["appid"] for c in catalog], ["7"])
            bucket = json.loads(gzip.decompress((data_dir / "99.json.gz").read_bytes()))
            archived = next(item for item in bucket if item["appid"] == "99")
            self.assertIs(archived["onSale"], False)
            self.assertIsNone(archived["final_price_php"])
            self.assertEqual(archived["short_description"], "Old description")
            self.assertEqual(archived["screenshots"], ["https://img/99-shot.jpg"])
