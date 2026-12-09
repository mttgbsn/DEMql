"""Systems under test. Each one turns a question into SQL.

  gold      returns the gold SQL (pipeline self-test; should score 100%)
  bare      LLM + table/column names only          (baseline)
  ontology  LLM + full ontology                    (what you are building)
  genie     Databricks Genie space                 (the incumbent)

LLM systems talk to any OpenAI-compatible endpoint (a LiteLLM proxy works):
  LLM_BASE_URL  e.g. https://litellm.yourco.com/v1
  LLM_API_KEY
  LLM_MODEL     the model name your proxy exposes
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request

SYSTEM_PROMPT = """You are a careful analytics engineer. Answer the user's question by writing ONE
read-only SQL query in the {dialect} dialect.

Rules:
- Use only the tables and columns described below.
- If metric definitions are given, follow them exactly; do not invent your own definition.
- Return only the columns needed to answer the question.
- Reply with a single ```sql fenced block and nothing else.

{context}"""

_SQL_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)


def _http_json(url, payload=None, headers=None, method=None, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


class GoldSystem:
    name = "gold"

    def answer(self, q, backend):
        return {"sql": q["gold_sql"], "attempts": 1, "tokens": 0}


class LLMSystem:
    """Generate SQL, run it, and let the model repair SQL errors (up to max_attempts)."""

    def __init__(self, name, context, max_attempts=3):
        self.name, self.context, self.max_attempts = name, context, max_attempts
        self.url = os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions"
        self.key = os.environ["LLM_API_KEY"]
        self.model = os.environ["LLM_MODEL"]

    def _chat(self, messages):
        body = _http_json(
            self.url,
            {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": 2000},
            {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )
        text = body["choices"][0]["message"]["content"]
        return text, body.get("usage", {}).get("total_tokens", 0)

    def answer(self, q, backend):
        messages = [
            {"role": "system",
             "content": SYSTEM_PROMPT.format(dialect=backend.dialect, context=self.context)},
            {"role": "user", "content": q["question"]},
        ]
        sql, tokens = "", 0
        for attempt in range(1, self.max_attempts + 1):
            text, used = self._chat(messages)
            tokens += used
            m = _SQL_BLOCK.search(text)
            sql = (m.group(1) if m else text).strip()
            try:
                backend.run(sql)  # dry run so the model can fix its own errors
                break
            except Exception as e:  # noqa: BLE001
                messages += [
                    {"role": "assistant", "content": text},
                    {"role": "user",
                     "content": f"That query failed: {e}\nFix it. Reply with one sql block."},
                ]
        return {"sql": sql, "attempts": attempt, "tokens": tokens}


class GenieSystem:
    """Databricks Genie via the Conversation API.

    UNTESTED from here: confirm the endpoint paths and response fields against the current
    Databricks docs before trusting scores. Needs GENIE_SPACE_ID plus the Databricks env vars.
    """

    name = "genie"

    def __init__(self):
        self.host = "https://" + os.environ["DATABRICKS_SERVER_HOSTNAME"]
        self.space = os.environ["GENIE_SPACE_ID"]
        self.headers = {
            "Authorization": f"Bearer {os.environ['DATABRICKS_TOKEN']}",
            "Content-Type": "application/json",
        }

    def answer(self, q, backend):
        base = f"{self.host}/api/2.0/genie/spaces/{self.space}"
        start = _http_json(f"{base}/start-conversation", {"content": q["question"]}, self.headers)
        conv, msg = start["conversation_id"], start["message_id"]
        for _ in range(60):
            time.sleep(3)
            m = _http_json(f"{base}/conversations/{conv}/messages/{msg}", headers=self.headers)
            if m.get("status") in ("COMPLETED", "FAILED", "CANCELLED"):
                break
        sql = ""
        for att in m.get("attachments") or []:
            if att.get("query", {}).get("query"):
                sql = att["query"]["query"]
        return {"sql": sql, "attempts": 1, "tokens": 0}


def make_system(name, onto):
    if name == "gold":
        return GoldSystem()
    if name == "bare":
        return LLMSystem("bare", "## Tables\n" + onto.render_schema_only())
    if name == "ontology":
        return LLMSystem("ontology", onto.render_full())
    if name == "genie":
        return GenieSystem()
    raise ValueError(f"unknown system '{name}'")
