import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from gameArchive import archive, remember
from scrapeSteamCatalog import export


class GameArchiveTests(unittest.TestCase):
    def test_leave_and_return(self):
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as work:
            folder = Path(tmp)
            work.execute("CREATE TABLE games(record TEXT)")

            def collect(day, games, complete=True):
                work.execute("DELETE FROM games")
                work.executemany("INSERT INTO games VALUES (?)", [(json.dumps(g),) for g in games])
                export(work, folder, day, len(games), len(games), complete)
                return json.loads((folder / "sales.json").read_text())["games"]

            first = dict(appid="1", title="One", publisher="Original", genres=["RPG"],
                         image_url="custom.jpg", screenshots=["a.jpg"], steam_deck_status="Verified",
                         store_status="matched", final_price_php=50, expiration_date="2026-01-02")
            second = dict(appid="2", title="Two", final_price_php=30, store_status="missing")
            collect("2026-01-01", [first, second])
            collect("2026-01-03", [second], complete=False)
            with closing(sqlite3.connect(folder / "games.sqlite")) as db:
                self.assertEqual(db.execute("SELECT sum(in_latest_sale) FROM inventory").fetchone()[0], 2)
                self.assertEqual(collect("2026-01-03", [second]), [dict(second, sale_started="2026-01-01")])
                self.assertEqual(db.execute("SELECT title,in_latest_sale FROM inventory WHERE appid='1'").fetchone(), ("One", 0))
                returning = dict(appid="1", title="Renamed", store_status="missing", final_price_php=40,
                                 image_url="default.jpg", screenshots=[], steam_deck_status="Unknown")
                game, = collect("2026-01-05", [returning])
                self.assertEqual(game["final_price_php"], 40)
                self.assertNotIn("expiration_date", game)
                for field in ("image_url", "publisher", "screenshots", "genres", "steam_deck_status"):
                    self.assertEqual(game[field], first[field])
                self.assertEqual(db.execute("SELECT title,first_seen,last_seen,in_latest_sale FROM inventory WHERE appid='1'").fetchone(),
                                 ("Renamed", "2026-01-01", "2026-01-05", 1))
                self.assertEqual(db.execute("SELECT count(*) FROM games").fetchone()[0], 2)

    def test_rollback_and_older_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with archive(folder, "2026-01-02") as db:
                remember(db, dict(appid="1", title="One"), "2026-01-02")
            with self.assertRaises(RuntimeError), archive(folder, "2026-01-03") as db:
                remember(db, dict(appid="2", title="Two"), "2026-01-03")
                raise RuntimeError("Interrupted")
            with self.assertRaises(ValueError), archive(folder, "2026-01-01"):
                pass
            with archive(folder, "2026-01-03") as db:
                self.assertEqual(db.execute("SELECT count(*) FROM games").fetchone()[0], 1)
