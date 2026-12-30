Feature: Entities are recomputed without the network
  A change to a mapping is a recomputation over what is stored. It never needs a
  new ingestion.

  Scenario: The entities command imports no network client
    Given the source code of the entities command
    When it is scanned for a network import
    Then no network import is found

  @db
  Scenario: The entities command runs with the network disabled
    Given the current grants of NIF Q2866001G
    And any use of the network fails the test
    When the entities command is run
    Then the database holds the entity and its spellings, committed
    And every printed line is a breakdown or a share with its denominator and population
    And the shares without a NIF are printed, and a share with no denominator says so
