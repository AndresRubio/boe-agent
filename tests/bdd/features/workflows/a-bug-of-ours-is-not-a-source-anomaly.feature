Feature: A bug of ours is never filed as a source anomaly
  An ingestion notes a source anomaly and carries on. A broken hash, or a
  database check nobody has classified, has to surface instead. Either way the
  connection stays usable for the next page.

  @db
  Scenario: A page with more records than it asked for is a source anomaly
    Given a page of 5 records fetched with a page size of 3
    When the page is saved
    Then it is refused as a source anomaly
    And the error names the database check that the page broke
    And nothing is stored and the connection still works

  @db
  Scenario Outline: Any other broken database check surfaces as a bug
    Given <fault>
    When the page is saved
    Then the database error surfaces as a bug
    And nothing is stored and the connection still works

    Examples:
      | fault                                                      |
      | our own hash function returns something that is no sha256  |
      | the table has a database check that nobody has classified  |
