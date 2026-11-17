-- 0046_metricas_por_receptor.sql -- el solapamiento exige una concesión vigente
-- (ALM-2 de la revisión local del 2026-11-13,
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
-- ## (b) Lo que no cambia
--
-- Los nombres, los tipos y el orden de las columnas (`CREATE OR REPLACE VIEW`,
-- que conserva los `GRANT` de `roles_demo.sql`), así que el texto del esquema
-- que lee el chat y la huella de su prompt no cambian. El lado de los
-- contratos es el de `0041`, byte a byte. Esta migración no escribe datos, y
-- `0001`-`0045` no se editan.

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
JOIN (SELECT nif_beneficiario       AS nif,
             count(*)               AS concesiones,
             sum(ayuda_equivalente) AS euros
        FROM v_concesion_rollup
       WHERE nif_beneficiario IS NOT NULL
         AND ((SELECT desde FROM v_periodo) IS NULL
              OR fecha_concesion >= (SELECT desde FROM v_periodo))
         AND ((SELECT hasta FROM v_periodo) IS NULL
              OR fecha_concesion < (SELECT hasta FROM v_periodo))
       GROUP BY nif_beneficiario) AS g ON g.nif = k.nif;
