Feature: The parseo loses no adjudicación, and L1 carries no figure it cannot compare

  The four done-criteria of IMPLEMENTATION-ORDER §8, plus the scope rule the
  unit nearly broke: decision 16 is 'winners and final amounts only', so L1
  carries the awardee and the award and nothing else of the bidding -- not the
  other two offer values, and not the offer count either. The unit's own
  measurement (the three 'Valor de las ofertas' fields are not commensurable)
  argues only the first half, which is how ofertas_recibidas got shipped for a
  few hours on 2026-09-17.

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
    Then the number of contratos in L1 equals the number of Nombre fields the raw XML declares under Adjudicatarios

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

  Scenario: L1 carries the award and nothing else of the bidding
    Given the anuncio BOE-B-2025-9001, whose oferta seleccionada exceeds its oferta de mayor coste
    Then the contrato carries 627792.00 euros and its fields are exactly the closed set of decision 16
