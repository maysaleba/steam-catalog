"""Optional offline import and ranked ITAD enrichment of completed PH sales."""
import argparse
from datetime import datetime, timedelta
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import UUID

import requests

ROOT = Path(__file__).resolve().parent / ".steam-catalog"


def connect(folder):
    db = sqlite3.connect(folder / "itad-ph.sqlite")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS mappings(appid TEXT PRIMARY KEY, uuid TEXT, retry REAL);
        CREATE TABLE IF NOT EXISTS lows(uuid TEXT PRIMARY KEY, cents INTEGER, stamp TEXT, refresh REAL);
        CREATE TABLE IF NOT EXISTS deals(uuid TEXT PRIMARY KEY, cents INTEGER, ends TEXT, stamp TEXT);
        CREATE TABLE IF NOT EXISTS checks(appid TEXT PRIMARY KEY, checked REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS throttle(next_call REAL);
        CREATE TABLE IF NOT EXISTS prices(appid TEXT PRIMARY KEY, snapshot TEXT, low_php REAL,
                                         badge TEXT, source TEXT);
    """)
    return db


def import_cache(db, path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    before = db.total_changes
    with db:
        for app, entry in data.items():
            if not app.isdecimal() or not entry.get("found"):
                continue
            try:
                uid = str(UUID(str(entry.get("itad_id"))))
            except ValueError:
                continue
            db.execute("""INSERT INTO mappings VALUES (?,?,NULL) ON CONFLICT(appid)
                          DO UPDATE SET uuid=excluded.uuid,retry=NULL WHERE mappings.uuid IS NULL""",
                       (app, uid))
    return db.total_changes - before


def request(db, session, key, app=None, ids=None, *, prices=False):
    # Persist spacing across restarts. One worker per cache.
    row = db.execute("SELECT next_call FROM throttle").fetchone()
    if row:
        time.sleep(max(0, row[0] - time.time()))
    with db:
        db.execute("DELETE FROM throttle")
        db.execute("INSERT INTO throttle VALUES (?)", (time.time() + 0.35,))
    params = dict(key=key)
    base = "https://api.isthereanydeal.com/games/"
    try:
        if app:
            response = session.get(base + "lookup/v1", params=dict(params, appid=app), timeout=30)
        else:
            endpoint = "prices/v3" if prices else "storelow/v2"
            response = session.post(base + endpoint, params=dict(params, country="PH", shops=61),
                                    json=ids, timeout=30)
        if response.status_code == 429:
            delay = response.headers.get("Retry-After", "")
            with db:
                db.execute("UPDATE throttle SET next_call=?", (time.time() + max(300, int(delay) if delay.isdigit() else 0),))
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        raise RuntimeError("ITAD request failed. Progress saved. Check credentials or retry later.") from None


LOW_BATCH_SIZE = 200


def fetch_lows(db, session, key, pending):
    rows = request(db, session, key, ids=list(pending))
    with db:
        for row in rows:
            uid = row["id"]
            if uid not in pending:
                continue
            for low in row["lows"]:
                price = low["price"]
                if str(low["shop"]["id"]) == "61" and price["currency"] == "PHP":
                    db.execute("INSERT OR REPLACE INTO lows VALUES (?,?,?,?)",
                               (uid, int(price["amountInt"]), low.get("timestamp"), time.time()+86400))
                    break


def enrich(db, games, session, key):
    pending = {}
    seen = set()
    for index, game in enumerate(games, 1):
        app = game["appid"]
        row = db.execute("SELECT uuid,retry FROM mappings WHERE appid=?", (app,)).fetchone()
        if not row or (not row[0] and row[1] <= time.time()):
            result = request(db, session, key, app=app)
            uid = str(UUID(result["game"]["id"])) if result["found"] else None
            with db:
                db.execute("INSERT OR REPLACE INTO mappings VALUES (?,?,?)",
                           (app, uid, None if uid else time.time()+7*86400))
        else:
            uid = row[0]
        if uid and uid not in seen and not db.execute("SELECT 1 FROM lows WHERE uuid=? AND refresh>?",
                                  (uid, time.time())).fetchone():
            pending[uid] = True
            seen.add(uid)
        if len(pending) == LOW_BATCH_SIZE or index == len(games):
            if pending:
                fetch_lows(db, session, key, pending)
                pending.clear()
            print("Processed", index, flush=True)


def fetch_starts(db, games, session, key):
    """Only request deal timestamps for verified offers matching a Steam PH low."""
    candidates = {app: (uid, cents, saved, ends) for app, uid, cents, saved, ends in db.execute("""
        SELECT appid, mappings.uuid, lows.cents, deals.cents, deals.ends
        FROM mappings JOIN lows USING(uuid) LEFT JOIN deals USING(uuid)
        WHERE lows.stamp IS NOT NULL""")}
    pending = {}
    for game in games:
        app = game["appid"]
        end = game.get("expiration_date")
        if app not in candidates or game.get("store_status") != "matched" or not end:
            continue
        uid, cents, saved, ends = candidates[app]
        if round(game["final_price_php"]*100) == cents and (saved, ends) != (cents, end):
            pending[uid] = cents, end
    ids = list(pending)
    for index in range(0, len(ids), LOW_BATCH_SIZE):
        batch = ids[index:index+LOW_BATCH_SIZE]
        rows = request(db, session, key, ids=batch, prices=True)
        with db:
            for row in rows:
                uid = row["id"]
                if uid not in batch:
                    continue
                cents, end = pending[uid]
                for deal in row.get("deals", []):
                    price = deal.get("price", {})
                    if (str(deal["shop"]["id"]) == "61" and price.get("currency") == "PHP"
                            and price.get("amountInt") == cents and deal.get("timestamp")):
                        try:
                            deadline = datetime.fromisoformat(end)
                            if datetime.fromisoformat(deal["timestamp"]) >= deadline:
                                continue
                            if deal.get("expiry") and datetime.fromisoformat(deal["expiry"]) != deadline:
                                continue
                        except (ValueError, TypeError):
                            continue
                        db.execute("INSERT OR REPLACE INTO deals VALUES (?,?,?,?)",
                                   (uid, cents, end, deal["timestamp"]))
                        break


def enrichment_queue(db, games, limit):
    """Choose unchecked games first, then oldest due checks, keeping Steam order on ties."""
    now = time.time()
    history = {app: (retry, refresh, checked) for app, retry, refresh, checked in db.execute("""
        SELECT mappings.appid, retry, refresh, checked FROM mappings
        LEFT JOIN lows USING(uuid) LEFT JOIN checks USING(appid)
    """)}
    due = []
    seen = set()
    for game in games:
        app = str(game["appid"])
        if app in seen:
            continue
        seen.add(app)
        retry, refresh, checked = history.get(app, (None, None, None))
        # Include legacy cache dates and throttle successful responses with no PH low.
        last = max(checked or 0, (refresh or 0) - 86400, (retry or 0) - 7 * 86400)
        if (retry or 0) <= now and (refresh or 0) <= now and (not checked or checked + 86400 <= now):
            due.append((last, game))
    due.sort(key=lambda item: item[0])
    print("ITAD due:", len(due), "selected:", len(due[:limit]), flush=True)
    return [game for _, game in due[:limit]]


def refresh(db, games, session, key, limit):
    queue = enrichment_queue(db, games, limit)
    for offset in range(0, len(queue), LOW_BATCH_SIZE):
        batch = queue[offset:offset + LOW_BATCH_SIZE]
        enrich(db, batch, session, key)
        fetch_starts(db, batch, session, key)
        with db:
            db.executemany("INSERT OR REPLACE INTO checks VALUES (?,?)",
                           [(game["appid"], time.time()) for game in batch])
        print("ITAD completed:", offset + len(batch), flush=True)


def new_low(low_stamp, deal_stamp):
    try:
        return datetime.fromisoformat(low_stamp) >= datetime.fromisoformat(deal_stamp) - timedelta(days=1)
    except (ValueError, TypeError):
        return False


def publish(db, data, use_itad):
    cached = {app: values for app, *values in db.execute("""
        SELECT appid,lows.cents,lows.stamp,deals.stamp,deals.ends FROM mappings
        JOIN lows USING(uuid) LEFT JOIN deals ON deals.uuid=mappings.uuid AND deals.cents=lows.cents
    """)} if use_itad else {}
    with db:
        db.execute("DELETE FROM prices")
        for g in data["games"]:
            app = g["appid"]
            local = g.get("observed_low_php")
            if local is None and g.get("store_status") == "matched" and g.get("expiration_date"):
                local = g["final_price_php"]
            badge = g.get("observed_low_badge")
            source = "local" if local is not None else None
            if app in cached and (local is None or cached[app][0] <= round(local*100)):
                cents, stamp, start, end = cached[app]
                source = "itad"
                local = cents/100
                badge = None
                if g.get("store_status") == "matched" and round(g["final_price_php"]*100) == cents:
                    badge = "matches_low"
                    if end and end == g.get("expiration_date") and new_low(stamp, start):
                        badge = "new_low"
            db.execute("INSERT INTO prices VALUES (?,?,?,?,?)", (app, data["started"], local, badge, source))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--import-cache", type=Path)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--local-only", action="store_true")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    key = os.getenv("ITAD_API_KEY")
    if args.online and (args.local_only or not key):
        parser.error("--online requires ITAD_API_KEY and cannot use --local-only")
    if args.limit is not None and args.limit < 1:
        parser.error("Limit must be positive")
    with closing(connect(ROOT)) as db:
        if args.import_cache:
            print("Imported", import_cache(db, args.import_cache))
        data = json.loads((ROOT / "sales.json").read_text(encoding="utf8"))
        if not data["complete"] or data["country"] != "PH":
            parser.error("Requires a complete PH snapshot")
        games = data["games"]
        mapped = {r[0] for r in db.execute("SELECT appid FROM mappings WHERE uuid IS NOT NULL")}
        print("Mapped in snapshot:", sum(g["appid"] in mapped for g in games), "of", len(games))
        try:
            if args.online:
                with requests.Session() as session:
                    refresh(db, games, session, key, args.limit)
        finally:
            publish(db, data, not args.local_only)


if __name__ == "__main__":
    main()
