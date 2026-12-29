Feature: A backfill that writes nothing is never silent
  With the instrument list empty every record would be quarantined and each run
  would still end normally, so the run stops instead.

  # Three days and not one: stopping the run and noting a failure per day look
  # the same over a single day.
  @db
  Scenario: An empty instrument list stops the whole run
    Given the 291 organisations of 2026-09-03 are stored under three days
    And the instrument list is empty
    When the three days are projected
    Then the run stops, naming the taxonomy
    And no grant and no quarantined record is written

  @db
  Scenario: With the instrument list loaded the three days give their grants
    Given the 291 organisations of 2026-09-03 are stored under three days
    And the instrument list is loaded
    When the three days are projected
    Then 291 grants are current and nothing is quarantined
