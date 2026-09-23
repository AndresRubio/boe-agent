Feature: ninguna métrica sin sus compañeras
  S8 trazó la línea: S8 no publica ninguna métrica; publica las dos
  poblaciones sobre las que una métrica se calcularía y las compañeras que
  toda métrica tendrá que llevar. P7 publica las métricas y hace que ese
  llevar sea estructural, no una buena costumbre.

  Cada vista `v_metrica_*` nombra su `libro` en la primera columna, y el
  informe no puede imprimir una métrica sin imprimir justo debajo las filas
  de `v_cobertura` de ese libro. Ninguna vista de métrica define una cifra
  de cobertura propia: la cobertura vive en un solo sitio.

  Una cuota nunca sale como porcentaje suelto: sale como par, `n/d = %`,
  para que quien la lea vea de qué denominador sale. Un beneficiario sin
  NIF no se funde con los demás sin NIF: cuenta una vez por idPersona.

  Y contar registros no es contar euros, ni una subvención es gasto: la
  composición del dinero lleva el aviso de prioridades antes de su primera
  fila, porque sanidad y defensa no se financian por subvenciones.

  @db
  Scenario: A convocante's concentration is exact and the no-NIF recipients count by idPersona
    Given a convocante with current grants to three recipients of 60, 30 and 10 euros, two of them without NIF and with different idPersona
    When the concentration view is read
    Then it serves 3 beneficiarios, euros_top1 60, euros_top3 100 and hhi 4600
    And the two recipients without NIF are two rows of the dependency view with keys starting idp:

  @db
  Scenario: The report prints every metric with its companions, the caveat and pairs
    Given a convocante with current grants to three recipients of 60, 30 and 10 euros, two of them without NIF and with different idPersona
    When the metricas report is printed
    Then every metric block is followed by a companions line before the next metric block
    And the composition block prints the priorities caveat before its first data row
    And the grants companions block carries no atribuidos as a pair and no bare percentage

  @db
  Scenario: No metric view defines a coverage figure of its own
    Given the migrated base
    When the definition of every v_metrica view is read
    Then none contains a coverage predicate
    And there are seven such views
