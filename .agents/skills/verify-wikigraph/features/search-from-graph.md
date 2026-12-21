# Search from the graph view

The graph view keeps a compact field at the top of its details column. Focusing it opens the search in place of the details: Depth, Create graph and Recent searches. Escape, or leaving an empty field, brings the details back. Creating a graph, or opening a recent search that has one, swaps the new graph in without a page load, and Back returns to the previous graph.

## Sub-features

- `search-open` focusing `New graph from an article` sets `#app[data-search="open"]`, hides `#details` and shows `#launch-depth` and `#launch-submit`.
- `search-escape` Escape sets `data-search="collapsed"` and shows `#details` again.
- `search-swap` Create graph pushes `?run=<new id>` and shows the new graph in place: a window marker set before the create survives.
- `search-back` Back returns to the first graph, still in place.

## How to get to it (user POV)

- Open any graph (`/?run=<id>`), then click the field at the top left.

## Driving it with wgv

Preconditions:

- The baseline holds, plus a completed run. The journey creates a second, depth-1 graph from `--seed`, so it spends one launch.

Run `$W journey search --run $RUN [--seed "Apache Spark"]`. Proof: `01-search-open.png` and `02-swapped.png`.

## Gotchas

- The column only closes on an outside click when the field is empty. With text in it, the search stays open.
- Back to a URL without `?run=` reloads the landing; that is expected.
