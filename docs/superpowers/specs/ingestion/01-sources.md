# Sources

## In scope

| Source | Endpoint | Format | Role |
|---|---|---|---|
| BDNS `concesiones` | `/api/concesiones/busqueda` | JSON | Grant commitments (fact table) |
| BDNS `convocatorias` | `/api/convocatorias/busqueda` | JSON | Call metadata, policy area, prose |
| BDNS taxonomies x8 | `/api/finalidades` etc. | JSON array | Dimension tables |
| BDNS `grandesbeneficiarios` | `/api/grandesbeneficiarios/busqueda` | JSON | Reconciliation oracle |
| BOE `sumario` | `/datosabiertos/api/boe/sumario/{aaaammdd}` | JSON | Discovery of 5A identifiers |
| BOE `anuncio` | `/diario_boe/xml.php?id=BOE-B-*` | XML | Contract commitments |

None of them needs authentication.

`grandesbeneficiarios` is independently computed by BDNS. Summing our own ledger per entity and comparing gives a correctness oracle we did not have to build.

## Why two ledgers and not one total

BOE 5A is **99.5% state-level** (436 of 438 sampled announcements from ministries; zero regional, zero local). BDNS covers all three levels: Cruz Roja's money is 74% autonómica, 26% local, 0.02% state.

The coverage is nearly opposite. A regional health department buying services from a company is invisible to both sources; the same department granting money to an NGO is fully captured. A combined total would be biased by construction.

They join only through the entity dimension, and that join pays: **10% of sampled contract awardees also received grants**. Eurostar Mediagroup S.L. holds a state contract *and* €632k in grants.

## Historical depth

| | From | Note |
|---|---|---|
| BDNS `concesiones` | **2022** | nothing earlier exists |
| BOE 5A | **>=1960** | current form scheme only from **2018** (LCSP 9/2017) |

BDNS by award year, **measured 2026-09-11**: 2022 `1,129,129` · 2023 `1,151,075` · 2024 `1,204,002` · 2025 `19,692,438` · 2026 YTD `6,358,753`. Sum = `29,535,397` = all-time total. *(2025 measured **19,688,482** on 2026-09-13. These are instants, not constants; see `08-measurements.md` §"2025 re-measured".)*

> **The 2024 -> 2025 jump is a change in publication coverage, not in spending.** 2025 Q4 = 10,142,055 vs 2024 Q4 = 431,725, 23x in the same quarter. December 2025 alone is 5x the whole of 2024. Cross-year comparison over that boundary is invalid; 2022–2024 are **under-covered**, not smaller.

## Seed window

**2025 only**, both sources. It is the only complete year on the current regime.

**It is not a *settled* year, and this sentence said it was.** It read: *"It is the only
complete, settled year on the current regime: maximum observed publication lag is 221 days
and 2025 closed 254 days ago."* Both halves fail. The 221-day maximum was **withdrawn
2026-09-12** as unreproducible (`08-measurements.md`); the largest lag measured since is
**562 days** (an award dated 2025-01-01 registered 2026-07-17), which is longer than 2025
has been closed. And the year still moves in both directions: 2025-12-02 took 3.25% of its
organisations in the six weeks before 2026-09-13, while the year as a whole **lost 3,956
records net** over one or two days around that date. The seed is a complete year that is
still being corrected, which is a reason for the count ledger, not against the seed.

The corpus is an expandable day-partitioned window: extending to 2026 forward and 2022/2018 backward is adding days to the register, not a redesign.

## Deferred

- PLACSP is the authoritative contract register, *contratos menores* included. Its TLS chain roots at `AC RAIZ FNMT-RCM SERVIDORES SEGUROS` and fails the default trust store (`verify error:num=19`), so it needs the FNMT root CA shipped. After that comes Atom/XML in ZIPs with a backwards-linked chain.
- IGAE budget execution, the budgeted-vs-executed layer, has no API; scraping only.
- TED, `minimis` (227k/2026), `partidospoliticos` (592/2026), Portal de Transparencia, Tribunal de Cuentas.

## API vs crawler

The API wins, decisively. No bulk export exists on either source (`concesiones/exportar` -> 400, `exportacion` -> 404; BOE offers a whole-day PDF but no whole-day structured file).

BOE HTML is latin-1 and lacks the coded `<analisis>` block entirely. BDNS's web UI is a JavaScript app whose fetch returns a 1,172-byte shell, so crawling it means driving a headless browser to reach the same JSON API underneath.

Order of preference: **API -> bulk file -> crawler.** The deferred sources are deferred largely because they would each need a bespoke scraper.
