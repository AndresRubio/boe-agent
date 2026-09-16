Feature: The volume of L1 is measured with its denominador, or it is not measured
  The third done-criterion of unit 6 -- *the L1 volume of 2025 is measured
  and recorded* -- said the only way it means anything. A volume is a
  numerador; **`08-measurements.md` said 3-4 M rows and the measurement
  says ~0,9 M**, and the disagreement is not one of estimation but of a
  missing denominador: the spec reasoned that *"roughly half the remainder
  are individuals"*, and measured outside the mega-days the masked physical
  persons are **90 %**, not half (92,3 % on 2025-07-15, 90,1 % on
  2025-06-30, 61,1 % on 2025-01-01). A figure published without the
  population it came out of is how a number gets to be wrong by a factor of
  four for as long as it likes.

  So what earns a scenario here is not a number but the machinery that
  makes the number inseparable from its denominador: `paginas_redactadas.cobertura`, which
  answers the sentence `05-scope-rules.md` asks the project to be able to
  publish -- *"of the N records of the day, M were physical-person
  beneficiaries excluded by scope"* -- **and refuses to answer at all when
  it cannot reconcile it**, and the reconciliation of `ResultadoVentana`,
  where every record read has exactly one destination.

  **The población, and why it can fail.** `concesiones_2026-09-03.json`:
  600 verbatim records of one day, of which **291 are organisations and 309
  are masked**, ingested through `paginas_redactadas.guardar_pagina` in the three real
  pages of pageSize 200 -- 95 + 85 + 129 discards, the real per-page split
  and not three equal thirds -- and projected through
  `proyeccion.proyectar`. The discard is 51,5 % of the day, so a scenario
  over this population cannot be satisfied by a volume that ignores the
  discard: 291 and 600 are far apart. A discard counter stuck at 0 leaves
  `recibidos != total_elements` and `cobertura` refuses; a projection that
  lost records leaves the reconciliation short.

  The second scenario is the one that separates a volume from a smaller
  volume: with one page gone, the only honest answers are "the whole
  figure" or "no figure", and the third -- a number that quietly got
  smaller -- is the one this project has already published by accident
  (281/299/580 for a day that had shrunk to 380).

  @db
  Scenario: The volume L1 holds for a day is published with its denominador and its población
    Given the 600 records of 2026-09-03 are in L0 in their three real pages
    And the instrumentos taxonomy is loaded whole
    When the day is projected into L1
    Then L0 declares 291 registros and 309 descartados over 600 recibidos, and 600 is the total the fuente declared
    And concesion holds exactly the 291 that L0 sostiene, counted against the table
    And the descartados are more than a third of the day, so the volume is not the total

  @db
  Scenario: A volume that does not reconcile is not published smaller, it is not published
    Given the 600 records of 2026-09-03 are in L0 in their three real pages
    And one of the three pages is missing from L0
    When the cobertura of the day is asked
    Then L0 refuses to declare it, naming the ventana
    And no smaller figure is returned in its place

  # Toda fila leída tiene exactamente un destino, y los leídos se
  # recuentan contra L0, no contra el propio bucle de la proyección.
  @db
  Scenario: Every record read has exactly one destination, so no volume can go missing
    Given the 600 records of 2026-09-03 are in L0 in their three real pages
    And the instrumentos taxonomy is loaded whole
    When the day is projected into L1
    Then the leídos equal the nuevas plus sin cambios plus corregidas plus reparseadas plus cuarentenados
    And the leídos are the registros L0 sostiene for the day, not a count of its own

  # **El escenario de arriba, sobre un día sano, reparte 291 = 291 + 0 + 0
  # + 0 + 0**: cuatro de sus cinco ramas no tienen población, así que una
  # mutación que tirase cualquiera de esos cuatro sumandos no lo movería
  # -- la cara 4 del defecto de la casa, una rama a la que no llega
  # población lo pasa todo sin existir. Este segundo reparte 291 = 2 + 289
  # sobre la misma población y la misma reconciliación.
  @db
  Scenario: The same reconciliation holds when most of the day goes to cuarentena
    Given the 600 records of 2026-09-03 are in L0 in their three real pages
    And the instrumentos taxonomy is loaded without its dominant instrumento
    When the day is projected into L1
    Then the leídos equal the nuevas plus sin cambios plus corregidas plus reparseadas plus cuarentenados
    And the reparto has población in two branches: 2 nuevas and 289 cuarentenados
    And the leídos are the registros L0 sostiene for the day, not a count of its own
