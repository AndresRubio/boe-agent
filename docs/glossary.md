# Glossary

One English word per concept, used in the code, the database, the tests and the docs. BDNS and BOE publish in Spanish, so two things stay exactly as the source wrote them: the field names inside its responses (`codConcesion`, `ayudaEquivalente`, `<materias_cpv>`) and any text it published. Migrations `0001` to `0048` are in Spanish because an applied migration cannot be edited; `0049` renamed every table and column. Two kinds of identifier also keep their old names, because changing them has a cost: the parser versions stored with each row (`anuncios_l1/8`, `concesiones_l1/1`, `concesiones_l0/1`, `taxonomias/1`), and some resource names in `deploy/aws/`, where Pulumi replaces a resource whose name changes.

## The two ledgers

| Spanish | English | Meaning |
|---|---|---|
| subvención, concesión | grant | One award of public aid to one beneficiary, from BDNS. Table `grants` |
| contrato | contract | One award to one awardee on one lot, from BOE section 5A. Table `contracts` |
| libro | ledger | `grants` or `contracts`. The two are never added together |
| convocatoria | call | The call for applications a grant was awarded under |
| ruta (de concesión) | award route | How a grant was awarded: `direct_award`, `competitive`, `agreement`, `undetermined` |
| procedimiento | procedure | The contract's award procedure |
| lote | lot | A contract's lot |
| anuncio | notice | One BOE announcement |
| sumario | summary | BOE's daily index of notices |
| formalización | formalization | The notice that a contract was signed |

## The parties

| Spanish | English | Meaning |
|---|---|---|
| convocante | grantor | The public body that awards grants (three published levels) |
| órgano (de contratación), comprador | buyer | The public body that awards contracts |
| beneficiario | beneficiary | Who receives a grant |
| adjudicatario | awardee | Who wins a contract |
| entidad | entity | A receiving organisation, one per NIF |
| administración (ministerio, comunidad autónoma o ayuntamiento) | administration | The body a grantor belongs to, its second published level |
| departamento | department | The ministry or body BOE files a notice under |
| persona física / jurídica | natural person / legal person | |
| UTE | `ute` | A temporary joint venture. Kept: it is a legal form with no English name |
| NIF | `nif` | The Spanish tax ID. Kept: it is a proper name |
| pyme | sme | Small or medium-sized enterprise |
| grafía | spelling | One way a source wrote a name |

## Money

| Spanish | English | Meaning |
|---|---|---|
| importe | face_amount | A grant's face value. Never added up: for guarantees it overstates by up to 16.7 times |
| ayuda equivalente | aid_equivalent | The authoritative money of a grant |
| importe de adjudicación | award_amount | What a contract was awarded for |
| importe propio / de lote | own_amount / lot_amount | A contract's money counted per awardee / per lot |

## The pipeline

| Spanish | English | Meaning |
|---|---|---|
| ventana | window | The unit of fetching: one day of one source |
| barrido | sweep | Fetching a range of windows |
| recogida | fetch | Storing what a source answered in L0 |
| ingesta | ingest | |
| proyección, proyectar | projection, project | Building L1 rows from L0 |
| corrida | run | One execution of the scheduled pipeline |
| tubería | pipeline | |
| cola (de trabajo) | (work) queue | |
| conteo | count | A total the source declared |
| conciliación | reconciliation | Comparing our totals with the source's yearly ones |
| cobertura | coverage | How much of a population a figure covers |
| completitud | completeness | |
| retraso | delay | Days between an award and its publication |
| merma, menguar | shrinkage, shrink | A day that now has fewer records than before |
| recorte | snapshot | The coherent set of L0 pages that stands for one window |
| cuarentena | quarantine | Records stored but refused by L1, with the reason |
| lápida | tombstone | Closing the current version of a record that disappeared |
| vigente | current | `valid_to IS NULL` |
| parada (dura) | (hard) stop | |
| desenlace | outcome | |
| descarte | discard | |
| retirada | withdrawal | |
| volcado | dump | |
| cerrojo | lock | |
| huella | fingerprint | |
| máscara, enmascarar, tapar | mask | Hiding a natural person's tax ID |
| ficha | dossier | One recipient's page |
| cuota | share | A numerator with its denominator |
| cupo | quota | The demo's limit on questions |
| guarda | guard | A check that refuses |
| maqueta | layout | |
| frescura | freshness | |
| figura | figure | One line of the coverage view |
| cifra | figure value | |
| grano | grain | |
| procedencia | provenance | |

## Tables

Table names are plural: `grants`, `contracts`, `entities`, `entity_names`, `grantors`, `grantor_spellings`, `buyers`,
`buyer_spellings`, `quarantine`, `contract_quarantine`, `daily_counts`, `boe_observations`, `work_queue`, `call_routes`,
`runs`, `run_sources`, `publications`, `projected_snapshots`, `accepted_shrinkages`, `l0_pages`, `l0_documents`, `migrations`.
Views keep their `v_` and `mv_` prefixes.

## The taxonomies

finalidades `purposes` · instrumentos `instruments` · actividades `activities` ·
beneficiarios `beneficiary_types` · objetivos `objectives` · reglamentos `regulations` ·
sectores `sectors` · regiones `regions`
