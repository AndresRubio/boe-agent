@red
Feature: Nothing is a filter until a differential test proves it
  BDNS silently drops unrecognised query parameters and returns the full
  unfiltered table with HTTP 200 — not an error. Only a differential test,
  comparing a bogus id, a real id and the unfiltered baseline, can tell a
  working filter from this trap. See AGENTS.md, "The thing that shapes
  everything", and tests/fuentes/test_filtros_diferenciales.py.

  Day-scoped, never year-scoped: a year-scoped filtered count has been
  measured failing five attempts at a 300-second timeout
  (docs/superpowers/specs/ingestion/08-measurements.md:133,
  docs/superpowers/specs/ingestion/04-sync.md:63). This feature matches the
  scoping of tests/fuentes/test_filtros_diferenciales.py: 2025-07-15, a day already
  settled and clear of late-publication truncation.

  Scenario: A bogus 'finalidad' id returns exactly 0
    Given the live 'concesiones/busqueda' count for 2025-07-15
    When counting with a bogus 'finalidad' id
    Then the count is exactly 0

  Scenario: A real 'finalidad' id returns strictly between 0 and the unfiltered baseline
    Given the live 'concesiones/busqueda' count for 2025-07-15
    When counting with a real 'finalidad' id and with no filter at all
    Then the filtered count is strictly greater than 0 and strictly less than the unfiltered count

  Scenario: A one-day window returns strictly fewer than the month containing it
    Given the live 'concesiones/busqueda' count for 2025-07-15
    When counting the day alone and counting the whole of July 2025, both unfiltered
    Then the day's count is strictly less than the month's count

  Scenario: An unrecognised parameter is silently dropped and returns the unfiltered baseline
    Given the live 'concesiones/busqueda' count for 2025-07-15
    When counting with an unrecognised parameter and with no filter at all
    Then both counts are equal, documenting the trap

  # 26143 is PROGRESS.md §5's figure for 2025-07-15, measured live on
  # 2026-09-11 -- the one place this number is written; the step reads it
  # from this line via a pytest-bdd parser, not from a Python constant.
  Scenario: The day's unfiltered count is reported against the documented measurement
    Given the live 'concesiones/busqueda' count for 2025-07-15
    When counting the day with no filter at all
    Then the count is a non-negative integer, reported against the documented figure of 26143 records, warning only if it drifts more than 5%
