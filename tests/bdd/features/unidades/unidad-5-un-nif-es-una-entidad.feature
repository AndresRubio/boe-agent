Feature: One NIF is one entidad, whatever its grafías
  The first done-criterion of unit 5: "Q2866001G resolves to exactly one
  entidad across all its grafías". The NIF is the only key (decision 2 of
  ingestion/00-decisions.md), and this is the place where that decision is
  easiest to violate for convenience -- normalising, casefolding or
  fuzzy-matching a nombre would either split one entidad into dozens or
  fuse two distinct ones, and both errors are invisible once written.

  **No scenario here asserts a number of grafías, and that is deliberate.**
  "42" was a property of a moving window; the full history of this same NIF
  gives 133, and the fixture holds 133. A scenario that pins a cardinal
  rots on its own the next time the source moves. What is asserted instead
  is the **relation**: the grafías retained for the entidad are exactly the
  distinct beneficiario_raw of its current concesiones, no more and no
  fewer. That is strictly stronger than any count -- a count of 133 is
  satisfied by 133 wrong strings -- and it does not expire. The ">1"
  assertion that follows it is a positive control, not a cardinal: without
  it the relation would be satisfied by a single grafía and the scenario
  would pass on a population that exercises nothing.

  Every Then reads `entidad` and `entidad_nombre` with its own SELECT, and
  compares them against `concesion` with a second one. Nothing here is
  accredited by `ResultadoEntidades`, which is the report of the very thing
  under judgement: in unit 4 a reprocess that reprojected nothing reported
  289 admitted and an empty quarantine while the table held 2 records
  instead of 291.

  @db
  Scenario: The current concesiones of NIF Q2866001G resolve to a single row of entidad
    Given the concesiones of the NIF Q2866001G are current in L1
    When the entidad dimension is projected
    Then entidad holds exactly one row, and its nif is Q2866001G
    And its grafías are exactly the distinct beneficiario_raw of its current concesiones
    And more than one grafía was retained, so the relation is not met by a single nombre
    And the veces of every grafía equal the current concesiones that carry it
    And its nombre_preferido is the grafía that most current concesiones carry

  # El criterio dicho por el lado que importa: lo que NO puede pasar. Un
  # nombre no es jamás una clave, y la forma barata de romperlo es quitar
  # el primer token del `beneficiario_raw` -- que es el NIF -- y agrupar
  # por el resto: dos NIF distintos bajo el mismo nombre se fundirían en
  # una sola entidad y el reparto seguiría teniendo aspecto normal.
  #
  # La pareja NO es sintética, y por eso el escenario está sobre el día
  # entero y no sobre dos filas fabricadas: medido sobre las 2.739
  # organizaciones de 2025-11-20, G14062277 y G37221959 publican el mismo
  # nombre -- "COMUNIDAD DE REGANTES DEL CANAL DE LA MA", truncado así por
  # la propia fuente -- y son dos entidades distintas. Es la única pareja
  # del día: 1 nombre compartido sobre 2.207 NIF distintos. Un nombre
  # compartido es raro, y es exactamente por eso que un test lo necesita.
  @db
  Scenario: Two different NIFs that publish the very same nombre stay two entidades
    Given the 2739 organisations of the day 2025-11-20 are current in L1
    When the entidad dimension is projected
    Then G14062277 and G37221959 are two rows of entidad, each keyed by its own nif
    And each of them keeps its own grafía, and neither carries the other's
