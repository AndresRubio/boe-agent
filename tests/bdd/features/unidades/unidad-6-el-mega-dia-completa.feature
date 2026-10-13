Feature: The mega-day completes, and a mega-day that did not is never called complete
  The second done-criterion of unit 6, corrected by measurement: the spec
  said *2025-12-01 completes*, and 2025-12-01 is the **second** biggest day
  of 2025. The biggest is **2025-11-03 with 2.199.126 records** (probed
  twice by the coordinator); 2025-12-01 has 2.147.632. The figure in the
  spec is exact, which is why nobody caught it -- and a criterion aimed at
  the second biggest day is met without ever having tried the maximum load.
  So the criterion names both days, biggest first.

  **The real run belongs to another task; what is here is the scenario, and
  it runs on doubles.** What the doubles reproduce is what the property is
  decided by: the **page count** (220 and 215 at the pageSize of 10.000 the
  measurement fixed), the **declared total**, and the **discard
  proportion** -- ~98,6 % of the records of a mega-day are masked physical
  persons dropped at the ingest edge, so a mega-day leaves in L0 a few tens
  of thousands of organisations spread over its pages, not two million
  rows. What is scaled down is only how many survivors each page stores.
  That is deliberate and it is where the load is: "the day is complete" is
  decided by comparing counts against `total_elements`, never by the size
  of a payload, and a scenario that materialised 2,2 M records would be
  measuring testcontainers rather than the guard.

  **Where the población comes from and how it can fail.** The two days are
  seeded into L0 page by page through `paginas_redactadas.guardar_pagina` -- the same
  function the real ingesta calls -- with the measured shape above, and the
  book is written through `conteos.registrar_observacion`. Nothing here
  reads the summary of the thing under judgement: every Then asks
  `paginas_redactadas.cobertura` and `barrido.completitud_del_rango`, which recount from
  the tables. The falsifying scenario is the third one: a single page taken
  out of a 220-page day leaves the book still saying `ingerida`, and the
  day must stop being cubierto -- it becomes `sin_respaldo_en_l0`, which is
  the one state that exists because believing the book over L0 is how
  cobertura gets published over a hole.

  @db
  Scenario Outline: A mega-day whose pages L0 sostiene is cubierto, and the rango is completo
    Given the day <dia> is in L0 with its <paginas> pages and <registros> declared records
    And the book says the day was ingerida
    When the completitud of the rango <dia> .. <dia> is asked
    Then L0 declares the cobertura of <dia> with its <registros> recibidos over <paginas> pages
    And the day is cubierto, 1 de 1, and the rango is completo
    And no motivo de salida is raised for that rango

    # Sólo el mayor día: 2025-12-01 (215 páginas, 2147632) recorría el mismo
    # camino -- páginas llenas y una última a medias, sin rama por fecha ni
    # por número de páginas en `cobertura` ni en `completitud_del_rango` --;
    # el escenario @red de abajo sigue nombrando los dos días.
    Examples:
      | dia        | paginas | registros |
      | 2025-11-03 | 220     | 2199126   |

  # El escenario que falsifica al de arriba. El libro sigue diciendo
  # `ingerida`: la contradicción sólo aparece si a L0 se le pregunta.
  @db
  Scenario: A mega-day missing one page is not cubierto, however the book reads
    Given the day 2025-11-03 is in L0 with its 220 pages and 2199126 declared records
    And the book says the day was ingerida
    And one page in the middle of the day is missing from L0
    When the completitud of the rango 2025-11-03 .. 2025-11-03 is asked
    Then the day is not cubierto, and it counts as sin respaldo en L0, 1 de 1
    And the rango is not completo, and the motivo de salida names the day
    And L0 refuses to declare any cobertura for the day rather than declaring a smaller one

  # La reanudación de la tarea 8, medida por peticiones y no por el
  # contador del resumen: un mega-día interrumpido cuesta 21 peticiones en
  # vez de 220 porque empieza en la página de control.
  @db
  Scenario: An interrupted mega-day resumes at the control page and not at page 0
    Given a day of 20 pages whose first 18 pages are already in L0
    When the day is ingested again
    Then the pages asked of the fuente start at the control page, not at page 0
    And every page of the day is in L0 afterwards, and its cobertura cuadra

  # El contrapeso: si la reanudación no encaja, se paga el día entero en
  # vez de lanzar. Lanzar sería no converger -- el día se quedaría en rojo
  # para siempre --, y una reanudación que se abandona en silencio y
  # re-pagina es exactamente lo correcto.
  @db
  Scenario: A resumption that does not fit is abandoned and the whole day is paid for
    Given a day of 20 pages whose stored prefix declares a total the fuente no longer declares
    When the day is ingested again
    Then nothing is raised, and every page from 0 is asked of the fuente
    And every page of the day is in L0 afterwards, and its cobertura cuadra

  # La única aserción de este fichero que le pregunta a la fuente. Afirma
  # la RELACIÓN que corrige el spec -- el mayor día de 2025 es 2025-11-03,
  # no 2025-12-01 -- e INFORMA las dos cifras, con aviso de deriva por
  # encima del 5 %: la regla de deriva del diseño de Gherkin. Dos
  # peticiones con pausa, ninguna de rango ancho.
  @red
  Scenario: Measured live, 2025-11-03 is strictly bigger than 2025-12-01
    Given the live BDNS API
    When the days 2025-11-03 and 2025-12-01 are counted, one request each with a pause
    Then both counts are non-negative integers
    And 2025-11-03 is strictly bigger than 2025-12-01
    And each count is reported against its documented figure, drift above 5 per cent warned
