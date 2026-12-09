---
name: utilization-analysis
description: Use for questions about visit counts and rates, such as ER visits per 1,000 members, by state, client or month.
---

# Utilization analysis

- Count only paid lines for visits: `claim_status = 'PAID'`. Denied lines are not visits.
- ER visits are lines with `place_of_service = 'ER'`.
- Rate per 1,000 members per year = visits times 12,000, divided by member months.
- Aggregate visits and member months separately to the requested grouping, then join.
