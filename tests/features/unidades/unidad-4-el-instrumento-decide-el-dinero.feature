Feature: The instrumento decides the money
  02-importes.md ties 'instrumento' to whether 'ayuda_equivalente' is
  allowed to diverge from 'importe' -- so an 'instrumento' that silently
  fails to match the taxonomy is not a cosmetic gap, it is a gap in
  knowing which of the two money columns to trust. BDNS's own trap is
  measured, not hypothetical: the source sends
  "SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN " and the taxonomy
  holds "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN ". Both end
  in a trailing space -- re-measured over tests/fixtures/ for the
  acceptance review (Minor 1), which is also what makes the earlier
  wording of this paragraph wrong: the single difference between the two
  strings is the 'y'/'Y'. A literal '==' matches only the 2 of 291
  organisations whose instrumento is GARANTÍA -- which coincide letter for
  letter -- and leaves the other 289 unmatched in silence, which is
  exactly the subset a small hand-picked test would never think to try.

  The fix normalises ('casefold' + collapse internal whitespace + strip)
  before comparing, and the decision that makes the normalisation worth
  having is that a match failure surviving normalisation is quarantine,
  never a silent NULL: the row is real public spending and its
  'ayuda_supera_importe' flag cannot be computed honestly without knowing
  which instrument paid for it. Of the two halves of that normalisation
  this fixture exercises one: with a trailing space on both sides only
  'casefold' is load-bearing here, and dropping it quarantines all 289.
  The whitespace half has no datum of the day that needs it and is pinned
  where a synthetic example belongs, in the parser's own suite
  ('test_parseo_concesiones.py::test_normaliza_casefold_y_colapsa_espacios').

  The flag itself has its own trap, measured on the same fixture:
  'importe' equals 'ayudaEquivalente' on 600 of 600 records of the day.
  'ayuda_supera_importe' has to mean "strictly exceeds" -- with '>=' every
  one of those 600 rows would raise the flag, and every one of the 291
  organisations would then violate 'concesion_bandera_coherente' on
  insert, so the whole day would fail to load while the parser's own test
  suite stayed green.

  Scenario: Instrumento text is matched despite the source's own case and whitespace
    Given the 291 organisations of the day 2026-09-03 fixture and the real instrumentos taxonomy
    When each record is parsed
    Then all 291 produce a Concesion and none is quarantined for its instrumento
    And 289 match the id of "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN " and 2 match "GARANTÍA"

  Scenario: An instrumento with no match anywhere in the taxonomy is quarantined, never stored as NULL
    Given a record whose instrumento text matches nothing in the taxonomy
    When it is parsed
    Then it is quarantined as an unknown instrumento, and the detail quotes the unmatched text itself
    And it is not returned as a Concesion

  Scenario Outline: ayuda_supera_importe is raised only when the aid strictly exceeds the importe
    Given a record whose importe is <importe> and whose ayudaEquivalente is <ayuda>
    When it is parsed
    Then it produces a Concesion whose ayuda_supera_importe is <bandera>

    Examples:
      | importe | ayuda | bandera |
      | 100.0   | 200.0 | true    |
      | 200.0   | 150.0 | false   |
      | 200.0   | 200.0 | false   |
