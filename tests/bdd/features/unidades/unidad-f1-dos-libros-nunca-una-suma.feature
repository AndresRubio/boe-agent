Feature: dos libros, nunca una suma
  Una ficha dice lo que una organización recibió en concesiones y lo que
  ganó en contratos. Son dos libros con coberturas casi opuestas, y aquí
  no se suman nunca: cada bloque lleva su total y ninguna línea lleva los
  dos. Un NIF enmascarado no identifica a una persona y no tiene ficha, y
  un nombre que casa con varias entidades no elige ninguna.

  @db
  Scenario: An entity in both ledgers shows two totals and no sum
    Given an entity with grants of 1234.56 and contracts of 7000.00
    When its dossier is printed
    Then the grants block reads "1234.56 ayuda_equivalente"
    And the contracts block reads "7000.00 importe_adjudicacion"
    And "8234.56" appears nowhere in the output

  @db
  Scenario: A masked NIF gets no dossier
    When the dossier of "****0891*" is asked for
    Then the exit code is 2
    And nothing was read from the database

  @db
  Scenario: An ambiguous name picks no entity
    Given three entities whose names share "ZORZALERA"
    When the dossier of "zorzalera" is asked for
    Then the exit code is 1
    And the output lists the 3 candidates and prints no dossier
