Feature: A simulated correction leaves a version history
  IMPLEMENTATION-ORDER.md §4's first done-criterion for this unit, taken
  literally: "version history records a simulated correction". L1 exists
  to keep what BDNS itself does not -- the sequence of values a
  'concesion' has had, not only the one it has now -- so the property
  worth pinning is not "the new value is stored" (any overwrite-in-place
  store does that) but "the old value survives, closed, next to the new
  one, and nothing else in the window moved".

  The guard behind this is 'concesiones_versionadas.guardar_concesiones' comparing **two**
  hashes, not one: 'content_hash' over the raw record as L0 holds it, and
  'fila_hash' over the parser's own normalised values (PROGRESS.md §13,
  "the load-bearing design decision"). A store that compared only one hash
  -- or that treated "the value changed" as licence to overwrite the
  current row instead of closing it and inserting a new one -- would still
  make a corrected 'importe' visible; what it would not do is let a reader
  ask "what did this concesión say before?", which is this store's entire
  reason to exist over BDNS's own "only the present" answer.

  The second scenario is the counterweight, in the shape this project
  keeps needing: a guard that always says "changed" would also pass the
  first scenario (two versions would exist), so re-running the exact same
  window with nothing corrected has to leave every row at one version and
  report the whole day as 'sin_cambios' -- zero SQL beyond the read, per
  Global Constraint 5, which this file now spies on instead of merely
  asserting in prose (acceptance review, Minor 3).

  The third scenario is the half of "two hashes, not one" that the other
  two cannot reach, and it is here because the paragraph above promised a
  guard that neither of them pinched: dropping 'fila_hash' from the
  comparison left all sixteen scenarios of this unit green (acceptance
  review, Major 2). The first scenario corrects the **raw** record, so
  'content_hash' moves and one hash is enough to notice; the second
  changes nothing at all. Only "same raw bytes, different parsed values"
  needs the second hash, and it is not a hypothetical shape: the
  'instrumentos' taxonomy is versioned precisely because BDNS corrects it,
  and 'Concesion.instrumento' is the taxonomy **id**, so a taxonomy
  correction that moves an instrumento to another id reparses the very
  same L0 bytes into a different row. Without 'fila_hash' that day reports
  itself 'sin_cambios' and the stale ids stay on disk with nothing saying
  so.

  @db
  Scenario: A corrected source record closes its old version and opens a new one
    Given the day 2026-09-03 is projected whole into L1
    When one record's importe is corrected in L0 and the window is projected again
    Then that record has two versions, the old one closed and the new one current
    And the other 290 records keep exactly one version each, still current
    And the projection reports 1 corrected and 290 unchanged, nothing else moved

  @db
  Scenario: Projecting an unchanged window writes no second version of anything
    Given the day 2026-09-03 is projected whole into L1
    When the same window is projected again with nothing changed in L0
    Then no id in the window gains a second version, and all 291 stay current
    And the second projection emits no INSERT, UPDATE or DELETE, only reads
    And the projection reports 0 corrected and 291 unchanged, nothing else moved

  @db
  Scenario: A taxonomy correction reparses the same raw record into a second version
    Given the day 2026-09-03 is projected whole into L1
    When the instrumentos taxonomy moves the instrumento of 289 records to another id and the window is projected again
    Then those 289 records each have two versions, the old one closed and the new one current
    And each new version repeats the old content_hash and carries a different fila_hash
    And the projection reports 289 reparsed and 2 unchanged, nothing else moved
