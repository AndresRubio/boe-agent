Feature: el rollup no sirve importe

  @db
  Scenario: la columna facial no llega a la superficie que se agrega
    Given a current 'concesion' row whose 'importe' and 'ayuda_equivalente' differ
    When 'v_concesion_rollup' is read
    Then the row carries 'ayuda_equivalente' and the view has no 'importe' column
