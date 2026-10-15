Feature: The rango knows which days were never attempted, and an incomplete rango never exits 0
  The fourth done-criterion of unit 6, and the PLAN says plainly that
  without it the other three are falsifiable. At 365 days **the dominant
  failure mode is the day that was never attempted**, not the day that
  failed -- and that day is counted by nothing: relaunching the backfill as
  `2025-07-20 2025-12-31` printed `{'dias': 165, 'fallos': 0}` and exited 0
  over a year with 200 days nobody had looked at (instance C-43).

  **The cero-por-vacío and the cero-por-roto, told apart structurally.**
  The first scenario carries this file, and it has a counterweight on
  purpose: an empty book over a year gives `cubiertos: 0` and
  `completo: False`; a book with 365 `vacia` rows gives `cubiertos: 0` and
  `completo: True`. **Both have `cubiertos: 0`.** Only one is complete, and
  which one it is does not depend on a convention anybody could change by
  accident -- it depends on which of the five states the days fell into,
  and those five are checked to add up to the calendar, never to the rows
  of the book. Since Decision B (2026-10-14), which keeps one copy of each
  test, the counterweight -- the year of `vacia` that is complete and gives
  no motivo de salida -- is tests/comandos/test_barrido.py::
  TestCompletitudDelRango::
  test_un_ano_entero_de_dias_vacios_confirmados_si_es_completo.

  **Where the población comes from.** The book is written through
  `conteos.registrar_observacion`, one row per day, which is the only way
  any row ever reaches `conteos_dia`; the days left out are left out. The
  denominador is `dias_del_rango`, the calendar -- so there is no way to
  ask for a rango of zero days and be told it is complete. 365, 200 and 165
  are not measurements of anything out there: they are the year and the
  split that produced C-43, and the scenario states them as its own
  población.

  **And the guard the unit added on top, C-44.** `--completitud` is
  announced as *"it sweeps nothing, zero requests to BDNS"*, and **both
  claims are true**. Between the two of them they hid the most irreversible
  action in the project: `aplicar()` ran before the mode was branched on,
  so asking about the completitud of 2025 against the persistent base
  --which has `0001`..`0006` and nothing more-- would have applied `0007`
  and `0008` and frozen their checksums, whole file and comments included,
  for ever. Owner decisions O6-1 and O6-2 reserve that gesture to him. The
  two halves are checked separately, because an announced safety that is
  true is exactly what made this one survive: the last scenario below rigs
  every socket, and the other half -- the mode applies no migración and
  writes nothing, whatever the base is missing -- lives since Decision B in
  tests/comandos/test_barrido.py::TestCompletitudEsDeSoloLectura: one test
  over a writable half-migrated base whose migration book must not move,
  one where the session is READ ONLY and PostgreSQL refuses any write, and
  where a base without the book or without L0 is told what is missing.

  @db
  Scenario: A year whose book holds only 165 of its days reports the 200 that were never attempted
    Given a book with a vacía observación for each day of 2025 from 2025-07-20
    When the completitud of the rango 2025-01-01 .. 2025-12-31 is asked
    Then 200 of the 365 days were never attempted, and they are reported as contiguous tramos
    And the five states add up to the 365 days of the calendar
    And the rango is not completo, and the motivo de salida names the tramo and its denominador

  # **El rango es de cinco días y el día va en medio, y eso es la
  # instancia 48 del defecto de la casa.** Este escenario preguntaba por
  # `2026-09-03 .. 2026-09-03`: la ventana y los dos extremos del rango
  # eran la misma cadena, así que «the motivo de salida names the day» lo
  # satisfacía la guarda de cierre --que sólo imprime `[desde, hasta]`--
  # con la rama entera borrada. Los cuatro vecinos van como `vacía`
  # porque un día vacío no aporta motivo: el único motivo que este rango
  # produce sigue siendo el del día sin respaldo, y ahora su nombre no
  # puede venir de un extremo.
  @db
  Scenario: A day the book calls traído and L0 does not sostener is not cubierto
    Given a book that says 2026-09-03 was ingerida, and nothing in L0
    And a vacía observación for the other 4 days of 2026-09-01 .. 2026-09-05
    When the completitud of the rango 2026-09-01 .. 2026-09-05 is asked
    Then the day counts as sin respaldo en L0, 1 de 5, and not as cubierto
    And the rango is not completo, and the motivo de salida names the day

  @db
  Scenario: The completitud mode asks the fuente for nothing at all
    Given a book with a vacía observación for each day of 2025 from 2025-07-20
    And every socket and the HTTP client are rigged to explode if touched
    When the completitud of 2025 is asked through python -m boe_agent.comandos.barrido --completitud
    Then it exits non-zero, and what it printed carries every cifra with its denominador
    And the 200 days never attempted are named in what it printed
