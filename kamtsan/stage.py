"""Parse raw XML (data/raw/<date>) into parquet (data/staged/...) with the
OpenIsraeliSupermarkets parser (il_supermarket_parsers).

One parquet per XML file, all columns VARCHAR, plus snapshot_date and chain.
Typing/cleanup happens later in dbt. Already-staged files are skipped, so
re-running is cheap; use --force to re-parse after a parser upgrade.

    python -m kamtsan.stage                    # latest raw snapshot
    python -m kamtsan.stage --date 2026-12-01 --force
"""
import argparse
import asyncio
import datetime as dt
import logging
import os
import re
from concurrent.futures import ProcessPoolExecutor, as_completed

import duckdb
import pandas as pd

from .config import CHAINS, FILE_TYPES, RAW, STAGED

KIND = {"STORE_FILE": "stores", "PRICE_FULL_FILE": "prices", "PROMO_FULL_FILE": "promos"}


def _list_files(day: str, chain: str):
    from il_supermarket_parsers.utils.data_loaders.data_loader import DataLoader

    async def collect():
        return [f async for f in DataLoader(str(RAW / day)).load(enabled_scraper=[chain], files_types=FILE_TYPES)]

    return asyncio.run(collect())


def _as_list(x) -> list:
    """XML-to-dict gives a dict for one child and a list for several."""
    if x is None or x == "" or x == "NO_BODY":
        return []
    return x if isinstance(x, list) else [x]


def _scalar(v):
    return None if v in ("NO_BODY", "") else v


def flatten_promos(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split parsed PromoFull rows into promotion headers and promotion x item rows.

    New format (all 3 chains in 2026): promotion -> groups.group[] -> promotionitems.promotionitem[],
    group carries minpurchaseamount/discounttype, item carries the discount fields.
    Old flat format: promotion -> promotionitems.item[] and discount fields on the promotion itself.
    """
    headers, items = [], []
    for r in rows:
        head = {k: _scalar(v) for k, v in r.items() if not isinstance(v, (dict, list))}
        headers.append(head)
        key = {k: head.get(k) for k in ("chainid", "storeid", "promotionid", "file_name")}
        if "groups" in r:
            for g in _as_list((r.get("groups") or {}).get("group") if isinstance(r.get("groups"), dict) else None):
                gfields = {k: _scalar(v) for k, v in g.items() if not isinstance(v, (dict, list))}
                pi = g.get("promotionitems")
                for it in _as_list(pi.get("promotionitem") if isinstance(pi, dict) else None):
                    items.append({**key, **gfields, **{k: _scalar(v) for k, v in it.items()}})
        else:
            pi = r.get("promotionitems")
            inner = None
            if isinstance(pi, dict):
                inner = pi.get("item", pi.get("promotionitem"))
            for it in _as_list(inner):
                items.append({**key, **{k: _scalar(v) for k, v in it.items()}})
    return headers, items


def _write(records: list[dict], chain: str, day: str, out_path: str) -> int:
    df = pd.DataFrame(records, dtype="string")
    df = df.drop(columns=["found_folder"], errors="ignore")
    df["chain"] = chain
    df["snapshot_date"] = day
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".tmp"
    con = duckdb.connect()
    con.register("df", df)
    con.execute(f"COPY df TO '{tmp}' (FORMAT parquet)")
    con.close()
    os.replace(tmp, out_path)
    return len(df)


def _parse_one(chain: str, dump_file, day: str, out_path: str) -> tuple[str, int]:
    from il_supermarket_parsers import ParserFactory

    logging.disable(logging.CRITICAL)

    async def rows():
        parser = ParserFactory.get(chain)()
        return [r async for r in parser.read(dump_file)]

    data = asyncio.run(rows())
    if dump_file.detected_filetype.name == "PROMO_FULL_FILE":
        headers, items = flatten_promos(data)
        items_path = out_path.replace(os.sep + "promos" + os.sep, os.sep + "promo_items" + os.sep)
        _write(items, chain, day, items_path)          # header file last = "done" marker
        return dump_file.file_name, _write(headers, chain, day, out_path)
    return dump_file.file_name, _write(data, chain, day, out_path)


MAX_AGE_DAYS = 2   # PriceFull/PromoFull older than this are ignored (closed stores, archive listings)


def _too_old(file_name: str, day: str) -> bool:
    m = re.search(r"-(20\d{2})(\d{2})(\d{2})", file_name)
    if not m:
        return False
    return (dt.date.fromisoformat(day) - dt.date(int(m[1]), int(m[2]), int(m[3]))).days > MAX_AGE_DAYS


def stage(day: str, chains: list[str], force: bool, workers: int) -> None:
    jobs, old = [], 0
    for chain in chains:
        for f in _list_files(day, chain):
            kind = KIND[f.detected_filetype.name]
            if kind != "stores" and _too_old(f.file_name, day):
                old += 1
                continue
            out = STAGED / kind / day / chain / (os.path.splitext(f.file_name)[0] + ".parquet")
            if out.exists() and not force:
                continue
            jobs.append((chain, f, str(out)))
    print(f"{day}: {len(jobs)} files to parse ({old} older than {MAX_AGE_DAYS} days ignored)")
    errors = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_parse_one, c, f, day, o): f.file_name for c, f, o in jobs}
        for i, fut in enumerate(as_completed(futs), 1):
            try:
                name, n = fut.result()
                if n == 0:
                    print(f"  WARN empty: {name}")
            except Exception as e:  # keep going, report at the end
                errors += 1
                print(f"  ERROR {futs[fut]}: {e!r}")
            if i % 100 == 0:
                print(f"  {i}/{len(jobs)}")
    print(f"done, errors={errors}")


def latest_day() -> str:
    return sorted(p.name for p in RAW.iterdir() if p.is_dir())[-1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="raw snapshot folder (default: latest)")
    ap.add_argument("--chains", nargs="+", default=CHAINS)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = ap.parse_args()
    stage(args.date or latest_day(), args.chains, args.force, args.workers)


if __name__ == "__main__":
    main()
