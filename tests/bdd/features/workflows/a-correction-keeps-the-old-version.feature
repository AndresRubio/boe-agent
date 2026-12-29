Feature: A correction keeps the old version
  BDNS only publishes the present. The store keeps what a grant said before, and
  writes nothing when nothing changed.

  @db
  Scenario: A corrected amount closes the old version and opens a new one
    Given the 291 grants of 2026-09-03 are projected
    When the amount of one record is corrected and the day is projected again
    Then that grant has a closed version and a current one
    And the other 290 grants keep their one current version
    And the run reports 1 corrected and 290 unchanged

  @db
  Scenario: Projecting an unchanged day writes nothing
    Given the 291 grants of 2026-09-03 are projected
    When the day is projected again with nothing changed
    Then all 291 grants keep their one current version
    And the run only reads the database
    And the run reports 0 corrected and 291 unchanged

  # BDNS corrects its instrument list, and a grant stores the instrument's id. The
  # same source record then gives different values.
  @db
  Scenario: A corrected instrument list versions grants whose records did not change
    Given the 291 grants of 2026-09-03 are projected
    When the instrument of 289 grants moves to another id and the day is projected again
    Then 289 grants have a closed version and a current one, and the rest keep one
    And each new version comes from the same source record with other values
    And the run reports 289 reparsed and 2 unchanged
