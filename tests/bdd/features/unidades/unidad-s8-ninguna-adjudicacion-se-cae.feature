Feature: ninguna adjudicacion se cae

  @db
  Scenario: un NIF nulo sale marcado y no descartado
    Given a current 'contrato' row with a null 'nif_adjudicatario'
    When 'v_adjudicacion' is read
    Then the row appears flagged 'adjudicatario_sin_clave' and is not dropped
