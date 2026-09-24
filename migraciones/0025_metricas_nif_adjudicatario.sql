-- 0025_metricas_nif_adjudicatario.sql -- dos vistas de `0019` leen el NIF
-- del adjudicatario del BOE tal cual está guardado; el resto de la casa lo
-- lee en mayúsculas. Esta migración las re-crea con `upper(nif_adjudicatario)`
-- y no cambia nada más.
--
-- Diseño: `docs/superpowers/specs/2026-09-24-unidad-p7b-nif-adjudicatario-design.md`
-- (§1 medido, §2 lo que construye, §4 criterios P7b-C1..C5).
--
-- ## (a) El defecto, medido
--
-- El parser del BOE no pasa `nif_adjudicatario` a mayúsculas (DF1-4: la
-- ficha, `db/ficha.py`, cruza contratos por `upper(nif_adjudicatario)`
-- precisamente por eso). `entidad.nif` sí llega en mayúsculas
-- (`dominio/nif.py`), y `buscar_adjudicatarios` (`0024`) agrupa por
-- `upper(nif_adjudicatario)`. De las siete vistas de `0019`, dos leen el
-- NIF del adjudicatario sin `upper()`: `v_metrica_concentracion_organo`
-- (líneas 229-237, `ELSE nif_adjudicatario END AS nif`) y
-- `v_metrica_solapamiento` (líneas 247-259, `SELECT nif_adjudicatario AS
-- nif`, `GROUP BY nif_adjudicatario`, `JOIN entidad AS e ON e.nif = k.nif`).
-- En 5433, lectura sólo (2026-09-24): 0 de los 7 `contrato` vigentes trae
-- un NIF en minúsculas (el 7 es la cifra medida en solo lectura en 5433 el
-- 2026-09-24 por el controlador, registrada en
-- `docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`
-- §1.3), y la fixture del BOE (30 contratos) tampoco trae
-- ninguno. El defecto es latente: hoy ninguna cifra servida está mal, y se
-- vería en cuanto el BOE publicara un NIF en minúsculas -- un adjudicatario
-- se contaría dos veces en la concentración por órgano, y desaparecería en
-- silencio del solapamiento porque el `JOIN` con `entidad` es interno.
--
-- ## (b) Por qué la vista y no el parser
--
-- Pasar a mayúsculas en el parseo cambiaría el `fila_hash` de las filas ya
-- guardadas y escribiría una versión nueva en la próxima proyección: un
-- cambio de datos con su propio coste de reprocesado, por una regla que ya
-- aplica todo el que lee `nif_adjudicatario`. Se corrige donde se lee.
--
-- ## (c) Por qué basta `CREATE OR REPLACE VIEW`
--
-- Las columnas y sus tipos no cambian: sólo se envuelve el NIF del
-- adjudicatario en `upper()` donde nombra al adjudicatario. `CREATE OR
-- REPLACE VIEW` es válido y no toca ningún otro objeto. El cuerpo de cada
-- vista es el de `0019` carácter por carácter salvo ese cambio -- ni una
-- columna, ni un filtro, ni un espacio se ha movido
-- (`tests/db/test_metricas_nif_adjudicatario_texto.py` lo ata).

CREATE OR REPLACE VIEW v_metrica_concentracion_organo AS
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
                          ELSE upper(nif_adjudicatario) END AS nif,
                     count(*)                  AS contratos,
                     sum(importe_adjudicacion) AS euros
                FROM v_adjudicacion
               WHERE nif_organo IS NOT NULL
               GROUP BY 1, 2, 3) AS b) AS c
GROUP BY nif_organo;

CREATE OR REPLACE VIEW v_metrica_solapamiento AS
SELECT 'contratos'::text AS libro,
       k.nif,
       k.contratos,
       k.euros_contratos,
       coalesce(g.concesiones, 0)  AS concesiones,
       coalesce(g.euros, 0)        AS euros_concesiones
FROM (SELECT upper(nif_adjudicatario)         AS nif,
             count(*)                  AS contratos,
             sum(importe_adjudicacion) AS euros_contratos
        FROM v_adjudicacion
       WHERE NOT adjudicatario_sin_clave
       GROUP BY upper(nif_adjudicatario)) AS k
JOIN entidad AS e ON e.nif = k.nif
LEFT JOIN (SELECT nif_beneficiario       AS nif,
                  count(*)               AS concesiones,
                  sum(ayuda_equivalente) AS euros
             FROM v_concesion_rollup
            WHERE nif_beneficiario IS NOT NULL
            GROUP BY nif_beneficiario) AS g ON g.nif = k.nif;
