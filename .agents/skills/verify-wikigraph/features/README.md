# wikiGraph verification map

This directory is the maintained source for verifying wikiGraph's user-facing behavior. Read this index before driving the app, then use the matching feature file as the recipe. The harness is `scripts/wgv` (see `../SKILL.md`).

## Baseline preconditions

- `W=.agents/skills/verify-wikigraph/scripts/wgv`, run from the repo root.
- `$W launch` printed `READY <url>` and `$W doctor` reports no `FAIL`.
- The instance runs the in-memory store, so it starts with no runs. Every run is created by a journey or by `POST /api/runs`.
- Wikipedia (`es` and `en`) is reachable from this machine.
- Never drive an instance that this verification session did not launch.

## Driving conventions

- Prefer the scripted journey (`$W journey <id>`). For an ad-hoc check, add a `j_*` function to `scripts/wgv.py` rather than driving outside the evidence capture.
- Use accessible names and ids from `frontend/index.html` (listed in `../SKILL.md`), not coordinates. The canvas is the one exception: node positions come from `window.__wikigraph` (`NODE_POS_JS` in `wgv.py`).
- Reuse one completed run (`--run <id>`) across graph-view journeys. The app admits only 5 launches per IP per minute.
- Act at human pace on the canvas: wait at least 700 ms between clicks.

## Proof and skip reporting

- Each journey leaves `odd/verify-wikigraph/evidence/<stamp>-<journey>/` with per-step screenshots, ARIA snapshots, `journey.json` and `console.txt`.
- UI proof is cross-checked against the API (`GET /api/runs/{id}`, `/graph`).
- An uncaught page error fails the journey.
- Report a blocked journey (Wikipedia down, HTTP 429, missing Chromium) as blocked, with the command and the unmet precondition. Do not report it as passed, and do not switch to a fake upstream.
- Do not report a feature as verified through one entry point when its file lists others that were not driven.

## Feature entry contract

Each feature file has an H1, one user-visible paragraph, then exactly four H2s: `Sub-features`, `How to get to it (user POV)`, `Driving it with wgv`, `Gotchas`.

## Features

- [Launch a crawl](./launch-crawl.md): the landing form (title, URL, depth, edition), live progress, the completed graph, validation errors and the API entry point. Journeys: `launch`, `launch-errors`.
- [Reopen a run](./reopen-run.md): a shareable `?run=` link restores the graph and lens, and an unknown id shows a notice. Journey: `reopen`.
- [Select an article](./graph-selection.md): hover spotlight, click to pin, the selected article block, the Wikipedia link and backdrop deselect. Journey: `select`.
- [Color lens](./color-lens.md): Community or Level coloring, the legend and URL persistence. Journey: `lens`.
- [Search from the graph view](./search-from-graph.md): the compact field opens search in place of the details, and a new graph swaps in without a page load. Journey: `search`.
