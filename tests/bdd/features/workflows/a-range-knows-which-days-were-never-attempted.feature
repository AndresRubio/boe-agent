Feature: A range knows which days were never attempted
  The day nobody asked for is the usual hole in a long backfill. It only shows
  when the range is compared with the calendar.

  @db
  Scenario: A year with 165 days on record reports the other 200
    Given the daily counts record an empty day for each day of 2025 from 2025-07-20
    When the completeness of 2025-01-01 to 2025-12-31 is asked for
    Then 200 of the 365 days were never attempted, reported as one stretch
    And the days in all five states add up to 365
    And the range is incomplete and the reason names the stretch and its denominator

  # The day sits in the middle of the range, so a reason that only names the two
  # ends of the range cannot pass for one that names the day.
  @db
  Scenario: A day recorded as ingested with no stored pages is not covered
    Given the daily counts say 2026-09-03 was ingested, and no page is stored
    And the other 4 days of 2026-09-01 to 2026-09-05 are recorded as empty
    When the completeness of 2026-09-01 to 2026-09-05 is asked for
    Then the day counts as not backed by stored pages, 1 of 5
    And the range is incomplete and the reason names the day

  @db
  Scenario: Asking for completeness sends nothing to the source
    Given the daily counts record an empty day for each day of 2025 from 2025-07-20
    And any use of the network fails the test
    When the sweep command is asked for the completeness of 2025
    Then it fails, and every figure it prints has its denominator
    And the 200 days never attempted are printed
