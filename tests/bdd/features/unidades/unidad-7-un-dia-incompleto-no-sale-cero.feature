Feature: A día that is not whole never exits zero, and says with its denominador what is missing
  Criterion 6 of unit 7's design §4, and the reason it exists: without
  it, criteria 1 to 5 are **all** satisfiable by a run that drops
  anuncios and reports success. It is the criterion unit 6 had to add as
  its clause 4, in the same shape and for the same reason.

  **The fallo is real, not narrated.** The mock transport answers 404 to
  one identificador the captured sumario of 2025-03-12 actually declares
  -- `BOE-B-2025-8957`, the first of its 46 -- so the run meets a fetch
  that fails rather than a flag that says one failed. A 404 on an anuncio
  the sumario declared is a **documento que falta**, never an ausencia
  esperada, and the único sitio where those two meanings could be
  confused is the handler that excuses the domingo.

  **What is asserted is the sentence the operator reads**, not only the
  número inside it. Deleting the whole parte parcial and leaving the
  código de salida in place is a mutation this repository has watched
  survive, so the parte is asked for by its three parts: the cifra, its
  denominador, and the nombre of what to ask for again. A recuento on its
  own leaves the operator without knowing what to re-request.

  **And the counterweight is load-bearing.** A conductor that exited 1
  always would satisfy the first scenario perfectly, so the second runs
  the same día with nothing failing and requires 0 and the full cuenta.
  Both read l0_documentos with their own SELECT afterwards, never the
  Resultado of the run under judgement.

  See docs/superpowers/specs/2026-09-16-unidad-7-boe-design.md §4 y §6.

  @db
  Scenario: A día whose sumario declares 46 and whose store holds 45 exits non-zero and names what is missing
    Given the captured sumario of 2025-03-12 and its 46 anuncios
    And the anuncio BOE-B-2025-8957 answers 404, as one the sumario declared
    When the día 2025-03-12 is recogido from the línea de órdenes
    Then the código de salida is 1
    And the parte names the cifra 45 with its denominador 46
    And the parte names BOE-B-2025-8957 as the 1 of 46 to ask for again
    And l0_documentos holds 45 anuncios of that día, counted with its own SELECT

  # El contrapeso. Sin él, un conductor que saliera 1 siempre cumple el
  # escenario de arriba y la unidad no tiene camino de ida.
  @db
  Scenario: The same día with nothing failing exits zero and names both cifras
    Given the captured sumario of 2025-03-12 and its 46 anuncios
    When the día 2025-03-12 is recogido from the línea de órdenes
    Then the código de salida is 0
    And the parte names the cifra 46 with its denominador 46
    And nothing is named as missing, and no parte parcial is printed
    And l0_documentos holds 46 anuncios of that día, counted with its own SELECT
