Feature: A bug is not an anomaly of the source
  'l0_paginas' constrains itself with CHECK constraints, and they are not
  all the same kind of thing. That a page does not fit its 'page_size'
  describes something the **source** did -- BDNS drops the parameters it
  does not recognise, so a 'pageSize' that stopped being recognised
  produces exactly this -- and it is wrapped as PaginaIncoherente so unit
  3's orchestrator can catch it with the same 'except ErrorIngesta' as
  everything else. That a 'content_hash' is not a sha256 describes that
  **our own hashing** is broken, and ErrorIngesta's docstring says bugs
  must not reach that 'except': the orchestrator would note the page as
  one more source anomaly, skip it, and carry on with the broken hash
  function.

  So the boundary is where the damage is: '_CHECKS_DE_LA_FUENTE' is
  wrapped, '_CHECKS_DE_ESTE_CODIGO' propagates raw, and so does any
  constraint nobody has classified -- the safe direction. Eighth instance
  of the signature failure, and it was dormant only until unit 3 landed.
  'barrido' now catches ErrorIngesta once per day, and it reached the same
  conclusion from the other side: '_BUGS_QUE_NO_SE_ANOTAN' pulls
  PersonaFisicaEnL0 and ContenidoAlterado back *out* of that 'except',
  because they inherit from ErrorIngesta while describing bugs of ours.
  Two units now depend on this boundary being drawn where it is; what
  these scenarios pin is which failures reach it at all. See PROGRESS.md
  §11 fix round 4, and §12.

  **That the classification stays complete is deliberately not re-asserted
  here.** It is already enforced against Postgres' own catalogue by
  tests/db/test_paginas_redactadas.py::TestQueSeEnvuelveYQueNo::test_toda_restriccion_check_
  de_la_tabla_esta_clasificada, which asks 'pg_constraint' what CHECKs the
  table actually has and requires each one to appear in exactly one list,
  so a constraint added in a future migration without a decision turns the
  suite red. A second copy here would be a second copy of the truth, which
  is the thing that test exists to avoid. What these scenarios pin is the
  other half, which that test does not touch: what 'guardar_pagina' does
  with a violation once it happens, on each side of the boundary and on
  neither side of it.

  The refusals below claim two things at once, and the second is the load-bearing
  half. That a rejected row is absent is Postgres' doing, not ours: a CHECK
  violation cannot write. What *is* ours is that the connection comes back
  usable -- 'guardar_pagina' rolls back before re-raising -- because unit 3's
  orchestrator catches the wrapped failure and carries on to the next page, and
  a connection left in a failed transaction would abort that page too, for a
  reason having nothing to do with it. Reading the table is how both are
  checked at once: on an aborted transaction the read itself raises.

  @db
  Scenario: A page that does not fit its 'page_size' is an expected anomaly of the source
    Given a page carrying 5 registros saved with a 'page_size' of 3
    When the page is saved
    Then it is refused as an incoherent página, inside the ErrorIngesta hierarchy
    And the message names the constraint that was violated
    And nothing is written and the connection is left usable for the next page

  @db
  Scenario: A 'content_hash' that is not a sha256 is our bug and propagates raw
    Given our own hash function has been broken into returning something that is not a sha256
    When the page is saved
    Then the CHECK violation propagates raw, outside the ErrorIngesta hierarchy
    And nothing is written and the connection is left usable for the next page

  # The default, and the one no other test reaches. Classifying by
  # "is it in _CHECKS_DE_ESTE_CODIGO?" instead of "is it absent from
  # _CHECKS_DE_LA_FUENTE?" would keep every other scenario green while
  # wrapping an unclassified constraint as a source anomaly -- and an
  # unclassified constraint is, by definition, one nobody has decided
  # about yet.
  @db
  Scenario: A CHECK nobody has classified propagates raw, which is the safe direction
    Given the table carries a CHECK constraint that is in neither list
    When the page is saved
    Then the CHECK violation propagates raw, outside the ErrorIngesta hierarchy
    And nothing is written and the connection is left usable for the next page
