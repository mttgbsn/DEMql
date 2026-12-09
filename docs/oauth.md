# Sign-in (OAuth) for DEMql

Two separate things use a sign-in instead of a key.

## 1. People signing in to the DEMql server, with Databricks

**What you get:** Claude or Codex connect to DEMql at a web address and sign in with their
Databricks account. Every query runs as that person, so their own warehouse and Unity Catalog
permissions (row filters, column masks) decide what comes back.

**How it works:** DEMql does not run its own OAuth service. You deploy it as a Databricks App.
Databricks handles the OAuth sign-in in front of the app and forwards the signed-in user's token
to DEMql in the `x-forwarded-access-token` header on each request. DEMql opens a warehouse
connection with that token for the one request, closes it, and keeps nothing. A request that
arrives without the token is refused.

### Deploy

1. Create the app (name it with an `mcp-` prefix) and sync this repo to it:

   ```
   databricks apps create mcp-demql
   databricks sync . "/Users/<you>/mcp-demql"
   databricks apps deploy mcp-demql --source-code-path "/Workspace/Users/<you>/mcp-demql"
   ```

   `app.yaml` and `requirements.txt` at the repo root are what the app runs.
2. In the app's settings, add a **SQL warehouse** resource (key `sql-warehouse`).
3. Turn on **user authorization** for the app and add the `sql` scope. A workspace admin may need
   to enable user authorization first.
4. Give people **CAN USE** on the app, and make sure they can use the warehouse and read the tables.
5. The server address is `https://<app-url>/mcp`.

### Create the OAuth app that clients sign in through (account admin)

In the account console: Settings > App connections > Add connection. Clear "Generate a client
secret" for desktop and command-line clients, add each client's redirect URL (below), and choose
scopes that cover the app's user authorization scopes. Copy the client ID.

### Connect a client

**Claude Code**

```
claude mcp add --transport http demql https://<app-url>/mcp --client-id <client-id> --callback-port 8080
```

Then open `/mcp` inside Claude Code and sign in. Add the callback URL it uses
(`http://localhost:8080/callback`) to the OAuth app's redirect URLs.

**Codex**

Add to the top of `~/.codex/config.toml`:

```
mcp_oauth_callback_port = 8080
mcp_oauth_callback_url = "http://127.0.0.1:8080/callback"
```

Then:

```
codex mcp add demql --url "https://<app-url>/mcp" --oauth-client-id <client-id>
codex mcp login demql --scopes sql,offline_access
```

Codex prints the exact callback URL it will use; add that URL to the OAuth app.

**Claude (web and desktop connectors)**

Settings > Connectors > Add custom connector, enter the server address and the OAuth client ID.
The connector calls your app from Anthropic's servers, not from your laptop, so the app must be
reachable from outside your network. Workspace IP access lists or private networking will block it.

### Query log when hosted

Each call is written to the app's logs as a line starting with `DEMQL_AUDIT`, naming the signed-in
user from the `X-Forwarded-Email` header Databricks Apps adds. The forwarded token is never logged.
App logs are not kept forever; export them if you need a long-term record, and rely on Databricks'
own audit and query history as the authoritative one.

### Check it

Ask the assistant to call `whoami`. It returns the Databricks user the queries run as. Two people
with different permissions should get different rows from the same `run_sql` call.

### What is and is not tested

- Tested: the server over HTTP, a request with the forwarded token running, a request without it
  being refused, and each user's token getting its own connection that is closed afterwards.
- Not tested: a real Databricks Apps deployment, the `app.yaml` resource wiring, and real sign-in
  from Claude Code, Codex or Claude connectors. The client steps above follow Databricks' and the
  clients' own documentation; scopes and redirect URLs in particular should be confirmed with
  your account admin.
- Databricks documentation: https://docs.databricks.com/aws/en/agents/mcp-tools/custom-mcp and
  https://docs.databricks.com/aws/en/dev-tools/databricks-apps/auth

### Limits

- Sign-in only works on Databricks Apps. Running `--transport http` anywhere else has no sign-in,
  so the server refuses to listen on anything but this computer.
- The forwarded token works in the workspace the app runs in. A warehouse in another workspace
  needs a different approach.
- Personal access tokens do not work for apps. Clients must use OAuth.
- Context from a private GitHub repo needs `GITHUB_TOKEN` as an app secret; that is a shared
  credential, separate from user sign-in.

## 2. Using your Claude or Codex sign-in as DEMql's model

This applies to `python -m harness.ask`, the eval runner, and the MCP `ask` tool.

```
# Claude Code: sign in once by running `claude`
set LLM_PROVIDER=claude-code

# Codex: sign in once with `codex login`
set LLM_PROVIDER=codex
```

`LLM_MODEL` is optional and is passed to the tool as its model choice.

DEMql starts the official command-line tool for each model call and that tool uses its own
sign-in. DEMql never reads or stores the sign-in. Things to know:

- Each call starts a new process, so it is slower than an API. An eval of 30 questions with 3 runs
  is 90 or more calls.
- Usage counts against that account's plan limits.
- Tools are switched off for these calls (Claude Code) or sandboxed read-only (Codex), and they run
  in an empty temporary folder.
- Tested with stand-in executables that check the exact command and input. Not tested against the
  real signed-in tools.
- The hosted server on Databricks Apps has no Claude or Codex sign-in on it, so `ask` there needs
  the API route (`LLM_PROVIDER=openai` with the `LLM_*` variables). Assistants connecting to the
  server do not need `ask`; they can use `search_context` and `run_sql` themselves.
