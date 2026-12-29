Feature: No natural person from BDNS reaches disk
  BDNS masks the names of natural persons. What the source chose not to publish
  is neither stored nor identified again, in any layer.

  Scenario: A record with no beneficiary is refused rather than taken for an organisation
    Given the source serves 2026-09-03 in pages of 200
    And one record of the first page has no beneficiary
    When the day is walked
    Then it is refused because the beneficiary is missing
    And no page reaches the store

  @db
  Scenario: The text about to be written is checked for masked beneficiaries
    Given a page of organisations whose text to be written carries a masked beneficiary
    When the page is saved
    Then it is refused as a natural person
    And nothing is stored
