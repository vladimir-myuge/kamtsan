-- Beer products and their brand. A product is beer if it matches a brand pattern
-- (dbt/seeds/beer_brands.csv) or has בירה/בירת in its name; malt drinks, shandy,
-- non-alcoholic beer and accessories are excluded.
-- name_volume_l: pack volume read from the name ("6*330", "330*6", "500 מ"ל", "1.5 ליטר"),
-- used to correct chains' quantity errors (e.g. a single 330 ml bottle published as 1.32 l).
with b as (select * from {{ ref('beer_brands') }}),
p as (
    select barcode, name, quantity, unit_of_measure
    from {{ ref('products') }}
    where not regexp_matches(name, 'מאלט|שנדי|ללא אלכוהול|0\.0|כוס|פותחן|חטיף|שוקולד|משחת|מגבונ|שמפו|סבון')
),
branded as (
    select p.barcode, b.brand_id
    from p
    join b on regexp_matches(lower(p.name), b.pattern)
          and (not b.needs_beer_word or regexp_matches(p.name, 'בירה|בירת|7\.9|בק\.|בקבוק|פחית|\*'))
    qualify row_number() over (partition by p.barcode order by b.brand_id) = 1
),
parsed as (
    select
        p.*,
        -- N*VOL or VOL*N with VOL in ml (pick the 3-digit side as ml)
        regexp_extract(name, '(\d{1,2})\s*\*\s*(\d{3})', 1)  as n1,
        regexp_extract(name, '(\d{1,2})\s*\*\s*(\d{3})', 2)  as v1,
        regexp_extract(name, '(\d{3})\s*\*\s*(\d{1,2})', 1)  as v2,
        regexp_extract(name, '(\d{3})\s*\*\s*(\d{1,2})', 2)  as n2,
        regexp_extract(name, '(^|[^\d.*])(\d{3})\s*(מ|ml|$)', 2)               as v3,
        regexp_extract(name, '(\d(\.\d+)?)\s*(ליטר|ל$|ל )', 1)               as l4
    from p
)
select
    barcode,
    name,
    br.brand_id,
    case
        when v1 <> '' then cast(n1 as int) * cast(v1 as int) / 1000.0
        when v2 <> '' then cast(n2 as int) * cast(v2 as int) / 1000.0
        when v3 <> '' and cast(v3 as int) between 150 and 1000 then cast(v3 as int) / 1000.0
        when l4 <> '' and cast(l4 as double) between 0.5 and 5 then cast(l4 as double)
    end as name_volume_l
from parsed
left join branded br using (barcode)
where br.brand_id is not null or regexp_matches(name, 'בירה|בירת')
