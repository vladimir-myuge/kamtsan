-- One row per store per snapshot, cleaned.
select
    chain,
    trim(chainid)                       as chain_id,
    {{ clean_text('chainname') }}       as chain_name,
    try_cast(subchainid as integer)     as sub_chain_id,
    {{ clean_text('subchainname') }}    as sub_chain_name,
    try_cast(storeid as integer)        as store_id,
    {{ clean_text('storename') }}       as name,
    regexp_replace({{ clean_text('address') }}, '\s+', ' ', 'g') as address,   -- some addresses contain newlines
    {{ clean_text('city') }}            as city_raw,
    {{ clean_text('zipcode') }}         as zip_code,
    try_cast(storetype as integer)      as store_type,
    cast(snapshot_date as date)         as snapshot_date
from {{ source('staged', 'stores') }}
where try_cast(storeid as integer) is not null
  and snapshot_date = (select max(snapshot_date) from {{ source('staged', 'stores') }})   -- latest day only
