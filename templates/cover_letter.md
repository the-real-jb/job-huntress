Dear {{ recruiter_name | default("Hiring Team") }},

{% if role_title %}
I'm writing regarding the {{ role_title }} role{% if company %} at {{ company }}{% endif %}.
{% else %}
I'm writing regarding this opportunity{% if company %} at {{ company }}{% endif %}.
{% endif %}

{{ variant_summary }}

{% if top_matches %}My most relevant overlap with this posting: {{ top_matches | join(", ") }}. {% endif %}I've owned test frameworks end to end, built API and E2E automation suites, and worked in regulated fintech environments where release evidence and audit readiness matter.

I'd welcome the chance to discuss how this background applies to your team's needs.

Best regards,
JB
