Feature: A day with a missing notice never ends as a success
  Otherwise a run could drop notices and report success. The message says how
  many are missing, out of how many, and which.

  @db
  Scenario: A declared notice that cannot be fetched fails the run and is named
    Given the BOE summary of 2025-03-12 and its 46 notices
    And the notice BOE-B-2025-8957 answers 404
    When the fetch command is run for the day
    Then the command exits with 1
    And it reports 45 of 46 stored
    And it names BOE-B-2025-8957 as the 1 of 46 to ask for again
    And 45 notices are stored

  @db
  Scenario: A day with nothing missing ends as a success
    Given the BOE summary of 2025-03-12 and its 46 notices
    When the fetch command is run for the day
    Then the command exits with 0
    And it reports 46 of 46 stored
    And nothing is reported missing
    And 46 notices are stored
