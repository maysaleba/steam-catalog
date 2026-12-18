import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from priceHistory import observe, open_history


class HistoryTests(unittest.TestCase):
    def test_sale_comparisons(self):
        with tempfile.TemporaryDirectory() as folder, closing(open_history(Path(folder))) as db:
            def check(price, end, badge, low, save=True):
                game = dict(appid="1", final_price_php=price, expiration_date=end, store_status="matched")
                observe(db, game, "2026-01-01", save=save)
                self.assertEqual(game["observed_low_badge"], badge)
                self.assertEqual(game["observed_low_php"], low)
            check(50, "a", None, 50)
            check(20, "b", "new_low", 20, False)
            check(49.99, "b", "new_low", 49.99)
            check(49.99, "b", "new_low", 49.99)
            check(49.99, "c", "matches_low", 49.99)
            check(50, "d", None, 49.99)
            self.assertEqual(db.execute("SELECT count(*) FROM offers").fetchone()[0], 4)

    def test_unverified(self):
        with tempfile.TemporaryDirectory() as folder, closing(open_history(Path(folder))) as db:
            game = dict(appid="9", final_price_php=10, store_status="missing")
            observe(db, game, "2026-01-01")
            self.assertNotIn("observed_low_php", game)
            game.update(store_status="matched", expiration_date="2026-01-10")
            observe(db, game, "2026-01-02")
            self.assertEqual(game["sale_started"], "2026-01-01")
            observe(db, game, "2026-01-03")
            self.assertEqual(game["sale_started"], "2026-01-01")
            game.update(expiration_date="2026-02-10")
            observe(db, game, "2026-02-01")
            self.assertEqual(game["sale_started"], "2026-02-01")
            game.update(final_price_php=8)
            observe(db, game, "2026-02-02", save=False)
            self.assertEqual(game["sale_started"], "2026-02-02")
            self.assertEqual(db.execute("SELECT first_seen FROM detected").fetchone()[0], "2026-02-01")
