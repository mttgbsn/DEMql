"""Example custom loader: use with  --context hub=py:examples.custom_loader:load

Replace the body with whatever reaches your own context layer: a wiki export, a REST API,
a Delta table, a graph. Return a list of dicts; only "text" is required.
"""


def load():
    return [
        {"id": "rules", "title": "House rules", "always": True,
         "text": "Exclude reversed claim lines (claim_status = 'REVERSED') from every cost metric."},
        {"id": "metric/paid_medical_cost", "title": "Paid medical cost", "kind": "metric",
         "text": "SUM(fact_claim.paid_amt) over non-reversed lines. Year means service_date year."},
    ]
