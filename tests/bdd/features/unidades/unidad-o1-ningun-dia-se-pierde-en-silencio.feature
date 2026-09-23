Feature: ningún día se pierde en silencio
  Un día que falla no es un día que se olvida: vuelve a la cola con una
  espera que crece -- 5, 10, 20 y 40 minutos -- porque una fuente caída no
  se arregla reintentando al segundo y cada reintento es una petición a un
  servicio público. El que agota sus cinco intentos no se borra: queda en
  `dead_letter`, a la vista en la salida del conductor y en `v_cobertura`,
  y sólo una persona lo reabre.

  Un proceso que muere a mitad de día deja su reclamo `en_curso`. Pasado
  el arrendamiento de tres horas otro lo retoma, y eso no cuenta como
  intento: sólo un fallo observado sube `intentos`.

  @db
  Scenario: A failed day is claimable again only after its backoff
    Given a bdns day queued and claimed at T0
    When it fails at T0
    Then nothing is claimable one microsecond before T0 plus 5 minutes
    And the day is claimed at T0 plus 5 minutes carrying one attempt

  @db
  Scenario: The fifth failure is printed as dead_letter and the row stays in the table
    Given a bdns day that has already failed four times
    When cola procesar bdns runs against a source whose transport is cut
    Then the day is printed as "bdns 2026-01-30: dead_letter (intentos 5)"
    And the row is still in the table as dead_letter with 5 attempts
    And v_cobertura publishes concesiones dias en dead_letter as 1/1
    And the exit code is 1

  @db
  Scenario: A stale lease is reclaimed without counting an attempt
    Given a bdns day that failed once and was claimed again at T1
    Then nothing is claimable at T1 plus 3 hours
    And the day is claimed one microsecond after T1 plus 3 hours still carrying one attempt
    And its row still says 1 attempt
