# Data sources

## BOE Open Data API — **the primary source** `primary` `verified-live`

Base: `https://www.boe.es/datosabiertos/api/`
Docs page: `https://www.boe.es/datosabiertos/api/api.php`

Run by the Agencia Estatal BOE, explicitly intended to enable access, download and reuse of Spanish legal information. **No authentication, no API key, no registration.** The documentation page states no rate limits or quotas anywhere.

> `verified-live` **2026-09-09**: unauthenticated `GET /datosabiertos/api/boe/sumario/20260908` with `Accept: application/json` returned **HTTP 200** and a **308,617-byte** JSON document beginning
> `{"status":{"code":"200","text":"ok"},"data":{"sumario":{..."identificador":"BOE-S-2026-222"...}}}`
>
> Documented response codes are **200 / 400 / 404 / 500 only** — there is no 401, 403 or 429 in the response tables.

Absence of a documented rate limit is not permission to hammer it. Self-impose bounded concurrency, exponential backoff and a real User-Agent.

### Four datasets

| Dataset | Path | Notes |
|---|---|---|
| Consolidated legislation | `/legislacion-consolidada/...` | **The in-scope corpus.** Search, metadata, ELI metadata, legal analysis, full text, block index, per-block text |
| BOE daily summary | `/boe/sumario/{fecha}` | One request per publication date — no bulk dump |
| BORME daily summary | `/borme/sumario/{fecha}` | Same |
| Auxiliary code tables | see below | `materias`, `ambitos`, `estados-consolidacion`, `departamentos`, `rangos`, `relaciones-anteriores`, `relaciones-posteriores` |

Dates are path parameters in `aaaammdd` form.

### Consolidated legislation endpoints

```
GET /datosabiertos/api/legislacion-consolidada                       # search
GET /datosabiertos/api/legislacion-consolidada/id/{id}               # metadata
GET /datosabiertos/api/legislacion-consolidada/id/{id}/metadata-eli  # ELI metadata
GET /datosabiertos/api/legislacion-consolidada/id/{id}/analisis      # legal analysis
GET /datosabiertos/api/legislacion-consolidada/id/{id}/indice-bloques
GET /datosabiertos/api/legislacion-consolidada/id/{id}/texto
GET /datosabiertos/api/legislacion-consolidada/id/{id}/texto/bloque/{id_bloque}
```

**Search pagination:** `offset` / `limit`, default 50 records, `-1` returns all. Filters last-update dates via `from` / `to` in `aaaammdd`.

That `from`/`to` filter is what makes **watermark-based incremental sync** possible — see [design-decisions.md](design-decisions.md).

### ⚠ Format support is inconsistent per endpoint

| Endpoints | Accepts |
|---|---|
| Summaries, metadata, análisis, block index, auxiliary tables | `application/xml` **and** `application/json` |
| `/legislacion-consolidada/id/{id}`, `/metadata-eli`, `/texto`, `/texto/bloque/{id}` | **`application/xml` ONLY** |

> `verified-live` **2026-09-09**: requesting `.../legislacion-consolidada/id/BOE-A-1978-31229/texto` with `Accept: application/json` returns **HTTP 400** with body
> `<text>No soportado ningún mime type de la cabecera Accept.</text>`

**Any RAG pipeline over consolidated Spanish law must parse XML.** This is not negotiable and it is the single most important practical fact in this document.

### Schemas and docs

- Downloadable XSDs per endpoint: `/datosabiertos/definitions/download_schema.php?id=...`
- Technical PDFs: `/datosabiertos/documentos/APIconsolidada.pdf`, `APIsumarioBOE.pdf`, `APIsumarioBORME.pdf`

Response contracts are **formally validatable** rather than reverse-engineered. Validate against the XSD so schema drift fails loudly instead of corrupting silently.

### Reuse terms

Governed by the agency's own conditions in its *aviso legal* (`https://www.boe.es/informacion/aviso_legal/index.php#reutilizacion`), **not** by a named open licence on the API page. The page states that reusing the information constitutes acceptance of those conditions. See [legal-and-ethics.md](legal-and-ethics.md).

---

## ⛔ Procurement and spending sources — out of current scope

Retained because the discovery was expensive. Do not build against these yet.

### PLACSP — Plataforma de Contratación del Sector Público `primary` `stale-risk`

Spec: `contrataciondelestado.es/datosabiertos/DGPE_PLACSP_OpenPLACSP_v.1.3.pdf` — **v1.3 dated 2022-04-29, re-verify everything below.**

- Bulk open data as **Atom/XML (RFC 4287)** inside ZIP archives, via numbered *sindicaciones*
- Reference tender feed: **sindicación 643** (`licitacionesPerfilesContratanteCompleto3`) — **explicitly EXCLUDES `contratos menores`**
- URL pattern: `https://contrataciondelestado.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3_YYYYMM.zip`
- **Four separate datasets**: ordinary tenders · contratos menores · regional-platform aggregation · contracting-body registry (`perfiles de contratante`). All four are needed for national coverage.
- Cadence: **yearly** archives for past years, **monthly** for the current year, current month's ZIP **refreshed daily**
- Payloads conform to **CODICE 2.05 + CODICE-PLACE-EXT 1.2**. XSDs at `/codice/2.0/xsd/2.05/`, `/codice/extension/xsd/1.2/`, `/codice/extension/xsd/Atom/`
  - ⚠ The spec **contradicts itself**, describing `codice-2.05.jar` as containing CODICE **2.02** classes. Verify the minor version against the live XSDs.
- Official first-party ETL tool: **OpenPLACSP**, a Java 1.8+ desktop app converting the Atom/XML into xlsx, licensed **EUPL v1.2** — that's the *tool's* licence, not a statement about data reuse terms.
- Retention: tenders archived **5 years after resolution** per art. 63.1 of Ley 9/2017, bounding the "vigente" set.

**Fields present at award level** (everything needed for standard red-flag indicators): number of offers received per tender/lot, procedure type incl. *Negociado sin publicidad*, award amount with/without tax, abnormally-low-offer exclusion flag, awardee name, awardee identifier **typed as NIF / UTE / Otros**, SME (PYME) flag.

**Tender level:** CPV, NUTS place of execution, contracting body name plus its PLACSP ID, NIF and **DIR3** code.

### IGAE — budget execution `primary` `stale-risk`

Intervención General de la Administración del Estado (Ministerio de Hacienda). Authoritative source for state-level spending execution.

- Cadence: monthly, quarterly and annual
- **Three institutional scopes, ingested separately** — each has its own cadence and document set:
  - `EJECUCIÓN PRESUPUESTARIA SECTOR PÚBLICO ESTATAL`
  - `EJECUCIÓN PRESUPUESTARIA ADMINISTRACIÓN GENERAL DEL ESTADO Y ORGANISMOS` (monthly + annual)
  - `EJECUCIÓN PRESUPUESTARIA SECTOR PÚBLICO EMPRESARIAL Y FUNDACIONAL ESTATAL` (**annual only** — state enterprises and foundations are not observable monthly)
- Semiannual **territorial breakdown** of state investment (CCAA / provincial)
- Budget **modification operations** are published as a separate series — credit modifications, a common overspending signal, are tracked distinctly from base execution

> ⚠ **No API.** The index page documents no endpoint, no file-format specification, no bulk-download mechanism and no reuse/licence terms. Data is exposed only as hyperlinked report titles — programmatic ingestion means scraping or resolving each publication link. Page last updated **2026-01-29**.

### TED Open Data `primary`

EU-level notices, published as **RDF modelled with the eProcurement Ontology**. The natural bridge from national notices to a knowledge graph. See [ontologies-and-standards.md](ontologies-and-standards.md).
