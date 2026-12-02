-- Promotion headers, latest PromoFull file per store per snapshot.
select
    chain,
    trim(chainid)                                       as chain_id,
    try_cast(storeid as integer)                        as store_id,
    trim(promotionid)                                   as promotion_id,
    {{ clean_text('promotiondescription') }}            as description,
    {{ clean_text('remarks') }}                         as remarks,
    try_cast(promotionstartdatetime as timestamp)       as start_at,
    try_cast(promotionenddatetime as timestamp)         as end_at,
    {{ clean_text('clubid') }}                          as club_raw,
    -- "0", "0 - כלל הלקוחות" = all customers; anything else is a club / credit card / employees deal
    coalesce(not regexp_matches(trim(clubid), '^0(\D|$)'), false)   as is_club_only,
    coalesce(trim(additionaliscoupon) = '1', false)     as requires_coupon,
    coalesce(trim(allowmultiplediscounts) = '1', false) as allow_multiple_discounts,
    try_cast(promotionupdatetime as timestamp)          as promotion_updated_at,
    file_name,
    cast(snapshot_date as date)                         as snapshot_date
from {{ source('staged', 'promos') }}
where promotionid is not null
  and snapshot_date = (select max(snapshot_date) from {{ source('staged', 'promos') }})   -- latest day only
{{ latest_file_only() }}
