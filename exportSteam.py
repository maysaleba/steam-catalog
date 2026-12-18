"""Export a static Steam catalog and independently addressable detail buckets."""
import argparse
import gzip
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from popularity import load

ROOT = Path(__file__).resolve().parent
BUCKETS = 512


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


def first_page(cards):
    return sorted(cards, key=lambda card: (
        card.get("popular_rank", float("inf")), card["steam_rank"]))[:40]


def export(source, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        count = db.execute("SELECT count FROM snapshot WHERE country='PH'").fetchone()[0]
        cards = [dict(row) for row in db.execute("SELECT * FROM games ORDER BY steam_rank")]
        if not cards or len(cards) != count:
            raise ValueError("Incomplete Steam database")
        for card in cards:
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
            buckets[int(item["appid"]) % BUCKETS].append(item)
        if sum(map(len, buckets)) != count:
            raise ValueError("Incomplete detail records")
    with TemporaryDirectory(dir=destination) as directory:
        temp = Path(directory)
        sizes = [write(temp / f"{i}.json.gz", games) for i, games in enumerate(buckets)]
        rank_cards(cards, load(source.parent))
        first = first_page(cards)
        preview = write(temp / "first.json.gz", first)
        print("First page bytes:", preview)
        size = write(temp / "catalog.json.gz", cards)
        for file in temp.glob("[0-9]*.json.gz"):
            file.replace(destination / file.name)
        (temp / "first.json.gz").replace(destination / "first.json.gz")
        (temp / "catalog.json.gz").replace(destination / "catalog.json.gz")
        print(count, "games. Bytes for catalog, median and max detail bucket, total:",
              size, sorted(sizes)[BUCKETS//2], max(sizes), size + preview + sum(sizes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?",
                        default=ROOT / ".steam-catalog/steam.sqlite")
    parser.add_argument("--output", type=Path, default=ROOT / "output/steam-data")
    args = parser.parse_args()
    export(args.source, args.output)
