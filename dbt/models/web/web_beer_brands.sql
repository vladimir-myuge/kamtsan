-- Brands for the beer map menu: top 10 by number of stores selling them, plus 'all'.
with cover as (
    select brand_id, count(distinct chain_id || '-' || store_id) as stores
    from {{ ref('web_beer_prices') }}
    where brand_id <> 'all'
    group by brand_id
),
top as (
    select c.*, b.name_en, b.name_he, row_number() over (order by stores desc, brand_id) as rank
    from cover c join {{ ref('beer_brands') }} b using (brand_id)
    qualify rank <= 10
)
select 'all' as brand_id, 'Cheapest beer' as name_en, 'הבירה הזולה ביותר' as name_he,
       (select count(distinct chain_id || '-' || store_id) from {{ ref('web_beer_prices') }}) as stores, 0 as rank
union all
select brand_id, name_en, name_he, stores, rank from top
order by rank
