{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='snapshot_date') }}
-- Promotion headers per store and snapshot (history, like prices).
select
    chain_id,
    store_id,
    promotion_id,
    description,
    remarks,
    start_at,
    end_at,
    club_raw,
    is_club_only,
    requires_coupon,
    allow_multiple_discounts,
    promotion_updated_at,
    snapshot_date
from {{ ref('stg_promos') }}
{% if is_incremental() %} where snapshot_date >= (select max(snapshot_date) from {{ this }}) {% endif %}
qualify row_number() over (
    partition by chain_id, store_id, promotion_id, snapshot_date
    order by promotion_updated_at desc nulls last
) = 1
