Feature: The parseo loses no adjudicación

  The done-criteria of IMPLEMENTATION-ORDER §8 that need a whole día in L0,
  or the raw XML as a second oracle. The scope rule the unit nearly broke --
  decision 16 is 'winners and final amounts only', so L1 carries the awardee
  and the award and nothing else of the bidding -- is pinned once, by the
  closed field set of tests/parseo/test_anuncios.py (TestL1NoLlevaNadaDeLaPuja).

  Everything runs against tests/fixtures/boe/, captured live and committed with
  every natural person fabricated (D7-7). Two consequences, stated because they
  bound what these scenarios can claim:

    - No scenario may assert an adjudicatario's NAME. The historical defect --
      'a number-based parser silently dropped a 4,9 M EUR award' -- is therefore
      asserted by IMPORTE and IDENTIFICADOR, which is what the defect actually
      was.
    - 28 of 29 formalizaciones have exactly one adjudicatario, so lot pairing is
      barely exercised by this corpus. The scenario that pins it names the only
      anuncio that has two.

  @db
  Scenario: Every formalización of the día yields at least one adjudicatario
    Given the 46 anuncios of 2025-03-12 are in l0_documentos
    When the ventana 2025-03-12 is proyectada
    Then every formalización yielded at least one contrato, and none was cuarentenada
    And the licitaciones were counted apart, never as a defect

  @db
  Scenario: The count of contratos equals the count of adjudicatarios the anuncio declares
    Given the 46 anuncios of 2025-03-12 are in l0_documentos
    When the ventana 2025-03-12 is proyectada
    Then the number of contratos in L1, and the number the run reports, equal the number of Nombre fields the raw XML declares under Adjudicatarios

  @db
  Scenario: An unseen heading is cuarentenada, never dropped
    Given the 46 anuncios of 2025-03-12 are in l0_documentos, with one heading renamed
    When the ventana 2025-03-12 is proyectada
    Then that anuncio is in cuarentena naming the invariante it broke
    And the rest of the día was proyectado anyway

  Scenario: The 4,9 M EUR template-B adjudicación parses, which a number-anchored parser dropped
    Given the regresión anuncio BOE-B-2026-29418
    Then it is a formalización whose Adjudicatarios block hangs from root 5, not 12
    And parsing it yields exactly one contrato of 4946512.18 euros
