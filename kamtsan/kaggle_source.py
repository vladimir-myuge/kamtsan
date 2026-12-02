"""Fallback source for chains whose sites block GitHub-hosted runners (Victory):
the OpenIsraeliSupermarkets daily dump on Kaggle (erlichsefi/israeli-supermarkets-2024).

The dump holds the parser output as one CSV per chain and file type. Some daily versions miss a
chain (the org's own scrape failed), so we take the newest version that has it.

Auth: env KAGGLE_TOKEN = a new-style API token (sent as Bearer), or the contents of kaggle.json,
or "username:key" (sent as HTTP basic auth). Listing works without auth, downloads do not.

License of the dump: CC BY-NC-SA 3.0 IGO (non-commercial, attribution, share-alike).

    python -m kamtsan.kaggle_source --probe       # print CSV headers and sample rows
"""
import argparse
import base64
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


def _auth_header() -> dict:
    tok = (os.environ.get("KAGGLE_TOKEN") or "").strip()
    if not tok:
        raise SystemExit("KAGGLE_TOKEN is not set")
    if tok.startswith("{"):
        j = json.loads(tok)
        tok = f"{j['username']}:{j['key']}"
    if ":" in tok:
        return {"Authorization": "Basic " + base64.b64encode(tok.encode()).decode()}
    return {"Authorization": "Bearer " + tok}


def _get(url: str, auth: bool = False):
    req = urllib.request.Request(url, headers={"User-Agent": "kamtsan", **(_auth_header() if auth else {})})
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


def open_file(name: str, version: int):
    q = urllib.parse.urlencode({"datasetVersionNumber": version})
    path = urllib.parse.quote(name)
    return _get(f"{API}/datasets/download/{DATASET}/{path}?{q}", auth=True)


def probe(chain: str = "VICTORY_NEW_SOURCE", lines: int = 4000) -> None:
    found = find_version(chain)
    if not found:
        raise SystemExit("no version with the chain")
    v, files = found
    out = DATA / "kaggle_probe"
    out.mkdir(parents=True, exist_ok=True)
    for ft, meta in files.items():
        print(f"v{v} {meta['name']} {meta['totalBytes']} bytes, created {meta['creationDate']}")
        r = open_file(meta["name"], v)
        print("  content-type:", r.headers.get("Content-Type"), "encoding:", r.headers.get("Content-Encoding"))
        head = r.read(64)
        dst = out / Path(meta["name"]).name
        with open(dst, "wb") as f:
            f.write(head)
            if head[:2] == b"PK":                 # zipped: keep the whole file
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            else:
                for i, line in enumerate(r):
                    if i >= lines:
                        break
                    f.write(line)
        print(f"  saved {dst} ({dst.stat().st_size} bytes), starts with {head[:2]!r}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    args = ap.parse_args()
    if args.probe:
        probe()


if __name__ == "__main__":
    main()
