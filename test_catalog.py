import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import scrapeSteamCatalog as catalog
from storeBrowse import enrich


def game(appid, rank):
    return dict(appid=str(appid), steam_rank=rank, title=str(appid), discount=50,
                final_price_php=50, tag_ids=[19])


def item(cents=5000, assets=None):
    return dict(best_purchase_option=dict(final_price_in_cents=str(cents), discount_pct=50,
                                          active_discounts=[dict(discount_end_date=1800000000)]),
                tagids=[19, 122], platforms=dict(steam_deck_compat_category=3),
                assets=assets or {})


class TestCatalog(unittest.TestCase):
    def test_single_query_preserves_rank_and_metadata(self):
        session = Mock()
        items = [dict(item(), id=i, appid=i, name=str(i), success=1, type=0, visible=True)
                 for i in (42, 99)]
        items[0]["visible"] = False
        session.get.return_value.json.return_value = {"response": dict(
            metadata=dict(total_matching_records=1002, start=1000, count=2),
            ids=[{"appid":42},{"appid":99}], store_items=items)}
        _, keys, games = catalog.fetch_page(session, 1000)
        session.get.assert_called_once()
        self.assertIn("IStoreQueryService/Query/v1", session.get.call_args.args[0])
        request = json.loads(session.get.call_args.kwargs["params"]["input_json"])
        self.assertTrue(request["data_request"]["include_all_purchase_options"])
        self.assertEqual(request["query"]["count"], 1000)
        self.assertEqual(request["query"]["sort"], 11)
        self.assertEqual(request["query"]["filters"]["content_descriptors_excluded"], [3,4])
        self.assertEqual(keys, [42,99])
        self.assertEqual([g["steam_rank"] for g in games], [1002])
        self.assertEqual(games[0]["steam_deck_status"], "Verified")
        self.assertTrue(games[0]["expiration_date"])

    def test_bundle_replaced_by_standalone_package(self):
        from storeQuery import normalize
        bundle = dict(item(29736)["best_purchase_option"], bundleid=98147)
        base = dict(packageid=129576, final_price_in_cents="29900", discount_pct=90,
                    formatted_original_price="PHP 2990", included_game_count=1,
                    active_discounts=[dict(discount_end_date=1799085600)])
        record = dict(appid=534380, type=0, visible=True, success=1, name="Dying Light 2",
                      best_purchase_option=bundle, purchase_options=[bundle, base])
        excluded = []
        result = normalize(record, 27, excluded)
        self.assertEqual(result["final_price_php"], 299)
        self.assertEqual(result["original_price"], "PHP 2990")
        self.assertEqual(result["discount"], 90)
        self.assertEqual(result["packageid"], 129576)
        self.assertEqual(result["expiration_date"], "2027-01-04T18:00:00+00:00")
        self.assertEqual(excluded[0][2], 29736)
        record["purchase_options"] = [bundle, dict(base, included_game_count=2)]
        self.assertIsNone(normalize(record, 27))
        record["purchase_options"] = [dict(base, discount_pct=0), base]
        self.assertIsNone(normalize(record, 27))
        record["purchase_options"] = [dict(base, final_price_in_cents="29736")]
        excluded.clear()
        normalize(record, 27, excluded)
        self.assertFalse(excluded)

    def test_enrichment(self):
        result = enrich(game(1, 1), item())
        self.assertEqual(result["genres"], ["Action", "RPG"])
        self.assertEqual(result["steam_deck_status"], "Verified")
        self.assertTrue(result["expiration_date"])
        self.assertIsNone(result["landscape_url"])
        mismatch = enrich(game(1, 1), item(5100))
        self.assertIsNone(mismatch["expiration_date"])
        self.assertEqual(mismatch["store_status"], "price_mismatch")
        self.assertEqual(enrich(game(1, 1), None)["genres"], ["Action"])

    def test_landscape_url_uses_hashed_asset_path(self):
        assets = {
            "main_capsule": "abc123/capsule_616x353.jpg",
            "header": "def456/header.jpg",
            "library_capsule_2x": "hash/library_capsule_2x.jpg",
        }
        result = enrich(game(3717330, 5), item(assets=assets))
        self.assertEqual(
            result["landscape_url"],
            "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/3717330/abc123/capsule_616x353.jpg",
        )
        self.assertEqual(
            result["image_url"],
            "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/3717330/hash/library_capsule_2x.jpg",
        )
        header_only = enrich(game(1, 1), item(assets={"header": "h/header.jpg"}))
        self.assertTrue(header_only["landscape_url"].endswith("/steam/apps/1/h/header.jpg"))
        self.assertIsNone(enrich(game(1, 1), item()) ["landscape_url"])

    @patch("scrapeSteamCatalog.time.sleep")
    @patch("scrapeSteamCatalog.query")
    def test_retry_misaligned_page(self, query, sleep):
        query.side_effect = [ValueError("bad page"), dict(
            metadata=dict(total_matching_records=1,start=0,count=1),
            ids=[dict(appid=1)], store_items=[dict(id=1,success=0)])]
        self.assertEqual(catalog.fetch_page(None, 0), (1,[1],[]))
        self.assertEqual(query.call_count, 2)
        sleep.assert_called_once()

    @patch("scrapeSteamCatalog.fetch_page")
    def test_resume_dedup_and_safe_publish(self, page):
        page.side_effect = [(2002, list(range(1000)), [game(1, 2)]),
                            (2002, list(range(1000, 2000)), []),
                            (2002, [2000, 2001], [game(1, 2001), game(2, 2002)])]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            final = root / "sales.json"
            final.write_text("old")
            catalog.crawl(root, max_pages=1, delay=0)
            self.assertEqual(final.read_text(), "old")
            self.assertFalse(json.loads((root / "preview.json").read_text())["complete"])
            catalog.crawl(root, delay=0)
            self.assertEqual([call.args[1] for call in page.call_args_list], [0, 1000, 2000])
            data = json.loads(final.read_text())
            self.assertTrue(data["complete"])
            self.assertEqual(data["order"], "storequery_11")
            self.assertEqual([g["steam_rank"] for g in data["games"]], [2, 2002])

    def test_rate_limit(self):
        self.assertEqual(catalog.retry_delay(Mock(status_code=429, headers={"Retry-After": "95"}), 0), 95)


if __name__ == "__main__":
    unittest.main()

