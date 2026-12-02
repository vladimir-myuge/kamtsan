{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key=['chain_id', 'store_id']) }}
-- Incremental: stores in this run's files are replaced; stores missing from it keep their last version.
-- Latest known version of every store. lat/lon come from seed store_geo (python -m kamtsan.geocode);
-- geo_precision: street | city (city centre fallback) | null (not geocoded yet / address changed).
with ranked as (
    select *, row_number() over (partition by chain_id, store_id order by snapshot_date desc) as rn
    from {{ ref('stg_stores') }}
)
select
    r.chain_id,
    r.store_id,
    r.chain,
    r.chain_name,
    r.sub_chain_id,
    r.sub_chain_name,
    r.name,
    r.address,
    coalesce(s.city_name_he, r.city_raw)    as city,
    try_cast(r.city_raw as integer)         as city_code,
    r.zip_code,
    g.lat,
    g.lon,
    case when g.lat is not null then g.precision end as geo_precision,
    r.snapshot_date
from ranked r
left join {{ ref('settlements') }} s on s.city_code = try_cast(r.city_raw as integer)
-- only trust coordinates geocoded for the current address
left join {{ ref('store_geo') }} g
       on g.chain_id = r.chain_id and g.store_id = r.store_id
      and trim(regexp_replace(coalesce(g.address, ''), '\s+', ' ', 'g')) = coalesce(r.address, '')
where r.rn = 1
