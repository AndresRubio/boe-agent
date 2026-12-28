# Metrics

What is computable from the agreed schema, and what was deliberately given up.

> **Built 2026-09-23 (unit P7).** Migration `0019_metricas.sql` (unapplied on 5433; *applied and frozen there on 2026-09-23*) publishes
> seven plain views (nine since S6b and P5b, twelve since A5, fourteen since A2b and A3b), `comandos/metricas.py` prints them; design
> [`../2026-09-23-unidad-p7-metricas-design.md`](../2026-09-23-unidad-p7-metricas-design.md),
> `PROGRESS.md` §27. Every view is named `v_metrica_*` and its **first column is `libro`**
> (`'concesiones'` or `'contratos'`, the value `v_cobertura.libro` carries):
>
> | view | grain | columns after `libro` |
> |---|---|---|
> | `v_metrica_concentracion_convocante` | one row per convocante with current grants | `convocante_id, concesiones, beneficiarios, euros, euros_top1, euros_top3, hhi` |
> | `v_metrica_dependencia_beneficiario` | one row per recipient key | `clave, concesiones, convocantes, euros, euros_convocante_principal, convocante_principal` |
> | `v_metrica_pares_repetidos` | one row per (convocante, recipient) | `convocante_id, clave, concesiones, meses_distintos, euros` |
> | `v_metrica_composicion` | tall, one row per (eje, valor) | `eje ∈ {tipo_entidad, nivel1, instrumento, dominio_politica}, valor, filas, euros` |
> | `v_metrica_fin_de_mes` | one row per award month | `mes, concesiones, euros, euros_ultimo_dia, euros_ultimos_3_dias` |
> | `v_metrica_concentracion_organo` | one row per órgano with current contracts | `nif_organo, contratos, adjudicatarios, euros, euros_top1, hhi` (awardees without a usable key excluded from the count, their euros in `euros_sin_clave`) |
> | `v_metrica_solapamiento` | one row per NIF in both ledgers | `nif, contratos, euros_contratos, concesiones, euros_concesiones` |
> | `v_metrica_procedimiento` (S6b, `0026`) | one row per `procedimiento_codigo`, NULL included | `procedimiento_codigo, procedimientos_raw, anuncios, lotes, euros, euros_sin_clave` |
> | `v_metrica_cpv` (A2b, `0039`) | one row per published CPV code, plus one for lots with no readable code | `cpv_codigo, cpv_etiquetas, anuncios, lotes, euros` |
> | `v_metrica_pyme` (A3b, `0039`) | one row per órgano with current contracts | `nif_organo, contratos, contratos_pyme, lotes, lotes_pyme, euros, euros_lotes_pyme, euros_lotes_mixtos` |
> | `v_metrica_ruta` (P5b, `0027`) | one row per (version, nivel1) with classified convocatorias | `version, nivel1, convocatorias, euros`, then `convocatorias_<clase>, euros_<clase>` for the four classes, with `convocatorias_r5/euros_r5` and `convocatorias_r6/euros_r6` inside `concesion_directa` |
> | `v_metrica_concentracion_organo_top3` (A5, `0035`) | one row per órgano with current contracts | `nif_organo, adjudicatarios, euros, euros_top3` (`euros` is the órgano's total, as in `v_metrica_concentracion_organo`; `euros_top3` the own money of its three largest keyed awardees) |
> | `v_metrica_dependencia_adjudicatario` (A5, `0035`) | one row per keyed awardee | `nif, contratos, organos, euros, euros_organo_principal, organo_principal, euros_compartidos` |
> | `v_metrica_pares_organo_adjudicatario` (A5, `0035`) | one row per (órgano, keyed awardee) | `nif_organo, nif, contratos, anuncios, meses_distintos, euros, euros_compartidos` |
>
> The `libro` contract is enforced at three points: `tests/db/test_metricas_esquema.py`
> enumerates `information_schema.views` by the prefix and requires `libro` first and a
> `v_cobertura` row for every libro served; `comandos/metricas.py` prints
> `compañeras [<libro>]:` with that libro's `v_cobertura` rows immediately after every
> metric, from the same loop step; and a text test asserts `0019` defines no coverage
> predicate of its own. **Shares are served as pairs** (`euros_top1`, `euros`), never as
> percentages; the reporter divides and names the population. Money is
> `ayuda_equivalente` for grants (never `importe`) and `importe_adjudicacion` for contracts.
> The recipient key is the `entidad` key, `'nif:' || nif` or `'idp:' || id_persona`, so
> no-NIF recipients count one per `idPersona`, never as one lump. `hhi` is Σ share² ×
> 10,000 over **euros**, `numeric`, the one derived number because it has no pair form.

> **Period, 2026-10-16 (unit A8, `0033`, PROGRESS §55).** Every view above takes a month
> period through two transaction-local settings, `boe.periodo_desde` and `boe.periodo_hasta`
> (half-open, read by `v_periodo`); unset, each returns what it returned before. The filter
> sits on the rows a view aggregates: grants by `fecha_concesion`, contracts by the BOE day
> their announcement was published (`v_anuncio_publicado`), each side of
> `v_metrica_solapamiento` by its own date, and a lot is kept or dropped whole. `metricas
> [AAAA-MM [AAAA-MM]]` prints the period block first (from `v_cobertura`'s month and day rows,
> each requested month with nothing swept named) and, under a period, labels the companions
> as covering everything loaded: `v_cobertura` has no period yet (`pendientes.md` A8b).
> [Design](../2026-10-16-unidad-a8-periodo-design.md).
>
> *2026-10-17 (A8b, `0036`, PROGRESS §61): `v_cobertura` now takes the same period, so under one
> each libro's companions print in two blocks, `compañeras [<libro>] (del periodo):` with the rows
> whose `poblacion` ends in `, del periodo`, then `compañeras [<libro>] (de todo lo cargado, no
> tienen fecha):` with the two lookup-table figures and `contrato sin fecha de publicación`.
> Without a period the report is the same as before plus that one new row.
> [Design](../2026-10-17-unidad-a8b-cobertura-periodo-design.md).*

## Concentration — both ledgers

- **Recipient concentration per body**: top-1 / top-3 share, HHI. Cruz Roja's largest single funder supplied EUR 7.95M of its EUR 33.4M in 2026 YTD
- **Funder dependency per recipient**: share of an entity's money from one body
- **Repeat pairs**: same body -> same recipient across periods

*Note 2026-09-23 (P7): built. `v_metrica_concentracion_convocante` (grants, top-1/top-3 as
pairs, HHI) and `v_metrica_concentracion_organo` (contracts, top-1 and HHI);
`v_metrica_dependencia_beneficiario` (funder dependency, the principal convocante's euros
against the recipient's); `v_metrica_pares_repetidos` with `meses_distintos`, the count of
distinct award months per pair. January 2025: 126 of 421 convocantes have one recipient,
26,501 of 27,374 recipients one funder, and 0 pairs span months by construction.*

*Note 2026-10-17 (A5, `0035`, PROGRESS §60): the contracts side has all three now, in three
new views the chat does not see (its fingerprint would change with a new column on
`v_metrica_concentracion_organo`, C8). Top-3 per órgano is `v_metrica_concentracion_organo_top3`,
paired with the same `euros` as `euros_top1`, so top-1 ≤ top-3 ≤ euros on every row. Funder
dependency is `v_metrica_dependencia_adjudicatario` and repeat pairs are
`v_metrica_pares_organo_adjudicatario`, which counts `anuncios` besides `contratos` (two lots of
one tender are one announcement) and dates `meses_distintos` by publication. The key is the
upper-cased NIF and the money is own money (`importe_propio`), as in
`v_metrica_concentracion_organo`; a shared lot's amount is `euros_compartidos`, per awardee,
never added to `euros` and never summed across rows. January and February 2025, on a clone of
5433: 942 keyed awardees, 115 of them with more than one buyer; 1,107 pairs, 31 of them in both
months; among the largest buyers by money top-3 runs well above top-1 (Q2801660H 33.4% against
14.6%, S2801401G 52.6% against 33.8%). [Design](../2026-10-17-unidad-a5-metricas-contratos-design.md).*

## Timing — BDNS only

- **`retraso_publicacion` per body**, against the LGS statutory deadline. Population
  figures withdrawn 2026-09-12 as unreproducible (see `ingestion/08-measurements.md`);
  measure per award month and mark truncation. **A statutory compliance metric must not
  be published on figures that cannot be reproduced.**
  *Note 2026-09-23: the per-award-month distribution and its truncation mark now exist:
  `v_retraso_publicacion`, migration `0017` (P2, `PROGRESS.md` §25). Slicing it per body
  against the LGS deadline is still P7's, and no spec in this repository cites the
  statutory number of days.*
  *Note 2026-09-23 (P7): `retraso_publicacion` is P2's view, `v_retraso_publicacion`; P7
  added no timing metric over it.*
  *Note 2026-10-19 (A6, `PROGRESS.md` §68): per body, `v_retraso_convocante` (`0038`), one row
  per award month and `convocante_id`, with the month's truncation horizon and mark in the row.
  Still no statutory number of days in any spec, so nothing is compared with a deadline
  (`pendientes.md` A6b).*
- **Month-end and year-end concentration**. 2025-12-01 carries 2,147,632 awards (verified
  2026-09-12), **and it is the second largest day of 2025, not the largest**: 2025-11-03
  is **2,199,126** (measured 2026-09-13, proved by bounding over the twelve month totals;
  see `../ingestion/04-sync.md` §Pagination). The 2,147,632 was never wrong, only never
  the ceiling, and this bullet read as if it were. Nov+Dec 2025 together **9,280,724**
  (3,203,308 + 6,077,416, measured 2026-09-12; the earlier 7.15M was wrong); re-measured
  2026-09-13 the same two months are 3,203,426 + 6,073,310 = **9,276,736**, so even a
  closed year is an instant, not a constant. Both figures count records the no-individuals
  rule discards.

  > **What the store holds for 2025-12-01 is now measured, not estimated: 4,291 rows**
  > (unit 6 task 6, 2026-09-14: the day swept end to end, 215 pages, 2,147,632 records
  > received, 2,143,341 masked individuals discarded; **0.1998%** survives). For
  > 2025-11-03, the year's largest day: **4,596 of 2,199,126 (0.209%)**.
  >
  > Two withdrawn estimates preceded it, and both ran long. **134,226** is the day's
  > records *outside* `finalidad=15`, which became a store estimate by assuming every
  > non-transport record is an organisation, which made it ~31x long. **~30,000** (the "1.385%" from
  > 20,000 records, pages 0 and 100) corrected that by ~4x but was still ~7x long,
  > because page 0 carries almost all of a mega-day's organisations: 276 of that
  > sample's 277. **A mega-day cannot be sampled by page**: the organisation share
  > falls with offset depth. The weaker form of the same false premise ("roughly half")
  > is what put the 3-4M L1 estimate in `../ingestion/08-measurements.md` too high.

  *Note 2026-09-23 (P7): month-end concentration is built as `v_metrica_fin_de_mes`: per
  award month, the euros of the last 1 and last 3 calendar days against the month's euros
  (DP7-6), never a claim about why.*

## Composition

- Money by `tipo_entidad`: empresa / sin_animo_lucro / administracion / otros
- Money by `finalidad` (grants) and `dominio_politica` (both)
- Money by `nivel1`: ESTATAL / AUTONOMICA / LOCAL
- Money by `instrumento`, using `ayuda_equivalente`

*Note 2026-09-23 (P7): built as `v_metrica_composicion` for `tipo_entidad` (only grants whose
NIF has an `entidad` row; the rest is `beneficiario sin fila en entidad` in `v_cobertura`),
`nivel1`, `instrumento` (`ayuda_equivalente`) and `dominio_politica` (contracts,
`importe_adjudicacion`). **Money by `finalidad` is not computable**: `concesion` has no such
column (S8 §4.2); the reporter prints it as a `no computable:` line, never as zero.*

## Award route — grants

Direct-award share by level. **Blocked on [03](03-clasificacion.md)**: without a labelled set, nothing is published.

*Note 2026-09-23 (P7): still blocked on P4/P5; not built, and named by a `no computable:` line
in `comandos/metricas.py`.*

*Note 2026-09-25 (P5b): built: `v_metrica_ruta` (`0027`), printed by `metricas` as a bracket per `nivel1` with `regex-v1`'s held-out error beneath, computed at runtime; the unclassified are `v_cobertura`'s `convocatoria sin ruta clasificada` and its money. The `no computable:` line is gone. It is never shown as a single direct-award share (the owner, `PROGRESS.md` §35).*

*Note 2026-09-28 (P5c): beneath the bracket, `metricas` prints `regex-v1`'s held-out error once per month, January then February, each with its own floor line; the two months are never summed (`PROGRESS.md` §39).*

## Contracts — BOE

- **Procedure mix**. Sample: 52% Abierto, 23% Abierto simplificado, 3% Negociado con publicidad. *Negociado sin publicidad* is a named risk indicator in CNMC guidance and the EU anti-corruption literature
- **Deserted-lot rate per body**: procurement that failed to attract a bidder. `BOE-B-2026-24087` announced 22 lots and awarded 13
- **Cross-ledger entity overlap**: 10% of sampled awardees also received grants. Eurostar Mediagroup S.L. holds a state contract and EUR 632k in grants

*Note 2026-09-23 (P7): procedure mix and deserted lots are **not computable** from
`contrato`, which stores neither the procedure nor unawarded lots (S8 §4.2); both are
`no computable:` lines. Cross-ledger overlap is built as `v_metrica_solapamiento`, one row
per NIF in both ledgers with `euros_contratos` and `euros_concesiones` as two columns,
**never summed**. January 2025 plus one BOE day: **0 of 7** awardee NIFs overlap.*

*Note 2026-09-25 (S6b): procedure mix is built as `v_metrica_procedimiento`: one row per `procedimiento_codigo` including the NULL one, `anuncios` and `lotes` (never "contratos"), `euros` and `euros_sin_clave`, no share column; its companion is `v_cobertura`'s `lote sin procedimiento`. The mix shows which procedure was used, never why: lawful grounds for *negociado sin publicidad* exist, and no view renders a verdict. Deserted lots stay `no computable:`.*

*Note 2026-10-20 (A2b and A3b, `0039`, PROGRESS §71): the CPV and the SME mark are served on the
pages, and the chat does not see them (fingerprint `27f0f04ff1fd`). `v_metrica_cpv` has one row per
code as the BOE published it (49 on 5433), with `anuncios` (distinct announcements), `lotes` and
`euros` (the money of the lots whose announcement lists the code), the shape of
`v_metrica_procedimiento`. An announcement with several codes counts under each, so these columns
do not add across rows; the one-per-lot totals are the procedure mix's, and `metricas` says so in
`AVISO_CPV`. No pair, because a share of one code over all lots would invite a sum to 100%.
`v_metrica_pyme` has one row per buyer with `contratos` (awards) and `contratos_pyme`, `lotes` and
`lotes_pyme` (lots whose every awardee is marked), `euros` (each lot once), `euros_lotes_pyme` and
`euros_lotes_mixtos` (lots with some awardees marked and some not; their money is neither SME nor
non-SME); its pairs are `pyme`, `lotes_pyme`, `euros_pyme` and `mixtos`. `NULL` is never read as
"not an SME": the BOE prints «El adjudicatario es una PYME.» for some awardees and no negative for
the rest, so an unmarked award comes from an announcement that says nothing (`AVISO_PYME`).
`importe_adjudicacion` is never summed over rows, since a shared lot repeats it per awardee. The
companions are `lote sin CPV legible` and `adjudicatario sin marca PYME`, kept in
`v_cobertura_paginas` and not in `v_cobertura` (a new figure there moves the chat's fingerprint,
and no metric view may define a coverage figure); `metricas` prints each after its own block.
On 5433: `v_metrica_pyme` has 185 buyers, 882 of 1,648 awards marked and 845 of 1,541 lots with
every awardee marked, and the companions read 0/1,541 and 766/1,648. The guard against a change in
the BOE's wording is not built (`pendientes.md` A3, DA3b-3 of the
[design](../2026-10-19-unidad-a2b-a3b-paginas-design.md)).*

## Data quality, published as first-class numbers

Quarantine rate · unattributed share · `sin_clasificar` share · `sin_determinar` share · soft-flag rate (`ayuda_equivalente > importe`) · per-day discard counts · reconciliation delta against `grandesbeneficiarios`.

*Note 2026-09-23 (P7): the companions come from `v_cobertura` and no other query (no
`v_metrica_*` view defines a coverage figure, per the text test), and `comandos/metricas.py` prints
that libro's `v_cobertura` rows after every metric.*

**The reconciliation delta is a delta on `ayuda_equivalente`, and it is never publishable
without its coverage.** Measured 2026-09-13 (`../ingestion/06-validation.md`
§"Reconciling by the wrong column"): `ayudaETotal` matches the sum of `ayudaEquivalente`
in 19 of 19 (entity, year) cells and the sum of `importe` in only 17 of 19, so a delta
computed on `importe` would report a spread of small, patternless discrepancies and look
like source noise. Its denominator is measured too: of the **32,934** rows
`grandesbeneficiarios` holds for `ejercicio=2025`, **32,665 (99.18%)** can be crossed by
NIF, carrying **99.00% of the money**; the other 269 rows are **€387,541,216.28**. A
reconciliation metric renders as "N of 32,934 entities, €X of €38,638,483,597.36, and here
is what did not cross"; never as a bare delta, and never as "they reconcile".

## Removed by decision 16

**Single-bidder rate** (measured 33.1%), the **10x spread across ministries** (Sanidad 64.7% down to Interior 6.1%), **PYME participation**, and **award-vs-lowest-offer spread**.

These were the strongest findings in the contracts corpus and BDNS cannot supply them. They are listed here so the absence reads as a recorded decision. Restoring them means storing `numero_ofertas_recibidas` and `numero_ofertas_pymes`: two integers per lot, no bidder identities.

## The caveat that must accompany any priorities chart

**Record counts are not euros, and grants are not spending.**

Sampling 2026-09-01..11 by amount: cultura 736 grants / EUR 33.7M · servicios sociales 820 / EUR 12.8M · educación 238 / EUR 9.0M · **sanidad 25 / EUR 672k · defensa 0**.

Health and defence barely appear because they are funded through budgets and contracts, not subsidies. Any "government priorities" figure drawn from grants alone is systematically wrong in a known direction, and must say so where it is displayed.

*Note 2026-09-23 (P7): this caveat is now the constant `AVISO_PRIORIDADES` in
`comandos/metricas.py`, printed between the header of `v_metrica_composicion` and its rows
(a test asserts it precedes them):*

> AVISO: contar registros no es contar euros, y una subvención no es gasto.
> Sanidad y defensa se financian por presupuesto y por contratos, no por
> subvenciones: un gráfico de prioridades hecho sólo con subvenciones se
> equivoca en una dirección conocida, y tiene que decirlo donde se muestre.

## The `comandos/metricas.py` report

This section holds the cases and the reasons of `comandos/metricas.py`, the read-only command
that prints the `v_metrica_*` views. The module's docstrings state each rule in one line and
point here. Where this page or a design already tells a rule, this section links to it and does
not repeat it.

### What the command refuses

`metricas` applies no migration. Applying one freezes its checksum, comments included, for
good, and that step belongs to the owner, not to someone who only wants to read a metric.

The command exits 0, except in these cases, where it exits 2:

1. The arguments are not a period: a malformed month, an inverted period, or more than two
   arguments. It prints the reason and the usage before it measures anything and before it
   connects.
2. One of the two packaged test sets cannot be loaded or measured (see «The award-route
   bracket» below).
3. The schema is half there, and the command names what is missing. A base without `0035`
   names the three contracts views of that migration. A base without `0039` names its two
   views together with `v_cobertura_paginas`
   ([A2b/A3b design, DAb-5](../2026-10-19-unidad-a2b-a3b-paginas-design.md)).
4. A period is asked for on a base without `0036`. The command names that migration, because
   the companions of such a base would be of everything loaded. On that base no companion
   carries the period's mark (`cobertura.exigir_el_periodo`).

### The period block

Before the first metric the report always prints the block `## periodo: …`, with or without a
period (the A8 note at the top of this page,
[A8 design, DA8-4](../2026-10-16-unidad-a8-periodo-design.md)). It holds three things:

1. The months requested, or `todo lo cargado` when none were.
2. How each ledger is dated.
3. What the data say, from the rows of `v_cobertura` of `FIGURAS_DE_PERIODO`: which BDNS
   months were swept and which BOE days have a sumario.

A requested month with no data in one ledger (no swept window, or no day with a sumario) is
printed in that ledger saying so, and is never left out. Consecutive months with no data go on
a single line with their count (`cobertura.lineas_periodo`).

### Reading in one transaction

With a period, the fourteen views, `v_cobertura` and `v_cobertura_paginas` read it from
`SET LOCAL boe.periodo_desde` and `boe.periodo_hasta` (`0033`, `0036`, `0039`). `leer_metricas`
sets both in the same transaction as every read (`lectura.leer_varias`,
[A8 design, DA8-5](../2026-10-16-unidad-a8-periodo-design.md)), for two reasons:

- A `SET LOCAL` setting dies with its transaction. A view read in another transaction would come
  out of everything loaded, under the header of one month.
- One snapshot for everything makes the metrics, their companions and the period describe the
  same data.

Checking the tables is enough. The three views of `0035` read `v_periodo` (`0033`) and the
columns of `0029`, so a base that has them also has those two migrations. On a base that lacks
them, the command names each view with its own migration (`migraciones.MIGRACION_DE_RELACION`).

Since `0048` (O-28, [design](../2026-12-27-cifras-guardadas-design.md)) the web's `/metricas` and
`/cobertura` read stored figures when the request gives no period: `leer_metricas` and `leer_cobertura`
with `guardadas=True` take `mv_<x>` in place of `v_<x>`, companions and period read included. With a
period they read the live views, since a stored copy cannot follow the two settings. The `metricas` and
`cobertura` commands and the chat always read live. `pg_restore` refreshes the `mv_` views from the
restored rows. On 5433 they keep the figures of the day `0048` is applied, and nothing reads them there.

### Each view's block

Each view prints as a block `## <vista> [<libro>] (N filas)`, where N is the true row count.
Then come one line with the column names (except for `v_metrica_ruta`, which carries its own
header) and at most `MAXIMO_FILAS` rows. A last line names the rest, `… y M filas más`.

Right after the rows come that libro's companions, from the same loop step, as the opening note
of this page says. They are the rows of `v_cobertura` with `ventana IS NULL`, in the form of
`comandos/cobertura.py`. Under a period they split into two blocks, as the A8b note at the top of
this page says.

The companions of `v_cobertura_paginas` (`0039`) print only in their own view's block (see the
[contracts section](#contracts--boe) above), after those of `v_cobertura` and under the same header
(`COMPANERAS_PROPIAS`). The twelve older views print the same as without them
([A2b/A3b design, DAb-2](../2026-10-19-unidad-a2b-a3b-paginas-design.md)).

The three contracts views of `0035` (the buyer's top 3, the awardee's dependency, and the
buyer→awardee pairs) go after `v_metrica_concentracion_organo`. The chat does not see them (the A5
note in the [concentration section](#concentration--both-ledgers) above); the report and the `/metricas` page do. The
two views of `0039` (the announcement's CPV and the SME mark of each award) go after
`v_metrica_procedimiento` ([A2b/A3b design, DAb-3](../2026-10-19-unidad-a2b-a3b-paginas-design.md)),
and the chat does not see them either (the A2b and A3b note in the
[contracts section](#contracts--boe) above, and the design's opening).

### Shares, warnings and absences

Shares are pairs and `hhi` has no pair form, as the opening note of this page says. The report
prints `hhi` as it is. It
prints a share as `top1 = euros_top1/euros = %`, never as a bare percentage, and
`db.entidades.Cuota` is the only definition of the ratio.

`AVISOS` puts each warning between its view's header and its rows: `AVISO_PRIORIDADES` on
`v_metrica_composicion` (the last section of this page), `AVISO_CPV` (the CPV rows do not add up
across rows) and `AVISO_PYME` (without the mark does not mean "not an SME"), both told in the
A2b and A3b note in the [contracts section](#contracts--boe) above.

`NO_COMPUTABLES` closes the report: what is missing is named and never printed as zero
([P7 design, §1.6 and §5](../2026-09-23-unidad-p7-metricas-design.md)). After it the command
prints `ETIQUETA_COMPROMISOS` (the figures are commitments, not payments). That label is not part
of `lineas_informe`: the `/metricas` page carries it from `base.html`, and with both it would
appear twice.

### The award-route bracket

The P5b and P5c notes in the [award-route section](#award-route--grants) above tell the bracket and the two months'
errors beneath it, never summed. The rest:

- Per `nivel1`, the four routes stand side by side in pairs `n/N` and `e/E`, R5 and R6 under the
  direct one, with no percentage
  ([P5b design, DP5b-8 and DP5b-9](../2026-09-25-unidad-p5b-ruta-design.md)).
- The two test sets are January's and February's (`cargar_prueba` and `cargar_prueba_febrero`).
  They are never summed because they come from different populations and quotas
  ([P5c design, §2.6](../2026-09-28-unidad-p5c-prueba-febrero-design.md)). Each block names its
  month and who labelled it, read from its own rows, and decides its own floor line.
- Both errors are computed before connecting. If either file fails, the command exits 2 without
  printing anything and names that file.
- When `VERSION` is not the version the test set measured (`VERSION_DE_LA_PRUEBA`), a single line
  says so, with no error and no bracket.
