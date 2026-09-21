# Unit S5 — The `convocante` payer dimension. Design, 2026-09-22

The BDNS payer, normalised. `(nivel1, nivel2, nivel3)` as a natural key, the raw triple
retained, `codigo_invente` where present. What `entidad` (unit 5) is to the *recipient*
side of `concesion`, this is to the *payer* side — with one difference that turns out to
decide most of the design: the recipient has a published key and the payer has none.

**Zero live requests were spent on this document.** Every figure comes from the dev
Postgres on port 5433 (January 2025, loaded 2026-09-15, `PROGRESS.md` §16), from
`tests/fixtures/concesiones_2026-09-03.json`, or from a prior measurement cited with its
date and its denominator. Every query is reproduced in §8. **No migration was applied and
nothing was written** — `0009`–`0011` are still unapplied on that database and this
document left them so.

Implements [`storage/IMPLEMENTATION-ORDER.md`](storage/IMPLEMENTATION-ORDER.md) §S5.
Model: [`storage/01-model.md`](storage/01-model.md) §"Payer dimensions — two,
unjoinable". The deferral this unit collects:
[`migraciones/0007_l1_concesiones.sql`](../../../migraciones/0007_l1_concesiones.sql)
comment (d), which says `0007` stores the raw triple only, names the grafía-splitting
risk, and hands the normalised key to S5 by name.

---

## 1. What the payer population actually is

### 1.1 The population, measured 2026-09-22

Two populations, kept apart because their denominators differ and mixing them would
misstate both.

| | dev DB, January 2025 | fixture `concesiones_2026-09-03.json` |
|---|---:|---:|
| rows in scope | **41,170** current `concesion` rows | **291** organisation rows of 600 received |
| distinct **raw** `(nivel1, nivel2, nivel3)` | **421** | **48** |
| `nivel1` distinct values | **4** | **4** |
| rows with `nivel2 IS NULL` | **0** | **0** |
| rows with `nivel3 IS NULL` | **251 (0.610%)** | **5 (1.718%)** |
| distinct triples with `nivel3 IS NULL` | **12 of 421 (2.85%)** | — |
| rows with `codigo_invente IS NULL` | **26,575 of 41,170 (64.55%)** | **199 of 291 (68.38%)** |
| distinct triples carrying a `codigo_invente` | **66 of 421 (15.68%)** | — |

`nivel1` is the same closed four-value set in both: `ESTADO`, `AUTONOMICA`, `LOCAL`,
`OTROS`. Their shares of the 41,170 January rows and of the €733,729,335.83 of
`ayuda_equivalente` those rows carry (0 rows have a null `ayuda_equivalente`):

| `nivel1` | rows | distinct `(nivel2, nivel3)` | `ayuda_equivalente` |
|---|---:|---:|---:|
| `ESTADO` | 24,032 | 23 | €294,316,746.12 |
| `AUTONOMICA` | 11,243 | 112 | €220,368,356.29 |
| `LOCAL` | 5,644 | **274** | €215,233,494.02 |
| `OTROS` | 251 | 12 | €3,810,739.40 |

The shape worth noticing: **`ESTADO` is 58.4% of the rows and 3.1% of the payers**;
`LOCAL` is 13.7% of the rows and 65.1% of the payers. A dimension sized off the row
counts would be sized for the wrong table.

The 68.38% null share on the fixture is the figure
`migraciones/0007_l1_concesiones.sql` states in its population note (199/291), re-derived
here rather than quoted. The corpus figure on record — **67.8%**,
[`ingestion/05-scope-rules.md`](ingestion/05-scope-rules.md) line 27, a 12-day 2025 corpus
— is a **third population** and is cited here only because it lands near the other two.
It is never substituted for them.

### 1.2 The measurement that decides the unit: normalisation merges nothing

`0007`'s comment (d) hands S5 a named risk — *"partir un organismo en dos variantes de
grafía"*. The obvious way to design for it is to pick an aggressive normaliser. The
population says otherwise.

Distinct-count of the raw triple over the 41,170 current rows, under each candidate,
cumulatively:

| normalisation | distinct triples |
|---|---:|
| none (raw) | **421** |
| + collapse internal whitespace, strip edges | **421** |
| + case-fold | **421** |
| + strip accents | **421** |
| + strip all punctuation | **421** |
| + strip **all** spaces and punctuation (deliberately too aggressive) | **421** |

Zero collapse at every rung, including a rung nobody would ship. Run per component
rather than per triple — a more sensitive instrument, because a merge inside `nivel3`
can be masked by a difference in `nivel2` — it is the same answer: **406 distinct
`nivel3` values stay 406** through whitespace, case, accents, punctuation-to-space and
re-spacing; **305 distinct `nivel2` values stay 305**.

Why: the source is already canonical on these fields. Of the 1,251 non-null level strings
in the 421 distinct triples, **0 have leading or trailing whitespace**, **0 contain a
lowercase letter**, **0 contain a control character**, and only **3 contain a double
space**. 336 carry an accent and 235 carry punctuation, but both consistently.

**So the measured value of normalising this population is zero, and that is the finding,
not a reason to skip it.** Normalisation here is insurance against a variant that has not
arrived, on a source that states its data is *"de naturaleza dinámica … sometidos a
correcciones"* ([`storage/05-versionado.md`](storage/05-versionado.md)). What it changes
is the *price of the insurance*, and §3 buys the cheapest policy that still covers the
named risk.

### 1.3 What an aggressive normaliser would cost, on the same data

The rungs above merged nothing, so their benefit is measured at zero. Their cost is not
hypothetical, because the corpus contains the shapes that make them dangerous:

- **15 of the 406 `nivel3` values contain `/`**, and they are bilingual double names:
  `ALICANTE/ALACANT`, `AGURAIN/SALVATIERRA`, `ALTSASU/ALSASUA`. Replacing punctuation
  with a space turns one municipality into a two-word string whose halves are each a
  real, different place name. Nothing collides today; the string stops being the
  municipality's own name.
- **53 of the 406 contain `", "`**, and the shape is two different things at once:
  `DEPARTAMENT D'AGRICULTURA, RAMADERIA, PESCA I ALIMENTACIÓ` is a list, `ÁLAMO, EL` is
  an inverted article. **0 of the 53 have an inverted twin anywhere in the corpus** — so
  a comma-reordering rule would have no measured population to fix, and 53 strings to
  damage.
- Accent-stripping merged **0 of 406**. Its cost today is only that it makes
  `nivel3` unreadable in the key; its risk is that Spanish place names distinguished by
  an accent exist and this corpus is one month of one year.

**Every rung beyond whitespace-and-case has a measured benefit of exactly zero on both
populations, and a demonstrable failure mode on strings that are in the corpus now.**

### 1.4 `codigo_invente` is a function of the triple, not an independent field

The thing that would have made `codigo_invente` hard is if two rows sharing a payer
disagreed about it. Measured on both populations, under the recommended normalisation of
§3:

| | dev DB, January 2025 | fixture |
|---|---:|---:|
| normalised triples | 421 | 48 |
| ...with **two different non-null** `codigo_invente` | **0** | **0** |
| ...with a `codigo_invente` on some rows and null on others | **0** | **0** |
| ...with `codigo_invente` null on **every** row | **355 (84.32%)** | — |

It is all-or-nothing per payer: 66 triples have it on every row, 355 on none. So
`codigo_invente` can live on `convocante` as a plain nullable column with no arbitration
rule — **and the code must still refuse rather than arbitrate when it one day disagrees**
(§4.4). 0 of 421 is a measurement, not a guarantee; it is also exactly the kind of
quantity that is 0 until the month it is 1.

### 1.5 The nullable levels, and why the key is a key

- **`nivel2` is nullable in `0007` and null in 0 of 41,170 rows and 0 of 291 fixture
  rows.** The key function must handle it; the population cannot test it. §5 says so.
- **`nivel3` is null in 12 of 421 triples.** Those 12 fall under 12 distinct
  `(nivel1, nivel2)` pairs, and **0 of those pairs also has a sibling triple with a
  non-null `nivel3`**. So today no `(n1, n2, NULL)` competes with an `(n1, n2, 'algo')`
  — the null is "this payer has no third level", not "this row lost its third level".
  That is the reading `0007`'s CHECK already assumes (`nivel3 IS NULL OR nivel3 <> ''`),
  and §3.2 keeps the two representations distinguishable rather than betting on it.
- **`nivel3` alone is not the payer.** 406 distinct `nivel3` values produce 421 distinct
  `(nivel2, nivel3)` pairs, so at least 15 third-level names are reused under different
  second levels. The triple is load-bearing; the leaf is not a key.

---

## 2. Derived and recomputable, not versioned

**Decision: `convocante` follows `entidad` exactly — a `GROUP BY` over current
`concesion`, maintained by upsert, never `DELETE`d, never `TRUNCATE`d, no network, not
versioned.** It carries no `content_hash`, no `valid_from`, no `valid_to`.

The argument is [`storage/05-versionado.md`](storage/05-versionado.md)'s own, read
forwards. Versioning exists there for one reason: BDNS corrects records in place and
publishes no modification timestamp, so a content hash is the only way to see a
correction, and the superseded version needs somewhere to go. Both halves are properties
of **a source record**. A `convocante` row is not a source record: it is an aggregate of
the `concesion` rows that are current *right now*, and every correction it could ever
reflect is already a version in `concesion`.

Three consequences, stated because each is a thing someone would otherwise build:

1. **Versioning it would store the same history twice, in two tables that can disagree.**
   A payer's name changing in the source produces a new `concesion` version — already
   dated, already hashed, already reversible. A second dated copy in `convocante` adds no
   fact and creates a way for the two to drift.
2. **A tombstone would be meaningless here.** `05-versionado.md`'s tombstone records
   *"the source stopped publishing this record"*. A payer does not disappear from BDNS;
   it stops appearing in the current rows of `concesion`, which is already visible as
   that payer's count falling to zero. `entidad` keeps such a row with its counts at
   zero and this does the same.
3. **Because it is recomputable, the normaliser of §3 is cheap to change later.** Drop
   the table's contents — by recompute, not by `DELETE` — and re-run. That is true
   *until* something downstream cites `convocante.id`. §6 makes that the boundary.

What is deliberately taken from `db/entidades.py` rather than re-invented: the advisory
transaction lock that serialises projections, the `UMBRAL_MERMA` shrink guard, the empty
result being an error with no flag to skip it, and every tie broken in Python by code-point
order and never by `ORDER BY`. Those are `entidad`'s, already mutation-tested, and a second
projection that reasons about them again is a second chance to get them wrong.

**Where it differs from `entidad`, and why.** `entidad` keys on something the source
published (`nif`, else `idPersona`) and is forbidden from matching by name resemblance —
`03-entidades.md` is explicit: *"las grafías no se emparejan nunca por parecido ni
normalizando: la clave es exacta"*. `convocante` has **no published key at all**, so its
key must be derived from the published strings. That is not a relaxation of decision 2's
ban on name matching: decision 2 forbids deciding that two *different* strings mean the
same *entity*. §3's normaliser decides that two strings differing only in whitespace and
letter case are the *same string*. It never compares two payers to each other, it never
uses a distance or a threshold, and it is a total function of one triple. The test that
keeps it honest is §5's: a normaliser is only allowed to merge what it can be shown to
merge, and today it merges nothing.

---

## 3. The key

### 3.1 The normaliser

**Decision: a new pure function in `dominio/`, and the weakest one that still covers the
named risk.**

```
clave_convocante(nivel1, nivel2, nivel3) -> (str, str | None, str | None)
    per level:  " ".join(valor.split()).casefold()
    None and the empty string both map to None
```

Whitespace collapse and `casefold`. **No accent stripping, no punctuation stripping, no
comma reordering, no token sorting** — §1.3 measures each of those at zero benefit on
both populations and shows the strings they would damage.

Reuse of what exists was checked and rejected, both ways:

- **`dominio/canonico.py` does not fit.** It is JSON serialisation and sha256 for content
  hashing — a different concept, and `AGENTS.md` makes each `dominio/` module *"the only
  definition of its concept"*. Adding a text normaliser there would put two concepts in
  one leaf.
- **`dominio/nif.py` does not fit** — it normalises a NIF, a different alphabet and a
  different rule.
- **`parseo/concesiones.py::_normalizar_instrumento` is already exactly this function**:
  `" ".join(descripcion.split()).casefold()`, written for exactly this failure — a free
  text source field that would otherwise split one thing into two spellings. That is
  strong corroboration for the shape and it is **not importable**: `dominio/` may not
  depend on `parseo/`, and the dependency the other way would put a payer concern in the
  parser. The duplication is named here rather than hidden; folding the two into one
  `dominio/` definition is a reversible cleanup (§6, R4) and not this unit's job.

So: **`src/boe_agent/dominio/convocante.py`**, stdlib only, no imports beyond the
standard library, one concept.

### 3.2 The representation of the key in Postgres, with the nulls

`(nivel1, nivel2, nivel3)` is the natural key and two of its three columns are nullable.
A plain `UNIQUE (nivel1, nivel2, nivel3)` does **not** enforce it: in Postgres, nulls are
distinct by default, so the 12 measured `(n1, n2, NULL)` payers could each be inserted
twice and the constraint would allow it — silently, on the exact rows §1.5 says are
already the fragile ones.

Three candidates, one chosen:

| | verdict |
|---|---|
| `UNIQUE NULLS NOT DISTINCT (nivel1, nivel2, nivel3)` | Works (Postgres 15+; the dev DB is 16.15 and the test image is `postgres:16-alpine`). **Rejected**: it pins a minimum server version inside a frozen migration for a problem the house already solved another way, and it leaves the projector free to compute the tuple differently from whatever else reads it. |
| A sentinel string (`nivel3 = ''` for "no third level") | **Rejected outright.** `0007` already forbids it — `concesion_nivel3_no_vacio` — for the reason its comment gives: two rows of the same body, one with `''` and one with `NULL`, become two payers. Encoding absence as a value re-creates in `convocante` the bug `0007` refused. |
| A **generated** `clave` column, `UNIQUE` | **Chosen.** |

```sql
clave text GENERATED ALWAYS AS (
  nivel1 || E'\x1F' ||
  coalesce(nivel2, E'\x1E') || E'\x1F' ||
  coalesce(nivel3, E'\x1E')
) STORED
```

This is `entidad.clave`'s pattern, and it is chosen for `entidad`'s recorded reasons
(`migraciones/0008_entidades.sql`), which transfer unchanged:

- **The database computes it, so no `INSERT` can disagree with it.** The question *"what
  if a second projector builds the key differently?"* stops being askable.
- **It gives `ON CONFLICT` a single column to arbitrate on**, which an upsert needs and a
  three-column key with nulls cannot provide.
- **Absence and presence stay different.** `E'\x1E'` (record separator) marks "this level
  was not published"; it is not a value any level can hold, and a CHECK proves it:
  `nivel1/2/3` must not contain `\x1F` or `\x1E`. Measured: **0 of the 1,251 non-null
  level strings in the corpus contain any control character**, so the CHECK is a guard,
  not a filter.
- It is version-independent — no Postgres 15 floor in a file that can never be edited.

The `raw` side keeps its own table (§3.3), so the generated key never has to encode a
spelling.

### 3.3 The grain: two tables, mirroring `entidad` / `entidad_nombre`

`01-model.md` sketches `convocante` with a single `nivel3_raw` column. That does not hold
once the key is normalised on **three** levels: the raw triple is a triple, and one
`convocante` can have many of them the day a spelling drifts — which is the entire reason
the unit exists.

```
convocante                       -- the payer, one row per normalised triple
  id              bigserial PK
  clave           text UNIQUE  GENERATED (see 3.2)
  nivel1          text NOT NULL   normalised
  nivel2          text            normalised, nullable
  nivel3          text            normalised, nullable
  codigo_invente  text            nullable - 84.32% of payers have none (§1.4)
  concesiones_vigentes  int NOT NULL
  ayuda_equivalente_vigente numeric NOT NULL
  grafias         int NOT NULL

convocante_grafia                -- every observed raw triple
  convocante_id   bigint -> convocante(id)
  nivel1_raw      text NOT NULL
  nivel2_raw      text            nullable
  nivel3_raw      text            nullable
  clave_grafia    text  GENERATED, same encoding as 3.2, over the RAW values
  veces           int NOT NULL
  PRIMARY KEY (convocante_id, clave_grafia)
```

Why the child table earns its place, in one sentence each:

- **It is what `01-model.md` and `05-scope-rules.md` mean by "raw string retained"**, done
  for all three levels instead of one.
- **It makes the join from `concesion` an exact string equality** and never a
  normalisation evaluated in SQL. A query joins `concesion.(nivel1, nivel2, nivel3)` to
  `convocante_grafia` on the raw values, exactly as published. **No copy of the
  normaliser is ever written in SQL** — which is the failure `entidad.clave` avoids, one
  level up.
- **It is the instrument that would prove a merge happened.** A `convocante` with
  `grafias > 1` is, by construction, the moment BDNS started spelling a payer two ways.
  Today that count is **421 payers with exactly 1 grafía each** — so the instrument
  reads zero, and it reads zero for a reason that is checkable rather than assumed.
- It mirrors `entidad_nombre`, including `veces`, so nobody has to learn a second shape.

**`convocante_grafia` has a declared foreign key to `convocante`, and that is not a
contradiction of §4.** The FK `01-model.md` forbids is the one from the **ledger** to a
**derived** table, because it inverts the write order. Here both tables are derived, are
written by one function inside one transaction, and neither is a precondition of L1.
`entidad_nombre` references `entidad(clave)` for the same reason.

---

## 4. `concesion` is not touched

**Decision: no column is added to `concesion`, and there is no FK in either direction.**

`01-model.md`'s block on the `-> entidad` arrows is the argument, and it applies to the
payer with one extra term:

1. **A FK inverts the write order.** `concesiones_versionadas.guardar_concesiones` writes
   L1 knowing nothing about payers. With `concesion.convocante_id` NOT NULL REFERENCES
   `convocante`, L1 would stop being writable until a table **derived from L1** had been
   populated. The measured precedent is in `0008`'s header: adding `UNIQUE (nif)` and the
   FK to `entidad` took `pytest -m db` from 506 green to 111 failures.
2. **The same is true of a nullable `convocante_id` backfilled by the projection**, and
   worse: a derived process would be issuing `UPDATE`s against **L1**, 41,170 of them per
   January, on an append-only store whose whole contract is that an unchanged record
   issues zero SQL.
3. **`0007` is frozen anyway.** It has been applied to the dev database. Adding the column
   would need `0013`, and the column would still be the wrong idea.

What replaces it is a test, as it did for `entidad`: **after projecting, every current
`concesion` row's raw triple has a row in `convocante_grafia`.** That is 100% by
construction — the projection's input population *is* the current rows of `concesion` —
and §5 states how that is turned into something that can fail.

### 4.4 Where the recompute lives

**Decision: a tenth entry point, `python -m boe_agent.comandos.convocantes`, with
`AGENTS.md` updated in the same task.** Recommended over folding it into
`comandos.entidades`.

`AGENTS.md` pins the count at nine and `tests/apoyo/test_puntos_de_entrada.py` reads the
word out of `AGENTS.md` and compares it to a `grep` over `src/` — so a tenth is allowed
and is **red until `AGENTS.md` says `Ten`**. (Its `NUMEROS` map already contains `ten`,
so no test change is needed; the word is.) `arquitectura.md` line 34 says *"nine of
them"* and must move in the same commit or it becomes the second copy of a number that
`AGENTS.md` has changed — the failure mode this repository has recorded twice
(`00-decisions.md` §16, `05-scope-rules.md`).

Folding it into `comandos.entidades` was considered and rejected on three grounds:

- **`AGENTS.md` says one entry point per unit**, and S5 is a unit.
- **It would make a command named for one dimension silently maintain another.** An
  operator reading `entidades` in a runbook has no way to know the payer dimension rides
  along, and the printed report would have to carry two dimensions' quotas at once.
- **It fuses two failure domains.** `entidad`'s shrink guard aborting would leave the
  payer dimension unrecomputed for a reason with nothing to do with payers, and vice
  versa. Each dimension's guard should stop its own projection and nothing else.

The cost of the tenth entry point is one line in `AGENTS.md`, one in `arquitectura.md`,
and the fact that "nine" appears in this project's prose in places a grep for the digit
will not find. It is paid once.

---

## 5. Done when — falsifiable, each with its mutation

Every criterion is a query or a test that can go red, and each names the mutation that
must make it go red. A criterion whose mutation has not been run is not a criterion.

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| **C1** | **Coverage is 100% and is published with its denominator.** After a recompute, `SELECT count(*) FROM concesion c WHERE c.valid_to IS NULL AND NOT EXISTS (SELECT 1 FROM convocante_grafia g WHERE g.nivel1_raw = c.nivel1 AND g.nivel2_raw IS NOT DISTINCT FROM c.nivel2 AND g.nivel3_raw IS NOT DISTINCT FROM c.nivel3)` returns **0**, and the command prints `41170/41170 [concesiones vigentes]`. | Make the projection's `SELECT` add `AND nivel3 IS NOT NULL`. 251 of 41,170 rows become orphans and C1 fails. **The `IS NOT DISTINCT FROM` is load-bearing** — *this cell said it was load-bearing for the opposite reason until 2026-09-22; see below.* |
| **C2** | **The key merges only what it can be shown to merge.** On the January population, the projection produces **exactly 421 `convocante` rows from 41,170 `concesion` rows**, and **421 rows in `convocante_grafia`, every one with `grafias = 1`**. | Add accent-stripping to `clave_convocante`. The count must still be 421 — and if a future population makes it move, C2 fails and the change is visible instead of silent. Second mutation: make the normaliser the identity function; C3 fails while C2 still passes, which is why both exist. |
| **C3** | **The normaliser does the one thing it claims.** `clave_convocante` maps `('ESTADO', 'X', '  A  B ')` and `('estado', 'x', 'a b')` to the same key, and maps `('ESTADO','X','ÁLAMO, EL')` and `('ESTADO','X','EL ALAMO')` to **different** keys. | Remove `.casefold()` → the first assertion fails. Add `unicodedata` accent stripping and punctuation removal → the second fails. |
| **C4** | **An absent level is not an empty level.** `clave_convocante('A', None, None)` and `clave_convocante('A', '', '')` produce the same key, and it is **different** from any key with a published level. `(n1, n2, NULL)` and `(n1, n2, 'X')` are two `convocante` rows. | Replace `coalesce(nivel3, E'\x1E')` with `coalesce(nivel3, '')` in `0012` → the last assertion fails, on a synthetic pair because the corpus has none (§1.5). |
| **C5** | **`codigo_invente` is never arbitrated.** Two current `concesion` rows with the same normalised triple and two different non-null `codigo_invente` raise `ConvocanteIncoherente` and **write nothing**. | Replace the raise with `max(...)`. The test must fail *and* the transaction must be shown to have written no rows — assert on the row count, not only on the exception. |
| **C6** | **Never `DELETE`, never `TRUNCATE`.** A payer whose rows leave the current set keeps its row with `concesiones_vigentes = 0` and its grafías intact. | Make the projection delete rows absent from the new aggregate → the retained-at-zero test fails. |
| **C7** | **A shrunken or empty dimension is refused entirely.** Below `UMBRAL_MERMA` of the previous current counts, `DimensionMenguada`; on an empty aggregate, `DimensionVacia`; neither has a flag to skip it. | Lower the threshold to `0.0` → the shrink test fails. Change the message to drop the population's name (`[convocantes vigentes]`) → the message test fails, per `pruebas.md`'s rule that the sentence the operator reads is mutated, not only the number. |
| **C8** | **Recomputing twice in a row writes no second version and changes no `id`.** Run, capture `(id, clave)` for all 421, run again, compare. | Make the upsert insert instead of `ON CONFLICT DO UPDATE` → the ids move and the test fails. |
| **C9** | **`AGENTS.md`'s entry-point count is the real one.** `tests/apoyo/test_puntos_de_entrada.py` passes with **ten**. | Revert `AGENTS.md` to `Nine` → that test fails. It is already written; it must be **observed failing** before `AGENTS.md` is edited, or the edit is untested. |
| **C10** | **The published quotas carry denominators.** The command prints, for each: numerator, denominator and population name. Payers with a `codigo_invente`: `66/421 [convocantes vigentes]`. Payers with more than one grafía: `0/421`. Rows covered: `41170/41170 [concesiones vigentes]`. | Delete the denominator from any line → its test fails. Swap `[convocantes vigentes]` for `[concesiones vigentes]` on the `codigo_invente` line → the population test fails, because 66/41170 and 66/421 are different claims. |

### C1's `IS NOT DISTINCT FROM`: right operator, wrong reason. Corrected 2026-09-22

**This section said, until the unit was built, that writing C1's coverage check with `=`
instead of `IS NOT DISTINCT FROM` would make it "pass vacuously on exactly the 12
null-`nivel3` payers", and that the mutation therefore had to be seen *not* to fail.
Executed, it does the opposite, and the plan's Task 3 mutation 2 carried the same error.**

The check is `count(*) FROM concesion c WHERE … NOT EXISTS (SELECT 1 FROM convocante_grafia g
WHERE … g.nivel3_raw = c.nivel3)`. With a null on either side, `g.nivel3_raw = c.nivel3` is
NULL, the inner `SELECT` matches nothing, `NOT EXISTS` is **true**, and the row is counted.
So over an **intact** projection the `=` form does not return 0: it returns the 251 January
rows whose `nivel3` is null and reports them as uncovered. It is a **false alarm on a whole
dimension**, not a blind spot.

The operator stands, for the opposite reason. `IS NOT DISTINCT FROM` is what makes
"this payer has no third level" join to itself; `=` makes the 12 null-`nivel3` payers
permanently unreachable and the gate permanently red. The mutation to run is therefore the
ordinary one — rewrite the check with `=` and watch it **fail** on an untouched projection —
and the finding to carry is that **the wrong operator here is loud, not silent**. Recorded
because the original claim was the more comfortable of the two: a reviewer who believed it
would have accepted an `=` in the coverage query on the grounds that it merely under-tests.

**C1 and C10's figures are January's and will move.** They are asserted against the
*projection's own input count*, never against the literal 41,170 — the literal appears in
this document and in the plan's expected output, not in an assertion.

---

## 6. Decisions

### Irreversible — take these before `0012` is first applied

Every command in this project applies pending migrations first, so **the first run of
`python -m boe_agent.comandos.convocantes` freezes `0012` forever**: the checksum covers
the whole file, comments included. `0007` and `0008` had two days of editability and then
were fixed at 21:32:43 (`PROGRESS.md` §16, lesson 9). These are the decisions that stop
being decisions at that moment.

- **DS5-1. The key representation** (§3.2) — generated `clave` with `\x1F`/`\x1E`, versus
  `UNIQUE NULLS NOT DISTINCT`. **Cost of the chosen side:** two control characters and a
  CHECK in a file nobody can edit; a reader has to be told what `\x1E` means. **Cost of
  the other side:** a Postgres 15 floor frozen into the schema, and an upsert that cannot
  arbitrate on one column. **Recommendation: the generated `clave`**, on `entidad`'s
  precedent.
- **DS5-2. The two-table grain** (§3.3) — `convocante` + `convocante_grafia`, versus
  `01-model.md`'s single table with one `nivel3_raw` column. **Cost of the chosen side:**
  a second table, and `01-model.md` must be amended to match. **Cost of the other side:**
  a payer can hold only one spelling, so the first real grafía drift either overwrites
  history or splits the payer — the exact risk `0007`(d) hands to this unit. **This is an
  owner decision only in that it edits the spec**; the measurement makes it one-sided.
  **Recommendation: two tables, and amend `01-model.md` in the same unit.**
- **DS5-3. Derived, not versioned** (§2). **Cost:** `convocante` has no history of its
  own; the question *"when did this payer's spelling change?"* is answerable only by
  querying `concesion`'s versions, which is more work at the query. **Cost of versioning
  instead:** the same history in two places that can drift, and a tombstone concept with
  no meaning here. **Recommendation: derived, like `entidad`.**
- **DS5-4. No `nivel1` CHECK on the four observed values.** `ESTADO`/`AUTONOMICA`/
  `LOCAL`/`OTROS` is the whole set on both populations. **Cost of adding the CHECK:** the
  day BDNS publishes a fifth, the projection aborts against a frozen file and the only
  remedy is a new migration. **Cost of not adding it:** a typo-shaped fifth value becomes
  a fifth payer branch silently. **Recommendation: no CHECK**, and instead publish the
  distinct `nivel1` count as a quota (§5 C10's shape), so a fifth value is *reported* on
  the first run that sees it. A closed set derived from one month is the mistake
  `00-decisions.md` §16 records in another form.
- **DS5-5. The tenth entry point** (§4.4). Irreversible only in that `AGENTS.md`'s
  architecture claim changes and a command name is a public surface.
  **Recommendation: take it**; folding into `comandos.entidades` costs a silently
  overloaded command and a fused failure domain.

### Reversible

- **R1. Whether `convocante` carries money and counts at all.** `ayuda_equivalente_vigente`
  is denormalised from `concesion` and recomputed every run. It makes the dimension
  self-describing and is one more thing to keep right. `entidad` carries counts, so the
  precedent is for it. Dropping it later is an `ALTER TABLE` in a new migration.
- **R2. The exact value of `UMBRAL_MERMA` for this projection.** `db/entidades.py` uses
  0.8 and says in its own comment that agreement with other modules' thresholds is
  coincidence, not policy. 421 payers is a much smaller population than 27,374 entities,
  so the same proportion is a much smaller absolute floor. Recommended: start at 0.8,
  and record the first real run's number.
- **R3. Whether `convocante_grafia` keeps `veces`.** Kept for symmetry with
  `entidad_nombre`; nothing in this unit reads it. It is the input a later
  "which spelling is preferred" rule would need, and it is free to compute.
- **R4. Folding `parseo._normalizar_instrumento` into `dominio/convocante.py`'s
  normaliser** (§3.1). They are the same three tokens of code for the same class of
  problem. Not done here: it touches the parser, and the parser's `fila_hash` is the
  thing unit 4 built to notice when the parser's output changes. A separate, small,
  reversible change with its own mutation.
- **R5. Whether the projection reads the aggregate in SQL or the rows in Python.**
  Recommended: `GROUP BY nivel1, nivel2, nivel3` in SQL (421 rows out of 41,170 in) and
  normalise those 421 in Python. Reversible; only performance and neither figure is large.

---

## 7. What this design cannot prove

- **Normalisation has never been observed to merge anything, on any population this
  project holds.** §1.2 is a null result over 41,170 rows of one month and 291 rows of
  one day. The function is insurance whose premium is measured and whose payout has never
  been claimed. If the year is backfilled and the count is still one grafía per payer, the
  honest conclusion is that BDNS canonicalises these fields upstream and the normaliser
  should be defended as cheap, not as effective.
- **`nivel2 IS NULL` has never been seen.** 0 of 41,170 and 0 of 291. `0007` permits it,
  so the key function must handle it, and every test of that path is therefore synthetic.
  A synthetic test of a path the source has never taken proves the code, not the data.
- **`codigo_invente` disagreeing within a payer has never been seen** (0 of 421, 0 of 48).
  C5 is a guard against something unmeasured, tested synthetically, and its threshold is
  "any disagreement at all" precisely because there is no distribution to calibrate on.
- **One month, one year.** January 2025 is the only month in a persistent database
  (`PROGRESS.md` §16) and the fixture is one day of 2026. `LOCAL` supplies 274 of 421
  payers on 13.7% of the rows; a month containing a large local-government call could
  change the payer count by a multiple without changing anything about the design, and
  nothing here predicts that number.
- **No `convocante` row has ever existed.** Every figure about the dimension is what the
  projection *would* produce, derived by running its aggregate query read-only against the
  dev database — not by running the projection, which does not exist.
- **The 100%-coverage claim is true by construction and therefore proves less than it
  sounds.** The projection's input is the current rows of `concesion`, so coverage cannot
  be anything but 100% unless the projection filters its own input. That is a real bug
  class — C1's mutation is exactly it — but coverage says nothing about whether the payer
  the row was grouped under is the right one.
- **Nothing here has been mutation-tested, because nothing here is code.** The mutations
  in §5 are specifications of mutations. `pruebas.md`'s rule stands: mutate the sentence
  the operator reads, not only the number in it.

---

## 8. Provenance

Everything below was measured on **2026-09-22**, with **zero live requests** and **zero
writes**. The dev Postgres on port 5433 (`docker exec … psql -U boe -d boe`, `SELECT`
only) reports `PostgreSQL 16.15`; its `migracion` table stops at `0008` and this document
applied nothing.

- **§1.1, §1.2, §1.3, §1.5, and the money table** — read-only `SELECT`s over
  `concesion WHERE valid_to IS NULL`, of the shape:

  ```sql
  -- distinct triples, and the collapse under each candidate normalisation
  WITH v AS (SELECT nivel1 n1, nivel2 n2, nivel3 n3 FROM concesion WHERE valid_to IS NULL),
       f AS (SELECT n1, n2, n3,
                    regexp_replace(btrim(n1), '\s+', ' ', 'g') w1,
                    regexp_replace(btrim(coalesce(n2,'')), '\s+', ' ', 'g') w2,
                    regexp_replace(btrim(coalesce(n3,'')), '\s+', ' ', 'g') w3
             FROM v)
  SELECT count(*), count(DISTINCT (n1,n2,n3)), count(DISTINCT (w1,w2,w3)),
         count(DISTINCT (lower(w1), lower(w2), lower(w3)))
  FROM f;
  ```

  with accents approximated by `translate(…, 'áéíóúüñàèìòâêôç', 'aeiouunaeiaeoc')` and
  punctuation by `regexp_replace(…, '[^a-z0-9 ]', '', 'g')`. The per-component runs
  applied the same ladder to `DISTINCT nivel3` and `DISTINCT nivel2` separately. The
  source-cleanliness counts (`0` edge whitespace, `3` double spaces, `0` lowercase, `0`
  control characters, `336` accented, `235` punctuated of `1,251`) come from
  `unnest(array[nivel1, nivel2, nivel3])` over the 421 distinct triples.
- **§1.4** — `GROUP BY` the normalised triple with
  `count(DISTINCT codigo_invente) > 1` and `count(codigo_invente) < count(*)`, over both
  populations.
- **The fixture column of §1.1 and §1.4** — a Python script over
  `tests/fixtures/concesiones_2026-09-03.json`, filtering to organisations with
  `dominio.mascara.contiene_mascara` (600 records → 291, matching the fixture's own
  declared `registros_organizacion: 291`), normalising with NFKD + whitespace collapse +
  casefold to make the collapse test strictly more aggressive than §3.1's recommendation.
- **§3.2's Postgres version** — `SELECT version()` on the dev database.
- **§4's 506 → 111 figure** — quoted from `migraciones/0008_entidades.sql`'s header, which
  states it with its own provenance. Not re-measured; it would require applying a schema
  change to the dev database, which this document is forbidden to do.
- **§1.1's 67.8%** — `ingestion/05-scope-rules.md` line 27, a 12-day 2025 corpus. A third
  population, cited as such.
- **§1.1's 199/291 = 68.38%** — re-derived from the fixture, not quoted; it agrees with
  `migraciones/0007_l1_concesiones.sql`'s population note to the digit.
- **§4.4's entry-point mechanics** — `AGENTS.md` line 66, `arquitectura.md` line 34, and
  `tests/apoyo/test_puntos_de_entrada.py` read today.

**One instrument of mine was nearly wrong, and it is recorded because it is the same
class as unit 9 §9's.** The first collapse measurement grouped on the *triple* only. A
triple-level null result is compatible with a component-level merge being masked by a
difference elsewhere in the triple, so "421 → 421" would have been reported as "nothing
merges" on an instrument that could not have seen it. The per-component re-run (406 → 406
for `nivel3`, 305 → 305 for `nivel2`) is the one §1.2 rests on. The failure mode would
have been the one this repository keeps finding: not a crash, a reassuring number.
