import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from buildWebsite import ASSETS, build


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
