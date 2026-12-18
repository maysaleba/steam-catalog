"""Resumable Philippine Steam sale inventory, independent of the daily post."""
import argparse
import json
import sqlite3
import time
from contextlib import closing, nullcontext
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from gameArchive import archive, remember
from priceHistory import observe, open_history, exclude_bundles
from storeQuery import normalize, query, validate

COUNTRY = "PH"
ROOT = Path(__file__).resolve().parent / ".steam-catalog"
PAGE_SIZE = 1000
SORT = 11
MANILA = timezone(timedelta(hours=8))


def retry_delay(response, attempt):
    delay = 2 ** (attempt + 1)
    if response is None:
        return delay
    if response.status_code == 429:
        delay = max(60, delay)
    header = response.headers.get("Retry-After")
    if header:
        try:
            seconds = int(header)
        except ValueError:
            seconds = parsedate_to_datetime(header).timestamp() - time.time()
        delay = max(delay, seconds)
    return delay


def fetch_page(session, start, excluded=None):
    for attempt in range(5):
        try:
            page = query(session, start, PAGE_SIZE, SORT, content_descriptors_excluded=[3, 4])
            total, ids = validate(page, start, PAGE_SIZE)
            if total <= start or len(ids) < min(PAGE_SIZE, total - start):
                raise ValueError(f"Unexpected row count at {start} of {total}")
            games = []
            rejected = []
            for rank, item in enumerate(page["store_items"], start + 1):
                game = normalize(item, rank, rejected)
                if game:
                    games.append(game)
            if excluded is not None:
                excluded.extend(rejected)
            return total, ids, games
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            response = getattr(exc, "response", None)
            if response is not None and 400 <= response.status_code < 500 and response.status_code not in (408, 429):
                raise
            if attempt == 4:
                raise
            delay = retry_delay(response, attempt)
            print(f"Offset {start}: {exc}. Retrying in {delay:.0f}s", flush=True)
            time.sleep(delay)


def export(db, folder, started, total, scanned, complete=True, excluded=()):
    count = db.execute("SELECT count(*) FROM games").fetchone()[0]
    if not count:
        raise ValueError("No eligible games found; refusing to replace the previous export")
    output = folder / ("sales.json" if complete else "preview.json")
    temp = output.with_suffix(".json.tmp")
    finished = datetime.now(MANILA)
    metadata = dict(date=finished.date().isoformat(), country=COUNTRY, started=started,
                    generated=finished.isoformat(), search_total=total, count=count,
                    scanned=scanned, complete=complete, order="storequery_11")
    with (
        archive(folder, started) if complete else nullcontext() as metadata_db,
        closing(open_history(folder)) as history, history,
        temp.open("w", encoding="utf8") as f,
    ):
        if complete:
            exclude_bundles(history, excluded)
        f.write(json.dumps(metadata)[:-1] + ', "games":[\n')
        for index, (record,) in enumerate(db.execute("SELECT record FROM games ORDER BY rowid")):
            if index:
                f.write(",\n")
            game = json.loads(record)
            if complete:
                remember(metadata_db, game, started)
            observe(history, game, started, save=complete)
            f.write(json.dumps(game, ensure_ascii=False, separators=(",", ":")))
        f.write("\n]}\n")
    temp.replace(output)
    print(f"Saved {count:,} unique discounted games to {output}", flush=True)


def crawl(folder=ROOT, max_pages=None, restart=False, delay=1.0):
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "storequery.sqlite")) as db, requests.Session() as session:
        session.headers.update({"User-Agent": "Mozilla/5.0"})
        db.execute("CREATE TABLE IF NOT EXISTS games (appid TEXT PRIMARY KEY, record TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY, started TEXT, offset INTEGER, tail TEXT, total INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS bundles (appid TEXT, ends TEXT, cents INTEGER, PRIMARY KEY(appid, ends, cents))")
        state = db.execute("SELECT started, offset, tail, total FROM checkpoint WHERE id=1").fetchone()
        if state and not restart:
            started, start, previous_page, total = state
            previous_page = json.loads(previous_page)
            if datetime.now(MANILA) - datetime.fromisoformat(started) > timedelta(hours=6):
                raise RuntimeError("Checkpoint older than six hours. Run again with --restart for fresh prices.")
        else:
            started, start, previous_page, total = datetime.now(MANILA).isoformat(), 0, [], 0
            with db:
                db.execute("DELETE FROM games")
                db.execute("DELETE FROM bundles")
                db.execute("DELETE FROM checkpoint")
        pages = 0
        while not total or start < total:
            if max_pages is not None and pages >= max_pages:
                export(db, folder, started, total, start, complete=False)
                print(f"Paused at offset {start}. Run again to resume.", flush=True)
                return
            if pages:
                time.sleep(delay)
            excluded = []
            total, keys, games = fetch_page(session, start, excluded=excluded)
            if previous_page == keys:
                raise RuntimeError(f"Steam repeated the previous page at {start}")
            end = start + len(keys)
            previous_page = keys
            # Preserve raw offsets even when offers are filtered or duplicated.
            start = end
            with db:
                db.executemany("INSERT OR IGNORE INTO bundles VALUES (?,?,?)", excluded)
                db.executemany("INSERT INTO games VALUES (?, ?) ON CONFLICT(appid) DO NOTHING",
                               ((g["appid"], json.dumps(g, ensure_ascii=False, separators=(",", ":"))) for g in games))
                db.execute("INSERT OR REPLACE INTO checkpoint VALUES (1, ?, ?, ?, ?)",
                           (started, start, json.dumps(previous_page), total))
            pages += 1
            if end < total and (end in (1000, 5000) or end % 10000 == 0):
                export(db, folder, started, total, end, complete=False)
            if pages == 1 or pages % 10 == 0 or end >= total:
                print(f"Scanned {end:,}/{total:,} StoreQuery rows", flush=True)
        export(db, folder, started, total, start, excluded=db.execute("SELECT appid,ends,cents FROM bundles"))
        with db:
            db.execute("DELETE FROM checkpoint")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-pages", type=int, help="Pause after this many pages, preserving progress")
    parser.add_argument("--restart", action="store_true", help="Discard incomplete progress and start from page one")
    args = parser.parse_args()
    if args.max_pages is not None and args.max_pages < 1:
        parser.error("--max-pages must be positive")
    crawl(max_pages=args.max_pages, restart=args.restart)
