Feature: Coverage is stated only when the stored pages add up
  Every published figure says what it covers. A day whose stored pages do not
  match the total the source declared has no coverage to state.

  @db
  Scenario: A day with a missing page states no coverage
    Given 2026-09-03 was ingested in pages of 200 and the firewall blocked the third page
    When the coverage of 2026-09-03 is asked for
    Then it is refused, naming the 400 records held and the 600 declared

  @db
  Scenario: A day never ingested is refused and never reported as zero
    Given nothing has been ingested
    When the coverage of 2026-01-01 is asked for
    Then it is refused as never ingested, which differs from having no records

  # A day that shrinks and is walked to the end adds up again. A walk cut short
  # inside the new, smaller day does not.
  @db
  Scenario: Pages that declare different totals state no coverage
    Given 2026-09-03 was ingested, shrank to 380 records and the firewall blocked the second page
    When the coverage of 2026-09-03 is asked for
    Then it is refused, naming both declared totals, 600 and 380

  # Two page sizes are two walks of the same day. Both stay stored and only the
  # latest one is measured.
  @db
  Scenario: A day ingested again in larger pages is covered by the latest walk alone
    Given 2026-09-03 was ingested in pages of 200 and again in one page of 10000
    When the coverage of 2026-09-03 is asked for
    Then the coverage is 291 organisations and 309 natural persons over 600 declared
    And it is measured over 1 page of 10000, although 4 pages are stored
    And the second ingestion stored its page as new and not as a correction

  @db
  Scenario: A day ingested whole states its coverage
    Given 2026-09-03 was ingested whole in pages of 200
    When the coverage of 2026-09-03 is asked for
    Then the coverage is 291 organisations and 309 natural persons over 600 declared
    And it is measured over 3 pages of 200
