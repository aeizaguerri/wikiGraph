# Color lens

The run view lets the user color nodes by `Community` (default) or by crawl `Level`. The legend below the graph is rebuilt for the active lens. The choice is written to the URL (`?color=`), so it survives reloads and shared links.

## Sub-features

- `lens-default` uses the community lens and a community legend when no `?color=` is set.
- `lens-level` colors by level after a click on `Level`, with one legend entry per level present.
- `lens-url` writes `?color=level` to the URL, and the lens survives a reload.

## How to get to it (user POV)

- In a completed run view, choose the `Community` or `Level` button in the `Color encoding` nav under the graph.
- Open a link that carries `?color=level`.

## Driving it with wgv

Preconditions:

- The baseline holds, plus a completed run.

- **Default.** Run `$W journey lens --run $RUN`. `getLens()` is `community` and `#legend-title` mentions community.
- **Switch.** The journey clicks the `Level` button. `getLens()` becomes `level`, the URL contains `color=level`, and the number of `#legend-entries li` equals the number of distinct node levels.
- **Persist.** The journey reloads the page. The lens is still `level`.
- **Proof.** `01-community.png` and `02-level.png` with their ARIA snapshots.

## Gotchas

- At depth 1 there are only two levels (0 and 1), so the level legend has two entries. Use depth 2 to see a third, and expect a slower crawl.
- The community legend folds ids beyond 12 hues into one gray entry, so its entry count can be lower than `communityCount`.
