# Run lifecycle

A run is one crawl, from launch to expiry. This page describes runs in production, where they live in the `crawl_runs` table. Local runs follow the same states in memory, but they never expire and are lost on restart.

Code: [`src/wikigraph/runs.py`](../src/wikigraph/runs.py). Database functions: [Database](database.md#run-functions).

## States

```mermaid
stateDiagram-v2
	[*] --> running: POST /api/runs
	running --> completed: crawl finished
	running --> failed: unexpected error
	running --> overload_waiting: 10 overloaded attempts
	running --> recoverable: stopped, lease lapsed, or cancelled
	overload_waiting --> running: POST /retry
	recoverable --> running: POST /retry
	completed --> expired: 7 days after completion
	running --> expired: 24 hours after creation
	failed --> expired
	overload_waiting --> expired
	recoverable --> expired
	expired --> [*]
```

| State | Meaning | What the API returns |
|---|---|---|
| `running` | A process owns the run and is crawling. | Progress from `/events`. A partial graph from `/preview`. |
| `overload_waiting` | Wikimedia kept answering 429, 503, or `maxlag`. | `409` from `/graph`. `/retry` resumes from the last checkpoint. |
| `recoverable` | The crawl stopped before it finished. | `409` from `/graph`. `/retry` resumes from the last checkpoint. |
| `completed` | The graph is saved and can no longer change. | The graph from `/graph`. |
| `failed` | An error that a retry would not fix. The run used up its attempt quota, or Wikipedia returned an error. | `409` from `/graph`. No retry. |
| `expired` | The detailed data was deleted. Only the row remains. | `410` from every run endpoint. |

Error messages shown to users are fixed strings from `public_run_error`. Internal exception text never reaches the API.

A run that uses up its attempt quota ends in `failed`. Nothing in the call path catches `RunAttemptQuotaExceeded`, so it reaches the generic error handler in `CrawlRun.start`. This comes from reading the code. No test covers it end to end.

## Ownership

Only one process may write to a running run. Each run row has three columns that control this:

- `owner_token` is a random UUID that the owning process holds.
- `owner_version` goes up by one each time ownership changes.
- `lease_until` is when the ownership lapses if nobody renews it.

The process that creates or claims a run gets a 90-second lease. While the crawl task runs, a heartbeat calls `heartbeat_crawl_run` every 30 seconds to extend it. If a heartbeat fails, the process cancels its own crawl. It does not write a final state, because another process may already own the run.

Every write goes through `fenced_update_crawl_run`. That function locks the row and checks the token, the version, the lease, the state, and the expiry. If any check fails, it writes nothing and returns `false`. A process that lost its lease therefore cannot overwrite the work of the next owner. A terminal write (`completed`, `failed`, `recoverable`, or `overload_waiting`) clears the token and the lease, and bumps the version.

Nothing sweeps lapsed leases on a timer. Reads recover them instead:

- `read_crawl_run_snapshot`, which serves `GET /api/runs/{runId}`, `/preview`, and `/graph`, moves the run it reads to `recoverable` when its lease has lapsed.
- Other paths that load a `running` run call `reconcile_expired_crawl_runs`, at most once every 5 seconds per process. That function recovers every run with a lapsed lease.

A run whose process crashed therefore shows up as retryable on the next read after its lease lapses.

## Checkpoints and retry

After each batch of 50 articles, the crawler writes a checkpoint and the progress counters in one fenced update. A checkpoint is a JSON object with:

- `level`, the depth being crawled.
- `frontier` and `batch_start`, the articles of this level and how far through them the crawl got.
- `next_frontier`, the new articles found so far for the next level.
- `nodes`, `edges`, `truncated`, `crawled`, and `recent`.

`POST /api/runs/{runId}/retry` accepts a run in `recoverable` or `overload_waiting`. It calls `claim_crawl_run` with the version it read. If the version changed in between, the claim fails with `409`. If the claim succeeds, a new crawl task starts from the checkpoint and skips the batches already done.

The checkpoint is also what `/preview` returns before a run completes. After completion, `/preview` returns the final graph. Preview nodes all carry community `0`, because communities are computed only at the end.

A retry keeps the attempt quota and the attempts already used. Raising `WIKIGRAPH_RUN_ATTEMPT_QUOTA` changes new runs only.

## Cancellation

`POST /api/operator/runs/{runId}/cancel` stops a running run. It exists only when `WIKIGRAPH_OPERATOR_CANCEL_TOKEN` is set to an ASCII value of at least 32 characters that differs from the other secrets. The request needs `Authorization: Bearer <token>`.

```sh
curl --fail-with-body -X POST \
	"https://wikigraph-fra.onrender.com/api/operator/runs/${RUN_ID}/cancel" \
	-H "Authorization: Bearer ${WIKIGRAPH_OPERATOR_CANCEL_TOKEN}"
```

`cancel_crawl_run` moves the run to `recoverable` and bumps its version. The owning process then fails its next fenced write or heartbeat and stops. The function also removes the run's queued Wikimedia requests. A request that already got a slot finishes and still counts against the quota.

## Expiry

A trigger sets `expires_at` on every write:

- A completed run expires 7 days after `completed_at`.
- Any other run expires 24 hours after it was created.

At startup and every 15 minutes, the app calls `expire_crawl_runs`. Set `WIKIGRAPH_RETENTION_INTERVAL_SECONDS` to change the interval. The function sets each due run to `expired` and clears its graph, checkpoint, progress, and error. It keeps the row, so the API can tell an expired run (`410`) from an unknown one (`404`). It also adds one to the daily count in `crawl_run_metrics`.

Between sweeps, `read_crawl_run_snapshot` reports a row past its `expires_at` as `expired` and returns none of its data. A run past its expiry therefore never comes back from the API, even before the sweep clears it.
