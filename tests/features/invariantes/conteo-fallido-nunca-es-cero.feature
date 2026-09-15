Feature: A failed count is never zero
  An unanswered request is an error that aborts the aggregate, never a
  zero. Summing over 'finalidad' once produced "62.99% uncoded" because
  the largest slice had timed out and was folded in as 0; the true
  figure was 0.000%. See AGENTS.md, "The thing that shapes everything".

  Scenario: A failing count request raises instead of returning 0
    Given a 'total_elements' request that the server answers with a WAF block
    When the client asks for the count
    Then it raises instead of returning a count

  Scenario: A failed count is never folded into a sum
    Given three 'finalidad' counts to add up, where the second one fails
    When the caller tries to accumulate the total
    Then it raises before completing the sum
    And no partial or zero-filled total is produced
