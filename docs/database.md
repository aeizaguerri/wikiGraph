# Database

Production state lives in a Supabase PostgreSQL database. The app reaches it only through PostgREST, with the service-role key. The schema comes from the migrations in [`supabase/migrations/`](../supabase/migrations/), applied in file-name order.

This page describes the schema after all 15 migrations. To check it against the migrations, run [`scripts/dump_schema.sh`](../scripts/dump_schema.sh). It applies every migration to a throwaway PostgreSQL 16 container in Podman and prints the resulting schema.

## Diagram

The schema has no foreign keys. The dotted lines are links that the code and the functions keep by ID. A governor `owner` is a run ID when the request belongs to a run, and a fixed name such as `launch-validation` when it does not.

```mermaid
erDiagram
	crawl_runs {
		text run_id PK "UUID"
		text seed
		text language "es or en"
		smallint depth "1 to 3"
		int node_cap "1 to 5000"
		text status
		jsonb progress
		jsonb checkpoint "null when completed"
		jsonb graph "set only when completed"
		boolean truncated "generated from graph"
		text error
		jsonb retry_state
		uuid owner_token
		bigint owner_version
		timestamptz lease_until
		int attempt_quota
		int attempts_used
		uuid_array admitted_request_ids
		timestamptz created_at
		timestamptz updated_at
		timestamptz completed_at
		timestamptz expires_at
		timestamptz expired_at
	}
	crawl_run_metrics {
		date metric_day PK
		text language PK
		text outcome PK "expired"
		int run_count
	}
	crawl_run_ownership_repairs {
		bigint repair_id PK
		text run_id
		timestamptz expected_updated_at
		uuid previous_owner_token
		bigint previous_owner_version
		timestamptz repaired_at
		text operator_note
	}
	wikimedia_governor_state {
		boolean singleton PK "one row"
		text last_owner
		timestamptz_array attempts "start times, last 60 s"
		timestamptz cooldown_until
	}
	wikimedia_governor_queue {
		uuid request_id PK
		text owner
		timestamptz enqueued_at
	}
	wikimedia_governor_leases {
		uuid request_id PK
		text owner
		timestamptz lease_until
	}
	crawl_launch_admission {
		timestamptz bucket_start PK "minute"
		text ip_hash PK "HMAC-SHA256"
		int launch_count
		date quota_day
		int quota_count
	}
	crawl_launch_admission_total {
		boolean singleton PK "one row"
		timestamptz bucket_start
		int launch_count
	}
	upstream_response_cache {
		text cache_key PK "SHA-256 of identity"
		text kind "article-links or redirects"
		text edition
		text normalized_request
		text continuation
		text schema_version
		jsonb response
		timestamptz fetched_at
		timestamptz expires_at
		timestamptz last_accessed_at
	}

	crawl_runs ||..o{ wikimedia_governor_queue : "owner = run_id"
	crawl_runs ||..o{ wikimedia_governor_leases : "owner = run_id"
	crawl_runs ||..o{ crawl_run_ownership_repairs : "run_id"
	crawl_runs }o..|| crawl_run_metrics : "counted on expiry"
	wikimedia_governor_state ||..o{ wikimedia_governor_queue : "serves"
	crawl_launch_admission_total ||..o{ crawl_launch_admission : "same minute"
```

The tables fall into four groups:

| Group | Tables |
|---|---|
| Runs | `crawl_runs`, `crawl_run_metrics`, `crawl_run_ownership_repairs` |
| Wikimedia rate budget | `wikimedia_governor_state`, `wikimedia_governor_queue`, `wikimedia_governor_leases` |
| Launch limits | `crawl_launch_admission`, `crawl_launch_admission_total` |
| Response cache | `upstream_response_cache` |

## Runs

`crawl_runs` has one row per run. [Run lifecycle](runs.md) explains how the row changes over time.

| Column | Contents |
|---|---|
| `run_id` | UUID that the app generates. It appears in the page URL. |
| `seed`, `language`, `depth`, `node_cap` | The launch request. `seed` is the resolved article title. |
| `status` | One of `running`, `overload_waiting`, `recoverable`, `completed`, `failed`, `expired`. |
| `progress` | `{crawled, discovered, depth, recent}`. `recent` is the last 10 crawled titles. |
| `checkpoint` | The crawl state after the last finished batch. It is what a retry resumes from. |
| `graph` | The final nodes, edges, counters, community IDs, community count, and modularity. |
| `truncated` | A stored generated column, copied from `graph.truncated`. It lets the status endpoint read the flag without loading the whole graph. |
| `error`, `retry_state` | The public error message, and the retry delay that Wikimedia asked for. |
| `owner_token`, `owner_version`, `lease_until` | Which process owns the run. See [Ownership](runs.md#ownership). |
| `attempt_quota`, `attempts_used` | Wikimedia requests the run may make, and has made. Set when the run is created. |
| `admitted_request_ids` | Requests already charged to the run, so a retried call cannot be charged twice. Cleared on expiry. |
| `expires_at`, `expired_at` | When the row's data is due for deletion, and when it was deleted. |

The table enforces these rules with checks:

- A `completed` row has a `graph` and a `completed_at`. Any other row has neither.
- A `running` row has an owner token, a lease, and a version above 0.
- `attempts_used` never exceeds `attempt_quota`.

Four triggers run before each update:

| Trigger | Effect |
|---|---|
| `crawl_runs_touch_updated_at` | Sets `updated_at` to now. |
| `crawl_runs_set_expiry` | On completion, sets `expires_at` to 7 days after `completed_at`. Otherwise keeps the existing value, or sets it to 24 hours from now when it is empty. |
| `crawl_runs_immutable_completion` | Rejects any change to the status or graph of a completed run. Only `expire_crawl_runs` may change it. |
| `crawl_runs_clear_expired_admission_ids` | Empties `admitted_request_ids` when a run becomes `expired`. |

`crawl_run_metrics` counts expired runs per day and edition. `expire_crawl_runs` writes it. Nothing reads it yet.

`crawl_run_ownership_repairs` records each use of `repair_legacy_crawl_run`. That function is for rows from before migration `20260925000007`, which have status `running` and no owner. Such a row makes the API fail until an operator repairs it.

### Run functions

The app calls these through PostgREST at `rpc/<name>`. A function that changes a run locks its row first.

| Function | Called by | Effect |
|---|---|---|
| `create_owned_crawl_run` | `POST /api/runs` | Inserts a `running` row with an owner token, a 90-second lease, and an attempt quota. |
| `claim_crawl_run` | `POST /api/runs/{runId}/retry` | Takes ownership of a `recoverable` or `overload_waiting` run, or of a `running` run whose lease lapsed. Fails if `owner_version` changed since the caller read it. |
| `heartbeat_crawl_run` | Every 30 seconds while a crawl runs | Extends the lease by 90 seconds, if the caller still owns the run. |
| `fenced_update_crawl_run` | Every run write | Applies one operation (`progress`, `checkpoint`, `completed`, `failed`, `recoverable`, or `overload_waiting`) if the caller still owns the run. Returns `false` otherwise. A terminal operation releases ownership. |
| `read_crawl_run_snapshot` | Run read endpoints | Returns the row for one view (`state`, `preview`, or `graph`) and leaves out the large JSON columns that view does not need. Reports rows past `expires_at` as `expired`, and recovers a lapsed lease. |
| `reconcile_expired_crawl_runs` | Loading a running run, at most every 5 seconds | Moves every `running` row with a lapsed lease to `recoverable`. |
| `cancel_crawl_run` | `POST /api/operator/runs/{runId}/cancel` | Moves a `running` run to `recoverable` and removes its queued Wikimedia requests. |
| `expire_crawl_runs` | Startup, then every 15 minutes | Sets due rows to `expired`, clears their data, and counts them in `crawl_run_metrics`. |
| `repair_legacy_crawl_run` | An operator, by hand | Moves an ownerless `running` row to `recoverable` and logs it. |

## Wikimedia rate budget

Three tables let every app process share one Wikimedia budget: 3 requests in flight and 200 request starts per minute.

- `wikimedia_governor_state` is a single row. It holds the start times of the last minute's requests, the cooldown set by the last overload, and the owner served last.
- `wikimedia_governor_queue` holds requests waiting for a slot.
- `wikimedia_governor_leases` holds requests in flight. A lease lasts 60 seconds, so a crashed process frees its slots within a minute.

Before each Wikimedia request, the app calls `acquire_wikimedia_attempt(request_id, owner)`. The function:

1. Checks that the run is `running`, not expired, and owned. Otherwise it denies the request with a code, and the app stops the crawl.
2. Adds the request to the queue.
3. Locks the state row, then the run row. Every caller takes the locks in this order, so two callers cannot deadlock.
4. Rejects a request ID that the run was already charged for.
5. Drops lapsed leases. If 3 leases remain, it asks the caller to try again in 50 milliseconds.
6. If a cooldown is active, or 200 requests started in the last 60 seconds, it asks the caller to wait until that ends.
7. Picks the oldest queued request whose owner is not the one served last. If that is not the caller's request, it asks the caller to try again in 50 milliseconds. This makes runs take turns.
8. Denies the request with `run_quota_exhausted` if the run used its quota.
9. Otherwise it charges the run, records the start time, and inserts a lease.

The caller sleeps for the time returned and calls again with the same request ID. After the request, it calls `release_wikimedia_attempt` to drop the lease. On an overload, it calls `set_wikimedia_cooldown`, which pushes `cooldown_until` later and never earlier.

## Launch limits

`admit_crawl_launch` decides whether `POST /api/runs` may start a run. The limits come from the app's settings, and the function receives them on every call.

- `crawl_launch_admission_total` is a single row that counts launches in the current minute for the whole deployment.
- `crawl_launch_admission` has one row per IP hash per minute. It counts launches in that minute and launches that day.

The function denies a launch with `launch_rate_limited` when either per-minute count is full. It denies with `launch_quota_exceeded` when the IP hash reached its daily total, and with `storage_quota_exceeded` when the table already tracks the maximum number of IP hashes for the day. Each call deletes rows older than 2 days.

## Response cache

`upstream_response_cache` stores MediaWiki responses. [Architecture](architecture.md#response-cache) explains what the app caches and when.

- `cache_key` is a SHA-256 digest of the identity columns: `kind`, `edition`, `normalized_request`, `continuation`, and `schema_version`.
- A unique index on an MD5 of the same columns rejects two rows with different keys and the same identity. The index hashes the columns because a long title list exceeds the PostgreSQL index row limit. Migration `20260924000006` made that change.
- The trigger `upstream_response_cache_identity_guard` rejects an update that changes the identity of an existing key.
- `expires_at` can be at most 7 days after `fetched_at`.
- After each insert or update, the trigger `upstream_response_cache_prune` deletes expired rows and keeps the 10,000 rows with the latest `last_accessed_at`.
- The app sets `last_accessed_at` when it writes a row, and a read does not update it. The table therefore drops the oldest writes first, even when an old row is still read often. A read that also wrote would run the prune trigger on every cache hit.

## Access control

Row-level security is on for every table that the app uses. Each table has three policies. The `service_role` role may do anything, and the `anon` and `authenticated` roles may do nothing. Supabase gives browsers the `anon` and `authenticated` roles, so a browser holding the public Supabase key cannot read or write anything.

After all migrations, the service role can execute every function except `repair_legacy_crawl_run`. That function and `crawl_run_ownership_repairs` are for the database owner only, through the Supabase SQL editor. Neither `anon` nor `authenticated` can execute any function. These permissions were read from a PostgreSQL 16 database after all migrations ran.

The service-role key bypasses all of this. Keep it on the server, and never put it in the frontend or the Cloudflare configuration.

## Adding a migration

- Name the file `YYYYMMDDHHMMSS_description.sql`, so it sorts after the existing ones.
- Enable row-level security on each new table, and add the three policies the other tables use.
- Revoke `EXECUTE` on each new function from `public`, `anon`, and `authenticated`, and grant it to `service_role`.
- If the app needs the new table or function at startup, add it to `SupabaseCrawlRunStore.validate_runtime_schema`, so a deploy against an unmigrated database fails at startup.
- Run `scripts/dump_schema.sh` to check that the migrations still apply in order. Then run the Postgres tests:

```sh
.venv/bin/python scripts/test_postgres.py -- \
	.venv/bin/python -m pytest -q tests/integration/persistence/postgres
```

CI and the deploy workflow never run migrations. An operator applies them to Supabase before deploying code that needs them.
