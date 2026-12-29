Feature: Parsing a day of BOE notices loses no award
  A parser that relied on section numbers once dropped a 4.9 million euro award
  without a word. The names in the fixtures are invented, so awards are checked
  by count and amount.

  @db
  Scenario: Every award that the notices of a day declare becomes a contract
    Given the 46 notices of 2025-03-12 are stored
    When the notices of that day are projected
    Then every formalization notice gives a contract and none is quarantined
    And tender notices are counted apart
    And there are as many contracts as names under 'Adjudicatarios' in the raw XML

  @db
  Scenario: A notice with an unknown heading is quarantined, never dropped
    Given the 46 notices of 2025-03-12 are stored, one with its 'Adjudicatarios' heading renamed
    When the notices of that day are projected
    Then that notice is quarantined with the reason
    And the rest of the day is projected

  Scenario: Awardees under an unusual section number are parsed
    Given the notice BOE-B-2026-29418, whose awardees are in section 5 instead of 12
    Then it gives exactly one contract of 4946512.18 euros
