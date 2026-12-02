{{ config(materialized='view') }}
-- Current prices with promotions. prices_effective already holds only the latest day;
-- this view is kept as the stable name used by the report and the web models.
select * from {{ ref('prices_effective') }}
