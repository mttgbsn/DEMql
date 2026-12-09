# DEMql

An ontology format and an eval harness for a natural-language analytics agent on Databricks.
The point of this starter: prove, with numbers, whether a custom ontology-driven agent beats
Genie on your own questions before you build anything else.

## What is here

```
ontology/claims/        example domain (synthetic healthcare claims star schema)
  domain.yaml           description, SQL dialect, business conventions
  entities/*.yaml       one file per fact or dimension: grain, columns, joins, gotchas
  metrics/*.yaml        one file per measure: definition, SQL, status, sign-off
evals/questions.yaml    the answer key: business question + analyst-verified gold SQL
harness/
  ontology.py           loader, validator, prompt renderer for the YAML format
  context.py            context sources: YAML, Markdown, skill files, JSON, CSV, custom loaders
  backends.py           Databricks and SQLite runners (SELECT-only guard)
  systems.py            systems under test: gold, bare, ontology, genie
  compare.py            result-set comparison
  run_eval.py           runner and scorecard
  questions.py          question-file checker
  audit.py              query log and its reader
  agent.py, ask.py      the agent outside the eval: one question from the command line
  mcp_server.py         the agent as an MCP server
demql_mcp.py            launcher for the MCP server
  report.py             HTML scorecard
examples/               the same knowledge as Markdown, as skill folders, and as a custom loader
tests/                  offline unit tests
.github/workflows/      CI: runs every offline check on each push and pull request
sample/                 synthetic SQLite database for offline testing
demo/                   jellyfish demo (see below)
```

## Quick start (offline, no credentials)

```
pip install pyyaml
python sample/make_sample_db.py sample/sample.db
python -m harness.ontology ontology/claims
python -m harness.run_eval --backend sqlite:sample/sample.db --systems gold
```

`gold` replays the gold SQL and should score 100%. That confirms the pipeline works.

## Run it for real

```
pip install pyyaml databricks-sql-connector

# warehouse (use a SELECT-only identity)
set DATABRICKS_SERVER_HOSTNAME=...
set DATABRICKS_HTTP_PATH=...
set DATABRICKS_TOKEN=...

# model, via any OpenAI-compatible endpoint such as a LiteLLM proxy
# (or set LLM_PROVIDER=claude-code or codex to use that tool's own sign-in; see docs/oauth.md)
set LLM_BASE_URL=https://<proxy>/v1
set LLM_API_KEY=...
set LLM_MODEL=<model name your proxy exposes>

# Genie (optional)
set GENIE_SPACE_ID=...

python -m harness.run_eval --backend databricks --systems bare,ontology,genie --runs 3
```

Set `dialect: databricks` in `domain.yaml` first. Results land in `results/<timestamp>/`
as `results.jsonl` (every attempt, with the SQL), `summary.md`, and `scorecard.html`.

## Context sources: not just YAML

The agent's knowledge can come from any of these. Pass one or more with `--context`:

| source | example |
|---|---|
| Structured YAML (folder with `domain.yaml`) | `--context ontology/claims` |
| Markdown or text files, any folder depth | `--context docs=path/to/pages` |
| Skill folders (`SKILL.md` plus reference files) | `--context skills=path/to/skills` |
| Packaged skills (`.skill` or `.zip`) | `--context skills=path/to/claims.skill` |
| JSON, generic YAML, `.sql`, CSV data dictionary | same folder, mixed freely |
| A GitHub repo, or a folder in one | `--context hub=github:owner/repo/docs@main` |
| A GitHub Enterprise URL | `--context hub=https://github.yourco.com/org/repo/tree/main/skills` |
| Your own loader (API, wiki export, context hub) | `--context hub=py:examples.custom_loader:load` |

Each `--context NAME=SPEC` becomes a system called NAME, so you can compare sources head to head:

```
python -m harness.run_eval --backend databricks \
    --context yaml=ontology/claims --context skills=path/to/skills --systems bare,yaml,skills,genie
```

How files are read:

- **Markdown**: prose is used as written. Front matter is optional; `title`, `description`,
  `synonyms`, `tags`, `kind` and `always: true` are honoured. Long files are split at headings.
- **Skill files**: the skill's `name` becomes its title and its `description` leads the text,
  so the per-question search matches on it. Other Markdown in the skill folder is tied to that skill.
  Scripts inside a skill are ignored; nothing in a skill is executed.
- **GitHub repos**: fetched with your own git as a single shallow commit into `~/.cache/demql`
  and refreshed each run; if the refresh fails the cached copy is used with a warning. Private
  repos use your normal git sign-in or a `GITHUB_TOKEN` environment variable. Point at a subfolder
  when the repo also holds code. The scorecard records the exact commit each source came from.
- **CSV** with table and column headers is treated as a data dictionary and also gives the
  `bare` baseline its table listing. Otherwise pass `--schema-file`, or it is read from the database.

If a source is larger than `--context-budget` (default 40,000 characters), only the most relevant
chunks are sent for each question, by keyword match. Chunks marked `always: true` are always sent.
Check what a question would receive with:

```
python -m harness.context path/to/skills --question "PMPM by client" --budget 2000
```

The validator's strict checks (required grain, sign-off on certified metrics) apply only to the
YAML format. Markdown and skill files are free text, so the eval score is their only quality check.

## Ask one question

```
python -m harness.ask "What is PMPM by client for 2025?" --backend databricks --context hub=github:org/repo/docs
```

Prints the result table, the SQL and the context it used. Needs the `LLM_*` variables. Add
`--context-only` to see what the model would be given without calling a model or the warehouse.

## MCP server

`demql_mcp.py` exposes DEMql to any MCP client (Claude Code, an agent team, other assistants):

| tool | what it does |
|---|---|
| `search_context` | definitions, tables, joins and rules relevant to a question |
| `list_context` | titles of everything in the context |
| `run_sql` | one read-only SELECT against the warehouse, rows capped by `--max-rows` (default 50) |
| `ask` | full answer from DEMql's own model; offered only when the `LLM_*` variables are set |
| `reload_context` | re-read the context sources |

The calling assistant can answer with `search_context` + `run_sql` on its own, so the separate
model behind `ask` is optional.

Install the SDK with `pip install mcp`, then register it. For Claude Code:

```
claude mcp add demql -e DATABRICKS_SERVER_HOSTNAME=... -e DATABRICKS_HTTP_PATH=... -e DATABRICKS_TOKEN=... \
    -- python /full/path/to/DEMql/demql_mcp.py --backend databricks --context hub=github:org/repo/docs
```

Try it with no credentials first (`pip install pyyaml mcp`, then build the sample database):

```
claude mcp add demql -- python /full/path/to/DEMql/demql_mcp.py --backend sqlite:sample/sample.db
```

### Query log

Every call to the server and to `python -m harness.ask` is written to a query log, one JSON line
per call: time, user, tool, the question, the SQL, row count, columns, the context used and its
commit, how long it took, and whether it ran, was rejected or failed.

- **Never logged:** result rows or values, and sign-in tokens.
- **User:** the signed-in Databricks user in hosted mode; the computer account name locally.
- **Where:** `logs/demql_audit.jsonl` locally; the app's logs when hosted (lines start with
  `DEMQL_AUDIT`). Change with `--audit-log <path|stderr|off>`.
- **Sensitive text:** SQL and questions can contain values a user typed. `--audit-detail minimal`
  stores a fingerprint of each instead of its text.
- **Fail closed:** if a record cannot be written, the call fails and its result is withheld.

```
python -m harness.audit                                  # summary and the last 20 calls
python -m harness.audit --user alice@yourco.com --failed
```

This log is DEMql's own record and it is a plain file: anyone who can edit the file can change it.
For hosted use, Databricks' own audit and query history are the authoritative record of what ran
as which user; treat this log as the convenient view that adds the question and the context used.

### Sign-in instead of keys

- **Per-user sign-in with Databricks:** deploy the server as a Databricks App
  (`--transport http --auth databricks-user`, already set in `app.yaml`). People sign in with
  Databricks through OAuth and each query runs with their own permissions.
- **Your Claude or Codex sign-in as the model:** set `LLM_PROVIDER=claude-code` or
  `LLM_PROVIDER=codex` instead of the `LLM_*` key variables.

Steps, client commands and what is untested are in [docs/oauth.md](docs/oauth.md).

Before pointing it at real data:

- `run_sql` returns rows to whichever assistant is connected, so that model and client see the
  data. Only connect clients approved for the data behind the warehouse identity you use.
- Use `--tools search_context,list_context` to share definitions with no data access at all.
- Connect with an identity that can only read. The built-in SELECT-only check is a second line
  of defence, not the first.
- The local (stdio) server runs as one identity for everyone who uses it. Per-user row and column
  rules apply only in the hosted Databricks Apps mode.

## Scorecard

Every run writes `scorecard.html`: one self-contained page with accuracy by system, by
difficulty and by tag, a question-by-question grid, and each failure with its reason and SQL.
Open it in a browser or attach it to an email. It follows the viewer's light or dark setting.
Rebuild one from a saved run with `python -m harness.report results/<timestamp>/results.jsonl`.

## Checks and CI

```
python -m unittest discover -s tests -v                                  # comparison, SQL guard, file formats
python -m harness.questions evals/questions.yaml --backend sqlite:sample/sample.db   # every gold query runs
python -m harness.run_eval --backend sqlite:sample/sample.db --systems gold --fail-under 100
```

`.github/workflows/ci.yml` runs these on every push to `main` and every pull request, checks
that `demo/index.html` matches `demo/src/`, and uploads the scorecard as a build artifact.
CI uses only the synthetic SQLite sample. It never touches a warehouse or a model, so it tests
the plumbing, not answer quality. `--fail-under` also works on real runs, for example
`--systems ontology --fail-under 85` as a release gate.

## The four systems

| system | what it is | why it is there |
|---|---|---|
| gold | replays gold SQL | pipeline self-test |
| bare | model + table and column names only | baseline: what you get with no ontology |
| ontology (or any `--context` name) | model + that context source | the thing you are building |
| genie | your Genie space | the incumbent you have to beat |

`ontology` minus `bare` is the value of your ontology. `ontology` minus `genie` is the case
for building at all.

## How scoring works

Each candidate query is executed and its result is compared with the gold result:

- column names and extra columns are ignored
- row order is ignored unless the question sets `ordered: true`
- numbers match within a tolerance (default 0.01 absolute or 0.1% relative)

This scores answers, not SQL text, so two differently written correct queries both pass.

## Ontology format in one minute

- **Entity**: `name`, `table`, `role` (fact or dimension), `grain`, `columns`, `joins`, `gotchas`.
  Grain is a single field, so a grain change is a one-line edit plus a re-run of the evals.
- **Metric**: `name`, `label`, `status` (draft or certified), `signed_off_by`, `entity`,
  `definition`, `sql`, optional `depends_on`, `how_to_compute`, `synonyms`.
  A certified metric without a sign-off fails validation.
- **Domain**: `conventions` are the unwritten rules every analyst knows (incurred vs paid year,
  which claims to exclude). These tend to move accuracy the most.

## Working rules

1. Ontology changes go through a pull request. CI runs the validator and the eval set.
2. Every wrong answer found in real use becomes a new eval question first, then an ontology fix.
3. Never edit a gold answer to make a failing run pass without the verifier's sign-off.

## Known limits

- Tested here: validator, SQLite backend, comparison logic, question checker, runner and scorecard.
- The 15 example questions use SQLite syntax and are marked `verified_by: TODO`. Replace them with
  real questions in Databricks SQL that an analyst has signed off.
- Not tested here (no credentials or network): the Databricks backend, a real model, and the
  Genie adapter. The Genie endpoint paths are written from memory; check them against the
  current Databricks Conversation API docs.
- DEMql's own agent (`ask`) is single-shot SQL with error repair. No Python tool, no clarifying
  questions, no multi-step analysis. Through the MCP server the calling assistant can iterate itself.
- The MCP server is tested with the MCP Python SDK's client (SDK 2.3) on the sample database.
  It is not yet tested inside Claude Code, with SDK 1.x, or against Databricks.
- It connects as one service identity. Before real users touch it, switch to per-user OAuth so
  Unity Catalog row filters and column masks apply.
- Retrieval for large sources is plain keyword matching, not embeddings. It is untested at
  company scale; check `python -m harness.context ... --question` before trusting it.
- The model path is tested end to end against a local stand-in server, not a real model.

## Jellyfish demo

`demo/index.html` is a self-contained browser demo: a moon jelly washed up on the beach whose
nerves are the Jellyfishology. Poke nodes with a stick to connect relationships and surface
answers to 50 made-up Cigna Healthcare questions, each with its generated SQL.

- Open `demo/index.html` in any browser. No install, no network.
- All data is synthetic and generated in the page. Clients are fictional. Not real Cigna figures.
- Edit `demo/src/` (engine.js = data, metrics, questions, SQL; game.js = scene; style.css; body.html),
  then rebuild with `python demo/build.py`.
