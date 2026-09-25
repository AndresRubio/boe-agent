Feature: la ruta de concesión se sirve como horquilla, nunca sin su error
  El dueño decidió (PROGRESS §35) que la ruta de concesión no se publica
  como una cuota única de concesión directa. Se publica por nivel1 como una
  horquilla de las cuatro rutas, lado a lado, en convocatorias y en euros,
  en una columna "directa (título)" con dos subfilas: R5, asignaciones
  fijadas por destinatario, y R6, un destinatario nombrado, que el título
  deja inferir pero no dice.

  regex-v1 no se equivoca cuando dice directa, pero se le escapan muchas,
  sobre todo en ESTADO: su cifra de directas es un suelo, y su error medido
  en el conjunto de prueba sale debajo de la horquilla cada vez, calculado
  al ejecutarse. Las etiquetas de prueba las puso un modelo y el dueño
  declinó que las revisara una persona (PROGRESS §35): el informe lo dice.

  Una convocatoria con concesiones vigentes que aún no tiene ruta no
  desaparece: la cuenta `v_cobertura`, y sale entre las compañeras.

  @db
  Scenario: The bracket prints four routes per nivel1 with R5 and R6 apart, the measured error and no share
    Given two ESTADO convocatorias with current grants, one to political groups and one open call, classified, and a LOCAL convocatoria added after the classification
    When the metricas report is printed
    Then the route block prints ESTADO with directa (título) 1/2, of them R5 1/2 and R6 0/2
    And the route block prints the held-out error with ESTADO recall 3/9 and calls the direct count a floor
    And the held-out error says its labels are a model's reading, not checked by a person
    And the route block carries no percentage
    And the grants companions after the route block count 1 of 3 convocatorias without a route
