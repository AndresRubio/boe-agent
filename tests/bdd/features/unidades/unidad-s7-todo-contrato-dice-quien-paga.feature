Feature: todo contrato dice quién paga
  `nif_organo` es nullable en `contrato` -- no todo anuncio publica
  comprador -- así que la cobertura de esta dimensión necesita dos cuotas y
  no una: cuántos contratos con comprador quedan cubiertos por `organo`, y
  cuántos de los contratos vigentes traen comprador siquiera. Fundirlas en
  una sola cifra publicaría el 100% sobre una tabla donde una fila no trae
  comprador.

  @db
  Scenario: la cobertura del comprador sale con sus dos denominadores
    Given the current contrato rows carry 3 distinct nif_organo and one row with none
    When the organo dimension is recomputed
    Then every current contrato row with a nif_organo has a row in organo
    And the command reports buyer coverage and rows-with-a-buyer as two separate quotas
