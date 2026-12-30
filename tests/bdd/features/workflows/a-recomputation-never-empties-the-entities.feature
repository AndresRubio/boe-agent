Feature: A recomputation never empties the entities
  An empty result would set every spelling to zero and still print a normal
  report. A large loss is refused and a small one is applied.

  @db
  Scenario: Closing every grant does not empty the entities
    Given the entities are computed and then every grant is closed
    When the entities are recomputed
    Then it is refused as empty, naming how many grants and spellings were held
    And the entities and their spellings are unchanged

  @db
  Scenario: Losing most of the grants is refused
    Given the entities are computed and then all but three spellings lose their grants
    When the entities are recomputed
    Then it is refused as shrunk, naming the grants held, the grants left and the limit
    And the entities and their spellings are unchanged

  @db
  Scenario: A small loss is applied and the lost spelling is kept at zero
    Given the entities are computed and then one spelling loses its grants
    When the entities are recomputed
    Then nothing is refused
    And the lost spelling is still there, counting zero
    And every other spelling counts the current grants that still carry it
