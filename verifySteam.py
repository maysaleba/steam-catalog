"""Verify the static Steam files before publishing. No SQLite or network required."""
import gzip
import json
from pathlib import Path

from exportSteam import BUCKETS, ROOT, first_page, home_summary


def verify(folder):
    def read(name):
        path = folder / f"{name}.json.gz"
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or invalid {path}")
        with gzip.open(path, "rt", encoding="utf8") as source:
            return json.load(source)

    cards = read("catalog")
    if not cards or read("first") != first_page(cards):
        raise ValueError("Empty or mismatched Steam preview")
    if read("home") != home_summary(cards):
        raise ValueError("Mismatched Steam home summary")
    if any("page_views" in card for card in cards):
        raise ValueError("Raw GA counts cannot be published")
    ranks = sorted(c["popular_rank"] for c in cards if "popular_rank" in c)
    if ranks != list(range(1, len(ranks)+1)):
        raise ValueError("Invalid Popular order")
    remaining = {}
    rank = 0
    for card in cards:
        app = card["appid"]
        if app in remaining or card["steam_rank"] <= rank:
            raise ValueError("Duplicate or out-of-order Steam card")
        rank = card["steam_rank"]
        remaining[app] = card
    for bucket in range(BUCKETS):
        for item in read(bucket):
            app = item["appid"]
            card = remaining.pop(app, None)
            if not card or int(app) % BUCKETS != bucket or any(
                    item[k] != card[k] for k in ("title", "final_price_php", "expiration_date")):
                raise ValueError(f"Mismatched Steam details for {app}")
    if remaining or len(list(folder.glob("*.json.gz"))) != BUCKETS + 3:
        raise ValueError("Incomplete or unexpected Steam data files")
    print(f"Verified {len(cards)} games across {BUCKETS + 3} files")


if __name__ == "__main__":
    verify(ROOT / "output/steam-data")
