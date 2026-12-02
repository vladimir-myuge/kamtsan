{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='snapshot_date') }}
-- Incremental: each run (re)writes its snapshot_date; older snapshots stay (history).
-- Price history: one row per chain/store/barcode/snapshot.
-- unit_price: as published by the chain, per <unit_price_basis> <unit_price_unit> (e.g. per 100 g).
-- price_per_std: computed by us, price per 1 kg / 1 l / 1 unit / 1 m (std_unit). First usable of:
--   1. price / this row's quantity (non-weighted items, agreeing with the reference below);
--   2. price / the barcode's reference quantity (most common sane quantity across all stores);
--   3. the published unit_price rescaled to the standard unit.
-- A candidate counts only if the pack is plausible (see sane_pack). Some chains, notably
-- Super Yuda, publish e.g. quantity 500 with unit "יחידה" or unit_price 0.02 per 100 ml.
with p as (
    select
        *,
        case when unit_of_measure in ('g', 'ml') then quantity / 1000 else quantity end as qty_std,
        case
            when unit_of_measure in ('g', 'kg') then 'kg'
            when unit_of_measure in ('ml', 'l') then 'l'
            else unit_of_measure
        end as qty_std_unit,
        case
            when unit_price_unit in ('g', 'ml') then unit_price / unit_price_basis * 1000
            when unit_price_unit is not null    then unit_price / unit_price_basis
        end as published_per_std,
        case
            when unit_price_unit in ('g', 'kg') then 'kg'
            when unit_price_unit in ('ml', 'l') then 'l'
            else unit_price_unit
        end as published_std_unit
    from {{ ref('stg_prices') }}
    {% if is_incremental() %} where snapshot_date >= (select max(snapshot_date) from {{ this }}) {% endif %}
),
ref_qty as (
    select barcode, mode(qty_std) as ref_qty, mode(qty_std_unit) as ref_unit
    from p
    where not is_weighted and {{ sane_pack('qty_std', 'qty_std_unit') }}
    group by barcode
),
c as (
    select
        p.*,
        r.ref_qty,
        r.ref_unit,
        -- the row's own quantity, unless it disagrees with the barcode reference by > 1.5x
        not is_weighted and {{ sane_pack('qty_std', 'qty_std_unit') }}
            and (r.ref_qty is null or (qty_std_unit = r.ref_unit
                                       and qty_std / r.ref_qty between 0.67 and 1.5))   as row_qty_ok,
        not is_weighted and r.ref_qty is not null                                       as ref_qty_ok,
        -- published unit price: plausible pack, and if the row has a quantity, the pack size it
        -- implies must match it (unit unknown -> read quantity in the published unit's scale)
        published_per_std > 0 and {{ sane_pack('price / published_per_std', 'published_std_unit') }}
            and (quantity is null or (price / published_per_std) / (
                    case when coalesce(unit_of_measure, unit_price_unit) in ('g', 'ml')
                         then quantity / 1000 else quantity end) between 0.67 and 1.5)
                                                                                        as published_ok
    from p
    left join ref_qty r using (barcode)
)
select
    chain_id,
    store_id,
    barcode,
    price,
    unit_price,
    unit_price_unit,
    unit_price_basis,
    cast(round(case
        when row_qty_ok   then price / qty_std
        when ref_qty_ok   then price / ref_qty
        when published_ok then published_per_std
    end, 2) as decimal(12, 2))                                                          as price_per_std,
    case
        when row_qty_ok   then qty_std_unit
        when ref_qty_ok   then ref_unit
        when published_ok then published_std_unit
    end                                                                                 as std_unit,
    case
        when row_qty_ok   then 'row_quantity'
        when ref_qty_ok   then 'barcode_reference_quantity'
        when published_ok then 'published_unit_price'
    end                                                                                 as price_per_std_source,
    is_weighted,
    price_updated_at,
    snapshot_date
from c
qualify row_number() over (
    partition by chain_id, store_id, barcode, snapshot_date
    order by price_updated_at desc nulls last
) = 1
