"""Download Stores + PriceFull + PromoFull XML for the given chains into data/raw/<date>/.

The scraper unpacks gz/zip and keeps a status file, so re-running the same
day only fetches what is missing.

    python -m kamtsan.download                     # all chains in config
    python -m kamtsan.download --chains SHUFERSAL --limit 5
"""
import argparse
import datetime as dt
from multiprocessing import Process

from il_supermarket_scarper import ScarpingTask
from il_supermarket_scarper.utils import DumpFolderNames

from .config import CHAINS, RAW


def _task(chain: str, base, file_type: str):
    return ScarpingTask(
        enabled_scrapers=[chain],
        files_types=[file_type],
        multiprocessing=1,
        output_configuration={"output_mode": "disk", "base_storage_path": str(base)},
        status_configuration={"database_type": "json", "base_path": str(base / "_status")},
        timeout_in_seconds=60 * 60,
    )


def _has_files(base, chain: str, prefix: str) -> bool:
    folder = base / DumpFolderNames[chain].value
    return folder.exists() and any(f.name.lower().startswith(prefix) for f in folder.iterdir())


def download_chain(chain: str, day: str, limit: int | None) -> None:
    """Stores: the latest file. PriceFull/PromoFull: only files dated `day` (some sites list 10 days of
    archive, Hazi Hinam publishes a full file every 3 hours); later passes fetch what the first missed
    (Victory once listed 20 of 70 files); if the chain has nothing for `day` yet, the previous day."""
    base = RAW / day
    when = dt.datetime.fromisoformat(day)
    t = _task(chain, base, "STORE_FILE")
    t.start(limit=1)
    t.join()
    for file_type, prefix in [("PRICE_FULL_FILE", "pricefull"), ("PROMO_FULL_FILE", "promofull")]:
        for _ in range(3):
            t = _task(chain, base, file_type)
            t.start(limit=limit, when_date=when)
            t.join()
        if not _has_files(base, chain, prefix):
            print(f"{chain}: no {file_type} dated {day}, taking the previous day")
            t = _task(chain, base, file_type)
            t.start(limit=limit, when_date=when - dt.timedelta(days=1))
            t.join()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chains", nargs="+", default=CHAINS)
    ap.add_argument("--date", default=dt.date.today().isoformat(), help="snapshot folder name")
    ap.add_argument("--limit", type=int, default=None, help="max PriceFull files per chain")
    args = ap.parse_args()

    procs = [Process(target=download_chain, args=(c, args.date, args.limit)) for c in args.chains]
    for p in procs:
        p.start()
    for p in procs:
        p.join()


if __name__ == "__main__":
    main()
