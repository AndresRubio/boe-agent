Feature: Every notice that BOE declares for a day is stored
  The daily summary declares the notices of section 5A. What is stored is checked
  against that list as read from the raw bytes, apart from the code that walks it.

  # A department with a single notice publishes it as a bare object instead of a
  # list.
  @db
  Scenario: The stored notices are exactly the ones the summary declares
    Given the BOE summary of 2025-03-12 and its 46 notices
    When the day is fetched
    Then the stored notices are exactly the 46 declared in the raw summary
    And they include the notices of the 7 departments, out of 15, that have a single one

  @db
  Scenario: A department that nests its notice under 'texto' is not lost
    Given the BOE summary of 2025-08-15, whose only department nests its notice under 'texto'
    When the day is fetched
    Then BOE-B-2025-29615 is the only notice stored
    And the day is complete, 1 of 1

  # A whole month asked again would repeat about 1200 requests to a public
  # service.
  @db
  Scenario: Fetching a stored day again asks only for the summary and writes nothing
    Given the BOE summary of 2025-03-12 and its 46 notices
    And the day has already been fetched
    When the day is fetched again
    Then only the summary is asked for
    And nothing is inserted and the 47 documents stay as they were
    And the result still says 46 of 46 stored, 46 of them skipped

  @db
  Scenario: Every notice is stored byte for byte
    Given the BOE summary of 2025-03-12 and its 46 notices
    When the day is fetched
    Then for each of the 46 notices the bytes received, the stored hash and the stored text agree

  @network
  Scenario: A live notice hashes to what would be stored
    Given the live BOE and a store that refuses every write
    When BOE-B-2025-8957 is asked for once, at the project's pace
    Then the bytes received hash to the same value as the text that would be stored
    And the answer is a notice and nothing was stored
