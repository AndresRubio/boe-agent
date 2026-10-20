Feature: The conciliación publishes its cobertura, with a denominador, or it is not a conciliación
  The first done-criterion of unit 6, corrected by measurement: *per-entity
  totals reconcile against `grandesbeneficiarios` **summing
  `ayudaEquivalente`**, and the conciliación publishes its cobertura with a
  denominador*.

  **The trap of this unit, named before it was written.** A conciliación
  that reports "they all match" over the dozen entities it managed to cross
  is not a conciliación -- it is face 5 of this project's defect (*a broken
  sweep returns zero and the zero reads as clean*) wearing a report. The
  case that matters most is L1 empty: the output says
  `discrepan: 0 de 4` -- the exact shape of "everything checks out" -- and
  next to it `COBERTURA (comparadas): 0 de 4 (0.000 %)`, and the CLI exits
  non-zero. Over the real population those two figures are `0 de 32.934`.
  The last scenario here runs that CLI. Since Decision B (2026-10-14), which
  keeps one copy of each test, the two lines of the report, the four states
  and the denominador of every cuota over L1 empty are pinned by
  tests/comandos/test_conciliacion.py::TestDeExtremoAExtremo::
  test_con_l1_vacio_la_cobertura_es_cero_y_no_hay_discrepancias; the partial
  cobertura (2 de 4, and 1 de 4 conciliada, never 1 de 2) by
  test_los_estados_salen_de_los_datos_y_no_de_una_etiqueta in the same
  class; and the población with no row of the ejercicio by
  TestLaCoberturaVaPegadaAlResultado::
  test_una_poblacion_vacia_no_es_una_conciliacion_con_cobertura_cero.

  **Where the población of each scenario comes from**, because a scenario
  whose población cannot make it fail is the house's favourite way of
  fooling itself:

  - `grandesbeneficiarios_2026-09-13.json` -- 18 verbatim rows of four real
    organisations, four of them with `ejercicio=2025`. Its four entities
    were chosen for the four states they make reachable: U02560001 matches
    to the cent, Q2866001G discrepa because its L1 fixture is thinned
    (1.925 of 5.867), and A85309219 and Q2818002D have no counterpart in L1
    at all. Nothing is fabricated in it.
  - `organizaciones_2025-11-20.json` -- the verbatim, integral day of 2.739
    organisations that unit 5 already uses, 2.207 of them with an
    extractable NIF.

  **The column clause has no natural instance in the two per-NIF fixtures,
  and that is measured, not assumed.** Over `concesiones_nif_U02560001.json`
  and `concesiones_nif_Q2866001G.json`, `importe` and `ayudaEquivalente`
  are equal in every single record, so "matches to the cent" passes just as
  well over a module that sums the wrong column: exactly the empty
  acceptance criterion this whole file exists to avoid. The day of
  2025-11-20 is where the two columns come apart on real data -- **72 of its
  2.739 records, over 66 of its 2.207 entities with NIF**, for a difference
  of 9.752.942,87 € on one day -- so the column scenario runs there, and its
  second Then recounts that divergence from `concesion` so that the day the
  source stops publishing it, the scenario says so instead of passing
  silently.

  Every Then recounts against `concesion` with its own SELECT, or reads the
  text of `informe()`. `ResultadoConciliacion` is the report of the thing
  under judgement; asking it both for the figure and for the proof of the
  figure is the defect this project keeps paying for.

  @db
  Scenario: The totals are summed over ayuda_equivalente, never over importe
    Given the 2739 organisations of the day 2025-11-20 are current in L1
    And an agregado whose ayudaETotal is each NIF's ayuda_equivalente, recounted from concesion
    When the ejercicio 2025 is reconciled against L1
    Then every row of the agregado casa al céntimo, over the whole población
    And 66 of those entidades publish an importe that differs from their ayuda_equivalente
    And the difference between the two columns over the day is not zero

  # El cruce es por NIF y por `idPersona`, y no hay una tercera clave. El
  # nombre no es una clave ni siquiera "sólo para los que no casan".
  @db
  Scenario: A row that only shares the nombre with an entidad of L1 stays uncrossed
    Given the 2739 organisations of the day 2025-11-20 are current in L1
    And an agregado row that carries the nombre of one of them and no NIF and no idPersona
    When the ejercicio 2025 is reconciled against L1
    Then that row is sin clave cruzable and carries no total from L1
    And the entidad whose nombre it copied is in L1 with its own total

  # La conciliación es el segundo modo de sólo lectura del proyecto y copia
  # al primero: lo que necesita de la base lo COMPRUEBA, no lo fabrica.
  # `0007` y `0008` no se han aplicado a ninguna base y aplicarlas congela
  # sus checksums para siempre (decisiones O6-1 y O6-2).
  @db
  Scenario: The CLI over a base without L1 says what is missing and applies no migración
    Given a base with only the migraciones up to 0006 applied
    When the ejercicio 2025 is reconciled through python -m boe_agent.comandos.conciliacion
    Then it exits non-zero naming the tablas it cannot read
    And the migraciones the base had applied are exactly the ones it still has, row by row

  @db
  Scenario: The CLI exits non-zero when the cobertura is not complete
    Given the 4 rows of ejercicio 2025 of grandesbeneficiarios, and nothing in L1
    When the ejercicio 2025 is reconciled through python -m boe_agent.comandos.conciliacion
    Then it exits non-zero, and the informe it printed carries the cobertura and its denominador
