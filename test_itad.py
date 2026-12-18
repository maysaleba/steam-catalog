import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from itad import connect, enrich, import_cache, publish


class CacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = connect(self.root)
        self.addCleanup(self.db.close)
        self.uid = "018d937f-6ed9-71ca-8010-4baa9771ef55"
        self.game = dict(appid="1", final_price_php=10, observed_low_php=10,
                         observed_low_badge="new_low", store_status="matched")

    @patch("itad.request")
    def test_import_and_resume(self, call):
        path = self.root / "ids.json"
        path.write_text(json.dumps({"1": dict(found=True, itad_id=self.uid),
                                    "2": dict(found=False), "3": dict(found=True, itad_id="bad")}))
        self.assertEqual(import_cache(self.db, path), 1)
        self.assertEqual(import_cache(self.db, path), 0)
        call.return_value = [dict(id=self.uid, lows=[
            dict(shop=dict(id=61), price=dict(currency="USD", amountInt=1)),
            dict(shop=dict(id=61), price=dict(currency="PHP", amountInt=900))])]
        for _ in range(2):
            enrich(self.db, [self.game], None, "test")
        call.assert_called_once_with(self.db, None, "test", ids=[self.uid])
        data = dict(games=[self.game], started="today")
        for enabled, expected in [(True, (9, None, "itad")), (False, (10, "new_low", "local"))]:
            publish(self.db, data, enabled)
            self.assertEqual(self.db.execute("SELECT low_php,badge,source FROM prices").fetchone(), expected)

    @patch("itad.request", return_value={"found": False})
    def test_negative_cache(self, call):
        for _ in range(2):
            enrich(self.db, [self.game], None, "test")
        self.assertEqual(call.call_count, 1)

    @patch("itad.request", return_value=[])
    def test_low_batches_skip_duplicates_and_fresh_prices(self, call):
        ids = [str(i) for i in range(402)]
        games = [dict(appid=i) for i in ids]
        with self.db:
            self.db.executemany("INSERT INTO mappings VALUES (?,?,NULL)", [(i, i) for i in ids])
            self.db.execute("INSERT INTO lows VALUES ('0',100,NULL,9999999999)")
        enrich(self.db, games[:201] + games[1:], None, "test")
        self.assertEqual([c.kwargs["ids"] for c in call.call_args_list],
                         [ids[1:201], ids[201:401], ids[401:]])

    @patch("itad.request")
    def test_steam_low_timestamp(self, call):
        from itad import fetch_starts
        end = "2027-01-04T18:00:00Z"
        game = dict(self.game, expiration_date=end)
        data = dict(started="today", games=[game])
        self.db.execute("INSERT INTO mappings VALUES ('1',?,NULL)", (self.uid,))
        self.db.execute("INSERT INTO lows VALUES (?,1000,?,0)", (self.uid, "2026-12-17T18:00:00Z"))
        deal = dict(shop=dict(id=61), price=dict(currency="PHP", amountInt=1000),
                    timestamp="2026-12-18T18:00:00Z", expiry=end)
        call.return_value = [dict(id=self.uid, deals=[dict(deal, shop=dict(id=1)), deal])]
        for _ in range(2):
            fetch_starts(self.db, [game], None, "test")
        call.assert_called_once_with(self.db, None, "test", ids=[self.uid], prices=True)
        for stamp, expected in [("2026-12-17T18:00:00Z","new_low"),
                                ("2026-12-17T17:59:59Z","matches_low"), (None,"matches_low")]:
            self.db.execute("UPDATE lows SET stamp=?", (stamp,))
            publish(self.db, data, True)
            self.assertEqual(self.db.execute("SELECT badge FROM prices").fetchone()[0], expected)
        self.db.execute("UPDATE lows SET stamp=?", (deal["timestamp"],))
        game["expiration_date"] = "2027-02-01T18:00:00Z"
        publish(self.db, data, True)
        self.assertEqual(self.db.execute("SELECT badge FROM prices").fetchone()[0], "matches_low")
