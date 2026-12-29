Feature: The biggest day of the year completes
  The biggest day of 2025 is 2025-11-03, with 2199126 records. A day that lacks
  one page is never called complete, whatever the daily counts say.

  # The pages are test doubles with the real page count and declared total, and
  # most of each page is discarded as natural persons.
  @db
  Scenario: A day with all its pages is complete
    Given the 220 pages of 2025-11-03, declaring 2199126 records, are stored
    And the daily counts say the day was ingested
    When the completeness of 2025-11-03 to 2025-11-03 is asked for
    Then the stored pages cover all 2199126 records over 220 pages
    And the day is covered, 1 of 1, and the range is complete
    And there is no reason to fail

  @db
  Scenario: A day that lacks one page is not covered
    Given the 220 pages of 2025-11-03, declaring 2199126 records, are stored
    And the daily counts say the day was ingested
    And one page from the middle of the day is missing
    When the completeness of 2025-11-03 to 2025-11-03 is asked for
    Then the day counts as not backed by stored pages, 1 of 1
    And the range is incomplete and the reason names the day
    And the coverage of the day is refused, naming the day

  @network
  Scenario: The source holds more records for 2025-11-03 than for 2025-12-01
    Given the live source
    When 2025-11-03 and 2025-12-01 are counted, one request each with a pause
    Then 2025-11-03 has more records than 2025-12-01
    And each count is compared with its documented figure, warning beyond 5%
