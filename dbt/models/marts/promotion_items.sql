-- Latest snapshot only; only rows with a usable promo_unit_price are kept (gifts/coupons
-- without an item price are dropped to save space).
-- Which barcodes a promotion covers in a store, and the per-unit price it gives.
--
-- Semantics of reward_type were inferred from the data (descriptions vs numbers), not from a spec:
--   1          "N ב-X"            discounted_price = total for min_qty units
--   3          "ב-X"              discounted_price = price per unit (per kg when min_qty < 1)
--   2          percent off        discounted_price = price after discount (Dor Alon);
--                                 at Shufersal it is a gift coupon (rate 100, price 0)
--   10         mixed: "N ב-X" (total), "1+1", "second at 50%", gift coupons
--   0, 6, 12   gifts, coupons, basket-level deals; no item price
-- promo_unit_price is set only where it is unambiguous:
--   * bundle of >= 2 units with a total price   -> discounted_price / min_qty
--   * reward_type 1/2/3 with a single unit      -> discounted_price
-- and only if it is below the regular price but not below 20% of it (guards against
-- gift/coupon rows and bad data). Everything else keeps promo_unit_price NULL.
with i as (
    select i.*, p.description, p.start_at, p.end_at, p.club_raw, p.is_club_only, p.requires_coupon
    from (select * from {{ ref('stg_promo_items') }}) i
    join {{ ref('promotions') }} p using (chain_id, store_id, promotion_id, snapshot_date)
),
priced as (
    select
        i.*,
        r.price as regular_price,
        case
            when discounted_price > 0 and min_qty >= 2 and min_qty = floor(min_qty)
                then discounted_price / min_qty
            when discounted_price > 0 and reward_type in (1, 2, 3) and coalesce(min_qty, 1) <= 1
                then discounted_price
        end as raw_unit_price
    from i
    left join {{ ref('prices') }} r using (chain_id, store_id, barcode, snapshot_date)
)
select
    chain_id,
    store_id,
    promotion_id,
    barcode,
    group_id,
    reward_type,
    discount_type,
    min_qty,
    max_qty,
    discount_rate,
    discounted_price,
    regular_price,
    cast(round(case
        when raw_unit_price < regular_price and raw_unit_price >= 0.2 * regular_price then raw_unit_price
    end, 2) as decimal(12, 2))                                         as promo_unit_price,
    description,
    start_at,
    end_at,
    snapshot_date between cast(start_at as date) and cast(end_at as date) as is_active,
    is_club_only,
    club_raw,
    requires_coupon,
    coalesce(min_purchase_amount, 0) > 0                               as requires_min_purchase,
    min_purchase_amount,
    snapshot_date
from priced
where raw_unit_price < regular_price and raw_unit_price >= 0.2 * regular_price
qualify row_number() over (
    partition by chain_id, store_id, promotion_id, barcode, snapshot_date
    order by group_id
) = 1
