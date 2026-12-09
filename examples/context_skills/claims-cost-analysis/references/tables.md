# Tables and joins

**fact_claim** (one row per claim line): claim_line_id, member_id, provider_id, service_date,
claim_status (PAID, DENIED, REVERSED), place_of_service (INPATIENT, OUTPATIENT, ER, OFFICE),
allowed_amt, paid_amt.

**fact_member_month** (one row per member per enrolled month): member_id, month_start.

**dim_member** (one row per member): member_id, client_name, funding_type (ASO or FI), state.

**dim_provider** (one row per provider): provider_id, specialty, network_status (IN or OUT).

Joins, all many-to-one: fact_claim.member_id = dim_member.member_id;
fact_claim.provider_id = dim_provider.provider_id; fact_member_month.member_id = dim_member.member_id.
