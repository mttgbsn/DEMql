"""Query log: one line per call saying who asked what, what ran, and how it ended.

Each line is a JSON object:

  ts            UTC time the call finished
  tool          run_sql | ask | search_context | whoami
  user          signed-in user (hosted mode) or the computer account name (local mode)
  status        ok | rejected (blocked before running) | error
  question      what was asked (ask, search_context)
  sql           the SQL that ran or was rejected
  row_count     rows the query produced (capped at the fetch limit); truncated says if capped
  rows_returned rows handed back to the caller
  columns       column names
  context_chunks, context_origin   which context was used, and the commit it came from
  duration_ms, error, request_id

What is never written: result rows or values, and sign-in tokens. SQL text and questions can still
contain sensitive values typed by the user (a member id in a WHERE clause). Use detail="minimal" to
store a fingerprint of the SQL and question instead of their text.

If a record cannot be written, the call fails and its result is withheld.

Read a log:

  python -m harness.audit                       summary and the last 20 calls
  python -m harness.audit --user alice@x.com --failed --last 50
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sys
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PATH = "logs/demql_audit.jsonl"
ROTATE_BYTES = 20_000_000
TEXT_FIELDS = ("sql", "question")


def os_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "unknown"


class AuditLog:
    def __init__(self, sink: str | None = DEFAULT_PATH, detail: str = "full"):
        """sink: a file path, 'stderr', or 'off'. detail: 'full' or 'minimal'."""
        self.sink, self.detail = (sink or "off"), detail
        self._lock = threading.Lock()
        if self.sink not in ("off", "stderr"):
            Path(self.sink).parent.mkdir(parents=True, exist_ok=True)

    @property
    def enabled(self) -> bool:
        return self.sink != "off"

    def record(self, **fields) -> None:
        if not self.enabled:
            return
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds")}
        for k, v in fields.items():
            if v is None or v == [] or v == "":
                continue
            if self.detail == "minimal" and k in TEXT_FIELDS:
                rec[k + "_sha256"] = hashlib.sha256(str(v).encode()).hexdigest()[:16]
                rec[k + "_chars"] = len(str(v))
            else:
                rec[k] = v
        line = json.dumps(rec, default=str, ensure_ascii=False)
        with self._lock:
            if self.sink == "stderr":
                print("DEMQL_AUDIT " + line, file=sys.stderr, flush=True)
                return
            p = Path(self.sink)
            if p.exists() and p.stat().st_size > ROTATE_BYTES:
                os.replace(p, p.with_suffix(p.suffix + ".1"))
            with open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")


def read(path) -> list[dict]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.removeprefix("DEMQL_AUDIT ").strip()
        if line.startswith("{"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def main():
    ap = argparse.ArgumentParser(description="Read a DEMql query log")
    ap.add_argument("path", nargs="?", default=DEFAULT_PATH, help="log file, or saved app logs containing DEMQL_AUDIT lines")
    ap.add_argument("--user")
    ap.add_argument("--tool")
    ap.add_argument("--failed", action="store_true", help="only rejected and error calls")
    ap.add_argument("--last", type=int, default=20)
    a = ap.parse_args()
    if not Path(a.path).exists():
        sys.exit(f"No log at {a.path}")
    recs = read(a.path)
    if a.user:
        recs = [r for r in recs if r.get("user") == a.user]
    if a.tool:
        recs = [r for r in recs if r.get("tool") == a.tool]
    if a.failed:
        recs = [r for r in recs if r.get("status") != "ok"]
    if not recs:
        print("No matching calls.")
        return
    print(f"{len(recs)} calls from {recs[0]['ts'][:19]} to {recs[-1]['ts'][:19]} UTC")
    for title, key in (("By user", "user"), ("By tool", "tool"), ("By status", "status")):
        print(f"{title}: " + ", ".join(f"{k} {v}" for k, v in Counter(r.get(key, "?") for r in recs).most_common()))
    print()
    for r in recs[-a.last:]:
        what = r.get("sql") or r.get("question") or r.get("sql_sha256") or ""
        what = " ".join(str(what).split())[:110]
        rows = f" rows={r['row_count']}{'+' if r.get('truncated') else ''}" if "row_count" in r else ""
        print(f"{r['ts'][:19]}  {r.get('status', '?'):8} {r.get('tool', '?'):14} {r.get('user', '?')}{rows}  {what}")
        if r.get("error"):
            print(f"{'':21}{r['error'][:140]}")


if __name__ == "__main__":
    main()
