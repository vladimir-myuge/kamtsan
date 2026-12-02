{# Trim and turn the chains' "unknown" placeholders into NULL. #}
{% macro clean_text(col) -%}
  case when trim({{ col }}) in ('', 'לא ידוע', 'Unknown', 'לא מנהל', 'לא מנהל יחידת מידה') then null
       else trim({{ col }}) end
{%- endmacro %}

{# Positive number or NULL. #}
{% macro pos_num(col) -%}
  case when try_cast(trim({{ col }}) as double) > 0 then try_cast(trim({{ col }}) as decimal(12, 3)) end
{%- endmacro %}

{#
  Map the many spellings of a unit to g / kg / ml / l / unit / m.
  Works for both UnitQty ("גרמים") and UnitOfMeasure ("100 גרם", "1 קילוגרם").
  Order matters: kilo/milli before liter/gram.
#}
{% macro norm_unit(col) -%}
  case
    when {{ col }} is null then null
    when regexp_matches({{ col }}, 'קילו|ק"ג|ק''''ג|קג') then 'kg'
    when regexp_matches({{ col }}, 'מיליליטר|מ"ל|מ''''ל|מל') then 'ml'
    when regexp_matches({{ col }}, 'ליטר') then 'l'
    when regexp_matches({{ col }}, 'גרם|גר') then 'g'
    when regexp_matches({{ col }}, 'יחיד|יח|מארז') then 'unit'
    when regexp_matches({{ col }}, 'מטר') then 'm'
  end
{%- endmacro %}

{# Leading number of a UnitOfMeasure like "100 גרם" -> 100; no number -> 1. #}
{% macro unit_basis(col) -%}
  coalesce(try_cast(nullif(regexp_extract(trim({{ col }}), '^([0-9]+(\.[0-9]+)?)', 1), '') as double), 1)
{%- endmacro %}

{# Plausible pack size in standard units (kg / l / unit / m). #}
{% macro sane_pack(qty, unit) -%}
  (case when {{ unit }} in ('kg', 'l') then {{ qty }} between 0.005 and 25
        when {{ unit }} = 'unit'       then {{ qty }} between 1 and 200
        when {{ unit }} = 'm'          then {{ qty }} between 0.1 and 1000
        else false end)
{%- endmacro %}
