"""Shared Steam StoreBrowse client for the PH catalog and field probes."""
import json
from datetime import datetime, timezone
from html import unescape

from steamGenres import derive_genres

URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
RATINGS = {0: "Unknown", 1: "Unsupported", 2: "Playable", 3: "Verified"}


def fetch_batch(session, ids, *, strict=True):
    if not 1 <= len(ids) <= 100:
        raise ValueError("Use 1 to 100 app IDs per test")
    payload = {
        "ids": [{"appid": int(appid)} for appid in ids],
        "context": {"country_code": "PH", "language": "english"},
        "data_request": {
            "include_assets": True, "include_basic_info": True,
            "include_screenshots": True, "include_release": True,
            "include_platforms": True, "include_tag_count": 20,
        },
    }
    response = session.get(URL, params={"input_json": json.dumps(payload, separators=(",", ":"))},
                           timeout=45)
    response.raise_for_status()
    items = response.json()["response"].get("store_items", [])
    by_id = {str(item["id"]): item for item in items if item.get("success") == 1}
    if not by_id or (strict and (len(items) != len(ids) or set(by_id) != set(ids))):
        raise ValueError(f"Requested {len(ids)}, received {len(items)}; missing or failed {set(ids) - set(by_id)}")
    return by_id


def extract(item):
    basic = item.get("basic_info", {})
    assets = item.get("assets", {})
    offer = item.get("best_purchase_option", {})
    screenshots = item.get("screenshots", {})
    shots = screenshots.get("all_ages_screenshots", [])
    mature = screenshots.get("mature_content_screenshots", [])
    deck = item.get("platforms", {}).get("steam_deck_compat_category")
    return {
        "publisher": ", ".join(p["name"] for p in basic.get("publishers", [])),
        "description": basic.get("short_description"),
        "cover": assets.get("library_capsule_2x") or assets.get("library_capsule"),
        # Landscape store art. Newer apps keep assets under a hashed folder, so
        # the path can only be read from the API rather than guessed.
        "landscape": (assets.get("main_capsule_2x") or assets.get("main_capsule")
                      or assets.get("header_2x") or assets.get("header")),
        "release": item.get("release", {}).get("steam_release_date"),
        "deck": RATINGS.get(deck),
        "screenshots": [shot["filename"] for shot in shots if shot.get("filename")],
        "mature_screenshots": [shot["filename"] for shot in mature if shot.get("filename")],
        "tag_ids": item.get("tagids"),
        "genres": derive_genres(item.get("tagids") or []),
        "official_genres": item.get("genres") or basic.get("genres"),
        "cents": int(offer.get("final_price_in_cents", 0)),
        "discount": offer.get("discount_pct"),
        "expiry": [d["discount_end_date"] for d in offer.get("active_discounts", [])
                   if d.get("discount_end_date")],
    }


def enrich(game, item):
    """Keep the search price authoritative. Only pair it with a matching deadline."""
    data = extract(item or {})
    appid = game["appid"]
    tags = data["tag_ids"] or game["tag_ids"]
    cover = data["cover"] or "library_600x900_2x.jpg"
    cdn = "https://shared.fastly.steamstatic.com/store_item_assets/"
    matches = (data["cents"] == round(game["final_price_php"] * 100)
               and data["discount"] == game["discount"])
    dates = [int(value) for value in data["expiry"] if int(value) > 0] if matches else []
    # Website gallery uses public, all-ages assets only.
    screenshots = [cdn + path.replace(".jpg", ".1920x1080.jpg", 1)
                   for path in data["screenshots"][:5]]
    landscape = data["landscape"]
    return {
        **game, "tag_ids": tags, "genres": derive_genres(tags),
        "image_url": f"{cdn}steam/apps/{appid}/{cover}",
        "landscape_url": f"{cdn}steam/apps/{appid}/{landscape}" if landscape else None,
        "short_description": unescape(data["description"] or ""),
        "publisher": data["publisher"], "screenshots": screenshots,
        "steam_deck_status": data["deck"] or "Unknown",
        "expiration_date": datetime.fromtimestamp(min(dates), timezone.utc).isoformat() if dates else None,
        "store_status": "missing" if not item else "matched" if matches else "price_mismatch",
    }
