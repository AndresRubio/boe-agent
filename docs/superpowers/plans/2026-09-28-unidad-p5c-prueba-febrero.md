# Unit P5c — `regex-v1` scored on February — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Draw a fresh February 2025 held-out set, label it blind, and score `regex-v1` on it once, printed by `evaluar_ruta` and beneath the bracket in `metricas`.

**Architecture:** The deterministic draw script gains a `--febrero` mode; a new packaged CSV and loader hold the set; `evaluar_ruta` prints a third block and a test pins February's confusion matrix; `metricas` prints one held-out error block per month, never pooled. Design: `docs/superpowers/specs/2026-09-28-unidad-p5c-prueba-febrero-design.md`.

**Tech Stack:** Python 3.12+, stdlib, psycopg (draw script only), pytest.

## Global Constraints

- **No regex change.** `dominio/clasificador_ruta.py` is not edited; `VERSION` stays `"regex-v1"` (DP5c-7).
- **Order.** Nothing scores the February titles (`clasificar`, `evaluar`, `evaluar_ruta`, `metricas`) until the labelled February CSV is committed (DP5c-5). Tasks 1 and 2 must not call `clasificar` on February rows, not even in a test.
- February file: `src/boe_agent/datos/ruta_concesion_prueba_febrero.csv`, the same seven columns as `ruta_concesion_prueba.csv`: `id_convocatoria,nivel1,convocatoria,ruta_concesion,etiquetador,fecha_etiqueta,nota`.
- Seed `p5c-febrero-2026-09-28`; quotas `{"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 17}`; window `2025-02-01`..`2025-02-28` on `fecha_concesion`; exclude the ids of both January files.
- The P4 and P5 draws must produce the same SQL parameters as before (no date window).
- Every ratio printed as a pair `n/d`; no percentage without its pair; the months are never pooled (DP5c-6).
- No migration, no entry point, no network. Read-only on 5433.
- Code and messages in Spanish, matching the surrounding modules; docstrings carry a "Por qué".
- Run tests with `PYTHONDONTWRITEBYTECODE=1 uv run pytest -q -p no:cacheprovider …`; after restoring a mutation, `touch` the file.
- Commits: author `AndresRubio <2109109+AndresRubio@users.noreply.github.com>`, trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

---

### Task 1: The February draw mode and its loader

**Files:**
- Modify: `tests/fixtures/muestrear_ruta_concesion.py`
- Modify: `src/boe_agent/dominio/ruta_concesion.py`
- Test: `tests/fixtures/test_muestrear_ruta_concesion_febrero.py` (create), `tests/dominio/test_ruta_concesion.py`

**Interfaces:**
- Produces: `SEMILLA_FEBRERO = "p5c-febrero-2026-09-28"`, `CUOTAS_FEBRERO`, `VENTANA_FEBRERO = ("2025-02-01", "2025-02-28")`, `RUTA_FEBRERO` in the script; `muestrear(conn, *, semilla, cuotas, excluir=(), ventana: tuple[str, str] | None = None)`; `ruta_concesion.cargar_prueba_febrero(*, ruta=None) -> tuple[Etiqueta, ...]` (cached like `cargar_prueba`, file name `_NOMBRE_PRUEBA_FEBRERO = "ruta_concesion_prueba_febrero.csv"`).

- [ ] **Step 1: Failing tests.** In the new test file, with a fake connection that records `cur.execute(sql, params)`:
  - `muestrear(..., ventana=None)` sends `params["desde"] is None and params["hasta"] is None` (P4/P5 unchanged in effect);
  - `muestrear(..., ventana=VENTANA_FEBRERO)` sends `desde="2025-02-01"`, `hasta="2025-02-28"`;
  - the constants equal the Global Constraints values; `RUTA_FEBRERO.name == "ruta_concesion_prueba_febrero.csv"`;
  - `main(["x", "--febrero", str(tmp)])` with `conectar` monkeypatched to the fake connection passes `excluir` = the union of the ids of `cargar_etiquetas()` and `cargar_prueba()` (374 ids), the February seed, quotas and window; and `--febrero` with `--prueba` together exits non-zero with a message (they are exclusive).
  In `tests/dominio/test_ruta_concesion.py`: `cargar_prueba_febrero(ruta=tmp)` loads a two-row valid file with empty labels, rejects a bad `nivel1` with `ValueError` like `cargar_prueba`.
- [ ] **Step 2:** Run them; they fail.
- [ ] **Step 3: Implement.** In `_CONSULTA`'s `convocatorias` CTE add
  `AND (%(desde)s::date IS NULL OR fecha_concesion BETWEEN %(desde)s::date AND %(hasta)s::date)`; `muestrear` passes `desde`/`hasta` from `ventana` (or `None`). `main` parses `--febrero` like `--prueba`. Module docstring gains the `--febrero` usage paragraph. `cargar_prueba_febrero` mirrors `cargar_prueba`, docstring citing DP5c-1.
- [ ] **Step 4:** Tests pass; the existing suite for both files passes.
- [ ] **Step 5:** Mutations (each must turn a test red, then restore and `touch`): drop the `desde` parameter; exclude only the development ids; swap the February seed for the P5 seed.
- [ ] **Step 6: Commit** `P5c, tarea 1: modo --febrero del sorteo y cargar_prueba_febrero`.

The controller then (not the implementer) runs the draw twice on 5433, checks byte-identity, reviews honorific hits, and commits the unlabelled CSV.

### Task 2: Blind labelling (controller only; no implementer)

Per design §2.2: Pass A, Pass B and settling by three fresh Opus instances in a scratch directory holding only the guide and a three-column CSV. The controller writes Pass A's settled labels into the four label columns (`etiquetador = claude-opus-5-5`, `fecha_etiqueta = 2026-09-28`, `nota = R<n> · <confianza> · <motivo>`), checks `cargar_prueba_febrero()` loads it with 197/197 labelled, and commits `P5c, tarea 2: etiquetas de febrero, ciegas`. The agreement figure, κ and the disagreements are kept in the workspace for Task 5.

### Task 3: The February score in `evaluar_ruta`, pinned

**Files:**
- Modify: `src/boe_agent/comandos/evaluar_ruta.py`
- Test: `tests/comandos/test_evaluar_ruta.py`, `tests/dominio/test_clasificador_ruta.py`

**Interfaces:**
- Consumes: `cargar_prueba_febrero` (Task 1).
- Produces: `_main` prints `clasificador: regex regex-v1`, then `informar("prueba de enero (primera medida de regex-v1)", …)`, then `informar("prueba de febrero (segunda medida de regex-v1)", …)`, then the development block, unchanged.

- [ ] **Step 1: Failing tests.** In `test_evaluar_ruta.py` (monkeypatching `cargar_prueba_febrero` like `cargar_prueba`): three blocks in the order January, February, development; a February file that fails validation or is absent exits 2 naming `febrero`; below-minimum February exits 2. Rename the existing `test_dos_bloques_prueba_primero` accordingly.
- [ ] **Step 2:** Run; fail. **Step 3:** Implement (`_medir("prueba de febrero", cargar_prueba_febrero)`).
- [ ] **Step 4: The one scoring run.** Run `uv run python -m boe_agent.comandos.evaluar_ruta` once and save the full output to the report file. Add `MATRIZ_PRUEBA_FEBRERO = {"regex-v1": {…}}` to `test_clasificador_ruta.py`, non-zero cells only, copied from that run, and two tests mirroring the January ones (`test_solo_regex_v1_reclama_la_matriz_de_febrero`, `test_la_matriz_de_febrero_de_la_version_vigente_esta_fijada`) evaluating `cargar_prueba_febrero()`.
- [ ] **Step 5:** Tests pass. Mutation: change one pinned February cell → red; restore.
- [ ] **Step 6: Commit** `P5c, tarea 3: regex-v1 medida en febrero, una vez, y fijada`.

### Task 4: One held-out error block per month in `metricas`

**Files:**
- Modify: `src/boe_agent/comandos/metricas.py`
- Test: `tests/comandos/test_metricas_ruta.py`

**Interfaces:**
- Produces: `Medida(NamedTuple)`: `mes: str` (`"enero de 2025"`, `"febrero de 2025"`), `evaluaciones: tuple[Evaluacion, ...]`, `etiquetadores: tuple[str, ...]`. `_lineas_error(medida: Medida) -> list[str]` (the month in the header comes from `medida.mes`, no longer hard-coded); `_lineas_ruta(filas, medidas: tuple[Medida, ...])` appends each month's block in order; `_informar(filas, companeras, medidas)`. `_main` builds both `Medida`s from `cargar_prueba()` and `cargar_prueba_febrero()` before connecting; either failing exits 2 before connecting, naming the file.

- [ ] **Step 1: Failing tests.** Two blocks, January first, each header naming its month and labeller; each block has its own floor line (one test where the February `Evaluacion` has `concesion_directa` precision below `n/n` prints `NO es un suelo` for February only); no line pools both months (no `TODOS` figure whose denominator is the sum of both); the `VERSION_DE_LA_PRUEBA` guard still prints one line and no block; a broken February file exits 2 before `conectar` is called. Update existing tests to the new signatures.
- [ ] **Step 2:** Fail. **Step 3:** Implement. Module docstring: "el error medido de `regex-v1` en cada conjunto de prueba, enero y febrero, uno debajo del otro y nunca sumados".
- [ ] **Step 4:** Tests pass; `tests/comandos/test_metricas*.py` all pass.
- [ ] **Step 5:** Mutations: pool the months (sum evaluations); hard-code `enero de 2025` in the February header; drop the February load from `_main`. Each red; restore.
- [ ] **Step 6: Commit** `P5c, tarea 4: metricas imprime el error de cada mes, sin sumarlos`.

### Task 5: Documents

**Files:** `PROGRESS.md` (§39, header state line, suite count), `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md` (§P5 dated note), `docs/superpowers/specs/estado-actual.md` (dated note), `docs/superpowers/specs/postproceso/03-clasificacion.md` and `04-metricas.md` if they describe the held-out error, the design's status line, `AGENTS.md` only if it names the held-out file.

- [ ] §39: what was built; the draw (counts, byte-identity, honorific hits); the labelling (who, agreement, κ, each disagreement and its settlement); the February score per stratum next to January's, as pairs, never pooled; what it does and does not show; the owner's open call (P6).
- [ ] Full suite, two foreground runs (`tests/db`, then the rest); record the count.
- [ ] Commit `P5c, tarea 5: documentos. PROGRESS §39`.
