Feature: el dominio desconocido se cuenta
  `dominio_politica` es `integer NOT NULL`, nunca nullable: un
  `departamento_codigo` sin fila en `datos/dominio_politica.csv` no
  desaparece de la cuenta, se guarda como `0`, el explícito "no mapeado".
  El comando publica la cuota de órganos mapeados sobre `órganos vigentes`,
  nunca sobre `contratos vigentes` -- son dos poblaciones distintas.

  @db
  Scenario: un departamento sin fila en el CSV mapea a dominio_politica cero
    Given the current contrato rows carry one organo whose departamento has no row in the CSV
    When the organo dimension is recomputed
    Then that organo row has dominio_politica equal to zero
    And the command reports the mapped share over organos vigentes
