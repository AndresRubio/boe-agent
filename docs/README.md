# Documentation

These pages describe the system as it is today. When a page and the code disagree, one of them has a bug: say so and fix it in the same change.

| To learn about | Read |
|---|---|
| The words used in the code and their Spanish originals | [glossary.md](glossary.md) |
| Layers, import rules and entry points | [architecture.md](architecture.md) |
| What works, what is loaded, limits and open decisions | [status.md](status.md) |
| BDNS and its wrong answers | [sources/bdns.md](sources/bdns.md) |
| BOE section 5A | [sources/boe.md](sources/boe.md) |
| Who is kept, who is filtered and what is masked | [scope-and-privacy.md](scope-and-privacy.md) |
| Fetching, counting and retrying | [ingestion.md](ingestion.md) |
| Tables, history and migrations | [storage.md](storage.md) |
| Recipients, granting bodies and buyers | [dimensions.md](dimensions.md) |
| How each figure is computed and what it leaves out | [coverage-and-metrics.md](coverage-and-metrics.md) |
| How the award-route labels were assigned | [labelling-guide.md](labelling-guide.md) |
| The daily run | [pipeline.md](pipeline.md) |
| The web demo | [web-demo.md](web-demo.md) |
| The chat and its scores | [chat.md](chat.md) |
| The event log | [logging.md](logging.md) |
| Every command, and which ones touch the network or the database | [commands.md](commands.md) |
| Running and writing tests | [testing.md](testing.md) |
| Loading new months | [loading-months.md](loading-months.md) |
| Facts measured on the sources, with their dates | [measurements.md](measurements.md) |

The deployment guides are in [deploy/README.md](../deploy/README.md) and [deploy/aws/README.md](../deploy/aws/README.md).

Until December 2026 the documentation was in Spanish, in `docs/superpowers/` and `PROGRESS.md`. Migrations `0001` to `0048` still cite those files, because an applied migration cannot be edited. They can be read in the git history at commit `45ea4e7`.
