"""Build the self-contained Steam PH website database from a complete snapshot."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from reportCatalog import summarize

ROOT = Path(__file__).resolve().parent / ".steam-catalog"

ASSETS = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/"

SCHEMA = f"""
PRAGMA page_size=8192;
PRAGMA user_version=1;
CREATE TABLE snapshot(started TEXT, generated TEXT, country TEXT, currency TEXT, count INTEGER);
CREATE TABLE games(
    steam_rank INTEGER PRIMARY KEY, appid TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
    image_url TEXT, landscape_url TEXT, publisher TEXT, release_date TEXT,
    review_count INTEGER, review_percent INTEGER,
    steam_deck_status TEXT, genres TEXT, discount INTEGER, original_price TEXT,
    final_price_php REAL, expiration_date TEXT, low_php REAL, low_status TEXT, low_source TEXT,
    sale_started TEXT
);
CREATE TABLE details(steam_rank INTEGER PRIMARY KEY REFERENCES games, url TEXT,
    short_description TEXT, screenshot_paths TEXT, MainStory INTEGER, MainExtra INTEGER, Completionist INTEGER);
CREATE TABLE genres(genre TEXT, steam_rank INTEGER REFERENCES games,
    PRIMARY KEY(genre,steam_rank)) WITHOUT ROWID;
CREATE VIEW game_details AS SELECT games.*,url,short_description,
    replace(screenshot_paths, '"@/', '"{ASSETS}' || appid || '/') AS screenshots,MainStory,MainExtra,Completionist
    FROM games JOIN details USING(steam_rank);
"""
INDEXES = """
CREATE INDEX price ON games(final_price_php);
CREATE INDEX deck ON games(steam_deck_status);
CREATE INDEX badge ON games(low_status) WHERE low_status IS NOT NULL;
CREATE INDEX title ON games(title COLLATE NOCASE);
CREATE INDEX latest ON games(sale_started DESC,steam_rank);
CREATE INDEX expiry ON games(expiration_date);
"""


def read_rows(path, query, params=()):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return {key: values for key, *values in db.execute(query, params)}


def pack_screenshots(game, app):
    urls = game.get("screenshots") or []
    if isinstance(urls, str):
        urls = json.loads(urls)
    if any(url.startswith("@/") for url in urls):
        raise ValueError("Expected absolute screenshot URLs")
    return json.dumps(urls, separators=(",", ":")).replace('"' + ASSETS + app + '/', '"@/')


def json_list(value):
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def load_archive_rows(folder, skip_apps):
    """Games seen in earlier crawls that are no longer on sale; website rows
    carry metadata only so their pages stay reachable in the no-deal state."""
    archive = folder / "games.sqlite"
    if not archive.exists():
        return []
    with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute("SELECT * FROM games ORDER BY appid")]
    return [row for row in rows if str(row["appid"]) not in skip_apps]


def build(folder=ROOT):
    data = json.loads((folder / "sales.json").read_text(encoding="utf8"))
    if not data["complete"] or not data["count"] or data["country"] != "PH":
        raise ValueError("A complete PH snapshot is required")
    summarize(data)
    prices = read_rows(folder / "itad-ph.sqlite",
        "SELECT appid,low_php,badge,source FROM prices WHERE snapshot=?", (data["started"],))
    if prices.keys() != {g["appid"] for g in data["games"]}:
        raise ValueError("Refresh prices with python itad.py for this snapshot")
    detected = read_rows(folder / "prices-ph.sqlite",
        "SELECT appid,first_seen FROM detected WHERE last_seen=?", (data["started"],))
    if detected.keys() != prices.keys():
        raise ValueError("Seed detections with python priceHistory.py for this snapshot")
    times = read_rows(folder / "hltb.sqlite",
        "SELECT appid,MainStory,MainExtra,Completionist FROM playtimes")
    output = folder / "steam.sqlite"
    with TemporaryDirectory(dir=folder) as temp:
        path = Path(temp) / output.name
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(SCHEMA)
            db.execute("INSERT INTO snapshot VALUES (?,?,?,?,?)",
                       (data["started"], data["generated"], "PH", "PHP", data["count"]))
            for g in data["games"]:
                app, rank = g["appid"], g["steam_rank"]
                genres = list(dict.fromkeys(g.get("genres") or []))
                db.execute("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rank, app, g["title"], g.get("image_url"), g.get("landscape_url"),
                     g.get("publisher"), g.get("release_date"),
                     g["review_count"], g.get("review_percent"), g["steam_deck_status"], json.dumps(genres),
                     g["discount"], g.get("original_price"), g["final_price_php"], g.get("expiration_date"),
                     *prices[app], detected[app][0]))
                db.execute("INSERT INTO details VALUES (?,?,?,?,?,?,?)",
                    (rank, g.get("url"), g.get("short_description"), pack_screenshots(g, app),
                     *times.get(app, (None, None, None))))
                db.executemany("INSERT INTO genres VALUES (?,?)", ((name, rank) for name in genres))
            # Archived games (seen in earlier crawls, not on sale now): metadata
            # only, with sale columns NULL so the website shows the default
            # no-deal page. The archived regular price stays so that page can
            # still show what the game normally costs.
            archive_rows = load_archive_rows(folder, {str(g["appid"]) for g in data["games"]})
            next_rank = max((g["steam_rank"] for g in data["games"]), default=0)
            for g in archive_rows:
                next_rank += 1
                app = str(g["appid"])
                genres = list(dict.fromkeys(json_list(g.get("genres"))))
                db.execute("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (next_rank, app, g["title"], g.get("image_url"), g.get("landscape_url"),
                     g.get("publisher"), g.get("release_date"),
                     g.get("review_count"), g.get("review_percent"), g.get("steam_deck_status"), json.dumps(genres),
                     None, g.get("original_price"), None, None, None, None, None, None))
                db.execute("INSERT INTO details VALUES (?,?,?,?,?,?,?)",
                    (next_rank, g.get("url"), g.get("short_description"),
                     pack_screenshots(g, app), *times.get(app, (None, None, None))))
                db.executemany("INSERT INTO genres VALUES (?,?)", ((name, next_rank) for name in genres))
            db.executescript(INDEXES)
            on_sale = db.execute(
                "SELECT count(*) FROM games WHERE final_price_php IS NOT NULL").fetchone()[0]
            if (db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                    or db.execute("PRAGMA foreign_key_check").fetchone()
                    or on_sale != data["count"]):
                raise ValueError("Invalid website database")
            archive_count = db.execute(
                "SELECT count(*) FROM games WHERE final_price_php IS NULL").fetchone()[0]
        path.replace(output)
    print(output, data["count"], "games (" + str(archive_count) + " archived pages),",
          output.stat().st_size, "bytes")


if __name__ == "__main__":
    from exportSteam import export
    build()
    export(ROOT / "steam.sqlite", ROOT.parent / "output/steam-data")
