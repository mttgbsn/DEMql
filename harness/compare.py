"""Result-set comparison.

A candidate matches gold when every gold column can be mapped to a distinct candidate
column such that the rows are equal. Column names and extra candidate columns are ignored.
Row order is ignored unless ordered=True. Numbers compare with a tolerance.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from decimal import Decimal
from itertools import islice

MAX_MAPPINGS = 5000


def _norm(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float, Decimal)):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return str(v).strip()


def _cell_eq(a, b, abs_tol, rel_tol) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, abs_tol=abs_tol, rel_tol=rel_tol)
    return a == b


def _sort_key(row):
    key = []
    for v in row:
        if v is None:
            key.append((0, ""))
        elif isinstance(v, bool):
            key.append((1, str(v)))
        elif isinstance(v, float):
            key.append((2, round(v, 2)))
        else:
            key.append((3, str(v)))
    return key


def _rows_eq(g_rows, c_rows, abs_tol, rel_tol) -> bool:
    return all(
        all(_cell_eq(a, b, abs_tol, rel_tol) for a, b in zip(gr, cr))
        for gr, cr in zip(g_rows, c_rows)
    )


def _mappings(options):
    """Yield assignments of distinct candidate columns to gold columns."""

    def rec(i, used, acc):
        if i == len(options):
            yield tuple(acc)
            return
        for c in options[i]:
            if c not in used:
                yield from rec(i + 1, used | {c}, acc + [c])

    yield from rec(0, frozenset(), [])


def compare(gold_rows, cand_rows, ordered=False, abs_tol=0.01, rel_tol=1e-3):
    """Return (match: bool, reason: str)."""
    gold = [tuple(_norm(v) for v in r) for r in gold_rows]
    cand = [tuple(_norm(v) for v in r) for r in cand_rows]
    if len(gold) != len(cand):
        return False, f"row count: expected {len(gold)}, got {len(cand)}"
    if not gold:
        return True, "both empty"
    g_n, c_n = len(gold[0]), len(cand[0])
    if c_n < g_n:
        return False, f"too few columns: expected {g_n}, got {c_n}"

    def col(rows, i):
        vals = [r[i] for r in rows]
        return vals if ordered else sorted(vals, key=lambda v: _sort_key((v,)))

    # For each gold column, which candidate columns hold the same values?
    options = []
    for gi in range(g_n):
        gv = col(gold, gi)
        opts = [
            ci for ci in range(c_n)
            if all(_cell_eq(a, b, abs_tol, rel_tol) for a, b in zip(gv, col(cand, ci)))
        ]
        if not opts:
            return False, f"no candidate column matches gold column {gi + 1}"
        options.append(opts)

    g_sorted = gold if ordered else sorted(gold, key=_sort_key)
    for mapping in islice(_mappings(options), MAX_MAPPINGS):
        proj = [tuple(r[c] for c in mapping) for r in cand]
        if not ordered:
            proj.sort(key=_sort_key)
        if _rows_eq(g_sorted, proj, abs_tol, rel_tol):
            return True, "match"
    return False, "columns match individually but rows do not line up" + (
        " (check ORDER BY)" if ordered else ""
    )
