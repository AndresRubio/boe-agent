Feature: A failed count is never zero
  A count that gets no answer stops the total. Treating one as zero once
  produced "62.99% without code" where the truth was 0.000%.

  Scenario: A blocked count raises an error
    Given the firewall blocks a count request
    When the client asks for the count
    Then it is refused as a firewall block

  Scenario: No total is produced when one of its counts fails
    Given three counts by purpose, of which the second fails
    When their total is added up
    Then it stops at the failed count
    And no total is produced
