import sqlite3
import unittest
from hltb import build, normalize, hours


class PlaytimeTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize("A & B™"), normalize("A and B"))
        self.assertNotEqual(normalize("Game+"), normalize("Game"))
        self.assertNotEqual(normalize("猫"), normalize("犬"))
        self.assertEqual([hours(x) for x in ("", "0", ".3", "2.5")], [None, None, 1, 3])

    def test_ambiguous_and_empty(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE titles(id,name,a,b,c)")
        db.executemany("INSERT INTO titles VALUES (?,?,?,?,?)",
                       [(1,"a",2,None,None),(2,"a",4,None,None),(3,"b",None,None,None),(4,"c",5,None,None)])
        build(db, dict(complete=True, country="PH", games=[dict(appid=x,title=x) for x in "abc"]))
        self.assertEqual(db.execute("SELECT appid,MainStory FROM playtimes").fetchall(), [("c",5)])
