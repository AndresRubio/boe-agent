Feature: el adjudicatario se busca por su nombre
  Una empresa que sólo gana contratos del BOE se encuentra por su nombre y
  tiene ficha, igual que una que recibe concesiones. Si el nombre casa en
  los dos libros con el mismo NIF, es una sola clave. Un adjudicatario con
  el NIF enmascarado se cuenta y se dice, pero no tiene ficha: una máscara
  no identifica a nadie.

  @db
  Scenario: A company that only wins contracts is found by name
    Given a contract won by "B84840685" as "TPF GETINSA EUROESTUDIOS, S.L"
    When the dossier of "getinsa" is asked for
    Then the exit code is 0
    And the dossier is the one of "nif:B84840685"

  @db
  Scenario: One NIF in both ledgers is one key
    Given an entity "A08435356" with a grant as "A08435356 ALCORNOQUE SA"
    And a contract won by "a08435356" as "Alcornoque, S.A."
    When the dossier of "alcornoque" is asked for
    Then the exit code is 0
    And the dossier is the one of "nif:A08435356"

  @db
  Scenario: A masked awardee is counted and gets no dossier
    Given a contract won by "****0891*" as "Soluciones Alcornocales"
    When the dossier of "alcornocales" is asked for
    Then the exit code is 1
    And the output says 1 masked or missing awardees matched
    And no dossier is printed
