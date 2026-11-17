-- 0046_metricas_por_receptor.sql -- las métricas de concesiones clavan al
-- receptor como `entidad`, y el solapamiento exige una concesión vigente (ALM-3 y
-- ALM-2 de la revisión local del 2026-11-13,
-- `docs/superpowers/specs/2026-11-13-revision-local.md`).
--
-- ## (a) ALM-2: un NIF sin ninguna concesión vigente salía en el solapamiento
--
-- `v_metrica_solapamiento` (`0041`) decidía "en los dos libros" con un `JOIN`
-- a `entidad`, y el lado de las concesiones era un `LEFT JOIN` a las vigentes.
-- `entidad` conserva la fila de un NIF cuyas concesiones desaparecen, con sus
-- recuentos a cero (`db/entidades.py`). Sin periodo, el `WHERE` de `0041` era
-- cierto para toda fila, así que un NIF con contratos y con todas sus
-- concesiones retiradas o corregidas salía con 0 concesiones y 0 euros; con
-- periodo, el mismo NIF desaparecía. El diseño de P7 y
-- `postproceso/04-metricas.md` definen la vista como una fila por NIF presente
-- en los dos libros.
--
-- Aquí el lado de las concesiones es un `JOIN` a las vigentes, con periodo o
-- sin él, y la unión a `entidad` desaparece: una fila sale si el NIF tiene al
-- menos un contrato vigente y una concesión vigente. Sin periodo, un NIF con
-- concesión y contrato pero sin fila en `entidad` (la dimensión aún sin
-- recomputar) sale ahora; antes no. En 5433, el 2026-11-17, la vista de `0041`
-- sin periodo daba 2.280 filas y ninguna con 0 concesiones (lectura de sólo
-- lectura), así que hoy ninguna fila cambia.
--
-- ## (b) ALM-3: una organización partida en dos claves
--
-- `entidad` (`db/entidades.py::_resolver`, regla de F1) y la ficha
-- (`db/ficha.py`, `_PROPIAS`) dan a una concesión la clave de su NIF; sin NIF,
-- la del menor NIF (por punto de código) visto con su `idPersona` en una
-- concesión vigente; si no hay, la del NIF que `entidad` guarda para ese
-- `idPersona`; y si tampoco, `idp:` y su `idPersona`. Las métricas de `0041`
-- clavaban cada fila por sí sola (`'nif:' || nif_beneficiario`, si no
-- `'idp:' || id_persona`), así que una organización con concesiones con NIF y
-- sin él bajo el mismo `idPersona` salía como dos receptores: la concentración,
-- el top-1 y el top-3, el HHI, la dependencia y los pares la contaban dos veces
-- con su dinero repartido, y su ficha daba más que su fila de métricas.
-- `postproceso/04-metricas.md` y DP7-3 dicen que el receptor se clava como
-- `entidad`.
--
-- La regla de F1 vive ahora una vez en SQL, en `v_concesion_clave`: cada
-- concesión vigente de `v_concesion_rollup` con `nif_entidad` (el NIF bajo el que
-- la archiva `entidad`, NULL si no tiene) y `clave`. La concentración, la
-- dependencia y los pares leen su `clave`, y el lado de concesiones del
-- solapamiento su `nif_entidad`. `tests/db/test_metricas.py` ata la vista a la
-- regla de Python (`TestLaClaveEsLaDeLaDimension`: cada clave de `entidad` tiene
-- en la vista tantas concesiones como suman sus `veces`, con una fila por rama
-- de la regla) y `tests/db/test_ficha.py` la ata a la ficha, que sigue con su
-- propia copia (`PROGRESS.md` §108 dice por qué).
--
-- ## (c) El coste: una tabla de búsqueda por lectura
--
-- Una subconsulta sin correlación, que PostgreSQL resuelve una vez por lectura
-- (un `InitPlan`, como los del periodo) y pasa a los trabajadores, arma un
-- `jsonb` de `idPersona` a NIF sólo para los `idPersona` de las vigentes sin
-- NIF. Lo leen dos índices nuevos: las vigentes sin NIF por `idPersona` y las
-- vigentes con NIF por `idPersona`. Una fila con NIF no mira el `jsonb`. Una
-- pasada anterior descartó dos formas: agregar todas las vigentes con NIF por
-- `idPersona` y unirlas por `hash`, mucho más lenta, y una subconsulta
-- correlacionada por fila, que quitaba el plan paralelo de `0041`.
--
-- Medido el 2026-11-17 en un clon de 5433 (1.484.062 concesiones vigentes,
-- `postgres:16` con sus ajustes por defecto, `jit = off` como en
-- `db/conexion.py`, la máquina cargada por otras sesiones). Los índices ocupan
-- 136 kB y 17 MB. El `jsonb` tarda 42 ms y lleva 1.998 claves, todas con el NIF
-- nulo. Las cuatro métricas dan las mismas filas que antes (`EXCEPT ALL` vacío
-- en los dos sentidos). `v_metrica_dependencia_beneficiario` tarda lo mismo
-- (1,8 s frente a 1,8-2,4 s con la de `0041`). `v_metrica_solapamiento` pasa
-- de 1,0-1,9 s a 2,7-3,7 s: el planificador no sabe cuántos grupos da la clave
-- derivada y ordena las 1,47 millones de filas en vez de agruparlas por
-- `hash`. El coste estimado de la raíz sube porque el planificador cuenta 17
-- filas con NIF por `idPersona` en el `InitPlan`: de 227 mil a 1,09 millones en
-- la dependencia y de 212 mil a 2,07 millones en el solapamiento, lejos del
-- máximo de 10 millones de la puerta del chat (`pregunta/coste.py`).
--
-- En 5433, el 2026-11-17, ninguna de las 11.916 concesiones vigentes sin NIF
-- (1.998 `idPersona`) comparte `idPersona` con una vigente con NIF ni con una
-- entidad con NIF (lectura de sólo lectura), así que hoy ninguna cifra cambia.
--
-- ## (d) Lo que no cambia
--
-- El eje `tipo_entidad` de `v_metrica_composicion` sigue uniéndose a `entidad`
-- por el NIF de la fila. Su población es "las concesiones cuyo NIF tiene fila en
-- `entidad`" (`04-metricas.md`, nota de P7), y sus compañeras en `v_cobertura`
-- (`beneficiario sin fila en entidad`, `dinero de beneficiario sin tipo`) la
-- cuentan igual; moverlo es moverlas a ellas, y `v_cobertura` la lee el chat con
-- cada respuesta. Queda en `pendientes.md` como ALM-3b. Los nombres, los tipos y el orden de
-- las columnas de las cuatro métricas (`CREATE OR REPLACE VIEW`, que conserva
-- los `GRANT` de `roles_demo.sql`), así que el texto del esquema que lee el
-- chat y la huella de su prompt no cambian, y el periodo de cada una es el de
-- `0041`. El lado de los contratos del solapamiento es el de `0041`, byte a
-- byte. Ningún rol de la demo lee `v_concesion_clave`: las métricas que la leen
-- corren con los derechos de su dueño. Esta migración no escribe datos, y
-- `0001`-`0045` no se editan.

CREATE INDEX concesion_id_persona_sin_nif_actual_idx
  ON concesion (id_persona) WHERE valid_to IS NULL AND nif_beneficiario IS NULL;

CREATE INDEX concesion_id_persona_con_nif_actual_idx
  ON concesion (id_persona) WHERE valid_to IS NULL AND nif_beneficiario IS NOT NULL;

CREATE VIEW v_concesion_clave AS
SELECT c.*,
       coalesce('nif:' || c.nif_entidad, 'idp:' || c.id_persona::text) AS clave
  FROM (SELECT r.*,
               coalesce(r.nif_beneficiario,
                        (SELECT jsonb_object_agg(m.id_persona::text, m.nif)   -- una vez por lectura: ver (c)
                           FROM (SELECT d.id_persona,
                                        coalesce((SELECT min(o.nif_beneficiario COLLATE "C")
                                                    FROM concesion o
                                                   WHERE o.id_persona = d.id_persona
                                                     AND o.valid_to IS NULL
                                                     AND o.nif_beneficiario IS NOT NULL),
                                                 (SELECT e.nif
                                                    FROM entidad e
                                                   WHERE e.id_persona = d.id_persona
                                                     AND e.nif IS NOT NULL)) AS nif
                                   FROM (SELECT DISTINCT id_persona
                                           FROM concesion
                                          WHERE valid_to IS NULL AND nif_beneficiario IS NULL) AS d) AS m)
                        ->> r.id_persona::text) AS nif_entidad
          FROM v_concesion_rollup r) AS c;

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
                     clave,
                     ayuda_equivalente
                FROM v_concesion_clave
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
                     clave,
                     ayuda_equivalente
                FROM v_concesion_clave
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
             clave,
             fecha_concesion,
             ayuda_equivalente
        FROM v_concesion_clave
       WHERE convocante_id IS NOT NULL
         AND ((SELECT desde FROM v_periodo) IS NULL
              OR fecha_concesion >= (SELECT desde FROM v_periodo))
         AND ((SELECT hasta FROM v_periodo) IS NULL
              OR fecha_concesion < (SELECT hasta FROM v_periodo))) AS r
GROUP BY convocante_id, clave;

CREATE OR REPLACE VIEW v_metrica_solapamiento AS
SELECT 'contratos'::text AS libro,
       k.nif,
       k.contratos,
       k.euros_contratos,
       g.concesiones,
       g.euros                    AS euros_concesiones,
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
JOIN (SELECT nif_entidad            AS nif,
             count(*)               AS concesiones,
             sum(ayuda_equivalente) AS euros
        FROM v_concesion_clave
       WHERE nif_entidad IS NOT NULL
         AND ((SELECT desde FROM v_periodo) IS NULL
              OR fecha_concesion >= (SELECT desde FROM v_periodo))
         AND ((SELECT hasta FROM v_periodo) IS NULL
              OR fecha_concesion < (SELECT hasta FROM v_periodo))
       GROUP BY nif_entidad) AS g ON g.nif = k.nif;
