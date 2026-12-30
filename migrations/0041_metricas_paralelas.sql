-- 0041_metricas_paralelas.sql -- las siete métricas que leen concesiones
-- vuelven al predicado de dos brazos de `0033` (c), escrito como subconsultas
-- escalares (la evaluación una vez por lectura de `0037`), y
-- `v_metrica_ruta` une `ruta_convocatoria` directamente (pendientes R-7).
-- Mismas filas, mismas columnas.
--
-- ## (a) Lo medido
--
-- El 2026-10-28, en una copia de `boe_demo.dump` (1.476.545 concesiones
-- vigentes: 2025 entero y enero-octubre de 2026), `metricas` sin periodo
-- tardaba 51 s, y las siete vistas que leen `v_concesion_rollup` ponían
-- 24 de ellos (3,9-5,2 s cada una). La causa es la estimación del predicado
-- de `0037` (b):
--
--   fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
--
-- es un rango con dos extremos que el planificador no conoce, que estima en
-- casi ninguna fila (`rows=2` de 1.476.545). Con esa estimación el Index
-- Scan en serie sobre `concesion_fecha_concesion_actual_idx` parece más
-- barato que cualquier plan paralelo, y lo elige siempre, también sin
-- periodo, cuando la verdad es la tabla entera. La misma agregación escrita
-- con el rango en literales corre con dos trabajadores (Gather Merge) en
-- 2,4 s donde la vista tarda 5,2 s. El rol de las páginas no limita el
-- paralelismo; el del chat lo apaga (G1), y para él nada empeora: sin
-- periodo, el Seq Scan en serie cuesta lo que el Index Scan de toda la
-- tabla.
--
-- ## (b) El predicado
--
-- Los dos brazos de `0033` (c), cada uno como subconsulta escalar (un
-- InitPlan, resuelto una vez por lectura, como en `0037`):
--
--   ((SELECT desde FROM v_periodo) IS NULL
--     OR fecha_concesion >= (SELECT desde FROM v_periodo))
--   AND ((SELECT hasta FROM v_periodo) IS NULL
--     OR fecha_concesion < (SELECT hasta FROM v_periodo))
--
-- Un `OR` con un parámetro no puede usar el índice, así que el planificador
-- estima una lectura grande y elige el Seq Scan paralelo: la agregación de
-- prueba de (a) baja de 5,2 s a 2,2 s, y con un mes puesto tarda 0,5 s donde
-- el Index Scan tardaba 0,03 s. Ese es el trato: la página sin periodo (la
-- de entrada, y la única que lee el chat) deja de pagar la tabla entera en
-- serie siete veces, y la página con periodo paga una lectura paralela de la
-- tabla por vista, dentro de holgura de sus 30 s.
--
-- Las dos formas son la misma condición salvo en una `fecha_concesion`
-- `'infinity'`, que la forma de `0037` dejaba fuera sin periodo y ésta deja
-- pasar: es la condición original de `0033` (c), y el parser escribe
-- `fecha_concesion` desde un `date` de Python, que no la admite (el mismo
-- argumento de `0037` (b)). `tests/db/test_metricas_paralelas.py` lee las
-- siete antes y después, sin periodo, con un mes, con un mes sin datos y con
-- un solo ajuste puesto, y da las mismas filas.
--
-- ## (c) `v_metrica_ruta` lee el rollup una vez (R-7)
--
-- Hasta aquí unía `v_concesion_rollup` con `SELECT DISTINCT id_convocatoria,
-- clase, regla, version FROM v_ruta_convocatoria`, y esa vista es otra
-- agregación entera del rollup: dos pasadas por lectura. La clasificación
-- vive en la tabla `ruta_convocatoria`, que es lo que `v_ruta_convocatoria`
-- une (`0027`): unirla directamente, con su mismo `version = 'regex-v1'`, da
-- las mismas filas con una pasada. El `WHERE clase IS NOT NULL` queda: dice
-- lo mismo que antes (una convocatoria sin fila clasificada no sale).
--
-- ## (d) Lo que no cambia
--
-- Ninguna cifra y ninguna columna: los mismos nombres, tipos y orden
-- (`CREATE OR REPLACE VIEW` no deja otra cosa), así que el texto del esquema
-- que lee el chat y la huella de su prompt (`27f0f04ff1fd`) no cambian. Las
-- cinco métricas que sólo leen contratos (`v_metrica_concentracion_organo`,
-- `v_metrica_procedimiento`, `v_metrica_concentracion_organo_top3`,
-- `v_metrica_dependencia_adjudicatario`,
-- `v_metrica_pares_organo_adjudicatario`) se quedan como las dejó `0037`:
-- sus lecturas son de milisegundos y este fichero no las toca. `v_periodo`,
-- `v_anuncio_publicado`, `v_ruta_convocatoria`, `v_cobertura` y
-- `v_retraso_convocante` tampoco. `CREATE OR REPLACE VIEW` conserva los
-- `GRANT`, así que `roles_demo.sql` no cambia. Esta migración no escribe
-- datos, y `0001`-`0040` no se editan.

CREATE OR REPLACE VIEW v_metrica_concentracion_convocante AS
SELECT 'concesiones'::text AS libro,
       convocante_id,
       sum(concesiones)::bigint                          AS concesiones,
       count(*)                                          AS beneficiarios,
       sum(euros)                                        AS euros,
       max(euros)                                        AS euros_top1,
       sum(euros) FILTER (WHERE puesto <= 3)             AS euros_top3,
       round(sum((euros / nullif(total, 0)) ^ 2) * 10000, 2) AS hhi
FROM (SELECT convocante_id,
             clave,
             count(*)               AS concesiones,
             sum(ayuda_equivalente) AS euros,
             row_number() OVER (PARTITION BY convocante_id
                                ORDER BY sum(ayuda_equivalente) DESC, clave) AS puesto,
             sum(sum(ayuda_equivalente)) OVER (PARTITION BY convocante_id)  AS total
        FROM (SELECT convocante_id,
                     CASE WHEN nif_beneficiario IS NOT NULL
                          THEN 'nif:' || nif_beneficiario
                          ELSE 'idp:' || id_persona::text
                     END AS clave,
                     ayuda_equivalente
                FROM v_concesion_rollup
               WHERE convocante_id IS NOT NULL
                 AND ((SELECT desde FROM v_periodo) IS NULL
                      OR fecha_concesion >= (SELECT desde FROM v_periodo))
                 AND ((SELECT hasta FROM v_periodo) IS NULL
                      OR fecha_concesion < (SELECT hasta FROM v_periodo))) AS r
       GROUP BY convocante_id, clave) AS b
GROUP BY convocante_id;

CREATE OR REPLACE VIEW v_metrica_dependencia_beneficiario AS
SELECT 'concesiones'::text AS libro,
       clave,
       sum(concesiones)::bigint AS concesiones,
       count(*)                 AS convocantes,
       sum(euros)               AS euros,
       max(euros)               AS euros_convocante_principal,
       (array_agg(convocante_id ORDER BY euros DESC, convocante_id))[1]
                                AS convocante_principal
FROM (SELECT clave,
             convocante_id,
             count(*)               AS concesiones,
             sum(ayuda_equivalente) AS euros
        FROM (SELECT convocante_id,
                     CASE WHEN nif_beneficiario IS NOT NULL
                          THEN 'nif:' || nif_beneficiario
                          ELSE 'idp:' || id_persona::text
                     END AS clave,
                     ayuda_equivalente
                FROM v_concesion_rollup
               WHERE convocante_id IS NOT NULL
                 AND ((SELECT desde FROM v_periodo) IS NULL
                      OR fecha_concesion >= (SELECT desde FROM v_periodo))
                 AND ((SELECT hasta FROM v_periodo) IS NULL
                      OR fecha_concesion < (SELECT hasta FROM v_periodo))) AS r
       GROUP BY clave, convocante_id) AS p
GROUP BY clave;

CREATE OR REPLACE VIEW v_metrica_pares_repetidos AS
SELECT 'concesiones'::text AS libro,
       convocante_id,
       clave,
       count(*)                                           AS concesiones,
       count(DISTINCT date_trunc('month', fecha_concesion)) AS meses_distintos,
       sum(ayuda_equivalente)                             AS euros
FROM (SELECT convocante_id,
             CASE WHEN nif_beneficiario IS NOT NULL
                  THEN 'nif:' || nif_beneficiario
                  ELSE 'idp:' || id_persona::text
             END AS clave,
             fecha_concesion,
             ayuda_equivalente
        FROM v_concesion_rollup
       WHERE convocante_id IS NOT NULL
         AND ((SELECT desde FROM v_periodo) IS NULL
              OR fecha_concesion >= (SELECT desde FROM v_periodo))
         AND ((SELECT hasta FROM v_periodo) IS NULL
              OR fecha_concesion < (SELECT hasta FROM v_periodo))) AS r
GROUP BY convocante_id, clave;

CREATE OR REPLACE VIEW v_metrica_composicion AS
SELECT 'concesiones'::text AS libro,
       'tipo_entidad'::text AS eje,
       coalesce(e.tipo_entidad, '(nulo)') AS valor,
       count(*)                 AS filas,
       sum(r.ayuda_equivalente) AS euros
  FROM v_concesion_rollup AS r
  JOIN entidad AS e ON e.nif = r.nif_beneficiario
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR r.fecha_concesion >= (SELECT desde FROM v_periodo))
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR r.fecha_concesion < (SELECT hasta FROM v_periodo))
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'nivel1', coalesce(nivel1, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR fecha_concesion >= (SELECT desde FROM v_periodo))
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR fecha_concesion < (SELECT hasta FROM v_periodo))
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'instrumento', coalesce(instrumento::text, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR fecha_concesion >= (SELECT desde FROM v_periodo))
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR fecha_concesion < (SELECT hasta FROM v_periodo))
 GROUP BY 3
UNION ALL
SELECT 'contratos', 'dominio_politica', dominio_politica::text,
       count(*), sum(importe_lote) FILTER (WHERE representa_al_lote)
  FROM v_adjudicacion
 WHERE dominio_politica IS NOT NULL
   AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
        OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                             WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                               AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
 GROUP BY 3;

CREATE OR REPLACE VIEW v_metrica_fin_de_mes AS
SELECT 'concesiones'::text AS libro,
       to_char(inicio, 'YYYY-MM') AS mes,
       count(*)                   AS concesiones,
       sum(ayuda_equivalente)     AS euros,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE fecha_concesion = ultimo), 0)
                                  AS euros_ultimo_dia,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE fecha_concesion > ultimo - 3), 0)
                                  AS euros_ultimos_3_dias
FROM (SELECT fecha_concesion,
             ayuda_equivalente,
             date_trunc('month', fecha_concesion)::date AS inicio,
             -- el último día del MES, no el último observado
             (date_trunc('month', fecha_concesion)
              + interval '1 month - 1 day')::date      AS ultimo
        FROM v_concesion_rollup
       WHERE ((SELECT desde FROM v_periodo) IS NULL
              OR fecha_concesion >= (SELECT desde FROM v_periodo))
         AND ((SELECT hasta FROM v_periodo) IS NULL
              OR fecha_concesion < (SELECT hasta FROM v_periodo))) AS r
GROUP BY inicio, ultimo;

CREATE OR REPLACE VIEW v_metrica_solapamiento AS
SELECT 'contratos'::text AS libro,
       k.nif,
       k.contratos,
       k.euros_contratos,
       coalesce(g.concesiones, 0)  AS concesiones,
       coalesce(g.euros, 0)        AS euros_concesiones,
       k.euros_compartidos
FROM (SELECT upper(nif_adjudicatario)         AS nif,
             count(*)                  AS contratos,
             coalesce(sum(importe_propio), 0) AS euros_contratos,
             coalesce(sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1), 0)
                                       AS euros_compartidos
        FROM v_adjudicacion
       WHERE NOT adjudicatario_sin_clave
         AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
              OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                   WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                     AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
       GROUP BY upper(nif_adjudicatario)) AS k
JOIN entidad AS e ON e.nif = k.nif
LEFT JOIN (SELECT nif_beneficiario       AS nif,
                  count(*)               AS concesiones,
                  sum(ayuda_equivalente) AS euros
             FROM v_concesion_rollup
            WHERE nif_beneficiario IS NOT NULL
              AND ((SELECT desde FROM v_periodo) IS NULL
                   OR fecha_concesion >= (SELECT desde FROM v_periodo))
              AND ((SELECT hasta FROM v_periodo) IS NULL
                   OR fecha_concesion < (SELECT hasta FROM v_periodo))
            GROUP BY nif_beneficiario) AS g ON g.nif = k.nif
WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
   OR g.nif IS NOT NULL;

CREATE OR REPLACE VIEW v_metrica_ruta AS
SELECT 'concesiones'::text AS libro,
       version,
       nivel1,
       count(*)   AS convocatorias,
       sum(euros) AS euros,
       count(*) FILTER (WHERE clase = 'concesion_directa')                                  AS convocatorias_concesion_directa,
       coalesce(sum(euros) FILTER (WHERE clase = 'concesion_directa'), 0)                   AS euros_concesion_directa,
       count(*) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R5')                 AS convocatorias_r5,
       coalesce(sum(euros) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R5'), 0)  AS euros_r5,
       count(*) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R6')                 AS convocatorias_r6,
       coalesce(sum(euros) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R6'), 0)  AS euros_r6,
       count(*) FILTER (WHERE clase = 'concurrencia_competitiva')                           AS convocatorias_concurrencia_competitiva,
       coalesce(sum(euros) FILTER (WHERE clase = 'concurrencia_competitiva'), 0)            AS euros_concurrencia_competitiva,
       count(*) FILTER (WHERE clase = 'convenio')                                           AS convocatorias_convenio,
       coalesce(sum(euros) FILTER (WHERE clase = 'convenio'), 0)                            AS euros_convenio,
       count(*) FILTER (WHERE clase = 'sin_determinar')                                     AS convocatorias_sin_determinar,
       coalesce(sum(euros) FILTER (WHERE clase = 'sin_determinar'), 0)                      AS euros_sin_determinar
  FROM (SELECT c.id_convocatoria,
               c.nivel1,
               sum(c.ayuda_equivalente) AS euros,
               r.clase,
               r.regla,
               r.version
          FROM v_concesion_rollup AS c
          JOIN (SELECT id_convocatoria, clase, regla, version
                  FROM ruta_convocatoria
                 WHERE version = 'regex-v1') AS r
            ON r.id_convocatoria = c.id_convocatoria
         WHERE ((SELECT desde FROM v_periodo) IS NULL
                OR c.fecha_concesion >= (SELECT desde FROM v_periodo))
           AND ((SELECT hasta FROM v_periodo) IS NULL
                OR c.fecha_concesion < (SELECT hasta FROM v_periodo))
         GROUP BY c.id_convocatoria, c.nivel1, r.clase, r.regla, r.version) AS v
 WHERE clase IS NOT NULL
 GROUP BY version, nivel1;
