"""Build a tiny synthetic claims star schema in SQLite so the harness can be tested offline."""
import random
import sqlite3
import sys
from pathlib import Path

out = Path(sys.argv[1] if len(sys.argv) > 1 else "sample/sample.db")
out.unlink(missing_ok=True)
db = sqlite3.connect(out)
rng = random.Random(7)

db.executescript("""
CREATE TABLE dim_member (member_id TEXT PRIMARY KEY, client_name TEXT, funding_type TEXT, state TEXT);
CREATE TABLE dim_provider (provider_id TEXT PRIMARY KEY, specialty TEXT, network_status TEXT);
CREATE TABLE fact_member_month (member_id TEXT, month_start TEXT);
CREATE TABLE fact_claim (claim_line_id TEXT PRIMARY KEY, member_id TEXT, provider_id TEXT,
  service_date TEXT, claim_status TEXT, place_of_service TEXT, allowed_amt REAL, paid_amt REAL);
""")

clients = [("Acme Manufacturing", "ASO"), ("Birch Retail", "FI"), ("Cedar Logistics", "ASO"),
           ("Dune Software", "FI")]  # Dune has members but zero claims
members = []
for i in range(120):
    client, funding = clients[i % 4]
    members.append((f"M{i:04d}", client, funding, rng.choice(["TN", "CT", "TX", "PA"])))
db.executemany("INSERT INTO dim_member VALUES (?,?,?,?)", members)

specs = ["Cardiology", "Orthopedics", "Primary Care", "Emergency Medicine", "Oncology"]
providers = [(f"P{i:03d}", specs[i % 5], "OUT" if i % 6 == 0 else "IN") for i in range(30)]
db.executemany("INSERT INTO dim_provider VALUES (?,?,?)", providers)

for m in members:
    months = rng.randint(6, 12)
    for mo in range(1, months + 1):
        db.execute("INSERT INTO fact_member_month VALUES (?,?)", (m[0], f"2025-{mo:02d}-01"))

n = 0
for m in members:
    if m[1] == "Dune Software":
        continue
    for _ in range(rng.randint(0, 9)):
        n += 1
        status = rng.choices(["PAID", "DENIED", "REVERSED"], [85, 8, 7])[0]
        allowed = 0 if status == "DENIED" else round(rng.uniform(60, 4000), 2)
        year = rng.choices([2025, 2024], [9, 1])[0]
        db.execute("INSERT INTO fact_claim VALUES (?,?,?,?,?,?,?,?)", (
            f"C{n:05d}", m[0], rng.choice(providers)[0],
            f"{year}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}", status,
            rng.choice(["INPATIENT", "OUTPATIENT", "ER", "OFFICE"]), allowed, round(allowed * 0.8, 2)))
db.commit()
print(f"wrote {out}: {len(members)} members, {n} claim lines")
