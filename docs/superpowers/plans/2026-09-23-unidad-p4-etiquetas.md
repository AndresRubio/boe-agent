# Unit P4 — The labelled evaluation set (scaffold). Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a deterministic stratified draw script, the versioned CSV with 200 unlabelled
rows, and a stdlib loader that validates labels and refuses to serve an evaluation below
30 labels per stratum. No migration, no entry point, no labels.

Spec: [`2026-09-23-unidad-p4-etiquetas-design.md`](../specs/2026-09-23-unidad-p4-etiquetas-design.md). §3 is the done-when table.

## Global Constraints
As P7's plan (Spanish, house docstring order, never edit `0001`–`0019`, mutation-test and
restore byte-identical, commit by explicit path as `AndresRubio` with the exact trailer
`Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`, nothing pushed by a task).
**The draw script may be run read-only against 5433 by the conductor only**, once, to
produce the shipped file; tasks test it on a testcontainer.

## File Structure
| File | Responsibility |
|---|---|
| `src/boe_agent/dominio/ruta_concesion.py` (create) | `CLASES`, `NIVELES`, `Etiqueta`, `Cuota`-like `Par`, `cargar_etiquetas`, `balance`, `conjunto_evaluable`, `ConjuntoSinEtiquetar`. Stdlib only. |
| `tests/fixtures/muestrear_ruta_concesion.py` (create) | The draw (psycopg allowed here; it is a fixture script). `muestrear(conn, *, semilla, cuotas) -> list[tuple]` + `escribir_csv(filas, ruta)` + `__main__` that reads `BOE_AGENT_DSN` — **not** under `src/`, so the entry-point guard does not count it (verify the guard's pattern only scans `src/`). |
| `src/boe_agent/datos/ruta_concesion_etiquetas.csv` (create, by the conductor) | 200 rows, 0 labels. |
| `tests/dominio/test_ruta_concesion.py` (create) | Loader, balance, guard (pure). |
| `tests/db/test_muestrear_ruta_concesion.py` (create) | Determinism and quotas on a seeded testcontainer (`@pytest.mark.db`). |
| `tests/fixtures/test_poblaciones.py` (modify) | The honorific guard over the shipped file (C6) and the 60/60/60/20 counts (C1). |
| Docs | `postproceso/03-clasificacion.md` (built block: strata are four; the store's calls; the owner's labelling procedure and how to fill the columns), `IMPLEMENTATION-ORDER.md` §P4, `estado-actual.md`, `AGENTS.md` state line, `PROGRESS.md` §28 above §27. |

**Task order.** 1 (loader + tests) and 2 (draw script + db test) are independent and may run in parallel — **neither commits**; the conductor runs the draw, commits both with the file, then 3 (docs) alone.

## Task 1: the loader
Tests first (`tests/dominio/test_ruta_concesion.py`): the four classes; `cargar_etiquetas` on tmp CSVs — valid unlabelled row; valid labelled row; repeated id; bad `nivel1`; bad class; label without `etiquetador`; `etiquetador` without label; non-ISO date; `balance` pairs per stratum with population names and no float; `conjunto_evaluable` raises `ConjuntoSinEtiquetar` naming strata below 30 and returns exactly the labelled rows when all four strata have ≥ 30 (the OTROS stratum has only 20 rows in the shipped file — decide and test: OTROS is **exempt** from the minimum when the file has fewer than 30 OTROS rows in total, and the exemption is printed in the error/`balance`; record as DP4-4). Mutations per C3–C5.

## Task 2: the draw
Tests first (`tests/db/test_muestrear_ruta_concesion.py`): seed > 60 distinct calls per stratum with direct INSERTs into `concesion` (reuse `tests/db/test_vistas.py` helpers); `muestrear` returns exactly the quotas, no duplicate id, every row's title equals the stored one; two calls with the same seed → identical lists; a different seed → a different order (control); a tombstoned call's grants do not enter; `escribir_csv` writes the header of design §2.2 and empty label columns; the honorific flag is returned separately (rows matching `\b(D|Dña|DON|DOÑA)\.?\s`) and printed by `__main__` to stderr. Mutation: `random()` → determinism red; quota off by one → red.

## Task 3: docs — after the conductor commits the file
`03-clasificacion.md`: "Built 2026-09-23 (unit P4, scaffold)": the four strata, the draw, the file, the loader's guard, **the owner's procedure** (open the CSV, fill `ruta_concesion` from the four classes, `etiquetador`, `fecha_etiqueta` ISO, optional `nota`; never edit `id_convocatoria`/`convocatoria`; a redraw is a new seed and a new file), what P5 will do with it. `IMPLEMENTATION-ORDER.md` §P4: built as scaffold; done-when status: exists and versioned (yes), balanced (60/60/60 + 20), **labels 0 of 200 — the owner's**. `estado-actual.md`, `AGENTS.md` state line, `PROGRESS.md` §28.
