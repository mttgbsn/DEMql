"""Render eval records as a self-contained HTML scorecard (no external assets).

run_eval writes this next to results.jsonl as scorecard.html. To rebuild one from a saved run:

  python -m harness.report results/<timestamp>/results.jsonl
"""
from __future__ import annotations

import html
import json
import sys
from collections import defaultdict
from pathlib import Path

# Fixed order so a system keeps its colour whichever systems a run includes.
KNOWN = ["gold", "bare", "ontology", "genie"]

CSS = """
.viz-root{color-scheme:light;--surface:#ffffff;--surface-2:#f6f6f6;--text:#191919;--text-2:#666666;--rule:#e4e4e4;
--series-1:#257de0;--series-2:#f47230;--series-3:#00b894;--series-4:#f2a600;--series-5:#ee7fac;--series-6:#008a17;--series-7:#6a4ce2;--series-8:#ec4647;
--good:#0aac23;--warning:#fbb315;--critical:#dc3c3d;--code-bg:#f3f3f3}
@media (prefers-color-scheme:dark){.viz-root{color-scheme:dark;--surface:#191919;--surface-2:#222222;--text:#efefef;--text-2:#9c9c9c;--rule:#333333;
--series-1:#338ced;--series-2:#e76624;--series-3:#00a888;--series-4:#d28e05;--series-5:#e24d8b;--series-6:#0aac23;--series-7:#9887ef;--series-8:#eb6263;--code-bg:#242424}}
*{box-sizing:border-box}
body{margin:0}
.viz-root{background:var(--surface);color:var(--text);font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:28px 20px 60px;min-height:100vh}
.wrap{max-width:1040px;margin:0 auto}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:15px;margin:36px 0 10px}
.meta{color:var(--text-2);font-size:13px}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin:0 0 8px;font-size:13px}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:-1px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%}
th{font-size:11px;text-transform:uppercase;letter-spacing:.5px;color:var(--text-2);text-align:left;font-weight:600;padding:6px 10px 6px 0;border-bottom:1px solid var(--rule);white-space:nowrap}
td{padding:7px 10px 7px 0;border-bottom:1px solid var(--rule);vertical-align:middle;font-variant-numeric:tabular-nums}
td.num,th.num{text-align:right}
.cellbar{display:flex;align-items:center;gap:8px;min-width:150px}
.track{flex:1;height:12px;min-width:60px}
.bar{height:12px;border-radius:0 4px 4px 0;min-width:0}
.val{white-space:nowrap;min-width:84px}
.s1{background:var(--series-1)}.s2{background:var(--series-2)}.s3{background:var(--series-3)}.s4{background:var(--series-4)}
.s5{background:var(--series-5)}.s6{background:var(--series-6)}.s7{background:var(--series-7)}.s8{background:var(--series-8)}
.st{font-weight:700;margin-right:5px}
.st.good{color:var(--good)}.st.warn{color:var(--warning)}.st.crit{color:var(--critical)}
.q{max-width:520px}
.qid{color:var(--text-2);font-size:12px;margin-right:6px}
details{border-bottom:1px solid var(--rule);padding:8px 0}
summary{cursor:pointer}
pre{background:var(--code-bg);padding:10px 12px;border-radius:8px;overflow:auto;font:12px/1.5 ui-monospace,Consolas,monospace;margin:8px 0 2px}
.none{color:var(--text-2)}
.nw{white-space:nowrap}
#tip{position:fixed;pointer-events:none;background:var(--text);color:var(--surface);padding:5px 9px;border-radius:6px;font-size:12px;opacity:0;transition:opacity .1s;z-index:5;max-width:280px}
[data-tip]{cursor:default}
"""

JS = """
const tip=document.getElementById('tip');
document.addEventListener('pointermove',e=>{const t=e.target.closest('[data-tip]');if(!t){tip.style.opacity=0;return}
tip.textContent=t.dataset.tip;tip.style.opacity=1;const r=tip.getBoundingClientRect();
tip.style.left=Math.min(innerWidth-r.width-8,e.clientX+12)+'px';tip.style.top=Math.max(8,e.clientY-r.height-10)+'px'});
document.addEventListener('pointerleave',()=>tip.style.opacity=0);
"""

esc = html.escape


def _slot(system, systems):
    if system in KNOWN:
        return KNOWN.index(system) + 1
    extras = [s for s in systems if s not in KNOWN]
    return min(8, len(KNOWN) + 1 + extras.index(system))


def _acc(rs):
    n = len(rs)
    k = sum(1 for r in rs if r["ok"])
    return k, n, (100 * k / n if n else 0)


def _bar(rs, slot, what):
    if not rs:
        return '<span class="none">not run</span>'
    k, n, pct = _acc(rs)
    tip = esc(f"{what}: {k} of {n} correct ({pct:.0f}%)")
    return (f'<div class="cellbar" data-tip="{tip}"><div class="track"><div class="bar s{slot}" '
            f'style="width:{pct:.1f}%"></div></div><span class="val">{pct:.0f}% ({k}/{n})</span></div>')


def render_html(records, meta=None) -> str:
    meta = meta or {}
    systems = sorted({r["system"] for r in records},
                     key=lambda s: (KNOWN.index(s) if s in KNOWN else len(KNOWN), s))
    slot = {s: _slot(s, systems) for s in systems}
    by_sys = defaultdict(list)
    for r in records:
        by_sys[r["system"]].append(r)
    legend = '<div class="legend">' + "".join(
        f'<span><i class="sw s{slot[s]}"></i>{esc(s)}</span>' for s in systems) + "</div>"

    out = [f"<h1>DEMql eval scorecard</h1><div class='meta'>{esc(' · '.join(str(v) for v in meta.values() if v))}</div>"]

    # 1. accuracy by system
    out.append("<h2>Accuracy by system</h2><div class='scroll'><table><tr><th>System</th><th>Accuracy</th>"
               "<th class='num'>Avg attempts</th><th class='num'>Avg tokens</th><th class='num'>Avg seconds</th></tr>")
    for s in systems:
        rs, n = by_sys[s], len(by_sys[s])
        out.append(f"<tr><td class='nw'><i class='sw s{slot[s]}'></i>{esc(s)}</td><td>{_bar(rs, slot[s], s)}</td>"
                   f"<td class='num'>{sum(r.get('attempts', 0) for r in rs) / n:.1f}</td>"
                   f"<td class='num'>{sum(r.get('tokens', 0) for r in rs) / n:,.0f}</td>"
                   f"<td class='num'>{sum(r.get('seconds', 0) for r in rs) / n:.1f}</td></tr>")
    out.append("</table></div>")

    # 2. breakdowns
    for field, title in (("difficulty", "Accuracy by difficulty"), ("tags", "Accuracy by tag")):
        groups = defaultdict(lambda: defaultdict(list))
        for r in records:
            vals = r.get(field) or ["untagged"]
            for v in (vals if isinstance(vals, list) else [vals]):
                groups[v][r["system"]].append(r)
        order = sorted(groups, key=lambda v: (["easy", "medium", "hard"].index(v) if v in ("easy", "medium", "hard") else 9, v))
        out.append(f"<h2>{title}</h2>{legend}<div class='scroll'><table><tr><th>{esc(field.rstrip('s').title())}</th>"
                   + "".join(f"<th>{esc(s)}</th>" for s in systems) + "</tr>")
        for v in order:
            out.append(f"<tr><td>{esc(str(v))}</td>" + "".join(
                f"<td>{_bar(groups[v][s], slot[s], f'{s}, {v}')}</td>" for s in systems) + "</tr>")
        out.append("</table></div>")

    # 3. question grid
    by_q = defaultdict(lambda: defaultdict(list))
    qtext = {}
    for r in records:
        by_q[r["id"]][r["system"]].append(r)
        qtext[r["id"]] = r.get("question", "")
    out.append("<h2>Question by question</h2><div class='scroll'><table><tr><th>Question</th>"
               + "".join(f"<th>{esc(s)}</th>" for s in systems) + "</tr>")
    for qid in by_q:
        cells = []
        for s in systems:
            rs = by_q[qid][s]
            if not rs:
                cells.append("<td class='none'>not run</td>")
                continue
            k, n, _ = _acc(rs)
            cls, icon, word = ("good", "✓", "pass") if k == n else ("crit", "✗", "fail") if k == 0 else ("warn", "◐", "mixed")
            reasons = "; ".join(sorted({r["reason"] for r in rs if not r["ok"]})) or "all runs matched"
            cells.append(f"<td data-tip=\"{esc(f'{s} on {qid}: {reasons}')}\"><span class='st {cls}'>{icon}</span>{word} {k}/{n}</td>")
        out.append(f"<tr><td class='q'><span class='qid'>{esc(qid)}</span>{esc(qtext[qid])}</td>{''.join(cells)}</tr>")
    out.append("</table></div>")

    # 4. failures
    fails = [r for r in records if not r["ok"]]
    out.append(f"<h2>Failures ({len(fails)})</h2>")
    if not fails:
        out.append("<p class='none'>None.</p>")
    for r in fails:
        out.append(f"<details><summary><b>{esc(r['system'])} / {esc(r['id'])}</b> run {r.get('run', 1)}: {esc(r['reason'])}</summary>"
                   f"<div class='meta'>{esc(r.get('question', ''))}</div><pre>{esc(r.get('sql') or '(no SQL produced)')}</pre></details>")

    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>DEMql eval scorecard</title><style>{CSS}</style></head><body><div class='viz-root'><div class='wrap'>"
            + "".join(out) + f"</div><div id='tip'></div></div><script>{JS}</script></body></html>")


if __name__ == "__main__":
    src = Path(sys.argv[1])
    recs = [json.loads(line) for line in src.read_text().splitlines() if line.strip()]
    dst = src.with_name("scorecard.html")
    dst.write_text(render_html(recs, {"source": src.parent.name}))
    print(f"wrote {dst}")
