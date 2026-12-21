---
name: verify-wikigraph
description: Launch a local wikiGraph (FastAPI + Vite/Sigma web UI, crawling real Wikipedia) on an isolated port and drive it in headless Chromium to prove a user-facing behavior with screenshots, ARIA snapshots, API state and video. Use when asked to verify, demo, smoke-test or screenshot wikiGraph, or to confirm a change to the launcher, crawl, graph view, color lens, selection or run reopen works in the real app rather than only in tests.
---

# Verify wikiGraph

wikiGraph's user surface is one web page served by the FastAPI app (`src/wikigraph/app.py`) at `/`: a launch form, then, on the same page, a graph view with a details column and a Sigma/Graphology canvas. The JSON/SSE API under `/api/runs` is a second surface (see the README route table). This skill drives both against **real Wikipedia** through `scripts/wgv`, a Playwright (Python) harness. Use it for verification. `tests/e2e` covers regressions with a fake MediaWiki.

All paths below are relative to the repo root. `W=.agents/skills/verify-wikigraph/scripts/wgv` (it also resolves via `.claude/skills/verify-wikigraph/scripts/wgv`).

## Prerequisites (once per checkout)

- `uv sync --all-groups` (creates `.venv` with Playwright; `wgv` runs on `.venv/bin/python`).
- Chromium for Playwright: `uv run playwright install chromium` (skip if `~/.cache/ms-playwright/chromium-*` exists).
- Outbound HTTPS to `*.wikipedia.org`.
- Only if you verify frontend source changes: `npm --prefix frontend ci`.
- Optional but recommended: put the user's own Wikimedia User-Agent in `.env.verify` at the repo root. Without it, Wikimedia limits the app to about 10 requests a minute. Depth-1 runs still finish in seconds. Never invent contact details. If the file is missing, ask the user to create it rather than writing one yourself.

  ```sh
  # .env.verify — git-ignored by `.env.*`; read only by wgv, never by the shell or pytest
  WIKIGRAPH_USER_AGENT="wikiGraph/0.1 (https://github.com/<owner>/wikiGraph; <email>)"
  ```

  `wgv launch` loads it into the server it starts, and `wgv doctor` uses it for the Wikipedia probe. Precedence is shell env < `.env.verify` < `--env K=V`. In a linked worktree (which never gets untracked files), `wgv` uses the worktree's own `.env.verify` if present, otherwise the main checkout's. `doctor` prints which file it loaded. A worktree still needs its own `uv sync --all-groups` so the server runs the worktree's code. Production keys (`WIKIGRAPH_ENV`, `SUPABASE_*`, `PG*`, `DATABASE_URL`, the operator token) are rejected in the file. Keep the value starting with `wikiGraph/`.

## Launch

```sh
$W launch                    # free loopback port, instance name "default"
$W launch --name b --port 8123 --env WIKIGRAPH_LAUNCHES_PER_IP=20
$W launch --build            # rebuild the frontend bundle first (see Gotchas)
```

It starts `.venv/bin/python -m uvicorn wikigraph.app:app --host 127.0.0.1 --port <p>` in its own process group. It removes `WIKIGRAPH_ENV`, `SUPABASE_*`, `PG*`, `DATABASE_URL` and the operator token from the environment, so the instance always uses the **in-memory store** (`/readyz` → `"persistence":"local"`) and can never touch Supabase. No migrations or seed data are needed: every run is created through the app.

**Ready** = the script prints `READY http://127.0.0.1:<port>` and exits 0. Before that it requires `/readyz` 200, then `GET /` serving `#launch-form`, then every `/assets/*` bundle file that page references returning 200. The instance record is printed as JSON (pid, port, url, log, git HEAD).

Isolation: each `--name` gets its own port, process and in-memory store, so instances can run side by side. They share one thing: the Wikimedia rate limit for this machine's IP and User-Agent. `launch` refuses a name that is already running. Never drive a server you did not start (for example a developer's `uvicorn --reload` on :8000). It may run on other code, and its runs belong to that session.

## Doctor

```sh
$W doctor [--name default]
```

This check is read-only. Run it first, and whenever something looks off. `FAIL` lines exit 1:

- the pid is still our uvicorn and it owns the port (`ss -ltnp`)
- `/healthz` and `/readyz` return 200, and the page and its bundle load
- `build matches HEAD`: the instance was launched from the current commit. If it fails, stop and relaunch.
- `Wikipedia reachable`: the es.wikipedia API returns 200.

`warn` lines don't fail the check:

- `committed bundle current`: `frontend/src` or `src/wikigraph/static` have uncommitted changes, so relaunch with `--build` before you verify UI changes.
- `User-Agent configured`

## Drive

Journeys are scripted Playwright sessions. Each one maps to a feature in `features/`:

```sh
$W journey launch [--seed "Apache Spark"] [--language es|en] [--depth 1] [--video]
RUN=$(cat odd/verify-wikigraph/evidence/<stamp>-launch/run-id.txt)
$W journey reopen --run $RUN
$W journey select --run $RUN
$W journey lens --run $RUN
$W journey search --run $RUN
$W journey launch-errors
```

- Without `--run`, `reopen`, `select`, `lens` and `search` first create a completed run through `POST /api/runs`. That is a precondition, not the feature under test. Pass `--run` to reuse one and avoid extra launches. The launch limit is 5 per IP per minute.
- `--headed` shows the browser. `--video` records a `.webm`. `--out DIR` overrides the evidence directory.
- Exit code 0 means every check passed. 1 means at least one `FAIL`, or an exception, which is recorded as a failed check with a `failure` screenshot.

Stable handles for ad-hoc driving, all from `frontend/index.html`:

- Form `Create a graph`, combobox label `Wikipedia article` (`#launch-seed`, suggestions in `#launch-suggestions [role=option]`), submit button `#launch-submit` (`Create graph`)
- `#app[data-view]`: `landing` or `graph` (one page, the graph swaps in without a load). In the graph view `#app[data-search]` is `collapsed` or `open`: focusing the compact field (placeholder `New graph from an article`) opens depth, Create graph and recent searches in place of the details; Escape or leaving an empty field closes it
- `#app[data-state]`: `empty`, `searching`, `suggestions`, `not-found`, `invalid-url`, `loading`, `ready`, `creating` or `network-error`
- No edition control: a pasted link carries its edition, anything else uses the browser language (es* → es, else en). Depth radios `#launch-depth input[name=depth]` (default 3) show only with a preview, under the graph `#preview-graph`
- `#launch-message` (preview state) and `#launch-error` (role `alert`, backend errors); recent searches in `#recent-list` (localStorage `wikigraph.recentSearches`)
- Details column `#details`: `#graph-title`, status line `#graph-status` with `#graph-status-label` (`Building`/`Waiting`/`Interrupted`/`Failed`/`Expired`/`Ready`), `#graph-resume`, `#notice` (request errors), facts `#fact-crawled`, `#fact-found`, `#fact-links`, `#fact-communities`, `#fact-depth`, and `#copy-link`
- Region `Interactive graph` (`#graph-map`), `#lens-community` (disabled while building), `#lens-level`, `#legend li` (communities named after their central article, with sizes)
- Selected article `#selection` with `#selection-title`, `#selection-level`, `#selection-links`, `#selection-community-name`, link `Open on Wikipedia` and `#selection-close`
- Canvas state: `window.__wikigraph`, with `.graph` (Graphology), `.sigma`, `getState()` (`settling`/`re-heating`/`static`), `getSpotlight()`, `getSelected()` and `getLens()`. `#graph-status-label` reads `Ready` for a completed graph in view.
- URL state: `/?run=<id>&color=community|level`

To write an ad-hoc check, copy a `j_*` function in `scripts/wgv.py` and add it to `JOURNEYS`. Then it inherits evidence capture and failure handling. For the API surface, use plain `curl` against the instance URL, for example `curl -s $URL/api/runs/$RUN | jq`, or `curl -N $URL/api/runs/$RUN/events` for SSE.

## Evidence

Every journey writes `odd/verify-wikigraph/evidence/<YYYYmmdd-HHMMSS>-<journey>/`. `odd/` is git-ignored, and nothing in this skill deletes it:

- `NN-<step>.png`: a full-page screenshot after each user action
- `NN-<step>.aria.txt`: the page URL plus an ARIA snapshot of `body`
- `journey.json`: every check with pass/fail and detail, the git HEAD and the instance URL
- `console.txt`: browser console and uncaught page errors. Any `pageerror` fails the journey.
- `launch` only: `run-id.txt`, `run-state.json` (`GET /api/runs/{id}`) and `graph-summary.json` (counts, truncation, communities)
- `video/*.webm` with `--video`
- Server log: `odd/verify-wikigraph/logs/<name>-<stamp>.log`

Proof standards:

- Drive the real user path: type in the form and click chips, buttons and canvas nodes with the mouse. Do not call `window.__wikigraph.setLens()` or similar internals to cause a behavior. Read them only to observe it.
- Capture the action and its result, not just the final screen. Journeys screenshot each step.
- Cross-check the UI against server state. The run must exist in `GET /api/runs/{id}`, and the counters and node counts in the UI and the API must agree. A matching screenshot alone is not proof.
- The only boundary is Wikipedia, and it is real. Do not swap in `tests/support/mediawiki.FakeMediaWiki` to make a journey pass. If Wikipedia is unreachable or rate-limits you, report the journey as blocked.
- If a journey fails, report it with its evidence directory. Never loosen a check to get a pass. Add the cause to that feature's `Gotchas`.

## Cleanup

```sh
$W stop [--name default]     # SIGTERM to the process group launch created, SIGKILL after 10s
$W list                      # instances this harness knows about
```

`stop` kills only the recorded process group, and only after it confirms the pid's cmdline is still our `uvicorn wikigraph.app:app --port <p>`. It never kills by name. It deletes `odd/verify-wikigraph/instances/<name>/` and keeps `logs/` and `evidence/`. In-memory runs die with the process. Run `stop` after every session, including failed ones. Delete old evidence only when the user asks.

## Gotchas

- **The committed bundle is what gets served.** `src/wikigraph/static/` is tracked build output. `--build` rewrites those tracked, hash-named files, so you get a git diff. Commit it only if the change is meant to ship a new bundle, and otherwise `git checkout -- src/wikigraph/static`.
- Real Wikipedia changes over time, so node counts vary between runs. Assert relationships (UI = API, no dangling edges, a single seed), not fixed numbers. On 2026-12-06, `Apache Spark` (es) at depth 1 gave 46 nodes and 1 crawled article.
- The UI has no node-cap control (always 5000). To test the cap, use the API: `POST /api/runs` with a `nodeCap`.
- Depth 2–3 from the UI with the default User-Agent can take minutes. Raise `--timeout` (seconds) or set `WIKIGRAPH_USER_AGENT`.
