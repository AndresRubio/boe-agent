# Unit S6b — "The award procedure on `contrato`". PROPOSAL, 2026-09-25, not approved

> **Status: proposal only.** Drafted while the owner was away (2026-09-25), under their
> standing instruction to keep working "with the implementation and more specs definitions".
> It has **not** been through a design session. The decisions in §6 are the owner's and are
> all open. No plan and no code exist, and nothing is merged.

The metrics spec names a contracts metric that the project cannot compute:
[`postproceso/04-metricas.md`](postproceso/04-metricas.md) §*Contracts — BOE*:
> *"Procedure mix. […] Negociado sin publicidad is a named risk indicator in CNMC guidance
> and the EU anti-corruption literature."*

P7 prints it as `no computable: mezcla de procedimientos — contrato no guarda el procedimiento
de adjudicación (S8 §4.2)`. S8 §4.2 names the way out: *"`l0_documentos` keeps the bytes, so
each is a future projection and never a re-fetch."* S6b is that projection: the procedure and
the contract type go onto `contrato`, and one metric view serves the mix.

**Zero live requests were spent on this document.** Everything measured is read-only SQL on
5433 (2026-09-25).

## 1. What exists, measured (read-only, 5433, 2026-09-25)

- **The source carries both fields as codes.** Every stored BOE announcement has an
  `<analisis>` block with `<modalidad codigo>`, `<tipo codigo>` and `<procedimiento codigo>`.
  From BOE-B-2025-949:

  ```xml
  <analisis>
    <modalidad codigo="F">Formalización contrato</modalidad>
    <tipo codigo="1">Suministros</tipo>
    <procedimiento codigo="3">Negociado sin publicidad</procedimiento>
  ```

  A missing procedure is written `<procedimiento codigo=""/>`.
- **Over the 18 announcements of 2025-01-15:**
  - procedure: `1 Abierto` 15, `3 Negociado sin publicidad` 1, empty 2;
  - type: `2 Servicios` 11, `1 Suministros` 6, `3 Obras` 1.
- **Over the 7 current `contrato` rows** (€2,491,588.51 in all):
  - 5 are `Abierto`;
  - 1 has an empty procedure (BOE-B-2025-954, €50,160.00);
  - 1 is **`Negociado sin publicidad`**: BOE-B-2025-949 lot 2, Presidencia del Consejo
    Superior de Deportes (`Q2828001D`), a supply contract of **€2,157,000.00**. That is
    86.6 % of the day's contract money.

  One day is an anecdote, not a rate. It shows the field is present and matters.
- **Deserted lots** are not in scope. None of the 18 announcements mentions `desiert*`, so
  there is nothing yet to design against. That metric stays `no computable:`.
- **The parser.** `parseo/anuncios.py` already reads the buyer's `departamento` from the same
  XML (S7). `PARSER_VERSION` is `anuncios_l1/3`, and `fila_hash` covers `(documento_id,
  lote, nombre, nif, importe, *comprador)`.
- **The precedent.** S7 (`0013`, `PROGRESS.md` §21) added five buyer columns to `contrato`,
  taught the parser a new element, and bumped `PARSER_VERSION` from `/2` to `/3`, so every
  row re-versioned. S7 wrote: *"Today that costs nothing — zero rows exist anywhere — which is
  precisely the cheapest moment to write the requirement down"*. Today there are 7 rows. After the 2025 BOE backfill there
  would be about 12,200 announcements to re-version.
- **Decision 16 ("winners only")** keeps bid data out of L1. The rule is enforced as closed
  sets: `Contrato._fields` (`tests/parseo/test_anuncios.py::TestL1NoLlevaNadaDeLaPuja`) and
  `contrato`'s columns (`tests/db/test_contratos_esquema.py`). The procedure and the contract
  type describe how the buyer contracted, not a bid, so they are compatible with decision 16.
  The two closed sets still have to be widened deliberately, with a dated note (§4).

## 2. What S6b would build (my recommendation)

- **Migration `0026`:** four nullable text columns on `contrato`, each with a CHECK
  "`NULL` or not empty", like `0013`'s:
  - `procedimiento_codigo`, `procedimiento_raw`;
  - `tipo_contrato_codigo`, `tipo_contrato_raw`.

  An empty `codigo=""` is stored as `NULL`, never `''`.
- **The parser:**
  - reads `<analisis>/<procedimiento>` and `<analisis>/<tipo>`;
  - `Contrato` gains the four fields, and so does `fila_hash`;
  - `PARSER_VERSION` becomes `anuncios_l1/4`.
- **The re-projection** is `proyeccion_boe` over every projected day, with no network. On
  5433 today that means 7 rows re-versioned and 18 announcements re-parsed from L0.
- **A metric view, `v_metrica_procedimiento`** (in `0026` or a sibling), in P7's discipline:
  - `libro` first;
  - one row per `(procedimiento_codigo, procedimiento)` over current contracts, plus a row for
    `NULL`: `contratos`, `euros`, `euros_sin_clave`;
  - shares served as pairs, never as rates;
  - `v_cobertura` companions printed after it by `comandos/metricas.py`.

  `comandos/metricas.py` then replaces its `no computable: mezcla de procedimientos` line
  with the view.
- **A `v_cobertura` row** for `contratos sin procedimiento`, as a pair over current
  contracts.

## 3. What S6b would not build

- deserted lots, which have no evidence yet (§1);
- CPV codes, lot NUTS, `es_pyme` and `fecha_envio_anuncio` (S8 §4.2's other items): YAGNI
  until a metric needs them;
- any ranking of buyers by procedure;
- a claim that `Negociado sin publicidad` is improper. The source says which procedure was
  used, not why, and there are lawful grounds for it. The metric shows the mix and never a
  verdict.

## 4. The guards (if approved)

- The closed sets of decision 16 gain exactly the four names. A test still fails on any other
  new field, and `00-decisions.md` §16 gets a dated note saying why these four are not bid
  data.
- A fixture announcement with `<procedimiento codigo=""/>` projects to `NULL`, never `''`.
- `fila_hash` changes when only the procedure changes (mutation checked).
- The metric view defines no coverage figure of its own (P7's text test).

## 5. What it costs

- **No requests at all.** The data is already in L0.
- **One migration**, frozen once applied, and applying it on 5433 is the owner's call. It
  would be the first write since `0023`–`0025`.
- **A re-projection that writes 7 new versions on 5433.** It gets cheaper the earlier it is
  done: after the BOE backfill it would re-version every contract of 2025.

## 6. Open decisions (the owner's; none is taken)

1. **Build it now** (before the BOE backfill, when re-versioning costs 7 rows), or later.
2. **The contract type:** add it with the procedure (it costs one pair of columns) or not
   (YAGNI: no metric in `04-metricas.md` asks for it).
3. **Scope:** one unit with the parser, the columns and the metric (recommended), or two: the
   storage change first, then the metric.
4. **Labels:** store the source's own labels as they come (`procedimiento_raw`), or also map
   them to a closed list. Recommended: store raw, and map nothing until a second day shows
   the vocabulary.
