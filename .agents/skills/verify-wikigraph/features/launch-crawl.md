# Launch a crawl

A user enters a Wikipedia article title or URL, picks depth (1–3) and edition (ES/EN), and chooses `Build Graph`. The page switches to a live run view with crawled/discovered counters. When the crawl completes, the badge reads `Ready` and the directed graph is drawn on the canvas. Invalid seeds are rejected inline and the form stays usable.

## Sub-features

- `launch-title` launches from an article title.
- `launch-url` launches from a pasted `https://<es|en>.wikipedia.org/wiki/...` URL.
- `launch-options` applies the depth and edition chips to the created run.
- `launch-progress` shows the live run view with `?run=<id>` in the URL and live counters.
- `launch-complete` draws the completed graph, and the UI counters match the API.
- `launch-reject` shows an inline alert for a missing article, an edition mismatch or a non-article namespace, and the form is released.
- `launch-api` creates a run with `POST /api/runs`, including a custom `nodeCap`, and the graph is truncated when the cap is hit.

## How to get to it (user POV)

- Open `/`, fill `Article or Wikipedia URL`, set the `Depth` and `Edition` chips, then choose `Build Graph` or press Enter in the textbox.
- API: `POST /api/runs` with `{"seed","language","depth","nodeCap"}`, then follow `GET /api/runs/{id}/events` (SSE).

## Driving it with wgv

Preconditions:

- The baseline from `README.md` holds.
- Fewer than 5 launches from this IP in the last minute.

- **Title launch.** Run `$W journey launch --seed "Apache Spark" --language es --depth 1`. The depth and edition chips show `aria-pressed=true`, `POST /api/runs` returns 201, the URL gains `?run=<id>`, the badge reaches `Ready`, `#run-crawled`/`#run-discovered` equal the API's `crawled`/`discovered`, the canvas node count equals `/graph` nodes, there are no dangling edges and exactly one `isSeed` node, and `#run-title` shows the seed.
- **URL launch, other edition.** Run `$W journey launch --seed "https://en.wikipedia.org/wiki/Graph_theory" --language en`. The checks are the same as for a title launch, and `run-state.json` has `"language": "en"`.
- **Rejections.** Run `$W journey launch-errors`. These are rejected with 4xx and an inline `alert`, the textbox is re-enabled and the URL gets no `run=`:
  - `Zzqxv nonexistent article 8841` (404 `missing_article`)
  - an `en` URL with ES selected (422 `edition_mismatch`)
  - `Wikipedia:Portada` (422 `not_an_article`)
- **API with node cap.** Run `curl -s -XPOST $URL/api/runs -H 'content-type: application/json' -d '{"seed":"Apache Spark","language":"es","depth":1,"nodeCap":10}'` and then poll `curl -s $URL/api/runs/<id>` until `completed`. `GET /api/runs/<id>/graph` then has 10 nodes, `"truncated": true` and no edges to absent titles. Reopening it in the UI (`reopen` journey with `--run`) shows `Node cap reached. This Graph is partial.` This entry point has no scripted journey yet. Save the curl output in the evidence dir.
- **Proof.** Keep the `03-completed.png`/`.aria.txt`, `run-state.json` and `graph-summary.json` from the launch evidence dir, plus each rejection screenshot.

## Gotchas

- The submit button reads `Build Graph` only on first load. After any attempt it reads `Launch crawl`. Use `#launch-submit`.
- The node cap has no UI control. UI launches always use 5000.
- Completion resets the landing form's seed to empty (`launcher.complete()`). This is intended.
- Rejections happen before launch admission, so they don't use up the 5-per-minute launch limit. Accepted launches do.
- With the default User-Agent, depth ≥ 2 can take minutes. Pass `--timeout`.
