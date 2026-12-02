{{ config(materialized='view') }}
-- Input of snapshot price_history: today's prices plus a carry-over for stores that published
-- nothing today.
--
-- The snapshot uses hard_deletes='invalidate', so an item missing from this view gets its history
-- row closed (valid_to set). That is right when the store's file arrived and the item is not in it
-- (delisted), and wrong when the whole store or chain failed to download. So for every store absent
-- from today's data we feed back its current history rows unchanged: nothing is closed for it.
--
-- price_history is looked up by name, not ref(), to avoid a cycle in the DAG; on the very first run
-- it does not exist yet and only today's rows are used.
{% set hist = adapter.get_relation(database=target.database, schema=target.schema, identifier='price_history') if execute else none %}
with today as (
    select chain_id, store_id, barcode, price, promo_price, promo_min_qty, club_promo_price,
           snapshot_date as observed_on
    from {{ ref('prices_effective') }}
)
{% if hist %}
, carried as (
    select h.chain_id, h.store_id, h.barcode, h.price, h.promo_price, h.promo_min_qty, h.club_promo_price,
           h.observed_on
    from {{ hist }} h
    where h.valid_to is null
      and not exists (select 1 from today t where t.chain_id = h.chain_id and t.store_id = h.store_id)
)
select * from today
union all
select * from carried
{% else %}
select * from today
{% endif %}
