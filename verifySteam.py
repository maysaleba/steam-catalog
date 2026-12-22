"""Verify the static Steam files before publishing. No SQLite or network required."""
import gzip
import json
from pathlib import Path

from exportSteam import (BUCKETS, ROOT, chunks, first_page, home_summary, low_cards,
                         meta_summary, new_discounts_order, popular_order)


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
    archived = 0
    for bucket in range(BUCKETS):
        for item in read(bucket):
            app = item["appid"]
            if int(app) % BUCKETS != bucket:
                raise ValueError(f"Mismatched Steam bucket for {app}")
            if item.get("onSale") is False:
                if item.get("final_price_php") is not None:
                    raise ValueError(f"Off-sale Steam page has a price: {app}")
                if app in remaining:
                    raise ValueError(f"Off-sale Steam page in catalog: {app}")
                archived += 1
                continue
            card = remaining.pop(app, None)
            if not card or any(
                    item[k] != card[k] for k in ("title", "final_price_php", "expiration_date")):
                raise ValueError(f"Mismatched Steam details for {app}")
    popular = popular_order(cards)
    new_discounts = new_discounts_order(cards)
    if read("lows") != low_cards(cards):
        raise ValueError("Mismatched Steam low subset")
    if read("meta") != meta_summary(cards, popular):
        raise ValueError("Mismatched Steam metadata")
    popular_parts = chunks(popular)
    new_parts = chunks(new_discounts)
    for prefix, parts in (("popular", popular_parts), ("new-discounts", new_parts)):
        if [read(f"{prefix}-{index}") for index in range(len(parts))] != parts:
            raise ValueError(f"Mismatched Steam {prefix} chunks")
    expected = BUCKETS + 5 + len(popular_parts) + len(new_parts)
    if remaining or len(list(folder.glob("*.json.gz"))) != expected:
        raise ValueError("Incomplete or unexpected Steam data files")
    print(f"Verified {len(cards)} games ({archived} archived pages) across {expected} files")


if __name__ == "__main__":
    verify(ROOT / "output/steam-data")
