# wikiGraph

wikiGraph crawls links between Wikipedia articles and presents the result as an interactive, directed graph. It supports Spanish and English editions, bounded breadth-first runs, live progress, and shareable run URLs. This README is the canonical current guide to implemented behavior, architecture, security, local development, and deployment. Source and tests are linked inline so behavior can be checked without treating historical reports as current verification.

## Quick start

Requirements: Python 3.11+, `uv`, Node.js/npm for frontend work. Install the Python project and run the API locally:

```sh
uv sync
uv run uvicorn wikigraph.app:app --reload
```

The local default uses in-memory run storage and is for development; its runs do not survive a process restart. Set `WIKIGRAPH_USER_AGENT` to a [policy-compliant](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy) value with your contact details, such as `wikiGraph/0.1 (https://example.org/you; you@example.org)`. The built-in default carries no contact, so Wikimedia limits it to 10 requests per minute and a depth-2 crawl spends most of its time waiting out HTTP 429 responses. Open the API-served UI at <http://127.0.0.1:8000>. Run the Python suite with `uv run pytest`; build the frontend with `npm --prefix frontend ci && npm --prefix frontend run build`. These are commands, not claims that checks have been run for this documentation change.

## Product behavior

### Launch and input

A run accepts a Wikipedia article title or an HTTP(S) URL on a Wikipedia subdomain. URL edition and the selected `es`/`en` edition must agree. The seed is normalized and resolved through MediaWiki; missing pages and non-article namespaces are rejected. Launch input is `seed`, `language` (`es` or `en`, default `es`), `depth` (1–3, API default 1), and `nodeCap` (1–5000, API default 5000). The UI currently initializes the seed to Apache Spark, edition to Spanish (`es`), depth 2, and cap 5000. References: [`seed.py`](src/wikigraph/seed.py), [`app.py`](src/wikigraph/app.py), [`launcher.js`](frontend/src/launcher.js); tests: [`test_article_resolution.py`](tests/integration/api/test_article_resolution.py), [`test_launch_input.py`](tests/integration/api/test_launch_input.py), [`test_launch_protection.py`](tests/integration/api/test_launch_protection.py).

### Crawl and graph semantics

The crawler traverses breadth-first, one depth level at a time, and crawls each canonical article once. Each batch of up to 50 source articles fetches its links and its redirect-resolved targets (500 per request) concurrently, and the next batch of the same level is fetched while the current one is merged. It follows links in the chosen edition, resolves redirects, and excludes missing pages and non-article namespaces. The graph is directed: an article linking to another creates a source-to-target edge; cycles and reciprocal links are retained. Nodes are unique by canonical title and edges are deduplicated. The node cap bounds nodes; when discovery would exceed it, the graph is marked truncated and edges to absent nodes are omitted. Thus the returned graph has no dangling edges and `discovered` equals its node count. `crawled` counts source articles actually fetched, which may be lower than discovered. References: [`crawler.py`](src/wikigraph/crawler.py), [`mediawiki.py`](src/wikigraph/mediawiki.py); tests: [`test_crawl_depth.py`](tests/integration/api/test_crawl_depth.py), [`test_node_cap.py`](tests/integration/api/test_node_cap.py).

A completed run is partitioned server-side with NetworkX Louvain on the directed graph, fixed seed 0 and resolution 1.0. IDs are normalized by descending community size, then lexicographically by smallest member title; ID 0 is the largest group. Graph payloads include `communityCount` and `modularity`. References: [`communities.py`](src/wikigraph/communities.py), [`runs.py`](src/wikigraph/runs.py); tests: [`test_communities.py`](tests/integration/api/test_communities.py).

### User experience

The launcher accepts text or a pasted Wikipedia URL, edition and depth controls, and a node cap. It locks the form during launch, reports inline errors/progress, and displays crawled versus discovered counts. The graph view is a directed Sigma/Graphology canvas: node size reflects degree; color can encode community or crawl level; hovering previews an article, clicking pins it, and the backdrop clears selection. Live snapshots update the same graph view without rebuilding its canvas or resetting its camera and existing node positions. Resizing or expanding/collapsing the graph schedules a repaint even when the layout is static. The initial layout settles, becomes static, and reheats briefly when live snapshots change node or edge membership, or on actual node dragging with a mouse or one finger; metadata-only and unchanged snapshots stay static. On touch screens, tap a node to pin its article, drag the background to pan, and use two fingers to zoom/rotate; adding a second finger releases a held node for navigation. A touch drag or cancellation does not select an article. Article details link to the selected Wikipedia edition. See [`launcher.js`](frontend/src/launcher.js), [`experience.js`](frontend/src/experience.js), and UI tests [`test_graph_view.py`](tests/e2e/test_graph_view.py) through [`test_launcher_accessibility.py`](tests/e2e/test_launcher_accessibility.py).

## API and run lifecycle

The API is implemented in [`app.py`](src/wikigraph/app.py); request/response models use camelCase JSON.

| Route | Behavior |
|---|---|
| `POST /api/runs` | Validate seed and admission limits, create a run, return `runId` (201). |
| `GET /api/runs/{runId}` | Read status and progress. |
| `GET /api/runs/{runId}/events` | Server-Sent Events for progress and terminal status. |
| `GET /api/runs/{runId}/preview` | Return checkpoint preview where available, marked incomplete; preview community values are placeholders. |
| `GET /api/runs/{runId}/graph` | Return completed graph; non-completed, recoverable, overload-waiting, failed, or expired runs return appropriate errors. |
| `POST /api/runs/{runId}/retry` | Resume eligible recoverable/overload-waiting run from its checkpoint (202). |
| `POST /api/operator/runs/{runId}/cancel` | Optional operator-only durable cancellation; requires its separate configured bearer token. |
| `GET /healthz`, `GET /readyz` | Process liveness and persistence readiness, respectively. |

The durable production store records progress/checkpoints and uses ownership leases so a retry can resume without publishing partial work as a completed Graph. Completed graphs expire after seven days; non-completed run records have a 24-hour expiry. Cleanup runs at startup and every 15 minutes by default (`WIKIGRAPH_RETENTION_INTERVAL_SECONDS` can override with a positive value). Expiration removes reconstructive graph/checkpoint data while retaining an expired tombstone so a known expired URL is distinguishable from an unknown run. These are source/configured semantics, not evidence of elapsed production retention. References: [`runs.py`](src/wikigraph/runs.py), migrations [`00000`](supabase/migrations/20260922000000_crawl_runs.sql) and [`00004`](supabase/migrations/20260922000004_run_retention.sql); tests: [`test_run_lifecycle.py`](tests/integration/persistence/simulated/test_run_lifecycle.py), [`test_checkpoints.py`](tests/integration/persistence/simulated/test_checkpoints.py), [`test_retention.py`](tests/integration/persistence/postgres/test_retention.py).

## Architecture decisions

These four decisions were consolidated from the former ADR documents; rationale and constraints are retained here.

1. **Graph, not tree.** Wikipedia links contain cycles and shared targets. A tree duplicates the same article beneath multiple parents and obscures cycles; the graph represents each canonical article once and each discovered directed relation as an edge. See [`crawler.py`](src/wikigraph/crawler.py) and [`test_crawl_depth.py`](tests/integration/api/test_crawl_depth.py).
2. **Truncation preserves referential integrity.** At the node cap, omit links to nodes that could not be admitted. Keeping dangling edges would let renderers fabricate phantom nodes and make counts misleading. See [`crawler.py`](src/wikigraph/crawler.py) and [`test_node_cap.py`](tests/integration/api/test_node_cap.py).
3. **Community detection uses directed modularity.** Pass the directed graph unchanged to NetworkX rather than inventing an undirected projection/deduplication convention or adding a heavier alternate dependency. Fixed seed/resolution and normalized IDs make results deterministic for a pinned library version. See [`communities.py`](src/wikigraph/communities.py), [`pyproject.toml`](pyproject.toml), and [`test_communities.py`](tests/integration/api/test_communities.py).
4. **Wikimedia overload handling honors provider backpressure.** HTTP 429/503 and `maxlag` trigger retries with `Retry-After`/lag when supplied, capped at 45 seconds; otherwise bounded jittered exponential delay is used, up to ten attempts. The shared governor applies cooldown to later requests rather than letting each crawl loop bypass a common budget. Exhaustion surfaces an overload-waiting run that can be retried. See [`mediawiki.py`](src/wikigraph/mediawiki.py), [`governor.py`](src/wikigraph/governor.py), and [`test_overload_recovery.py`](tests/integration/mediawiki/test_overload_recovery.py).

## Security and privacy

- Production startup requires server-only `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `WIKIGRAPH_USER_AGENT`, and `WIKIGRAPH_IP_HASH_SECRET`; startup validates canonical persistence and required runtime schema. Do not place these in browser or Cloudflare configuration. See [`app.py`](src/wikigraph/app.py), [`mediawiki.py`](src/wikigraph/mediawiki.py), and [`render.yaml`](render.yaml).
- Launch abuse limits are enforced by shared atomic Supabase admission in production: defaults are 5 per IP/minute, 30 per deployment/minute, 50 per IP/day, and 10,000 IP keys. The IP identity is HMAC-hashed using the server secret; the app uses the request's client host and does not trust client-supplied forwarding identity headers. Local-only fallback limiting is process-local and is not a distributed production control.
- Wikimedia requests use a configured descriptive User-Agent. A deployment-wide durable governor allows at most three requests in flight and 200 attempts per minute, the limits Wikimedia publishes for a client with a compliant User-Agent; each new run snapshots a positive attempt quota (default 120). Cache hits do not consume upstream attempts. See [`governor.py`](src/wikigraph/governor.py), [`mediawiki.py`](src/wikigraph/mediawiki.py), and migrations [`00001`](supabase/migrations/20260922000001_wikimedia_governor.sql), [`00008`](supabase/migrations/20260926000008_run_attempt_quota.sql) and [`00014`](supabase/migrations/20261206000014_concurrent_wikimedia_governor.sql).
- The Cloudflare Worker forwards `/api` and `/api/*` to Render and streams responses/SSE; it is routing, not authentication or origin hiding. There is no CORS-based or origin-based security guarantee. See [`worker.js`](cloudflare/worker.js) and [`worker.test.js`](cloudflare/worker.test.js).
- Operator cancellation is separate from ordinary API access. Configure `WIKIGRAPH_OPERATOR_CANCEL_TOKEN` as a dedicated random secret at least 32 characters, distinct from the IP-hash and Supabase secrets. Send only from a trusted operator environment; never expose it in URLs, browser requests, or frontend config. Without valid configuration the route is unavailable. Cancellation fences later admissions; an already-granted upstream attempt can finish and remains charged. See [`app.py`](src/wikigraph/app.py), [`runs.py`](src/wikigraph/runs.py), and migration [`00010`](supabase/migrations/20260928000010_run_cancellation.sql).
- Runtime migrations revoke browser-role table/RPC access and enable RLS policies; keep those protections when adding migrations. The service-role credential remains a high-privilege server secret. See [`20260922000005_runtime_security.sql`](supabase/migrations/20260922000005_runtime_security.sql).

## Local development and checks

Run the fast pure-rule checks (install frontend dependencies once first with `npm --prefix frontend ci`):

```sh
uv run pytest tests/unit
npm --prefix frontend test
```

Python API and module integration tests use local deterministic fakes/stubs for upstream Wikimedia behavior:

```sh
uv run pytest tests/integration
```

All real PostgreSQL/PostgREST contracts use the same fresh owned local harness:

```sh
.venv/bin/python scripts/test_postgres.py -- \
  .venv/bin/python -m pytest -q tests/integration/persistence/postgres
```

`scripts/test_postgres.py` uses pinned PostgreSQL 16 Alpine and PostgREST v12.2.3 images, binds the dynamically allocated PostgREST port only to loopback, applies checked-in migrations to a fresh database, and injects service, anon, and authenticated role JWTs into the explicit child command. It refuses a missing child command, does not interpolate through a shell, removes inherited `WIKIGRAPH_*`, `SUPABASE_*`, and database connection variables from the child, and cleans only resources named for its fresh run. State is confined to `odd/test-postgres/<run-id>`. Do not pass production credentials or point the harness at an external database; it accepts no external database URL. Podman and the exact images must already be available locally; the runner does not pull images or upgrade versions. Privileged admin SQL is limited to fixture clock/lock/data setup and cleanup through the validated owned-container receipt. Role-boundary tests and application/store calls use their ordinary service, anon, or authenticated JWTs, never the admin connection. The former ticket-specific harness scripts are retired and must not be used; they can target fixed container names and may destroy resources outside this owned run.

Ordinary pytest without the owned harness explicitly skips the database contracts. When invoked through the harness, the selected contracts run against its owned loopback PostgREST instance; a missing-configuration skip is not accepted as a database pass. Offline unit/API/simulated passes and collection do not prove any real SQL behavior. The full owned-database command above remains the runtime proof for constraints, RPCs, transaction/locking, role isolation, cross-client/process durability, expiry, and cleanup.

Browser E2E requires the frontend build and Chromium:

```sh
npm --prefix frontend run build
uv run playwright install chromium
uv run pytest tests/e2e
```

Run the complete suite and the other project checks with:

```sh
uv run pytest
uv run mypy src
node --test cloudflare/worker.test.js
```

`uv run pytest` remains the all-Python-tests command. [`tests/scenarios.tsv`](tests/scenarios.tsv) maps original Python and Worker scenarios to their current behavior checks. The mapping is many-to-many: a composite scenario may be split, and several redundant scenarios may share a surviving check. It is provenance, not execution evidence or a coverage percentage. The Worker tests remain a separate Node command. Local fake-upstream tests do not exercise hosted Wikimedia or prove hosted E2E/deployment properties.

### Choosing the test level

Preserve observable behavior, not each existing test. Use the narrowest public interface that can expose the regression:

| Level | What earns a check here |
|---|---|
| Python/frontend unit | Seed parsing and errors, community ordering, color/size rules, legend entries, node highlight and dim rules, URL encoding, and launch limits. Expected results come from independent examples, not the implementation's own helpers. |
| API integration | HTTP validation, status/payload shapes, admission, SSE, retry, redaction, and graph counters. These are different guarantees from the pure rules behind the routes. |
| Provider/cache integration | Pagination, batching, bounded retries, cache identity isolation, provider charges, and fail-open/fail-closed behavior at controlled HTTP seams. |
| Persistence integration | Public snapshot/lifecycle and adapter contracts. Keep real database transactions, cross-client visibility, locks, roles, and RPC guarantees in the credential-gated Postgres group. |
| Browser E2E | One journey per guarantee that needs a real browser: launch and reopen, keyboard interaction, live progress and failure, the lens painted on the canvas and restored from the URL, selection, touch and mouse physics, and layout. A correct color helper alone does not prove that the browser paints it, but one paint check per lens is enough. Each test that waits for the 6 s physics settle costs about 7 s, so combine steps on one page instead of booting a new page per assertion. |
| Worker/release integration | Public request dispatch, headers, incremental SSE, origin failure, exact release identity, and no duplicate deployment requests. |

The shared fake-upstream API fixture runs the real governor with the existing deterministic clock instead of waiting for provider-budget delays. Dedicated governor tests still assert rate, quota, fairness, and concurrency guarantees. Browser layout/stability checks retain the real browser where elapsed behavior is the guarantee. Cache timeout tests verify the configured httpx request budget and handling of transport timeout exceptions; they do not claim to test socket deadline enforcement.

Before removing a costly or redundant case, identify its surviving test and the observable assertion that replaces it. Do not substitute private storage mutation, export-list inspection, or a calculation repeated from production code for a behavior check. Mock external HTTP, persistence, and time where needed—not internal business logic. To check assertion quality, bounded isolated fault probes can establish that a plausible regression actually fails; selected caught faults are not a global mutation score. Missing database/provider infrastructure remains an explicit gap, never a pass.

### Continuous integration

GitHub Actions runs [`ci.yml`](.github/workflows/ci.yml) for pull requests and pushes to `main` in three parallel jobs. The `frontend` job runs the frontend unit and Cloudflare Worker tests, builds the frontend, and uploads it. The `python` job installs dependencies from `uv.lock` with `uv sync --frozen --all-groups` and runs `uv run mypy src`, the unit tests, and the integration tests. The `e2e` job waits for `frontend`, downloads its artifact into `src/wikigraph/static/`, and runs `uv run pytest tests/e2e` in four shards. `WIKIGRAPH_E2E_SHARD=<index>/<total>` keeps every `<total>`-th test by sorted node ID, so you can run one shard locally. uv and Playwright browsers are cached. The workflow uses the Python version in `.python-version`, uv 0.9.25, and Node.js 22.12.0.

CI is intentionally secret-free: it does not receive hosted or production database credentials, so database integrations requiring configured PostgREST credentials are not enabled there. The CI artifact is the built `src/wikigraph/static/` directory—not a promise that rebuilt hash-named files match generated files committed in the source tree. It is named `frontend-<checked SHA>` and retained for 30 days. It is uploaded before the browser tests finish, and the deploy workflow accepts it only from a run where every job passed. The affected graph-click browser test opts into Playwright tracing in CI; retrieve `graph-click-<SHA>-<run ID>-<attempt>` from that run's Artifacts (7-day retention) for `trace.zip`, `screenshot.png`, and bounded `diagnostics.json`. The artifact is attempted even when tests fail and is harmlessly absent if the targeted test never runs. Every failed browser test also saves a Playwright trace and a screenshot under `test-results/playwright/`, which CI uploads as `playwright-traces-<run ID>-<attempt>-shard<N>`. To capture locally, run that test with `WIKIGRAPH_GRAPH_CLICK_DIAGNOSTICS=1`; evidence is written under ignored `test-results/graph-click/` only when using the local stub server. Tracing may perturb timing, and a passing instrumented run is not proof of a fix. For a pull request, the checked SHA is GitHub's synthetic merge commit SHA; on a push to `main`, it is the pushed commit SHA. A later manual deployment must use the artifact from the successful `main` push for the exact source commit being deployed, rather than rebuilding a different revision.

### Approved production releases

Production deployment is manual and serial: GitHub Actions deploys only from `main`. The optional `ci_run_id` input lets an operator explicitly select a successful CI push to `main`; when left empty, the workflow chooses the latest successful run with a valid unexpired exact-SHA frontend artifact. Discovery requests completed runs filtered by `main` and `push`, examines up to ten pages of 100 runs each (stopping on an empty or short page), then sorts eligible results by the required `created_at` timestamp descending, with run ID descending as a tie-breaker. It does not assume that GitHub returns newest runs first or send undocumented sort parameters ([GitHub REST workflow-runs API](https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-workflow)). The read-only preflight verifies the run repository/workflow/event/branch/result, confirms its exact 40-character commit is still an ancestor of current `main`, and checks the unexpired `frontend-<SHA>` artifact from that run. Missing, expired, or mismatched artifacts make discovery continue to older runs within the collected window; malformed ordering timestamps fail clearly instead of selecting an arbitrary run. GitHub API permission/server errors and malformed listing, comparison, or artifact responses stop clearly instead of silently selecting another source. It uses the built-in `GITHUB_TOKEN` with read-only Actions and Contents permissions; no additional preflight token or GitHub environment/protection API access is required. The `production` environment remains attached to the deploy job to provide its existing secrets and variables; app code does not constrain its reviewer or branch settings. The post-environment identity check runs the helper from the workflow's pinned `github.sha` source and must resolve the same release SHA before provider deployment steps; the selected release source is checked out afterward. A GitHub API or permission error stops release and identifies the endpoint path and HTTP status without exposing response headers or credentials.

Use **Actions → Manual production deployment → Run workflow**. Leave `ci_run_id` empty to select the latest eligible CI run automatically, or provide its numeric run ID from the successful **CI** run's URL to pin that explicit run. The workflow records its selected run ID and source SHA in the job summary, then rechecks and downloads using that pinned run ID. Configure the existing deployment values in the `production` environment:

| Setting | Purpose |
|---|---|
| `RENDER_API_KEY` (environment secret) | Render API key used for the exact-commit deployment. |
| `RENDER_SERVICE_ID` (environment variable) | ID of the existing `wikigraph-api` service. Deployment checks that it still targets this repository's `main` branch and automatic deploys are disabled. |
| `CLOUDFLARE_API_TOKEN` (environment secret) | Token scoped to the intended account and Worker script deployment/assets upload; do not use an account-global token. |
| `CLOUDFLARE_ACCOUNT_ID` (environment variable) | ID of the intended Cloudflare account. Confirm account and plan independently; the workflow does not change plan, domain, or billing settings. |

Only a completed successful `push` run for `main` under `.github/workflows/ci.yml` is accepted; PR artifacts, arbitrary refs, a different repository, expired artifacts, and commits no longer ancestral to current `main` are rejected. CI artifacts expire after 30 days, so automatic discovery skips expired artifacts and searches older eligible runs within its bounded ten-page window. The workflow downloads that artifact and checks out its validated source SHA; it does not rebuild the frontend. Wrangler is invoked at the exact release `4.148.0`.

Render automatic deploys are disabled in [`render.yaml`](render.yaml). One exact-commit Render deploy is requested with cache retained; an ambiguous POST response is not retried, and an operator must reconcile Render before any retry. The workflow waits for that deploy to be `live`, verifies the reported commit, then checks only `https://wikigraph.onrender.com/readyz` (no crawl). It deploys the tested static artifact and source Worker to Cloudflare only after readiness succeeds. Supabase migrations are never run by CI/CD and remain separately operator-approved.

This is not an atomic cross-provider release. If Cloudflare deployment fails after Render becomes live, the backend remains updated; there is no automatic rollback or schema action. Reconcile provider state and choose any recovery explicitly. The workflow does not require environment reviewers or a `main`-only environment policy. Owners may retain or remove hosted environment protections themselves; simply naming an environment does not require approval.

## Deployment and operations

### Runtime and database

Render's [`render.yaml`](render.yaml) defines the Python web service (`uv` install/sync, Uvicorn, `/readyz` health check) and default launch/run quotas. Configure each `sync: false` variable in the Render service environment; no secrets belong in the repository. Production uses Supabase as canonical run storage and also for shared launch admission, Wikimedia governor, response cache, checkpointing, retention, and cancellation RPCs.

Before runtime deployment, an authorized operator must apply every migration in [`supabase/migrations/`](supabase/migrations/) in order, including runtime security `20260922000005` and cancellation `20260928000010` if the deployed runtime enables that endpoint. Verify `/readyz` against the intended Supabase project. It checks canonical database readiness; it does **not** prove the optional cancellation RPC works. Run authorized local PostgREST tests for optional RPC capability. Failed migration, readiness, or smoke checks reject cutover; there is no automatic fallback to an in-memory store.

Migration `20260924000006_bound_cache_identity_index.sql` changes the oversized cache uniqueness index. Its recorded migration procedure takes an `ACCESS EXCLUSIVE` table lock while changing the constraint/index. Plan and authorize this operational impact; apply the migration before a runtime relying on it. A production cache-write failure was historically traced to PostgreSQL index row-size limits; do not repeat heavy runs against a schema lacking the fix. See migration [`00006`](supabase/migrations/20260924000006_bound_cache_identity_index.sql) and tests [`test_cache_identity.py`](tests/integration/persistence/postgres/test_cache_identity.py).

Each newly created run snapshots `WIKIGRAPH_RUN_ATTEMPT_QUOTA` (default 120, must be positive). Raising the service setting affects new runs only; an existing retry retains the original snapshot and quota already spent. Do not launch concurrent production runs by default; the governor remains shared and provider-limited.

If enabling operator cancellation, separately generate/store a strong token in Render and the authorized operator secret store. Example trusted-shell request:

```sh
curl --fail-with-body -X POST \
  "https://wikigraph.onrender.com/api/operator/runs/${RUN_ID}/cancel" \
  -H "Authorization: Bearer ${WIKIGRAPH_OPERATOR_CANCEL_TOKEN}"
```

### Frontend

[`wrangler.jsonc`](wrangler.jsonc) deploys the Vite output at `src/wikigraph/static` through `cloudflare/worker.js`; API and SSE requests are proxied to `https://wikigraph.onrender.com`. Build/deploy from repository root:

```sh
npm --prefix frontend ci
npm --prefix frontend run build
npx wrangler whoami
npx wrangler deploy --config wrangler.jsonc
```

Before deployment, verify the selected Cloudflare account and its plan/billing/resource view; `wrangler whoami` alone confirms neither plan nor cost. Do not enable paid features, configure a custom domain, or deploy if account/plan selection is unclear. API/SSE bypass static asset routing/cache. Rollback is a Cloudflare Worker deployment rollback, for example `npx wrangler deployments list --config wrangler.jsonc` followed by an authorized `npx wrangler rollback --config wrangler.jsonc`; this does not roll back Render or Supabase. There is no migration of old in-memory runs or URLs. Never point the new runtime at an unmigrated database or restore old direct database grants as an automatic rollback. Revoke-first ownership migration requires adapter-level launch/progress/completion verification and a cutover/drain plan; equivalent raw REST/RPC tests alone did not establish the old/new application adapters' behavior.

## Verification status and production gaps

**The earlier documentation consolidation did not run behavior tests, a build, a database migration, a hosted smoke test, or a deployment.** Local regression checks for later changes do not establish hosted or production acceptance. Source and test references above identify implemented/tested contracts, not checks executed in this change. Historical ticket-29 reports recorded successful bounded local tests and selected hosted smokes, but also recorded that the automated gate exited 1 and that production acceptance remained incomplete. A past result is not current deployment evidence.

The historical ticket-29 disposition explicitly accepted issue closure while all nine original production criteria remained unproven/incomplete; closure was an owner risk waiver, not nine passes. The historical states and outstanding proof are:

| Production criterion | Historical evidence status; still missing |
|---|---|
| Spanish and English deployed runs | Bounded small-run/browser smoke recorded; full 2,500-article acceptance journeys pending. |
| Reopen and seven-day retention | Immediate URL reopen recorded; seven elapsed days of production retention pending. |
| Render restart/checkpoint recovery | Pending operator-controlled restart and same-run retry receipt. |
| Representative 2,500-article benchmark | Warm and mixed-cache samples recorded; representative, repeatable fully cold hosted run pending. Virtual-clock estimates are not wall-clock measurements. |
| Concurrent global budget and fairness | Local governor evidence recorded; deployed cross-process fairness evidence pending. |
| Injected 429/503/maxlag recovery | Hosted recovery proof pending; any fault exercise must use an isolated approved harness, never live Wikimedia. |
| Supabase failure fail-closed and retention | Readiness probe evidence recorded; controlled availability failure and seven-day retention boundary pending. |
| Higher budget disabled | Pending: historical personal TEST service used a 1,500 attempt override; original provider eligibility, monitor thresholds, and automatic fallback were unproven. |
| Failed check rejects cutover | Complete deployed cutover-gate receipt pending. |

The historical record also lacked required deployed measurements (attempts, continuations, cache hits, retry delays, fairness, persistence effects, CPU and memory) and operator-controlled restart authority. Ownership migration adapter-level end-to-end proof, no-active-run cutover evidence, and a safe rollback procedure were missing. Do not apply a revoke-first migration based only on equivalent raw REST/RPC tests.

Personal TEST receipts, bounded canaries, historical deployments, prior run IDs, and a local benchmark do not close these gaps or authorize a new production run/deployment. The historical report referenced `benchmarks.ticket19_representative` and `benchmarks.ticket29_production_gate`; those benchmark scripts are absent in this working tree, and the two tests specific to those retired benchmarks have been removed. Product regression tests use the shared `DeterministicClock` in [`tests/support/api.py`](tests/support/api.py). See the historical Git version of `docs/ticket-29-production-gate.md` and local issue history for detailed receipts and caveats; these were consolidated here so active operational guidance has one current home, not to erase history.

## Documentation map

This README is the single current project/product reference. `docs/agents/*.md` and `.agents/skills/` remain agent workflow/instruction assets, not competing product documentation. The former ADR, deployment, security and ticket-29 report content is reconciled into the sections above; those seven documents have been retired in favor of this reference. Local `.scratch/` issue history remains unchanged and historical Git references are retained deliberately.
