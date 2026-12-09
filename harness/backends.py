"""SQL execution backends. Every backend is read-only by construction."""
from __future__ import annotations

import os
import re
import sqlite3

MAX_ROWS = 10_000
_READ_ONLY = re.compile(r"^\s*(with|select)\b", re.I)


class UnsafeSQL(Exception):
    pass


def guard(sql: str) -> str:
    """Allow exactly one SELECT/WITH statement."""
    body = sql.strip().rstrip(";").strip()
    if ";" in body:
        raise UnsafeSQL("multiple statements are not allowed")
    if not _READ_ONLY.match(body):
        raise UnsafeSQL("only SELECT / WITH statements are allowed")
    return body


class SqliteBackend:
    dialect = "sqlite"

    def __init__(self, path: str):
        self.conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)

    def run(self, sql: str):
        cur = self.conn.execute(guard(sql))
        cols = [d[0] for d in cur.description]
        return cols, cur.fetchmany(MAX_ROWS + 1)

    def schema_text(self):
        """Table/column listing read from the database itself."""
        out = []
        for (t,) in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"):
            cols = ", ".join(f"{r[1]} {r[2]}".strip() for r in self.conn.execute(f'PRAGMA table_info("{t}")'))
            out.append(f"TABLE {t} ({cols})")
        return "\n".join(out)


class DatabricksBackend:
    """Needs `pip install databricks-sql-connector` and three env vars.

    Use a token (or service principal) that has SELECT only. For real use, run as the
    end user (OAuth U2M) so Unity Catalog row filters and column masks apply.
    """

    dialect = "databricks"

    def __init__(self):
        from databricks import sql as dbsql  # imported lazily

        self.conn = dbsql.connect(
            server_hostname=os.environ["DATABRICKS_SERVER_HOSTNAME"],
            http_path=os.environ["DATABRICKS_HTTP_PATH"],
            access_token=os.environ["DATABRICKS_TOKEN"],
        )

    def run(self, sql: str):
        with self.conn.cursor() as cur:
            cur.execute(guard(sql))
            cols = [d[0] for d in cur.description]
            return cols, [tuple(r) for r in cur.fetchmany(MAX_ROWS + 1)]


def make_backend(spec: str):
    """spec: 'databricks' or 'sqlite:<path>'"""
    if spec == "databricks":
        return DatabricksBackend()
    if spec.startswith("sqlite:"):
        return SqliteBackend(spec.split(":", 1)[1])
    raise ValueError(f"unknown backend '{spec}'")
