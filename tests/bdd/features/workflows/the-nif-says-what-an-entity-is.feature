Feature: The NIF says what an entity is
  The legal form and the kind of an entity come from its published NIF and from
  two data files. An entity that no rule covers is counted as unclassified.

  @db
  Scenario Outline: Only a NIF that starts with U marks a joint venture
    Given the current grants of NIF <nif>
    When the entities are recomputed
    Then the entity <nif> has joint venture "<joint venture>" and legal form <legal form>

    Examples:
      | nif       | joint venture | legal form |
      | U02560001 | yes           | U          |
      | Q2866001G | no            | Q          |

  # The prefix Q has no rule, so removing the entry in the list would leave the
  # Spanish Red Cross unclassified.
  @db
  Scenario: The Spanish Red Cross is typed by the curated list
    Given the current grants of NIF Q2866001G
    When the entities are recomputed
    Then the entity Q2866001G is a nonprofit
    And only the curated list says so, with no rule for the prefix Q

  @db
  Scenario: A prefix with no rule is counted as unclassified
    Given a current grant to a NIF that starts with N
    When the entities are recomputed
    Then that entity is unclassified
    And the coverage view counts 1 unclassified entity over the entities with a NIF
