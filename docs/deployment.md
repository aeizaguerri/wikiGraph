# Deployment

A release ships one commit of `main` to Render and Cloudflare. CI builds and tests it, and a manual workflow deploys that exact build. Database migrations are a separate step that an operator runs.

```mermaid
flowchart LR
	push[Push to main] --> ci[CI workflow<br/>tests and build]
	ci --> artifact[(frontend-SHA<br/>artifact, 30 days)]
	op([Operator]) -->|Run workflow| deploy[Manual production<br/>deployment]
	artifact --> deploy
	deploy --> render[Render deploy<br/>of SHA]
	render --> ready{/readyz<br/>200?}
	ready -->|yes| cf[Cloudflare<br/>wrangler deploy]
	ready -->|no| stop[Stop]
	op -.->|before, by hand| mig[(Supabase<br/>migrations)]
```

## CI

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on every pull request and every push to `main`. It uses Python 3.12, uv 0.9.25, and Node.js 22.

1. Installs Python dependencies from `uv.lock` with `uv sync --frozen --all-groups`.
2. Runs the frontend unit tests, then builds the frontend.
3. Runs the Python unit, integration, and browser tests.
4. Runs `mypy` and the Cloudflare Worker tests.
5. If every step passed, uploads `src/wikigraph/static/` as the artifact `frontend-<SHA>`. The artifact is kept for 30 days.

CI has no secrets, so the tests that need a real PostgreSQL database do not run there. Run them locally before you merge a migration. See [Database](database.md#adding-a-migration).

CI records a Playwright trace, a screenshot, and a diagnostics file for one browser test, the graph click test in `tests/e2e/test_waiting_experience.py`. It uploads them as `graph-click-<SHA>-<run ID>-<attempt>` whether the test passes or fails, and keeps them for 7 days. To capture the same files locally, set `WIKIGRAPH_GRAPH_CLICK_DIAGNOSTICS=1`. They go to `test-results/graph-click/`.

## Deploy

[`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml) runs only when someone starts it. Only one deploy runs at a time.

To deploy:

1. Apply any new migrations to Supabase. See [Migrations](#migrations).
2. Open **Actions > Manual production deployment > Run workflow** on `main`.
3. Leave `ci_run_id` empty to deploy the newest green CI run on `main`. To deploy an older one, enter its run ID, from the URL of that CI run.
4. Read the job summary. It names the CI run and the commit that the workflow picked.

The workflow has two jobs. Both use [`scripts/ci_cd.py`](../scripts/ci_cd.py).

**Preflight** picks the release. Without `ci_run_id`, it lists up to 1,000 completed CI runs from pushes to `main`, newest first, and takes the first one that passes every check:

- The run belongs to this repository and to `ci.yml`, and it succeeded.
- Its commit is still an ancestor of `main`.
- Its `frontend-<SHA>` artifact exists and has not expired.

Preflight uses only the built-in `GITHUB_TOKEN`, with read access.

**Deploy** runs in the `production` environment, which holds the provider credentials. It checks the release again, checks out the chosen commit, and downloads its artifact. The frontend is not rebuilt. Then:

1. It checks that the Render service builds this repository from `main`, with automatic deploys off.
2. It asks Render to deploy that exact commit, keeping the build cache. If Render's answer is unclear, the workflow stops and does not try again, so you never get two deploys.
3. It polls Render every 10 seconds, for at most 10 minutes, until the deploy is `live`.
4. It checks that `https://wikigraph-fra.onrender.com/readyz` returns 200. That endpoint checks the database connection, and starts no crawl.
5. It deploys the artifact and `cloudflare/worker.js` with `wrangler@4.148.0`.

### Settings in the `production` environment

| Name | Kind | Contents |
|---|---|---|
| `RENDER_API_KEY` | Secret | Render API key. |
| `RENDER_SERVICE_ID` | Variable | ID of the `wikigraph-fra` service. |
| `CLOUDFLARE_API_TOKEN` | Secret | Token that can deploy this Worker and upload its assets, and nothing else. |
| `CLOUDFLARE_ACCOUNT_ID` | Variable | The Cloudflare account to deploy to. |

### Settings in Render

The service runs in Render's `frankfurt` region, next to the Supabase project in `eu-west-1`. A crawl makes several Supabase calls for every Wikimedia page, one after another, so the distance between the two sets the crawl time. From `oregon`, a depth-2 crawl took about 60 s. From `frankfurt` it takes about 30 s. Render cannot change the region of an existing service, so moving it means creating a new service.

[`render.yaml`](../render.yaml) lists every setting. Enter the ones marked `sync: false` in the Render dashboard. They never go in the repository.

| Name | Required | Contents |
|---|---|---|
| `WIKIGRAPH_ENV` | Yes | `production`. Set by `render.yaml`. |
| `SUPABASE_URL` | Yes | The Supabase project URL. |
| `SUPABASE_SERVICE_ROLE_KEY` | Yes | The service-role key. It bypasses row-level security, so it stays on the server. |
| `WIKIGRAPH_USER_AGENT` | Yes | A User-Agent with contact details, as the Wikimedia policy requires. |
| `WIKIGRAPH_IP_HASH_SECRET` | Yes | A random secret used to hash client IPs. |
| `WIKIGRAPH_OPERATOR_CANCEL_TOKEN` | No | Enables the cancel endpoint. See [Cancellation](runs.md#cancellation). |
| `WIKIGRAPH_LAUNCHES_PER_IP` | No | Launches per IP per minute. Default 5. |
| `WIKIGRAPH_LAUNCHES_PER_MINUTE` | No | Launches per minute for the deployment. Default 30. |
| `WIKIGRAPH_LAUNCH_QUOTA` | No | Launches per IP per day. Default 50. |
| `WIKIGRAPH_LAUNCH_IP_KEYS` | No | IP hashes tracked per day. Default 10,000. |
| `WIKIGRAPH_RUN_ATTEMPT_QUOTA` | No | Wikimedia requests per new run. Default 120. |
| `WIKIGRAPH_RETENTION_INTERVAL_SECONDS` | No | Seconds between expiry sweeps. Default 900. |

Every number setting must be positive, or the app does not start.

## Migrations

Neither workflow touches the database. Before you deploy code that needs a new migration:

1. Run the Postgres tests locally. See [Database](database.md#adding-a-migration).
2. Apply each new file in `supabase/migrations/` to the Supabase project, in name order.
3. Deploy.

If you deploy first, the new version does not start. At startup it checks that the tables and functions it needs exist. The Render deploy then never reaches `live`, and the workflow stops before the Cloudflare step. Render keeps serving the previous deploy when a new one fails its health check.

Some migrations lock tables. For example, `20260924000006` takes an `ACCESS EXCLUSIVE` lock on `upstream_response_cache` while it rebuilds an index. Read a migration before you apply it to a busy database.

## Rolling back

The deploy is not atomic. If the Cloudflare step fails, Render already runs the new backend. Nothing rolls back by itself.

- **Render.** Open the service in the Render dashboard and roll back to an earlier deploy.
- **Cloudflare.** List the Worker versions, then roll back to one:

```sh
npx wrangler deployments list --config wrangler.jsonc
npx wrangler rollback --config wrangler.jsonc
```

- **Supabase.** Migrations have no down scripts. Make a new migration that undoes the change. Before you roll the app back, check that the older version works with the newer schema.

Runs in progress survive a Render restart. Their leases lapse, they become `recoverable`, and users can retry them. See [Run lifecycle](runs.md#ownership).
