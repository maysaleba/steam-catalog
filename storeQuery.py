"""Steam StoreQuery client and PH sale record conversion."""
from datetime import datetime, timezone
import json

from storeBrowse import enrich

URL = "https://api.steampowered.com/IStoreQueryService/Query/v1/"
FIELDS = dict(include_all_purchase_options=True, include_assets=True, include_basic_info=True, include_screenshots=True,
              include_release=True, include_platforms=True, include_tag_count=20, include_reviews=True)


def query(session, start, count, sort=1, fields=None, **filters):
    payload = dict(query_name="PH_Sale", context=dict(country_code="PH", language="english"),
                   query=dict(start=start, count=count, sort=sort, filters=dict(
                       type_filters=dict(include_games=True),
                       price_filters=dict(min_discount_percent=1, exclude_free_items=True), **filters)),
                   data_request=FIELDS if fields is None else fields)
    response = session.get(URL, params={"input_json": json.dumps(payload, separators=(",", ":"))}, timeout=60)
    response.raise_for_status()
    return response.json()["response"]


def validate(page, start, count):
    meta = page["metadata"]
    total = meta["total_matching_records"]
    ids = [x["appid"] for x in page["ids"]]
    if meta["start"] != start or not ids or len(ids) > count or meta["count"] != len(ids):
        raise ValueError(f"Unexpected page at {start}: {meta}, {len(ids)} IDs")
    if [x["id"] for x in page["store_items"]] != ids:
        raise ValueError(f"Item IDs differ at {start}")
    return total, ids


def standalone(offer):
    return not offer.get("bundleid") and int(offer.get("included_game_count") or 0) <= 1


def normalize(item, rank, excluded=None):
    best = item.get("best_purchase_option") or {}
    offer = best
    if not standalone(best):
        packages = [o for o in item.get("purchase_options", []) if o.get("packageid") and standalone(o)]
        # Steam lists the base package before alternate editions. Do not substitute
        # a discounted deluxe edition if the base package is at regular price.
        offer = packages[0] if packages else {}
        if excluded is not None and item.get("appid") and item.get("success") == 1:
            old = int(best.get("final_price_in_cents") or 0)
            ends = [int(d["discount_end_date"]) for d in best.get("active_discounts", [])
                    if int(d.get("discount_end_date") or 0) > 0]
            if old and ends and all(int(o.get("final_price_in_cents") or 0) != old for o in packages):
                excluded.append((str(item["appid"]), datetime.fromtimestamp(min(ends), timezone.utc).isoformat(), old))
    cents = int(offer.get("final_price_in_cents") or 0)
    discount = offer.get("discount_pct") or 0
    if (item.get("success") != 1 or not item.get("visible") or item.get("type") != 0
            or not item.get("appid") or cents <= 0 or not 0 < discount <= 100):
        return None
    app = str(item["appid"])
    reviews = item.get("reviews", {})
    summary = reviews.get("summary_language_specific") or reviews.get("summary_filtered") or {}
    release = item.get("release", {}).get("steam_release_date")
    game = dict(appid=app, steam_rank=rank, title=item["name"],
                url=f"https://store.steampowered.com/app/{app}/",
                discount=discount, original_price=offer.get("formatted_original_price", ""),
                final_price_php=cents/100, tag_ids=item.get("tagids", []),
                release_date=datetime.fromtimestamp(release, timezone.utc).strftime("%d %b, %Y") if release else "",
                review_percent=summary.get("percent_positive", 0), review_count=summary.get("review_count", 0))
    game["packageid"] = offer.get("packageid")
    return enrich(game, {**item, "best_purchase_option": offer})


