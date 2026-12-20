from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from exportSteam import rank_cards, first_page
from popularity import fetch_counts, save as store, load


def report(*paths):
    response = Mock()
    response.json.return_value = dict(rowCount=4, rows=[
        dict(dimensionValues=[dict(value=path)], metricValues=[dict(value=str(count))])
        for path,count in paths])
    return response


class PopularityTests(TestCase):
    def test_report(self):
        session = Mock()
        session.post.side_effect = [
            report(("/steam/games/1", 3), ("/games/1", 80)),
            report(("/steam/games/1/", 2), ("/steam/games/1/extra", 4))]
        self.assertEqual(fetch_counts(session), {"1": 5})
        query = session.post.call_args.kwargs["json"]
        self.assertEqual(query["offset"], "2")
        self.assertEqual(query["metrics"][0]["name"], "screenPageViews")
        self.assertEqual(query["dateRanges"], [{"startDate":"yesterday", "endDate":"today"}])

    def test_preview(self):
        cards = [dict(appid=str(n),steam_rank=n) for n in range(1,50)]
        rank_cards(cards, {"49":5, "40":3, "2":3, "999":30})
        self.assertEqual([c["appid"] for c in first_page(cards)[:4]],["49","2","40","1"])
        self.assertEqual(cards[0],dict(appid="1", steam_rank=1))
        self.assertFalse(any("page_views" in card for card in cards))

    def test_cache_lifetime(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(load(folder), {})
            with patch("popularity.time",return_value=100):
                store(folder,{"5":2})
                self.assertEqual(load(folder), {"5":2})
            self.assertEqual(load(folder), {})
            store(folder,{})
            self.assertEqual(load(folder), {})
