# Expand the graph

On a completed run, `Expand graph` makes the graph fill the screen. Focus moves to `Close`, Tab cycles inside the expanded view, and Escape or `Close` returns to the normal layout with focus back on `Expand graph`.

## Sub-features

- `expand-open` expands the graph from `Expand graph`. The region is relabelled `Expanded interactive graph` and focus moves to `Close`.
- `expand-escape` collapses on Escape and returns focus to `Expand graph`.
- `expand-close` collapses on the `Close expanded graph` button.
- `expand-trap` keeps Tab cycling among the lens buttons, the card link (when shown) and Close. Not asserted by the journey.

## How to get to it (user POV)

- On a completed run, choose `Expand graph` at the top-right of the canvas.

## Driving it with wgv

Preconditions:

- The baseline holds, plus a completed run. The button is hidden until the run completes.

- **Expand.** Run `$W journey expand --run $RUN`. `#stage` gains `graph-expanded`, a region named `Expanded interactive graph` exists and the focused element is `#graph-collapse`.
- **Escape.** The journey presses Escape. `graph-expanded` is removed and the focused element is `#graph-expand`.
- **Close button.** The journey expands again and clicks `Close expanded graph`. The view collapses.
- **Proof.** `01-expanded.png` and `02-collapsed.png`.

## Gotchas

- The expand button exists only on a completed graph. A preview of a running run does not show it.
- Resizing should trigger a repaint even when the layout is static. If expanded screenshots show a blank or stretched canvas, record that as a finding. Don't retry until it looks right.
