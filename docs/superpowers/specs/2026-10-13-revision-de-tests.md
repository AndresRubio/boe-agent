# Test usefulness review, 2026-10-13

> **Applied the same day, on branch `poda-tests` (PROGRESS §47):** the §1 fixes except §1.9, and the §4 rows not marked
> (med): 267 tests out, 74 in, 4,101 → 3,908 collected. **Two claims below were wrong.** §1.5: `9bd0e4f` removed the two
> scanner classes on purpose, so only the stale docstring was fixed. §4, `test_convocantes::test_una_poblacion_vacia_da_none_y_no_cero`:
> not a copy, since `db/convocantes.py` has its own `Cuota`; it is kept, in `tests/db/test_cuotas.py`.
> *(Changed 2026-12-27, software factory audit: `db/convocantes.py` and `db/organos.py` now import the `Cuota` of
> `db/entidades.py`, and the file tests that one.)* **§3 is not
> applied; it is the owner's decision.** The review below is otherwise kept as written.
>
> **Round 2, branch `poda-tests-2` (PROGRESS §48), at the owner's "do A and verify the med rows":** §2 applied (the 31
> frozen migrations pinned by sha256 in `tests/db/test_migraciones_congeladas.py`; the rules about the current schema that
> no behaviour test catches moved to `tests/db/test_definiciones_vigentes.py`), and every (med) row verified by mutation:
> 248 tests out net, 3,951 → 3,703. **The review was wrong more often in its (med) rows:** 16 tests kept as the only catch
> of their defect, about 13 assertions folded into the cover that missed them, and 10 of §2's "replaceable" rules had no
> behaviour cover.

This reviews all of `tests/` at `132b4b3`. That is 4,101 tests collected offline, plus 12 deselected `red`/`modelo` tests, in about 65k lines. They test about 21.6k lines of `src/` and 8.3k lines of SQL.

Ten Opus reviewers each took one domain slice. For every test they flagged, they read the test body and the code it exercises. I re-checked the strongest claims by hand; those are marked ✔. One reviewer confirmed some claims by mutation, using a pytest plugin kept outside the repo; those are marked "mutated". **Nothing in the repo was changed.**

How to read the lists:
- "dup" means another test fails on every mutation this one fails on. The covering test is named.
- "cannot-fail" means the assertion is vacuous as written.
- Confidence is high unless marked (med).

---

## Verdict

| Area | Tests | Grade | Useless or near-useless |
|---|---|---|---|
| db: views, metrics, counts | 268 | B | ~84 (31%) |
| db: BOE ledger | 353 | B | ~83 (24%) |
| db: concesiones + páginas | 351 | B | ~76 (22%) |
| db: entidades + enmascarar | 481 | B− | ~78 (16%) |
| db: everything else | 462 | B+ | ~64 (14%) |
| comandos: proyección (BDNS + BOE) | 286 | B− | ~66 (23%) |
| comandos: ingestion + red + fuentes | 347 | B+ | ~58 (17%) |
| comandos: reports + pregunta + web | 605 | B+ | ~40 (7%) |
| dominio + parseo + apoyo + guardas + fixtures | 794 | B+ | ~85 (11%) |
| bdd | 165 | C | ~109 (66%), almost all twins of unit tests |

The reviewers flagged about 740 tests in total. That count includes both halves of about 70 BDD/unit pairs, and only one side of each pair should go (§3). The net is **about 650 tests, roughly 16% of the suite, that catch nothing the rest of the suite does not already catch.**

The core invariants are tested the way `pruebas.md` asks:
- Zero writes are proven with statement spies that carry canaries, with `xmin` snapshots and with the sequence's `last_value`.
- Boundaries are tested as hand-worked pairs on the measured populations (289/291 passes, 290/291 fails).
- Expected values come from independent oracles, not from the output (`percentile_disc`, a separate SELECT, the money partition recomputed in Python).
- Real concurrency is tested with a second connection.
- The schema is checked against living Python constants (`MASCARA`, the NIF regexes, `TIPOS`, `ACCIONES`).
- Text-to-SQL security is tested adversarially: a DNI cut in half, leaks through EXPLAIN, `pg_stats`, COPY and error text, and a double ROLLBACK.

The waste comes from review rounds that added a stronger test and kept the weaker one, from checks on migrations that have since been frozen, and from a BDD layer whose design note says *"Overlap is accepted"*.

---

## 1. Fix these first (defects and gaps, not deletions)

1. **A test that starts failing on 2027-01-01.** ✔ `tests/comandos/test_proyeccion.py:1817` asserts `str(DIA.year)` (2026) is in the quarantine `detalle`. The only date in that `detalle` is `resuelta_en`, which is a `now()` timestamp (`concesiones_versionadas.py:1352`, `:1432`). **Fix:** assert that a timestamp is present, as `tests/db/test_concesiones_versionadas.py::…test_el_detalle_conserva_cuando_estuvo_resuelta` does.
2. **A CLI test that could touch a real database.** ✔ `test_proyeccion.py:2010` (`TestCLI::test_sin_los_dos_argumentos_ni_el_flag_no_hace_nada`) does not stub `conectar`. If argument validation regressed, the test would connect to whatever `BOE_AGENT_DSN` the shell exports (possibly 5433) and run `aplicar`. **Fix:** copy the `no_conectar` stub that `test_proyeccion_boe.py` uses.
3. **NaN in `ayuda_equivalente` alone is untested.** ✔ `tests/db/test_concesiones_versionadas_esquema.py:246` and `:256` have byte-identical bodies (both set both columns to the bad value). **Fix:** make the second one `importe=1000, ayuda_equivalente='Infinity', bandera=True`.
4. **The column types and DEFAULTs of `entidad` are tested by no test.** ✔ `tests/db/test_entidades_esquema.py:871` defers to `TestFormaDeLasColumnas`, which exists nowhere.
5. **The "single definition" property of the network scanner is unguarded.** ✔ The module docstring of `tests/apoyo/test_escaner_red.py` describes `TestNingunaOtraDefinicionSobreviveEnElArbol` and `TestLosImportadoresComparten`. Neither class exists. `test_nif.py` also cites `TestExtraccionDeNifParametrizada`, which is gone.
6. **Two of the six BDNS failure modes have no offline test.**
   - Mode 6 (`ERR_MANTENIMIENTO_BBDD`, a 200 with valid JSON): ✔ nothing in `tests/` or `src/` names it. The envelope-shape check may catch it, but nothing proves it.
   - Mode 3 on the JSON path (a latin-1 200 body): only the text path is tested.
   - **Fix:** turn `red/test_cliente.py::TestCodificacion::test_cuerpo_no_json_no_se_traga`, which is a duplicate anyway, into the latin-1 JSON test. Add a maintenance-body fixture and run it through `total_elements` and `recorrer_dia`.
7. **The no-network guarantee is weaker than the tests suggest.**
   - ✔ `comandos/proyeccion.py:32` imports `fuentes.bdns`, which loads `red.cliente` and `httpx`.
   - The xfail at `test_proyeccion.py:1350` gives an out-of-date reason (it blames `parseo.concesiones`).
   - `test_proyeccion_boe.py` uses its own AST walk (`inspect.getsource`), which misses `import socket`, `http.client` and `from boe_agent import red`.
   - `apoyo/test_escaner_red.py::TestDominioSoloImportaEstandar` scans only the module's top level, and it treats every relative import as `dominio`, so `from ..red import cliente` passes.
   - No guard exists for "`red/` knows no source" or for "only `comandos/web.py` imports `web/`".
   - **Fix:** one guard in `tests/guardas/` that uses `ast.walk`, resolves relative imports, and covers every package rule in AGENTS.md.
8. **Docstrings claim kills that their tests do not make** (mutated or traced):
   - `comandos/test_barrido.py::TestResumenContraElLibro::test_los_cinco_contadores…`: swapping `ingerida↔sin_cambios` in `_CONTADOR` stays green, because every action gets exactly one day. Until it is fixed, `test_cada_accion_del_libro_tiene_su_contador` is the only test that catches the swap.
   - `fuentes/test_bdns_grandes_beneficiarios.py::TestRecorrido::test_recibir_menos_de_lo_declarado_aborta`: the repeated-page guard fires instead, and the "fewer at the end" branch cannot be reached.
   - `comandos/test_conciliacion.py::…test_dos_grafias_del_mismo_nombre_con_nif_distinto_no_se_cruzan`: no name ever reaches `conciliar`.
   - `comandos/test_recogida_boe.py::…test_un_dia_sin_5a_no_se_lee_como_una_reejecución`: "0 de 0 anuncios" contains "0 anuncios", so forcing the branch off stays green.
   - `comandos/test_convocantes.py` and `comandos/test_organos.py::test_cierra_siempre_la_conexion`: they test only the happy path, so moving `close()` out of `finally` survives.
9. **About 80 pure tests sit under a file-level `pytestmark = db`**, so they skip without Docker. Examples: `comandos/test_cola.py::TestUso` (10), `test_metricas::TestCuotaSinNumerador`, every `test_no_importa_nada_de_red`, `test_organos::test_una_poblacion_vacia_da_none_y_no_cero`, `test_concesiones_versionadas::test_el_espejo_separa_persona_fisica_de_rechazo` (it takes `conn` and never uses it, 9 cases), `test_proyeccion::TestVentanaMenguada::test_el_suelo…`. **Fix:** mark per class or per test.
10. **`concesiones_versionadas.VentanaMenguada` is tested only from `tests/comandos/test_proyeccion.py`.** `tests/db/test_concesiones_versionadas.py` imports `VentanaMenguada`, `UMBRAL_MERMA` and `MINIMO_PARA_JUZGAR_MERMA` and never uses them. No test passes a non-empty `ids_cuarentenados`.

---

## 2. Decision A: about 115 checks on frozen migration text → one checksum pin

Migrations 0001–0031 are frozen. Many `tests/db/*_texto.py` tests regex-check a frozen file's own text: "0022 has no DELETE", "0022 defines `v_cobertura`", "the 0021 body is a prefix of 0022's", "the file exists". They were good authoring-time review checks. Today they can only fail if someone edits a frozen file, which the checksum mechanism exists to forbid. Many of them also pin **superseded** definitions: the live `v_cobertura` comes from 0031, so the checks on 0022, 0023, 0026, 0028 and 0030 describe SQL that no longer runs.

**Replace them with one test**: a committed `{filename: sha256}` manifest for every frozen migration, checked with `migraciones._checksum`. It is strictly stronger:
- Any edit that would trip a texto regex changes the hash.
- It also covers the roughly 20 frozen migrations that have no texto test.
- It catches an edit **offline**. Today `MigracionAlterada` fires only against 5433, and a fresh testcontainer applies an edited file silently.

Proposed policy: texto checks live only while a migration is unfrozen. When you apply it to 5433, delete its texto checks and add its hash to the manifest.

| File | Replaceable | Keep |
|---|---|---|
| `db/test_metricas_texto.py` | all 8 | (move `PROHIBIDOS` to `tests/apoyo/` first; 4 files import it) |
| `db/test_retiradas_texto.py` | all 5 | |
| `db/test_cuarentena_parcial_texto.py` | all 8 | |
| `db/test_descartes_vigentes_texto.py` | all 10, including `test_el_python_desempata…`, which substring-greps `src/` while `paginas_redactadas.py` holds two copies of each ORDER BY | |
| `db/test_desempate_dinero_retirado_texto.py` | 6 of 7 | see tripwires below |
| `db/test_metricas_nif_adjudicatario_texto.py` | 5 of 6 | |
| `db/test_procedimiento_texto.py` | all 13 | |
| `db/test_importe_cero_texto.py` | all 10 (`test_la_migracion_existe` is existence-only) | |
| `db/test_varios_adjudicatarios_texto.py` | ~13 of 16 | the P7 rules and `upper(nif)`, moved to live views (below) |
| `db/test_adjudicatarios_texto.py` | 6 of 8 | `TestElDesempatePorPuntoDeCodigo`, re-pinned with `pg_get_functiondef('buscar_adjudicatarios')`, since no behaviour test covers it |
| `db/test_cola_texto.py` | all 7 | |
| `db/test_busqueda_texto.py` | all 12 (`test_busqueda::TestElNormalizador` already covers families, order and accents) | |
| `db/test_ruta_convocatoria_texto.py` | 7 of 11 | the 4 tests that tie the migration to living constants (`CLASES`, `VERSION`, the rule names) |
| `db/test_busqueda.py::test_aplicar_0018_no_cambia_ninguna_grafia` (med) | 1 | |
| `db/test_entidades.py::…test_el_prefijo_del_cubo_ordena_antes_que_el_del_nif` | 1 (it also relies on `"idp:" < "nif:"`, which Python guarantees) | |
| `db/test_concesiones_versionadas_esquema.py::TestDondeViveElIndiceDeFechaConcesion` | 1 (its premise, "0007 is still editable", expired on 2026-09-22) | |

**Keep:** `db/test_ventanas_barridas_texto.py`, because it compares the view's literals with the living `ENDPOINT_CONCESIONES` and `FUENTE_BDNS`. Also keep the bindings in `dominio/test_mascara.py`, `test_nif.py` and `test_tipo_entidad.py`, and `parseo/…TestInvariantesCoincidenConLaMigracion`. They go red when the Python side moves.

**Do before deleting:** the rules that still matter (the P7 companion rules, `upper(nif_adjudicatario)`, the `COLLATE "C"` tie-break) belong on the **live** definitions. Apply them with `pg_get_viewdef` or `ultima_que_define_vista` over every `v_metrica_*`. The BDD P7 step already does this, but with only 4 of the 8 `PROHIBIDOS` patterns; extend it to all 8.

**Tripwires that go with them.** These tests assert "nobody redefined this view after me", for example `posteriores == ["0030…", "0031…"]`. They exist only to keep the frozen checks meaningful, and every new migration forces someone to edit hard-coded filenames: `test_desempate…::test_0030_es_la_anterior…`, `test_varios_adjudicatarios_texto::test_0029_es_la_ultima…`, `test_metricas_nif…::test_define_cada_una…`, and the one in `test_cuarentena_parcial_texto`.

---

## 3. Decision B: BDD scenarios that re-run unit tests

`docs/superpowers/specs/2026-09-12-bdd-gherkin-design.md` decided *"Overlap is accepted."* The cost:
- About 109 of the 165 scenario items re-run a unit test on the same fixture, often with the same seed values.
- The bindings copy their scaffolding, against their own rule: `ConexionQueNoSeCierra` 7×, the concesion seeders 6×, the socket rig 3×, `_EspiaSQL` 2×. Meanwhile 4 BDD modules do import test modules.

**Do not apply both sides' lists.** For several pairs the BDD reviewer proposed deleting the scenario and the unit reviewer proposed deleting the unit test. Deleting both loses the behaviour. The table gives one action per pair.

**My recommended rule:**
- Keep the BDD layer for the 4 invariants and for the scenarios that cross modules or drive a CLI end to end. That is about 55 scenarios.
- For a scenario that replays one `db/` or `comandos/` test, keep the **stronger** side.
- When they are equal, keep the unit test (no step indirection) and move any single extra assertion from the scenario into it.

This reverses "Overlap is accepted", so it is your call.

| BDD scenario(s) | Unit twin(s) | Stronger | Action |
|---|---|---|---|
| invariantes/forma-antes-que-estado: `<html`, leading whitespace, UTF-8, JSON `null`, missing `advertencia`, 204 zero-byte, 404 attempted once | `red/test_cliente.py`: `test_html_con_200_no_es_dato`, `test_html_con_espacios_delante…`, `test_json_utf8_se_decodifica`, `test_json_escalar…`, `test_sobre_paginado_exige_advertencia`, `test_204_con_cuerpo_vacio…`, `test_404_con_cuerpo_vacio…`, `test_cuerpo_de_solo_espacios…`, `TestReintentos::test_ausencia_esperada_no_se_reintenta` | equal | It is an invariant: keep BDD and delete the unit tests (keep the unit test that uses the real BOE XML 404 body if you want that body exercised). |
| forma: "empty-bodied 404 still absence" | its sibling scenario "A 404 is an expected absence…" | sibling | Delete (duplicate inside BDD). |
| invariantes/conteo-fallido: "failing count raises" | `TestBloqueoWAF::test_el_bloqueo_nunca_se_convierte_en_cero` | equal | Keep BDD, delete the unit test. |
| invariantes/nada-filtra `@red`: bogus id 0; real id between; day < month | `fuentes/test_filtros_diferenciales.py::test_finalidad_y_ventana…` (`red`) | unit (it alone catches a dead `fechaDesde`) | Delete the BDD scenarios. This halves the live requests. |
| invariantes/vacío-sospechoso: 6 `@db` scenarios | `db/test_taxonomias.py::TestCargar` (3 tests that check raise + `_filas == antes`) | unit | Delete BDD; two of the six are subsets of siblings anyway. |
| unidad-2-cobertura: 600/380, another pageSize, whole coherent, pages don't sum | `db/test_paginas_redactadas.py::TestCoberturaReconcilia` (4) and `TestQueSeEnvuelveYQueNo::test_una_anomalia…`, `::test_un_hash_roto…` | BDD (both figures in the message; connection usable without a manual rollback) | Keep BDD, delete the unit tests. |
| unidad-2-persona-física: discarded and counted; persistence boundary | `fuentes/test_bdns.py::…test_el_dia_completo_en_tres_paginas_de_200`; `db/test_paginas_redactadas.py::TestGuardarPagina::test_una_persona_fisica_en_el_lote…` | equal | Either. |
| unidad-2: other day, no `fechaConcesion`, page repeated | `fuentes/test_bdns.py`: `test_un_registro_de_otro_dia…`, `test_un_registro_sin_fecha_concesion_lanza`, `test_un_servidor_que_ignora_page…` | BDD (+ "no page handed over", "2 requests") | Keep BDD, or move those asserts into the unit tests. |
| unidad-4: unchanged window | `comandos/test_proyeccion.py::TestIdempotencia::test_segunda_proyeccion_es_sin_cambios`, `TestCeroEscrituras…::test_una_ventana_estable_sin_cuarentena_tampoco` | BDD (adds the spy) | Keep BDD. |
| unidad-4: corrected source record | `test_proyeccion.py::TestCorreccionDeLaFuente::test_importe_corregido…` | BDD (checks `valid_to`) | Keep BDD (both reviewers agree). |
| unidad-4: window neither L0 nor L1 holds; L1 already holds | `test_proyeccion.py::TestVentanaAjena` (2) | BDD | Keep BDD. |
| unidad-4-instrumento (all 5) | `parseo/test_concesiones.py`: the 291 test, `test_el_texto_que_no_empareja…`, `TestAyudaSuperaImporte` ×3 | equal (pure `parsear`) | Keep unit, delete the feature. |
| unidad-4 and unidad-5: both import-scanner Outlines (16 rows), "module source imports no network" ×2, "public functions only take conn" | `comandos/test_proyeccion.py::TestSinRedEstructural`, `db/test_entidades.py::TestSinRedEstructural` (3 tests, 11 items) | `apoyo/test_escaner_red.py` covers all of them | Delete both BDD Outlines and both unit classes. **Keep** the socket-explode scenarios. |
| unidad-5: UTE flag; a NIF is one entity | `db/test_entidades.py::TestBanderaDeUte` (2), `TestUnaSolaEntidadBajoTodasSusGrafias` (3) | BDD (veces per grafía) | Keep BDD. |
| unidad-5: the cuota scenarios | `test_entidades.py::TestCuotaDeNoAtribuidos` (4) | BDD (recounts against `concesion`, compares the exact `idp` set) | Keep BDD. |
| unidad-5-no-se-vacía: freshly migrated; no DELETE/TRUNCATE | `test_entidades.py::TestDimensionVacia…`, `TestNadaSeBorraNunca` | unit (4 write paths vs 1) | Keep unit. |
| unidad-5: the CLI | `test_entidades.py::TestCLI::test_proyecta_confirma_y_publica…` | BDD (checks the commit from a second connection) | Keep BDD. |
| unidad-6-conciliación: población vacía; L1 vacío; partial coverage | `comandos/test_conciliacion.py`: `test_una_poblacion_vacia…`, `test_con_l1_vacio…`, `test_los_estados_salen_de_los_datos…` | equal | Either. |
| unidad-6-mega-día: both resumption scenarios | `db/test_paginas_redactadas.py::TestReanudarUnDiaInterrumpido` (2) | equal | Keep unit. |
| unidad-6-volumen: all 3 | `test_proyeccion.py::TestReconciliacion` | equal | Keep unit. |
| unidad-6-rango: half-migrated applies no migración | `comandos/test_barrido.py::TestCompletitudEsDeSoloLectura::test_no_aplica_las_migraciones_pendientes` | the READ ONLY sibling beats both | Delete both; keep the READ ONLY test. |
| unidad-6-rango: every day vacío → completo; base without tables | `test_barrido.py::test_un_ano_entero_de_dias_vacios…`; `test_exige_l0…`, `test_sin_el_libro…` | equal | Either. |
| unidad-6: completitud asks the fuente nothing | `test_barrido.py::TestCLICompletitud::test_el_modo_completitud_no_pide_nada…` | BDD (socket rig) | Keep BDD (both reviewers agree). |
| unidad-6-backfill-vacío (all 4) | `test_proyeccion.py::TestTaxonomiaDeInstrumentosVacia::test_aborta…`, `TestTasaDeCuarentena…`, `TestElUmbral…` (med) | BDD for the abort (adds "no resumen", "nothing written") | Keep BDD for the abort, keep unit for the thresholds. |
| unidad-7: WAF Outline rows 200 and 404 | `red/test_cliente_texto.py::…test_forma_antes_que_estado_un_html_con_200_es_bloqueo` | equal | Delete the BDD rows. |
| unidad-7: Sunday and incomplete-day scenarios (4) | `comandos/test_recogida_boe.py`: `TestElDomingo`, `TestCodigosDeSalida`, `test_la_segunda_pasada_no_pide…`, `test_el_sumario_se_vuelve_a_pedir_siempre`, `TestUn404EntreSemana…::test_propaga` | BDD | Keep BDD. **Keep** "404 on a Wednesday propagates" in any case. |
| unidad-8: every formalización ≥1; unseen heading; award-only closed set | `comandos/test_proyeccion_boe.py::TestUnDiaEntero` (3), `TestLoQueNoSeEntiendeNoSePierde::test_una_cabecera_desconocida…`; `parseo/test_anuncios.py::test_el_conjunto_de_campos_esta_cerrado` | BDD for the first two; unit for the closed set | Split as stated. |
| unidad-s5 (4) | `db/test_convocantes.py` (`TestElTripleCrudo…`, `TestLaClaveFunde…`, `TestNuncaBorra`, `test_dos_organismos_distintos_no_se_funden`) | equal (same seeds) | Keep unit. |
| unidad-s7 (3) | `db/test_organos.py` | equal | Keep unit. |
| unidad-s8: rollup; null NIF / cuarentena | `db/test_vistas.py::TestElRollupNoLlevaImporte`, `test_un_nif_nulo_sale_y_va_marcado`, `TestCadaCifraTraeSuDenominador` | equal | Keep unit. |
| unidad-p1: Cruz Roja via the curated list; the command names its population | `db/test_entidades.py::TestTipoEntidadSeEscribe::test_cruz_roja_es_sin_animo_lucro`; `TestLaFraseDeSinTipo` | BDD for Cruz Roja | Keep BDD for Cruz Roja, keep unit for the phrase. |
| unidad-p2 (3) | `db/test_concesiones_versionadas_esquema.py` (~l.608); `db/test_vistas.py::TestElRetrasoSeSirvePorMesDeConcesion`; `comandos/test_retrasos.py` | equal | Keep unit. |
| unidad-p3 (3) | `db/test_busqueda.py` (5 Cruz Roja tests, same decoy); `comandos/test_buscar.py::TestElInforme` | equal | Either; fix the P3 title, which says four counts while the step asserts five. |
| unidad-p3b (2) | `db/test_ficha.py::TestPorNombre` | equal | Keep unit. |
| unidad-p5b | `comandos/test_metricas_ruta.py`, `db/test_metricas.py::test_la_horquilla…` (med) | equal | Keep unit. |
| unidad-p7: concentration; report companions | `db/test_metricas.py::TestConcentracionPorConvocante` (same 60/30/10); `comandos/test_metricas.py::TestElInforme` | equal | Keep unit. **Keep** the step "no metric view defines coverage" (and extend it, §2). |
| unidad-o1 (2) | `db/test_cola.py::test_o1_c2…`, `test_o1_c6…`; `comandos/test_cola.py::test_el_quinto_fallo…` | equal | Keep unit. |
| unidad-f1 (3) | `db/test_ficha.py::TestLaFicha::test_dos_totales…`, `TestSinConectar::test_enmascarado_sale_con_2`, `TestCandidatas::test_varias…` | equal | Keep unit. |

**Keep regardless (the BDD-only value):**
- unidad-7, the identifiers checked against the raw sumario by regex (a second oracle).
- The three-way hash scenario.
- "A WAF block arriving with a 404 is a block" (5 attempts).
- The `conciliacion._main` CLI scenarios. The unit side only greps the source.
- The no-network scenarios that rig every socket.
- unidad-2's "A CHECK nobody has classified propagates raw" and "the guard reads the bytes about to be written".
- unidad-8, the 4.9 M€ template-B regression.
- unidad-5, two NIFs publishing the same nombre.

---

## 4. Delete candidates by area (excluding §2 and §3)

### db: views, metrics, counts

| Test | Why | Action |
|---|---|---|
| `test_vistas_esquema`: `test_no_lleva_importe`, `test_seleccionar_importe_revienta`, `test_lleva_adjudicatario_sin_clave`, the 3 `test_no_lleva_porcentaje` | dup: implied by the exact closed-set or ordered-column test in the same class | delete; put the rule name in that test's assert message |
| `test_vistas::TestElRollupNoLlevaImporte::test_la_columna_no_esta_y_seleccionarla_revienta` | verbatim copy of the esquema test above | delete |
| `test_vistas_esquema::TestLasTresSonVistasPlanas::test_aparece_en_information_schema_views` [×5] | dup: `test_vistas::TestLasCompaneras::test_cada_vista_de_servicio_tiene_libro_en_cobertura` asserts the exact `v_*` set | delete |
| …`::test_no_aparece_en_pg_matviews` [×5] | cannot-fail: a name listed in `information_schema.views` cannot also be a matview | delete |
| ✔ `test_vistas_esquema::TestNingunaEsActualizable::test_insert_falla` [×5], `test_metricas_esquema::TestSonVistasPlanas::test_insert_falla` [×9], `test_ruta_vistas::TestNoSonActualizables::test_insert_falla` [×2] | cannot-fail: `'x'` into a bigint, constant or aggregate column fails whatever the object is, and `raises(psycopg.Error)` accepts any error | delete |
| `test_vistas_esquema::test_las_dos_expresiones_dan_lo_mismo_sobre_las_dos_formas` (med) | dup of the sibling `test_las_dos_formas_encuentran_su_convocante`, which joins through the real generated `clave_grafia` | delete |
| `test_metricas_esquema::test_ninguna_columna_se_llama_como_un_porcentaje` | cannot-fail: re-checks the test's own `COLUMNAS` | delete |
| `test_metricas_esquema::test_cada_una_tiene_libro_primero_y_de_texto` (med), `::test_todas_sirven_filas_en_la_siembra`, `::test_el_solapamiento_se_sirve_bajo_contratos` | dup: the column-order test; `assert servidos` in `test_cada_libro_servido…`; the full-row test in `test_metricas::TestSolapamiento` | delete |
| `test_vistas::test_uno_muerto_y_dos_hechos_es_uno_de_tres`, `::test_las_tres_filas_siguen_sin_porcentaje` | dup: `test_cada_libro_cuenta_solo_su_fuente`; siblings pin exact (1,2), (10,210), (1,3) | delete |
| `test_conteos`: `TestAccionCoherente::test_fallo_con_error_de_sonda_se_acepta`, `::test_fallo_con_error_accion_y_conteo_de_sonda_se_acepta`, `TestVentanaEsIso::test_una_ventana_iso_se_acepta`, `test_las_cinco_acciones_del_conjunto_cerrado_se_aceptan` | dup: the same calls in the module tests, which assert more | delete |

### db: BOE ledger

| Test | Why | Action |
|---|---|---|
| `test_contratos::TestElCompradorLlegaAL1::test_el_camino_sin_cambios_sigue_sin_escribir_nada` | byte-identical body to `TestReejecutar::test_el_mismo_contrato_no_escribe_nada` | delete |
| `test_contratos::…::test_un_comprador_distinto_sobre_el_mismo_grano_abre_version_nueva` | the test passes the changed `fila_hash` itself, so this is the path of `test_un_contrato_cambiado_cierra_el_viejo…` | delete |
| ✔ `test_contratos::…::test_los_cuatro_desenlaces_son_cuatro_textos` | dead-subject: `DESENLACES_DE_CONTRATO` is used nowhere in `src/` | delete (and the constant) |
| `test_contratos::TestGuardar::test_la_primera_vez_es_nuevo`; `test_observaciones_boe::…::test_la_primera_vez_es_nueva` (med) | dup: asserted in the lot and connection-reuse tests | delete |
| `test_contratos_esquema::TestLaFilaValidaEntra::test_un_nif_enmascarado_entra` | identical to `…::test_y_el_nif_enmascarado_sigue_entrando` | delete |
| ✔ `test_contratos_esquema::TestLasColumnasDelComprador` / `TestLasColumnasDelProcedimiento::test_la_columna_ausente_de_verdad_sigue_entrando` [5+4] | cannot-fail: `_fila` already defaults all nine columns to `None`, so each case is the base INSERT | delete |
| `test_contratos_esquema::…::test_y_por_eso_el_agregado_sigue_siendo_un_numero` | cannot-fail: if NaN got in, `pytest.raises` fails before the `sum` runs | delete |
| `test_contratos_esquema::…::test_una_version_abierta_y_una_cerrada_en_orden_conviven` | dup: `…::test_pero_una_cerrada_y_una_viva_conviven` (which also counts rows) | delete |
| `test_importe_cero_esquema::…::test_lo_que_no_es_un_importe_no_negativo_no_entra` [-1, NaN, Infinity] | dup of `test_contratos_esquema` rejections; only −0.01 is new | keep −0.01 only |
| `test_importe_cero_esquema::…::test_la_guarda_de_positivo_ya_no_existe`, `::test_un_lote_a_cero_entra` (med) | dup: the classification sweep plus `test_un_importe_de_cero_se_guarda` | delete |
| `test_observaciones_boe::…::test_el_identificador_del_sumario_se_conserva` | dup: `test_lo_registrado_vuelve_entero` | delete |
| `test_observaciones_boe_esquema::TestNoSeRepiteElErrorDeCeroDeCeroSeisSeis` [×3] | dup: the 01-07 case equals `test_un_dia_con_edicion_y_sin_5a…`; the others change only the date | delete, keep the docstring |
| `test_observaciones_boe_esquema::TestLosCincoDesenlacesMedidosEntran`: sin_5a, sin_edicion, incompleto, fallo_con_diagnostico (med) | dup: the same rows through `registrar_observacion` | keep `completo` and `fallo_conserva` |
| `test_organos_esquema`: the 7 `_se_acepta` tests (med) | dup: written through the real projection in `test_organos` | delete |
| `test_organos_esquema::TestOrganoNifNoVacio::test_nif_null_se_rechaza` (med) | cannot-fail: `nif_organo` is the PRIMARY KEY | delete |
| `test_adjudicatarios::TestSinDinero` | dup: `TestLaFormaDeLaFila` pins the exact column list | delete |
| `test_varios_adjudicatarios_esquema::…::test_el_indice_lleva_la_clave_y_sigue_siendo_parcial` | implementation-detail: pins `indexdef` text, and every property has a behaviour test | delete |

### db: concesiones + páginas

| Test | Why | Action |
|---|---|---|
| `test_paginas_redactadas::TestSerializarCanonico::test_es_estable_entre_llamadas` | cannot-fail: `json.dumps` is deterministic | delete |
| …`::test_el_orden_de_las_claves_no_cambia_los_bytes`, `::test_conserva_los_artefactos_del_servidor` (med) | dup: `test_el_dia_entero_serializa_igual…`, `test_no_escapa…`, `test_el_texto_guardado…` | delete; move the rest to `tests/dominio/test_canonico.py` |
| `test_paginas_redactadas::TestGuardarPagina::test_reguardar_con_el_mismo_descarte_sigue_sin_escribir`, `::test_reguardar_con_el_mismo_total…` (med) | dup: `test_reguardar_el_mismo_contenido_no_emite_ningun_insert` | delete |
| `test_paginas_redactadas::TestLeerVentana::test_una_pagina_con_dos_observaciones_devuelve_solo_la_ultima` (med) | dup: `test_las_coordenadas_apuntan…` (2 pages × 2 observations) | delete |
| `test_paginas_redactadas::TestRecorteVigenteTiposDeFila` [×3] (med) | implementation-detail: private NamedTuple types | delete |
| `test_paginas_redactadas::TestCompletitudRestricciones::test_l0_paginas_tiene_exactamente…` (med); `test_concesiones_versionadas_esquema::TestCompletitudRestricciones` [×2] | dup: hand lists of what the classification tests already check against the catalog | delete |
| `test_paginas_redactadas_esquema::TestLaVentanaEsFechaIso::test_una_fecha_iso_entra` (med) | dup: every `guardar_pagina` test writes an ISO ventana | delete |
| `test_concesiones_versionadas_esquema`: `test_valid_to_null_se_acepta`, `NifNoVacio::test_nif_relleno_se_acepta`, `NifNoEnmascarado::test_nif_normal_se_acepta`, `::test_nif_null_se_acepta`, `Nivel2Nivel3::test_null_se_acepta` [×2] | dup: the same row as `test_dos_hashes_sha256_hex_validos_se_aceptan` | delete |
| …`test_bandera_falsa_cuando_ayuda_no_supera_importe_se_acepta`, `test_beneficiario_no_enmascarado_se_acepta`, `test_valores_finitos_normales_se_aceptan` (med) | dup: the same predicate branch as the default row | delete |
| quarantine acceptors: `test_una_ventana_iso_se_acepta`, `test_pagina_cero_se_acepta`, `test_posicion_cero_se_acepta`, `test_resuelta_en_null_se_acepta`, `test_parcial_null_se_acepta`, `test_cada_invariante…[instrumento_desconocido]`, `test_detalle_sin_asterisco_se_acepta` (med) | dup: all insert `CUARENTENA_VALIDA` unchanged | delete |
| `…::test_dos_paginas_l0_que_solo_difieren_en_page_size_no_se_confunden` | cannot-fail: the test's own JOIN includes `page_size` equality | delete |
| `…::test_cada_invariante…_se_acepta` (other 4), `test_persona_fisica_no_es_un_invariante_valido`, `test_un_invariante_fuera_del_conjunto_se_rechaza` (med) | dup: the exact literal-set test; `test_concesiones_versionadas::TestCuarentena::test_un_invariante_fuera…` | keep one at most |
| `…::test_una_cuarentena_sin_pagina_de_l0_correspondiente_se_rechaza`, `TestConcesionCadenasNoVacias::test_cod_concesion_vacio_se_rechaza`, `TestCuarentenaGrano::test_la_misma_observacion_con_otro_parser…` (med) | dup: behaviour twins in `test_concesiones_versionadas` that name the constraint | delete |
| mask rejectors in the esquema file: `BeneficiarioNoEnmascarado` (4), `test_nif_enmascarado_se_rechaza`, `test_detalle_con_asterisco_se_rechaza`, `test_parcial_con_beneficiario_enmascarado…`, `test_parcial_sin_asterisco_se_acepta` (med) | dup: `TestElEspejoCoincideConElEsquema` raw-inserts the same values | assert the constraint name there, then delete these |
| `TestElIndiceQueSirveAlPasoDeLapidas::test_el_plan_de_una_ventana_no_recorre…` (med) | dup: `test_la_fecha_es_la_primera_columna…` | merge the 3 into one fill (saves about 11 s) |
| `test_concesiones_versionadas::TestLosCincoEstados::test_reguardar_lo_mismo_es_sin_cambios` | dup: `TestCeroSQL::test_reguardar_lo_mismo_no_emite_ninguna_escritura` | delete |
| `…::TestReparseadaNoSeConfunde…` (2) | dup: the same cells in `TestLosCincoEstados` | delete |
| `…::TestElPlanDeEscritura::test_la_tabla_de_estados_cubre_las_cuatro_combinaciones` (med) | dup: the 4 `_planificar` tests raise KeyError on a missing key | delete |
| `…::TestCeroSQL::test_una_ventana_sin_cambios_no_emite_la_sentencia_de_lapidas` | dup: `escrituras()` already includes UPDATE | delete |
| `…::TestLaCorreccionSimulada::test_solo_hay_una_version_vigente_por_id` | cannot-fail: `concesion_id_actual_idx` makes it impossible | delete |
| `…::TestLapidas::test_la_vista_de_vigentes_deja_de_verla` | dup: `test_un_registro_que_ya_no_viene_queda_con_lapida` | delete |
| `…::TestLoteVacio::test_no_escribe_nada_al_lanzar`, `TestVentanaAjena::test_no_escribe_nada_al_lanzar` (med) | dup: the commit-then-compare siblings | merge the spy into them |
| `…`: `test_la_ventana_bien_formada_no_lanza`, `test_dos_ids_distintos_no_saltan_la_guarda`, `test_un_id_persona_positivo_no_se_rechaza` | dup: every happy path | delete |
| `…::TestIdRepetidoEnElLote::test_el_esquema_lo_rechazaria_igual` | implementation-detail: substring match on `indexdef` | delete |
| `…::TestFilaIncoherente::test_las_restricciones_espejadas_estan_clasificadas` (med), `TestEnterosQueNoCaben…::test_los_limites_coinciden…` (med) | dup: by their own docstrings | delete |
| `…::TestUnaFilaResuelta…::test_un_replay_sobre_una_fila_pendiente_no_es_una_reapertura`; `TestEnterosDeCuarentena…::test_las_tres_coordenadas[posicion]` | dup: `TestCuarentena::test_reproyectar…`; `test_una_coordenada_que_no_cabe…` | delete / drop the param |

### db: entidades + enmascarar

| Test | Why | Action |
|---|---|---|
| ✔ `test_entidades_esquema::TestEntidadClaveDeDosProcedencias::test_con_las_dos_cosas_manda_el_nif` | its overrides equal the `ENTIDAD_VALIDA` defaults, so it is the same call as `test_una_entidad_con_nif_se_clava_por_el_nif` | delete |
| `test_entidades_esquema::TestEntidadNifEsUnaFormaPublicada` (14) | dup: every value is in the corpus of `TestEntidadNifAceptaExactamente…` | delete; move the docstring |
| `…::test_ningun_nif_legitimo_puede_alcanzar_el_espacio_de_id_persona` | dup: `"idp:6276670"` is in `_NO_SON_NIF_PUBLICADO` | delete |
| `…::test_forma_juridica_es_la_letra_del_nif_tal_cual`, `::test_una_ute_real_levanta_la_bandera`, `::test_sin_nif_no_se_inventa…`, `TestEsUteEsVerdadSoloParaLaU::test_sin_nif_la_bandera_no_se_inventa` | dup: the letter sweeps and `test_ninguna_procedencia_fabrica_un_nif` | delete |
| `…::test_id_persona_null_se_acepta`, `::test_varias_entidades_sin_id_persona_conviven`, `::test_una_grafia_con_su_entidad_se_acepta`, `::test_tambien_apunta_a_una_entidad_sin_nif`, `::test_los_dos_libros_se_aceptan` [×2], `::test_dos_grafias_distintas…` (med) | dup: what every sweep insert already does | delete |
| `…::test_nombre_preferido_null_se_rechaza`, `::test_nombre_raw_null_se_rechaza`, `::test_veces_null_se_rechaza`, `TestTipoEntidad::test_nulo_explicito_se_rechaza` (med) | dup: the not-null completeness test fails on the same mutations | keep one mechanism |
| `…::test_insertarla_otra_vez_con_nif_no_crea_una_segunda_entidad`; `TestNombrePreferidoEsUnaGrafiaObservada` (2) | dup: the mirror-order UNIQUE test; `test_un_nombre_jamas_observado…` | delete |
| `…::TestLasCifrasDelFixture…::test_siguen_siendo_291_organizaciones_y_309_enmascarados`; `::test_el_id_persona…en_el_rango_citado` (med) | dup of `parseo/test_concesiones`; frozen-artifact (protects a comment in 0008) | delete |
| `…::test_la_poblacion_de_o1_3_es_computable…` (med), `TestNadaReescribeLoQueSeEscribe::test_lo_que_entra_en_nif_es_exactamente…` (med), `TestEsUteYFormaJuridicaDivergen…::test_la_divergencia…` (med), `TestTipoEntidad::test_el_modulo_define_exactamente_cinco_literales` | dup or cannot-fail (inputs already canonical; same as `dominio/test_tipo_entidad.py`) | delete |
| `test_entidades::TestBanderaDeUte::test_una_entidad_que_no_es_ute_no_sale_marcada` | dup: `test_todas_las_grafias_caen…` asserts `es_ute is False` | delete |
| `test_entidades::TestLaPoblacionDeO1_3::test_la_fila_se_conserva_con_su_nombre` (med), `TestLaReferencia…::test_hay_nifs_que_comprobar` | dup: implied by sibling numbers | fold into the sibling as an assert |
| `test_entidades::TestNombrePreferido::test_la_grafia_preferida_es_una_observada`, `::test_dos_ejecuciones_dan_el_mismo_nombre` (med) | dup: the deferred FK and `TestIdempotencia` | delete |
| `test_entidades::TestCuotaLlevaSiempreSuDenominador::test_los_tres_campos_son_obligatorios` (med) | pins `_fields` and never checks the "no defaults" its name claims | delete |
| `test_entidades::TestNiUnaLlamadaDeRed::test_la_guarda_de_red_ve_una_conexion_de_verdad` (med) | cannot-fail: only shows that `monkeypatch` works | delete |
| `test_entidades::TestUnaGrafiaQueNoCabe…::test_el_camino_normal_no_criba_nada` (med), `TestLaCuotaDeUtes::test_el_denominador_excluye_el_cubo_sin_nif`, `TestLaFronteraDeErrores::test_una_pasada_sana_no_reetiqueta_nada` | dup | delete |
| `test_entidades::TestElEslabonDelMedioDelNif::test_todo_nif_del_parser_tiene_forma_publicada` [×3] | cannot-fail: the parser uses `extraer_nif` (pinned by identity) | delete |
| `test_entidades::TestTipoEntidadSeEscribe::test_ninguna_fila_nula_y_todas_en_el_conjunto` | cannot-fail: NOT NULL + the closed CHECK | delete |
| `test_enmascarar_en_la_base::TestLoQueVeElChat::test_transformado_no_sale_entero[md5]` | cannot-fail: the md5 of the unmasked DNI contains none of `CRUDOS`, so a leak passes | drop this param |
| `test_enmascarar_en_la_base::TestLosDemasLeenElValor::test_el_admin` (med) | dup: the superuser reads its own seed | delete |

### db: everything else

| Test | Why | Action |
|---|---|---|
| `test_taxonomias::test_finalidades_no_ejecuta_la_comprobacion_de_jerarquia` | dup: `_verificar_jerarquia` would raise UndefinedColumn on finalidades, so every finalidades load test already covers it | delete |
| `test_taxonomias::test_regiones_carga_el_arbol_real_con_jerarquia` (med) | dup: `TestCargarTodas::test_carga_las_ocho_dimensiones…` | delete |
| `test_convocantes::test_la_cobertura_se_publica_con_su_denominador` | dup: `test_cada_cuota_nombra_su_poblacion` | delete |
| ✔ `test_convocantes::test_una_poblacion_vacia_da_none_y_no_cero` | verbatim copy of `test_organos.py:677`; needs no database | delete; move the other copy out of `db` |
| `test_convocantes::test_no_hay_bandera_para_saltarse_la_guarda` (med); `test_organos::` same | cannot-fail-ish: fails only on a parameter named exactly `forzar` | delete, or assert the exact signature |
| `test_convocantes_esquema`: 8 `_se_acepta` / `_es_valido` tests (med) | dup: `proyectar_convocantes` writes each value in `test_convocantes` | delete |
| `test_cola::test_transicion_invalida_es_un_error_de_ingesta`, `::test_trabajo_es_inmutable` (med) | implementation-detail: nothing catches `ErrorIngesta` there; nothing mutates `Trabajo` | delete |
| `test_cola_esquema::test_no_hay_ultima_pagina`; `::test_la_clave_primaria_es_fuente_y_ventana` (med) | cannot-fail (its own `COLUMNAS`) / dup of the behaviour PK tests | delete |
| `test_cola_esquema::TestLosCincoEstadosEntran` (6 of 7) (med) | dup: `db/cola` writes every state in `test_cola` | keep `las_dos_fuentes` |
| `test_rutas::test_una_convocatoria_sin_concesion_vigente_no_da_fila` | dup: implied by `_filas == esperadas` | delete |
| `test_ruta_vistas::test_las_cuatro_clases_suman_el_total` | cannot-fail: iterates the two rows the siblings pin exactly | delete |
| `test_ficha::test_un_nif_sigue_sin_consultar` | dup: `TestResolver::test_un_nif_no_consulta_nada` | delete one |
| `test_roles_demo::test_una_consulta_de_mas_de_diez_segundos_se_corta` | dup: `TestLosAjustes[chat-statement_timeout-10s]` dominates it, and `pregunta/test_ejecucion.py` covers the path. **Costs 10 s.** | delete |
| `test_roles_demo::test_no_llena_el_disco` (med) | dup: `TestLosAjustes` + `test_ejecucion::test_un_lote_que_pasa_del_disco` | delete |

### comandos: proyección (P = `test_proyeccion.py`, B = `test_proyeccion_boe.py`)

| Test | Why | Action |
|---|---|---|
| P::`TestPurezaEstructural::test_importar_el_modulo_no_carga_httpx…` | never-runs: permanent `xfail(strict)` with a wrong reason (the leak is direct, line 32) | delete, and fix the import instead (§1.7) |
| P::`TestReconciliacion::…taxonomia_completa`; `TestTaxonomiaDeInstrumentosVacia::test_control_positivo…` | dup: `TestExtremoAExtremo` | delete |
| P::`TestTasaDeCuarentenaSobreLaVentana::test_control_positivo_289_de_291…`, `::test_una_ventana_que_se_va_entera…` | dup | delete |
| P::`TestBugsQueNoSeAnotan::…desde_proyectar_ventana` (med) | dup: `test_una_ventana_abortada_por_bug…` also checks the rollback | delete |
| P::`TestUnaRoturaSobreUnaFilaYaResuelta::test_reabrir_no_borra…` | the date bomb (§1.1), and done properly in `tests/db` | delete or fix |
| P: threshold extra points: `test_una_ventana_entera_en_cuarentena_siempre_lanza`, `test_no_hace_falta_suelo_porque…` (med), `test_el_peor_prefijo_medido…`, `test_el_suelo_deja_pasar_la_primera_ventana…`, `test_la_poblacion_distingue_este_umbral_de_sus_vecinos`, `TestLaCuotaDeRangoAEscalaDeAnio::test_control_positivo…` | dup: a monotone guard's border pair already implies them; some lines cannot fail (`450 > 0.04*10000`) | one parametrized table per guard |
| P::`test_las_ventanas_que_fallaron_no_aportan_denominador_y_se_dice` | cannot-fail: holds from the message head alone | delete |
| P::`TestLaCuotaDeRangoSobrePoblacionReal::test_la_corrida_no_puede_salir_limpia…` | dup: same setup as `test_para_la_corrida_nombrando…`; loads 2,739 rows | delete |
| P+B::`test_la_guarda_llamada_suelta_no_trae_parte_y_lo_dice_con_None`, `test_el_parte_parcial_es_una_copia_y_no_el_resumen_vivo` (med) | implementation-detail: by their own docstrings, nothing observable | delete |
| B::`TestReejecutar::test_la_segunda_pasada_no_escribe_nada` | dup: `TestUnRangoDeVerdad::test_la_segunda_pasada_del_rango…` | delete |
| B::`TestLoQueNoSeEntiendeNoSePierde::test_la_cuarentena_se_puede_reprocesar_sin_red` | cannot-fail: the FK makes the join automatic; misnamed | delete |
| B::`TestUnaVentanaVaciaEsUnError::…levanta` (med); `TestLaLineaDeOrdenes::test_un_dia_limpio_sale_0…` | dup: the `_main` tests | delete |
| B::`test_el_0_05_de_bdns_no_se_puede_pedir_prestado`; `test_distingue_de_sus_dos_vecinos`; `test_un_mes_al_20_por_ciento…` (med); `test_un_dia_de_una_sola_formalizacion…` | implementation-detail / dup of `test_el_borde_exacto…` (25 passes, 26 raises) | delete |
| B::`test_las_dos_poblaciones_no_son_la_misma…`; `test_la_cuota_de_rango_no_puede_ver…` (med); `test_el_rotulo_lo_elige_el_desenlace…` | dup: constants compared with each other; driver and `_main` tests | delete |
| B: tuple and `issubclass` membership (`test_las_dos_paradas_estan_en_la_tupla…`, `test_es_un_errorIngesta…`, `test_lo_que_se_anota_es_una_lista_blanca…`) | implementation-detail / dup of `test_un_error_no_previsto_aborta…` | delete |
| B::`test_sube_en_crudo_desde_el_camino_de_rango`; `test_ni_siquiera_una_parada_de_rango_la_puede_adelantar` (med) | dup / cannot-fail (only one window runs before the bug, so neither guard can fire) | delete |
| B::`TestContratoIncoherenteYaNoEs…` (2) (med) | implementation-detail: caught per lot, `str(exc)` never read | delete |
| B: three "union of other tests" (`test_en_el_rango_no_es_un_fallo_de_ventana`, `…con_una_base_de_verdad`, `test_una_rotura_nueva_no_se_cuenta…`) (med) | dup | delete |
| B::`TestLosRetiradosSeInforman::test_resultado_los_lleva_y_por_defecto_son_cero`; the 2 `test_el_resumen_cero_los_trae_a_cero`; `test_resultado_los_lleva_despues_de_reabiertas…` (med) | cannot-fail / implementation-detail (NamedTuple defaults and field order) | build `Resultado` by keyword, then delete |
| B::`TestLaGuardaDeDiaNoCuentaLosParciales` (3); `TestLaGuardaDeRango…::test_la_de_dia_tambien_lo_guarda`; `::test_la_excepcion_guarda_el_valor` (med) | dup / cannot-fail (passing 0 cannot reveal a dropped kwarg whose default is 0); `ParadaDelRango.parciales` is never read in `src/` | delete (and the attribute) |

### comandos: ingestion + red + fuentes

| Test | Why | Action |
|---|---|---|
| `red/test_cliente.py::TestCodificacion::test_cuerpo_no_json_no_se_traga` | dup: `TestCuerpoVacio::test_cuerpo_malformado…` | **turn it into the latin-1 JSON test** (§1.6) |
| `red/test_cliente.py::TestAusenciaEsperada::test_404_de_boe_es_ausencia_no_error`, `TestReintentos::test_agotados_los_reintentos_lanza`, `TestCicloDeVida::test_cerrar_cierra_el_cliente_http` (med) | dup: strict subsets of siblings | delete |
| `fuentes/test_bdns.py::TestTraerTaxonomia::test_finalidades_tiene_21_entradas`, `::test_instrumentos_tiene_6_entradas` (med) | dup: assert fixture length; `test_devuelve_la_url_efectiva…` checks `datos` exactly | delete |
| `fuentes/test_bdns.py::TestContarDia::test_usa_el_mismo_formato_que_recorrer_dia`; `TestReanudarElRecorrido::test_sin_reanudacion…desde_pagina_cero`; `TestRecorrerDia::test_un_dia_que_se_declara_vacio_se_rechaza`; `::test_una_pagina_truncada…` (med, mutated) | dup | delete |
| `fuentes/test_bdns_grandes_beneficiarios.py::TestLaUrlYLosCampos::test_los_campos_declarados_son_los_cuatro_medidos` | cannot-fail: nothing in `src/` reads `CAMPOS_GRANDES_BENEFICIARIOS` | delete the test and the constant |
| `…::TestRecorrido::test_recibir_menos_de_lo_declarado_aborta` | dead-subject (mutated): its branch cannot be reached | delete |
| `…::test_sin_nifcif_no_se_exige_ningun_nif` | dup: `test_el_recorrido_completo…` | delete |
| `comandos/test_barrido.py::TestDiasDelRango` (7) | dup: 3 copy `tests/dominio/test_calendario.py`, 4 only exercise `timedelta`; left behind when the function moved | delete |
| `test_barrido.py::TestCLI::test_sale_con_cero_cuando_no_falla_ningun_dia` (med); `TestCLICompletitud::test_sale_distinto_de_cero_sobre_un_ano…` | dup: "365" and both dates are printed regardless | delete |
| `test_barrido_boe.py::…test_el_transporte_esta_en_el_conjunto_estrecho` (mutated); `::test_las_dos_excepciones_del_sumario_son_hermanas` (med) | implementation-detail: covered by behaviour; `issubclass(…, Exception)` cannot fail | delete |
| `test_barrido_boe.py::…test_sin_5a_y_sin_edicion_nunca_se_colapsan`; `TestElBarridoEsReanudable::test_por_defecto_no_se_vuelve_a_pedir_nada`; `::test_re_observar_vuelve_a_pedirlo_todo` (med) | dup | delete |
| `test_recogida_boe.py::…test_un_dia_sin_5a_no_se_lee_como_una_reejecución` (mutated); `::test_no_se_pide_ningun_anuncio` (med); `::test_un_404_de_anuncio_no_es_ausencia_esperada` (med) | dup | delete / merge |
| `test_conciliacion.py::…test_una_fila_resuelta_es_lo_unico_que_cambia`; `::test_dos_grafias…no_se_cruzan` | dup / cannot-fail (§1.8) | delete |
| `test_conciliacion.py::…test_el_parte_publica_las_discrepancias…` (med) | implementation-detail: counts `print(` in the source | replace with a `_main` run |
| `test_conciliacion.py::…test_la_procedencia_reproduce_la_captura` (med) | existence-only: the capture script exists | delete |

### comandos: reports, pregunta, web

| Test | Why | Action |
|---|---|---|
| `web/test_app::test_cobertura`, `::test_retrasos`, `::test_inicio_son_las_filas_de_periodo…` | dup: strict subsets of `test_paginas::test_cada_linea_del_comando…[PAGINAS]` | delete |
| `web/test_paginas::test_metricas`, `::test_buscar`, `::test_ficha_por_texto_con_candidatas_o_ninguna`, `::test_un_cif_sale_enlazado`, `::test_ficha_con_candidatas` (med), `::test_buscar_sin_texto_es_el_formulario` (med), `::test_ninguna_ficha_de_persona_fisica[/ficha/12345678Z]`, `::test_una_clave_idp_cuenta_como_sin_ficha` (med) | dup: the same routes in `PAGINAS`, or a sibling | delete (move the `isinstance(Candidatas)` guard into `PAGINAS`) |
| `web/test_preguntar::test_mas_de_doscientas` (med) | dup: `test_flujo` + `test_chat_plantilla` cover both halves | delete |
| `web/test_maqueta::test_un_separador_se_oculta_y_no_se_pierde`, `::test_el_libro_de_una_medida_va_oculto_bajo_su_rotulo` (med); `web/test_chat_plantilla::test_el_javascript_es_corto…`, `::test_una_celda_larga_se_parte…` (med) | implementation-detail: exact markup, JS line count, a CSS class at 48 characters | delete |
| `web/test_enlaces::test_por_defecto_sin_enlace_esta_vacio`; `::test_en_el_chat_una_persona_sale_enmascarada_y_sin_enlace` (med) | dup | delete |
| `web/test_forma::test_las_etiquetas_alto_es_bueno_son_las_del_diseno`, `::test_las_etiquetas_neutras` | cannot-fail: restate a `src` constant whose behaviour is pinned elsewhere | delete |
| `pregunta/test_libros::test_cobertura_con_igualdad_sigue_siendo_uno` | dup: the first line of `test_la_cobertura_por_su_filtro` | delete |
| ✔ `pregunta/test_traductor::test_el_tope_de_la_salida_es_512…`, `::test_sin_omitir_envia_todo` | dup: `test_una_respuesta_buena` asserts the full `options` and `messages` | delete |
| `pregunta/test_instrucciones::test_prefijo_horneado_acepta_una_lista` | dup: no code path tells a list from a tuple | delete |
| `comandos/test_metricas::TestCuotaSinNumerador::test_cuota_con_numerador_none_no_lanza` | dup: its output is a substring of `test_la_fila_del_organo_enmascarado_no_lanza` | delete |
| `comandos/test_metricas_ruta::test_la_ruta_ya_no_es_no_computable`, `::test_la_guarda_de_version_no_imprime_ningun_bloque`, `::test_el_ambito_del_suelo_es_de_cada_mes` | dup: whole-output assertions elsewhere | delete |
| `comandos/test_cobertura::test_ninguna_linea_trae_un_porcentaje_sin_su_par`; `test_retrasos::test_ningun_porcentaje_en_la_salida`; `test_convocantes` / `test_organos::test_cada_cifra_sale_con_su_denominador`; `test_rutas::test_no_imprime_ningun_reparto_ni_porcentaje` (med) | dup: the exact-line tests imply them | delete |
| `comandos/test_cobertura::test_no_aplica_migraciones`; `test_retrasos::test_no_aplica_migraciones_y_sale_con_cero` (med) | cannot-fail: they patch `migraciones.aplicar` only, so a `from … import aplicar` would slip past | add `monkeypatch.setattr(cobertura, "aplicar", …, raising=False)` as `test_buscar` does |
| `comandos/test_cobertura::test_exige_la_tabla_de_entidades_que_lee_0016`; `test_retrasos::test_exige_la_vista_de_ventanas…` (med) | existence-only: membership of an entry that cannot change behaviour | delete |

### dominio, parseo, apoyo, guardas, fixtures

| Test | Why | Action |
|---|---|---|
| `parseo/test_anuncios.py::TestLaVersionDelParserSeMueveCuandoLoQueProduceCambia` (4) | dup: each `!=` is implied by `== "/6"` | delete |
| `test_anuncios`: `test_el_importe_guardado_es_el_de_la_adjudicacion…`, `test_un_anuncio_de_un_lote_no_se_convierte_en_tres`, `test_el_punto_final_no_entra_en_el_nif`, `test_la_raiz_5_se_lee_igual_que_la_12` (med), `test_y_no_devuelve_lista_vacia` (med) | dup: the same doc and value asserted exactly elsewhere | delete |
| `test_anuncios::…::test_la_cuarentena_dice_que_invariante_se_rompio` (med) | dup: membership of a 3-value set | merge `== "sin_adjudicatarios"` into the sibling |
| ✔ `parseo/test_concesiones.py::…Ronda4::test_ningun_campo_de_texto_admitido_contradice_su_anotacion` (9) | dominated: its `if isinstance(resultado, Concesion)` body never runs while the sibling (same fields × `_NO_TEXTO` → quarantine) passes | delete |
| `test_concesiones`: `TestCuarentenaPorInvariante::test_instrumento_desconocido`, `TestBeneficiarioConAsteriscoNoInicial::test_asterisco_inicial…`, `…Ronda4::test_la_fila_de_la_re_revision…`, `TestHashes` (2, med), `TestNif::test_nif_mal_digito_de_control…` | dup | delete |
| `test_concesiones::test_nivel2_y_url_br_vienen_rellenos_en_los_600_del_fixture`, `::test_idpersona_siempre_presente…` | frozen-artifact (fixture): no parser code runs | delete |
| `test_concesiones::TestRutaMigracionConcesion` (2), `TestElRecorteDeColumnas…` (3), `test_el_parser_de_nulabilidad_detecta…` (med) | meta-tests of private helpers that only parse frozen 0007 | delete, or switch to `migracion_texto` |
| `dominio/test_nif.py::TestFormaJuridica::test_la_poblacion_de_o1_3_no_es_vacia…`; `TestUnKLMMalformado…::test_y_por_tanto_tampoco_son_una_ute` (3, med) | dup / cannot-fail (`es_ute` is `forma_juridica == "U"`) | delete |
| `test_mascara::TestPredicados::test_inicial_implica_contiene_pero_no_al_reves`; `::test_el_esquema_real_no_tiene_ninguna_guarda_sin_nombre` | dup: by its own docstring | delete / merge the message |
| `test_tipo_entidad`: `test_q_no_tiene_fila…`, `test_v_es_sin_clasificar…`, `test_todo_valor_de_prefijos/excepciones_esta_en_tipos`, `test_ninguna_excepcion_es_sin_clasificar`, `test_hay_exactamente_cinco_tipos`, `TestCruzRoja::test_la_excepcion_gana…` (7) | dup: the exact-dict pins and the loader rejections | delete |
| `test_ruta_concesion::test_las_cuatro_clases`, `::test_el_minimo_es_30`, `::test_el_nombre_del_fichero_empaquetado`, `::test_el_csv_empaquetado_existe` | dup / existence-only | delete |
| ✔ `test_clasificador_ruta::test_solo_regex_v1_reclama_la_matriz_de_prueba`, `…_de_febrero` | cannot-fail: asserts the keys of a dict literal defined in the same file (line 259) | delete |
| `test_convocante::TestEsTotalYDeterminista` (2); `test_dominio_politica::test_hacienda_no_tiene_fila_a_proposito` | dup / cannot-fail (calling a stateless function twice; checks the test's own map) | delete |
| `apoyo/test_escaner_red::TestConstanteCompartida` (2); `apoyo/test_puntos_de_entrada::test_hay_puntos_de_entrada_que_contar` | dup | delete |
| `fixtures/test_poblaciones`: `test_extraer_nif_los_publica_de_verdad` (3), `test_la_segunda_condicion_del_corte_2_no_es_redundante`, `test_la_muestra_p4_tiene_las_cuotas…`, `test_la_prueba_p5_tiene_las_cuotas…` | dup: identical to `test_nif` / `test_ruta_concesion` | delete |
| `test_poblaciones::TestListaCurada` (3 vacuous), `TestNingunaPersonaFisica::test_lo_declarado_como_fabricado_cuadra…` (med) | cannot-fail: `ENTIDADES_SIN_NIF_FABRICADAS` is `{}`; the `if sinteticos` branch never runs | delete; check inside the capture script |
| `test_poblaciones`: header and metadata checks (~10) (med) | frozen-artifact (fixture): URL strings and arithmetic of JSON frozen since 2026-09-13 | one sha256 pin per frozen fixture |
| `fixtures/test_muestrear…_febrero`: `test_sin_ventana…`, `test_con_ventana…`, `test_la_semilla_de_febrero_no_es_la_de_enero` (med) | dup: `TestMainFebrero` end to end | delete |

### bdd: vacuous steps (independent of §3)

| Step or scenario | Why | Action |
|---|---|---|
| ✔ About 12 "nothing returned" lines, e.g. `assert "resumen" not in contexto_recorrido` (`test_ingesta_de_un_dia.py:231`, `:237`, `:262`), `"estado"`, `"cobertura"`, `"resultado" not in contexto` | cannot-fail: the When assigns only if the call returns; when it raises, Python guarantees the key is absent | delete the lines |
| conteo-fallido: "never folded into a sum" | cannot-fail: the summing loop lives in the When (`_acumula_total`), not in production | bind to a real aggregator, or delete |
| vacío-sospechoso: "refusal before complete" | cannot-fail: its only real assert is the sibling's | delete |
| nada-filtra `@red`: reported count vs 26143 | can only fail on a network error; `cliente.py:211` already enforces the int | fold the drift warning into "unrecognised parameter" |
| "it is not returned as a Concesion"; "one of them has a null nivel3"; "its nif is the string the source published"; P2's `When the base is asked: pass`; `assert documentado > 0` (unidad-6 `@red`); the `pytest.raises` on the test's own stub (unidad-7 `@red`) | cannot-fail: they assert the test's own setup | delete |
| unidad-6 mega-day Outline row `2025-12-01` | same code path as the `2025-11-03` row | drop the row |

---

## 5. Weak: keep, but rewrite

- **Version pins** (`parseo` `PARSER_VERSION ==` ×2, `test_clasificador_ruta::test_constantes`). They catch a changed string. They do not catch changed output without a bump, which is the defect they exist for. Pin a digest of `parsear`/`fila_hash` output over the fixtures, keyed by version.
- **Hand catalog snapshots** (`TestColumnasNotNull` ×3, the `TestCompletitud…` lists). Derive the expected NOT NULL set from the NamedTuple `| None` annotations instead of hand lists.
- **`comandos/test_cobertura::test_exige_la_vista_de_ventanas_que_lee_0017`, `::test_exige_la_cola_que_lee_0021`.** These entries do matter. Replace the membership check with "migrate to N−1, expect exit 2 naming the table", as `test_retrasos` and `test_buscar` already do.
- **`web/` markup assertions that stand for real rules** (navigation highlight, `text-transform`, right-aligned number columns, the empty-table text). Assert visible text and `href`/`role`/`aria`, as `lineas_de` does.
- **`pregunta/test_flujo`.** The two `pg_sleep(11)` tests cost 20 s; merge them into one. `test_la_linea_de_registro` checks only the key set; assert the values.
- **`fixtures/test_fixtura_boe.py`.** The exact counts (51, 71, 51/35, 4/2) are edited at every fixture addition. Derive them from the listing; keep the personal-data assertions.
- **`fixtures/test_muestrear…::test_la_consulta_filtra_por_fecha_de_concesion`.** It checks exact SQL substrings, yet it is the only coverage of the window filter. Replace it with a db test that seeds rows inside and outside the window.
- **`db/test_observaciones_boe`, both `test_el_orden_es_el_del_calendario`.** ENERO is already sorted, so calendar order and a sort look the same. Use a shuffled calendar.
- **`db/test_migraciones::test_editar_la_0013_real_ya_aplicada_lanza`.** It copies and applies all 31 migrations for one message check. Add `match=` to the sibling, then delete it.
- **`comandos/test_proyeccion_boe::test_la_cuarentena_se_reprocesa_desde_l0_sin_una_sola_peticion`.** The name promises zero requests, but nothing rigs the network. Add the socket-explode patch.
- **`dominio/test_nif::test_las_diecisiete_letras…`, `::test_no_hay_ninguna_letra_repetida…`.** They read the generated column from the file that last defines the NIF CHECK, not from the file that last defines the column. That is a latent bug: look up the column's own latest migration.

## 6. Systemic changes that would stop this from coming back

1. **Apply the mutate-and-see-red rule to unit tests, not only to BDD scenarios.** Every docstring that claims a kill in §1.8 would have failed it.
2. **When a review round adds a stronger test, delete the weaker one it subsumes in the same commit.** This is the single biggest source of duplicates (esquema point tests under the corpus sweeps; positive controls under exact pins).
3. **One positive control per table.** About 60 `_se_acepta` tests insert the default row unchanged.
4. **Pin artefacts, don't re-read them.** Use one sha256 manifest for frozen migrations and one for frozen fixtures, instead of regexes over their contents.
5. **Shared scaffolding goes in `tests/apoyo/`**: `ConexionQueNoSeCierra`, the SQL spy, the socket rig, the seeders. That makes the "BDD imports no test module" rule true again.
6. **Mark `db` per test, not per file.**

## Cost

The full offline run ended with 4,100 passed, 12 deselected and 1 xfailed. It took 19m48s, inflated because ten reviewers were running Docker tests at the same time.

- **Four tests take 10 s each.** They are `pregunta/test_flujo.py` ×2, `db/test_roles_demo.py::…mas_de_diez_segundos…` and `pregunta/test_ejecucion.py::test_el_tiempo`. §4 and §5 delete or merge three of them, saving 30 s.
- **The planner tests** (`TestElIndiceQueSirveAlPasoDeLapidas`, 3 × ~3 s) fill 51,100 rows each time.
- **The dominant cost is per-test setup, at about 1.1–1.4 s per db test.** `conexion_bd` creates a new database, and 57 `conn` fixtures then apply all 31 migrations into it. A migrated **template database**, built once per session and then used per test as `CREATE DATABASE … TEMPLATE …`, would keep the same isolation for a fraction of the setup. That matters more than any deletion here, because there are about 1,900 db tests.

## Method

Each reviewer received the same brief: AGENTS.md, `pruebas.md`, the frozen-migration facts, and the rule that operator-facing text is product. The brief said to flag a test only with either a named covering test or a concrete reason the assertion is vacuous; anything uncertain went to a separate "weak but keep" list. Reviewers ran their slices (`uv run pytest <files>`, Docker present, all green). One reviewer confirmed some claims by mutation, through a plugin outside the repo. I re-checked the ✔ items against the code. Counts are approximate (parametrized cases are grouped).
