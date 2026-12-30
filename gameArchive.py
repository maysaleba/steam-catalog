"""Permanent metadata for games seen in completed Philippine Steam crawls."""
import json
import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path

FIELDS = ("title", "url", "image_url", "landscape_url", "short_description", "publisher",
          "release_date", "steam_deck_status", "tag_ids", "genres", "screenshots",
          "review_count", "review_percent", "original_price")
ARRAYS = {"tag_ids", "genres", "screenshots"}
UPSERT = f"""
    INSERT INTO games(appid,first_seen,last_seen,{','.join(FIELDS)})
    VALUES (:appid,:seen,:seen,{','.join(':'+name for name in FIELDS)})
    ON CONFLICT(appid) DO UPDATE SET last_seen=excluded.last_seen,
    {','.join(name+'=excluded.'+name for name in FIELDS)}
"""


@contextmanager
def archive(folder, started):
    with closing(sqlite3.connect(folder / "games.sqlite")) as db, db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS games(
                appid TEXT PRIMARY KEY, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
                title TEXT NOT NULL, url TEXT, image_url TEXT, landscape_url TEXT, short_description TEXT,
                publisher TEXT, release_date TEXT, steam_deck_status TEXT,
                tag_ids TEXT, genres TEXT, screenshots TEXT,
                review_count INTEGER, review_percent INTEGER, original_price TEXT
            );
            CREATE INDEX IF NOT EXISTS seen ON games(last_seen);
            CREATE VIEW IF NOT EXISTS inventory AS
                SELECT *, last_seen=(SELECT max(last_seen) FROM games) AS in_latest_sale
                FROM games;
        """)
        columns = {row[1] for row in db.execute("PRAGMA table_info(games)")}
        if "landscape_url" not in columns:
            db.execute("ALTER TABLE games ADD COLUMN landscape_url TEXT")
        if "original_price" not in columns:
            db.execute("ALTER TABLE games ADD COLUMN original_price TEXT")
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute("SELECT max(last_seen) FROM games").fetchone()[0]
        if latest and latest > started:
            raise ValueError("Cannot replace newer game metadata with an older crawl")
        yield db


def remember(db, game, started):
    """Fill gaps from the last known metadata without copying offer information."""
    old = db.execute("SELECT * FROM games WHERE appid=?", (game["appid"],)).fetchone()
    values = {"appid": game["appid"], "seen": started}
    missing = game.get("store_status") == "missing"
    for name in FIELDS:
        value = game.get(name)
        gap = not value
        if name in ("review_count", "review_percent"):
            gap = not game.get("review_count")
        elif name == "steam_deck_status":
            gap = gap or value == "Unknown"
        elif missing and name in ("image_url", "genres", "tag_ids"):
            gap = True
        if gap and old and old[name] is not None:
            cached = json.loads(old[name]) if name in ARRAYS else old[name]
            if cached or cached == 0:
                value = game[name] = cached
        values[name] = json.dumps(value or [], separators=(",", ":")) if name in ARRAYS else value
    db.execute(UPSERT, values)


def seed(folder):
    data = json.loads((folder / "sales.json").read_text(encoding="utf8"))
    games = data["games"]
    if (not data["complete"] or data["country"] != "PH" or not games
            or len(games) != data["count"] or len({g["appid"] for g in games}) != len(games)):
        raise ValueError("Expected a complete PH snapshot with unique App IDs")
    with archive(folder, data["started"]) as db:
        for game in games:
            remember(db, game, data["started"])
        print("Archived games:", db.execute("SELECT count(*) FROM games").fetchone()[0])


if __name__ == "__main__":
    seed(Path(__file__).resolve().parent / ".steam-catalog")
