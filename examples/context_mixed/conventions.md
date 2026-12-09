---
title: House rules for claims analysis
always: true
---
These rules apply to every cost and utilization question.

- Report cost on paid amount unless the question says allowed or billed.
- Reversed claim lines (claim_status = 'REVERSED') are excluded from every cost and utilization metric.
- Denied lines carry zero dollars but still exist as rows. Leave them out of visit counts.
- A year means incurred year (service_date), not paid year, unless stated.
- A member month is one row in fact_member_month. Never count distinct members as a substitute.
- Never join fact_claim straight to fact_member_month. Aggregate each to the shared dimension first, then join.
