"""Systems under test. Each one turns a question into SQL.

  gold      returns the gold SQL (pipeline self-test; should score 100%)
  bare      LLM + table/column names only          (baseline)
  <name>    LLM + a context source, one system per --context (default name: ontology)
  genie     Databricks Genie space                 (the incumbent)

The model is chosen with LLM_PROVIDER:

  openai (default)  any OpenAI-compatible endpoint, e.g. a LiteLLM proxy
                    LLM_BASE_URL (https://litellm.yourco.com/v1), LLM_API_KEY, LLM_MODEL
  claude-code       the Claude Code command line, using whatever account it is signed in to
                    (run `claude` once and sign in). Optional: LLM_MODEL, CLAUDE_BIN
  codex             the Codex command line, using its ChatGPT sign-in (`codex login`)
                    Optional: LLM_MODEL, CODEX_BIN

The two command-line providers never see a key or token: DEMql starts the official tool and
that tool uses its own sign-in. Each call starts a new process, so they are slower.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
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


def provider_name() -> str:
    p = os.environ.get("LLM_PROVIDER", "openai").strip().lower()
    return {"claude": "claude-code", "claude_code": "claude-code", "openai-compatible": "openai"}.get(p, p)


def provider_ready():
    """(ready, what is missing)"""
    p = provider_name()
    if p == "openai":
        missing = [v for v in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL") if not os.environ.get(v)]
        return not missing, "set " + ", ".join(missing) if missing else ""
    if p in ("claude-code", "codex"):
        exe = _cli_path(p)
        return bool(exe), "" if exe else f"the {p} command line was not found; install it and sign in"
    return False, f"unknown LLM_PROVIDER '{p}' (use openai, claude-code or codex)"


def _cli_path(p):
    var, default = ("CLAUDE_BIN", "claude") if p == "claude-code" else ("CODEX_BIN", "codex")
    return shutil.which(os.environ.get(var) or default)


def _flatten(messages):
    """One block of text for tools that take a single prompt: instructions, then the conversation."""
    system, turns = messages[0]["content"], messages[1:]
    if len(turns) == 1:
        talk = "# Question\n" + turns[0]["content"]
    else:
        talk = "# Conversation so far\n" + "\n\n".join(
            f"{'User' if m['role'] == 'user' else 'You'}: {m['content']}" for m in turns
        ) + "\n\nReply to the last user message."
    return f"{system}\n\n{talk}\n"


def _run_cli(cmd, prompt, workdir):
    timeout = int(os.environ.get("LLM_TIMEOUT", "300"))
    # the prompt goes through standard input: command lines have length limits and are visible to other processes
    return subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=workdir,
                          encoding="utf-8")


def _claude_code_chat(messages):
    exe, model = _cli_path("claude-code"), os.environ.get("LLM_MODEL")
    cmd = [exe, "-p", "--output-format", "json", "--tools", "", "--no-session-persistence",
           "--system-prompt", "Follow the instructions in the message exactly. Reply with only what it asks for."]
    if model:
        cmd += ["--model", model]
    with tempfile.TemporaryDirectory() as d:  # an empty folder, so no project files or settings are picked up
        out = _run_cli(cmd, _flatten(messages), d)
    try:
        body = json.loads(out.stdout)
    except ValueError:
        raise RuntimeError(f"Claude Code gave no usable reply: {(out.stderr or out.stdout).strip()[:300]}") from None
    if body.get("is_error"):
        raise RuntimeError(f"Claude Code: {body.get('result')}")
    usage = body.get("usage") or {}
    return body.get("result", ""), int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))


def _codex_chat(messages):
    exe, model = _cli_path("codex"), os.environ.get("LLM_MODEL")
    with tempfile.TemporaryDirectory() as d:
        last = os.path.join(d, "last_message.txt")
        cmd = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only", "--color", "never",
               "-o", last]
        if model:
            cmd += ["-m", model]
        out = _run_cli(cmd + ["-"], _flatten(messages), d)
        text = ""
        if os.path.exists(last):
            with open(last, encoding="utf-8") as f:
                text = f.read()
    if not text.strip():
        raise RuntimeError(f"Codex gave no usable reply: {(out.stderr or out.stdout).strip()[-300:]}")
    return text, 0  # codex exec does not report token use in this mode


def _openai_chat(messages):
    body = _http_json(
        os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
        {"model": os.environ["LLM_MODEL"], "messages": messages, "temperature": 0, "max_tokens": 2000},
        {"Authorization": f"Bearer {os.environ['LLM_API_KEY']}", "Content-Type": "application/json"},
    )
    return body["choices"][0]["message"]["content"], body.get("usage", {}).get("total_tokens", 0)


def make_chat():
    """Return chat(messages) -> (reply text, tokens used) for the configured provider."""
    ready, missing = provider_ready()
    if not ready:
        raise SystemExit(f"Model not configured: {missing}.")
    return {"openai": _openai_chat, "claude-code": _claude_code_chat, "codex": _codex_chat}[provider_name()]


class GoldSystem:
    name = "gold"

    def answer(self, q, backend):
        return {"sql": q["gold_sql"], "attempts": 1, "tokens": 0}


class LLMSystem:
    """Generate SQL, run it, and let the model repair SQL errors (up to max_attempts)."""

    def __init__(self, name, provider, max_attempts=3):
        # provider(question) -> (context text, ids of the chunks used)
        self.name, self.provider, self.max_attempts = name, provider, max_attempts
        self._chat = make_chat()

    def answer(self, q, backend):
        return {"sql": q["gold_sql"], "attempts": 1, "tokens": 0}


class LLMSystem:
    """Generate SQL, run it, and let the model repair SQL errors (up to max_attempts)."""

    def __init__(self, name, provider, max_attempts=3):
        # provider(question) -> (context text, ids of the chunks used)
        self.name, self.provider, self.max_attempts = name, provider, max_attempts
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
        context, ids = self.provider(q["question"])
        messages = [
            {"role": "system",
             "content": SYSTEM_PROMPT.format(dialect=backend.dialect, context=context)},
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
        return {"sql": sql, "attempts": attempt, "tokens": tokens,
                "context_chunks": ids, "context_chars": len(context)}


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


RESERVED = ("gold", "bare", "genie")


def make_system(name, contexts, schema_text=None, budget=40000):
    """contexts: {name: Context}. schema_text: table/column listing for the bare baseline."""
    if name == "gold":
        return GoldSystem()
    if name == "genie":
        return GenieSystem()
    if name == "bare":
        if not schema_text:
            raise SystemExit("The bare system needs a table listing: pass --schema-file, or use a context "
                             "source that has one (the YAML format or a CSV data dictionary).")
        return LLMSystem("bare", lambda question: ("## Tables\n" + schema_text, []))
    if name in contexts:
        ctx = contexts[name]
        return LLMSystem(name, lambda question: ctx.select(question, budget))
    raise SystemExit(f"Unknown system '{name}'. Use gold, bare, genie or a context name: {', '.join(contexts) or '(none)'}")
