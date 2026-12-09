---
name: claims-cost-analysis
description: Use for any question about medical cost, paid or allowed amounts, PMPM, cost by client, funding type, specialty or network status.
---

# Claims cost analysis

## Rules that always apply
- Cost means plan paid amount (`fact_claim.paid_amt`) unless the question says allowed.
- Exclude reversed lines: `claim_status <> 'REVERSED'`.
- A year means incurred year, taken from `service_date`.

## PMPM
PMPM is paid medical cost divided by member months for the same group and period.
Aggregate cost from `fact_claim` and member months from `fact_member_month` separately to the
requested grouping, then join the two results and divide. Left join from the member-month side
so groups with no claims show zero. Never join the two fact tables row by row.

## Where things live
See `references/tables.md` for tables, columns and join keys.
