"""Fallback source for chains whose sites block GitHub-hosted runners (Victory):
the OpenIsraeliSupermarkets daily dump on Kaggle (erlichsefi/israeli-supermarkets-2024).

The dump holds the parser output as one CSV per chain and file type. Some daily versions miss a
chain (the org's own scrape failed), so we take the newest version that has it.

Auth: env KAGGLE_TOKEN = a Kaggle API token (KGAT_...), used through the official `kaggle` package.
Listing versions/files works without auth (public REST endpoint), downloads do not.

License of the dump: CC BY-NC-SA 3.0 IGO (non-commercial, attribution, share-alike).

    python -m kamtsan.kaggle_source --probe       # print CSV headers and sample rows
"""
import argparse
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

from .config import DATA

DATASET = "erlichsefi/israeli-supermarkets-2024"
API = "https://www.kaggle.com/api/v1"
FOLDER = {"VICTORY_NEW_SOURCE": "victorynewsource"}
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


def find_version(chain: str, lookback: int = 5) -> tuple[int, dict[str, dict]] | None:
    """Newest dataset version that has all our file types for the chain."""
    folder, c = FOLDER[chain], chain.lower()
    cur = current_version()
    for v in range(cur, cur - lookback, -1):
        files = list_files(v)
        want = {ft: f"{folder}/{p.format(c=c)}" for ft, p in FILE.items()}
        if all(n in files for n in want.values()):
            return v, {ft: files[n] for ft, n in want.items()}
        print(f"  kaggle v{v}: no {chain} files")
    return None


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


def probe(chain: str = "VICTORY_NEW_SOURCE", lines: int = 3000) -> None:
    import duckdb

    found = find_version(chain)
    if not found:
        raise SystemExit("no version with the chain")
    v, files = found
    out = DATA / "kaggle_probe"
    out.mkdir(parents=True, exist_ok=True)
    for ft, meta in files.items():
        print(f"=== v{v} {meta['name']} {meta['totalBytes']} bytes, created {meta['creationDate']}")
        path = download(meta["name"], v, DATA / "kaggle" / str(v))
        with open(path, "rb") as src, open(out / path.name, "wb") as dst:
            for i, line in enumerate(src):
                if i >= lines:
                    break
                dst.write(line)
        con = duckdb.connect()
        rel = f"read_csv('{path.as_posix()}', all_varchar=true, header=true)"
        cols = [r[0] for r in con.execute(f"describe select * from {rel}").fetchall()]
        print("columns:", cols)
        print("rows:", con.execute(f"select count(*) from {rel}").fetchone()[0])
        for c in ("file_name", "chainid", "storeid", "subchainid", "bikoretno"):
            if c in cols:
                n = con.execute(f"select count(*) filter (where {c} is null or trim({c}) = ''), "
                                f"count(distinct {c}) from {rel}").fetchone()
                print(f"  {c}: empty={n[0]} distinct={n[1]}")
        if "file_name" in cols:
            print("  file_name dates:", con.execute(
                f"select regexp_extract(file_name, '-(20[0-9]{{6}})', 1) d, count(distinct file_name), count(*) "
                f"from {rel} group by 1 order by 1").fetchall())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    args = ap.parse_args()
    if args.probe:
        probe()


if __name__ == "__main__":
    main()
