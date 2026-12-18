"""Local, Steam-only Philippine sale history. All amounts stored in centavos."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from datetime import datetime


def open_history(folder):
    db = sqlite3.connect(folder / "prices-ph.sqlite")
    db.execute("""CREATE TABLE IF NOT EXISTS offers (
        appid TEXT NOT NULL, ends TEXT NOT NULL, cents INTEGER NOT NULL CHECK(cents > 0),
        first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, previous_low INTEGER,
        PRIMARY KEY(appid, ends, cents)
    ) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS detected (
        appid TEXT PRIMARY KEY, cents INTEGER NOT NULL, ends TEXT,
        first_seen TEXT NOT NULL, last_seen TEXT NOT NULL
    ) WITHOUT ROWID""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(offers)")}
    if "packageid" not in columns:
        db.execute("ALTER TABLE offers ADD COLUMN packageid INTEGER")
    if "excluded" not in columns:
        db.execute("ALTER TABLE offers ADD COLUMN excluded INTEGER NOT NULL DEFAULT 0")
    return db


def exclude_bundles(db, candidates):
    """Keep historical rows for audit, but ignore exact legacy bundle matches."""
    changed = set()
    for key in candidates:
        if not db.execute("""UPDATE offers SET excluded=1 WHERE appid=? AND ends=? AND cents=?
                             AND packageid IS NULL AND excluded=0""", key).rowcount:
            continue
        changed.add(key[0])
        db.execute("DELETE FROM detected WHERE appid=? AND ends=? AND cents=?", key)
    for app in changed:
        db.execute("""UPDATE offers AS current SET previous_low=(
            SELECT min(prior.cents) FROM offers AS prior WHERE prior.appid=current.appid
            AND prior.excluded=0 AND prior.first_seen < current.first_seen)
            WHERE current.appid=? AND current.excluded=0""", (app,))
    if changed:
        print("Excluded legacy bundle prices for", len(changed), "games", flush=True)


def observe(db, game, started, *, save=True):
    app = game["appid"]
    cents = round(game["final_price_php"] * 100)
    end = game.get("expiration_date") if game.get("store_status") == "matched" else None
    key = (app, end, cents)
    row = db.execute("SELECT previous_low,first_seen FROM offers WHERE excluded=0 AND appid=? AND ends=? AND cents=?", key).fetchone() if end else None
    prior = db.execute("SELECT cents,ends,first_seen,last_seen FROM detected WHERE appid=?", (app,)).fetchone()
    first = row[1] if row else started
    known_end = end
    if prior and prior[0] == cents:
        old_end = prior[1]
        if old_end == end or not old_end or (not end and datetime.fromisoformat(old_end) > datetime.fromisoformat(started)):
            first = min(first, prior[2])
            known_end = end or old_end
    game["sale_started"] = first
    if save:
        db.execute("INSERT OR REPLACE INTO detected VALUES (?,?,?,?,?)",
                   (app, cents, known_end, first, started))
    if not end:
        return
    # Keep the original comparison across repeated scans of the same sale.
    if row is None:
        previous, = db.execute("SELECT min(cents) FROM offers WHERE excluded=0 AND appid=?", (game["appid"],)).fetchone()
        if save:
            db.execute("""INSERT OR REPLACE INTO offers
                        (appid, ends, cents, first_seen, last_seen, previous_low, packageid)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""", (*key, first, started, previous, game.get("packageid")))
    else:
        previous = row[0]
        if save:
            db.execute("UPDATE offers SET last_seen=max(last_seen, ?), packageid=coalesce(?,packageid) WHERE appid=? AND ends=? AND cents=?",
                       (started, game.get("packageid"), *key))
    game["observed_low_php"] = min(previous, cents) / 100 if previous is not None else cents / 100
    game["observed_low_badge"] = None
    if previous is not None and cents <= previous:
        game["observed_low_badge"] = "new_low" if cents < previous else "matches_low"


def seed(folder):
    with (folder / "sales.json").open(encoding="utf8") as source:
        data = json.load(source)
    if not data["complete"] or data["country"] != "PH":
        raise ValueError("Expected a completed Philippine export")
    with closing(open_history(folder)) as db, db:
        latest = db.execute("SELECT max(last_seen) FROM offers").fetchone()[0]
        if latest and latest > data["started"]:
            raise ValueError("History already contains newer observations")
        for game in data["games"]:
            observe(db, game, data["started"])
        print("Stored offers:", db.execute("SELECT count(*) FROM offers").fetchone()[0])


if __name__ == "__main__":
    seed(Path(__file__).resolve().parent / ".steam-catalog")
