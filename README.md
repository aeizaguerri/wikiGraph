# wikiGraph

wikiGraph crawls the links between Wikipedia articles and draws them as an interactive directed graph. You give it a seed article, an edition (Spanish or English), a depth, and a node cap. It crawls breadth-first, streams progress to the browser, and gives each run a URL you can reopen.

The [`docs/`](docs/README.md) folder explains the architecture, the run lifecycle, the database, and deployment in depth.

## Run it locally

You need Python 3.11 or newer and [`uv`](https://docs.astral.sh/uv/).

```sh
uv sync
export WIKIGRAPH_USER_AGENT="wikiGraph/0.1 (https://example.org/you; you@example.org)"
uv run wikigraph
```

Open <http://127.0.0.1:8000>.

Set `WIKIGRAPH_USER_AGENT` to a value with your contact details, as the [Wikimedia User-Agent policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy) asks. Without it, Wikimedia limits the client to 10 requests per minute, and a depth-2 crawl spends most of its time waiting.

Local runs are kept in memory. They are lost when the process stops.

The built frontend is committed in `src/wikigraph/static/`, so you need Node.js only to change the frontend. To rebuild it:

```sh
npm --prefix frontend ci
npm --prefix frontend run build
```

## How a crawl works

- The seed is an article title or a Wikipedia URL. A URL must match the selected edition.
- Depth is 1 to 3. The node cap is 1 to 5000.
- The crawler visits each article once and follows links in the same edition. It resolves redirects and skips missing pages and non-article namespaces.
- Edges are directed, from the linking article to the linked one. Cycles and reciprocal links stay in the graph.
- When the node cap is reached, the run is marked truncated. Links to articles that did not fit are dropped, so no edge points at a missing node.
- A finished graph is split into communities with NetworkX Louvain, with a fixed seed so results repeat. Community 0 is the largest.
- When Wikimedia answers 429, 503, or `maxlag`, the client backs off and retries. If retries run out, the run moves to `overload_waiting` and you can retry it from its last checkpoint.

## API

The FastAPI app in [`src/wikigraph/app.py`](src/wikigraph/app.py) serves the API and the static UI. JSON fields are camelCase.

| Route | Purpose |
|---|---|
| `POST /api/runs` | Start a run. Body: `seed`, `language`, `depth`, `nodeCap`. Returns `runId`. |
| `GET /api/runs/{runId}` | Run status and progress. |
| `GET /api/runs/{runId}/events` | Progress as Server-Sent Events. |
| `GET /api/runs/{runId}/preview` | Partial graph from the latest checkpoint. |
| `GET /api/runs/{runId}/graph` | The completed graph. |
| `POST /api/runs/{runId}/retry` | Resume an `overload_waiting` or `recoverable` run. |
| `POST /api/operator/runs/{runId}/cancel` | Cancel a run. Needs the operator bearer token. |
| `GET /healthz`, `GET /readyz` | Liveness, and readiness of the database. |

## Code layout

| Path | Contents |
|---|---|
| `src/wikigraph/` | Python backend: crawler, MediaWiki client, rate governor, run stores, communities. |
| `frontend/` | Vite app that renders the graph with Sigma and Graphology. |
| `cloudflare/worker.js` | Cloudflare Worker that serves the static UI and forwards `/api` to the backend on Render. |
| `supabase/migrations/` | Production database schema. Apply them in order. |
| `tests/` | `unit`, `integration`, and `e2e` (Playwright) suites. |
| `docs/` | How the project works inside. |

## Tests

```sh
uv run pytest tests/unit tests/integration
npm --prefix frontend test
node --test cloudflare/worker.test.js
uv run mypy src
```

The browser tests need the built frontend and Chromium:

```sh
uv run playwright install chromium
uv run pytest tests/e2e
```

The tests in `tests/integration/persistence/postgres` skip unless a real database is available. To run them against a fresh local PostgreSQL and PostgREST in Podman, use:

```sh
.venv/bin/python scripts/test_postgres.py -- \
	.venv/bin/python -m pytest -q tests/integration/persistence/postgres
```

CI in [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs everything above except the Postgres tests.

## Production

Production runs the backend on Render ([`render.yaml`](render.yaml)), the UI on Cloudflare ([`wrangler.jsonc`](wrangler.jsonc)), and stores runs in Supabase.

With `WIKIGRAPH_ENV=production`, the app refuses to start unless these server-only settings are present:

- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `WIKIGRAPH_USER_AGENT`
- `WIKIGRAPH_IP_HASH_SECRET`

Optional settings:

| Setting | Default | Purpose |
|---|---|---|
| `WIKIGRAPH_LAUNCHES_PER_IP` | 5 | Launches per IP per minute. |
| `WIKIGRAPH_LAUNCHES_PER_MINUTE` | 30 | Launches per minute for the whole deployment. |
| `WIKIGRAPH_LAUNCH_QUOTA` | 50 | Launches per IP per day. |
| `WIKIGRAPH_RUN_ATTEMPT_QUOTA` | 120 | Wikimedia requests a new run may make. |
| `WIKIGRAPH_OPERATOR_CANCEL_TOKEN` | unset | Enables the cancel route. Use a random value of 32 or more characters. |

To deploy:

1. Apply any new files in `supabase/migrations/` to the Supabase project. CI and the deploy workflow never run migrations.
2. Run **Actions > Manual production deployment** on `main`. The workflow takes the frontend artifact from a green CI run and deploys that exact commit to Render. When `/readyz` passes, it deploys the UI to Cloudflare.

The deploy is not atomic. If the Cloudflare step fails, Render keeps the new backend, and you must roll back by hand.
