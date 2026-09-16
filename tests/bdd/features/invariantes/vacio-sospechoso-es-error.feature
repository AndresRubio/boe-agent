Feature: A suspiciously empty result is an error, not data
  'cargar' interprets an id's absence from the incoming batch as its
  retirement. A batch that lost rows to a source failure — not a real
  retirement — must be rejected outright: applying it would tombstone
  real rows and hand back a healthy-looking counter dict. See
  src/boe_agent/db/taxonomias.py (LoteVacio, LoteMenguado) and
  PROGRESS.md §9d, C-1.

  The invariant holds at two grains. At batch grain it is the taxonomy
  loader refusing to apply what it was handed; at window grain it is the
  ingestion traversal refusing a day the source declares empty. The
  scenarios below carry '@db' individually rather than at feature level,
  because the window-grain one needs no database and should not drag a
  Postgres container behind it.

  @db
  Scenario: An empty batch is rejected
    Given no 'finalidades' are loaded yet
    When the batch to load is empty
    Then loading raises LoteVacio
    And the table stays empty

  @db
  Scenario: A truncated batch of 3 of 21 'finalidades' is rejected
    Given the 'finalidades' taxonomy is loaded with all 21 records
    When the batch to load keeps only 3 of the 21 records
    Then loading raises LoteMenguado

  @db
  Scenario: The absent records keep 'valid_to' NULL
    Given the 'finalidades' taxonomy is loaded with all 21 records
    When the batch to load keeps only 3 of the 21 records
    Then loading raises LoteMenguado
    And all 21 previously live records still have 'valid_to' NULL

  @db
  Scenario: No version event is recorded for the rejected batch
    Given the 'finalidades' taxonomy is loaded with all 21 records
    When the batch to load keeps only 3 of the 21 records
    Then loading raises LoteMenguado
    And no version event is recorded: no row is tombstoned and no row is added

  @db
  Scenario: A batch of the right size carrying the wrong ids is rejected
    Given the 'finalidades' taxonomy is loaded with all 21 records
    When the batch to load has 21 records whose ids are disjoint from the live ones
    Then loading raises LoteMenguado naming 0 survivors of 21

  @db
  Scenario: The rejection is total: nothing is tombstoned and nothing new is inserted
    Given the 'finalidades' taxonomy is loaded with all 21 records
    When the batch to load has 21 records whose ids are disjoint from the live ones
    Then loading raises LoteMenguado naming 0 survivors of 21
    And all 21 previously live records still have 'valid_to' NULL
    And the table still holds exactly 21 rows in total

  # Window grain. This one needs no database: the traversal must refuse
  # before anything reaches the store, so the scenario would be wrong to
  # assert anything about a table.
  Scenario: A day the source declares empty is refused, not traversed
    Given 'concesiones/busqueda' answers with 'totalElements' 0 for the day
    When the day is traversed
    Then it is rejected as a suspiciously empty ventana
    And no page is handed to the store

  Scenario: The refusal happens before the traversal can call itself complete
    Given 'concesiones/busqueda' answers with 'totalElements' 0 for the day
    When the day is traversed
    Then it is rejected as a suspiciously empty ventana
    And no summary of zeros is returned
