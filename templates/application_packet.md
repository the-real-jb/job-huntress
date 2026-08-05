# Application Packet: {{ job.role_title | default("Unknown Role", true) }}

**Company:** {{ job.company | default("Unknown", true) }}
**Location:** {{ job.location | default("Not stated", true) }} ({{ job.remote_status.value }})
**Contract type:** {{ job.contract_type.value }}
**Compensation:** {{ job.compensation.text | default("Not listed", true) }}
**Created:** {{ created_at }}

## Job Summary

{{ summary }}

## Fit Score: {{ fit.total }}/100 (Grade {{ fit.grade.value }})

| Component | Awarded | Possible | Reason | Matched terms |
|---|---|---|---|---|
{% for c in fit.components %}
| {{ c.name }} | {{ c.awarded }} | {{ c.possible }} | {{ c.reason }} | {{ c.matched_terms | join(", ") or "-" }} |
{% endfor %}

## Recommended Resume Variant

**{{ choice.variant_name }}** — {{ choice.rationale }}
{% if choice.runner_up %}
Runner-up: {{ choice.runner_up }}
{% endif %}

## Tailored Summary

{{ tailored_summary }}

## Skills to Emphasize

{% for skill in skills_to_emphasize %}
- {{ skill }}
{% endfor %}

## Risk and Gap Notes

**Risk level:** {{ red_flags.risk_level.value }} — **Recommendation:** {{ red_flags.recommendation.value }}

{% if red_flags.red_flags %}
{% for flag in red_flags.red_flags %}
- {{ flag }}
{% endfor %}
{% else %}
No red flags detected.
{% endif %}

{% if weak_points %}
### Weak points

{% for point in weak_points %}
- {{ point }}
{% endfor %}
{% endif %}

## Recruiter Message

{{ recruiter_message }}

{% if cover_letter %}
## Cover Letter

{{ cover_letter }}
{% endif %}

{% if enrichment_note or information_needed %}
## Enrichment

{% if enrichment_note %}
{{ enrichment_note }}
{% else %}
The cover letter and checklist below draw on the LLM's general training-data knowledge of this
company, not live research -- verify anything you rely on before you send this.
{% endif %}
{% if information_needed %}

### Research Checklist

Verify these yourself before you apply -- the LLM could not confirm them from training data:

{% for item in information_needed %}
- [ ] {{ item }}
{% endfor %}
{% endif %}
{% endif %}

## Manual Application Checklist

- [ ] Review every generated line above for factual accuracy
- [ ] Confirm the posting is still open
- [ ] Attach the {{ choice.variant_name }} resume variant
- [ ] Submit the application **manually** on the employer's site
- [ ] Mark this job as `applied` via `python -m app` once submitted

## Follow-Up

Provisional follow-up date: **{{ follow_up_date }}** (5 business days from packet creation).
This is recalculated from the real application date when status moves to `applied`.
