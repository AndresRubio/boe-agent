Feature: la truncación va en la fila
  El retraso de publicación es una métrica de cumplimiento legal: cuántos
  días pasan entre que se concede una ayuda y que la fuente la registra.
  Se sirve por mes de concesión, y cada mes lleva en la MISMA fila el
  horizonte de observación contra el que se midió -- nunca en una nota al
  pie. Un p90 sin la ventana que lo trunca se lee como un hecho completo
  cuando no lo es; si el p90 alcanza el horizonte, la fila lo marca.

  El valor es una columna generada: `fecha_alta - fecha_concesion`,
  calculada por la base. Ninguna ruta de código puede escribirla, y por
  tanto ninguna puede escribirla mal.

  @db
  Scenario: The lag is generated from its own row and cannot be written
    Given current concesiones with known award and registration dates
    When the base is asked
    Then every current row has retraso_publicacion equal to fecha_alta minus fecha_concesion
    And an INSERT naming retraso_publicacion is refused

  @db
  Scenario: A month serves its smallest horizon and marks a censored p90
    Given a month with two BDNS windows fetched on different dates and a p90 that reaches the smaller horizon
    When the base is asked
    Then v_retraso_publicacion serves the smaller horizon for that month
    And that month has p90_censurado true
    And a second month whose horizon is far above its p90 has p90_censurado false and not NULL

  @db
  Scenario: The report carries the horizon on the same line
    Given a month with two BDNS windows fetched on different dates and a p90 that reaches the smaller horizon
    When the retrasos report is printed
    Then the censored month line carries its horizon, its swept windows and p90 CENSURADO
    And the other month line has no CENSURADO
    And no printed line contains a percent sign
