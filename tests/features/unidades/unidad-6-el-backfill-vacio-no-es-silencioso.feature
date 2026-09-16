Feature: A backfill that writes nothing is never silent about it
  The two guards unit 6 added before it dared run anything (task 1), and
  they exist because of instance **C-42**, which was found before it
  happened: with the `instrumentos` taxonomy empty, the index comes out
  empty, `.get()` over `{}` returns `None` for every record, **every**
  record goes to cuarentena as `INVARIANTE_INSTRUMENTO`, the batch reaches
  `concesiones_versionadas.guardar_concesiones` empty, and over a virgin table `LoteVacio` does
  not fire (there is nothing live to protect) and `VentanaMenguada` does not
  either (there are no lápidas). **Four individually correct guards
  composing one silence**: 365 days, zero failures, three processes exiting
  0, `concesion` empty and ~1,2 M cuarentena rows nobody counted.

  **Where the población comes from, and how each scenario can fail.** All
  four run over the 291 organisations of `concesiones_2026-09-03.json`,
  loaded into L0 page by page through `paginas_redactadas.guardar_pagina` and projected
  through `proyeccion.proyectar`, and over the real `instrumentos.json`
  taxonomy loaded through `taxonomias.cargar`. That population is what
  makes the last two scenarios possible at all, and the numbers are
  measured, not chosen: **289 of the 291 records use the dominant
  instrument** and the other 2 use GARANTÍA, so dropping that one row of the
  taxonomy quarantines 289 of 291 = **99,312 %**, and the threshold sits at
  99,5 % precisely so that this case -- which is unit 4's acceptance
  criterion, *"quarantined records are reprocessed from L0 with no network
  call"*, not an anomaly -- still goes through, while a window that
  quarantines everything does not.

  **The counterweight is load-bearing and it is not decoration.** A guard
  that refused every window with cuarentena would satisfy the third
  scenario and leave unit 4's whole acceptance path unrunnable; a guard
  that refused none would satisfy the fourth. Both are here, and both read
  `concesion` and `cuarentena` with their own SELECT rather than the
  resumen of the projection that is under judgement.

  **What the first scenario asserts is not the wording of a message.** It
  is that the empty taxonomy **aborts the whole run** instead of being
  annotated as the failure of each window: if the taxonomy is empty for day
  1 of a backfill it is empty for all 365, and 365 identical annotated
  failures bury the cause where nobody reads it (`ventanas_con_fallo` keeps
  window names, not reasons). Three days are projected, not one, because
  "it aborts the run" and "it annotates each window" are indistinguishable
  over a range of one.

  @db
  Scenario: With the instrumentos taxonomy empty, nothing is parsed and the whole run aborts
    Given the 291 organisations of 2026-09-03 are in L0 under three ventanas
    And the instrumentos taxonomy holds no vigente row
    When the three ventanas are projected
    Then the run aborts naming the taxonomía, and no resumen of failed ventanas is produced
    And concesion and cuarentena are both empty

  # El contrapeso de arriba: sin él, una guarda que rechazase toda
  # proyección pasaría el escenario anterior y dejaría la unidad entera sin
  # camino de ida.
  @db
  Scenario: With the taxonomy loaded, the same three ventanas project their 291
    Given the 291 organisations of 2026-09-03 are in L0 under three ventanas
    And the instrumentos taxonomy is loaded whole
    When the three ventanas are projected
    Then concesion holds 291 vigentes and cuarentena is empty

  @db
  Scenario: A ventana that quarantines everything it read is refused whole, cuarentena included
    Given a ventana of 200 organisations in L0 whose instrumento the taxonomy does not cover
    When the ventana is projected
    Then it is refused as cuarentena excesiva, naming the two figures and the umbral
    And concesion and cuarentena are both empty, so not even the cuarentena was written
    And the ventana counts as a fallo of the run and is named among the ventanas con fallo

  # El contrapeso medido, y es el criterio de aceptación de la unidad 4:
  # 289 de 291 en cuarentena NO es una anomalía que este repositorio quiera
  # rechazar, es su camino de vuelta.
  @db
  Scenario: A ventana that quarantines 289 of its 291 is accepted, because that is unit 4's path home
    Given the 291 organisations of 2026-09-03 are in L0 under one ventana
    And the instrumentos taxonomy is loaded without its dominant instrumento
    When the ventana is projected
    Then nothing is refused, and cuarentena holds 289 pending rows of the 291 read
    And concesion holds the 2 that did not go to cuarentena
    And the rate it tolerated is below the umbral, and one more would have been above it
