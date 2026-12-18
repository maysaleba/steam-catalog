"""Isolated PH StoreQuery experiment. Never writes production catalog files."""
import argparse
import gzip
import json
import time
from pathlib import Path

import requests

from storeQuery import query, validate

ROOT = Path(__file__).resolve().parent / ".steam-catalog" / "storequery-poc"


def collect(session, folder, count, sort, excluded=None):
    started = time.monotonic()
    folder.mkdir(parents=True, exist_ok=False)
    filters = dict(content_descriptors_excluded=excluded) if excluded else {}
    totals, seen = [], set()
    start = 0
    while not totals or start < totals[-1]:
        if start:
            time.sleep(1)
        for attempt in range(4):
            try:
                page = query(session, start, count, sort, **filters)
                total, ids = validate(page, start, count)
                break
            except (requests.RequestException, ValueError, KeyError) as exc:
                response = getattr(exc, "response", None)
                if attempt == 3 or (response is not None and response.status_code in (400,401,403,429)):
                    raise
                print("Retry", start, str(exc)[:100], flush=True)
                time.sleep(2 ** (attempt+1))
        if seen.issuperset(ids):
            raise ValueError(f"Repeated page at {start}")
        seen.update(ids)
        totals.append(total)
        with gzip.open(folder / f"{start:07}.json.gz", "wt", encoding="utf8", compresslevel=1) as out:
            json.dump(page, out, ensure_ascii=False, separators=(",", ":"))
        start += len(ids)
        print(start, total, len(seen), round(time.monotonic()-started, 1), flush=True)
    stats = dict(sort=sort, excluded=excluded or [], requested=count, pages=len(totals), scanned=start, unique=len(seen),
                 min_total=min(totals), max_total=max(totals), seconds=round(time.monotonic()-started, 2))
    (folder / "run.json").write_text(json.dumps(stats, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--sort", type=int, default=1)
    parser.add_argument("--exclude", type=int, nargs="+", help="Content descriptor IDs")
    args = parser.parse_args()
    if not 1 <= args.count <= 2000:
        parser.error("Use a count between 1 and 2000")
    with requests.Session() as session:
        collect(session, ROOT / time.strftime("%Y%m%d-%H%M%S"), args.count, args.sort, args.exclude)
