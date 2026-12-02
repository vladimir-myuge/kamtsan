"""Geocode stores with OpenStreetMap Nominatim into dbt/seeds/store_geo.csv.

The CSV is a cache kept in git: only stores whose (address, city) is new or
changed are queried. Nominatim policy: max 1 request/second, identifying
User-Agent, no bulk abuse. ~600 stores take ~15 minutes the first time.

Strategy per store, first hit wins:
  1. structured search: street=<address>, city=<city>
  2. free text "<address>, <city>"
  3. free text with the address cleaned (רח', שד', mall names, text after "-" ...)
  4. city centre only                                   -> precision = "city"
A street-level hit farther than MAX_KM from the city centre is rejected.

    python -m kamtsan.geocode            # new/changed stores only
    python -m kamtsan.geocode --retry-city   # also retry stores that only got city precision
"""
import argparse
import csv
import json
import math
import re
import time
import urllib.parse
import urllib.request


from .config import ROOT, connect

GEO_CSV = ROOT / "dbt" / "seeds" / "store_geo.csv"
URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "Kamtsan/0.1 (hobby project: Israeli grocery price map)"
FIELDS = ["chain_id", "store_id", "address", "city", "lat", "lon", "precision", "query", "display_name"]
MAX_KM = 15

_last = 0.0


def _get(params: dict) -> list:
    global _last
    wait = 1.1 - (time.time() - _last)
    if wait > 0:
        time.sleep(wait)
    q = urllib.parse.urlencode({**params, "format": "jsonv2", "limit": 1, "countrycodes": "il",
                                "accept-language": "he"})
    req = urllib.request.Request(f"{URL}?{q}", headers={"User-Agent": USER_AGENT})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                _last = time.time()
                return json.load(r)
        except Exception as e:  # network hiccup / 429 / 629 (Nominatim throttling)
            _last = time.time()
            print(f"    retry {attempt + 1}: {e}")
            if attempt < 3:
                time.sleep(30 * 2 ** attempt)
    # Never turn a failed request into "not found": that would cache a wrong city/none result.
    raise Throttled(str(params))


class Throttled(Exception):
    """Nominatim keeps refusing requests; stop and keep what we have."""


def _km(a, b) -> float:
    (la1, lo1), (la2, lo2) = a, b
    p = math.pi / 180
    h = math.sin((la2 - la1) * p / 2) ** 2 + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def clean_address(addr: str) -> str:
    a = addr
    a = re.sub(r"\b(רח|רחוב|שד|שדרות|דרך)\s*['\".]\s*", "", a)
    a = re.sub(r"^(רח|רחוב|שד)\s+", "", a)
    a = re.sub(r"(קניון|מרכז מסחרי|מרכז|פינת|צומת|מתחם)\s.*$", "", a)
    a = re.sub(r"\s*-\s*.*$", "", a)
    a = re.sub(r"[\"'.,]", " ", a)
    return re.sub(r"\s+", " ", a).strip()


_city_cache: dict[str, tuple | None] = {}


def city_center(city: str):
    """Centre of a settlement: structured city search, then free text, then without "(...)"."""
    if city not in _city_cache:
        res = None
        plain = re.sub(r"\s*\(.*?\)", "", city).strip()
        for params in ({"city": city}, {"q": city}, {"q": plain} if plain != city else None):
            if params and not res:
                res = _get(params)
        _city_cache[city] = (float(res[0]["lat"]), float(res[0]["lon"]), res[0].get("display_name", "")) if res else None
    return _city_cache[city]


def geocode(address: str, city: str, store_name: str = "") -> dict:
    # Some Stores files carry no usable city (0, or a settlement code missing from our seed):
    # then search by address + store name, whose names usually contain the place ("מרקט קרית טבעון").
    if not city or city.isdigit():
        for label, q in (("name_addr", f"{address}, {store_name}"), ("name", store_name)):
            if q.strip(", "):
                res = _get({"q": q})
                if res:
                    return {"lat": float(res[0]["lat"]), "lon": float(res[0]["lon"]),
                            "precision": "street" if label == "name_addr" else "city", "query": label,
                            "display_name": res[0].get("display_name", "")}
        return {"lat": "", "lon": "", "precision": "none", "query": "", "display_name": ""}
    center = city_center(city)
    attempts = []
    if address:
        attempts.append(("structured", {"street": address, "city": city}))
        attempts.append(("text", {"q": f"{address}, {city}"}))
        cleaned = clean_address(address)
        if cleaned and cleaned != address:
            attempts.append(("cleaned", {"street": cleaned, "city": city}))
            attempts.append(("cleaned_text", {"q": f"{cleaned}, {city}"}))
    for label, params in attempts:
        res = _get(params)
        if not res:
            continue
        lat, lon = float(res[0]["lat"]), float(res[0]["lon"])
        if center and _km((lat, lon), center[:2]) > MAX_KM:
            continue
        return {"lat": lat, "lon": lon, "precision": "street", "query": label,
                "display_name": res[0].get("display_name", "")}
    if center:
        return {"lat": center[0], "lon": center[1], "precision": "city", "query": "city", "display_name": center[2]}
    return {"lat": "", "lon": "", "precision": "none", "query": "", "display_name": ""}


def load_cache() -> dict:
    if not GEO_CSV.exists():
        return {}
    with open(GEO_CSV, encoding="utf-8", newline="") as f:
        return {(r["chain_id"], r["store_id"]): r for r in csv.DictReader(f)}


def save_cache(cache: dict) -> None:
    GEO_CSV.parent.mkdir(parents=True, exist_ok=True)
    tmp = GEO_CSV.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for key in sorted(cache, key=lambda k: (k[0], int(k[1]))):
            w.writerow({k: cache[key].get(k, "") for k in FIELDS})
    tmp.replace(GEO_CSV)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retry-city", action="store_true")
    args = ap.parse_args()

    con = connect()
    stores = con.execute("select chain_id, store_id::varchar, coalesce(address, ''), coalesce(city, ''), coalesce(name, '') "
                         "from stores").fetchall()
    con.close()
    cache = load_cache()
    todo = []
    for chain_id, store_id, address, city, name in stores:
        old = cache.get((chain_id, store_id))
        same = lambda a, b: " ".join((a or "").split()) == " ".join((b or "").split())  # ignore CR/LF, spaces
        if old and same(old["address"], address) and same(old["city"], city):
            # unresolved stores are always retried; city-level ones only on request
            if old["precision"] != "none" and not (args.retry_city and old["precision"] != "street"):
                continue
        todo.append((chain_id, store_id, address, city, name))
    print(f"{len(todo)} stores to geocode ({len(stores)} total)")
    for i, (chain_id, store_id, address, city, name) in enumerate(todo, 1):
        try:
            r = geocode(address, city, name)
        except Throttled:
            print(f"Nominatim throttling, stopped after {i - 1}/{len(todo)}; the rest is retried next run")
            break
        cache[(chain_id, store_id)] = {"chain_id": chain_id, "store_id": store_id, "address": address, "city": city, **r}
        print(f"  {i}/{len(todo)} {store_id} {r['precision']:6} {r['query']:12} {address} | {city}")
        if i % 20 == 0:
            save_cache(cache)
    save_cache(cache)
    precs = {}
    for r in cache.values():
        precs[r["precision"]] = precs.get(r["precision"], 0) + 1
    print("precision:", precs)


if __name__ == "__main__":
    main()
