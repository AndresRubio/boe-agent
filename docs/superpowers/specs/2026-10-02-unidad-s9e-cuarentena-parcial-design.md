# Unit S9e — "A partly written announcement" Design, 2026-10-02

> **Status: built and merged (`039d128`, 2026-10-02; pushed by the owner the same day); `0030` applied on 5433 (`PROGRESS.md` §42).** Asked for by the owner, 2026-10-02 ("go ahead with 1 and 2"), after the
> controller listed the known limit of `PROGRESS.md` §40: *`v_cobertura`'s `cuarentena`
> denominator counts twice an announcement that is partly written and partly quarantined
> (S9b), and the day and range guards treat it as fully quarantined.*

## 1. What happens today

Since S9b, when the database rejects one lot of an announcement (`ContratoIncoherente`),
`proyectar_ventana` writes the announcement's other lots and puts the announcement in
`contrato_cuarentena` once (`contrato_incoherente`). That announcement is then **partly
written**: it has current rows in `contrato` *and* an open quarantine row.

1. **The view.** `v_cobertura`, `libro = 'contratos'`, `figura = 'cuarentena'` (`0029`):
   - numerator: `count(DISTINCT (ventana, documento_id))` of open quarantine rows;
   - denominator: `count(DISTINCT documento_id)` of current contracts **+** the same
     numerator, population *"anuncios del BOE intentados (anuncios con contrato vigente +
     cuarentena abierta)"*.

   A partly written announcement is in both terms: the denominator counts it twice, so the
   share reads lower than it is. **The same happens before S9b's case**: an announcement
   written in full on an earlier pass and quarantined on a later one (parser bump, repeated
   key) keeps its old contracts current — the parser and repeated-key paths close nothing,
   and `cerrar_ausentes` never touches a rejected lot — so it too is in both terms.
   Numerator and denominator also use different grains (`(ventana, documento_id)` against
   `documento_id`); that changes no figure today, since a BOE id sits in one window.
2. **The run.** `Resultado.cuarentenados` counts it once (correct: one quarantine row) and
   `contratos` counts its written lots. Both guards read `cuarentenados` against
   `formalizaciones`:
   - the day guard (`DiaEnteroEnCuarentena`) fires when `cuarentenados == formalizaciones`
     and says *"o sea el día entero"*;
   - the range guard (`CuotaDeCuarentenaDeRangoExcedida`) fires above 25 % of the range's
     formalizations.

   Nothing tells the operator that some of those announcements are partly written.

**Measured on 5433 (read-only, 2026-10-02):** `contrato_cuarentena` has **0 rows, open or
resolved**; `v_cobertura` shows `cuarentena 0 / 1,238`. No figure moves today. This is a
fix before the full-2025 backfill, where a rejected lot can happen again.

## 2. What S9e builds

### 2.1 The view (`0030`, `v_cobertura` only)

`contratos / cuarentena` becomes one grain, the announcement:

- numerator: `count(DISTINCT documento_id)` of open quarantine rows;
- denominator: `count(DISTINCT documento_id)` over the **union** of announcements with a
  current contract and announcements with an open quarantine row;
- population, reworded: *"anuncios del BOE intentados (con contrato vigente o cuarentena
  abierta, cada uno una vez)"*.

A new companion row, `contratos / cuarentena con contrato vigente`:

- numerator: announcements with an open quarantine row **and** a current contract;
- denominator: announcements with an open quarantine row (the `cuarentena` numerator);
- population: *"anuncios en cuarentena abierta (con algun contrato vigente: lotes escritos
  en esta u otra pasada, o versiones anteriores que siguen vigentes)"* — unaccented, like
  every other population of `v_cobertura`.

It is not "partly written": the view cannot tell a lot written in the quarantining pass from
an older version still current (review finding 1). It is the only lasting signal of either,
since the run's counters are never stored. With no open quarantine it reads `0 / 0`, printed
`sin denominador` like the existing zero-denominator rows.

Every other row of `v_cobertura` is copied from `0029` unchanged. No other view changes.

**Why the union, not "current minus quarantined":** a partly written announcement *was*
attempted once, and it *is* in quarantine. The share should count it once in each term.

**Why `documento_id` and not `(ventana, documento_id)`:** the population is announcements.
The quarantine's key keeps `ventana` because a row needs its L0 coordinates. A BOE id is
published on one day: 0 ids in two windows on 5433.

### 2.2 The run (`proyeccion_boe`)

`Resultado` gains `parciales`: the announcements quarantined in this pass **through the
rejected-lot path** when **at least one** of their lots came back from `guardar_contrato`
in this same pass, written or already current and unchanged (`sin cambios`), so a second
pass over the same window keeps it partial (final review I-1). It is counted per announcement from the lots written, never just because
`rechazados` is non-empty: an announcement whose every lot was rejected is quarantined and
not partial; a parser or repeated-key quarantine is never partial. It is a **subset of
`cuarentenados`**, like `reabiertas`, and is printed inside the same parenthesis:
`N en cuarentena (R de ellas ya se habían dado por resueltas, P con lotes escritos)`.

**The two guards split** (DS9e-2):

- **The day guard counts only whole quarantines**: it fires when
  `cuarentenados - parciales == formalizaciones`. Its contract
  (`DiaEnteroEnCuarentena`'s docstring) is a whole day with no announcement reaching
  `contrato`; a day where some lots were written is not that. And it has no floor on
  purpose, so today one rejected lot on a one-announcement day would stop a full-year
  backfill.
- **The range guard keeps counting every quarantine**, partial or not: a lot not stored is
  a loss, and the range is where a systematic rejection shows. Its message and the
  end-of-range line name `P` (*"P de ellas con lotes escritos"*).
- The one-window path (`_main_una_ventana`) prints `P` on its stderr line and still exits 1
  on any quarantine.

Plumbing: both guards are pure functions with keyword arguments, so `parciales` gets a
default of `0` on each and is stored on `ParadaDelRango`; the range guard gets the
cumulative `resumen["parciales"]`; `_RESUMEN_CERO` gains the key.

**Why not keep both guards as they are and only reword (the first draft):** the first draft
argued that counting only whole quarantines would let a systematic lot rejection run the
year. The review measured that it already would: before S9b the rejections were 19
announcements over 12 days, about 1.5 % of the range's formalizations, far below the range
guard's 25 %, and no day was whole. The day guard was never what caught that; the run's
named quarantine lines and `v_cobertura` are.

## 3. Tests

- **View** (DB container), on six announcements: A fully quarantined, B partly written, C
  clean, D a current contract from an earlier pass plus an open parser quarantine, E a
  resolved quarantine without a contract, F a current contract plus a resolved quarantine.
  - `cuarentena = 3 / 5` (open A, B, D; attempted A, B, C, D, F); `0029`'s formula gives
    `3 / 7`, counting B and D twice.
  - `cuarentena con contrato vigente = 2 / 3` (B and D).
  - A resolved quarantine row counts in neither row.
  - Resolved rows: one on an announcement **without** a current contract (so dropping
    `resuelta_en IS NULL` from the union's quarantine branch goes red) and one on an
    announcement **with** one (for the companion numerator).
  - A stale case: an announcement with a current contract from an earlier pass and an open
    parser quarantine counts in `cuarentena con contrato vigente` (pins finding 1's meaning).
  - All other `v_cobertura` rows equal `0029`'s, through a new text test modelled on
    `tests/db/test_varios_adjudicatarios_texto.py` (row-by-row), with
    `FILAS_CAMBIADAS = {cuarentena}` and `FILAS_ANADIDAS = {cuarentena con contrato vigente}`;
    `test_0029_es_la_ultima_que_define_cada_una` is relaxed for `v_cobertura` the way
    `tests/db/test_procedimiento_texto.py` was relaxed for `0029`.
- **Run:**
  - `proyectar_ventana` on a window with one lot that the database rejects and one good lot
    gives `cuarentenados = 1, parciales = 1, contratos = 1`;
  - every lot of the announcement rejected gives `cuarentenados = 1, parciales = 0`;
  - a parser quarantine and a repeated-key quarantine give `parciales = 0`;
  - the day guard with `cuarentenados == formalizaciones` and `parciales = 1` does **not**
    raise; with `parciales = 0` it raises as today;
  - the range guard counts partials in its numerator (raises at the same threshold whatever
    `parciales` is) and its message names `P`;
  - the per-window line and the one-window stderr line carry `P`.
- **Mutations**, each must go red:
  - the denominator back to the sum (`3 / 7`);
  - `resuelta_en IS NULL` dropped from the union's quarantine branch;
  - `parciales += 1` whenever `rechazados` is non-empty (all-rejected case);
  - `parciales` counted on parser quarantines;
  - the day guard back to `cuarentenados == formalizaciones`;
  - the range guard subtracting `parciales`.

  The grain change (`(ventana, documento_id)` → `documento_id`) has no mutation: a BOE id
  sits in one window, so no fixture can tell the two apart.

## 4. What S9e does not do

- It does not change the range guard's threshold or floors, nor when it fires.
- It does not change `contrato_cuarentena` or its grain.
- No change to BDNS: its quarantine is per record and has no partial case.

## 5. On 5433

`0030` is applied by the next command that migrates. The controller re-runs
`proyeccion_boe 2025-01-01 2025-02-28`, which is expected all `sin cambios`. It then runs
`cobertura`: `cuarentena 0 / 1,238` and `cuarentena con contrato vigente 0 / 0` (printed
`sin denominador`).

## 5b. Decisions

| # | decision | whose |
|---|---|---|
| DS9e-1 | fix it now, before the backfill | **owner**, 2026-10-02 |
| DS9e-2 | the day guard counts only whole quarantines; the range guard keeps counting every one; both name `P` | controller, on the design review's measurement, §2.2 |
| DS9e-3 | one grain (`documento_id`) for the view row, plus a companion row `cuarentena con contrato vigente` | controller, §2.1, renamed after the design review |

Design reviewed adversarially before planning (Opus, 2026-10-02): approve with changes; its
findings 1, 2, 3, 5 and 6 are folded in above.
