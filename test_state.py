import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox
from nacl.utils import random

from catalogState import TABLES, restore, save


class BackupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.snapshot = self.root / "state.enc"
        self.target = self.root / "restore"
        self.box = SecretBox(random(SecretBox.KEY_SIZE))
        for name, table in TABLES.items():
            with closing(sqlite3.connect(self.root / name)) as db, db:
                db.execute(f"CREATE TABLE {table}(appid TEXT)")
                db.execute(f"INSERT INTO {table} VALUES ('123')")
        save(self.root, self.snapshot, self.box)

    def test_roundtrip_without_overwrite(self):
        restore(self.target, self.snapshot, self.box)
        for name in TABLES:
            self.assertEqual((self.root/name).read_bytes(), (self.target/name).read_bytes())
        with self.assertRaises(FileExistsError):
            restore(self.target, self.snapshot, self.box)

    def test_damaged_snapshot_is_rejected(self):
        raw = self.snapshot.read_bytes()
        self.snapshot.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        with self.assertRaises(CryptoError):
            restore(self.target, self.snapshot, self.box)
        self.assertFalse(list(self.target.glob("*.sqlite")))

    def test_backup_with_optional_popularity(self):
        from popularity import save as store, load
        store(self.root, {"42": 3})
        newer = self.root / "updated.enc"
        save(self.root, newer, self.box)
        restore(self.target, newer, self.box)
        self.assertEqual(load(self.target), {"42":3})
