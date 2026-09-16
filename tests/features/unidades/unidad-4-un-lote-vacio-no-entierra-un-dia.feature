Feature: An empty batch never buries a day
  Global Constraint 6, at L1's own grain: "a suspiciously empty result is
  an error, not data" (invariant 4 of the project, PROGRESS.md §11-§12) --
  here read as "the projection of a window L1 already holds must not
  produce zero registros". A naive projector fed an empty batch would
  reach the tombstone step of 'concesiones_versionadas.guardar_concesiones' and close every
  'vigente' row of that window as absent, and the next projection would
  reinsert them all as brand new versions -- fabricating a correction
  history that never happened, which is the one thing this store exists to
  avoid recording falsely (PROGRESS.md §13, 'LoteVacio').

  The counterweight is load-bearing, in the exact shape this project keeps
  needing a counterweight for: a guard that refuses *every* empty
  projection -- including a window L1 has never held anything for -- would
  also satisfy the first scenario while making the projector unusable on
  its very first day. 'LoteVacio' looks at what L1 currently holds for the
  window, not at whether the batch is empty in isolation: empty against
  nothing is not an error, because there is nothing to bury.

  "Nothing is written" is read at the grain of the fabricated history the
  paragraph above names, and not at the grain of 'concesiones_versionadas.vigentes'. That view
  filters 'valid_to IS NULL', so counting one current row cannot tell
  "the seeded version was never touched" from "it was closed and
  reinserted as a new version" -- which is the damage itself, and it
  passed the earlier wording of this step (acceptance review, Major 1).
  The step now reads every version of that id, current and closed, and
  requires the one it seeded, with the same 'version_id' it was given.

  @db
  Scenario: A window L1 already holds refuses to be buried by an empty batch
    Given a version of a record is seeded directly into L1 for a window L0 has never held
    When that same window is projected
    Then it refuses as an empty batch over a window L1 already holds
    And the seeded version is still the only version of its id, still current and never reinserted

  @db
  Scenario: A window neither L0 nor L1 has ever held projects to zero without error
    Given a window that neither L0 nor L1 has ever held anything for
    When that window is projected
    Then the result is all zero and nothing is refused
    And L1 still holds nothing at all for that window
