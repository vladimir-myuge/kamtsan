"""Download Stores + PriceFull XML for the given chains into data/raw/<date>/.

The scraper unpacks gz/zip and keeps a status file, so re-running the same
day only fetches what is missing.

    python -m kamtsan.download                     # all chains in config
    python -m kamtsan.download --chains SHUFERSAL --limit 5
"""
import argparse
import datetime as dt
from multiprocessing import Process

from il_supermarket_scarper import ScarpingTask

from .config import CHAINS, FILE_TYPES, RAW


def download_chain(chain: str, day: str, limit: int | None) -> None:
    base = RAW / day
    # Two passes: some sites (Victory) list only part of the files on the first request;
    # the scraper's status file makes the second pass fetch just the missing ones.
    for file_type in [ft for ft in FILE_TYPES for _ in range(1 if ft == "STORE_FILE" else 2)]:
        task = ScarpingTask(
            enabled_scrapers=[chain],
            files_types=[file_type],
            multiprocessing=1,
            output_configuration={"output_mode": "disk", "base_storage_path": str(base)},
            status_configuration={"database_type": "json", "base_path": str(base / "_status")},
            timeout_in_seconds=60 * 60,
        )
        # Stores is a single file per chain; the limit applies to PriceFull only.
        task.start(limit=1 if file_type == "STORE_FILE" else limit)
        task.join()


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
