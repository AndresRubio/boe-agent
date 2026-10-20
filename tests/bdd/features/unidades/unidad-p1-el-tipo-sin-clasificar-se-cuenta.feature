Feature: el tipo sin clasificar se cuenta
  El mapeo `prefijo de NIF -> tipo_entidad` es un dato publicado, no una
  regla escrita en Python: dos ficheros CSV en `src/boe_agent/datos/` y un
  cargador de `dominio/`. `sin_clasificar` es un valor explícito y contado
  del conjunto cerrado, nunca `NULL` -- una fila sin mapeo se escribe igual
  y aparece en la cuenta, no desaparece de ella.

  `Q` no tiene fila de prefijo a propósito: un `Q` no curado es
  `sin_clasificar` por defecto, así que Cruz Roja sólo tipa como
  `sin_animo_lucro` a través de la lista curada de excepciones -- si esa
  fila desapareciera, no hay prefijo `Q` que la sustituya.

  La población de la cuota es **entidades con NIF**, no todas las
  entidades: una entidad que sólo tiene `idPersona` no tiene prefijo que
  mirar, y meterla en el denominador diluiría la cifra con filas que
  ningún mapeo podría clasificar nunca.

  La línea que el comando imprime con esa población ya no es un escenario
  de aquí (Decisión B, 2026-10-14: una sola copia de cada test). La
  comprueba `tests/db/test_entidades.py::TestLaFraseDeSinTipo`, sobre un día
  con entidades sin NIF, donde «entidades» y «entidades con NIF» son cifras
  distintas; sobre la única fila `N` de este escenario eran la misma, y un
  denominador que contara también las entidades sin NIF lo dejaba en verde.

  @db
  Scenario: Cruz Roja types through the curated list
    Given the concesiones of the NIF Q2866001G are current in L1
    When the entidad dimension is projected
    Then the entidad Q2866001G has tipo_entidad sin_animo_lucro
    And the prefix file has no row for Q

  @db
  Scenario: An unmapped prefix is counted, not dropped
    Given a current concesion whose beneficiario NIF starts with N
    When the entidad dimension is projected
    Then that entidad has tipo_entidad sin_clasificar and not NULL
    And v_cobertura serves beneficiario sin tipo de entidad as one over the entidades con NIF
