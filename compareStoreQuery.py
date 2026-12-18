"""Compare a completed StoreQuery run with the last PH export and live Steam samples."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import time

import requests

from probeStoreQuery import ROOT
from storeQuery import normalize, query, validate
from legacySearch import fetch_page
from storeBrowse import extract, fetch_batch


def compare(folder, baseline):
    stats = json.loads((folder / "run.json").read_text())
    old = {g["appid"]: g for g in json.loads(baseline.read_text(encoding="utf8"))["games"]}
    seen, eligible, filtered = set(), set(), set()
    counts = Counter()
    missing = Counter()
    examples = []
    pos = 0
    for path in sorted(folder.glob("*.json.gz")):
        with gzip.open(path, "rt", encoding="utf8") as src:
            page = json.load(src)
        validate(page, pos, stats["requested"])
        for item in page["store_items"]:
            pos += 1
            app = str(item["id"])
            if app in seen:
                continue
            seen.add(app)
            game = normalize(item, pos)
            if not game:
                counts["rejected"] += 1
                continue
            eligible.add(app)
            descriptors = set(item.get("content_descriptorids", []))
            if 3 in descriptors:
                counts["descriptor_3"] += 1
            if 4 in descriptors:
                counts["descriptor_4"] += 1
            if descriptors.intersection({3, 4}):
                counts["excluded_also_in_baseline"] += int(app in old)
                continue
            filtered.add(app)
            if len(examples) < 100:
                examples.append(game)
            for name in ("publisher", "screenshots", "expiration_date", "short_description", "genres", "original_price"):
                if not game.get(name):
                    missing[name] += 1
            if app in old:
                for name in ("final_price_php", "discount", "expiration_date", "image_url", "steam_deck_status"):
                    if game[name] != old[app].get(name):
                        counts["changed_" + name] += 1
    if pos != stats["scanned"] or len(seen) != stats["unique"]:
        raise ValueError("Incomplete saved scan")
    result = dict(run=stats, duplicates=pos-len(seen), baseline=len(old), eligible=len(eligible),
                  after_excluding_3_4=len(filtered), overlap=len(filtered & old.keys()),
                  absent_from_raw=len(old.keys()-seen), absent_after_filter=len(old.keys()-filtered),
                  extra_after_filter=len(filtered-old.keys()), counts=dict(counts), missing=dict(missing))
    (folder/"sample.json").write_text(json.dumps(examples, ensure_ascii=False), encoding="utf8")
    (folder/"comparison.json").write_text(json.dumps(result, indent=2))
    for name, ids in [("missing", old.keys()-filtered), ("extra", filtered-old.keys())]:
        (folder/f"{name}-ids.json").write_text(json.dumps(sorted(ids)))
    return result


def check_missing(session, folder, limit=100):
    """Verify previous discounts missed by discovery, without restoring stale offers."""
    ids = json.loads((folder / "missing-ids.json").read_text())
    if len(ids) > limit:
        raise ValueError("Investigate unexpected coverage loss before making additional calls")
    recovered = []
    if ids:
        items = fetch_batch(session, ids, strict=False)
        for app in ids:
            item = items.get(app)
            if not item or set(item.get("content_descriptorids", [])).intersection({3,4}):
                continue
            game = normalize(item, None)
            if game and game["appid"] == app and game["expiration_date"]:
                recovered.append(game)
    (folder / "recovered.json").write_text(json.dumps(recovered), encoding="utf8")
    return len(recovered)


def live_sample(session):
    total, _, games = fetch_page(session, 0)
    legacy = {g["appid"]:g for g in games}
    time.sleep(1)
    browse = fetch_batch(session, list(legacy), strict=False)
    result = dict(search_total=total, eligible=len(games), sorts={})
    for sort in (0, 1, 10, 11, 12):
        time.sleep(1)
        page = query(session, 0, 100, sort, content_descriptors_excluded=[3,4])
        count, _ = validate(page, 0, 100)
        items = {str(i["id"]):i for i in page["store_items"]}
        common = items.keys() & legacy.keys()
        diffs = Counter()
        for app in common:
            a = extract(items[app])
            if app in browse:
                b = extract(browse[app])
                diffs.update(k for k in a if a[k] != b[k])
        result["sorts"][sort] = dict(total=count, overlap=len(common),
            same_position=sum(x==y for x,y in zip(items, legacy)),
            matching_prices=sum(round(legacy[k]["final_price_php"]*100)==extract(items[k])["cents"] for k in common),
            browse_pairs=len(common & browse.keys()), browse_differences=dict(diffs))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    print(compare(args.folder, ROOT.parent / "sales.json"))
    if args.live:
        with requests.Session() as session:
            sample = live_sample(session)
            time.sleep(1)
            sample["recovered"] = check_missing(session, args.folder)
        (args.folder/"live.json").write_text(json.dumps(sample, indent=2))
        print(sample)
