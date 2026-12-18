"""Offline playtime lookup from the filtered HowLongToBeat dataset."""
import argparse
import csv
import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parent / ".steam-catalog"


def normalize(title):
    text = unicodedata.normalize("NFC", title).casefold().replace("&", " and ")
    text = re.sub(r"[™®©'’`]", "", text)
    return " ".join(re.findall(r"[^\W_]+|[+#]", text))


def hours(value):
    if not value or value.strip().lower() in ("", "nan", "none", "null"):
        return None
    number = Decimal(value)
    if number > 0:
        return max(1, int(number.to_integral_value(rounding=ROUND_HALF_UP)))


def refresh(db, source):
    def rows():
        with source.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                name = normalize(row["name"])
                if name and row["type"] not in ("omit", "delay", "hack", "mod", "dlc/expansion"):
                    yield (row["id"], name, hours(row["main_story"]),
                           hours(row["main_plus_sides"]), hours(row["completionist"]))
    with db:
        db.execute("DELETE FROM titles")
        db.executemany("INSERT INTO titles VALUES (?,?,?,?,?)", rows())


def build(db, data, source=None):
    if not data["complete"] or data["country"] != "PH":
        raise ValueError("Expected a complete PH snapshot")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS titles(id TEXT PRIMARY KEY, name TEXT, MainStory INTEGER,
                                         MainExtra INTEGER, Completionist INTEGER);
        CREATE TABLE IF NOT EXISTS playtimes(appid TEXT PRIMARY KEY, hltb_id TEXT,
                                             MainStory INTEGER, MainExtra INTEGER, Completionist INTEGER);
    """)
    if source:
        refresh(db, source)
    lookup = {}
    for uid, name, *times in db.execute("SELECT * FROM titles"):
        lookup[name] = None if name in lookup else (uid, *times)
    if not lookup:
        raise ValueError("Provide a populated dataset with --import-csv")
    with db:
        db.execute("DELETE FROM playtimes")
        for game in data["games"]:
            match = lookup.get(normalize(game["title"]))
            if match and any(match[1:]):
                db.execute("INSERT INTO playtimes VALUES (?,?,?,?,?)", (game["appid"], *match))
    print("Games with playtimes:", db.execute("SELECT count(*) FROM playtimes").fetchone()[0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--import-csv", type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(ROOT / "hltb.sqlite")) as db:
        build(db, json.loads((ROOT / "sales.json").read_text(encoding="utf8")), args.import_csv)
