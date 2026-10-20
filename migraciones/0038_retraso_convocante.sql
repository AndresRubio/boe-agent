-- 0038_retraso_convocante.sql -- el retraso de publicación por convocante y
-- mes de concesión (unidad A6), con la marca de truncación de su mes en la
-- fila.
--
-- Diseño: `docs/superpowers/specs/2026-10-19-unidad-a6-retraso-por-convocante-design.md`
-- (§1 lo medido, DA6-1 a DA6-4 las decisiones, §4 lo que fijan los tests).
-- `pendientes.md` A6: `postproceso/01-derivadas.md` y `04-metricas.md` piden
-- el retraso "por convocante"; `v_retraso_publicacion` (`0017`, P2) lo sirve
-- sólo por mes.
--
-- ## (a) Sin plazo legal
--
-- Ningún fichero del repositorio cita el número de días que fija la LGS ni el
-- artículo que lo fija, y el dueño decidió (2026-10-19) construir el resto sin
-- él. Esta vista no compara ningún retraso con un plazo, no dice "a tiempo" ni
-- "tarde" y no ordena convocantes por retraso: sirve la distribución y su
-- cota. El plazo es A6b, del dueño.
--
-- ## (b) Una vista nueva, y ninguna de antes cambia (DA6-1)
--
--   v_retraso_convocante  una fila por (mes de concesión, convocante_id):
--     mes, convocante_id, concesiones, retraso_min, retraso_p50, retraso_p90,
--     retraso_max, horizonte_dias, p90_censurado
--
-- No está en `pregunta/esquema.VISTAS`: el chat no la ve y la huella de su
-- prompt no se mueve, como las tres de `0035`. La lee el rol de las páginas
-- (`RELACIONES_PAGINAS` y el bloque generado de `despliegue/roles_demo.sql`).
--
-- ## (c) Una definición de cada cosa, y la trampa del `id`
--
-- El convocante de una concesión sale de `v_concesion_rollup` (la única unión
-- con `convocante_grafia`); el retraso, de `concesion.retraso_publicacion`
-- (`0017`, la única definición). Se unen por `id` Y `c.valid_to IS NULL`:
-- `concesion.id` es el id de BDNS, único sólo entre las filas vigentes
-- (`concesion_id_actual_idx`), y la clave primaria es `version_id`. Unidas por
-- `id` a secas, enero de 2025 contaba 41.211 filas donde hay 41.178: 33
-- versiones cerradas se colaban (medido en 5433, diseño §1).
--
-- Una concesión sin convocante no entra; la cuenta la compañera `sin
-- convocante en la dimension` de `v_cobertura` (0 de 91.236 en 5433).
--
-- ## (d) Los cuantiles y la marca, como en `0017`
--
-- `percentile_disc`, así que cada cuantil publicado es un retraso observado.
-- El horizonte es el del MES (`v_ventanas_barridas`), no uno por convocante:
-- las ventanas son por día, y el mínimo del mes nunca supera el de los días en
-- que un convocante tiene concesiones, así que nunca da por entero un cuantil
-- truncado (DA6-2). `p90_censurado` es `retraso_p90 >= horizonte_dias`, NULO
-- cuando el mes no tiene ninguna ventana barrida, nunca `false`.

CREATE VIEW v_retraso_convocante (mes, convocante_id, concesiones, retraso_min,
                                  retraso_p50, retraso_p90, retraso_max,
                                  horizonte_dias, p90_censurado) AS
WITH grupos AS (
  SELECT to_char(r.fecha_concesion, 'YYYY-MM') AS mes,
         r.convocante_id,
         count(*) AS concesiones,
         min(c.retraso_publicacion) AS retraso_min,
         percentile_disc(0.5) WITHIN GROUP (ORDER BY c.retraso_publicacion) AS retraso_p50,
         percentile_disc(0.9) WITHIN GROUP (ORDER BY c.retraso_publicacion) AS retraso_p90,
         max(c.retraso_publicacion) AS retraso_max
    FROM v_concesion_rollup r
    JOIN concesion c ON c.id = r.id AND c.valid_to IS NULL   -- ver (c)
   WHERE r.convocante_id IS NOT NULL
   GROUP BY 1, 2
)
SELECT g.mes, g.convocante_id, g.concesiones, g.retraso_min, g.retraso_p50,
       g.retraso_p90, g.retraso_max,
       v.horizonte_dias,
       g.retraso_p90 >= v.horizonte_dias
  FROM grupos g
  LEFT JOIN v_ventanas_barridas v ON v.mes = g.mes;
