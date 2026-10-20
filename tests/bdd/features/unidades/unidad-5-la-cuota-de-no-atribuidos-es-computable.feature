Feature: The cuota of no atribuidos is computable, and it is not zero
  The second done-criterion of unit 5. "Computable" means the base can be
  asked at any moment without reprojecting anything, so the When here
  projects and the Thens call the three public cuota functions against the
  same connection afterwards.

  **The population is named because without it the figure asserts nothing.**
  Global Constraint 6, and it has a price tag in this project: "84.2%" cost
  an earlier session a wrong decision, because 505/600 over the whole day
  are 199/291 over the organisations, which is the only population that
  reaches L1. The `Cuota` type carries numerador, denominador and the name
  of the population together for exactly that reason, and these scenarios
  read all three.

  **And it is not zero, which is why the fixture is not the day of units
  2-4.** `concesiones_2026-09-03.json` has zero records without NIF over 291
  organisations: a scenario asserting "the cuota is 0%" over that population
  passes forever and watches nothing. `organizaciones_2025-11-20.json` is
  the verbatim, integral day that carries 144 of 2,739 -- 5.257% of the
  records and 2.474% of the money.

  Those two percentages are **not the same figure**, and the last scenario
  exists to keep them apart: the no atribuidos of this day are
  proportionally more numerous than rich, so publishing one of the two in
  place of the other gives a different impression of the same day. A
  scenario that only checked "the money cuota is computable" would pass
  with `cuota_de_dinero_no_atribuido` returning the record cuota.

  Each Then recounts the numerador and the denominador against `concesion`
  with its own SQL and requires the published cuota to agree. Asking the
  module both for the figure and for the proof of the figure is the defect
  this unit keeps paying for.

  @db
  Scenario: The cuota of no atribuidos is 144 of 2739, recounted against concesion
    Given the 2739 organisations of the day 2025-11-20 are current in L1
    When the entidad dimension is projected
    Then the cuota of no atribuidos is 144 of 2739, recounted against concesion
    And the cuota is not zero, and it names its population
    And it is computable again without projecting anything

  # El contrapeso: los 144 no atribuidos no son un cubo. Cada `idPersona`
  # distinto es su propia entidad, y fundirlos perdería las 114 concesiones
  # de un solo beneficiario dentro de un agregado sin nombre.
  @db
  Scenario: The no atribuidos are not fused into a single synthetic entidad
    Given the 2739 organisations of the day 2025-11-20 are current in L1
    When the entidad dimension is projected
    Then the entidades without nif are one per distinct idPersona of the concesiones without nif
    And there is more than one of them, and none of them carries a fabricated nif, forma_juridica or es_ute

  @db
  Scenario: The money of the no atribuidos is its own cuota, over ayuda_equivalente
    Given the 2739 organisations of the day 2025-11-20 are current in L1
    When the entidad dimension is projected
    Then the cuota of dinero no atribuido is the ayuda_equivalente without nif over the total, recounted against concesion
    And it is 2.474 per cent, a different figure from the 5.257 per cent of the records
    And it names ayuda_equivalente in its population, never importe
