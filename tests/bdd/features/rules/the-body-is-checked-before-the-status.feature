Feature: The body of an answer is checked before its status
  BDNS reports several failures with a success status. Judging the status first
  could record a day the source never served as a day that holds nothing.

  Scenario Outline: A firewall block page stops the client, whatever its status
    Given the source answers status <status> with <body>
    When the client asks for JSON, allowing 5 attempts
    Then it is refused as a firewall block
    And only one request was made
    And the client stops at the block

    Examples:
      | status | body                                        |
      | 200    | the firewall block page                     |
      | 200    | whitespace and then the firewall block page |
      | 404    | the firewall block page                     |

  Scenario Outline: An unusable body is refused by its status and never decoded
    Given the source answers status <status> with <body>
    When the client asks for JSON
    Then it is refused as an invalid response that names the status

    Examples:
      | status | body                        |
      | 500    | an error message in latin-1 |
      | 204    | an empty body               |
      | 204    | a body of only whitespace   |

  Scenario: A bare JSON value is refused
    Given the source answers status 200 with the JSON value null
    When the client asks for JSON
    Then it is refused as an invalid response

  Scenario: A page without the source's warning is refused where the warning is required
    Given the source answers status 200 with a page that has no warning
    When the client asks for JSON that must carry the warning
    Then it is refused as an invalid response

  Scenario: A UTF-8 body keeps its non-ASCII characters
    Given the source answers status 200 with JSON holding a non-ASCII name
    When the client asks for JSON
    Then the name arrives intact

  Scenario: A 404 with an empty body is an expected absence and is not retried
    Given the source answers status 404 with an empty body
    When the client asks for JSON, allowing 5 attempts
    Then it is refused as an expected absence
    And only one request was made
