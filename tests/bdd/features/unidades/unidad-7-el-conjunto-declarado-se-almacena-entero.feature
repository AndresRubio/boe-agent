Feature: The conjunto declarado is stored whole, and nothing here derives it from the recorrido under judgement
  Criteria 1, 2, 7, 8 and 9 of unit 7's design §4, plus two shapes the
  plan could not list because they were found after it was written: the
  departamento that hangs its items from 'texto', and the re-ejecución
  that re-asked the BOE for every anuncio it already held.

  *(This line said "one shape" until 2026-09-17, and the closed set was
  falsified by the addition rather than by a sentence — the same shape
  the design's own §4 note warns about.)*

  **Where the población comes from.** Every scenario below runs over
  `tests/fixtures/boe/`, captured live on 2026-09-16 and committed with
  every natural person fabricated (decision D7-7, guarded by
  `tests/fixtures/test_fixtura_boe.py`):

    - `sumario-20250312.json` -- an ordinary Wednesday, 15 departamentos
      in its 5A, **46** anuncios declared. 7 of those 15 departamentos
      hang a bare object from 'item' and 8 hang a list, so §1.1's
      list-or-object artefact has 7 natural instances here and the
      criterion that pins it cannot quietly retire.
    - `sumario-20250815.json` -- a light day whose 5A carries a **bare
      object** where a list of departamentos would be, and whose único
      departamento hangs its item from **'texto'** and not from 'item'
      (design §1.4). Three levels of the same collapse in one día.
    - `anuncios/<ID>.xml` -- 47 bodies, the 46 of 03-12 and the 1 of
      08-15. The mock transport serves those exact bytes, so criterion 9
      hashes what a fixture file contains and not what a test fabricated.

  **The rule this file is built on.** Criterion 1 compares two conjuntos
  and **only one of them may come from the recorrido**: the declared side
  is read by regex from the raw bytes the transport served, never from
  'identificadores_5a'. Deriving both sides from the walk makes a walk
  defect invisible to the criterion that exists to catch it -- the same
  limit 'paginas_redactadas.py' documents for 'PersonaFisicaEnL0'. The
  raw-text reader refuses to return an empty conjunto, because a slicing
  that stopped matching would otherwise turn this criterion into an
  assertion that nothing equals nothing.

  Tags go on scenarios and never on the Feature: the WAF scenario touches
  no table and must not drag a Postgres container behind it.

  See docs/superpowers/specs/2026-09-16-unidad-7-boe-design.md §4.

  # Criterio 1. Igualdad de conjuntos, nunca un recuento: almacenar el
  # número correcto de cosas equivocadas satisface un recuento.
  @db
  Scenario: The identificadores stored for 2025-03-12 are exactly the 46 the raw sumario declares
    Given the captured sumario of 2025-03-12 and its 46 anuncios
    When the día 2025-03-12 is recogido
    Then the identificadores in l0_documentos equal the conjunto the raw sumario declares
    And that declared conjunto was read from the bytes served, by regex, and holds 46 identificadores

  # Criterio 2. La fixtura dice cuántos tiene, así que una que derivara a
  # todo-listas rompe este escenario en vez de jubilar la comprobación en
  # silencio.
  @db
  Scenario: The 7 departamentos whose item arrives as a bare object store their anuncios
    Given the captured sumario of 2025-03-12 and its 46 anuncios
    When the día 2025-03-12 is recogido
    Then the 7 anuncios whose departamento hangs a bare object are in l0_documentos, named one by one
    And the sumario still has 7 such departamentos out of 15, so the check has instances to make

  # No estaba en la lista del plan: la forma se descubrió midiendo, después
  # de escribirlo (§1.4). El recorrido ingenuo daba `None` y el
  # departamento no aportaba nada sin levantar nada, así que el día mixto
  # se perdía anuncios sin rastro. Se fija contra bytes reales y no
  # sintéticos porque para eso se capturó el 2025-08-15.
  @db
  Scenario: The departamento that hangs its items from texto stores the anuncio of 2025-08-15
    Given the captured sumario of 2025-08-15, whose único departamento hangs its item from texto
    When the día 2025-08-15 is recogido
    Then BOE-B-2025-29615 is in l0_documentos and it is the only anuncio of the día
    And the día is reported complete, 1 de 1, with nothing missing
    And the 5A of that sumario still hangs no item of its own, so the texto level is the only way in

  # Criterio 7. Se afirma sobre las sentencias que de verdad salieron, no
  # sobre el parte de `guardar_documento`: acreditar la cosa juzgada con su
  # propio parte es lo que este repositorio ha pagado varias veces.
  @db
  Scenario: Re-running 2025-03-12 issues not one INSERT, and no fetched_at moves
    Given the captured sumario of 2025-03-12 and its 46 anuncios
    And the día 2025-03-12 is already recogido whole
    When the día 2025-03-12 is recogido again through a conexión that writes down every sentencia
    Then not one INSERT was issued
    And every fetched_at is where it was, and the 47 documentos are still there

  # No es un criterio numerado del §4: es el defecto que el criterio 7 de
  # arriba dejó pasar, y por eso va pegado a él. Contar INSERT sale verde
  # con la N+1 entera encima --el camino sin cambios del almacén no
  # escribe nada--, así que lo que se mide aquí son **las peticiones**. A
  # escala de rango es el coste dominante: relanzar un mes le volvía a
  # pedir al BOE ~1.200 documentos que ya tenía en disco.
  @db
  Scenario: Re-running 2025-03-12 asks the BOE for the sumario and for not one anuncio
    Given the captured sumario of 2025-03-12 and its 46 anuncios
    And the día 2025-03-12 is already recogido whole
    When the día 2025-03-12 is recogido again through a conexión that writes down every sentencia
    Then only the sumario was pedido, and not one of the 46 anuncios
    And the first pasada did ask for all 46, so the cuaderno counts what it claims to count
    And the resultado still says 46 de 46 with 46 omitidos, so a re-ejecución does not read as an empty día

  # Criterio 8. La puerta de XML corre la misma escalera: forma antes que
  # estado. Con status 404 el peldaño del WAF tiene que ganarle al de la
  # ausencia esperada, que es donde "antes" deja de ser decorativo.
  Scenario Outline: An injected html body is refused on the XML door, whatever status it carries
    Given the XML door of BOE-B-2025-8957 answers <status> with a página del WAF
    When the anuncio is pedido through the cliente
    Then it is refused as a bloqueo del WAF, and never as an ausencia esperada

    Examples:
      | status |
      | 200    |
      | 404    |

  # Criterio 9. Tres vías, no dos: la D7-1 afirma que el hash es sobre lo
  # que el BOE mandó, y sólo la forma de tres lo ata a los bytes del cable
  # en vez de a nuestra decodificación.
  @db
  Scenario: The contenido of every anuncio round-trips three ways
    Given the captured sumario of 2025-03-12 and its 46 anuncios
    When the día 2025-03-12 is recogido
    Then for every anuncio the sha256 of the bytes received, the content_hash stored and the sha256 of the contenido read back are one and the same
    And that identity was checked over 46 anuncios, and every hash is a distinct sha256 hex

  # La mitigación de la D7-7. La fixtura está fabricada a propósito, así
  # que acredita la tubería contra bytes que nosotros escribimos; esto la
  # acredita contra los que la fuente manda de verdad. Una sola petición,
  # al ritmo del proyecto, y **no se almacena nada**: `guardar_documento`
  # queda armado para levantar si alguien lo llama.
  @red
  Scenario: Live, the bytes of one anuncio hash to what would be stored, and nothing is stored
    Given the live BOE and a store armed to refuse any escritura
    When BOE-B-2025-8957 is pedido once, at the ritmo of the proyecto
    Then the sha256 of the bytes received equals the sha256 of the text that would be stored
    And the cuerpo is an anuncio, and nothing was stored
