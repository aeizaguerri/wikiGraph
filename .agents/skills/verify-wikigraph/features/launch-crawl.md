# Launch a crawl

A user enters a Wikipedia article title or URL, sees a live preview of the article and its links (fetched from Wikipedia by the browser), may pick depth (1–3, default 3) under the preview, and chooses `Create graph`. The edition is automatic: a pasted link carries it, a picked suggestion carries it, anything else uses the browser language. The same page switches to the graph view: a details column with the title, one status line (`Building · N crawled · M found`) and the graph's facts, and the graph drawing itself beside it. When the crawl completes, the status reads `Ready` and communities appear. Invalid seeds are rejected inline and the form stays usable.

## Sub-features

- `launch-title` launches from an article title.
- `launch-url` launches from a pasted `https://<es|en>.wikipedia.org/wiki/...` URL.
- `launch-options` posts the depth control's value and the automatic edition.
- `launch-progress` shows the graph view in place with `?run=<id>` in the URL and live counts in the details column.
- `launch-complete` draws the completed graph, and the UI counters match the API.
- `launch-reject` shows an inline alert for a missing article or a non-article namespace, and the form is released. A link that is not an es/en article is blocked in the browser.
- `launch-api` creates a run with `POST /api/runs`, including a custom `nodeCap`, and the graph is truncated when the cap is hit.

## How to get to it (user POV)

- Open `/`, fill `Wikipedia article`, optionally pick a suggestion and a `Depth`, then choose `Create graph` or press Enter in the textbox.
- API: `POST /api/runs` with `{"seed","language","depth","nodeCap"}`, then follow `GET /api/runs/{id}/events` (SSE).

## Driving it with wgv

Preconditions:

- The baseline from `README.md` holds.
- Fewer than 5 launches from this IP in the last minute.

- **Title launch.** Run `$W journey launch --seed "Apache Spark" --language es --depth 1`. The depth control is checked, the POST carries the depth and edition, `POST /api/runs` returns 201, the URL gains `?run=<id>`, `#graph-status-label` reaches `Ready`, `#fact-crawled`/`#fact-found`/`#fact-links` equal the API's `crawled`/`discovered`/edge count, the canvas node count equals `/graph` nodes, there are no dangling edges and exactly one `isSeed` node, and `#graph-title` shows the seed.
- **URL launch, other edition.** Run `$W journey launch --seed "https://en.wikipedia.org/wiki/Graph_theory" --language en`. The checks are the same as for a title launch, and `run-state.json` has `"language": "en"`.
- **Rejections.** Run `$W journey launch-errors`. These are rejected with 4xx and an inline `alert`, the textbox is re-enabled and the URL gets no `run=`:
  - `Zzqxv nonexistent article 8841` (404 `missing_article`)
  - `https://fr.wikipedia.org/wiki/Paris` is blocked inline with no POST
  - `Wikipedia:Portada` (422 `not_an_article`)
- **API with node cap.** Run `curl -s -XPOST $URL/api/runs -H 'content-type: application/json' -d '{"seed":"Apache Spark","language":"es","depth":1,"nodeCap":10}'` and then poll `curl -s $URL/api/runs/<id>` until `completed`. `GET /api/runs/<id>/graph` then has 10 nodes, `"truncated": true` and no edges to absent titles. Reopening it in the UI (`reopen` journey with `--run`) shows `Node cap reached. This Graph is partial.` This entry point has no scripted journey yet. Save the curl output in the evidence dir.
- **Proof.** Keep the `03-completed.png`/`.aria.txt`, `run-state.json` and `graph-summary.json` from the launch evidence dir, plus each rejection screenshot.

## Gotchas

- Create graph never waits for the preview. If Wikipedia is unreachable from the browser the depth control stays hidden and depth 3 is posted.
- The node cap has no UI control. UI launches always use 5000.
- Completion resets the landing form's seed to empty (`launcher.complete()`). This is intended.
- Rejections happen before launch admission, so they don't use up the 5-per-minute launch limit. Accepted launches do.
- With the default User-Agent, depth ≥ 2 can take minutes. Pass `--timeout`.
