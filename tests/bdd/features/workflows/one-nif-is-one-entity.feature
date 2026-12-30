Feature: One NIF is one entity, however its name is spelled
  The NIF is the only key. Matching by name would split one entity into many or
  fuse two into one, and neither shows once it is written.

  # No number of spellings is stated here: it changes whenever the source moves.
  @db
  Scenario: Every spelling of a NIF belongs to one entity
    Given the current grants of NIF Q2866001G
    When the entities are recomputed
    Then there is one entity, keyed by NIF Q2866001G
    And its spellings are exactly the distinct names on its current grants
    And it has more than one spelling
    And each spelling counts the current grants that carry it
    And its preferred name is the spelling that most grants carry

  # The source itself truncates these two names to the same text.
  @db
  Scenario: Two NIFs that publish the same name stay two entities
    Given the 2739 current grants to organisations of 2025-11-20
    When the entities are recomputed
    Then G14062277 and G37221959 are two entities
    And each of them keeps only its own spelling
