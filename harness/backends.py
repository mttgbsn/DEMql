"""SQL execution backends. Every backend is read-only by construction."""
from __future__ import annotations

import os
import re
import sqlite3

MAX_ROWS = 10_000
_READ_ONLY = re.compile(r"^\s*(with|select)\b", re.I)


class UnsafeSQL(Exception):
    pass


_LITERALS = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|`[^`]*`|--[^\n]*|/\*.*?\*/""", re.S)
_WRITES = re.compile(r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|attach|detach|"
                     r"pragma|vacuum|optimize|copy|call)\b", re.I)


def guard(sql: str) -> str:
    """Allow exactly one SELECT/WITH statement that contains no write or admin keyword.

    This is a second line of defence. The first is connecting with an identity that can only read.
    """
    body = sql.strip().rstrip(";").strip()
    bare = _LITERALS.sub(" ", body)  # ignore text inside quotes and comments
    if ";" in bare:
        raise UnsafeSQL("multiple statements are not allowed")
    if not _READ_ONLY.match(bare):
        raise UnsafeSQL("only SELECT / WITH statements are allowed")
    hit = _WRITES.search(bare)
    if hit:
        raise UnsafeSQL(f"'{hit.group(1).upper()}' is not allowed; only read-only queries can run")
    return body


class SqliteBackend:
    dialect = "sqlite"

    def __init__(self, path: str):
        self.conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)

    def run(self, sql: str):
        cur = self.conn.execute(guard(sql))
        cols = [d[0] for d in cur.description]
        return cols, cur.fetchmany(MAX_ROWS + 1)

    def close(self):
        self.conn.close()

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

    def __init__(self, access_token=None):
        """access_token: a signed-in user's token; queries then run as that user. Otherwise DATABRICKS_TOKEN."""
        from databricks import sql as dbsql  # imported lazily

        host = os.environ.get("DATABRICKS_SERVER_HOSTNAME") or os.environ.get("DATABRICKS_HOST", "")
        host = host.replace("https://", "").strip("/")
        path = os.environ.get("DATABRICKS_HTTP_PATH") or (
            f"/sql/1.0/warehouses/{os.environ['DATABRICKS_WAREHOUSE_ID']}" if os.environ.get("DATABRICKS_WAREHOUSE_ID") else "")
        token = access_token or os.environ.get("DATABRICKS_TOKEN")
        missing = [n for n, v in (("DATABRICKS_SERVER_HOSTNAME or DATABRICKS_HOST", host),
                                  ("DATABRICKS_HTTP_PATH or DATABRICKS_WAREHOUSE_ID", path),
                                  ("a user sign-in or DATABRICKS_TOKEN", token)) if not v]
        if missing:
            raise RuntimeError("Databricks connection needs " + "; ".join(missing))
        self.conn = dbsql.connect(server_hostname=host, http_path=path, access_token=token)

    def close(self):
        self.conn.close()

    def run(self, sql: str):
        with self.conn.cursor() as cur:
            cur.execute(guard(sql))
            cols = [d[0] for d in cur.description]
            return cols, [tuple(r) for r in cur.fetchmany(MAX_ROWS + 1)]


def make_backend(spec: str, access_token=None):
    """spec: 'databricks' or 'sqlite:<path>'. access_token: run as this signed-in user (Databricks only)."""
    if spec == "databricks":
        return DatabricksBackend(access_token)
    if spec.startswith("sqlite:"):
        return SqliteBackend(spec.split(":", 1)[1])
    raise ValueError(f"unknown backend '{spec}'")
