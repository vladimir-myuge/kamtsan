{# Small generic tests so no dbt packages are needed. #}

{% test unique_combo(model, columns) %}
select {{ columns | join(', ') }}, count(*) as n
from {{ model }}
group by all
having count(*) > 1
{% endtest %}

{# Every (columns) tuple in model exists in `to`. #}
{% test relationships_combo(model, to, columns) %}
select distinct {% for c in columns %}m.{{ c }}{% if not loop.last %}, {% endif %}{% endfor %}
from {{ model }} m
left join {{ to }} t using ({{ columns | join(', ') }})
where t.{{ columns[0] }} is null
{% endtest %}
