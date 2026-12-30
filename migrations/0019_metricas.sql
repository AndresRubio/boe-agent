-- 0019_metricas.sql -- las siete vistas de métrica (unidad P7): cada una
-- nombra su libro en la primera columna, y ninguna define una cifra de
-- cobertura propia.
--
-- Diseño: docs/superpowers/specs/2026-09-23-unidad-p7-metricas-design.md;
-- spec `postproceso/04-metricas.md`; `IMPLEMENTATION-ORDER.md` §P7.
--
-- S8 trazó la raya: "S8 no publica ninguna métrica. Publica las dos
-- poblaciones sobre las que una métrica se calcularía, y las compañeras que
-- toda métrica tendrá que arrastrar. P7 publica las métricas y obliga a
-- arrastrarlas." Este fichero es la primera mitad de esa frase; la segunda
-- es estructural y vive fuera de él.
--
-- ## (a) El contrato: prefijo `v_metrica_` y `libro` en primera columna
--
-- Toda vista de este fichero se llama `v_metrica_*` y su primera columna es
-- `libro` (`'concesiones'` o `'contratos'`), el mismo valor que
-- `v_cobertura.libro`. Eso es lo que la vigilancia lee:
-- `tests/db/test_metricas_esquema.py` enumera `information_schema.views`
-- por el prefijo y exige `libro` primero y con compañeras en `v_cobertura`;
-- el informe (`comandos/metricas.py`) imprime tras cada métrica las filas
-- de `v_cobertura` de su libro. Decisión DP7-1: irreversible una vez
-- aplicada.
--
-- ## (b) Pares, no porcentajes
--
-- Una cuota se sirve como par (`euros_top1`, `euros`), nunca como cociente,
-- por la misma razón que `0014` (f) da para `v_cobertura`: el cociente sobre
-- un denominador cero no es un 0 %, y quien divide tiene que mirar el
-- denominador. `hhi` es la única cifra derivada, porque no tiene forma de
-- par: Σ (euros_i / euros)² × 10.000, `numeric` redondeado a 2 decimales,
-- NULO cuando `euros` es 0. Se calcula sobre EUROS, nunca sobre número de
-- concesiones (DP7-2).
--
-- ## (c) El dinero: `ayuda_equivalente` e `importe_adjudicacion`
--
-- Las concesiones se leen de `v_concesion_rollup`, que no lleva la columna
-- de valor facial (`0014` (b)); para PRÉSTAMO y GARANTÍA las dos difieren
-- entre 5 y 9 veces en enero de 2025 (instrumento 2: 20.494.260 € de ayuda
-- frente a 107.262.248 € faciales; instrumento 4: 18.497.709 € frente a
-- 174.437.708 €). Los contratos se leen de `v_adjudicacion`, cuya única
-- columna de dinero es `importe_adjudicacion`. Los dos libros NUNCA se
-- suman: `v_metrica_solapamiento` sirve las dos cifras en dos columnas.
--
-- ## (d) La clave del beneficiario
--
-- La de `entidad` (`0008`): `'nif:' || nif` si hay NIF, si no
-- `'idp:' || id_persona`. Así el cubo sin NIF es un beneficiario por
-- `idPersona`, nunca un bulto único que ganaría cualquier concentración
-- (DP7-3). La expresión se escribe igual en las tres vistas que la usan.
--
-- ## (e) Qué filas entran, y dónde está la compañera de las que no
--
-- Ninguna vista de este fichero define una cuota de lo que falta
-- (diseño §2.1 punto 3; `tests/db/test_metricas_texto.py`): esas cifras
-- tienen UNA definición, en `v_cobertura`, y se imprimen al lado.
--
--   * Las tres vistas por convocante leen sólo concesiones con
--     `convocante_id`: la que no lo tiene está en la fila
--     'sin convocante en la dimension' de `v_cobertura`.
--   * El eje `tipo_entidad` de `v_metrica_composicion` es un JOIN interior
--     a `entidad` por NIF: lo que no une es la fila
--     'beneficiario sin fila en entidad' (`0016`), y un `LEFT JOIN` con
--     `coalesce(..., 'sin_clasificar')` redefiniría esa compañera dentro
--     de 'sin_clasificar', que es otra cosa.
--   * El eje `dominio_politica` excluye el NULO de `v_adjudicacion` (comprador
--     sin fila en `organo`): esa compañera ya existe en `v_cobertura`
--     ('comprador sin fila en organo'). El `0` (sin mapear) sí es un valor.
--     Un contrato SIN `nif_organo` también sale NULO y queda fuera; su
--     compañera es 'contrato sin comprador', que `0020` añade a
--     `v_cobertura` (este fichero no define cifras de cobertura: (b)).
--   * `v_metrica_concentracion_organo` sólo agrupa contratos con
--     `nif_organo` (misma nota, misma compañera), y saca del recuento de adjudicatarios y
--     del HHI las filas con `adjudicatario_sin_clave`: su dinero se sirve
--     aparte en `euros_sin_clave`, y el HHI se calcula sobre el dinero CON
--     clave. Una máscara no es un adjudicatario; contarla como uno, o
--     fundir todas en uno, inventaría una concentración.
--   * `v_metrica_solapamiento` une los NIF de contratos vigentes con clave
--     a `entidad.nif`. Se sirve bajo el libro `'contratos'`: la fila nace
--     de un contrato, así que sus compañeras son las de contratos; las de
--     concesiones están a un bloque de distancia en el mismo informe.
--
-- ## (f) Lo que falta a propósito
--
-- `finalidad` (no es columna de `concesion`, S8 §4.2); mezcla de
-- procedimientos, lotes desiertos y las bajas de la decisión 16 (no
-- computables desde `contrato`); la ruta de concesión (espera a P4/P5).
-- Ausentes y nombradas, nunca cero.
--
-- ## (g) Enero de 2025, base de desarrollo, medido el 2026-09-23
--
-- 41.170 concesiones vigentes, 421 convocantes con dinero (0 filas del
-- rollup sin convocante), 27.374 entidades. 126 de 421 convocantes tienen
-- UN solo beneficiario (top-1 = 100 %, HHI = 10.000); 277 de 421 superan
-- HHI 2.500; mediana 3.926. 26.501 de 27.374 beneficiarios reciben de un
-- solo convocante en el mes. 28.263 pares (convocante, beneficiario), 3.968
-- con más de una concesión, 0 en más de un mes -- por construcción, hay un
-- solo mes cargado. Día 31: 992 concesiones. Contratos: 7 vigentes, 7
-- órganos, 2.491.588,51 €; 0 de 7 NIF adjudicatarios con fila en `entidad`.
-- Un mes no es un hallazgo de concentración: las vistas existen para los
-- años del backfill.

CREATE VIEW v_metrica_concentracion_convocante AS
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
               WHERE convocante_id IS NOT NULL) AS r
       GROUP BY convocante_id, clave) AS b
GROUP BY convocante_id;

CREATE VIEW v_metrica_dependencia_beneficiario AS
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
               WHERE convocante_id IS NOT NULL) AS r
       GROUP BY clave, convocante_id) AS p
GROUP BY clave;

CREATE VIEW v_metrica_pares_repetidos AS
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
       WHERE convocante_id IS NOT NULL) AS r
GROUP BY convocante_id, clave;

CREATE VIEW v_metrica_composicion AS
SELECT 'concesiones'::text AS libro,
       'tipo_entidad'::text AS eje,
       coalesce(e.tipo_entidad, '(nulo)') AS valor,
       count(*)                 AS filas,
       sum(r.ayuda_equivalente) AS euros
  FROM v_concesion_rollup AS r
  JOIN entidad AS e ON e.nif = r.nif_beneficiario
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'nivel1', coalesce(nivel1, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'instrumento', coalesce(instrumento::text, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
 GROUP BY 3
UNION ALL
SELECT 'contratos', 'dominio_politica', dominio_politica::text,
       count(*), sum(importe_adjudicacion)
  FROM v_adjudicacion
 WHERE dominio_politica IS NOT NULL
 GROUP BY 3;

CREATE VIEW v_metrica_fin_de_mes AS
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
        FROM v_concesion_rollup) AS r
GROUP BY inicio, ultimo;

CREATE VIEW v_metrica_concentracion_organo AS
SELECT 'contratos'::text AS libro,
       nif_organo,
       sum(contratos)::bigint                              AS contratos,
       count(*) FILTER (WHERE NOT sin_clave)               AS adjudicatarios,
       sum(euros)                                          AS euros,
       coalesce(sum(euros) FILTER (WHERE sin_clave), 0)    AS euros_sin_clave,
       max(euros) FILTER (WHERE NOT sin_clave)             AS euros_top1,
       round(sum((euros / nullif(con_clave, 0)) ^ 2)
             FILTER (WHERE NOT sin_clave) * 10000, 2)      AS hhi
FROM (SELECT b.*,
             sum(CASE WHEN sin_clave THEN 0 ELSE euros END)
               OVER (PARTITION BY nif_organo) AS con_clave
        FROM (SELECT nif_organo,
                     adjudicatario_sin_clave AS sin_clave,
                     CASE WHEN adjudicatario_sin_clave THEN NULL
                          ELSE nif_adjudicatario END AS nif,
                     count(*)                  AS contratos,
                     sum(importe_adjudicacion) AS euros
                FROM v_adjudicacion
               WHERE nif_organo IS NOT NULL
               GROUP BY 1, 2, 3) AS b) AS c
GROUP BY nif_organo;

CREATE VIEW v_metrica_solapamiento AS
SELECT 'contratos'::text AS libro,
       k.nif,
       k.contratos,
       k.euros_contratos,
       coalesce(g.concesiones, 0)  AS concesiones,
       coalesce(g.euros, 0)        AS euros_concesiones
FROM (SELECT nif_adjudicatario         AS nif,
             count(*)                  AS contratos,
             sum(importe_adjudicacion) AS euros_contratos
        FROM v_adjudicacion
       WHERE NOT adjudicatario_sin_clave
       GROUP BY nif_adjudicatario) AS k
JOIN entidad AS e ON e.nif = k.nif
LEFT JOIN (SELECT nif_beneficiario       AS nif,
                  count(*)               AS concesiones,
                  sum(ayuda_equivalente) AS euros
             FROM v_concesion_rollup
            WHERE nif_beneficiario IS NOT NULL
            GROUP BY nif_beneficiario) AS g ON g.nif = k.nif;
