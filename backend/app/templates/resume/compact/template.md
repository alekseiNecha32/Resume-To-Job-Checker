# {{ name }}

{{ contact | join(' | ') }}

{% for section in sections %}
## {{ section.title }}

{% if section.layout == 'paragraph' %}
{{ section.get('items', []) | map(attribute='text') | join(' ') }}
{% elif section.layout == 'inline-list' %}
{{ section.get('items', []) | map(attribute='text') | join(', ') }}
{% elif section.layout == 'plain-lines' %}
{% for item in section.get('items', []) %}
{{ item.text }}

{% endfor %}
{% else %}
{% for item in section.get('items', []) %}
{% if item.type == 'header' %}
**{{ item.text }}**

{% else %}
- {{ item.text }}
{% endif %}
{% endfor %}
{% endif %}

{% endfor %}
