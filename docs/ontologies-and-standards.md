# Ontologies and standards

Relevant if the project grows a knowledge-graph or metadata layer. **ELI is in scope now** — the BOE API exposes it as a first-class endpoint. The rest is procurement-side and can wait.

---

## ELI — European Legislation Identifier ✅ in scope

The BOE API exposes ELI metadata as its own endpoint:

```
GET /datosabiertos/api/legislacion-consolidada/id/{id}/metadata-eli
```

This is the join key that lets a legal answer cite an instrument by **stable URI** rather than by free-text reference — and, combined with version tracking, cite the right *consolidation* of it.

It also appears on the metadata side: DCAT-AP-ES gives `dct:applicableLegislation` a range of `eli:LegalResource`, so dataset metadata can link to legal texts by URI. That's the bridge between "this dataset" and "the law that mandates it".

**Carry the ELI URI onto every chunk.**

---

## ⛔ ePO — eProcurement Ontology `primary`

The official semantic ontology for EU public procurement, published and maintained by the **Publications Office of the European Union (OP-TED)**.

- Namespace: `http://data.europa.eu/a4g/ontology#`
- **Current release 5.2.0**, released October 2025 (documentation auto-generated 2025-10-10). Prior: 5.1.0, 5.0.0.
- **Modular across the whole lifecycle**, not just notice publication: `ePO core` plus modules for eNotice, eCatalogue, eOrdering, eFulfilment, eContract, eAccess
- 5.2.0 extended the core with `epo:Asset` and `epo:QualityTargetInformation`, plus new object properties (e.g. `epo:definesPublicTransportationKilometers`)
- **Licences:** specification and report documents **CC BY 4.0**; source code and scripts **EUPL v1.2**

The documentation site co-publishes the surrounding EU procurement stack — **eForms SDK** (v1.14), the **ESPD Exchange Data Model**, the **TED API**, **TED Open Data**, and `model2owl`. That positions ePO as the **semantic layer over eForms/TED notice data**, which is the practical route from national notices into a graph model.

---

## ⛔ DCAT-AP-ES `primary` `stale-risk`

Spain's national DCAT application profile — the RDF metadata model of the **new version of NTI-RISP** (the Technical Interoperability Standard for Public Sector Information Resources).

- Version **1.0.0**, reference year 2025, status **"pending publication"** as retrieved 2026-09-10 — check for a formal Resolution since
- Maintained openly at **`datosgobes/DCAT-AP-ES`** by the datos.gob.es management team (Aporta Initiative)
- Derives from **DCAT-AP 2.1.1** plus the **DCAT-AP HVD 2.2.0** extension
- Target this, **not** the 2013 NTI-RISP model. Expect breaking changes — `dct:license` moved from Dataset to Distribution; `dct:extent` and `dct:identifier` on Catalog deprecated.

### Controlled vocabularies — these are the actual join keys

The profile mandates specific vocabularies rather than free text, and these URIs are what make entity resolution across Spanish catalogues possible:

| Property | Vocabulary |
|---|---|
| `dcat:theme` / `dcat:themeTaxonomy` | NTI-RISP Primary Sectors (`http://datos.gob.es/kos/sector-publico/sector`), EU Data Theme (`http://publications.europa.eu/resource/authority/data-theme`), INSPIRE Themes Register |
| `dct:spatial` | NTI-RISP Territory Taxonomy, EU authority lists (continent, country, ATU, place), or Geonames |
| `dct:format` | EU file-type authority list |
| `dcat:mediaType` / `compressFormat` / `packageFormat` | IANA Media Types |
| `dct:license` | EU Licence authority list |
| Public body identifier | **DIR3 codes** |

**DIR3 is the canonical key for resolving Spanish awarding and publishing administrations across datasets.** If you build any cross-dataset join over Spanish public bodies, it goes through DIR3.

Official mapping tables between NTI-RISP primary sectors, DCAT-AP themes and INSPIRE themes are published in the datos.gob.es conventions annexes.

### High-Value Datasets

`dct:applicableLegislation` (range `eli:LegalResource`) is Recommended generally but **Mandatory with cardinality 1..n for High-Value Datasets** on Dataset, Distribution and DataService, alongside `dcatap:hvdCategory` (vocabulary `http://data.europa.eu/bna/asd487ae75`) — implementing Commission Implementing Regulation (EU) 2023/138, adopted 21 December 2022.

### SHACL validation

DCAT-AP-ES ships **machine-checkable SHACL shapes** for conformance validation, with a unique identifier per constraint and a test suite. This is the thing that makes an ontology load-bearing rather than decorative — malformed data fails loudly.

### ⚠ Don't assume the URIs dereference

Self-assessed against SEMIC's guidelines, DCAT-AP-ES reports roughly **94% conformance** with three non-critical gaps. Two matter for consumers:

- **Open governance: "Partial"** — public GitHub repo with Issues/Discussions, but no formal public consultation or minutes
- **Linked Data dereferencing: "Substantial"** — persistent URIs exist, but **content negotiation is absent and the SKOS vocabularies are not yet published**

So the `datos.gob.es` KOS URIs are identifiers, not necessarily retrievable RDF. Resolve them from a local copy.
