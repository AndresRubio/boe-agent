Feature: Quarantined records are reprocessed without the network
  A fix to a taxonomy or to the parser is applied to the records already stored.
  BDNS is never asked again.

  @db
  Scenario: Records quarantined for a missing instrument are admitted once it is there
    Given 289 records of 2026-09-03 are quarantined because the instrument list lacks their instrument
    And any use of the network fails the test
    When the instrument list is completed and the quarantine is reprocessed
    Then 289 records are admitted and the quarantine is empty
    And 291 grants of the day are current
