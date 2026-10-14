Feature: The day asked for is the day received
  BDNS silently drops the query parameters it does not recognise and
  answers HTTP 200 with the full unfiltered table. The `red` test
  tests/fuentes/test_filtros_diferenciales.py proves, on one day, that a
  filter still filters; this feature is the same rule at run time, on
  every page of every download: unit 2's traversal must *catch* a filter
  that stopped filtering rather than believe it.

  Two parameters carry the whole traversal, and losing either is silent:

    - 'fechaDesde'/'fechaHasta'. Dropped, the response is impeccable in
      shape -- correct envelope, 'advertencia' present, status 200 -- and
      the entire historical table would be written to L0 under a single
      day's 'ventana' label. What gives it away is that every record
      carries its own 'fechaConcesion' (FiltroDeFechaIgnorado).
    - 'page'. Dropped, the server returns page 0 over and over; the
      lengths still sum to 'totalElements', the completeness criterion is
      satisfied, and two thirds of the day were never downloaded. What
      gives it away is that no page may begin with a record already seen
      (PaginacionIncompleta, arm 4). A guard satisfied while the property
      it protects is violated is this project's signature failure, so the
      check cannot rest on the sum alone.

  See src/boe_agent/fuentes/bdns.py and PROGRESS.md §11.

  No scenario here needs a database, and none carries '@db': the
  traversal has to refuse before anything reaches the store, so asserting
  about a table would be asserting the wrong thing. Tags go on scenarios
  and never on a Feature -- see invariantes/vacio-sospechoso-es-error.feature.

  Scenario: A record from another day means the date filter is not filtering
    Given the day 2026-09-03 is served in pages of 200
    And one record in the first page carries another day's 'fechaConcesion'
    When the day is traversed
    Then it is rejected as an ignored date filter
    And no page is handed to the store

  Scenario: A record with no 'fechaConcesion' fails closed
    Given the day 2026-09-03 is served in pages of 200
    And one record in the first page carries no 'fechaConcesion' at all
    When the day is traversed
    Then it is rejected as an ignored date filter
    And no page is handed to the store

  # The trap itself, not a stray record: the parameter is dropped and the
  # answer is the whole table. What matters is *when* it is caught --
  # every record of the page is checked, not just the first, and the
  # traversal stops on page 0 instead of writing the historical table one
  # page at a time under this day's 'ventana'.
  Scenario: The whole unfiltered table under one day's label is caught on the first page
    Given 'concesiones/busqueda' ignores the date filter and answers with the whole table
    When the day is traversed
    Then it is rejected as an ignored date filter
    And no page is handed to the store
    And only one page was ever requested

  Scenario: A page repeated behind a dropped 'page' is refused although the lengths would sum to 'totalElements'
    Given 'concesiones/busqueda' ignores 'page' and answers page 0 every time
    When the day is traversed
    Then it is rejected as an incomplete pagination naming the repeated record
    And the refusal comes at the repetition, not from a sum that would have matched

  # 124471 is the figure recorded in FiltroDeFechaIgnorado's own docstring,
  # measured live on 2026-09-12: fechaDesde=fechaHasta=09/03/2026 -- the
  # requested day with day and month swapped -- answers that many records
  # with no error at all. The wrong format that matters does not fail; it
  # answers a different day. The number is written on this line only, and
  # the step reads it from here through a pytest-bdd parser, exactly as
  # the retired nada-filtra-hasta-probarlo.feature did with its 26143.
  #
  # Day-scoped on both sides, never year-scoped: a year-scoped filtered
  # count has been measured failing five attempts at a 300-second timeout.
  @red
  Scenario: A wrong date format answers a different day instead of failing
    Given the live 'concesiones/busqueda' counts for 2026-09-03
    When counting the day as dd/mm/yyyy and the same day with day and month swapped
    Then the two counts are non-negative integers and they differ
    And the swapped day is reported against the documented figure of 124471 records, warning only if it drifts more than 5%
