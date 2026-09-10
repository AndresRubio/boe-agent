# Design decisions

State of the design as of 10 September 2026, from a brainstorming session. **Read this before proposing architecture** — most of it is settled, and re-litigating it wastes time.

---

## The claim this project exists to make

> "I can produce a fully complete system" — ingestion, document and text processing for RAG, observability and monitoring, on real messy data.

**Not** "I can build a RAG demo". The differentiator is that it's a complete production-shaped system, which plays to a backend/DataOps/K8s/streaming background rather than throwing it away.

**Audience: interviewers.** There are no real end users, and the project does not need product-market fit or a polished UI.

> ⚠ **The trap this creates.** A project with no imagined user drifts into a feature demo with no evaluation. You cannot build an eval set without knowing what a *good* answer looks like, which requires a concrete person asking a concrete question. So pick a notional user anyway — as an eval design constraint, not as product theatre.

---

## Settled

### 1. Corpus — consolidated legislation only

**`legislación consolidada`** via the BOE Open Data API.

**Not** in scope: daily BOE summaries, BORME, procurement (PLACSP), spending (IGAE).

### 2. Ingestion — watermark sync, no date iteration

Rejected date-by-date crawling explicitly. The daily gazette forces it (one request per publication date, no bulk dump), but **consolidated legislation does not**: the search endpoint paginates with `offset`/`limit` and filters last-update dates with `from`/`to`.

- **Backfill:** page the search endpoint until exhausted
- **Incremental:** request everything updated since the stored watermark
- **Advance the watermark only on a fully successful run** — a partial failure leaves it untouched so the next run re-covers the gap
- **Idempotency from content hashing**, not from trusting the watermark

This is standard CDC-shaped incremental sync, and it's a much better thing to walk an interviewer through than a date loop. It also makes the monitoring story honest: the pipeline correctly does *nothing* most days and provably notices when something changes.

### 3. Run mode — hybrid

- **Live:** a small always-on scheduler running the watermark sync against cheap managed Postgres, so the corpus genuinely grows and real ingest metrics accumulate. Enables a truthful *"it's been running since October"*.
- **Local on demand:** the heavier observability and serving stack comes up with `docker compose`.

Chosen over always-on (cost) and fully-local (synthetic monitoring data).

### 4. Architecture — modular monolith + Postgres

```
fetch ──▶ parse ──▶ chunk ──▶ index ──▶ retrieve/serve
  │         │
  └─────────┴──▶ work_queue (Postgres, SELECT ... FOR UPDATE SKIP LOCKED)
```

One Python service, five hard internal seams, each independently testable.

**Postgres does three jobs:** relational store, vector index (pgvector), durable work queue. Deliberate consolidation — one dependency, one backup story, and transactional consistency between "document ingested" and "work enqueued".

The durable queue is the one concession toward event-driven design: retries, dead-lettering, idempotency and poison-message handling become **real and demonstrable** without standing up a broker that the data volume can't justify.

**Explicitly rejected — and this must be documented in the README:**

- **Kafka / Redpanda** — consolidated legislation produces perhaps tens of updated laws on a busy day. A broker at that volume is indefensible and an interviewer who knows streaming will notice.
- **Kubernetes** — infrastructure theatre at this data volume. High effort, low marginal signal.

Writing down *why the impressive technology was rejected*, with the arithmetic, is a stronger seniority signal than using it — and it inoculates against the over-engineering critique the design otherwise invites.

### 5. Data model

| Table | Purpose |
|---|---|
| `law` | One row per consolidated law — BOE id, ELI URI, title, rango, departamento, `fecha_actualizacion` |
| `law_version` | Version history. Consolidated law changes; without this, citations silently drift |
| `block` | One row per structural unit — article, disposición — with ordinal and heading path |
| `chunk` | Retrieval unit derived from blocks, carrying its embedding |
| `ingest_run` | Watermark + run outcome, counts, duration — what monitoring reads |
| `work_item` | Durable queue: state, attempts, `last_error`, `available_at`, dead-letter flag |

`law_version` is the one most likely to be skipped and the one that matters most — it's what lets an answer cite *which consolidation* it used.

### 6. Chunking — structure, not token windows

The block index is authoritative structure published by the source, and legally meaningful. Chunk at **block level**; split only blocks exceeding a token threshold, with overlap. Every chunk carries **law id + ELI + block path** so a citation resolves to an article, not a character offset.

This is the decision to lead with in an interview.

### 7. Retrieval — hybrid, RRF-fused

- **Lexical:** Postgres full-text search with the built-in **`spanish`** configuration — real stemming, and legal text is full of exact terms where lexical wins
- **Dense:** pgvector cosine over the same chunks
- **Fusion:** Reciprocal Rank Fusion
- **Reranking:** a measured option, not an assumption

Supported by the retrieval research — lexical is far stronger than vector-database marketing suggests, and hybrid is the defensible default.

### 8. Serving

FastAPI. `/ask` → retrieve → generate with citations. Answers cite **BOE id + block + ELI + consolidation date**.

---

## Presented but NOT approved

### Evaluation design

A four-layer design was put forward and the session ended before sign-off. **Re-confirm before building it.** Summary of what was proposed:

- **Layer 0 — ingestion evals:** XSD validation pass rate, block coverage, referential integrity, watermark lag
- **Layer 1 — retrieval, no judge needed:** gold set built **by construction** (for each block, a question whose answer is that block) → Recall@k, MRR, nDCG with no labelling. Sliced by rango, block length, question type. Stated limitation: questions generated *from* a passage are systematically easier than real ones, so this measures regressions well and absolute quality badly — mitigate with 50–80 hand-written hard questions as a holdout.
- **Layer 2 — generation, deterministic before probabilistic:** citation resolvability, citation support, version correctness, refusal correctness — all checkable mechanically. Only survivors go to a judge.
- **Layer 3 — judge validation:** 100–200 labels per failure mode, train/dev/test with 30–50 Pass and 30–50 Fail in dev and test, report TPR/TNR. Binary not Likert. Cross-family judge. Randomised position.
- **Failure taxonomy:** retrieval miss · wrong-law confusion · **version drift** · unsupported assertion · over-refusal · **derogado-as-vigente**. The last is checkable against the API's `estados-consolidacion` table.
- **CI regression gate** — the eval suite runs on every prompt/model/retrieval change and fails the build on regression. This is the bridge from "I did evals" to the completeness claim: prompts are code.
- **Don't ship RAGAS-style generic metrics** — practitioners argue they waste time and create false confidence.

---

## Never discussed — open

- **Error handling** beyond the queue's retry/dead-letter behaviour
- **Observability specifics** beyond "OpenTelemetry + Prometheus + Grafana"
- **Testing strategy**
- **Embedding model for Spanish legal text** — genuinely undecided and non-trivial; multilingual vs Spanish-specific vs legal-domain
- **LLM provider** for generation
- **Which managed Postgres** for the live half (Neon / Supabase free tier were mentioned as candidates)
- **Scheduler mechanism** — GitHub Actions cron vs a small VPS
- **Any UI** beyond the API

### The measurement nobody has taken

**How large is the consolidated legislation corpus?** Nobody counted. It determines chunk count, embedding cost, index choice, and whether the corpus sits above or below the ~10M-token point where lexical retrieval starts decisively beating agentic search.

**Measure this first.** It's one paged call to the search endpoint and it changes several downstream decisions.
