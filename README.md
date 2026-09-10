# boe-agent — research notes

Groundwork for a production-shaped RAG system over Spanish BOE data. **No code yet.** This folder holds the research findings so a fresh session can start building without re-doing the discovery.

Compiled 10 September 2026.

## Read this first

| Document | What's in it |
|---|---|
| [docs/design-decisions.md](docs/design-decisions.md) | **What's already decided, and what isn't.** Start here. |
| [docs/data-sources.md](docs/data-sources.md) | Endpoints, formats, auth, cadence, licences. Verified live where marked. |
| [docs/gotchas.md](docs/gotchas.md) | The traps. Read before writing the ingestion. |
| [docs/ontologies-and-standards.md](docs/ontologies-and-standards.md) | ePO, DCAT-AP-ES, ELI, DIR3, SHACL |
| [docs/red-flag-indicators.md](docs/red-flag-indicators.md) | OCP R001–R073 — **out of current scope**, retained for later |
| [docs/prior-art.md](docs/prior-art.md) | Civio's methodology, regulator findings, academic grounding |
| [docs/legal-and-ethics.md](docs/legal-and-ethics.md) | Reuse terms, GDPR, how to phrase findings |

## Scope warning

This research originally covered **two different products**, and only one is in scope:

- ✅ **In scope** — an access product over **consolidated legislation** (`legislación consolidada`): ingest, process, retrieve, answer with citations.
- ⛔ **Out of scope for now** — an investigative product over **public procurement and spending** (PLACSP, IGAE, red-flag indicators). The research is kept because it's good and hard to reproduce, but *don't build it yet*.

Procurement material is clearly marked in each file. A fresh session should not treat it as a requirement.

## Confidence markers

| Marker | Meaning |
|---|---|
| `verified-live` | Behaviour confirmed by an actual HTTP request on the stated date |
| `primary` | From first-party documentation or specification |
| `stale-risk` | Source document predates 2026 — re-verify before relying on it |

## Known staleness

- The PLACSP specification used here is **v1.3, dated 2022-04-29**. Feed URLs and dataset inventory must be re-verified against the live portal.
- **DCAT-AP-ES 1.0.0** was listed as *"pending publication"* when retrieved. Check whether a formal Resolution has since been published.
- The **IGAE** index page was last updated 2026-01-29.

## Licence

Content is [CC BY 4.0](LICENSE). See [NOTICE](NOTICE).
