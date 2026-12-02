{{ config(materialized='view') }}
-- Prices (with promotions) from the most recent snapshot of each store.
select p.*
from {{ ref('prices_effective') }} p
join (
    select chain_id, store_id, max(snapshot_date) as snapshot_date
    from {{ ref('prices') }}
    group by all
) l using (chain_id, store_id, snapshot_date)
