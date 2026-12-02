-- One row per item per store per snapshot, typed and cleaned.
with src as (
    select
        chain,
        trim(chainid)                           as chain_id,
        try_cast(storeid as integer)            as store_id,
        trim(itemcode)                          as barcode,
        try_cast(itemtype as integer)           as item_type,     -- 0 = chain-internal code
        {{ clean_text('itemname') }}            as item_name,
        {{ clean_text('manufacturename') }}     as manufacturer,
        {{ pos_num('quantity') }}               as quantity,
        {{ clean_text('unitqty') }}             as unit_qty_raw,
        {{ clean_text('unitofmeasure') }}       as unit_price_unit_raw,
        {{ pos_num('itemprice') }}              as price,
        {{ pos_num('unitofmeasureprice') }}     as unit_price,
        coalesce(trim(bisweighted) = '1', false) as is_weighted,
        try_cast(priceupdatetime as timestamp)  as price_updated_at,
        cast(snapshot_date as date)             as snapshot_date
    from {{ source('staged', 'prices') }}
    where snapshot_date = (select max(snapshot_date) from {{ source('staged', 'prices') }})   -- latest day only
    {{ latest_file_only() }}
)
select
    *,
    {{ norm_unit('unit_qty_raw') }}             as unit_of_measure,
    {{ norm_unit('unit_price_unit_raw') }}      as unit_price_unit,
    {{ unit_basis('unit_price_unit_raw') }}     as unit_price_basis
from src
where barcode is not null and store_id is not null and price is not null
