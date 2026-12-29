Feature: The share of grants without a NIF is published
  Some grants name no NIF. They are counted over a named population, by number
  and by money, and are never fused into one entity.

  @db
  Scenario: The share of grants without a NIF is 144 of 2739
    Given the 2739 current grants to organisations of 2025-11-20
    When the entities are recomputed
    Then the share of grants without a NIF is 144 of 2739
    And the share names its population
    And asking for it again writes nothing

  @db
  Scenario: Grants without a NIF are not fused into one entity
    Given the 2739 current grants to organisations of 2025-11-20
    When the entities are recomputed
    Then each source person id without a NIF is its own entity
    And none of those entities has an invented NIF, legal form or joint venture flag

  @db
  Scenario: The money without a NIF is a share of its own
    Given the 2739 current grants to organisations of 2025-11-20
    When the entities are recomputed
    Then the money without a NIF is a share of the aid equivalent
    And it is 2.474% of the money against 5.257% of the grants
    And its population names the aid equivalent and warns against the face amount
