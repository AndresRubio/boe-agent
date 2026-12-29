Feature: The day asked for is the day received
  BDNS drops the parameters it does not recognise and still answers with status
  200. Every page is checked against the day and the page that were asked for.

  Scenario Outline: A page with anything but the day asked for is refused
    Given the source serves 2026-09-03 in pages of 200
    And <fault>
    When the day is walked
    Then it is refused because the date filter was ignored
    And no page reaches the store
    And only the first page was asked for

    Examples:
      | fault                                                        |
      | one record of the first page has another day's grant date    |
      | one record of the first page has no grant date               |
      | the date filter is ignored and the whole table comes back    |

  Scenario: A repeated page is refused although the counts would add up
    Given the source serves 2026-09-03 in pages of 200
    And the source answers every page request with the first page
    When the day is walked
    Then it is refused as incomplete, naming the repeated record
    And it is refused at the second page, before the counts would add up

  # Swapping day and month is a readable date, so the source answers another day
  # with no error. 124471 records were measured for the swapped day on 2026-09-12.
  @network
  Scenario: A date with day and month swapped answers with another day
    Given the live source
    When 2026-09-03 is counted as dd/mm/yyyy and again with day and month swapped
    Then the two counts differ
    And the swapped count is compared with the 124471 records measured, warning beyond 5%
