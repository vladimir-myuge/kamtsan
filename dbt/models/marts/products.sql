{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='barcode') }}
-- Incremental: barcodes seen in this run are replaced; others keep their last version.
-- One row per barcode; descriptive fields take the most common value across stores.
-- item_type = 0 codes are chain-internal and may collide between chains (has_internal_code).
select
    barcode,
    mode(item_name)             as name,
    mode(manufacturer)          as manufacturer,
    mode(quantity)              as quantity,
    mode(unit_of_measure)       as unit_of_measure,
    bool_or(item_type = 0)      as has_internal_code,
    count(distinct chain_id)    as chains_cnt,
    max(snapshot_date)          as snapshot_date   -- last seen
from {{ ref('stg_prices') }}
{% if is_incremental() %} where snapshot_date >= (select max(snapshot_date) from {{ this }}) {% endif %}
group by barcode
