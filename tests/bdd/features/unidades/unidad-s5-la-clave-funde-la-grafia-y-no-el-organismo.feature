Feature: la clave funde la grafía y no el organismo
  `clave_convocante` folds only spaces and case within the SAME string.
  Two raw triples that differ by spacing and case are the same convocante
  with two grafías; two triples that differ by anything else -- accents,
  punctuation, word order -- name two different organismos and stay two
  convocantes. Measured: on the population `clave_convocante` was built
  against, every rung above casefold-and-collapse-spaces fuses zero real
  grafías and would have split `ALICANTE/ALACANT`, a real toponym pair, in
  two.

  @db
  Scenario: dos grafías del mismo organismo funden en un convocante
    Given the current concesion rows carry two raw triples of the same payer that differ only by spacing and case
    When the convocante dimension is recomputed
    Then convocante holds exactly one row for them
    And it carries both raw triples as grafías

  @db
  Scenario: dos organismos distintos no se funden nunca
    Given the current concesion rows carry two raw triples that differ by more than spacing and case
    When the convocante dimension is recomputed
    Then convocante holds two separate rows for them
