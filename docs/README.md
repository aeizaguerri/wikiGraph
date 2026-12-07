# wikiGraph docs

These pages explain how wikiGraph works inside. Start with the [project README](../README.md) to run it.

| Page | Read it to learn |
|---|---|
| [Architecture](architecture.md) | Which services make up wikiGraph, how a request moves through them, and how a crawl, the rate governor, and the response cache work. |
| [Run lifecycle](runs.md) | The states a run moves through, how one process owns a run, and how checkpoints, retries, cancellation, and expiry work. |
| [Database](database.md) | Every table and function in the Supabase schema, with a diagram. |
| [Deployment](deployment.md) | How CI builds a release, how the deploy workflow ships it, and how to roll back. |

Each page links to the source it describes. When the code and a page disagree, the code is right and the page needs a fix.
