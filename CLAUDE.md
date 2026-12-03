# Kamtsan (קמצן)

Pet project: find where a product is cheapest in Israel, using the open price files
published under the food-sector price transparency law (חוק קידום התחרות בענף המזון).

**MVP:** user types a product ("בירה") → stores with the lowest price, globally or within
N km of a point. Later wrapped in a Telegram bot.

## Status / roadmap
- **Step 1 (done):** Stores + PriceFull for SHUFERSAL, DOR_ALON (AM:PM), SUPER_YUDA, TIV_TAAM,
  VICTORY_NEW_SOURCE → DuckDB.
- **Promotions (done):** PromoFull → `promotions`, `promotion_items`, `prices_effective` (best price with promos).
- **Step 2 (in progress):** geocoding done via Nominatim (`kamtsan/geocode.py`); radius search (haversine) next.
- **Beer map (done):** static site `web/` (Leaflet + OSM tiles): pick one of the top-10 beer brands or
  "cheapest beer", price per liter pins, cheapest in view highlighted.
- **Discount chains (in progress, 2026-12-02):** RAMI_LEVY, OSHER_AD, KESHET (קשת טעמים), YOHANANOF,
  HAZI_HINAM, MAHSANI_ASHUK_NEW_SOURCE, ZOL_VEBEGADOL. In the cloud Mahsani Ashuk (laibcatalog.co.il like
  Victory, timeout) and Hazi Hinam (shop.hazi-hinam.co.il answers 403 to GitHub IPs) come from Kaggle too.
- **Telegram bot (in progress, 2026-12-03):** `kamtsan/bot.py`, `/price <query>` → nearest store's cheapest
  offer + cheapest within 500 m. Not hosted yet (runs where started, long polling).
- Later: more chains, intraday Price/Promo update files, product search quality.

## Pipeline
```
python -m kamtsan.pipeline                 # download → stage → dbt build → report
python -m kamtsan.download [--chains ..] [--limit N]   # XML into data/raw/<date>/<ChainFolder>/
python -m kamtsan.stage [--date D] [--force]           # XML → data/staged/<stores|prices|promos|promo_items>/<date>/<CHAIN>/*.parquet
cd dbt && ../.venv/Scripts/dbt build --profiles-dir .  # parquet → data/kamtsan.duckdb
python -m kamtsan.report [--q "חלב"]                   # coverage stats + sample search
python -m kamtsan.geocode [--retry-city]              # new/changed stores → dbt/seeds/store_geo.csv
python -m kamtsan.export_web                          # web_beer_* tables → web/data/beer.js
python -m http.server 8000 -d web                     # open http://localhost:8000
TELEGRAM_BOT_TOKEN=... python -m kamtsan.bot          # Telegram bot, long polling
```
Windows: set `PYTHONIOENCODING=utf-8` when printing Hebrew to the console.

## Decisions
- **Sources:** OpenIsraeliSupermarkets packages. `il-supermarket-scraper` (import `il_supermarket_scarper`,
  sic) downloads and unpacks gz/zip; `il-supermarket-parser` (import `il_supermarket_parsers`) parses XML and
  already normalizes the per-chain schemas/encodings to the same lowercase field names
  (`itemcode, itemprice, unitofmeasureprice, quantity, unitqty, ...`). Don't write our own XML parser.
- **Chain names** are `ScraperFactory`/`ParserFactory` member names. AM:PM has no scraper of its own:
  it is `DOR_ALON` (sub_chain_name `AM:PM`; Dor Alon also has Alonit etc.). List in `kamtsan/config.py`.
- **Python 3.12** venv (`uv venv --python 3.12`): the scraper pins `lxml<6`, no wheels for 3.14.
- **Layers:** raw XML (kept forever, re-parsable) → staged parquet (all VARCHAR, one per XML, skipped if
  present; `--force` after a parser upgrade) → dbt (typing, cleaning, marts) → DuckDB. `data/` is gitignored.
- **dbt** (dbt-core + dbt-duckdb, both free/OSS; dbt Cloud not used). Staging models are *ephemeral* on
  purpose: DuckDB views would store the relative parquet path and break outside `dbt/`. Marts are tables,
  so the .duckdb file is self-contained. Tests are local generic macros (no packages).
- **Schema** (marts): `stores(chain_id, store_id, chain, chain_name, sub_chain_*, name, address, city,
  city_code, zip_code, lat, lon, snapshot_date)`; `products(barcode, name, manufacturer, quantity,
  unit_of_measure, has_internal_code, chains_cnt)`; `prices(chain_id, store_id, barcode, price, unit_price,
  unit_price_unit, unit_price_basis, price_per_std, std_unit, price_per_std_source, is_weighted,
  price_updated_at, snapshot_date)`; `promotions` (headers, `is_club_only`, `requires_coupon`);
  `promotion_items` (promotion × barcode, `promo_unit_price`, `is_active`, `requires_min_purchase`);
  `prices_effective` = prices + best open promo (`promo_*`) + best club/coupon promo (`club_promo_*`) +
  `best_price`, `best_price_per_std`; view `prices_latest` = latest snapshot of `prices_effective`.
  `chain_id` is the GS1 chain code string.
- **Download by date:** PriceFull/PromoFull are fetched with the scraper's `when_date` = run day
  (Zol VeBegadol lists 10 days of archive, Hazi Hinam publishes a full file every 3 hours); if a chain has
  nothing dated that day yet, the previous day. `stage.py` ignores price/promo files older than 2 days.
- **Several Full files per store per day:** only the latest file (max file_name) per chain/store/snapshot
  is used (`latest_file_only` macro).
- **Promotions:** `stage.py:flatten_promos` turns the nested Groups format (promotion → group → items)
  into header and item parquet. `reward_type` semantics were inferred from data, not a spec (see header of
  `promotion_items.sql`). `promo_unit_price` is set only when unambiguous: bundle of ≥2 units →
  discounted_price / min_qty; reward_type 1/2/3 single unit → discounted_price; and it must be below the
  shelf price but ≥ 20% of it. Gifts, "1+1", "second at 50%", basket thresholds stay NULL.
  Club = `clubid` not starting with `0`. `best_price` uses only open deals (no club/coupon/min basket).
  Checked against "N ב X" descriptions: ~91% exact, the rest explained by Eilat (below), deposit items
  (פקדון, ~4% off) and false regex hits. Promo days/hours restrictions are ignored for now.
- **DuckDB `arg_min` skips rows whose argument is NULL**; use `arg_min_null` when picking several
  columns from the same row.
- **City** in the Stores files of all 3 chains is a CBS settlement code (סמל יישוב), mapped to a name via
  seed `dbt/seeds/settlements.csv` (from data.gov.il resource 5c78e9fa-c2e2-4771-93ff-7f400a12f7ba).
- **Units:** chains spell units many ways; `norm_unit` maps to g/kg/ml/l/unit/m. `price_per_std` is our
  comparable price per 1 kg / 1 l / 1 unit / 1 m: row quantity → barcode reference quantity (mode of sane
  values across stores) → published unit price, each gated by `sane_pack`. Compare only within one std_unit.
- **products** take the most common value per barcode across stores; `item_type=0` codes are
  chain-internal and can collide across chains.

## Known data quirks
- Super Yuda: many `לא ידוע` placeholders, unit_price 0 in ~30% of rows, quantities like 11880 for a 6-pack
  or 500 with unit "יחידה". Handled by the sanity rules above; ~84% of their rows get `price_per_std`.
- A few store_ids in PriceFull are absent from the Stores file (9 Shufersal, Super Yuda 999):
  dbt test `relationships_combo` warns, doesn't fail.
- Scraper on Windows sometimes logs `WinError 5` replacing its status JSON; re-running download fills gaps.
- "בירה" also matches malt drinks (נשר מאלט); search quality is a later concern.
- Eilat is VAT-free: Eilat stores publish prices and promo prices without VAT, so they often win
  "cheapest" globally. The radius filter (step 2) makes that harmless.
- Some published unit prices are off by 100x (Super Yuda): the published unit price is accepted only if the
  pack size it implies matches the row quantity.

## Geocoding
- Nominatim, 1 req/s, generic User-Agent (no personal data). Results cached in `dbt/seeds/store_geo.csv`
  (kept in git); only stores with a new/changed address are queried. First run ~600 stores ≈ 1.5 h because
  rural addresses ("כביש 4", "צומת ...") fall through up to 4 query variants before the city-centre fallback.
- Nominatim throttles with HTTP 629 after a few hundred requests in a row. `_get` backs off 30/60/120 s and
  then raises `Throttled`: the run stops and keeps the cache, the rest is retried next run. A failed request
  must never be cached as "not found" (it used to fall through to city centre / none).
- `precision`: `street` or `city` (centre of the settlement). `stores` joins coordinates only if the cached
  address equals the current one. Street hits > 15 km from the city centre are rejected.
- Tried and rejected: Photon (komoot) does not understand Hebrew addresses. Faster options need keys:
  GovMap (Israeli gov, token), Google Geocoding (API key + billing account, free quota is enough).

## Beer map (web/)
- dbt `models/web/`: `beer_products` (brand via seed `beer_brands.csv` regexes with Hebrew word boundaries;
  excludes malt, shandy, non-alcoholic; `name_volume_l` parsed from the name), `web_beer_prices` (per store:
  cheapest offer per liter per brand + brand `all`), `web_beer_brands` (top 10 by store coverage + `all`).
- Volume: if the name states a pack volume that disagrees with the chain's quantity by >1.5x the name wins;
  branded offers below half the brand's median shelf price/liter are `is_suspect` and never shown as cheapest
  (example: Dor Alon publishes a single Paulaner 330 ml bottle as 1.32 l).
- Data is exported as `web/data/beer.js` (`window.BEER_DATA`) so no backend is needed. OSM tiles need an
  http(s) page (Referer), so serve `web/` instead of opening the file. CARTO basemaps now require a key.
- UI: English labels, Hebrew product names (`unicode-bidi: plaintext`). Pins: colour by rank among stores in
  the current view; gold ★ = every store at the minimum price in view (all ties starred, by user's choice); dots below zoom 12; dashed = city-precision location
  (spread on a small circle). URL hash keeps brands/promo toggle/view: `#b=goldstar,maccabi&p=1&z=14&ll=32.08,34.78`.
- Beer filter is multi-select (checkboxes): with several brands ticked each store shows its cheapest
  offer among them; no brand ticked = "Any beer" (`offers.all`).

## Telegram bot (kamtsan/bot.py)
- Plain Bot API over urllib, long polling (no webhook/public URL, no extra dependency). Token only from env
  `TELEGRAM_BOT_TOKEN`; HTTP errors are reported without the URL (it contains the token).
- Groups with privacy mode on: the bot sees only commands and replies to itself. Location = the message the
  command replies to, or a location sent as a reply to the bot's ForceReply prompt, or the user's last
  location in the chat (memory only, 3 h). Private chat: request_location keyboard, plain text = query.
- Search: `prices_latest.item_name` (the chain's own name, added because item_type=0 codes collide across
  chains); every query word must start a word of the name; a few Russian/English words are translated
  (`WORDS`). Only street-precision stores. Offers compared per std unit (the mode among matches); per-unit
  price < 30% of the median is dropped as a pack-size error. Leading number in the query = radius in m.
- DB: MotherDuck keeps one connection; a local file is opened read-only per query so the pipeline can write.

## Cloud / deployment (live: github.com/vladimir-myuge/kamtsan → vladimir-myuge.github.io/kamtsan)
- Target: GitHub repo + GitHub Actions daily cron (`.github/workflows/daily.yml`) → database in MotherDuck
  (`KAMTSAN_DB=md:kamtsan`, secret `MOTHERDUCK_TOKEN`) → `web/` deployed to GitHub Pages.
- `KAMTSAN_DB` is read by `kamtsan/config.py` and `dbt/profiles.yml`; default is the local file.
- Storage model (fits MotherDuck free tier, 10 GB): staging reads only the latest day of
  `data/staged`; `prices_effective`, `promotions`, `promotion_items` (only rows with a usable
  `promo_unit_price`) hold the latest day only; `prices` is ephemeral (its rows live in prices_effective).
  History = dbt snapshot `price_history` (SCD2 change log on price, promo_price, promo_min_qty,
  club_promo_price; `valid_from`/`valid_to`, `observed_on` = data date). `stores` and `products` are
  incremental upserts. First day ≈ 0.5 GB; later days add only changed rows.
- Delisting: snapshot uses `hard_deletes: invalidate`; `price_observations` feeds back the current history
  rows of stores absent from today's data, so a missing file/chain closes nothing while an item missing
  from a store file that did arrive is closed. Tested: 1 delisted item closed, a missing store kept all
  6504 open rows.
- Staged files are Parquet, not CSV: ~0.4 GB/day vs 7.5 GB XML; columnar + compressed; DuckDB reads only
  needed columns; `union_by_name` copes with differing columns per chain; no quoting/encoding issues
  with Hebrew text full of `"` (e.g. `שד.אח""י אילת`). They are a re-parsable cache, not the database.
- Scraping from GitHub-hosted runners works for Shufersal, Dor Alon, Super Yuda, Tiv Taam; Victory times
  out and comes from the Kaggle dump (below). Victory's first download once returned 20 of 70 PriceFull
  files; a second run fetched the rest, `download.py` therefore makes two passes per file type.

## Kaggle dump (used for Victory in the cloud)
- https://www.kaggle.com/datasets/erlichsefi/israeli-supermarkets-2024 — the org's daily dump, all chains,
  parser output as CSV per chain: `<folder>/price_full_file_<chain>.csv`, `promo_full_file_...`,
  `store_file_...` (+ update files). 22.5 GB total, Victory full files ≈ 0.45 GB. License CC BY-NC-SA 3.0 IGO
  (non-commercial, attribution, share-alike); the chains' own files carry no such restriction, so we keep
  scraping everything we can and use Kaggle only for chains listed in `KAMTSAN_KAGGLE_CHAINS`.
- Why: laibcatalog.co.il (Victory) times out from GitHub-hosted runners. Set in `daily.yml` with secret
  `KAGGLE_TOKEN` (new-style `KGAT_...` token, used via the official `kaggle` package as `KAGGLE_API_TOKEN`;
  raw REST download URLs return 404 with it). Listing versions/files works anonymously.
- Some daily versions lack a chain or a file (v740 on 2026-12-02: no Victory CSVs, no Mahsani Ashuk store
  file, Mahsani prices for only 19 of 72 stores), so `kaggle_source.find_files` takes, per file type, the
  2 newest of the last 5 versions that have it and keeps the latest file per store across them (a file in
  both versions is taken from the newer one); stores file: newest version only, may be 7 days old; data older than 2 days is skipped for the day
  (`price_observations` keeps the chain's history open). The CSV holds ~2 days of files; we keep the latest
  file per store and stage it under the run date, one parquet per source XML, exactly like `stage.py`.
- CSV encoding of the dump: a cell equal to the cell above is left empty (not only root fields:
  itemtype, bisweighted, promotionid...), a real empty value is written as `''`; `promo_full` has the
  nested `groups` as JSON. `read_dump_csv` forward-fills and maps `''` → empty. Verified for 2026-12-01:
  stores/prices/promos/promo_items identical row-for-row to our own XML parse (585456 price rows).
