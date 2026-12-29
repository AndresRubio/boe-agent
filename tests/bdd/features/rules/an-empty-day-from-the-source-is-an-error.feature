Feature: A day the source declares empty is an error
  An empty answer can be a failure of the source. Accepting it would record real
  data as missing and still look like success.

  Scenario: A day declared empty is refused before anything is stored
    Given the source declares 0 records for the day
    When the day is walked
    Then it is refused as a suspiciously empty day
    And no page reaches the store
