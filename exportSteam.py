"""Export a static Steam catalog and independently addressable detail buckets."""
import argparse
import gzip
import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from popularity import load

ROOT = Path(__file__).resolve().parent
BUCKETS = 512
HOME_PREVIEW_COUNT = 10
PAGE_SIZE = 40
CHUNK_SIZE = 400


def write(path, records):
    raw = json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode()
    path.write_bytes(gzip.compress(raw, compresslevel=6, mtime=0))
    return path.stat().st_size


def rank_cards(cards, counts):
    # Keep the full catalog in native order for other sorts and deal scoring.
    viewed = [card for card in cards if counts.get(card["appid"], 0) > 0]
    viewed.sort(key=lambda card: (-counts[card["appid"]], card["steam_rank"]))
    for rank, card in enumerate(viewed, 1):
        card["popular_rank"] = rank
    print("Ranked active games with GA views:", len(viewed))


def popular_order(cards):
    return sorted(cards, key=lambda card: (
        card.get("popular_rank") or float("inf"), card["steam_rank"]))


def first_page(cards):
    return popular_order(cards)[:PAGE_SIZE]


def _sale_started_ms(value):
    """Date.parse(sale_started) or 0 equivalent; None when not a valid date."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _wilson(percent, count):
    if percent is None or count is None or count <= 0:
        return -1.0
    p = min(100.0, max(0.0, float(percent))) / 100
    adjustment = 1.96 * 1.96 / count
    return (p + adjustment / 2 - 1.96 * math.sqrt(
        (p * (1 - p) + adjustment / 4) / count)) / (1 + adjustment)


def _new_discount_score(card, last_rank):
    steam_rank = card.get("steam_rank") or 0
    popularity = 0.0
    if steam_rank > 0 and last_rank >= steam_rank:
        popularity = 1 - (steam_rank - 1) / max(1, last_rank - 1)
    confidence = _wilson(card.get("review_percent"), card.get("review_count"))
    points = 30 * max(0.0, confidence)
    low = card.get("low_status")
    low_bonus = 10 if low == "new_low" else 5 if low == "matches_low" else 0
    discount = card.get("discount") or 0
    return 40 * popularity + points + 0.2 * discount + low_bonus


def unique_by_title(cards):
    seen = set()
    result = []
    for card in cards:
        key = str(card.get("title") or "").strip().lower()
        if key:
            if key in seen:
                continue
            seen.add(key)
        result.append(card)
    return result


def new_discounts_order(cards):
    last_rank = max((card.get("steam_rank") or 0) for card in cards) if cards else 0
    return sorted(cards, key=lambda card: (
        -(_sale_started_ms(card.get("sale_started")) or 0),
        -_new_discount_score(card, last_rank),
        card.get("steam_rank") or 0))


def chunks(rows, size=CHUNK_SIZE):
    return [rows[index:index + size] for index in range(0, len(rows), size)]


def low_cards(cards):
    return [card for card in cards if card.get("low_status") in ("new_low", "matches_low")]


def meta_summary(cards, popular):
    return {
        "total": len(cards),
        "chunkSize": CHUNK_SIZE,
        "lastRank": max((card.get("steam_rank") or 0) for card in cards) if cards else 0,
        "cover": popular[0].get("image_url") if popular else None,
    }


def home_summary(cards, count=HOME_PREVIEW_COUNT):
    """Home page summary mirroring the website's trending/new selection."""
    on_sale = [card for card in cards if _sale_started_ms(card.get("sale_started")) is not None]
    last_rank = max((card.get("steam_rank") or 0) for card in cards) if cards else 0
    ranked = sorted(on_sale, key=lambda card: (
        0, card["popular_rank"]) if (card.get("popular_rank") or 0) > 0
        else (1, card.get("steam_rank") or 0))
    scored = [card for card in on_sale if (card.get("review_percent") or 0) > 0]
    scored.sort(key=lambda card: (
        -(_sale_started_ms(card.get("sale_started")) or 0),
        -_new_discount_score(card, last_rank),
        card.get("steam_rank") or 0))
    return {
        "count": len(unique_by_title(on_sale)),
        "trending": unique_by_title(ranked)[:count],
        "new": unique_by_title(scored)[:count],
    }


def is_on_sale_card(card):
    """A card is a deal when it carries a current PH sale price; archived
    (no-deal) rows have no price fields."""
    return card.get("final_price_php") is not None


def export(source, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        count = db.execute("SELECT count FROM snapshot WHERE country='PH'").fetchone()[0]
        all_cards = [dict(row) for row in db.execute("SELECT * FROM games ORDER BY steam_rank")]
        cards = [card for card in all_cards if is_on_sale_card(card)]
        if not cards or len(cards) != count or not all_cards:
            raise ValueError("Incomplete Steam database")
        for card in all_cards:
            card["genres"] = json.loads(card["genres"])
            for key in ("low_php", "low_source"):
                del card[key]
        buckets = [[] for _ in range(BUCKETS)]
        for row in db.execute("""SELECT appid,title,image_url,genres,publisher,release_date,
                original_price,final_price_php,expiration_date,steam_deck_status,
                MainStory,MainExtra,Completionist,short_description,screenshots FROM game_details"""):
            item = dict(row)
            for key in ("genres", "screenshots"):
                item[key] = json.loads(item[key])
            item["onSale"] = item["final_price_php"] is not None
            buckets[int(item["appid"]) % BUCKETS].append(item)
        if sum(map(len, buckets)) != len(all_cards):
            raise ValueError("Incomplete detail records")
    with TemporaryDirectory(dir=destination) as directory:
        temp = Path(directory)
        sizes = [write(temp / f"{i}.json.gz", games) for i, games in enumerate(buckets)]
        rank_cards(cards, load(source.parent))
        popular = popular_order(cards)
        new_discounts = new_discounts_order(cards)
        popular_chunks = chunks(popular)
        new_chunks = chunks(new_discounts)
        for index, chunk in enumerate(popular_chunks):
            write(temp / f"popular-{index}.json.gz", chunk)
        for index, chunk in enumerate(new_chunks):
            write(temp / f"new-discounts-{index}.json.gz", chunk)
        preview = write(temp / "first.json.gz", popular[:PAGE_SIZE])
        print("First page bytes:", preview)
        size = write(temp / "catalog.json.gz", cards)
        home = write(temp / "home.json.gz", home_summary(cards))
        print("Home summary bytes:", home)
        lows = write(temp / "lows.json.gz", low_cards(cards))
        meta = write(temp / "meta.json.gz", meta_summary(cards, popular))
        print("Lows bytes:", lows, "Meta bytes:", meta,
              "Chunk files:", len(popular_chunks), "popular,", len(new_chunks), "new discounts")
        patterns = ("[0-9]*.json.gz", "popular-*.json.gz", "new-discounts-*.json.gz")
        for pattern in patterns:
            for stale in destination.glob(pattern):
                stale.unlink()
        for pattern in patterns:
            for file in temp.glob(pattern):
                file.replace(destination / file.name)
        for name in ("first", "catalog", "home", "lows", "meta"):
            (temp / f"{name}.json.gz").replace(destination / f"{name}.json.gz")
        print(count, "games (", len(all_cards) - count, "archived pages). Bytes for catalog, median and max detail bucket, total:",
              size, sorted(sizes)[BUCKETS//2], max(sizes), size + preview + home + sum(sizes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?",
                        default=ROOT / ".steam-catalog/steam.sqlite")
    parser.add_argument("--output", type=Path, default=ROOT / "output/steam-data")
    args = parser.parse_args()
    export(args.source, args.output)
