Feature: Shape before status
  BDNS has four distinct failure modes, and none of them is a normal HTTP
  error status:
    1. a WAF block, arriving as latin-1 HTML with status 200;
    2. an unrecognised query parameter, silently dropped so the full
       unfiltered table comes back, still with status 200 -- covered by
       nada-filtra-hasta-probarlo.feature, not here;
    3. an error body in latin-1 where success bodies are UTF-8;
    4. a body that is simply empty (zero bytes, or only whitespace) under
       a non-error status such as 204 -- a *success* status, so it slips
       past both an HTTP-error check and a malformed-JSON check: it isn't
       wrong JSON, there is no JSON at all (docs/superpowers/specs/
       ingestion/02-api-bdns.md, PROGRESS.md §9c).

  This feature covers modes 1, 3 and 4: the body's shape must be validated
  before the status code, in the order fixed by src/boe_agent/red/cliente.py --
  an order that is itself load-bearing, and in two places, both of which
  decide whether a day that was never served gets recorded as a day that
  legitimately holds nothing:
    - the empty-body rung must stay *below* the 404 rung, so an
      empty-bodied Sunday stays an expected absence rather than a retried
      failure;
    - the '<html' rung must stay *above* the 404 rung, so a WAF block that
      happens to arrive with a 404 stays a retried failure rather than
      being filed as that same expected absence.
  Until 2026-09-16 only the first was pinned: moving the '<html' rung below
  the 404 rung left the whole suite green. See AGENTS.md, "The thing that
  shapes everything".

  Scenario: A body starting with '<html' is rejected as a WAF block, not parsed as data
    Given a response with status 200 and the WAF rejection page as body
    When the client requests the JSON
    Then it is rejected as a WAF block

  Scenario: Leading whitespace does not hide the WAF block behind it
    Given a response with status 200 and body leading whitespace followed by the WAF rejection page
    When the client requests the JSON
    Then it is rejected as a WAF block

  Scenario: A success body in UTF-8 decodes correctly, keeping non-ASCII characters
    Given a response with status 200 and a valid UTF-8 JSON body containing a non-ASCII character
    When the client requests the JSON
    Then the data decodes and keeps the non-ASCII character

  Scenario: An error body in latin-1 is rejected before any UTF-8 decode is attempted
    Given a response with status 500 and a latin-1 body that is not valid UTF-8
    When the client requests the JSON
    Then it is rejected as an invalid response, never as a decoding error

  Scenario: A valid JSON scalar is rejected: neither a paged envelope nor a taxonomy array
    Given a response with status 200 and the JSON scalar 'null' as body
    When the client requests the JSON
    Then it is rejected as an invalid response

  Scenario: A paged envelope missing 'advertencia' is rejected where required
    Given a response with status 200 and a paged envelope without 'advertencia'
    When the client requests the JSON demanding 'advertencia'
    Then it is rejected as an invalid response

  Scenario: A 404 is an expected absence, not a retried failure
    Given a response with status 404 and an empty body
    When the client requests the JSON allowing 5 retries
    Then it is rejected as an expected absence
    And the request is attempted only once

  Scenario: A 204 with a zero-byte body is rejected as an invalid response naming the status code
    Given a response with status 204 and an empty body
    When the client requests the JSON
    Then it is rejected as an invalid response, never as a decoding error

  Scenario: A whitespace-only body is treated the same as an empty one
    Given a response with status 204 and a whitespace-only body
    When the client requests the JSON
    Then it is rejected as an invalid response, never as a decoding error

  Scenario: An empty-bodied 404 is still an expected absence, not an invalid response
    Given a response with status 404 and an empty body
    When the client requests the JSON
    Then it is rejected as an expected absence

  Scenario: A WAF block arriving with a 404 status is a block, not an absence
    Given a response with status 404 and the WAF rejection page as body
    When the client requests the JSON allowing 5 retries
    Then it is rejected as a WAF block
    And the request is attempted 5 times
