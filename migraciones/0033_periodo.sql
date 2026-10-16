-- 0033_periodo.sql -- las nueve métricas se pueden pedir para un periodo de
-- meses enteros, y sin periodo dan exactamente lo de antes (unidad A8).
--
-- Diseño: `docs/superpowers/specs/2026-10-16-unidad-a8-periodo-design.md`
-- (§1.1 las dos fechas, DA8-1 meses enteros, DA8-2 dos ajustes locales y una
-- vista que los lee, DA8-3 qué es "en el periodo" en cada vista, §3 lo que
-- fijan los tests). `pendientes.md` A8: sin periodo, en cuanto se carguen más
-- meses cada cifra los mezcla.
--
-- ## (a) Cómo llega el periodo: dos ajustes, una vista
--
-- Una vista no lleva parámetros, y nueve funciones serían nueve cuerpos
-- copiados y firmas nuevas en los envoltorios del chat (`roles_demo.sql`).
-- Quien lee pone, dentro de su única transacción de lectura,
--
--   SET LOCAL boe.periodo_desde = 'AAAA-MM-01';   -- primer día del primer mes
--   SET LOCAL boe.periodo_hasta = 'AAAA-MM-01';   -- primer día del mes SIGUIENTE al último
--
-- (semiabierto: `fecha >= desde AND fecha < hasta`), y `v_periodo` los lee:
-- una fila, `desde` y `hasta`, NULOS cuando no se pusieron. Un ajuste propio
-- (con punto) no pide privilegio para ponerse, así que las páginas pueden;
-- `current_setting(text, boolean)` es de `pg_catalog` y `roles_demo.sql` no
-- se lo quita a nadie. El chat no puede: su guarda sólo deja pasar un
-- `SELECT` y `set_config` está revocado, así que el chat lee siempre todo lo
-- cargado. El `nullif(..., '')` no sobra: cuando acaba una transacción que
-- hizo `SET LOCAL`, la sesión ya no devuelve NULO sino `''`, y sin él el
-- `::date` de la transacción siguiente fallaría.
--
-- ## (b) La fecha de cada libro
--
-- Concesiones: `fecha_concesion` (el día de la concesión; `NOT NULL`, en
-- `v_concesion_rollup`). Contratos: el día que el BOE publicó el anuncio, que
-- no está en `contrato` ni en `v_adjudicacion`: es la `ventana` de su fila de
-- `l0_documentos` con `endpoint = 'anuncio'`, una por descarga, y de ahí el
-- `DISTINCT` de `v_anuncio_publicado`, que la nombra una vez. Los dos libros
-- se fechan por sucesos distintos (concesión frente a publicación, B10), y
-- quien imprime un periodo lo dice con palabras. Medido en 5433 el
-- 2026-10-16 (diseño §1.1): 0 anuncios vigentes con más de una `ventana` y 0
-- contratos vigentes sin su anuncio en L0. Si un anuncio tuviera dos días,
-- entraría en cada periodo que tocase uno de ellos.
--
-- ## (c) El predicado, y por qué tiene esa forma
--
-- Concesiones, sobre la fila antes de agregarla:
--
--   (p.desde IS NULL OR fecha_concesion >= p.desde)
--   AND (p.hasta IS NULL OR fecha_concesion < p.hasta)
--
-- con `v_periodo AS p` en un `CROSS JOIN`, que siempre tiene una fila: sin
-- ajuste el predicado es verdadero y la fila no se pierde.
--
-- Contratos:
--
--   (p.desde IS NULL AND p.hasta IS NULL)
--   OR documento_id IN (SELECT f.documento_id
--                         FROM v_anuncio_publicado AS f CROSS JOIN v_periodo AS q
--                        WHERE (q.desde IS NULL OR f.fecha >= q.desde)
--                          AND (q.hasta IS NULL OR f.fecha < q.hasta))
--
-- El primer brazo hace que sin periodo el contrato entre sin mirar L0: un
-- contrato cuyo anuncio faltase en `l0_documentos` no desaparece de ninguna
-- cifra porque nadie pidió un periodo (diseño DA8-2). Un `JOIN` a
-- `v_anuncio_publicado` lo perdería, y uno `LEFT` lo duplicaría si un anuncio
-- tuviera dos días. La subconsulta lee su propio `v_periodo` (`q`) y no la
-- `p` de fuera para no estar correlada: así PostgreSQL la resuelve una vez
-- (un hash) y no una vez por contrato.
--
-- El filtro de contratos va FUERA de `v_adjudicacion`: sus ventanas por lote
-- (`adjudicatarios_del_lote`, `importe_lote`, `representa_al_lote`,
-- `lote_sin_clave`, `importe_propio`, `0029` (f)) se calculan sobre todos los
-- contratos vigentes, y la fecha es del anuncio, así que un lote entra o sale
-- entero: nunca se parte un lote compartido.
--
-- ## (d) Qué es "en el periodo" en cada vista (DA8-3)
--
-- Cada filtro va sobre las filas que se agregan, nunca sobre el resultado: un
-- HHI, un top-1 o `meses_distintos` se calculan DENTRO del periodo, y las
-- cifras aditivas (`fin_de_mes`, los euros de `composicion` y de
-- `procedimiento`) de dos meses suman las de los dos juntos.
--
--   * `concentracion_convocante`, `dependencia_beneficiario`,
--     `pares_repetidos`, `fin_de_mes`, las tres ramas de concesiones de
--     `composicion`: las concesiones concedidas en el periodo.
--   * `concentracion_organo` (sus dos lecturas de `v_adjudicacion`, la
--     agregada por adjudicatario y la subconsulta `l` por lote),
--     `procedimiento` y la rama de contratos de `composicion`: los contratos
--     cuyo anuncio se publicó en el periodo.
--   * `solapamiento`: cada lado por su fecha, y con periodo un NIF sólo está
--     si tiene los dos lados dentro. El `LEFT JOIN` a las concesiones se
--     queda (sin periodo la vista da lo de siempre, también el NIF de
--     `entidad` sin concesión vigente, con 0), y con periodo se exige la fila
--     del lado de concesiones: `entidad` no tiene fecha, así que unirse a
--     ella no dice que el NIF recibiera nada en el periodo.
--   * `ruta`: las concesiones concedidas en el periodo, agrupadas por
--     convocatoria DESPUÉS de filtrarlas. `v_ruta_convocatoria` no se toca:
--     la leen también `v_cobertura` (las compañeras `convocatoria sin ruta
--     clasificada` y `dinero de convocatoria sin ruta`, que DA8-4 deja de
--     todo lo cargado) y el chat; y copiar su cuerpo aquí sería una segunda
--     copia del literal de la versión servida, que `0027` (c) quiere en un
--     solo sitio y `tests/db/test_ruta_convocatoria_texto.py` ata. Así que
--     `v_metrica_ruta` toma de `v_ruta_convocatoria` sólo lo que es de la
--     convocatoria (`clase`, `regla`, `version`: uno por convocatoria, porque
--     `v_ruta_convocatoria` se une a `ruta_convocatoria` sólo con
--     `version = 'regex-v1'` y la clave de esa tabla es
--     `(id_convocatoria, version)`; pero `v_ruta_convocatoria` tiene una fila
--     por convocatoria y `nivel1`, así que una convocatoria con concesiones de
--     dos `nivel1` repite el trío, y el `DISTINCT` lo deja en uno) y suma
--     los euros de sus concesiones del periodo. Sin periodo, la misma suma
--     por `(id_convocatoria, nivel1)` que `v_ruta_convocatoria`: las mismas
--     filas.
--
-- La medida del error de la ruta (`metricas.py`) es de los meses etiquetados
-- y no se mueve con el periodo.
--
-- ## (e) Lo que no cambia
--
-- Cada métrica es el cuerpo de su última definición (`0019`, `0027`, `0029`)
-- más el predicado, y nada más (la ruta, lo de (d)). Mismas columnas, mismos
-- nombres, tipos y orden (`CREATE OR REPLACE VIEW` no deja otra cosa), así
-- que el texto del esquema del chat y su huella no cambian, y las métricas
-- siguen siendo nueve. `v_periodo` y `v_anuncio_publicado` no llevan el
-- prefijo `v_metrica_`: no son métricas, no llevan `libro`. Una vista dentro
-- de otra se lee con los permisos de su dueño, así que ningún rol necesita
-- un `GRANT` sobre ellas. `v_cobertura` no lleva periodo (A8b), y esta
-- migración no escribe datos.

CREATE VIEW v_periodo AS
SELECT nullif(current_setting('boe.periodo_desde', true), '')::date AS desde,
       nullif(current_setting('boe.periodo_hasta', true), '')::date AS hasta;

CREATE VIEW v_anuncio_publicado AS
SELECT DISTINCT documento_id,
       ventana::date AS fecha
  FROM l0_documentos
 WHERE endpoint = 'anuncio';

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
                CROSS JOIN v_periodo AS p
               WHERE convocante_id IS NOT NULL
                 AND (p.desde IS NULL OR fecha_concesion >= p.desde)
                 AND (p.hasta IS NULL OR fecha_concesion < p.hasta)) AS r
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
                CROSS JOIN v_periodo AS p
               WHERE convocante_id IS NOT NULL
                 AND (p.desde IS NULL OR fecha_concesion >= p.desde)
                 AND (p.hasta IS NULL OR fecha_concesion < p.hasta)) AS r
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
        CROSS JOIN v_periodo AS p
       WHERE convocante_id IS NOT NULL
         AND (p.desde IS NULL OR fecha_concesion >= p.desde)
         AND (p.hasta IS NULL OR fecha_concesion < p.hasta)) AS r
GROUP BY convocante_id, clave;

CREATE OR REPLACE VIEW v_metrica_composicion AS
SELECT 'concesiones'::text AS libro,
       'tipo_entidad'::text AS eje,
       coalesce(e.tipo_entidad, '(nulo)') AS valor,
       count(*)                 AS filas,
       sum(r.ayuda_equivalente) AS euros
  FROM v_concesion_rollup AS r
  JOIN entidad AS e ON e.nif = r.nif_beneficiario
  CROSS JOIN v_periodo AS p
 WHERE (p.desde IS NULL OR r.fecha_concesion >= p.desde)
   AND (p.hasta IS NULL OR r.fecha_concesion < p.hasta)
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'nivel1', coalesce(nivel1, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
  CROSS JOIN v_periodo AS p
 WHERE (p.desde IS NULL OR fecha_concesion >= p.desde)
   AND (p.hasta IS NULL OR fecha_concesion < p.hasta)
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'instrumento', coalesce(instrumento::text, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
  CROSS JOIN v_periodo AS p
 WHERE (p.desde IS NULL OR fecha_concesion >= p.desde)
   AND (p.hasta IS NULL OR fecha_concesion < p.hasta)
 GROUP BY 3
UNION ALL
SELECT 'contratos', 'dominio_politica', dominio_politica::text,
       count(*), sum(importe_lote) FILTER (WHERE representa_al_lote)
  FROM v_adjudicacion
  CROSS JOIN v_periodo AS p
 WHERE dominio_politica IS NOT NULL
   AND ((p.desde IS NULL AND p.hasta IS NULL)
        OR documento_id IN (SELECT f.documento_id
                              FROM v_anuncio_publicado AS f
                              CROSS JOIN v_periodo AS q
                             WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                               AND (q.hasta IS NULL OR f.fecha < q.hasta)))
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
        CROSS JOIN v_periodo AS p
       WHERE (p.desde IS NULL OR fecha_concesion >= p.desde)
         AND (p.hasta IS NULL OR fecha_concesion < p.hasta)) AS r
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
                CROSS JOIN v_periodo AS p
               WHERE nif_organo IS NOT NULL
                 AND ((p.desde IS NULL AND p.hasta IS NULL)
                      OR documento_id IN (SELECT f.documento_id
                                            FROM v_anuncio_publicado AS f
                                            CROSS JOIN v_periodo AS q
                                           WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                                             AND (q.hasta IS NULL OR f.fecha < q.hasta)))
               GROUP BY 1, 2, 3) AS b) AS c
JOIN (SELECT nif_organo,
             sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros_lotes,
             coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                                  AND lote_sin_clave), 0) AS euros_lotes_sin_clave,
             coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                                  AND adjudicatarios_del_lote > 1
                                                  AND NOT lote_sin_clave), 0) AS euros_lotes_compartidos
        FROM v_adjudicacion
        CROSS JOIN v_periodo AS p
       WHERE nif_organo IS NOT NULL
         AND ((p.desde IS NULL AND p.hasta IS NULL)
              OR documento_id IN (SELECT f.documento_id
                                    FROM v_anuncio_publicado AS f
                                    CROSS JOIN v_periodo AS q
                                   WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                                     AND (q.hasta IS NULL OR f.fecha < q.hasta)))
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
        CROSS JOIN v_periodo AS p
       WHERE NOT adjudicatario_sin_clave
         AND ((p.desde IS NULL AND p.hasta IS NULL)
              OR documento_id IN (SELECT f.documento_id
                                    FROM v_anuncio_publicado AS f
                                    CROSS JOIN v_periodo AS q
                                   WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                                     AND (q.hasta IS NULL OR f.fecha < q.hasta)))
       GROUP BY upper(nif_adjudicatario)) AS k
JOIN entidad AS e ON e.nif = k.nif
LEFT JOIN (SELECT nif_beneficiario       AS nif,
                  count(*)               AS concesiones,
                  sum(ayuda_equivalente) AS euros
             FROM v_concesion_rollup
             CROSS JOIN v_periodo AS p
            WHERE nif_beneficiario IS NOT NULL
              AND (p.desde IS NULL OR fecha_concesion >= p.desde)
              AND (p.hasta IS NULL OR fecha_concesion < p.hasta)
            GROUP BY nif_beneficiario) AS g ON g.nif = k.nif
CROSS JOIN v_periodo AS p
WHERE (p.desde IS NULL AND p.hasta IS NULL)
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
  CROSS JOIN v_periodo AS p
 WHERE (p.desde IS NULL AND p.hasta IS NULL)
    OR documento_id IN (SELECT f.documento_id
                          FROM v_anuncio_publicado AS f
                          CROSS JOIN v_periodo AS q
                         WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                           AND (q.hasta IS NULL OR f.fecha < q.hasta))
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
          CROSS JOIN v_periodo AS p
         WHERE (p.desde IS NULL OR c.fecha_concesion >= p.desde)
           AND (p.hasta IS NULL OR c.fecha_concesion < p.hasta)
         GROUP BY c.id_convocatoria, c.nivel1, r.clase, r.regla, r.version) AS v
 WHERE clase IS NOT NULL
 GROUP BY version, nivel1;
