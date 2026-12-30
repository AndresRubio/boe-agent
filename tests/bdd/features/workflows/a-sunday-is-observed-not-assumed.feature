Feature: A Sunday with no edition is observed, never assumed
  BOE usually publishes nothing on a Sunday and the command still asks. Only a
  Sunday's 404 is excused, and a Sunday edition is stored like any other.

  @db
  Scenario: A Sunday with no edition ends as a success after asking once
    Given the Sunday 2025-03-09 has no edition, as captured
    When the fetch command is run for the day
    Then the command exits with 0
    And it says there was no edition, and does not mention section 5A
    And the summary was asked for exactly once
    And nothing is stored

  @db
  Scenario: A 404 on a weekday is an error
    Given the summary of Wednesday 2025-03-12 answers 404
    When the fetch command is run for the day
    Then the absence is raised as an error and there is no exit code
    And nothing is stored

  # No Sunday has been seen with an edition, so this serves the notice of another
  # day as that Sunday's.
  @db
  Scenario: A Sunday that has an edition is stored
    Given the Sunday 2025-03-09 answers with a summary and a notice
    When the fetch command is run for the day
    Then the command exits with 0
    And it does not say there was no edition
    And the declared notice and the summary are stored
