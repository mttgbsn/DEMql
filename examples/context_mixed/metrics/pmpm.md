---
title: PMPM (per member per month)
kind: metric
synonyms: [cost PMPM, per member per month, medical PMPM]
---
PMPM is paid medical cost divided by member months, over the same members and the same period.

How we compute it: sum paid amount on non-reversed claim lines from fact_claim, and count rows
from fact_member_month, each grouped separately to the dimension asked for (client, funding type,
state). Then join the two results and divide. Start from the member-month side with a left join,
so a group with members but no claims shows a PMPM of zero instead of disappearing.

Common mistake: joining claims to member months row by row. That multiplies the dollars.
