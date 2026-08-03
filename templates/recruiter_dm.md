Hi {{ recruiter_name | default("there") }},

{% if role_title %}I'm interested in the {{ role_title }} role{% if company %} with {{ company }}{% endif %}.{% else %}I'm interested in this opportunity{% if company %} with {{ company }}{% endif %}.{% endif %} My background is in SDET / QA automation, with hands-on experience across API testing, E2E automation, regression strategy, CI/CD, and fintech-quality workflows.

{% if top_matches %}This role stood out because it combines {{ top_matches | join(", ") }}. {% endif %}I'm currently focused on AI quality engineering, LLM/RAG validation, agent workflow testing, governance evidence, and production-readiness controls.

I'd be glad to discuss how my QA automation and enterprise testing background maps to this engagement.

Best,
JB
