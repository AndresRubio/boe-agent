Feature: la dimensión nunca borra
  `0012`'s comment (b) says a convocante that stops appearing among the
  current rows of `concesion` is not deleted and gets no tombstone -- unlike
  a versioned table, there is nothing to version here: it keeps its row,
  with its recuentos at zero. A convocante that disappears from the source
  is a fact about `concesion`, and it already shows in the recuento going
  to zero; erasing the row would throw away that a payer with this exact
  key was ever observed at all.

  @db
  Scenario: un convocante que deja de aparecer conserva su fila a cero
    Given a projected convocante dimension, and then every concesion of one of its convocantes buried in L1
    When the convocante dimension is recomputed
    Then the row for that convocante is still there, with concesiones_vigentes at zero
    And its grafías are still there too
