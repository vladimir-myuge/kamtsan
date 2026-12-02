"""Quick health report over the DuckDB built by dbt.

    python -m kamtsan.report            # coverage stats + sample search for "בירה"
    python -m kamtsan.report --q "חלב"
"""
import argparse
import sys

import duckdb

from .config import DB_PATH


def show(con, title: str, sql: str, params=None) -> None:
    print(f"\n== {title}")
    rel = con.execute(sql, params or [])
    cols = [d[0] for d in rel.description]
    rows = rel.fetchall()
    widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(c) for i, c in enumerate(cols)]
    print("  ".join(str(c).ljust(w) for c, w in zip(cols, widths)))
    for r in rows:
        print("  ".join(str(v).ljust(w) for v, w in zip(r, widths)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--q", default="בירה", help="substring to search in product names")
    ap.add_argument("--limit", type=int, default=15)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    con = duckdb.connect(str(DB_PATH), read_only=True)

    show(con, "Stores and products per chain (latest snapshot)", """
        with s as (select chain, count(*) stores, count(city_code) with_city_code,
                          count(*) filter (where city is not null and city_code is not null
                                           and city <> cast(city_code as varchar)) city_named
                   from stores group by chain),
             p as (select s.chain, count(distinct p.store_id) stores_with_prices,
                          count(distinct p.barcode) products, count(*) price_rows
                   from prices_latest p join (select distinct chain, chain_id from stores) s using (chain_id)
                   group by s.chain)
        select * from s left join p using (chain) order by stores desc
    """)

    show(con, "Fill rate per chain, % of latest price rows", """
        select s.chain,
               round(100 * avg((pr.quantity is not null)::int), 1)        as quantity_pct,
               round(100 * avg((pr.unit_of_measure is not null)::int), 1) as unit_of_measure_pct,
               round(100 * avg((p.unit_price is not null)::int), 1)       as unit_price_published_pct,
               round(100 * avg((p.price_per_std is not null)::int), 1)    as price_per_std_pct
        from prices_latest p
        join (select distinct chain, chain_id from stores) s using (chain_id)
        join products pr using (barcode)
        group by s.chain order by s.chain
    """)

    show(con, "Products table fill rate", """
        select count(*) products,
               round(100 * avg((name is not null)::int), 1)            as name_pct,
               round(100 * avg((manufacturer is not null)::int), 1)    as manufacturer_pct,
               round(100 * avg((quantity is not null)::int), 1)        as quantity_pct,
               round(100 * avg((unit_of_measure is not null)::int), 1) as unit_of_measure_pct,
               sum(has_internal_code::int)                            as internal_codes,
               sum((chains_cnt > 1)::int)                             as in_2plus_chains
        from products
    """)

    show(con, "Promotions per chain (latest snapshot)", """
        select s.chain,
               count(*)                                              as price_rows,
               round(100 * avg((p.promo_price is not null)::int), 1) as with_open_promo_pct,
               round(100 * avg((p.club_promo_price is not null)::int), 1) as with_club_promo_pct,
               round(100 * avg((p.best_price < p.price)::int), 1)    as cheaper_than_shelf_pct,
               round(median(100 * (1 - p.promo_price / p.price)) filter (where p.promo_price is not null), 1)
                                                                     as median_discount_pct
        from prices_latest p
        join (select distinct chain, chain_id from stores) s using (chain_id)
        group by s.chain order by s.chain
    """)

    pattern = f"%{args.q}%"
    # Rank by best price (with open promotions) per standard unit, only among rows sharing
    # the dominant std_unit (comparing per-liter with per-unit prices is meaningless).
    show(con, f"Cheapest rows for '{args.q}' by best price per standard unit", f"""
        with m as (
            select pr.name, p.price, p.promo_price, p.promo_min_qty as promo_qty, p.best_price,
                   p.best_price_per_std as per_std, p.std_unit, p.club_promo_price as club_price,
                   s.chain, s.name as store, s.city
            from prices_latest p
            join products pr using (barcode)
            join stores s using (chain_id, store_id)
            where pr.name ilike ?
        )
        select * from m
        where std_unit = (select mode(std_unit) from m)
        order by per_std, best_price
        limit {args.limit}
    """, [pattern])

    show(con, f"'{args.q}': cheapest store per product (with promotions), products in most stores", f"""
        with m as (
            select p.barcode, pr.name,
                   count(*) stores, min(p.price) min_shelf, min(p.best_price) min_best,
                   arg_min_null(p.promo_description, p.best_price) as deal,
                   arg_min_null(s.chain || ' / ' || s.name, p.best_price) cheapest_at
            from prices_latest p
            join products pr using (barcode)
            join stores s using (chain_id, store_id)
            where pr.name ilike ?
            group by all
        )
        select * from m order by stores desc limit {args.limit}
    """, [pattern])


if __name__ == "__main__":
    main()
