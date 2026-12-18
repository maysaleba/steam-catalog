"""Authenticated backup of the durable SQLite databases. Run between crawls."""
import argparse
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from nacl.secret import SecretBox
from nacl.encoding import Base64Encoder

ROOT = Path(__file__).resolve().parent / ".steam-catalog"
TABLES = {"games.sqlite": "games", "prices-ph.sqlite": "offers",
          "hltb.sqlite": "titles", "itad-ph.sqlite": "mappings"}


def tables_with_popularity():
    return {**TABLES, "popularity.sqlite": "report"}


def check(path, table):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError(f"Damaged database: {path.name}")
        if not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise ValueError(f"Empty database: {path.name}")


def save(folder, destination, box):
    buf = BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED, compresslevel=3) as data:
        tables = tables_with_popularity() if (folder / "popularity.sqlite").exists() else TABLES
        for name, table in tables.items():
            source = folder / name
            check(source, table)
            if any(Path(str(source)+suffix).exists() for suffix in ("-wal", "-journal")):
                raise ValueError("Close SQLite writers before backing up")
            data.write(source, name)
    with destination.open("xb") as output:
        output.write(box.encrypt(buf.getvalue()))


def restore(folder, source, box):
    folder.mkdir(exist_ok=True, parents=True)
    if any((folder/name).exists() for name in tables_with_popularity()):
        raise FileExistsError("Restore requires a clean directory")
    with TemporaryDirectory(dir=folder) as temp:
        with ZipFile(BytesIO(box.decrypt(source.read_bytes()))) as data:
            # Older backups predate Analytics and contain only the original four files.
            tables = tables_with_popularity() if "popularity.sqlite" in data.namelist() else TABLES
            if sorted(data.namelist()) != sorted(tables):
                raise ValueError("Unexpected database set")
            for name, table in tables.items():
                path = Path(temp)/name
                path.write_bytes(data.read(name))
                check(path, table)
        for name in tables:
            (Path(temp)/name).rename(folder/name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["save", "restore"])
    parser.add_argument("file", type=Path)
    parser.add_argument("--folder", type=Path, default=ROOT)
    args = parser.parse_args()
    box = SecretBox(os.environ["CATALOG_STATE_KEY"].encode(), encoder=Base64Encoder)
    (save if args.action == "save" else restore)(args.folder, args.file, box)
