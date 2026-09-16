Feature: The UTE flag, over a real population
  The third done-criterion of unit 5, and the one with the least natural
  data: `concesiones_2026-09-03.json` holds zero NIF with prefix U over 291
  organisations, so every scenario here runs over
  `concesiones_nif_U02560001.json` -- 180 verbatim concesiones of a real
  UTE, captured from the source, not synthesised.

  `es_ute` is a generated column (`left(nif, 1) = 'U'`), so what the
  projection contributes is the only thing it can contribute and the only
  thing that can go wrong here: writing the NIF the source published,
  verbatim and in `entidad.nif`, so the base can derive the flag. Any other
  nif -- fabricated, normalised, taken from the nombre -- and the flag is
  wrong without a single error.

  **The negative control is load-bearing and it is not decoration.** Unit 5's
  own report records that without it, `es_ute` hard-wired to `true` passes
  the scenario of the real UTE. Cruz Roja (`Q2866001G`, prefix Q) is the
  counter-population, and it is real too.

  Both scenarios read `entidad` with their own SELECT: `ResultadoEntidades`
  does not carry the flag, and if it did, reading it there would accredit
  the projection with the projection's own report.

  @db
  Scenario: A real UTE reaches entidad with es_ute raised and forma_juridica U
    Given the 180 concesiones of the NIF U02560001 are current in L1
    When the entidad dimension is projected
    Then the row of entidad for U02560001 has es_ute true and forma_juridica U
    And its nif is the string the source published, written verbatim

  @db
  Scenario: An entidad that is not a UTE is not flagged
    Given the concesiones of the NIF Q2866001G are current in L1
    When the entidad dimension is projected
    Then the row of entidad for Q2866001G has es_ute false and forma_juridica Q
