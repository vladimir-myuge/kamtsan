"""Shared paths and chain list."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"          # unpacked XML exactly as downloaded: raw/<YYYY-MM-DD>/<ChainFolder>/*.xml
STAGED = DATA / "staged"    # parsed rows as parquet:            staged/<kind>/<YYYY-MM-DD>/<CHAIN>/<file>.parquet
# Local file by default. Set KAMTSAN_DB to an absolute path or to "md:kamtsan" (MotherDuck,
# token in MOTHERDUCK_TOKEN) to keep the database in the cloud. dbt reads the same variable.
DB_PATH = os.environ.get("KAMTSAN_DB") or str(DATA / "kamtsan.duckdb")

# Names are ScraperFactory / ParserFactory members.
# AM:PM has no scraper of its own: it is a sub-chain of DOR_ALON (with Alonit etc.).
CHAINS = [
    "SHUFERSAL", "DOR_ALON", "SUPER_YUDA", "TIV_TAAM", "VICTORY_NEW_SOURCE",
    # discount chains, added 2026-12-02
    "RAMI_LEVY", "OSHER_AD", "KESHET", "YOHANANOF", "HAZI_HINAM", "MAHSANI_ASHUK_NEW_SOURCE", "ZOL_VEBEGADOL",
]

FILE_TYPES = ["STORE_FILE", "PRICE_FULL_FILE", "PROMO_FULL_FILE"]

# Chains taken from the OpenIsraeliSupermarkets Kaggle dump instead of being scraped (kaggle_source.py).
# Set in the cloud for chains whose sites block GitHub-hosted runners (Victory); empty locally.
KAGGLE_CHAINS = [c for c in os.environ.get("KAMTSAN_KAGGLE_CHAINS", "").split(",") if c.strip()]


def connect(read_only: bool = True):
    """Open the project database (local file or MotherDuck)."""
    import duckdb

    if DB_PATH.startswith("md:"):
        return duckdb.connect(DB_PATH)          # MotherDuck: read_only is not a file-level lock there
    return duckdb.connect(DB_PATH, read_only=read_only)
