Feature: ninguna cifra sin su companera

  @db
  Scenario: cada libro trae su fila de cuarentena con denominador propio y sin porcentaje
    Given a current 'concesion' row and a current 'contrato' row, each with an open quarantine row of its own
    When 'v_cobertura' is read
    Then it has a 'cuarentena' row for 'concesiones' and for 'contratos', each with its own denominator, and no 'porcentaje' column
