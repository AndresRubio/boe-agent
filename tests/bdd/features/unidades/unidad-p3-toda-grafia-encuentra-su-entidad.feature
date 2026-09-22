Feature: toda grafía encuentra su entidad
  Cruz Roja (`Q2866001G`) llega de BDNS bajo 133 grafías distintas, en
  cuatro lenguas -- `CRUZ ROJA`, `CREU ROJA`, `CRUZ VERMELLA`, `GURUTZE
  GORRIA` -- y con seis familias de mojibake sobre la `Ñ` de `ESPAÑOLA`:
  `¿`, `Ã¿`, `Ð`, `Ã‘`, `Ã?` y la entidad HTML mutilada `&XD1`. Una
  consulta bien escrita tiene que encontrar la grafía que la fuente
  publicó rota, y una consulta rota tiene que encontrar las grafías
  limpias.

  Lo crudo no se repara nunca: `entidad_nombre.nombre_raw` es la prueba de
  lo que la fuente publicó, byte a byte. La forma normalizada vive sólo
  dentro de los índices y de las consultas, y la produce UN normalizador,
  `normalizar_busqueda`, aplicado a los dos lados: al texto indexado y al
  texto buscado. Dos copias divergirían en silencio.

  Y la búsqueda nunca es una clave: resuelve a la entidad que el NIF ya
  identificó, no funde entidades por parecido de nombre. Por eso la
  población lleva un señuelo que comparte `ROJA` con Cruz Roja y nada más,
  y cada consulta del criterio de la unidad tiene que devolver exactamente
  una entidad.

  @db
  Scenario: Every language and every corruption resolves to one entidad
    Given the concesiones of the NIF Q2866001G are current in L1 on a base without 0018
    And a decoy entidad that shares only ROJA with them is current in L1
    And the entidad dimension is projected
    And migration 0018 is applied over them
    When each of "CREU ROJA", "CRUZ VERMELLA" and "CRUZ ROJA ESPAÃ‘OLA" is searched
    Then each search returns exactly one entidad and its nif is Q2866001G
    And a search for a name that no grafía contains returns no entidad

  @db
  Scenario: A corrupted query finds the clean spellings and the raw is never repaired
    Given the concesiones of the NIF Q2866001G are current in L1 on a base without 0018
    And a decoy entidad that shares only ROJA with them is current in L1
    And the entidad dimension is projected
    And migration 0018 is applied over them
    When the corrupted spelling "ESPA¿OLA" and the clean spelling "ESPAÑOLA" are searched
    Then both return Q2866001G with the same grafias_coincidentes and veces_coincidentes
    And that count is at least the number of fixture spellings carrying ESPAÑOLA as a whole word in any of its seven forms
    And every nombre_raw of Q2866001G in entidad_nombre is byte-identical to a beneficiario of the fixture

  @db
  Scenario: The report names the query and the four counts
    Given the concesiones of the NIF Q2866001G are current in L1 on a base without 0018
    And a decoy entidad that shares only ROJA with them is current in L1
    And the entidad dimension is projected
    And migration 0018 is applied over them
    When the buscar report is printed for "CREU ROJA"
    Then the first printed line names the query and the four counts
    And no printed line contains a percent sign
