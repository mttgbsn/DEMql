/* DEMql engine: Jellyfishology (semantic layer) + synthetic data + query planner. Runs in the browser. */
const DEM = (() => {
  // ---------- seeded random ----------
  function rng(seed) { let a = seed >>> 0; return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
  const R = rng(20261204);
  const pick = a => a[Math.floor(R() * a.length)];
  const wpick = (items, w) => { let s = 0; for (const x of w) s += x; let r = R() * s; for (let i = 0; i < items.length; i++) { r -= w[i]; if (r <= 0) return items[i]; } return items[items.length - 1]; };
  const pois = lam => { const L = Math.exp(-lam); let k = 0, p = 1; do { k++; p *= R(); } while (p > L); return k - 1; };
  const logn = s => Math.exp((R() + R() + R() - 1.5) * s * 1.15);

  // ---------- Jellyfishology: entities ----------
  const ENT = {
    claim:   { label: 'Medical Claims',   short: 'Claims',        table: 'fact_claim',         alias: 'c',  role: 'fact', date: 'service_date', grain: 'one row per claim line', desc: 'Adjudicated medical claim lines with allowed and paid amounts.', gotcha: 'Reversed lines are excluded from every cost metric. Denied lines pay $0 but still count as rows.' },
    rx:      { label: 'Pharmacy Claims',  short: 'Pharmacy',      table: 'fact_rx_claim',      alias: 'r',  role: 'fact', date: 'fill_date', grain: 'one row per prescription fill', desc: 'Paid pharmacy fills.', gotcha: 'Rebates are not netted out of paid amount.' },
    mm:      { label: 'Member Months',    short: 'Member Months', table: 'fact_member_month',  alias: 'mm', role: 'fact', date: 'month_start', grain: 'one row per member per enrolled month', desc: 'Enrollment exposure. The denominator for every PMPM and per-1,000 metric.', gotcha: 'Never join this straight to a claims fact. Aggregate each side first, then join.' },
    premium: { label: 'Premium',          short: 'Premium',       table: 'fact_premium',       alias: 'pr', role: 'fact', date: 'month_start', grain: 'one row per fully insured member per month', desc: 'Billed premium for fully insured business.', gotcha: 'Self-funded (ASO) clients have no premium rows.' },
    auth:    { label: 'Prior Authorizations', short: 'Prior Auths', table: 'fact_prior_auth',  alias: 'a',  role: 'fact', date: 'request_date', grain: 'one row per authorization request', desc: 'Prior authorization requests, decisions and turnaround.', gotcha: 'Turnaround is measured in calendar days from request to decision.' },
    program: { label: 'Care Programs',    short: 'Care Programs', table: 'fact_care_program',  alias: 'cp', role: 'fact', date: 'identified_date', grain: 'one row per member per program per year', desc: 'Members identified for a care program and whether they engaged.', gotcha: 'Identified is not engaged. Use the engaged flag.' },
    call:    { label: 'Service Calls',    short: 'Service Calls', table: 'fact_service_call',  alias: 'sc', role: 'fact', date: 'call_date', grain: 'one row per inbound call', desc: 'Customer service calls with reason and resolution.', gotcha: 'Transfers are counted once, on the first call.' },
    member:  { label: 'Members',          short: 'Members',       table: 'dim_member',         alias: 'm',  role: 'dim', grain: 'one row per member', desc: 'Member attributes: state, age band, chronic condition.', gotcha: 'This is the hub. Every fact reaches clients and products through it.' },
    client:  { label: 'Clients',          short: 'Clients',       table: 'dim_client',         alias: 'cl', role: 'dim', grain: 'one row per employer client', desc: 'Employer groups with funding type and market segment.', gotcha: 'Funding type is ASO (self-funded) or Fully Insured.' },
    product: { label: 'Products',         short: 'Products',      table: 'dim_product',        alias: 'p',  role: 'dim', grain: 'one row per plan product', desc: 'Plan products members are enrolled in.', gotcha: '' },
    provider:{ label: 'Providers',        short: 'Providers',     table: 'dim_provider',       alias: 'pv', role: 'dim', grain: 'one row per rendering provider', desc: 'Provider specialty and network status.', gotcha: 'Network status is as of the service date.' },
    drug:    { label: 'Drugs',            short: 'Drugs',         table: 'dim_drug',           alias: 'd',  role: 'dim', grain: 'one row per drug', desc: 'Drug class and formulary tier.', gotcha: 'Tier is Generic, Brand or Specialty.' },
    dx:      { label: 'Diagnoses',        short: 'Diagnoses',     table: 'dim_diagnosis',      alias: 'dx', role: 'dim', grain: 'one row per diagnosis code', desc: 'Diagnosis codes rolled up to a clinical category.', gotcha: 'Category comes from the primary diagnosis only.' },
  };
  // many-to-one joins only: [from, to, key]
  const JOINS = [
    ['claim', 'member', 'member_id'], ['rx', 'member', 'member_id'], ['mm', 'member', 'member_id'], ['premium', 'member', 'member_id'],
    ['auth', 'member', 'member_id'], ['program', 'member', 'member_id'], ['call', 'member', 'member_id'],
    ['member', 'client', 'client_id'], ['member', 'product', 'product_id'],
    ['claim', 'provider', 'provider_id'], ['auth', 'provider', 'provider_id'], ['rx', 'drug', 'drug_id'], ['claim', 'dx', 'diagnosis_id'],
  ];
  function path(from, to) { // directed BFS along many-to-one joins (prevents fan-out)
    if (from === to) return [];
    const prev = { [from]: null }, queue = [from];
    while (queue.length) {
      const cur = queue.shift();
      for (const j of JOINS) if (j[0] === cur && !(j[1] in prev)) { prev[j[1]] = j; if (j[1] === to) { const out = []; let n = to; while (prev[n]) { out.unshift(prev[n]); n = prev[n][0]; } return out; } queue.push(j[1]); }
    }
    return null;
  }

  // ---------- attributes you can group or filter by ----------
  const pad = n => String(n).padStart(2, '0');
  const ATTR = {
    client:    { label: 'Client', ent: 'client', sql: 'cl.client_name', get: r => r.m.client.name },
    funding:   { label: 'Funding type', ent: 'client', sql: 'cl.funding_type', get: r => r.m.client.funding },
    segment:   { label: 'Segment', ent: 'client', sql: 'cl.segment', get: r => r.m.client.segment },
    product:   { label: 'Product', ent: 'product', sql: 'p.product_name', get: r => r.m.product.name },
    state:     { label: 'State', ent: 'member', sql: 'm.state', get: r => r.m.state },
    age:       { label: 'Age band', ent: 'member', sql: 'm.age_band', get: r => r.m.age, ordered: true },
    condition: { label: 'Chronic condition', ent: 'member', sql: 'm.chronic_condition', get: r => r.m.cond },
    specialty: { label: 'Specialty', ent: 'provider', sql: 'pv.specialty', get: r => r.pv.specialty },
    network:   { label: 'Network status', ent: 'provider', sql: 'pv.network_status', get: r => r.pv.network },
    drug_class:{ label: 'Drug class', ent: 'drug', sql: 'd.drug_class', get: r => r.d.cls },
    tier:      { label: 'Tier', ent: 'drug', sql: 'd.tier', get: r => r.d.tier },
    dx:        { label: 'Diagnosis category', ent: 'dx', sql: 'dx.category', get: r => r.dx.cat },
    pos:       { label: 'Place of service', ent: 'claim', sql: 'c.place_of_service', get: r => r.pos },
    svc:       { label: 'Service type', ent: 'auth', sql: 'a.service_type', get: r => r.svc },
    program:   { label: 'Program', ent: 'program', sql: 'cp.program_name', get: r => r.prog },
    reason:    { label: 'Call reason', ent: 'call', sql: 'sc.call_reason', get: r => r.reason },
    month:     { label: 'Month', time: 'month', get: r => r.yr + '-' + pad(r.mo), ordered: true },
    year:      { label: 'Year', time: 'year', get: r => r.yr, ordered: true },
  };
  const attrSql = (k, f) => { const a = ATTR[k], al = ENT[f].alias, dc = ENT[f].date; return a.time === 'month' ? `DATE_TRUNC('month', ${al}.${dc})` : a.time === 'year' ? `YEAR(${al}.${dc})` : a.sql; };
  const avail = (f, k) => { const a = ATTR[k]; return !!a.time || a.ent === f || path(f, a.ent) !== null; };

  // ---------- metrics ----------
  const MEDPAID = { f: 'claim', w: r => r.status !== 'REVERSED', wsql: "c.claim_status <> 'REVERSED'", v: r => r.paid, vsql: 'c.paid_amt' };
  const RXPAID = { f: 'rx', v: r => r.paid, vsql: 'r.paid_amt' };
  const MMS = { f: 'mm' };
  const PAIDLINE = (extra, sql) => ({ f: 'claim', w: r => r.status === 'PAID' && extra(r), wsql: "c.claim_status = 'PAID' AND " + sql });
  const GROUPS = [
    { id: 'service', label: 'Service' }, { id: 'care', label: 'Care' }, { id: 'access', label: 'Access' }, { id: 'cost', label: 'Cost' },
    { id: 'util', label: 'Utilization' }, { id: 'rx', label: 'Pharmacy' }, { id: 'mbr', label: 'Membership' },
  ];
  const MET = {
    paid_med:   { label: 'Paid medical cost', fmt: 'usd0', grp: 'cost', def: 'Plan paid amount on non-reversed claim lines.', num: [MEDPAID] },
    allowed:    { label: 'Allowed cost', fmt: 'usd0', grp: 'cost', def: 'Contracted allowed amount on non-reversed claim lines.', num: [{ f: 'claim', w: MEDPAID.w, wsql: MEDPAID.wsql, v: r => r.allowed, vsql: 'c.allowed_amt' }] },
    pmpm:       { label: 'Medical PMPM', fmt: 'usd', grp: 'cost', def: 'Paid medical cost divided by member months. Each side is aggregated on its own, then joined.', num: [MEDPAID], den: MMS },
    tc_pmpm:    { label: 'Total cost of care PMPM', fmt: 'usd', grp: 'cost', def: 'Medical plus pharmacy paid cost, divided by member months.', num: [MEDPAID, RXPAID], den: MMS },
    oon_share:  { label: 'Out-of-network share', fmt: 'pct', grp: 'cost', def: 'Share of paid medical cost that went to out-of-network providers.', num: [{ f: 'claim', needs: ['provider'], w: r => r.status !== 'REVERSED' && r.pv.network === 'OUT', wsql: "c.claim_status <> 'REVERSED' AND pv.network_status = 'OUT'", v: r => r.paid, vsql: 'c.paid_amt' }], den: MEDPAID },
    denial_rate:{ label: 'Claim denial rate', fmt: 'pct', grp: 'cost', def: 'Denied claim lines as a share of all non-reversed lines.', num: [{ f: 'claim', w: r => r.status === 'DENIED', wsql: "c.claim_status = 'DENIED'" }], den: { f: 'claim', w: MEDPAID.w, wsql: MEDPAID.wsql } },
    er_k:       { label: 'ER visits per 1,000', fmt: 'num1', grp: 'util', def: 'Paid ER claim lines per 1,000 members per year (12,000 member months).', num: [PAIDLINE(r => r.pos === 'ER', "c.place_of_service = 'ER'")], den: MMS, scale: 12000 },
    admits_k:   { label: 'Admits per 1,000', fmt: 'num1', grp: 'util', def: 'Paid inpatient admissions per 1,000 members per year.', num: [PAIDLINE(r => r.admit === 1, 'c.is_admission = 1')], den: MMS, scale: 12000 },
    alos:       { label: 'Average length of stay', fmt: 'days', grp: 'util', def: 'Inpatient days divided by paid admissions.', num: [{ f: 'claim', w: r => r.status === 'PAID' && r.admit === 1, wsql: "c.claim_status = 'PAID' AND c.is_admission = 1", v: r => r.los, vsql: 'c.length_of_stay' }], den: PAIDLINE(r => r.admit === 1, 'c.is_admission = 1') },
    readmit:    { label: '30-day readmission rate', fmt: 'pct', grp: 'util', def: 'Paid admissions followed by a readmission within 30 days, over all paid admissions.', num: [PAIDLINE(r => r.readmit === 1, 'c.is_readmit_30d = 1')], den: PAIDLINE(r => r.admit === 1, 'c.is_admission = 1') },
    tele_share: { label: 'Telehealth share of visits', fmt: 'pct', grp: 'util', def: 'Telehealth visits as a share of office plus telehealth visits.', num: [PAIDLINE(r => r.pos === 'Telehealth', "c.place_of_service = 'Telehealth'")], den: PAIDLINE(r => r.pos === 'Telehealth' || r.pos === 'Office', "c.place_of_service IN ('Telehealth', 'Office')") },
    rx_paid:    { label: 'Pharmacy paid cost', fmt: 'usd0', grp: 'rx', def: 'Plan paid amount on pharmacy fills.', num: [RXPAID] },
    rx_pmpm:    { label: 'Pharmacy PMPM', fmt: 'usd', grp: 'rx', def: 'Pharmacy paid cost divided by member months.', num: [RXPAID], den: MMS },
    gdr:        { label: 'Generic dispensing rate', fmt: 'pct', grp: 'rx', def: 'Generic fills as a share of all fills.', num: [{ f: 'rx', needs: ['drug'], w: r => r.d.tier === 'Generic', wsql: "d.tier = 'Generic'" }], den: { f: 'rx' } },
    spec_share: { label: 'Specialty share of spend', fmt: 'pct', grp: 'rx', def: 'Specialty-tier paid cost as a share of pharmacy paid cost.', num: [{ f: 'rx', needs: ['drug'], w: r => r.d.tier === 'Specialty', wsql: "d.tier = 'Specialty'", v: r => r.paid, vsql: 'r.paid_amt' }], den: RXPAID },
    mm:         { label: 'Member months', fmt: 'int', grp: 'mbr', def: 'Count of enrolled member-month rows.', num: [MMS] },
    members:    { label: 'Unique members', fmt: 'int', grp: 'mbr', def: 'Distinct members with at least one enrolled month.', num: [{ f: 'mm', distinct: true }] },
    premium:    { label: 'Premium', fmt: 'usd0', grp: 'mbr', def: 'Billed premium for fully insured business.', num: [{ f: 'premium', v: r => r.amt, vsql: 'pr.premium_amt' }] },
    mlr:        { label: 'Medical loss ratio', fmt: 'pct', grp: 'mbr', def: 'Medical plus pharmacy paid cost divided by premium. Fully insured business only.', num: [MEDPAID, RXPAID], den: { f: 'premium', v: r => r.amt, vsql: 'pr.premium_amt' } },
    auth_count: { label: 'Prior auth requests', fmt: 'int', grp: 'access', def: 'Count of prior authorization requests.', num: [{ f: 'auth' }] },
    auth_k:     { label: 'Prior auths per 1,000', fmt: 'num1', grp: 'access', def: 'Prior authorization requests per 1,000 members per year.', num: [{ f: 'auth' }], den: MMS, scale: 12000 },
    auth_appr:  { label: 'Prior auth approval rate', fmt: 'pct', grp: 'access', def: 'Approved requests as a share of all decided requests.', num: [{ f: 'auth', w: r => r.decision === 'APPROVED', wsql: "a.decision = 'APPROVED'" }], den: { f: 'auth' } },
    auth_tat:   { label: 'Prior auth turnaround', fmt: 'days', grp: 'access', def: 'Average calendar days from request to decision.', num: [{ f: 'auth', v: r => r.tat, vsql: 'a.turnaround_days' }], den: { f: 'auth' } },
    prog_members:{ label: 'Members identified', fmt: 'int', grp: 'care', def: 'Members identified for a care program.', num: [{ f: 'program' }] },
    eng_rate:   { label: 'Program engagement rate', fmt: 'pct', grp: 'care', def: 'Engaged members as a share of members identified.', num: [{ f: 'program', w: r => r.engaged === 1, wsql: 'cp.is_engaged = 1' }], den: { f: 'program' } },
    calls_k:    { label: 'Calls per 1,000', fmt: 'num1', grp: 'service', def: 'Inbound service calls per 1,000 members per year.', num: [{ f: 'call' }], den: MMS, scale: 12000 },
    fcr:        { label: 'First-call resolution', fmt: 'pct', grp: 'service', def: 'Calls resolved on the first contact, over all calls.', num: [{ f: 'call', w: r => r.fcr === 1, wsql: 'sc.resolved_first_call = 1' }], den: { f: 'call' } },
    aht:        { label: 'Average handle time', fmt: 'min', grp: 'service', def: 'Average minutes per call.', num: [{ f: 'call', v: r => r.mins, vsql: 'sc.handle_minutes' }], den: { f: 'call' } },
  };

  // ---------- synthetic data ----------
  const DATA = { claim: [], rx: [], mm: [], premium: [], auth: [], program: [], call: [] };
  (function build() {
    const clients = [['Blue Heron Logistics', 'ASO', 'National', 1.0], ['Saltmarsh Foods', 'Fully Insured', 'Middle Market', 1.14], ['Kelp & Co. Retail', 'ASO', 'National', 0.9], ['Tidewater Robotics', 'Fully Insured', 'Select', 0.84], ['Driftwood Hotels', 'ASO', 'Middle Market', 1.22], ['Pelican Air', 'ASO', 'National', 1.05], ['Coral Ridge Schools', 'Fully Insured', 'Middle Market', 0.97], ['Lighthouse Energy', 'Fully Insured', 'Select', 1.1]]
      .map(c => ({ name: c[0], funding: c[1], segment: c[2], risk: c[3] }));
    const products = [['Open Access Plus', 1], ['PPO', 1.05], ['HDHP + HSA', 0.8], ['LocalPlus', 0.95], ['HMO', 0.9]].map(p => ({ name: p[0], util: p[1] }));
    const states = ['TN', 'TX', 'FL', 'PA', 'CT', 'AZ', 'IL', 'GA'], erState = { TX: 1.5, FL: 1.7, GA: 1.3 }, oonState = { AZ: 0.15, GA: 0.12, TX: 0.09 };
    const ages = ['0-17', '18-34', '35-49', '50-64', '65+'], ageRisk = [0.55, 0.7, 1, 1.5, 2.1], agePrem = [0.5, 0.8, 1, 1.45, 1.95];
    const conds = ['None', 'Diabetes', 'Hypertension', 'Asthma/COPD', 'Heart Disease', 'Depression/Anxiety', 'Cancer', 'Musculoskeletal'];
    const condW = [52, 11, 12, 6, 5, 9, 2, 3], condRisk = { None: 1, Diabetes: 1.8, Hypertension: 1.4, 'Asthma/COPD': 1.5, 'Heart Disease': 2.6, 'Depression/Anxiety': 1.5, Cancer: 4, Musculoskeletal: 1.7 };
    const specs = ['Primary Care', 'Cardiology', 'Orthopedics', 'Oncology', 'Behavioral Health', 'Emergency Medicine', 'OB/GYN', 'Endocrinology', 'Radiology', 'General Surgery'];
    const prov = {}; for (const s of specs) { prov[s] = { IN: [], OUT: [] }; for (let i = 0; i < 8; i++) { const n = i < 6 ? 'IN' : 'OUT'; prov[s][n].push({ specialty: s, network: n }); } }
    const dxCats = ['Musculoskeletal', 'Cardiovascular', 'Cancer', 'Behavioral Health', 'Diabetes', 'Maternity', 'Respiratory', 'Digestive', 'Injury', 'Preventive'];
    const dxObj = {}; for (const c of dxCats) dxObj[c] = { cat: c };
    const condDx = { Diabetes: 'Diabetes', Hypertension: 'Cardiovascular', 'Asthma/COPD': 'Respiratory', 'Heart Disease': 'Cardiovascular', 'Depression/Anxiety': 'Behavioral Health', Cancer: 'Cancer', Musculoskeletal: 'Musculoskeletal' };
    const dxSpec = { Musculoskeletal: 'Orthopedics', Cardiovascular: 'Cardiology', Cancer: 'Oncology', 'Behavioral Health': 'Behavioral Health', Diabetes: 'Endocrinology', Maternity: 'OB/GYN', Respiratory: 'Primary Care', Digestive: 'General Surgery', Injury: 'Orthopedics', Preventive: 'Primary Care' };
    const tiers = { 'GLP-1': [0, 1, 0], Insulin: [.3, .7, 0], Statins: [.95, .05, 0], Antihypertensives: [.96, .04, 0], Antidepressants: [.9, .1, 0], 'Asthma/COPD': [.4, .6, 0], Oncology: [.2, 0, .8], Immunology: [0, .1, .9], 'Pain/Anti-inflammatory': [.92, .08, 0], Antibiotics: [.97, .03, 0] };
    const drug = {}; for (const c in tiers) { drug[c] = {}; for (const t of ['Generic', 'Brand', 'Specialty']) drug[c][t] = { cls: c, tier: t }; }
    const condRx = { Diabetes: [['GLP-1', 'Insulin', 'Statins'], [3, 3, 2]], Hypertension: [['Antihypertensives', 'Statins'], [4, 1]], 'Asthma/COPD': [['Asthma/COPD', 'Antibiotics'], [5, 1]], 'Heart Disease': [['Statins', 'Antihypertensives'], [1, 1]], 'Depression/Anxiety': [['Antidepressants'], [1]], Cancer: [['Oncology', 'Pain/Anti-inflammatory'], [3, 1]], Musculoskeletal: [['Immunology', 'Pain/Anti-inflammatory'], [1, 3]] };
    const posBase = { Office: 150, Telehealth: 78, Outpatient: 980, ER: 1900, Inpatient: 17500 };
    const progOf = { Diabetes: ['Diabetes Care', .54], Hypertension: ['Cardiac Care', .4], 'Heart Disease': ['Cardiac Care', .46], 'Asthma/COPD': ['Respiratory Care', .37], 'Depression/Anxiety': ['Behavioral Coaching', .31], Cancer: ['Oncology Support', .58], Musculoskeletal: ['Musculoskeletal Care', .47] };
    const svcs = ['Imaging', 'Surgery', 'Specialty Drug', 'DME', 'Inpatient Stay', 'Behavioral Health'], svcW = [34, 18, 16, 10, 12, 10], svcAppr = [.91, .88, .73, .93, .95, .84], svcTat = [1.2, 3.4, 4.7, 2.0, 0.8, 2.6], svcSpec = ['Radiology', 'General Surgery', 'Oncology', 'Orthopedics', 'Cardiology', 'Behavioral Health'];
    const reasons = ['Claims', 'Benefits', 'ID Card', 'Find Care', 'Billing', 'Prior Auth'], reaW = [28, 24, 10, 14, 14, 10], reaFcr = [.7, .86, .95, .88, .66, .6], reaMin = [9.5, 6.5, 3.2, 5.8, 11.2, 12.4];
    const cW = [16, 12, 15, 9, 13, 14, 11, 10];
    for (let i = 0; i < 2400; i++) {
      const ai = wpick([0, 1, 2, 3, 4], [14, 24, 28, 26, 8]);
      const m = { id: i, client: wpick(clients, cW), product: wpick(products, [30, 22, 24, 14, 10]), state: pick(states), age: ages[ai], cond: ai === 0 ? wpick(conds, [80, 1, 0, 9, 0, 9, 1, 0]) : wpick(conds, condW) };
      const risk = ageRisk[ai] * condRisk[m.cond] * m.client.risk, FI = m.client.funding === 'Fully Insured';
      const start = R() < 0.76 ? 0 : 1 + Math.floor(R() * 17), end = R() < 0.82 ? 23 : Math.min(23, start + 3 + Math.floor(R() * 18));
      const seenYr = {};
      for (let idx = start; idx <= end; idx++) {
        const yr = 2024 + (idx > 11 ? 1 : 0), mo = idx % 12 + 1, trend = 1 + 0.075 * (idx / 12), base = { m, yr, mo };
        DATA.mm.push(base);
        if (FI) DATA.premium.push({ m, yr, mo, amt: Math.round(520 * agePrem[ai] * (yr === 2025 ? 1.07 : 1)) });
        if (m.cond !== 'None' && !seenYr[yr]) { seenYr[yr] = 1; const p = progOf[m.cond]; DATA.program.push({ m, yr, mo, prog: p[0], engaged: R() < p[1] * (m.client.segment === 'National' ? 1.15 : 0.92) * (yr === 2025 ? 1.08 : 1) ? 1 : 0 }); }
        for (let n = pois(0.42 * Math.pow(risk, 0.6) * m.product.util); n > 0; n--) {
          const tele = (0.035 + 0.0035 * idx) * (m.cond === 'Depression/Anxiety' ? 2.6 : 1) * (m.product.name === 'HDHP + HSA' ? 1.4 : 1);
          const pos = wpick(['Office', 'Telehealth', 'Outpatient', 'ER', 'Inpatient'], [0.5, tele, 0.22, 0.034 * (erState[m.state] || 1) * (m.client.name === 'Driftwood Hotels' ? 1.5 : 1), 0.011 * Math.sqrt(risk)]);
          let cat = condDx[m.cond] && R() < 0.55 ? condDx[m.cond] : wpick(dxCats, [14, 9, 2, 9, 4, (ai === 1 || ai === 2) ? 6 : 0, 11, 10, 9, 18]);
          if (pos === 'Telehealth' && R() < 0.35) cat = 'Behavioral Health';
          if (pos === 'ER' && R() < 0.4) cat = 'Injury';
          const spec = pos === 'ER' ? 'Emergency Medicine' : R() < 0.7 ? dxSpec[cat] : pick(specs);
          const net = R() < (oonState[m.state] || 0.05) * (pos === 'ER' ? 1.6 : 1) ? 'OUT' : 'IN';
          const status = wpick(['PAID', 'DENIED', 'REVERSED'], [88, net === 'OUT' ? 22 : 7, 4]);
          const heavy = cat === 'Cancer' ? 1.9 : cat === 'Cardiovascular' ? 1.35 : cat === 'Musculoskeletal' ? 1.2 : cat === 'Preventive' ? 0.6 : 1;
          const allowed = status === 'DENIED' ? 0 : Math.round(posBase[pos] * heavy * logn(0.5) * trend * (net === 'OUT' ? 1.2 : 1) * 100) / 100;
          const row = { m, yr, mo, pos, status, pv: pick(prov[spec][net]), dx: dxObj[cat], allowed, paid: Math.round(allowed * 0.82 * 100) / 100, admit: 0, los: 0, readmit: 0 };
          if (pos === 'Inpatient') { row.admit = 1; row.los = 1 + pois(cat === 'Maternity' ? 1.4 : cat === 'Cancer' ? 4.6 : cat === 'Cardiovascular' ? 3.8 : cat === 'Behavioral Health' ? 5.2 : 2.6); row.readmit = R() < 0.08 + ({ 'Heart Disease': .12, Diabetes: .06, Cancer: .08, 'Asthma/COPD': .07 }[m.cond] || 0) + (m.client.name === 'Driftwood Hotels' ? .06 : 0) ? 1 : 0; }
          DATA.claim.push(row);
        }
        for (let n = pois(m.cond === 'None' ? 0.22 * ageRisk[ai] : 1.15); n > 0; n--) {
          let cls;
          if (m.cond === 'None') cls = wpick(['Statins', 'Antihypertensives', 'Antidepressants', 'Pain/Anti-inflammatory', 'Antibiotics', 'GLP-1'], [2, 2, 2, 4, 5, ai === 0 ? 0 : 0.25 + 0.05 * idx]);
          else { const o = condRx[m.cond]; cls = wpick(o[0], m.cond === 'Diabetes' ? [1.5 + 0.16 * idx, 3, 2] : o[1]); }
          const tier = wpick(['Generic', 'Brand', 'Specialty'], tiers[cls].map((w, k) => k === 0 && m.product.name === 'HMO' ? w * 1.6 : w));
          const basePaid = tier === 'Generic' ? 15 : tier === 'Specialty' ? (cls === 'Oncology' ? 4200 : 2900) : cls === 'GLP-1' ? 960 : cls === 'Insulin' ? 310 : 245;
          DATA.rx.push({ m, yr, mo, d: drug[cls][tier], paid: Math.round(basePaid * logn(0.3) * (1 + 0.05 * idx / 12) * 100) / 100 });
        }
        for (let n = pois(0.022 * Math.sqrt(risk)); n > 0; n--) {
          const k = wpick([0, 1, 2, 3, 4, 5], svcW);
          DATA.auth.push({ m, yr, mo, svc: svcs[k], pv: pick(prov[R() < 0.75 ? svcSpec[k] : pick(specs)][R() < 0.12 ? 'OUT' : 'IN']), decision: R() < svcAppr[k] * (m.client.funding === 'ASO' ? 1.02 : 0.97) ? 'APPROVED' : 'DENIED', tat: Math.round(svcTat[k] * logn(0.45) * (yr === 2025 ? 0.86 : 1) * 10) / 10 });
        }
        for (let n = pois(0.05 * (mo === 1 ? 1.9 : 1) * (m.client.segment === 'Select' ? 1.25 : 1)); n > 0; n--) {
          const k = wpick([0, 1, 2, 3, 4, 5], mo === 1 ? [20, 34, 26, 10, 6, 4] : reaW);
          DATA.call.push({ m, yr, mo, reason: reasons[k], fcr: R() < reaFcr[k] ? 1 : 0, mins: Math.round(reaMin[k] * logn(0.35) * 10) / 10 });
        }
      }
    }
  })();

  // ---------- compute ----------
  function aggregate(agg, by, filters) {
    const out = new Map(), sets = agg.distinct ? new Map() : null; let scanned = 0;
    rows: for (const r of DATA[agg.f]) {
      scanned++;
      for (const [k, val] of filters) if (ATTR[k].get(r) !== val) continue rows;
      if (agg.w && !agg.w(r)) continue;
      const key = by ? ATTR[by].get(r) : '_';
      if (sets) { if (!sets.has(key)) sets.set(key, new Set()); sets.get(key).add(r.m.id); }
      else out.set(key, (out.get(key) || 0) + (agg.v ? agg.v(r) : 1));
    }
    if (sets) for (const [k, s] of sets) out.set(k, s.size);
    return { map: out, scanned };
  }
  function filtersOf(q) { const f = Object.entries(q.f || {}); if (q.by !== 'year' && !(q.f && 'year' in q.f)) f.push(['year', 2025]); return f; }
  function run(q) {
    const met = MET[q.m], filters = filtersOf(q), by = q.by || null; let scanned = 0;
    for (const a of met.num.concat(met.den ? [met.den] : [])) for (const k of filters.map(f => f[0]).concat(by ? [by] : [])) if (!avail(a.f, k)) throw new Error(`${q.m}: attribute ${k} not reachable from ${a.f}`);
    const nums = met.num.map(a => { const r = aggregate(a, by, filters); scanned += r.scanned; return r.map; });
    let den = null; if (met.den) { const r = aggregate(met.den, by, filters); scanned += r.scanned; den = r.map; }
    const keys = den ? [...den.keys()] : [...new Set(nums.flatMap(n => [...n.keys()]))];
    let rows = keys.map(k => { let n = 0; for (const m of nums) n += m.get(k) || 0; const d = den ? den.get(k) : 1; return { key: k, val: d ? n / d * (met.scale || 1) : null }; }).filter(r => r.val !== null);
    if (by && ATTR[by].ordered) rows.sort((a, b) => a.key < b.key ? -1 : 1); else rows.sort((a, b) => q.sort === 'asc' ? a.val - b.val : b.val - a.val);
    if (q.top) rows = rows.slice(0, q.top);
    return { rows, scalar: !by, byLabel: by ? ATTR[by].label : null, metLabel: met.label, fmt: met.fmt, scanned, trend: !!(by && ATTR[by].time) };
  }

  // ---------- SQL generation ----------
  const lit = v => typeof v === 'number' ? v : `'${String(v).replace(/'/g, "''")}'`;
  function entsFor(agg, by, filters) { const s = new Set(agg.needs || []); for (const k of filters.map(f => f[0]).concat(by ? [by] : [])) { const e = ATTR[k].ent; if (e && e !== agg.f) s.add(e); } return [...s]; }
  function joinEdges(f, ents) { const seen = new Set(), out = []; for (const e of ents) for (const j of path(f, e) || []) { const id = j[0] + '>' + j[1]; if (!seen.has(id)) { seen.add(id); out.push(j); } } return out; }
  const joinSql = js => js.map(j => `\n  JOIN ${ENT[j[1]].table} ${ENT[j[1]].alias} ON ${ENT[j[1]].alias}.${j[2]} = ${ENT[j[0]].alias}.${j[2]}`).join('');
  const aggExpr = (a, inline) => a.distinct ? `COUNT(DISTINCT ${ENT[a.f].alias}.member_id)` : inline && a.wsql ? `SUM(CASE WHEN ${a.wsql} THEN ${a.vsql || 1} ELSE 0 END)` : a.vsql ? `SUM(${a.vsql})` : 'COUNT(*)';
  const whereSql = (parts) => parts.length ? '\n  WHERE ' + parts.join('\n    AND ') : '';
  function sql(q) {
    const met = MET[q.m], filters = filtersOf(q), by = q.by || null, name = q.m, dir = q.sort === 'asc' ? 'ASC' : 'DESC';
    const fw = f => filters.map(([k, v]) => `${attrSql(k, f)} = ${lit(v)}`);
    const tail = by ? `\nORDER BY ${ATTR[by].ordered ? '1' : name + ' ' + dir}${q.top ? '\nLIMIT ' + q.top : ''}` : '';
    const sameFact = met.den && met.num.length === 1 && met.num[0].f === met.den.f;
    if (!met.den || sameFact) {
      const a = met.num[0], f = a.f, ents = [...new Set(entsFor(a, by, filters).concat(met.den ? entsFor(met.den, by, filters) : []))];
      const expr = met.den ? `${aggExpr(a, true)} * ${met.scale || 1}.0\n         / NULLIF(${aggExpr(met.den, true)}, 0)` : aggExpr(a, false);
      const where = fw(f).concat(!met.den && a.wsql ? [a.wsql] : []);
      return `SELECT ${by ? attrSql(by, f) + ' AS ' + by + ',\n       ' : ''}${expr} AS ${name}\nFROM ${ENT[f].table} ${ENT[f].alias}`.replace(/\nFROM/, '\n  FROM').replace(/^SELECT/, 'SELECT') + joinSql(joinEdges(f, ents)) + whereSql(where) + (by ? `\n  GROUP BY ${attrSql(by, f)}` : '') + tail;
    }
    const parts = met.num.map((a, i) => ['n' + (i + 1), a]).concat([['d', met.den]]);
    const ctes = parts.map(([nm, a]) => `${nm} AS (\n  SELECT ${by ? attrSql(by, a.f) + ' AS k, ' : ''}${aggExpr(a, false)} AS v\n  FROM ${ENT[a.f].table} ${ENT[a.f].alias}` + joinSql(joinEdges(a.f, entsFor(a, by, filters))) + whereSql(fw(a.f).concat(a.wsql ? [a.wsql] : [])) + (by ? `\n  GROUP BY ${attrSql(by, a.f)}` : '') + '\n)');
    const numSum = met.num.map((_, i) => `COALESCE(n${i + 1}.v, 0)`).join(' + ');
    const expr = `(${numSum})${met.scale ? ' * ' + met.scale + '.0' : ''} / NULLIF(d.v, 0)`;
    const from = 'FROM d' + met.num.map((_, i) => by ? `\nLEFT JOIN n${i + 1} ON n${i + 1}.k = d.k` : `\nCROSS JOIN n${i + 1}`).join('');
    return `WITH ${ctes.join(',\n')}\nSELECT ${by ? 'd.k AS ' + by + ', ' : ''}${expr} AS ${name}\n${from}${tail}`;
  }

  // ---------- which nodes and relationships a question needs ----------
  function plan(q) {
    const met = MET[q.m], filters = filtersOf(q), by = q.by || null, nodes = new Set(['M:' + q.m]), edges = new Set();
    for (const a of met.num.concat(met.den ? [met.den] : [])) {
      nodes.add('E:' + a.f); edges.add('M:' + q.m + '|E:' + a.f);
      for (const j of joinEdges(a.f, entsFor(a, by, filters))) { nodes.add('E:' + j[0]); nodes.add('E:' + j[1]); edges.add('E:' + j[0] + '|E:' + j[1]); }
    }
    return { nodes: [...nodes], edges: [...edges] };
  }
  const allEdges = () => { const s = new Set(JOINS.map(j => 'E:' + j[0] + '|E:' + j[1])); for (const k in MET) for (const a of MET[k].num.concat(MET[k].den ? [MET[k].den] : [])) s.add('M:' + k + '|E:' + a.f); return [...s]; };

  const nf = (d) => new Intl.NumberFormat('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  function fmt(v, t) {
    if (v === null || v === undefined || !isFinite(v)) return 'n/a';
    switch (t) { case 'usd': return '$' + nf(2).format(v); case 'usd0': return '$' + nf(0).format(v); case 'pct': return nf(1).format(v * 100) + '%'; case 'num1': return nf(1).format(v); case 'days': return nf(1).format(v) + ' days'; case 'min': return nf(1).format(v) + ' min'; default: return nf(0).format(v); }
  }

  // ---------- the 50 questions ----------
  const Q = [
    // Cost
    { ch: 'Cost', d: 1, q: 'What was Cigna Healthcare\'s total paid medical cost in 2025?', m: 'paid_med' },
    { ch: 'Cost', d: 2, q: 'What is medical PMPM by client for 2025?', m: 'pmpm', by: 'client' },
    { ch: 'Cost', d: 3, q: 'Which three clients have the highest total cost of care PMPM?', m: 'tc_pmpm', by: 'client', top: 3 },
    { ch: 'Cost', d: 2, q: 'How did medical PMPM change from 2024 to 2025?', m: 'pmpm', by: 'year' },
    { ch: 'Cost', d: 2, q: 'What is medical PMPM for each plan product, such as Open Access Plus and LocalPlus?', m: 'pmpm', by: 'product' },
    { ch: 'Cost', d: 2, q: 'How does PMPM compare between self-funded (ASO) and fully insured clients?', m: 'pmpm', by: 'funding' },
    { ch: 'Cost', d: 2, q: 'Which five diagnosis categories drive the most paid cost?', m: 'paid_med', by: 'dx', top: 5 },
    { ch: 'Cost', d: 3, q: 'What share of paid cost goes to out-of-network providers in each state?', m: 'oon_share', by: 'state' },
    { ch: 'Cost', d: 1, q: 'What is the claim denial rate by place of service?', m: 'denial_rate', by: 'pos' },
    { ch: 'Cost', d: 2, q: 'Which five provider specialties have the highest allowed cost?', m: 'allowed', by: 'specialty', top: 5 },
    { ch: 'Cost', d: 2, q: 'How does medical PMPM vary by member age band?', m: 'pmpm', by: 'age' },
    { ch: 'Cost', d: 2, q: 'What is the month-by-month trend in medical PMPM for 2025?', m: 'pmpm', by: 'month' },
    { ch: 'Cost', d: 2, q: 'What is total cost of care PMPM by chronic condition?', m: 'tc_pmpm', by: 'condition' },
    { ch: 'Cost', d: 3, q: 'What is the medical loss ratio for each fully insured client?', m: 'mlr', by: 'client', f: { funding: 'Fully Insured' } },
    { ch: 'Cost', d: 3, q: 'What is the denial rate on out-of-network claims?', m: 'denial_rate', f: { network: 'OUT' } },
    // Utilization
    { ch: 'Utilization', d: 2, q: 'What is the ER visit rate per 1,000 members for each client?', m: 'er_k', by: 'client' },
    { ch: 'Utilization', d: 2, q: 'Which three states have the highest ER utilization?', m: 'er_k', by: 'state', top: 3 },
    { ch: 'Utilization', d: 2, q: 'What are inpatient admits per 1,000 by age band?', m: 'admits_k', by: 'age' },
    { ch: 'Utilization', d: 2, q: 'What is the 30-day readmission rate by chronic condition?', m: 'readmit', by: 'condition' },
    { ch: 'Utilization', d: 2, q: 'What is average length of stay by diagnosis category?', m: 'alos', by: 'dx' },
    { ch: 'Utilization', d: 2, q: 'What share of visits are telehealth for each plan product?', m: 'tele_share', by: 'product' },
    { ch: 'Utilization', d: 1, q: 'How has telehealth share of visits trended by month in 2025?', m: 'tele_share', by: 'month' },
    { ch: 'Utilization', d: 2, q: 'Do HDHP members use the ER less than members on other products?', m: 'er_k', by: 'product', sort: 'asc' },
        { ch: 'Utilization', d: 2, q: 'Which three clients have the worst 30-day readmission rates?', m: 'readmit', by: 'client', top: 3 },
    { ch: 'Utilization', d: 3, q: 'What is the telehealth share of visits for behavioral health diagnoses, by state?', m: 'tele_share', by: 'state', f: { dx: 'Behavioral Health' } },
    // Pharmacy
    { ch: 'Pharmacy', d: 1, q: 'What was total pharmacy paid cost in 2025?', m: 'rx_paid' },
    { ch: 'Pharmacy', d: 2, q: 'What is pharmacy PMPM by client?', m: 'rx_pmpm', by: 'client' },
    { ch: 'Pharmacy', d: 2, q: 'What is the generic dispensing rate by drug class?', m: 'gdr', by: 'drug_class' },
    { ch: 'Pharmacy', d: 3, q: 'What share of each client\'s pharmacy spend is specialty drugs?', m: 'spec_share', by: 'client' },
    { ch: 'Pharmacy', d: 2, q: 'How has GLP-1 spend trended month by month in 2025?', m: 'rx_paid', by: 'month', f: { drug_class: 'GLP-1' } },
    { ch: 'Pharmacy', d: 1, q: 'Which five drug classes cost the most?', m: 'rx_paid', by: 'drug_class', top: 5 },
    { ch: 'Pharmacy', d: 3, q: 'How much is each client spending on GLP-1 drugs?', m: 'rx_paid', by: 'client', f: { drug_class: 'GLP-1' } },
    { ch: 'Pharmacy', d: 2, q: 'What is the generic dispensing rate for each plan product?', m: 'gdr', by: 'product' },
        { ch: 'Pharmacy', d: 1, q: 'How does pharmacy spend split across generic, brand and specialty tiers?', m: 'rx_paid', by: 'tier' },
    // Membership
    { ch: 'Membership', d: 1, q: 'How many member months did each client have in 2025?', m: 'mm', by: 'client' },
    { ch: 'Membership', d: 1, q: 'How many unique members does Cigna Healthcare cover in each state?', m: 'members', by: 'state' },
    { ch: 'Membership', d: 2, q: 'How is membership spread across plan products?', m: 'members', by: 'product' },
    { ch: 'Membership', d: 2, q: 'How much premium did each fully insured client generate?', m: 'premium', by: 'client' },
    { ch: 'Membership', d: 1, q: 'How did enrollment move month by month through 2025?', m: 'mm', by: 'month' },
    // Access
    { ch: 'Access', d: 1, q: 'What is the prior authorization approval rate by service type?', m: 'auth_appr', by: 'svc' },
    { ch: 'Access', d: 1, q: 'How long does a prior authorization take, by service type?', m: 'auth_tat', by: 'svc' },
    { ch: 'Access', d: 2, q: 'Which five specialties submit the most prior authorization requests?', m: 'auth_count', by: 'specialty', top: 5 },
    { ch: 'Access', d: 2, q: 'How many prior auths per 1,000 members does each client generate?', m: 'auth_k', by: 'client' },
    { ch: 'Access', d: 2, q: 'Did prior authorization turnaround improve from 2024 to 2025?', m: 'auth_tat', by: 'year' },
    // Care
    { ch: 'Care', d: 1, q: 'What is the engagement rate for each care program?', m: 'eng_rate', by: 'program' },
    { ch: 'Care', d: 2, q: 'Which clients have the best care program engagement?', m: 'eng_rate', by: 'client' },
    { ch: 'Care', d: 1, q: 'How many members were identified for each care program?', m: 'prog_members', by: 'program' },
    // Service
    { ch: 'Service', d: 2, q: 'How many service calls per 1,000 members does each client drive?', m: 'calls_k', by: 'client' },
    { ch: 'Service', d: 1, q: 'What is first-call resolution by call reason?', m: 'fcr', by: 'reason', sort: 'asc' },
    { ch: 'Service', d: 1, q: 'Which call reasons take the longest to handle?', m: 'aht', by: 'reason' },
  ];

  return { ENT, JOINS, ATTR, MET, GROUPS, DATA, Q, run, sql, plan, allEdges, fmt, path };
})();
if (typeof module !== 'undefined') module.exports = DEM;
