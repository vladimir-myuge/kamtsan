"""Export the beer map data from DuckDB to web/data/beer.js.

Written as a JS file (window.BEER_DATA = {...}) rather than JSON so that
web/index.html also works when opened straight from disk (file://).

    python -m kamtsan.export_web
"""
import datetime as dt
import json
from decimal import Decimal

import duckdb

from .config import DB_PATH, ROOT

OUT = ROOT / "web" / "data" / "beer.js"


def _rows(con, sql: str) -> list[dict]:
    rel = con.execute(sql)
    cols = [d[0] for d in rel.description]
    return [dict(zip(cols, r)) for r in rel.fetchall()]


def _num(v):
    if v is None:
        return None
    if isinstance(v, Decimal):
        v = float(v)
    return round(v, 3) if isinstance(v, float) else v


def main() -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    brands = _rows(con, "select brand_id, name_en, name_he, stores from web_beer_brands order by rank")
    rows = _rows(con, """
        select p.* from web_beer_prices p
        where p.brand_id in (select brand_id from web_beer_brands)
        order by p.brand_id, p.price_per_liter
    """)
    snapshot = con.execute("select max(snapshot_date) from web_beer_prices").fetchone()[0]

    stores, store_idx = [], {}
    offers = {b["brand_id"]: [] for b in brands}
    for r in rows:
        key = (r["chain_id"], r["store_id"])
        if key not in store_idx:
            store_idx[key] = len(stores)
            stores.append({
                "chain": r["chain"], "sub": r["sub_chain_name"], "name": r["store_name"],
                "address": r["address"], "city": r["city"],
                "lat": round(r["lat"], 6), "lon": round(r["lon"], 6), "precise": r["geo_precision"] == "street",
            })
        offers[r["brand_id"]].append({
            "s": store_idx[key],
            "product": r["product"],
            "vol": _num(r["volume_l"]),
            "shelf": _num(r["shelf_price"]),
            "best": _num(r["best_price"]),
            "ppl": _num(r["price_per_liter"]),
            "shelf_ppl": round(float(r["shelf_price"]) / float(r["volume_l"]), 2),
            "promo": r["promo_description"],
            "promo_qty": _num(r["promo_min_qty"]),
            "promo_until": r["promo_end_at"].date().isoformat() if r["promo_end_at"] else None,
            "club": _num(r["club_promo_price"]),
            "club_desc": r["club_promo_description"],
        })
    data = {
        "generated": dt.datetime.now().isoformat(timespec="minutes"),
        "snapshot": snapshot.isoformat() if snapshot else None,
        "brands": brands,
        "stores": stores,
        "offers": offers,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("window.BEER_DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n",
                   encoding="utf-8")
    print(f"{OUT}: {len(stores)} stores, {sum(len(v) for v in offers.values())} offers, "
          f"{OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
