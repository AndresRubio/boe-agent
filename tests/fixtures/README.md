# Fixtures

Real answers from BDNS and BOE, frozen so that the suite runs without the network. The eight taxonomies (`purposes.json`, `instruments.json`, `activities.json`, `regions.json`, `beneficiary_types.json`, `objectives.json`, `regulations.json`, `sectors.json`) are verbatim lists of labels and hold nobody's data.

No natural person goes into git, from either source. A committed file is persistence and the repository can be made public. The rule about the stores is different for each source ([docs/scope-and-privacy.md](../../docs/scope-and-privacy.md)): BDNS keeps no masked person in any layer, BOE keeps every awardee in `l0_documents`. The rule about git has no exceptions for either.

## The grant files

The four are not interchangeable.

| file | population | what it is for |
|---|---|---|
| `grants_2026-09-03.json` | one whole day of BDNS, 600 records, 309 fabricated | paging, the person filter, parsing |
| `grants_nif_Q2866001G.json` | one entity under 133 spellings | one NIF resolves to one entity |
| `grants_nif_U02560001.json` | one UTE with 180 grants | the UTE flag |
| `organisations_2025-11-20.json` | the organisations of a dense day | the unattributed share |

`large_beneficiaries_2026-09-13.json` is the aggregate endpoint and has its own section below.

| code | what it is |
|---|---|
| `natural_person_guard.py` | the three cuts of the natural person guard, defined once |
| `capture_grant_populations.py` | captures and rebuilds the three population files |
| `capture_large_beneficiaries.py` | the same for the aggregate file |
| `capture_boe_days.py`, `boe_substitution.py` | the BOE capture and what it fabricates |
| `measure_boe_responses.py` | byte stability and light day shape of BOE |
| `sample_award_route.py` | draws the calls to be labelled |
| `test_*.py` | what each fixture claims, checked over the committed bytes |

The capture and measure scripts send requests to BDNS or BOE, so they are live in the sense of [docs/commands.md](../../docs/commands.md): only the owner runs them.

## `grants_2026-09-03.json`: partly synthetic on purpose

309 of its 600 records are fabricated. Do not put the real values back. The filter of natural persons cannot be shown to work unless its input holds records to drop, so each masked record was replaced by a fabricated one of the same shape.

| Field | In the 309 synthetic records |
|---|---|
| `beneficiario` | four mask shapes (`***7919** …`, `****1676* …`, `*****5838 …`, `**3757*** …`) with varied digits and an obviously false name (`PERSONA SINTETICA 001`). All start with `*`, which is all the rule depends on |
| `id`, `idPersona` | `900000000 + N` |
| `codConcesion` | `SB000900001`, `SINT0900002`, `SB-SINT-90003`… |
| `importe`, `ayudaEquivalente` | spread between 49.84 and 11,599.84 € |
| the rest | verbatim from the real record |

The values vary so that the end to end counts (291 kept, 309 dropped) tell the predicate apart: a filter on `importe < 1000`, or on one literal prefix, would not give them. The predicate is also pinned by `TestIsNaturalPerson`. The reserved id range lets anyone see which records are fabricated, and no code reads the id to decide. What stays verbatim in them (call, granting body, instrument, dates) says who gives the aid, not who receives it. Count and position within each page are those of the download, so 600 = 291 organisations + 309 natural persons is real.

The day grows after the fact. It held 527 records on 2026-09-11 (252 natural persons, 275 organisations) and 600 on 2026-09-12 (309 and 291), 13.9 % more eight days after the grant date. All 600 have `fechaAlta` on or before 2026-09-11, so the extra 73 were registered later that same day, and since `fechaAlta` has day resolution the 527 cannot be rebuilt.

### Capturing it again

[docs/sources/bdns.md](../../docs/sources/bdns.md) gives the request. The download was three pages of `pageSize=200` (`fechaDesde=fechaHasta=03/09/2026`), 200/200/200. Sanitise it again: replace every record whose `beneficiario` starts with `*`, even when the rest does not look like a name, and check that no real masked string survives.

The 309 and the 291 are written in at least these places: `tests/support/grants_server.py` (`NATURAL_PERSONS`, `ORGANISATIONS`), `tests/bdd/test_project.py` (`DAY_RECORDS`), `tests/fixtures/test_populations.py` (the guard's control), `tests/parsing/test_grants.py` and `tests/db/`. Removing one copy goes unnoticed because the others still hold the constant.

## The three population files

`grants_2026-09-03.json` cannot fail the tests these three are for:

| criterion | in `grants_2026-09-03.json` |
|---|---|
| unattributed share | 0 records without a NIF among 291 organisations |
| UTE flag | 0 NIFs starting with `U` among 291 organisations |
| `Q2866001G` under many spellings | 4 records, 1 spelling |

A test asserting that the share is 0 % would pass there for ever. The day fixture was not extended because it holds the acceptance figures and content hashes. All three were captured on 2026-09-13 with the project's client, one request at a time with a pause, so that a WAF block (HTML with status 200) is told apart from data.

Two of them are queried by `nifCif`, and nothing is a filter until a differential test proves it. Measured on 2026-09-13:

| query | `totalElements` |
|---|---|
| no filter | 29,605,348 |
| `nifCif=Q2866001G` | 5,867 |
| `nifCif=U02560001` | 180 |
| `nifCif=ZZZZZZZZZ` (made-up value) | 0 |
| `ZZZnifCif=Q2866001G` (made-up parameter) | 29,605,348 |

The capture also checks that every record returned has the NIF as the first token of `beneficiario`.

### `grants_nif_Q2866001G.json`: one NIF, 133 spellings, one entity

```
https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda?page=0&pageSize=1000&nifCif=Q2866001G
```

Six pages of 1,000, 5,867 of 5,867 declared, 0 dropped by the person filter. In the source: 133 distinct spellings, one `idPersona`, one first token, `fechaConcesion` from 2022-01-01 to 2026-09-10.

No test may assert a number of spellings of the source. There are 42 in the 2026 year-to-date window (375 records), 100 in 2025 and 133 in the whole corpus: the count belongs to a moving window. The test asserts one entity and the spellings of this file.

The file holds 1,925 of the 5,867 records, all verbatim: the 132 spellings other than the most frequent one whole (1,530 records) and one in 11 of the most frequent (4,337 records, 73.9 % of the corpus), which gives 395. It is a subsequence of the response, in its order. The step of 11 keeps three things:

1. All 133 spellings.
2. A strict winner by frequency (395 against 191), so the preferred name does not depend on the iteration order. A flat cap of 100 per spelling would have tied the first two.
3. The span of dates of the most frequent spelling (2022-02-04 to 2026-09-10). The first 395 would have cut it to the last months.

### `grants_nif_U02560001.json`: a real UTE

```
https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda?page=0&pageSize=1000&nifCif=U02560001
```

One page, 180 verbatim records, one NIF, one `idPersona`, 2 spellings. It is a query by NIF because UTEs are 5 of 29,413 organisations (0.017 %) over twelve sampled days and one day does not reach. A UTE declared by hand would fabricate the `U` prefix, which is all the flag reads.

### `organisations_2025-11-20.json`: the unattributed share

```
https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda?page=0&pageSize=10000&fechaDesde=20%2F11%2F2025&fechaHasta=20%2F11%2F2025
```

Three pages of 10,000 through `bdns.walk_day`. 23,246 received = 2,739 organisations + 20,507 natural persons dropped.

| | |
|---|---|
| organisations, which is what the file holds | 2,739, verbatim |
| without a Spanish NIF | 144 |
| unattributed share | 5.257 % |
| distinct entities among them (`idPersona`) | 31 |
| distinct first tokens among them | 31, 1:1 with `idPersona` |
| NIFs starting with `U` | 4 |

This file is not a page of the API: it holds the survivors of the person filter, which is what L0 stores. The dropped records are not in it, real or fabricated, hence the name `organisations_` and not `grants_`. The whole day is kept because the share needs a real denominator: the 144 alone would give 100 %.

It is the densest of the twelve sampled days (5.26 % against 0.673 % pooled). All 144 carry an identifier, a foreign one: long numbers of development cooperation, German tax numbers of associations of Spanish emigrants and the consular register of Spanish centres abroad.

## The natural person guard

BDNS publishes some foreign natural persons without the `*` mask (29 of 29,413 organisations measured), so `bdns.is_natural_person` cannot see them. The decision to store them is about the database, not about git.

`natural_person_guard.py` is used by the capture script before writing and by `test_populations.py` over what was written. Any of three cuts stops the whole write:

1. A mask in any position (`contains_mask`), as the `CHECK` of `migrations/0007_l1_concesiones.sql` rejects it. `<valid CIF> ***1234* <name>` can be written neither to L1 nor to quarantine.
2. A NIF of a natural person: DNI, NIE, and the `K`, `L` and `M` prefixes, which the AEAT gives to natural persons (K: Spaniards under 14 living in Spain; L: Spaniards living abroad; M: foreigners without a NIE) and which the project's CIF expression accepts. The guard is wider than `domain.nif.has_natural_person_shape`: it also flags a K, L or M with a numeric control character, such as `K12345678`, because what goes into git errs towards person.
3. No Spanish NIF, unless the entity is listed. No rule on the name decides. Two attempts let persons through: matching word stems dropped real surnames or kept person names, whatever the list. So the list is curated: 31 entities read one by one, `idPersona -> (first token, fingerprint of beneficiario, legal form observed)`. By form they are 19 German `e.V.`, 5 centres of Spaniards abroad, 2 foundations, and one each of a Ltd., an association, a municipal body, a services company and an NGO office.

A listed entry only holds for the exact string that was read, so a changed name is a suspicion again. The word rule that remains (`has_person_name_shape`) can only add suspicion.

When in doubt, it is a person. A false positive costs one red test and one review, and a committed person cannot be undone. The three cuts flag none of the 4,844 committed records of the three files, and 0 of those records are fabricated. That says nothing about other captures of BDNS, where unmasked persons were measured on two other days. That the cuts find anything is checked by `TestTheThreeCuts`, which uses fabricated records and the 309 of `grants_2026-09-03.json` as the control.

## Capturing the population files again

```bash
uv run python -m tests.fixtures.capture_grant_populations capture <raw_dir>
uv run python -m tests.fixtures.capture_grant_populations build <raw_dir>
```

Only `capture` uses the network (ten sequential requests with a pause). `build` is offline, so the fixture, the thinning or the guard can be redone without downloading 23,246 records again. The raw folder is never committed. `build` writes nothing if the guard flags one record.

1. Look at each suspicion before fabricating anything. A record without a NIF from a new day is always flagged, because the list belongs to one day, and fabricating what only had to be reviewed turns a real organisation into an invented record.
   - An organisation: add it to `REVIEWED_ENTITIES_WITHOUT_NIF` as `<idPersona>: ("<first token>", "<fingerprint>", "<legal form observed>")`, with the fingerprint from `natural_person_guard.beneficiary_fingerprint(beneficiario)` over the string you read.
   - A person, or maybe one: replace the record with a fabricated one of the same shape (same keys, position and count), with a fabricated `idPersona` and first token in the reserved range `9000000xx`; declare it in `FABRICATED_ENTITIES_WITHOUT_NIF` with the shape it replaces and never the name; and count it in `_README` and `registros_sinteticos`. The separate list exists because the reviewed one asks for a legal form that nobody observed, and giving the record a CIF would move the numerator of the share.
2. Keep `idPersona` and first token 1:1 in any record fabricated inside the unattributed bucket: the bucket is one entity per `idPersona`.
3. Update `FINGERPRINTS` in `test_populations.py` in the same commit. Before that, check by hand that the new file adds up, which the fingerprint does not: in the day file organisations + dropped = received = `total_elements`, and in all three the declared pages add up to what was received.
4. Expect cosmetic drift to turn the guard red. A doubled space or a fixed mojibake changes the fingerprint and gives `beneficiary changed`. With 133 spellings of one entity it will happen: read the record again and review it with the new fingerprint.

A dense new day takes real work: 2025-11-20 has 144 records and 31 entities to review one by one. The safety net will not catch a wrong review: it only sees names that repeat a token within four tokens, and the usual Spanish shape (two different surnames) repeats none.

Figures move: the `Q2866001G` corpus grew by 3 records in two days, and the day of `grants_2026-09-03.json` went from 527 to 600 to 668 in nine days. Each file carries its capture date.

## `large_beneficiaries_2026-09-13.json`

The 18 rows that `grandesbeneficiarios` holds for four large organisations, fetched one by one with `nifCif`. Verbatim, 0 fabricated, 0 suspicions. Rebuilt with `capture_large_beneficiaries.py`.

It is not a page of the endpoint. The aggregate is sorted by beneficiary descending, so page 0 is the tail of foreign identifiers that start with a digit:

| of the 1,000 rows of page 0 | |
|---|---|
| no extractable Spanish NIF | 941 |
| a `*` mask in `beneficiario` | 1 |
| a NIF shaped like a natural person's (DNI) | 1 |

Committing it would have meant fabricating 941 records. The share with an extractable NIF over the aggregate (32,665 of 32,934 rows of 2025, 99.183 %) was measured apart and no test asserts it on this file.

The four were chosen for the reconciliation states they can fail:

| NIF | rows | what it exercises |
|---|---|---|
| `U02560001` | 4 | matches to the cent: its 180 grants are all in `grants_nif_U02560001.json` |
| `Q2866001G` | 5 | differs: its file is thinned (1,925 of 5,867), so the L1 sum is lower with no data touched |
| `A85309219` | 4 | no counterpart in L1 |
| `Q2818002D` | 5 | no counterpart in L1, so the state does not rest on one entity |

What it cannot hold, so that it is not read as a zero of the source:

- No row without an extractable NIF. That is where unmasked foreign persons are. The bucket is exercised with rows fabricated in `tests/support/retention.py`.
- No masked row, although the first 1,000 of the aggregate hold one. Cut 1 rejects any `*` and fabrication is no way out of it.

`test_populations.py` checks a fixed list of files, so the guard is run over this one in `tests/commands/test_reconcile.py::TestGuardOnTheNewFixture`, with the same function.

`nifCif` filters here too, probed on 2026-09-13: `Q2866001G` gives 5, `ZZZZZZZZZ` gives 0 and `ZZZnifCif` gives 148,916, the whole table. `ejercicio` does not filter: 2025, 1999 and a made-up parameter all give 148,916. `tests/sources/test_differential_filters.py` watches it live and `bdns._verify_nif` on every download.

## `boe/`: three days

Captured on 2026-09-16 with `uv run python -m tests.fixtures.capture_boe_days`, 50 requests 1.0 s apart.

| Day | What it is | Summary | Notices |
|---|---|---|---:|
| 2025-03-12 | an ordinary Wednesday | yes | 46 |
| 2025-03-09 | a Sunday | no: `ExpectedAbsence` | |
| 2025-08-15 | a holiday Friday with one department, in the `text` shape | yes | 1 |

The third day is the only one measured whose 5A department hangs its items from `text` instead of `item`, the shape that once lost notices in silence. The Sunday stores no body: the client raises before returning one, and `manifest.json` records that it raises. `regression/` holds one later notice apart, so that the counts of these days do not move.

### What never entered git

The capture made 102 substitutions:

| carrier | count | what |
|---|---:|---|
| `signature` | 47 | the signature line of a notice |
| `awardee` | 30 | every `Nombre:` inside the awardee block |
| `title` | 13 | every courtesy title (`don`, `doña`, `D.`…) in the summary |
| `address` | 12 | street, town and postcode next to a masked NIF |

Titles matter because the whole summary is stored and section 2A (appointments) names people: 10 of 16 titles of 2025-03-12. Section 5A names nobody.

Nothing is classified. A self-employed person and a company cannot be told apart from what the source publishes, so every field that can hold a person is fabricated, companies included. The BOE masks NIFs with the same convention as BDNS: 2 of 54 distinct NIFs (`****6603*`, `****1945*`), kept as published. The address next to a masked NIF is fabricated too (four awardees in three notices). A company's address, with its whole NIF, stays.

Two traps of the capture:

- The awardee heading and the name are in different `<dt>` elements (`12. Adjudicatarios:` holds `12.1) Nombre:`), and field numbers are not a schema: `12.` is the awardees in 26 captured notices and the procedure type in 14.
- Fabricated names are built by combination (400 companies, 100 persons) and the substituter raises if one repeats. A short list would merge awardees, which invents a fact about the source.

### Capturing it again

```bash
rm -rf tests/fixtures/boe
uv run python -m tests.fixtures.capture_boe_days
uv run pytest tests/fixtures/test_boe_fixture.py -q
```

That is about 50 requests to a public service, and it also removes the added notices below and `regression/`, so restore those from git. `test_boe_fixture.py` checks what was written: no unfabricated name after a courtesy title, no unfabricated awardee, no whole NIF shaped like a DNI or NIE, no real address next to a masked NIF, and distinct names still distinct.

### Notices added from L0

They are not of the captured days. They were copied from `l0_documents` with no request, and went through the same `Substituter` before the commit, seeded with the committed names so that no new one matches an old one. Keys, NIFs, amounts and structure are the bytes of the source. Tests match by NIF, never by name. The database tests read the whole folder.

- `BOE-B-2025-2696` and `BOE-B-2025-1075`: framework agreements with several awardees per lot, each with its own contract number and value. 2696 has 5 lots and 35 contracts with the same ceiling within a lot. Lot 1 of 1075 has two contracts of different value (26,174,725.00 and 26,255,000.00 euros). Substituted: 38 awardee names (12 distinct originals) and 2 signature lines. With them the folder gives 68 contracts: the 30 of the capture and these 38.
- `BOE-B-2025-385`: a framework agreement without lots and two awardees of the same contract. The awardee block has `12.1)` and `12.2)`, both headed `Contrato esDONES/2024/0001:`, and the values block the same 2,017,174.00 euros in `13.1` and `13.2`. It is the only one of the 1,238 formalisations of January and February 2025 where two entries without a lot name the same contract. Substituted: 2 awardee names and 1 signature line. With it the folder gives 70 contracts, these 2 in lot `1` since `anuncios_l1/6`.
