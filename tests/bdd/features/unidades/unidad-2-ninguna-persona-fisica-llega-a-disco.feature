Feature: No persona física from BDNS reaches disk
  The binding constraint of the project **for BDNS**: no BDNS persona física
  is persisted in any layer, not even the raw one (PROGRESS.md §6). BDNS
  publishes individuals' names masked behind a leading '*', and what the
  source has decided not to publish is neither re-identified nor stored
  (docs/superpowers/specs/ingestion/05-scope-rules.md).

  Scoped to BDNS 2026-09-16, and the scoping does not move a single
  scenario. Unit 7 added 'l0_documentos', BOE's L0, where **no filter runs
  at the edge at all**: every BOE awardee is kept, sole traders included,
  because the state publishes them under a statutory duty. That is the
  other half of one rule -- mirror the source's own disclosure decision --
  not an exception to this one. Nothing below is relaxed by it: these four
  scenarios are about BDNS records reaching 'l0_paginas', and all four
  still refuse exactly what they refused before. The guards named here are
  BDNS-only by construction; BOE reaches none of them.

  Three guards hold it up, and they fail in three different directions:

    - 'filtrar_personas_fisicas' removes them **and counts them**. The
      count is not bookkeeping: it is what lets a headline state its own
      coverage, "de los N registros del día, M eran personas físicas
      excluidas por alcance". A filter that dropped them silently would
      satisfy the constraint and destroy the figure.
    - 'BeneficiarioAusente' fails closed. With
      registro.get("beneficiario", "") a renamed field would mean the
      empty string does not start with '*', that *no* record looks like an
      individual, and that the whole day -- individuals included -- goes
      to disk with a discard count of 0. Not a remote hypothesis: this API
      has four documented failure modes that do not announce themselves.
    - 'PersonaFisicaEnL0' is the last line, at the persistence boundary,
      and it reads the **serialised text** rather than the list it was
      handed, because the property is "this does not reach disk" and the
      text is what would reach disk. A guard that validates one thing
      while another is written is the precise shape of the failure this
      project keeps repeating.

  '@db' is on the two scenarios that write to Postgres and on neither of
  the other two, which refuse before anything reaches the store.

  # The positive side, and it has to be here: three guards that all refuse
  # would be satisfied by a filter that discarded the entire day.
  Scenario: Masked beneficiaries are discarded and counted, never silently dropped
    Given the day 2026-09-03 is served in pages of 200
    When the day is traversed
    Then 600 records are received, 291 stored and 309 discarded by scope

  Scenario: A record with no readable 'beneficiario' fails closed rather than passing as an organisation
    Given the day 2026-09-03 is served in pages of 200
    And one record in the first page carries no 'beneficiario' at all
    When the day is traversed
    Then it is rejected as an absent beneficiario
    And no page is handed to the store

  @db
  Scenario: A masked beneficiario at the persistence boundary is refused and nothing is written
    Given a page whose registros include a masked beneficiario
    When the page is saved
    Then it is refused as a persona física in L0
    And nothing is written

  # The distinction that makes the guard worth having: it is checked over
  # the bytes about to be written, so a serialisation that diverged from
  # the list -- the only way a filtered list could still put an individual
  # on disk -- is still caught.
  @db
  Scenario: The guard reads the bytes about to be written, not the list it was handed
    Given a page whose registros are all organisations but whose serialisation reintroduces a masked beneficiario
    When the page is saved
    Then it is refused as a persona física in L0
    And nothing is written
