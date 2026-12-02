"""Fallback source for chains whose sites block GitHub-hosted runners (Victory):
the OpenIsraeliSupermarkets daily dump on Kaggle (erlichsefi/israeli-supermarkets-2024).

The dump holds the parser output as one CSV per chain and file type. Some daily versions miss a
chain (the org's own scrape failed), so we take the newest version that has it.

Auth: env KAGGLE_TOKEN = a Kaggle API token (KGAT_...), used through the official `kaggle` package.
Listing versions/files works without auth (public REST endpoint), downloads do not.

License of the dump: CC BY-NC-SA 3.0 IGO (non-commercial, attribution, share-alike).

    python -m kamtsan.kaggle_source --chains VICTORY_NEW_SOURCE [--date D]   # needs KAGGLE_TOKEN
"""
import argparse
import datetime as dt
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

from .config import DATA

DATASET = "erlichsefi/israeli-supermarkets-2024"
API = "https://www.kaggle.com/api/v1"
FILE = {  # our file type -> CSV name pattern in the dump
    "STORE_FILE": "store_file_{c}.csv",
    "PRICE_FULL_FILE": "price_full_file_{c}.csv",
    "PROMO_FULL_FILE": "promo_full_file_{c}.csv",
}


def _get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "kamtsan"})
    return urllib.request.urlopen(req, timeout=120)


def current_version() -> int:
    return json.load(_get(f"{API}/datasets/view/{DATASET}"))["currentVersionNumber"]


def list_files(version: int) -> dict[str, dict]:
    out, tok = {}, None
    while True:
        q = {"pageSize": 200, "datasetVersionNumber": version, **({"pageToken": tok} if tok else {})}
        d = json.load(_get(f"{API}/datasets/list/{DATASET}?{urllib.parse.urlencode(q)}"))
        out.update({f["name"]: f for f in d["datasetFiles"]})
        tok = d.get("nextPageToken")
        if not tok:
            return out


def find_files(chain: str, lookback: int = 5) -> dict[str, tuple[int, dict]]:
    """For each of our file types: (version, file meta) of the newest of the last `lookback` dataset
    versions that has it. Folder = chain name without underscores (victorynewsource)."""
    folder, c = chain.lower().replace("_", ""), chain.lower()
    want = {ft: f"{folder}/{p.format(c=c)}" for ft, p in FILE.items()}
    found: dict[str, tuple[int, dict]] = {}
    cur = current_version()
    for v in range(cur, cur - lookback, -1):
        files = list_files(v)
        for ft, name in want.items():
            if ft not in found and name in files:
                found[ft] = (v, files[name])
        if len(found) == len(want):
            break
    return found


def _api():
    os.environ.setdefault("KAGGLE_API_TOKEN", (os.environ.get("KAGGLE_TOKEN") or "").strip())
    from kaggle.api.kaggle_api_extended import KaggleApi

    api = KaggleApi()
    api.authenticate()
    return api


def download(name: str, version: int, dest: Path) -> Path:
    """Download one file of a dataset version; returns the local CSV path (unzipped if needed)."""
    import zipfile

    dest.mkdir(parents=True, exist_ok=True)
    _api().dataset_download_file(f"{DATASET}/{version}", name, path=str(dest), force=True, quiet=True, unzip=True)
    base = dest / name                       # the client keeps the folder part of the name
    z = base.with_name(base.name + ".zip")
    if z.exists():
        with zipfile.ZipFile(z) as zf:
            zf.extractall(dest)
        z.unlink()
    if not base.exists():
        raise FileNotFoundError(f"kaggle download of {name} produced {[str(x) for x in dest.rglob('*')]}")
    return base


def read_dump_csv(path: Path):
    """Load a dump CSV and undo its compression.

    The writer leaves a cell empty when it equals the cell above (root fields such as file_name,
    storeid, but also itemtype, bisweighted, promotionid...), and writes a real empty value as ''.
    So: empty -> value from the row above, '' -> empty string. Same rows as our own parser output.
    """
    import pandas as pd

    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False, encoding="utf-8")
    df = df.replace("", pd.NA).ffill().replace("''", "").fillna("")
    return df.drop(columns=["found_folder"], errors="ignore")


def _file_date(name: str) -> str | None:
    m = re.search(r"-(20\d{2})(\d{2})(\d{2})", name)
    return f"{m[1]}-{m[2]}-{m[3]}" if m else None


MAX_AGE_DAYS = {"STORE_FILE": 7, "PRICE_FULL_FILE": 2, "PROMO_FULL_FILE": 2}


def stage(chain: str, day: str, force: bool = False) -> None:
    """Stage the chain's newest Kaggle files into data/staged/<kind>/<day>/<chain>/ like stage.py does
    for XML: one parquet per source XML, only the latest file per store. A file type whose newest data
    is too old is skipped for the day."""
    from .config import STAGED
    from .stage import KIND, _write, flatten_promos

    found = find_files(chain)
    for ft in FILE:
        kind = KIND[ft]
        if ft not in found:
            print(f"kaggle: no recent version has {chain} {kind}, skipped")
            continue
        v, meta = found[ft]
        out_dir = STAGED / kind / day / chain
        if out_dir.exists() and any(out_dir.glob("*.parquet")) and not force:
            print(f"kaggle: {kind} for {chain} already staged")
            continue
        path = download(meta["name"], v, DATA / "kaggle" / str(v))
        df = read_dump_csv(path)
        latest = df["file_name"].map(_file_date).max()
        age = (dt.date.fromisoformat(day) - dt.date.fromisoformat(latest)).days
        if age > MAX_AGE_DAYS[ft]:
            print(f"kaggle v{v}: newest {chain} {kind} is from {latest} ({age} days old), skipped")
            path.unlink()
            continue
        # latest file per store (Stores: the latest file overall)
        names = (df.groupby("storeid")["file_name"].max().tolist() if ft != "STORE_FILE"
                 else [df["file_name"].max()])
        df = df[df["file_name"].isin(set(names))]
        n = 0
        for name, part in df.groupby("file_name", sort=False):
            stem = Path(name).stem + ".parquet"
            if ft == "PROMO_FULL_FILE":
                rows = part.to_dict("records")
                for r in rows:
                    r["groups"] = json.loads(r["groups"]) if r.get("groups") else None
                headers, items = flatten_promos(rows)
                _write(items, chain, day, str(STAGED / "promo_items" / day / chain / stem))
                n += _write(headers, chain, day, str(out_dir / stem))   # header file last = "done" marker
            else:
                n += _write(part.to_dict("records"), chain, day, str(out_dir / stem))
        print(f"kaggle v{v}: {chain} {kind}: {len(names)} files, {n} rows, data from {latest}")
        path.unlink()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chains", nargs="+", required=True)
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    for c in args.chains:
        stage(c, args.date, force=args.force)


if __name__ == "__main__":
    main()
