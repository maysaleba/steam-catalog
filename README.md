# Steam catalog

This standalone collector reads Philippine Steam sale listings from IStoreQueryService/Query/v1 in sort order 11. GitHub Actions publishes the generated data independently of the React website. Use Python 3.11 or later.

## Refreshing the catalog

The workflow runs only through workflow_dispatch on main. Use Run workflow
in GitHub Actions or trigger publish-data.yml through the GitHub API with
ref set to main. Configure all refresh times in the external scheduler.

The workflow restores the latest encrypted backup, collects the PH catalog,
updates local prices and playtimes, verifies the static files, saves a new
backup and deploys only output/steam-data to Pages. No website build is needed.
A failed collection leaves the last deployment in place. ITAD_API_KEY is
optional. Without it the workflow uses local and cached price history. When
configured, online enrichment is limited to 500 eligible games and three minutes per run.
Unchecked games come first, then the oldest due checks, with Steam rank
breaking ties. Completed batches are saved in itad-ph.sqlite. Empty PH
results wait a day and missing mappings wait seven days before retrying. A timeout falls back to cached prices.

## Steam Popular ranking

The workflow reads GA_SERVICE_ACCOUNT_JSON from Actions secrets. For local runs,
point GOOGLE_APPLICATION_CREDENTIALS at a service account file with GA4 read
access and run python popularity.py before python buildWebsite.py. The report
uses screenPageViews for /steam/games/{appid} paths from yesterday through
today in the property time zone. The private popularity.sqlite cache is replaced
on a successful fetch, including empty reports. On failure it remains usable for
24 hours, then the site falls back to native Steam order.

Only viewed games receive a public popular_rank. Steam rank breaks ties and
orders the remaining listings. The preview follows Popular while the full file
retains Steam order. No raw counts or credentials are included in the export.

## Database recovery

The Actions variable STATE_RELEASE_ID identifies a draft release. Keep it in
draft. It holds the seed and up to seven rolling encrypted snapshots of
games.sqlite, prices-ph.sqlite, hltb.sqlite, itad-ph.sqlite and, once populated, popularity.sqlite. Each contains
the accumulated data. Keep an independent copy of the seed and the base64
32-byte CATALOG_STATE_KEY in secure storage. Never commit the key. Back up
the latest encrypted release asset separately for longer retention.

To recover, download a valid asset with repository write access, install the
requirements, set CATALOG_STATE_KEY in the environment and run the following
in a clean workspace.

    python catalogState.py restore state.enc --folder .steam-catalog

Restore rejects existing databases, damaged backups and incorrect keys.
To seed another instance, close local writers, set a fresh random key and run
python catalogState.py save seed.enc. Upload that encrypted file as state-seed.enc
to a draft release and configure the Actions secret and release ID before
running the workflow. The website reads /steam-catalog/steam-data on the site
domain by default. Its REACT_APP_STEAM_DATA_URL can point at another host.

## Local collection

```powershell
python -m pip install -r requirements.txt
python -B -X utf8 scrapeSteamCatalog.py
python -B -X utf8 reportCatalog.py
```

Each page requests up to 1,000 results with prices, metadata and deadlines in one call.
The PH query selects discounted games, excludes free items and skips content descriptors
3 and 4. Production uses StoreQuery alone for Steam. It performs no reconciliation.
StoreQuery sort 11 approximates Steam Search popularity and can differ in ordering.
The legacy Search client is used only by manual comparison tools. Use one writer at a time.

Use `--max-pages 5` to pause after five additional pages. Run again without the flag to resume. A checkpoint older than six hours requires `--restart`, which discards incomplete progress. An existing complete JSON export stays in place until the next completed pass replaces it.

## Permanent game metadata

Keep .steam-catalog/games.sqlite alongside prices-ph.sqlite when moving machines
or restoring a CI run. Back up both after the writer closes. These databases are
ignored by Git. Run python -B gameArchive.py once to import an existing completed
sales.json. Future completed crawls update the archive automatically. Paused
previews and --restart leave it intact.

The games table keeps one row per Steam App ID with the latest known metadata,
including cover and screenshot URLs, first_seen and last_seen. The inventory
view adds in_latest_sale, which indicates membership in the last completed scan.
Absence may also reflect a missed search result. No earlier metadata versions or
image files are stored. StoreQuery checks current offers every run. Cached
metadata fills gaps on returning games. Only current query results enter the
website export, and prices and deadlines never come from this archive.

## Local files

The ignored `.steam-catalog` directory holds the following files.

- `storequery.sqlite` contains the current working inventory and checkpoint. Preserve this file between interrupted runs. Old ranked.sqlite and progress.sqlite checkpoints are separate and never resumed.
- `preview.json` is a partial export at 1,000, 5,000 and each 10,000 raw rows, or on a requested pause. Check the started timestamp before relying on it.
- `sales.json` is the most recent complete pass. Use `python -B -X utf8 reportCatalog.py .steam-catalog/preview.json` to inspect a preview instead.

`steam_rank` is the first observed one-based position in StoreQuery. Lower numbers come first. Steam can reorder listings during collection, so rank gaps and missed listings are possible. The collector skips invisible, unsuccessful, non-game and zero-priced offers. Duplicates keep the first rank.

The collector uses the best purchase option and its active discount deadlines. Check `store_status` before publishing. Empty genres indicate no direct tag matches. Screenshots use all-ages assets only. This inventory does not include ITAD history or HowLongToBeat data. Do not replace the website snapshot directly with this file.

## Verification

```powershell
python -B -m unittest -v test_catalog
```

Tests run offline with temporary files. The two probe scripts are optional diagnostics that call Steam.

## Local Steam PH prices

Persist .steam-catalog/prices-ph.sqlite between jobs, including across --restart.
Run python priceHistory.py once to seed from an existing completed PH sales.json.
A fresh installation builds history automatically on each completed crawl.
Use one writer at a time. Back up this database after the job closes.

Each verified App ID, UTC sale deadline and price in centavos identifies an offer.
An extended deadline counts as a separate offer. Previews read history without
recording offers. Completed exports include observed_low_php and observed_low_badge
(new_low, matches_low or null) for verified offers with deadlines. First observations
have no badge. These lows cover only discounted Steam PH prices captured since
tracking began. Missed sales and previous years are unknown. Keep any future ITAD
history separate so local comparisons continue to work without API access.

## Optional ITAD enrichment

After a complete crawl run python itad.py --import-cache ../steam-games/itad_appid_cache.json
once to reuse successful mappings. This reads the reference file without changing it.
Persist .steam-catalog/itad-ph.sqlite between runs. The original file is no longer needed.
Run python itad.py --online --limit 100 with ITAD_API_KEY in the environment for
the first 100 ranked games. Omit --limit for the full snapshot. Use one worker per API key.
Calls are spaced by 350 ms. Mappings persist, misses retry after seven days and
Steam PH lows refresh after 24 hours. Rerun after an interruption to reuse completed work.
Run python itad.py offline for cached and local data or add --local-only to ignore ITAD.
The prices table stores the full snapshot by appid, including source, low_php and badge.
Cached lows can be stale. For equal Steam PH lows, prices/v3 provides the deal timestamp in
batches of up to 200 IDs. A low recorded since 24 hours before the deal began
earns new_low. Older lows or unavailable timestamps yield matches_low.
Local first detection remains independent for latest sorting. No website files or sales.json are modified.
Store-low requests batch up to 200 unique ITAD IDs needing refresh. App ID lookups remain individual.

## HowLongToBeat

Run python hltb.py --import-csv ../steam-games/hltb_dataset_filtered.csv to load
or refresh the reference dataset. Persist .steam-catalog/hltb.sqlite and run
python hltb.py after each new completed sales export. The playtimes table uses
Steam App ID and contains MainStory, MainExtra and Completionist in whole hours.
Positive durations below one hour display as one. Missing values are NULL.
Matching uses unique normalized titles, skipping ambiguous names, mods, hacks,
DLC and expansions. Title matching can still confuse editions or remakes.

## Website database

After a complete scrape run python itad.py (or python itad.py --local-only),
python hltb.py and then python buildWebsite.py. Initialize the HLTB cache first
as described above. The build checks the price snapshot and replaces
.steam-catalog/steam.sqlite atomically after validation. The build also exports the compressed files for the website. Keep worker caches private.

Use games for listings and game_details for a single game. Decode genres and
screenshots as JSON arrays. sale_started is the first crawl timestamp for this offer, in ISO 8601 with Manila offset.
Check snapshot.generated for freshness. Example queries follow.

```sql
SELECT * FROM games WHERE steam_rank > ? ORDER BY steam_rank LIMIT 50;
SELECT g.* FROM genres JOIN games g USING(steam_rank)
WHERE genre = ? AND steam_deck_status = ? ORDER BY steam_rank LIMIT 50;
SELECT * FROM game_details WHERE appid = ?;
```
Detection uses the crawl start time. Repeated scans preserve it. Changed prices or known deadlines identify separate offers. Missing deadlines use the last matching price, so repeats without deadlines can be indistinguishable. The initial snapshot shares one timestamp. Sort by sale_started DESC, steam_rank ASC. Run python priceHistory.py once for snapshots created before detection tracking.

## StoreQuery experiment

Run python -B probeStoreQuery.py for a separate alphabetical PH inventory.
The default query requests games with a discount of at least one percent,
excludes free items and requests 1,000 rows per page. To try the closer
ranking and exclusion settings use the following commands, replacing RUN
with the timestamped output folder name.

    python -B probeStoreQuery.py --sort 10 --exclude 3 4
    python -B compareStoreQuery.py .steam-catalog/storequery-poc/RUN --live

Both scripts write only under the selected experiment directory. The collector
stores compressed API pages, which can include mature content and should stay
private. A successful scan writes run.json. Reruns start a new directory. The
comparator reads sales.json as a baseline and writes comparison.json, missing
and extra App ID lists, and sample.json with the first 100 normalized games.
The comparison always applies an additional local exclusion for descriptor
IDs 3 and 4. It uses the language-specific review summary when available.
The --live option adds fresh Search and StoreBrowse comparisons for top results
and writes live.json. The comparison can also run offline without this option.

Query sort values are empirical. Sorting changes ordering and may affect
pagination consistency. A snapshot taken at a different time can have different
prices, availability, deadlines and metadata. Neither comparison proves all
currently discounted games were found. Keep production collection separate.
The live comparison also rechecks up to 100 missing historical App IDs with StoreBrowse. recovered.json holds separately verified discounts with deadlines and no inferred rank. Larger gaps require investigation.

## Local static export

Run python buildWebsite.py to generate the SQLite database and static files.
For an existing database use python exportSteam.py. Run python verifySteam.py
to check the preview, card order and all 512 detail buckets. Generated output
is ignored by Git. The Pages workflow regenerates it on the runner.

Every game in steam.sqlite becomes a detail page: the **no-deal state is the
default** and only currently discounted cards carry sale prices. Games from the
games.sqlite archive that are no longer on sale are appended with NULL sale
columns (`discount`, `final_price_php`, `expiration_date`, low/low history), so
their buckets include `onSale: false`; the archived `original_price` is kept so
the no-deal page can still show the regular price. The archive row carries
`original_price` from the last crawl that saw the game on sale (the column is
added on the next crawl for existing archives). List files (catalog, chunks,
first, home, lows, meta) stay deals-only; detail buckets hold every game.
