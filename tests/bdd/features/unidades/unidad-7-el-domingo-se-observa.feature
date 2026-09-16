Feature: The domingo is observed, never supposed, and no other 404 is excused with it
  Criteria 3, 4 and 5 of unit 7's design §4. They are one property in
  three scenarios, and none of them works without the other two.

  **Criterion 3 counts peticiones, not only the código de salida.** A
  conductor that closed the día by calendar -- domingo, therefore no
  edición, therefore exit 0 -- satisfies "los domingos no dan error" with
  **zero** peticiones and would never download an edición extraordinaria
  de domingo. So the scenario asserts the petición was actually issued,
  counted on the mock transport. Without that count the criterion passes
  on the shortcut it exists to forbid (§3.2).

  **Criterion 4 is what stops criterion 3 from being satisfied by
  swallowing every 404.** The same 404, on a miércoles, must propagate:
  a caída del BOE or a URL mal montada is not a día vacío, and widening
  the ausencia esperada to "cualquier 404 vale" turns one into the other
  in silence.

  **Criterion 5 is the other half of "observed, never supposed".** The
  predicate says when a 404 is excused, not that there will be no
  edición. A domingo that answers 200 is stored like any other día, and
  the frase the operator reads must not say the día had no edición.

  **What the operator reads is asserted, not only what the process
  returns.** The domingo's line and the sin-5A line are **two distinct
  facts about a día** and neither may be read as the other: an operator
  looking for días sin edición cannot find inside them a miércoles that
  did publish. So the domingo scenario requires its own sentence and
  requires that it not name the sección 5A -- there is no section to miss
  in an edición that does not exist.

  **Población.** The domingo is 2025-03-09, captured on 2026-09-16:
  `manifiesto.json` records it as `sin_edicion`, `AusenciaEsperada`, with
  `es_ausencia_de_edicion` true. The 200-on-a-domingo case has no capture
  -- no domingo answered 200 -- so it is served the light day's sumario
  and its one anuncio, and says so here rather than pretending otherwise.

  See docs/superpowers/specs/2026-09-16-unidad-7-boe-design.md §3.2 y §4.

  # Criterio 3.
  @db
  Scenario: A domingo with no edición exits zero, and the petición was actually issued
    Given the domingo 2025-03-09 answers 404 on its sumario, as the manifiesto records
    When the día 2025-03-09 is recogido from the línea de órdenes
    Then the código de salida is 0
    And the parte says the día had no edición, and does not name the sección 5A
    And exactly 1 petición was issued, so the ausencia was observed and not supposed
    And l0_documentos is empty, because there was no edición to store

  # Criterio 4: sin él, el 3 se cumple tragándose todos los 404.
  @db
  Scenario: A 404 on the sumario of a miércoles propagates and the día never exits zero
    Given the miércoles 2025-03-12 answers 404 on its sumario
    When the día 2025-03-12 is recogido from the línea de órdenes
    Then the ausencia esperada propagates, and it is not a salida de código 0
    And l0_documentos is empty, because nothing was stored

  # Criterio 5: la ausencia se observa. El predicado dice cuándo un 404
  # está excusado, no que no vaya a haber edición.
  @db
  Scenario: A domingo that answers 200 is stored like any other día
    Given the domingo 2025-03-09 answers 200 with a sumario and its anuncio
    When the día 2025-03-09 is recogido from the línea de órdenes
    Then the código de salida is 0
    And the parte does not say the día had no edición
    And the anuncio declared for 2025-03-09 is in l0_documentos, together with its sumario
