"""Summarize a completed or preview export without changing it."""
import argparse
from collections import Counter
import json
from pathlib import Path


def summarize(data):
    games = data["games"]
    if len({g["appid"] for g in games}) != data["count"] or len(games) != data["count"]:
        raise ValueError("Duplicate IDs or count mismatch")
    if any(a["steam_rank"] >= b["steam_rank"] for a, b in zip(games, games[1:])):
        raise ValueError("Expected strictly increasing Steam ranks")
    if any(g["final_price_php"] <= 0 or not 0 < g["discount"] <= 100 for g in games):
        raise ValueError("Invalid sale prices or discounts")
    stats = {k: data[k] for k in ("started", "generated", "complete", "scanned", "search_total", "count")}
    stats["excluded_or_duplicate"] = data["scanned"] - len(games)
    stats["reviews"] = {
        "zero_or_unreported": sum(not g["review_count"] for g in games),
        "under_10": sum(g["review_count"] < 10 for g in games),
        **{f"at_least_{n}": sum(g["review_count"] >= n for g in games) for n in (100, 1000, 10000)}
    }
    stats["at_least_90_percent_off"] = sum(g["discount"] >= 90 for g in games)
    stats["price_below_php"] = {n: sum(g["final_price_php"] < n for g in games) for n in (100, 500)}
    stats["store_status"] = Counter(g["store_status"] for g in games)
    stats["steam_deck"] = Counter(g["steam_deck_status"] for g in games)
    stats["missing"] = {field: sum(not g.get(field) for g in games) for field in
                        ("genres", "publisher", "short_description", "screenshots", "expiration_date")}
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, default=Path(__file__).parent / ".steam-catalog/sales.json")
    args = parser.parse_args()
    print(json.dumps(summarize(json.loads(args.file.read_text(encoding="utf8"))), indent=2))

