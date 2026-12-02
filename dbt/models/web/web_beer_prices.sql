-- For the beer map: per store, the cheapest offer per liter for each brand, plus
-- brand_id = 'all' (cheapest beer of any kind). Prices include open promotions
-- (best_price); club-only deals are shown separately. Stores without coordinates are dropped.
--
-- Volume: if the name states a pack volume that disagrees with the chain's quantity by > 1.5x,
-- the name wins. Branded offers whose shelf price per liter is below half the brand median
-- are flagged suspect (likely a wrong quantity) and never chosen as a store's cheapest.
with offers as (
    select
        bp.brand_id,
        p.chain_id, p.store_id, p.barcode, bp.name as product,
        p.price as shelf_price, p.promo_price, p.promo_min_qty, p.promo_description, p.promo_end_at,
        p.best_price, p.club_promo_price, p.club_promo_description,
        p.price / p.price_per_std as data_volume_l,
        bp.name_volume_l,
        p.snapshot_date
    from {{ ref('prices_latest') }} p
    join {{ ref('beer_products') }} bp using (barcode)
    where p.std_unit = 'l' and p.price_per_std > 0
),
vol as (
    select *,
        case when name_volume_l is not null
                  and (data_volume_l / name_volume_l not between 0.67 and 1.5)
             then name_volume_l else data_volume_l end as volume_l
    from offers
),
priced as (
    select *,
        cast(round(best_price / volume_l, 2) as decimal(12, 2))  as price_per_liter,
        shelf_price / volume_l                                    as shelf_per_liter
    from vol
),
flagged as (
    select *,
        brand_id is not null
            and shelf_per_liter < 0.5 * median(shelf_per_liter) over (partition by brand_id) as is_suspect
    from priced
),
per_brand as (
    select * from flagged where brand_id is not null and not is_suspect
    qualify row_number() over (partition by brand_id, chain_id, store_id
                               order by price_per_liter, best_price) = 1
),
per_all as (
    select * replace ('all' as brand_id) from flagged where not is_suspect
    qualify row_number() over (partition by chain_id, store_id
                               order by price_per_liter, best_price) = 1
)
select
    o.brand_id, o.chain_id, o.store_id, o.barcode, o.product,
    cast(round(o.volume_l, 3) as decimal(8, 3)) as volume_l,
    o.shelf_price, o.promo_price, o.promo_min_qty, o.promo_description, o.promo_end_at,
    o.best_price, o.price_per_liter, o.club_promo_price, o.club_promo_description, o.snapshot_date,
    s.chain, s.sub_chain_name, s.name as store_name, s.address, s.city,
    s.lat, s.lon, s.geo_precision
from (select * from per_brand union all select * from per_all) o
join {{ ref('stores') }} s using (chain_id, store_id)
where s.lat is not null
