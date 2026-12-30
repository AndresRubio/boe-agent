Feature: An empty batch never closes a day
  An empty batch over a day that already has grants would close them all. The
  next run would reopen them as corrections that never happened.

  @db
  Scenario: A day with grants refuses an empty batch
    Given a grant is current for 2026-09-05, a day with no stored records
    When the day 2026-09-05 is projected
    Then it is refused as an empty batch
    And that grant still has its one version, still current

  @db
  Scenario: A day that never held anything projects to nothing
    Given 2099-01-01 has neither stored records nor grants
    When the day 2099-01-01 is projected
    Then the run reports zero of everything
    And that day still has no grants and no quarantined records
