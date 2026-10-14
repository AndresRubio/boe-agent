Feature: A suspiciously empty result is an error, not data
  A result that lost rows to a source failure -- not a real absence --
  must be rejected outright: applying it would record real data as
  missing and hand back a healthy-looking summary. See AGENTS.md, "The
  thing that shapes everything", and PROGRESS.md §9d, C-1.

  The invariant holds at two grains. At window grain it is the ingestion
  traversal refusing a day the source declares empty, and that is the
  scenario below. At batch grain it is the taxonomy loader refusing to
  apply what it was handed ('cargar' reads an id's absence from the batch
  as its retirement); since Decision B (2026-10-14) that grain is pinned
  only by tests/db/test_taxonomias.py::TestCargar, which compares every
  row before and after the refused batch.

  # Window grain. This one needs no database: the traversal must refuse
  # before anything reaches the store, so the scenario would be wrong to
  # assert anything about a table.
  Scenario: A day the source declares empty is refused, not traversed
    Given 'concesiones/busqueda' answers with 'totalElements' 0 for the day
    When the day is traversed
    Then it is rejected as a suspiciously empty ventana
    And no page is handed to the store
