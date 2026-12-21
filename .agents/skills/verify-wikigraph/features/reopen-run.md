# Reopen a run

Every run has its own link (`/?run=<id>`, plus `&color=` once a lens has been chosen). Opening that link in a fresh tab restores the completed graph, the lens and the run's counters without launching anything. A link to an unknown run shows a notice instead of a graph.

## Sub-features

- `reopen-completed` draws the same graph as the API for a completed run.
- `reopen-lens` restores the `?color=level` lens and the matching button state.
- `reopen-link` makes the footer `Open run link` point at the current URL.
- `reopen-unknown` shows `No crawl run with that identifier.` for a run id that doesn't exist.

## How to get to it (user POV)

- Paste a saved run URL into the address bar.
- Choose `Open run link` in a run's footer and open it in a new tab.

## Driving it with wgv

Preconditions:

- The baseline holds. You have a completed run id from `$W journey launch` (`run-id.txt`), or let the journey create one through the API.

- **Reopen with lens.** Run `$W journey reopen --run $RUN`. It opens `/?run=$RUN&color=level`. `#graph-status-label` reads `Ready`, the canvas node count equals `/graph` nodes, `getLens()` is `level`, `#lens-level` is `aria-pressed=true` and the status is `Ready`.
- **Unknown run.** The same journey then opens `/?run=00000000-0000-4000-8000-000000000000`. `#notice` reads `No crawl run with that identifier.`
- **Footer link.** This step is manual. After the reopen, read `#run-url`'s `href` and check that it equals `page.url`.
- **Proof.** `01-reopened.png`/`.aria.txt` and `02-unknown-run.png` in the evidence dir.

## Gotchas

- Runs live in the instance's memory. A run id from another instance, or from before a `stop`/relaunch, is "unknown", not expired. The `expired` (HTTP 410) path can't be reached locally without waiting 7 days or using the Postgres harness.
- The run id is not a UUID (for example `dKIVP3DY53N9Z9Y90SLRx-KrF7E5Xo2O`). Any id the server never issued counts as unknown.
