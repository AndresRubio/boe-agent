Feature: un NIF es un órgano con sus grafías
  `organo` se clava en el `nif_organo` publicado y no lleva ni `nombre` ni
  `nuts`: tres NIFs de 26 publican más de un nombre, así que una columna
  escalar tendría que arbitrar entre dos valores igualmente reales de la
  misma fuente. Lo que la fuente publica bajo un NIF baja entero a
  `organo_grafia`, una fila por combinación observada.

  @db
  Scenario: un NIF publicado bajo dos nombres es un órgano con dos grafías
    Given the current contrato rows carry one nif_organo published under two names
    When the organo dimension is recomputed
    Then organo holds exactly one row for that nif_organo
    And it carries both names as grafías in organo_grafia
    And neither name is a column on the organo row
