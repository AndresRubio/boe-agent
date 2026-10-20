-- 0037_periodo_rapido.sql -- las doce métricas leen el periodo con la forma de
-- `0036` (d), una vez por lectura, y no con el `CROSS JOIN v_periodo` de
-- `0033` (c), que el planificador evalúa en cada fila. Mismas filas, mismas
-- columnas.
--
-- ## (a) Lo medido
--
-- El 2026-10-17, en una copia de la base con la forma de la demo y con el rol
-- del chat, cuyos ajustes llevan `max_parallel_workers_per_gather = 0` (G1),
-- la lectura entera de `v_metrica_concentracion_convocante`,
-- `v_metrica_pares_repetidos` y `v_metrica_dependencia_beneficiario` tardaba
-- 11-11,5 s, y la de `v_metrica_ruta` 6,2 s. El `statement_timeout` del chat
-- es de 10 s: las tres primeras no llegaban a contestar.
--
-- La causa es el predicado de `0033` (c). PostgreSQL despliega `v_periodo`
-- dentro de la consulta, así que
--
--   (p.desde IS NULL OR fecha_concesion >= p.desde)
--   AND (p.hasta IS NULL OR fecha_concesion < p.hasta)
--
-- llega a la lectura de `concesion` como dos expresiones de
-- `nullif(current_setting(...), '')::date` sobre cada fila. No sabe cuántas
-- filas deja pasar eso, estima `rows=2` para `concesion` (91.236 de verdad) y
-- elige un Nested Loop sobre `convocante_grafia`: 16 s en `EXPLAIN ANALYZE`.
-- Con las dos condiciones escritas como en `0036` (d), la misma consulta es
-- un Hash Join de 155 ms con las mismas 763 filas (`EXCEPT ALL` en los dos
-- sentidos, vacío). `0036` (d) ya lo decía de `v_cobertura`; las métricas
-- seguían con la forma vieja (`0036` (f)).
--
-- El dueño aprobó que esta migración vaya con las del chat, para que la
-- puntuación del modelo corra sobre vistas que el chat alcanza a leer.
--
-- ## (b) El predicado
--
-- Cada vista es el cuerpo de su última definición (las nueve de `0033`, las
-- tres de `0035`) con el predicado reescrito, y nada más. Una fecha de
-- concesión, y el día de un anuncio en `meses_distintos` de
-- `v_metrica_pares_organo_adjudicatario`:
--
--   fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
--   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
--
-- Un contrato, los dos brazos de `0033` (c) con el primero como subconsulta
-- escalar, como en `0036` (d):
--
--   (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
--   OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
--                        WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
--                          AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
--
-- y el último `WHERE` de `v_metrica_solapamiento`, que con periodo exige el
-- lado de concesiones, con esa misma primera condición. Cada subconsulta
-- escalar es un InitPlan: se resuelve una vez, y la lectura de `concesion`
-- ve un rango con dos extremos que no conoce, que estima como tal (con 3.000
-- concesiones en el test del plan, 15 filas; con el `CROSS JOIN`, 1).
--
-- Las dos formas son la misma condición: `fecha_concesion` es `NOT NULL`
-- (`0007`) y `fecha` sale de `ventana`, `NOT NULL` (`0009`), así que un
-- ajuste sin poner deja pasar cada fila igual que el `IS NULL OR` de antes.
-- La única fila que las separaría es una fecha `'infinity'`, que la forma
-- nueva deja fuera sin periodo: ninguna CHECK la prohíbe, pero `ventana`
-- tiene forma de día y el parser escribe `fecha_concesion` desde un `date`
-- de Python, que no la admite. `tests/db/test_periodo_rapido.py` lee las
-- doce antes y después de esta migración, sin periodo, con un mes, con un mes
-- sin datos y con un solo ajuste puesto, y da las mismas filas.
--
-- ## (c) Lo que no cambia
--
-- Ninguna cifra y ninguna columna: los mismos nombres, tipos y orden
-- (`CREATE OR REPLACE VIEW` no deja otra cosa), así que el texto del esquema
-- que lee el chat y la huella de su prompt (`6e4150687978`) no cambian, y
-- las métricas siguen siendo doce. `v_periodo`, `v_anuncio_publicado`,
-- `v_ruta_convocatoria` y `v_cobertura` no se tocan. `CREATE OR REPLACE
-- VIEW` conserva los `GRANT` de cada vista, así que `roles_demo.sql` tampoco
-- cambia. Esta migración no escribe datos, y `0001`-`0036` no se editan.
-- Que ninguna vista vuelva a unir `v_periodo` lo ata el catálogo
-- (`tests/db/test_definiciones_vigentes.py::TestElPeriodoSeLeeUnaVez`).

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
                 AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                 AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)) AS r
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
                 AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                 AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)) AS r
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
         AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
         AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)) AS r
GROUP BY convocante_id, clave;

CREATE OR REPLACE VIEW v_metrica_composicion AS
SELECT 'concesiones'::text AS libro,
       'tipo_entidad'::text AS eje,
       coalesce(e.tipo_entidad, '(nulo)') AS valor,
       count(*)                 AS filas,
       sum(r.ayuda_equivalente) AS euros
  FROM v_concesion_rollup AS r
  JOIN entidad AS e ON e.nif = r.nif_beneficiario
 WHERE r.fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND r.fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'nivel1', coalesce(nivel1, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
 WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'instrumento', coalesce(instrumento::text, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
 WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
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
       WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
         AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)) AS r
GROUP BY inicio, ultimo;

CREATE OR REPLACE VIEW v_metrica_concentracion_organo AS
SELECT 'contratos'::text AS libro,
       nif_organo,
       sum(contratos)::bigint                              AS contratos,
       count(*) FILTER (WHERE NOT sin_clave)               AS adjudicatarios,
       euros_lotes                                         AS euros,
       euros_lotes_sin_clave                               AS euros_sin_clave,
       max(euros) FILTER (WHERE NOT sin_clave)             AS euros_top1,
       round(sum((euros / nullif(con_clave, 0)) ^ 2)
             FILTER (WHERE NOT sin_clave) * 10000, 2)      AS hhi,
       euros_lotes_compartidos                             AS euros_compartidos
FROM (SELECT b.*,
             sum(CASE WHEN sin_clave THEN 0 ELSE euros END)
               OVER (PARTITION BY nif_organo) AS con_clave
        FROM (SELECT nif_organo,
                     adjudicatario_sin_clave AS sin_clave,
                     CASE WHEN adjudicatario_sin_clave THEN NULL
                          ELSE upper(nif_adjudicatario) END AS nif,
                     count(*)                  AS contratos,
                     coalesce(sum(importe_propio), 0) AS euros
                FROM v_adjudicacion
               WHERE nif_organo IS NOT NULL
                 AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                      OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                           WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                             AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
               GROUP BY 1, 2, 3) AS b) AS c
JOIN (SELECT nif_organo,
             sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros_lotes,
             coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                                  AND lote_sin_clave), 0) AS euros_lotes_sin_clave,
             coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                                  AND adjudicatarios_del_lote > 1
                                                  AND NOT lote_sin_clave), 0) AS euros_lotes_compartidos
        FROM v_adjudicacion
       WHERE nif_organo IS NOT NULL
         AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
              OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                   WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                     AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
       GROUP BY nif_organo) AS l USING (nif_organo)
GROUP BY nif_organo, euros_lotes, euros_lotes_sin_clave, euros_lotes_compartidos;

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
              AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
              AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
            GROUP BY nif_beneficiario) AS g ON g.nif = k.nif
WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
   OR g.nif IS NOT NULL;

CREATE OR REPLACE VIEW v_metrica_procedimiento AS
SELECT 'contratos'::text AS libro,
       procedimiento_codigo,
       string_agg(DISTINCT procedimiento_raw, ' | ' ORDER BY procedimiento_raw)
                                                          AS procedimientos_raw,
       count(DISTINCT documento_id)                       AS anuncios,
       count(*) FILTER (WHERE representa_al_lote)         AS lotes,
       sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros,
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote AND lote_sin_clave), 0)
                                                          AS euros_sin_clave
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
 GROUP BY procedimiento_codigo;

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
          JOIN (SELECT DISTINCT id_convocatoria, clase, regla, version
                  FROM v_ruta_convocatoria) AS r
            ON r.id_convocatoria = c.id_convocatoria
         WHERE c.fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
           AND c.fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
         GROUP BY c.id_convocatoria, c.nivel1, r.clase, r.regla, r.version) AS v
 WHERE clase IS NOT NULL
 GROUP BY version, nivel1;

CREATE OR REPLACE VIEW v_metrica_concentracion_organo_top3 AS
SELECT 'contratos'::text AS libro,
       l.nif_organo,
       coalesce(k.adjudicatarios, 0) AS adjudicatarios,
       l.euros,
       k.euros_top3
FROM (SELECT nif_organo,
             sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros
        FROM v_adjudicacion
       WHERE nif_organo IS NOT NULL
         AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
              OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                   WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                     AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
       GROUP BY nif_organo) AS l
LEFT JOIN (SELECT nif_organo,
                  count(*)                              AS adjudicatarios,
                  sum(euros) FILTER (WHERE puesto <= 3) AS euros_top3
             FROM (SELECT nif_organo,
                          euros,
                          row_number() OVER (PARTITION BY nif_organo
                                             ORDER BY euros DESC, nif COLLATE "C") AS puesto
                     FROM (SELECT nif_organo,
                                  upper(nif_adjudicatario)         AS nif,
                                  coalesce(sum(importe_propio), 0) AS euros
                             FROM v_adjudicacion
                            WHERE NOT adjudicatario_sin_clave
                              AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                                   OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                                        WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                                          AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
                            GROUP BY nif_organo, upper(nif_adjudicatario)) AS a) AS b
            GROUP BY nif_organo) AS k
  ON k.nif_organo = l.nif_organo;

CREATE OR REPLACE VIEW v_metrica_dependencia_adjudicatario AS
SELECT 'contratos'::text AS libro,
       nif,
       sum(contratos)::bigint  AS contratos,
       count(*)                AS organos,
       sum(euros)              AS euros,
       max(euros)              AS euros_organo_principal,
       CASE WHEN max(euros) > 0
            THEN (array_agg(nif_organo ORDER BY euros DESC, nif_organo COLLATE "C"))[1]
       END                     AS organo_principal,
       sum(euros_compartidos)  AS euros_compartidos
FROM (SELECT upper(nif_adjudicatario)         AS nif,
             nif_organo,
             count(*)                         AS contratos,
             coalesce(sum(importe_propio), 0) AS euros,
             coalesce(sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1), 0)
                                              AS euros_compartidos
        FROM v_adjudicacion
       WHERE nif_organo IS NOT NULL
         AND NOT adjudicatario_sin_clave
         AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
              OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                   WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                     AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
       GROUP BY upper(nif_adjudicatario), nif_organo) AS r
GROUP BY nif;

CREATE OR REPLACE VIEW v_metrica_pares_organo_adjudicatario AS
SELECT 'contratos'::text AS libro,
       r.nif_organo,
       r.nif,
       r.contratos,
       r.anuncios,
       m.meses_distintos,
       r.euros,
       r.euros_compartidos
FROM (SELECT nif_organo,
             upper(nif_adjudicatario)         AS nif,
             count(*)                         AS contratos,
             count(DISTINCT documento_id)     AS anuncios,
             coalesce(sum(importe_propio), 0) AS euros,
             coalesce(sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1), 0)
                                              AS euros_compartidos
        FROM v_adjudicacion
       WHERE nif_organo IS NOT NULL
         AND NOT adjudicatario_sin_clave
         AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
              OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                   WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                     AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
       GROUP BY nif_organo, upper(nif_adjudicatario)) AS r
LEFT JOIN (SELECT d.nif_organo,
                  d.nif,
                  count(DISTINCT date_trunc('month', f.fecha)) AS meses_distintos
             FROM (SELECT DISTINCT nif_organo,
                                   upper(nif_adjudicatario) AS nif,
                                   documento_id
                     FROM v_adjudicacion) AS d
             JOIN v_anuncio_publicado AS f ON f.documento_id = d.documento_id
            WHERE f.fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
              AND f.fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
            GROUP BY d.nif_organo, d.nif) AS m
  ON m.nif_organo = r.nif_organo AND m.nif = r.nif;
