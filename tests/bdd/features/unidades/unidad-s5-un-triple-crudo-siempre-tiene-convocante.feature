Feature: un triple crudo siempre tiene convocante
  There is no FK from `concesion` to `convocante_grafia` -- `0012` names the
  same write-order reason `01-model.md` gives for `-> entidad`. What
  substitutes for the FK is this: after a projection, every raw triple of a
  current `concesion` row has a row in `convocante_grafia`. The comparison
  has to be `IS NOT DISTINCT FROM`, not `=`: with a bare `=`, the 12 of 421
  measured convocantes whose `nivel3` is NULL would pass this check while
  sitting uncovered.

  @db
  Scenario: toda concesión vigente queda cubierta
    Given the current concesion rows carry 3 distinct raw payer triples
    And one of them has a null nivel3
    When the convocante dimension is recomputed
    Then every current concesion row has a row in convocante_grafia
    And the command reports coverage with its denominator
