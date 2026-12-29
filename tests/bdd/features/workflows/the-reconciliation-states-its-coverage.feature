Feature: The reconciliation says how much it compared
  Our totals are checked against the source's yearly totals per entity. A report
  of no differences means nothing if it compared nothing.

  # Over the two fixtures of a single NIF the face amount and the aid equivalent
  # are equal in every record, so this runs over a whole day where they differ.
  @db
  Scenario: Totals are compared on the aid equivalent, never on the face amount
    Given the 2739 current grants to organisations of 2025-11-20
    And source totals equal to the aid equivalent of each NIF
    When 2025 is reconciled
    Then every source row matches to the cent
    And 66 of those entities have a face amount that differs from their aid equivalent
    And the two totals of the day differ by 9752942.87 euros

  @db
  Scenario: A name alone never matches an entity
    Given the 2739 current grants to organisations of 2025-11-20
    And one source row with the name of an entity, no NIF and no person id
    When 2025 is reconciled
    Then that row has nothing to match on and gets no total of ours
    And the entity with that name has a total of its own

  @db
  Scenario: Without the grant tables the command says so and changes nothing
    Given a database with only the first 6 migrations applied
    When the reconciliation command is run for 2025
    Then it fails, naming a table it cannot read
    And the applied migrations are unchanged

  @db
  Scenario: An incomplete reconciliation fails and states its coverage
    Given the 4 source rows of 2025 and no grants of ours
    When the reconciliation command is run for 2025
    Then it fails, and the report states its coverage over those rows
