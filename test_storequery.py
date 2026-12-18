import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from pathlib import Path
import json

from compareStoreQuery import compare, normalize
from probeStoreQuery import collect, validate


def page(start, ids):
    return dict(metadata=dict(start=start, count=len(ids), total_matching_records=4),
                ids=[dict(appid=i) for i in ids],
                store_items=[dict(id=i, appid=i, name=str(i), type=0, success=1, visible=True,
                    content_descriptorids=[4] if i==3 else [],
                    best_purchase_option=dict(final_price_in_cents="4999", discount_pct=50,
                                               active_discounts=[dict(discount_end_date=1800000000)]))
                             for i in ids])


class StoreQueryTests(unittest.TestCase):
    def test_response(self):
        data = page(0, [1, 2])
        self.assertEqual(validate(data, 0, 1000), (4, [1,2]))
        with self.assertRaises(ValueError):
            validate(data, 1, 1000)
        data["store_items"].reverse()
        with self.assertRaises(ValueError):
            validate(data, 0, 1000)

    def test_normalize(self):
        item = page(0,[1])["store_items"][0]
        item["reviews"] = dict(summary_filtered=dict(review_count=2),
                               summary_language_specific=dict(review_count=1))
        game = normalize(item, 1)
        self.assertEqual(game["final_price_php"], 49.99)
        self.assertTrue(game["expiration_date"])
        self.assertEqual(game["review_count"], 1)
        self.assertEqual(game["screenshots"], [])
        for invalid in (dict(visible=False), dict(best_purchase_option={}), dict(type=4)):
            self.assertIsNone(normalize({**item, **invalid}, 1))

    @patch("probeStoreQuery.time.sleep")
    @patch("probeStoreQuery.query")
    def test_pagination_and_comparison(self, query, sleep):
        query.side_effect = [page(0,[1,2]), page(2,[2,3])]
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "scan"
            collect(Mock(), folder, 1000, 1)
            self.assertEqual(query.call_args.args[1], 2)
            source = Path(tmp)/"baseline.json"
            source.write_text(json.dumps(dict(games=[dict(appid="1"), dict(appid="4")])))
            report = compare(folder, source)
            self.assertEqual(report["duplicates"], 1)
            self.assertEqual(report["after_excluding_3_4"], 2)
            self.assertEqual(report["absent_from_raw"], 1)
            self.assertEqual(report["extra_after_filter"], 1)
