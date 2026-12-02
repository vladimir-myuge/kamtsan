-- Promotion x item rows, latest PromoFull file per store per snapshot.
select
    chain,
    trim(chainid)                               as chain_id,
    try_cast(storeid as integer)                as store_id,
    trim(promotionid)                           as promotion_id,
    try_cast(groupid as integer)                as group_id,
    trim(itemcode)                              as barcode,
    try_cast(rewardtype as integer)             as reward_type,
    try_cast(discounttype as integer)           as discount_type,
    try_cast(minqty as double)                  as min_qty,
    try_cast(maxqty as double)                  as max_qty,
    try_cast(discountrate as double)            as discount_rate,
    try_cast(discountedprice as decimal(12, 3)) as discounted_price,
    try_cast(minpurchaseamount as double)       as min_purchase_amount,
    file_name,
    cast(snapshot_date as date)                 as snapshot_date
from {{ source('staged', 'promo_items') }}
where itemcode is not null and trim(itemcode) not in ('', '0000000000000')
  and snapshot_date = (select max(snapshot_date) from {{ source('staged', 'promo_items') }})   -- latest day only
{{ latest_file_only() }}
