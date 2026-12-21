# Select an article

On a completed graph, hovering a node spotlights it and its neighbors and dims the rest. Clicking pins the node and fills the selected article block in the details column: title, level, links (`N in this graph`), community by name and an `Open on Wikipedia` link for the graph's edition. Clicking the empty backdrop clears the selection.

## Sub-features

- `select-hover` spotlights the hovered node.
- `select-pin` pins the clicked node, and the selected article block opens.
- `select-card` shows card facts that match the graph (degree = in+out links) and a link to `https://<lang>.wikipedia.org/wiki/<Title>`.
- `select-clear` hides the card when the backdrop is clicked.
- `select-touch` taps to pin and drags to pan on touch screens. Not scripted: see Gotchas.

## How to get to it (user POV)

- Open a completed run (`/?run=<id>`), then move the mouse over a node and click it.
- On a touch device, tap a node.

## Driving it with wgv

Preconditions:

- The baseline holds, plus a completed run (`--run $RUN` or one created through the API).
- The layout has settled (`getState() === 'static'`). The journey waits for it.

- **Hover.** Run `$W journey select --run $RUN`. The mouse moves over the seed node, at a position computed from `window.__wikigraph` and `sigma.graphToViewport`, and `getSpotlight()` becomes the seed.
- **Pin.** The journey clicks the same point. `#selection` is shown, `#selection-title` is the seed and `getSelected()` is the seed.
- **Selected facts.** `#selection-links` reads `<graph.degree(seed)> in this graph`, `#selection-community-name` is an article in the graph, and the `Open on Wikipedia` href starts with `https://<language>.wikipedia.org/wiki/`.
- **Clear.** After 700 ms, the journey clicks a canvas point with no node and no node. `#selection` is hidden and `getSelected()` is `null`.
- **Proof.** `01-hover.png`, `02-pinned.png` and `03-cleared.png` with their ARIA snapshots.

## Gotchas

- Sigma counts two clicks within ~300 ms as a double-click, wherever they land. A fast "pin, then click the backdrop" zooms the camera and never clears the selection. Keep human pacing.
- While a node is pinned, clicking another node does nothing (`clickNode` returns early). Clear first.
- Touch gestures need a touch-enabled context (`has_touch=True`) and CDP touch events. `tests/e2e/test_frontend_touch_drag.py` shows how. There is no journey yet, so report touch as unverified unless you add one.
