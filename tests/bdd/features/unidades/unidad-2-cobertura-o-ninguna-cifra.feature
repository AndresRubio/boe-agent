Feature: Coverage is reconciled, or no figure is published
  The governing property of this project is that **every published figure
  can state its own coverage**: "de los 2.147.632 registros del
  2025-12-01, 2.143.341 eran beneficiarios personas físicas excluidos por
  alcance" (docs/superpowers/specs/ingestion/05-scope-rules.md). Esa cifra
  decia 2.013.406 hasta la unidad 6, que pagino el dia entero: 2.013.406 es
  el conteo de finalidad=15, no lo que descarta la regla de alcance, que
  tira todo beneficiario que empiece por asterisco en todas las finalidades. A window
  that does not reconcile against the universe the source itself declared
  is precisely a window whose coverage cannot be stated, so 'cobertura'
  refuses -- CoberturaIrreconciliable -- instead of returning the sum of
  whatever happens to be on disk.

  This is invariant "a failed count is never zero" on the read path, and
  the reason it earns an acceptance gate of its own is that the function
  which enforces it was *itself* the fifth instance of this project's
  signature failure -- a guard satisfied while the property it protects is
  violated -- found inside the function added in fix round 1 to prevent
  exactly that. Its first version summed the latest observation of every
  page ever seen for the window, with no notion of which pages belong to
  the current traversal, and answered with aplomb 281/299/580 for a day
  that held 210/170/380, and 477/523/1000 for a day of 291/309/600
  re-ingested at another pageSize. Neither raised. The root cause was the
  data model, not the query: 'pagina' identifies nothing on its own, and
  until 0005 the table stored neither 'page_size' nor 'total_elements', so
  no guard *could* have caught it. See PROGRESS.md §11, fix rounds 1 and 2.

  Every scenario here needs Postgres and every scenario carries '@db'
  itself. The tag stays on scenarios and never moves up to the Feature,
  for the reason given in invariantes/vacio-sospechoso-es-error.feature.

  @db
  Scenario: A window whose pages do not sum to the declared total states no coverage
    Given the day 2026-09-03 was ingested in pages of 200 with the third page blocked by the WAF
    When the coverage of that ventana is asked for
    Then it refuses as irreconcilable, naming the 400 it holds against the 600 the source declares

  @db
  Scenario: A window that was never ingested is refused, never reported as zero
    Given nothing has been ingested
    When the coverage of an unknown ventana is asked for
    Then it refuses as irreconcilable, distinguishing 'not ingested' from 'having no registros'

  @db
  # Since B6 a day that shrinks and finishes its walk reconciles: the page that
  # lies beyond the new end is outside the cut. What still has two states is a
  # walk cut short inside the new range (design B6 section 2.1).
  Scenario: Pages declaring different totals are two states of the source, not one coverage
    Given the day 2026-09-03 was ingested whole in pages of 200 and then re-ingested after shrinking to 380 records with the walk blocked by the WAF on its second page
    When the coverage of that ventana is asked for
    Then it refuses as irreconcilable, naming both declared totals, 600 and 380

  # The two pageSizes are two partitions of the same window, not two
  # versions of it, and both are valid observations. L0 deletes nothing,
  # so all four rows stay on disk; what the coverage figure describes is
  # the most recent slice alone. And because they are not versions, the
  # page of 10000 is a new page, not a correction of page 0 of 200: the
  # coverage cannot tell the two apart -- the row is written either way --
  # so the last step asks the ingestion itself.
  @db
  Scenario: A window re-ingested at another pageSize reports the current slice, not the mix
    Given the day 2026-09-03 was ingested in pages of 200 and then again in one page of 10000
    When the coverage of that ventana is asked for
    Then the coverage is 291 organisations and 309 personas físicas over 600 declared
    And it is stated over the 1 page of 10000 alone, not over the 4 pages of both slices
    And the second ingestion stored its page as nueva, not as a correction of the first slice

  # The counterweight, and it is load-bearing: a guard that refuses every
  # window would satisfy every scenario above while publishing nothing at
  # all, which is its own way of failing.
  @db
  Scenario: A window ingested whole and coherent does state its coverage
    Given the day 2026-09-03 was ingested whole in pages of 200
    When the coverage of that ventana is asked for
    Then the coverage is 291 organisations and 309 personas físicas over 600 declared
    And it is stated over the 3 pages of 200 that were ingested
