{#
  A store can publish several Full files per day; keep only rows of the latest one
  per chain/store/snapshot_date. File names end with a timestamp, so max() works
  within one chain and store.
#}
{% macro latest_file_only(store_col='storeid') -%}
qualify file_name = max(file_name) over (partition by chain, {{ store_col }}, snapshot_date)
{%- endmacro %}
