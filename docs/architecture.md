# Architecture

wikiGraph is one Python process and one static web app. In production, four hosted services sit around them.

## Services

```mermaid
flowchart LR
	browser([Browser])
	subgraph cloudflare [Cloudflare]
		worker[Worker<br/>cloudflare/worker.js]
		assets[(Static assets<br/>src/wikigraph/static)]
	end
	subgraph render [Render]
		api[FastAPI app<br/>src/wikigraph/app.py]
	end
	subgraph supabase [Supabase]
		db[(PostgreSQL<br/>via PostgREST)]
	end
	wiki[Wikipedia<br/>MediaWiki API]

	browser -->|"/, assets"| worker
	worker --> assets
	browser -->|"/api/*, SSE"| worker
	worker -->|"proxy /api/*"| api
	api -->|"REST and RPC"| db
	api -->|"/w/api.php"| wiki
```

| Service | Role | Configured in |
|---|---|---|
| Cloudflare Workers | Serves the built frontend. Forwards every `/api` request to Render and streams the response back, so Server-Sent Events stay incremental. It does no authentication. | [`wrangler.jsonc`](../wrangler.jsonc), [`cloudflare/worker.js`](../cloudflare/worker.js) |
| Render | Runs the FastAPI app with Uvicorn on the free plan. Health check is `/healthz`. Automatic deploys are off. | [`render.yaml`](../render.yaml) |
| Supabase | PostgreSQL, reached only through PostgREST with the service-role key. It stores runs, launch limits, the shared Wikimedia rate budget, and the response cache. | [`supabase/migrations/`](../supabase/migrations/) |
| Wikipedia | Source of links and redirects. The app calls the MediaWiki Action API of the chosen edition. | [`src/wikigraph/mediawiki.py`](../src/wikigraph/mediawiki.py) |
| GitHub Actions | Runs CI on every pull request and push to `main`. Runs the manual production deploy. | [`.github/workflows/`](../.github/workflows/) |

Locally, FastAPI also serves the frontend from `src/wikigraph/static/`, and no Cloudflare or Supabase is involved.

## Local and production mode

`WIKIGRAPH_ENV=production` switches every stateful part from a process-local version to a Supabase-backed one. The app chooses once, at startup.

| Part | Local | Production |
|---|---|---|
| Run store | `InMemoryCrawlRunStore`. Runs are lost on restart and never expire. | `SupabaseCrawlRunStore`. Runs live in `crawl_runs`. |
| Launch limits | `LaunchLimiter`, counters in a dict. | `SupabaseLaunchAdmissionStore`, calls `admit_crawl_launch`. |
| Wikimedia budget | `GlobalWikimediaGovernor` alone. | The same governor, plus `SupabaseWikimediaAdmission`, which takes a slot from `acquire_wikimedia_attempt` before each request. |
| Response cache | `InMemoryResponseCache`, 10,000 entries. | `SupabaseResponseCache`, table `upstream_response_cache`. |
| Retention | None. | `expire_crawl_runs` at startup and every 15 minutes. |

Production startup fails if `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `WIKIGRAPH_USER_AGENT`, or `WIKIGRAPH_IP_HASH_SECRET` is missing, or if the database lacks a table or function the app needs. The app never falls back to memory in production.

## A run from launch to graph

```mermaid
sequenceDiagram
	autonumber
	participant B as Browser
	participant A as FastAPI
	participant D as Supabase
	participant W as Wikipedia

	B->>A: POST /api/runs {seed, language, depth, nodeCap}
	A->>W: resolve seed title
	A->>D: admit_crawl_launch(ip_hash, limits)
	A->>D: create_owned_crawl_run(...)
	A-->>B: 201 {runId}
	Note over A: crawl task starts in the background
	B->>A: GET /api/runs/{runId}/events (SSE)
	loop each batch of 50 articles
		A->>D: acquire_wikimedia_attempt (per request)
		A->>W: links and redirects
		A->>D: fenced_update_crawl_run(progress, checkpoint)
		A-->>B: event: progress
		B->>A: GET /api/runs/{runId}/preview
	end
	A->>A: Louvain communities
	A->>D: fenced_update_crawl_run(completed, graph)
	A-->>B: event: completed
	B->>A: GET /api/runs/{runId}/graph
```

1. [`seed.py`](../src/wikigraph/seed.py) parses the seed. A URL must point at the selected edition. The app then asks Wikipedia for the seed title, and rejects missing pages and pages outside the article namespace.
2. The client IP is hashed with HMAC-SHA256 and `WIKIGRAPH_IP_HASH_SECRET`. Only the hash reaches the database. The app reads the IP from the connection and ignores forwarding headers.
3. The crawl runs as an asyncio task inside the same process that accepted the launch. The section [Run lifecycle](runs.md) covers what happens when that process dies.
4. The events endpoint streams from the local task when this process owns the run. Otherwise it polls the database every 0.5 seconds. Both send a heartbeat every 15 seconds.
5. The browser also polls `GET /api/runs/{runId}` every second as a fallback to the event stream. The run ID goes into the page URL as `?run=`, so the URL reopens the run.

## The crawl

[`crawler.py`](../src/wikigraph/crawler.py) runs a breadth-first search, one depth level at a time.

- The frontier of each level is split into batches of 50 articles.
- For each batch, two calls run at the same time. One fetches the outgoing links of each article (`prop=links`). The other fetches the redirect-resolved targets of those links (`generator=links&redirects`).
- The crawler starts fetching the next batch while it merges the current one.
- Every link target is resolved through redirects to its canonical title. Missing pages, other namespaces, and self-links are dropped.
- A new title becomes a node at the current level and joins the next frontier. An edge is added once per source and target pair.
- When the node count reaches `nodeCap`, the run is marked truncated. Links to titles that did not fit are dropped, so every edge connects two nodes in the graph.
- After each batch the crawler saves a checkpoint. A checkpoint holds the frontier, the position in it, the nodes, the edges, and the counters.

`crawled` counts articles whose links were fetched. `discovered` counts nodes. A truncated or depth-limited run leaves nodes that were found but not crawled, so `crawled` is often lower.

When the crawl ends, [`communities.py`](../src/wikigraph/communities.py) runs NetworkX Louvain on the directed graph with seed 0 and resolution 1.0. Community IDs are renumbered by size, largest first, with ties broken by the smallest title. The graph payload carries `communityCount` and `modularity`.

## Talking to Wikipedia

Wikimedia limits clients to 3 concurrent requests and 200 requests per minute when the User-Agent has contact details. wikiGraph enforces that budget in two layers.

**In the process.** [`GlobalWikimediaGovernor`](../src/wikigraph/governor.py) keeps one queue per owner. An owner is a run ID, or `launch-validation` for seed checks. It serves the queues round-robin, so one large run cannot starve another. It starts a request only when fewer than 3 are in flight, fewer than 200 started in the last 60 seconds, and no cooldown is active.

**Across processes.** In production, each request also calls `acquire_wikimedia_attempt` before it starts. That function applies the same three rules to the whole deployment, using the governor tables in Supabase. It also charges the request to the run, and refuses once the run has used its attempt quota. The default quota is 120. See [Database](database.md#wikimedia-rate-budget) for how it works.

**On overload.** [`MediaWikiClient._get`](../src/wikigraph/mediawiki.py) treats HTTP 429, HTTP 503, and a `maxlag` error as overload. It waits for the `Retry-After` header, or for the reported lag, capped at 45 seconds. Without either, it waits 1, 2, 4, and so on seconds with jitter, also capped at 45. Each overload sets a cooldown on the governor, so every other run waits too. After 10 overloaded attempts the run moves to `overload_waiting`, and the user can retry it.

## Response cache

[`response_cache.py`](../src/wikigraph/response_cache.py) caches each MediaWiki response for 7 days. The cache key is the request kind (`article-links` or `redirects`), the edition, the sorted list of titles, the other request parameters including the continuation token, and a schema version. A response that needed an overload retry is not cached. A cache hit uses no Wikimedia request and costs the run no quota.

A network error or a 5xx response from Supabase counts as a cache miss, and the crawl goes on. A 4xx response is a bug, so it fails the crawl. The database keeps at most 10,000 entries and drops the oldest writes first. See [Database](database.md#response-cache) for why reads do not count.

## The frontend

The frontend is plain JavaScript built with Vite. Its files are in [`frontend/src/`](../frontend/src/).

| File | Contents |
|---|---|
| `main.js` | Page state, URL parameters (`run`, `color`), the event stream, polling, and the retry button. |
| `launcher.js` | The landing page: the article field and its suggestions, the preview and depth control, recent searches, and the launch request. |
| `wikipedia.js` | Reads Wikipedia from the browser for the landing: the seed parser, title suggestions from both editions, and the 40-article preview. |
| `preview-graph.js` | Draws the landing preview as a radial SVG graph. |
| `relief.js` | The landing's ambient canvas: draws the captured link graph and its relief, handles hover, click and pause. |
| `relief-crawl.js` | Pure breadth-first crawl and force layout over the captured links: growth, hold, leave phases and the next seed. |
| `contours.js` | Pure marching-squares contour lines for the relief heights. |
| `map-labels.js` | Collision-avoiding map label placement on the canvas. |
| `recent.js` | The last ten searches, kept in the browser's `localStorage`. |
| `experience.js` | The Sigma.js graph view: when the layout runs and rests, live updates, hover and pin selection, dragging, and touch gestures. |
| `layout.js` | Runs the layout: picks which nodes may move, and draws the positions the worker sends back. |
| `layout-worker.js`, `solver.js` | The ForceAtlas2 solver and the Web Worker that iterates it until the graph settles. |
| `graph-style.js` | Colors by community or by crawl level, node size by degree, and Wikipedia links. |

The landing preview is the only place the browser talks to Wikipedia, and it is best effort. The relief links are captured by [`scripts/capture_relief_links.py`](../scripts/capture_relief_links.py). Creating a graph never waits for it, and the backend decides whether the article exists.

While a run is in progress, the page fetches `/preview` after each progress event and updates the graph in place. The page keeps the camera and the existing node positions, and starts each new article beside its neighbours.

One solver drives every motion. Opening a graph or adding articles to it moves all nodes. Dragging a node moves only its neighbours: the rest of the layout stays put and still pushes and pulls them. A run ends when the nodes stop moving, with a time limit as a fallback, so a graph at rest uses no CPU. The view does not rescale during a drag.

`npm --prefix frontend run build` writes the bundle to `src/wikigraph/static/`, and that output is committed. FastAPI serves it locally, and Cloudflare serves it in production.

## Logs

[`observability.py`](../src/wikigraph/observability.py) writes one JSON line per event to standard error, through the `wikigraph.observability` logger. The lines carry no titles, request bodies, or credentials. Events include `wikimedia_attempt`, `upstream_cache_lookup`, `persistence_write`, and `crawl_run_complete`. The last one carries duration, node and edge counts, and process CPU and memory use.
