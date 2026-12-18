"""Search baseline only for optional comparison scripts."""
import re
import time
import requests
from bs4 import BeautifulSoup

from scrapeSteamCatalog import retry_delay
from steamGenres import derive_genres

BASE_URL = "https://store.steampowered.com/search/results/"
COUNTRY = "PH"
LANGUAGE = "english"

PAGE_SIZE = 100


def parse_game(row):
    url = row.get("href", "").partition("?")[0]
    match = re.search(r"/app/(\d+)/", url)
    if not match or row.get("data-ds-appid", "").strip() != match[1]:
        return None
    price = row.select_one(".discount_block")
    if not price:
        return None
    discount = int(price.get("data-discount") or 0)
    cents = int(price.get("data-price-final") or 0)
    if discount <= 0 or cents <= 0:
        return None

    def text(selector):
        node = row.select_one(selector)
        return node.get_text(strip=True) if node else ""

    review = row.select_one(".search_review_summary")
    tooltip = review.get("data-tooltip-html", "") if review else ""
    tooltip = re.sub(r"<.*?>", " ", tooltip)
    percent = re.search(r"(\d+)%", tooltip)
    count = re.search(r"([\d,]+)\s+user reviews", tooltip)
    tag_ids = [int(tag) for tag in re.findall(r"[0-9]+", row.get("data-ds-tagids", ""))]
    return {
        "tag_ids": tag_ids, "genres": derive_genres(tag_ids),
        "appid": match[1], "title": text(".title"), "url": url,
        "discount": discount, "original_price": text(".discount_original_price"),
        "final_price_php": cents / 100, "release_date": text(".search_released"),
        "review_percent": int(percent[1]) if percent else 0,
        "review_count": int(count[1].replace(",", "")) if count else 0,
    }


def fetch_page(session, start):
    params = dict(specials=1, category1=998, count=PAGE_SIZE,
                  start=start, infinite=1, cc=COUNTRY, l=LANGUAGE)
    for attempt in range(5):
        response = None
        try:
            response = session.get(BASE_URL, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()
            if not data.get("success") or int(data.get("start", -1)) != start:
                raise ValueError("Steam returned an unsuccessful or misaligned page")
            total = int(data["total_count"])
            soup = BeautifulSoup(data["results_html"], "html.parser")
            rows = soup.select("a.search_result_row")
            if not rows or len(rows) < min(PAGE_SIZE, total - start):
                raise ValueError(f"Short page: {len(rows)} rows at {start} of {total}")
            if total <= start or len(rows) > PAGE_SIZE:
                raise ValueError("Unexpected Steam page size or total")
            keys = [r.get("href", "").partition("?")[0] for r in rows]
            games = []
            for rank, row in enumerate(rows, start + 1):
                game = parse_game(row)
                if game:
                    games.append({**game, "steam_rank": rank})
            return total, keys, games
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            if response is not None and 400 <= response.status_code < 500 and response.status_code not in (408, 429):
                raise
            if attempt == 4:
                raise
            delay = retry_delay(response, attempt)
            print(f"Offset {start}: {exc}. Retrying in {delay:.0f}s", flush=True)
            time.sleep(delay)


