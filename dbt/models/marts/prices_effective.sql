{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='snapshot_date') }}
-- Regular price + best active promotion per chain/store/barcode/snapshot.
--   promo_*      best deal open to everyone: no club, no coupon, no minimum basket
--   club_promo_* best deal that needs a club / credit card / coupon (no minimum basket)
--   best_price   min(price, promo_price): what anyone pays per unit, buying promo_min_qty units
--   best_price_per_std  price_per_std scaled by best_price / price
-- arg_min_null, not arg_min: arg_min skips rows whose *argument* is NULL and would mix rows.
with active as (
    select *
    from {{ ref('promotion_items') }}
    where is_active
      {% if is_incremental() %} and snapshot_date >= (select max(snapshot_date) from {{ this }}) {% endif %} and promo_unit_price is not null and not requires_min_purchase
),
open_best as (
    select chain_id, store_id, barcode, snapshot_date,
           arg_min_null(promo_unit_price, promo_unit_price) as promo_price,
           arg_min_null(min_qty, promo_unit_price)          as promo_min_qty,
           arg_min_null(description, promo_unit_price)      as promo_description,
           arg_min_null(end_at, promo_unit_price)           as promo_end_at
    from active
    where not is_club_only and not requires_coupon
    group by all
),
club_best as (
    select chain_id, store_id, barcode, snapshot_date,
           arg_min_null(promo_unit_price, promo_unit_price) as club_promo_price,
           arg_min_null(min_qty, promo_unit_price)          as club_promo_min_qty,
           arg_min_null(description, promo_unit_price)      as club_promo_description,
           arg_min_null(club_raw, promo_unit_price)         as club_promo_club,
           arg_min_null(requires_coupon, promo_unit_price)  as club_promo_requires_coupon
    from active
    where is_club_only or requires_coupon
    group by all
)
select
    p.*,
    o.promo_price,
    o.promo_min_qty,
    o.promo_description,
    o.promo_end_at,
    c.club_promo_price,
    c.club_promo_min_qty,
    c.club_promo_description,
    c.club_promo_club,
    c.club_promo_requires_coupon,
    least(p.price, coalesce(o.promo_price, p.price))                           as best_price,
    cast(round(p.price_per_std * least(p.price, coalesce(o.promo_price, p.price)) / p.price, 2)
         as decimal(12, 2))                                                    as best_price_per_std
from (select * from {{ ref('prices') }} {% if is_incremental() %} where snapshot_date >= (select max(snapshot_date) from {{ this }}) {% endif %}) p
left join open_best o using (chain_id, store_id, barcode, snapshot_date)
left join club_best c using (chain_id, store_id, barcode, snapshot_date)
