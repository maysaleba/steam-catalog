"""Private rolling GA4 view counts for Steam detail pages."""
import json
import os
from pathlib import Path
import re
import sqlite3
from collections import Counter
from contextlib import closing
from time import time

ROOT = Path(__file__).resolve().parent / ".steam-catalog"
PATH = r"/steam/games/([0-9]+)/?"
REPORT = "https://analyticsdata.googleapis.com/v1beta/properties/272381607:runReport"


def fetch_counts(session):
    counts = Counter()
    offset = 0
    while True:
        body = {
            "dateRanges": [{"startDate": "yesterday", "endDate": "today"}],
            "dimensions": [{"name": "pagePath"}],
            "metrics": [{"name": "screenPageViews"}],
            "dimensionFilter": {"filter": {"fieldName": "pagePath", "stringFilter": {
                "matchType": "BEGINS_WITH", "value": "/steam/games/", "caseSensitive": True}}},
            "orderBys": [{"dimension": {"dimensionName": "pagePath"}}],
            "offset": str(offset), "limit": "10000",
        }
        response = session.post(REPORT, json=body, timeout=30)
        response.raise_for_status()
        data = response.json()
        rows = data.get("rows", [])
        for row in rows:
            match = re.fullmatch(PATH, row["dimensionValues"][0]["value"])
            if match:
                counts[str(int(match[1]))] += int(row["metricValues"][0]["value"])
        offset += len(rows)
        if offset >= int(data.get("rowCount", 0)):
            return counts
        if not rows:
            raise ValueError("Incomplete GA4 report")


def save(folder, counts):
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "popularity.sqlite")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS views(appid TEXT PRIMARY KEY, page_views INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS report(id INTEGER PRIMARY KEY, fetched_at INTEGER)")
        db.execute("DELETE FROM views")
        db.executemany("INSERT INTO views VALUES (?,?)", counts.items())
        db.execute("INSERT OR REPLACE INTO report VALUES (1,?)", (int(time()),))


def load(folder):
    path = folder / "popularity.sqlite"
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT fetched_at FROM report WHERE id=1").fetchone()
        if not row or time() - row[0] > 86400:
            return {}
        return dict(db.execute("SELECT appid,page_views FROM views WHERE page_views > 0"))


def refresh():
    from google.oauth2.service_account import Credentials
    from google.auth.transport.requests import AuthorizedSession
    raw = os.getenv("GA_SERVICE_ACCOUNT_JSON")
    if raw:
        info = json.loads(raw)
    else:
        path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        if not path:
            print("GA4 disabled. Using recent cache or Steam rank.")
            return
        info = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    credentials = Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/analytics.readonly"])
    with AuthorizedSession(credentials) as session:
        counts = fetch_counts(session)
    save(ROOT, counts)
    print("Updated Steam GA4 popularity for", len(counts), "App IDs")


if __name__ == "__main__":
    try:
        refresh()
    except Exception as exc:
        response = getattr(exc, "response", None)
        print("GA4 report failed:", type(exc).__name__, getattr(response, "status_code", ""))
        raise SystemExit(1) from None
