Feature: The rango knows which days were never attempted, and an incomplete rango never exits 0
  The fourth done-criterion of unit 6, and the PLAN says plainly that
  without it the other three are falsifiable. At 365 days **the dominant
  failure mode is the day that was never attempted**, not the day that
  failed -- and that day is counted by nothing: relaunching the backfill as
  `2025-07-20 2025-12-31` printed `{'dias': 165, 'fallos': 0}` and exited 0
  over a year with 200 days nobody had looked at (instance C-43).

  **The cero-por-vacío and the cero-por-roto, told apart structurally.**
  The two scenarios that carry this file are the first two, and they are a
  pair on purpose: an empty book over a year gives `cubiertos: 0` and
  `completo: False`; a book with 365 `vacia` rows gives `cubiertos: 0` and
  `completo: True`. **Both have `cubiertos: 0`.** Only one is complete, and
  which one it is does not depend on a convention anybody could change by
  accident -- it depends on which of the five states the days fell into,
  and those five are checked to add up to the calendar, never to the rows
  of the book.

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
  two scenarios below check the two halves separately, because an announced
  safety that is true is exactly what made this one survive.

  @db
  Scenario: A year whose book holds only 165 of its days reports the 200 that were never attempted
    Given a book with a vacía observación for each day of 2025 from 2025-07-20
    When the completitud of the rango 2025-01-01 .. 2025-12-31 is asked
    Then 200 of the 365 days were never attempted, and they are reported as contiguous tramos
    And the five states add up to the 365 days of the calendar
    And the rango is not completo, and the motivo de salida names the tramo and its denominador

  # El contrapeso, y es el que separa el cero-por-vacío del cero-por-roto:
  # los dos tienen `cubiertos: 0` y sólo uno está completo.
  @db
  Scenario: A year every day of which the fuente declared vacío is completo with zero cubiertos
    Given a book with a vacía observación for each of the 365 days of 2025
    When the completitud of the rango 2025-01-01 .. 2025-12-31 is asked
    Then 365 of the 365 days are vacíos and none is cubierto
    And the rango is completo, and no motivo de salida is raised for that rango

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

  # C-44, sobre el estado REAL de la base persistente: `0001`..`0006`
  # aplicadas, `0007` y `0008` nunca aplicadas a ninguna base. Sobre una
  # base con las ocho puestas, «no aplica migraciones» no se distingue de
  # «no había ninguna que aplicar», así que el escenario no existiría.
  @db
  Scenario: The completitud mode answers over a half-migrated base and applies no migración
    Given a base with only the migraciones up to 0006 applied
    When the completitud of 2025 is asked through python -m boe_agent.comandos.barrido --completitud
    Then it exits non-zero because the 365 days of the year were never attempted
    And the migraciones the base had applied are exactly the ones it still has, row by row

  # La otra mitad: lo que el modo necesita lo COMPRUEBA en vez de
  # fabricarlo. Fabricar el esquema para poder contestar «no hay nada» es
  # la tercera salida, y es la que convierte una pregunta en un cambio
  # irreversible.
  @db
  Scenario: The completitud mode over a base without the tables says what is missing and applies nothing
    Given a base with only the migraciones up to 0003 applied
    When the completitud of 2025 is asked through python -m boe_agent.comandos.barrido --completitud
    Then it exits non-zero naming the tablas it cannot read
    And the migraciones the base had applied are exactly the ones it still has, row by row

  @db
  Scenario: The completitud mode asks the fuente for nothing at all
    Given a book with a vacía observación for each day of 2025 from 2025-07-20
    And every socket and the HTTP client are rigged to explode if touched
    When the completitud of 2025 is asked through python -m boe_agent.comandos.barrido --completitud
    Then it exits non-zero, and what it printed carries every cifra with its denominador
    And the 200 days never attempted are named in what it printed
