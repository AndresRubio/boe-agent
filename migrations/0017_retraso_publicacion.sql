-- 0017_retraso_publicacion.sql -- `concesion.retraso_publicacion` (unidad
-- P2), la vista `v_ventanas_barridas` por mes de ventana, la vista
-- `v_retraso_publicacion` por mes de concesión con su horizonte de
-- truncación en la fila, y las dos filas de `v_cobertura` que la acompañan.
--
-- Diseño: `docs/superpowers/specs/2026-09-23-unidad-p2-retraso-design.md`
-- (§2, §3.1-§3.3, decisiones DP2-1..DP2-3, y la nota de revisión de §3).
--
-- ## (a) Por qué es una columna generada, y por qué es segura aquí
--
-- `fecha_alta - fecha_concesion` es aritmética sobre dos columnas de su
-- propia fila, como `entidad.forma_juridica`: generada y almacenada,
-- ninguna ruta de código puede escribirla mal y ninguna re-pasada puede
-- desviarse de ella. Añadirla con `ALTER TABLE` a una tabla VERSIONADA es
-- seguro por tres cosas: no entra en NINGUNO de los dos hashes
-- (`content_hash` y `fila_hash` se calculan en Python sobre los campos
-- parseados, `db/concesiones_versionadas.py`), así que ninguna fila se
-- re-versiona por ella; el `INSERT` de ese módulo nombra sus columnas y
-- una generada no puede nombrarse (`GeneratedAlways`); y PostgreSQL la
-- calcula para cada fila existente al aplicar el `ALTER`. Las lápidas
-- también la reciben, y es correcto: sus dos fechas son las suyas.
-- `integer`, en días (`date - date` ya es `integer`); `NOT NULL` porque
-- las dos fechas lo son desde `0007` y el catálogo tiene que decirlo.
--
-- ## (b) Por qué no hay CHECK de signo
--
-- Un negativo diría que la fuente registró la concesión antes de
-- concederla. Es un hecho que se CUENTA, no uno que el esquema rechace:
-- rechazarlo tiraría la fila entera y con ella la prueba. Lo cuenta la
-- fila `retraso negativo` de `v_cobertura`, sobre `concesiones vigentes`.
--
-- ## (c) Por qué `percentile_disc`
--
-- Cada cuantil publicado es un retraso OBSERVADO en alguna concesión.
-- `percentile_cont` interpola: sobre `{1, 10}` diría 5,5 días, un retraso
-- que nadie tuvo. Es una métrica de cumplimiento legal; se sirve lo que
-- pasó.
--
-- ## (d) El horizonte, y cómo se lee
--
-- Un retraso sólo se observa si la concesión ya estaba registrada cuando
-- se recogió su ventana. Para una concesión del día `d` cuya ventana se
-- recogió por última vez el día `o`, se ve todo retraso <= `o - d` y nada
-- por encima. Por mes de concesión, la cota garantizada es la MENOR sobre
-- las ventanas del mes presentes en `l0_paginas` (fuente `bdns`, endpoint
-- `concesiones/busqueda`):
--
--   horizonte_dias(mes) = min sobre ventanas w del mes de
--                         ((max(fetched_at) de w AT TIME ZONE 'UTC')::date
--                          -  w::date)
--
-- **El día de la recogida se lee en UTC, no en la zona de la sesión.** Un
-- `::date` desnudo sobre un `timestamptz` usa el `TimeZone` de quien
-- pregunta: una recogida a las 23:30 UTC es del día siguiente en Madrid, y
-- el mismo mes serviría dos horizontes según quién mirase. El horizonte es
-- una propiedad de los datos, no de la sesión.
--
-- **Sólo cuenta el endpoint del barrido.** `l0_paginas` guarda cualquier
-- endpoint de BDNS (`fuentes/bdns.py` define también
-- `grandesbeneficiarios/busqueda`); una página de otro endpoint con una
-- `ventana` del mes no dice nada de las concesiones del mes. El literal
-- espeja `fuentes.bdns.ENDPOINT_CONCESIONES`, y
-- `tests/db/test_ventanas_barridas_texto.py` ata las dos copias.
--
-- **Una ventana cuya última recogida es anterior a su día no es un
-- barrido.** Pedir hoy la ventana de un día que no ha llegado devuelve lo
-- que haya, pero no observa ese día: contarla daría un horizonte negativo,
-- una cota que no acota nada. Se excluye (`HAVING ... >= ventana::date`).
--
-- `NULL` si el mes no tiene ninguna ventana barrida: no se sabe, que no
-- es lo mismo que `false`. `p90_censurado = retraso_p90 >=
-- horizonte_dias`, con el NULL propagándose a propósito. Un p90 marcado
-- no es el p90 del mes, es el p90 de lo que ya se había registrado cuando
-- se miró; la marca va en la fila y no en una nota al pie.
-- `ventanas_barridas` / `dias_del_mes` dice además si el mes se barrió
-- entero: un mes parcial es otra población.
--
-- ## (e) Enero de 2025 en la base de desarrollo (5433), 2026-09-23
--
-- 41.170 concesiones vigentes; retraso min 0 · p50 54 · p90 151 · max 616
-- días; 0 negativos; 31 de 31 ventanas barridas, todas recogidas por
-- última vez el 2026-09-14, así que horizonte = 2026-09-14 - 2025-01-31 =
-- 591 días. El p90 (151) queda muy por debajo y es un cuantil de verdad;
-- el máximo (616) lo supera y es una concesión de principios de mes, no
-- una cota de la cola de enero. Ninguna de estas cifras es un hecho de
-- población: es un mes visto 19-20 meses tarde.
--
-- ## (f) Por qué `v_cobertura` se re-crea aquí y `0016` no se toca
--
-- `0016` está congelada en 5433 desde el 2026-09-23 (editarla es
-- `MigracionAlterada`). El cuerpo de abajo es el de `0016` copiado
-- LITERAL, seguido de dos `UNION ALL`; `CREATE OR REPLACE VIEW` exige la
-- misma lista de columnas en el mismo orden, y es la misma. Ningún
-- porcentaje: `retraso negativo` es un par cuenta/cuenta, y `ventanas del
-- mes barridas` lleva el mes (`AAAA-MM`) en `ventana`, al grano del mes,
-- como `descartes de L0` lleva su día.
--
-- ## (g) Por qué las ventanas son su propia vista (revisión, 2026-09-23)
--
-- El agregado de ventanas vive en `v_ventanas_barridas`, construida sólo
-- sobre `l0_paginas`: una fila por mes con al menos una ventana barrida.
-- `v_retraso_publicacion` la une con `LEFT JOIN`, así que un mes con
-- concesiones y sin ventanas sigue saliendo con `0` y horizonte `NULL`. La
-- fila `ventanas del mes barridas` de `v_cobertura` lee
-- `v_ventanas_barridas` y no `v_retraso_publicacion`, por dos motivos:
-- pedir una cobertura no calcula ningún percentil sobre `concesion`, y
-- **un mes barrido sin ninguna concesión sale ahora con su par** (antes
-- desaparecía: sin filas en `concesion` no formaba grupo). El precio,
-- dicho: un mes con concesiones y ninguna ventana barrida ya no tiene fila
-- en `v_cobertura` -- su `0` y su `NULL` siguen en `v_retraso_publicacion`.
-- Por la ruta real no ocurre: una concesión sólo entra en L1 desde una
-- página de la ventana de su propio día (`db/concesiones_versionadas.py`
-- rechaza el lote cuya `fecha_concesion` no es la de la ventana).
--
-- `ventana::date` es seguro aquí porque `l0_paginas_ventana_es_fecha_iso`
-- (`0015`) no admite un rango; `tests/db/test_vistas.py` vigila que siga
-- ahí. Es una CHECK de forma, no de calendario.
--
-- ## (h) Por qué no hay índice (revisión, 2026-09-23)
--
-- El borrador creaba `concesion_por_retraso`, parcial sobre las vigentes.
-- Nada lo usa: la vista agrega TODAS las filas vigentes por mes y ordena
-- dentro de cada grupo, y ningún camino filtra por un rango de retraso.
-- Un índice que no sirve a ninguna consulta es escritura de más en cada
-- versión de la tabla más grande del esquema.

ALTER TABLE concesion
  ADD COLUMN retraso_publicacion integer NOT NULL
    GENERATED ALWAYS AS (fecha_alta - fecha_concesion) STORED;

CREATE VIEW v_ventanas_barridas (mes, ventanas_barridas, dias_del_mes,
                                 horizonte_dias) AS
WITH ventanas AS (                      -- una fila por ventana: su última recogida, en UTC
  SELECT ventana::date AS dia,
         (max(fetched_at) AT TIME ZONE 'UTC')::date AS ultima_recogida
    FROM l0_paginas
   WHERE fuente = 'bdns' AND endpoint = 'concesiones/busqueda'
   GROUP BY ventana
  HAVING (max(fetched_at) AT TIME ZONE 'UTC')::date >= ventana::date   -- ver (d)
),
barridos AS (
  SELECT to_char(dia, 'YYYY-MM') AS mes,
         count(*) AS ventanas_barridas,
         min(ultima_recogida - dia) AS horizonte_dias
    FROM ventanas
   GROUP BY 1
)
SELECT mes, ventanas_barridas,
       (to_date(mes, 'YYYY-MM') + interval '1 month')::date - to_date(mes, 'YYYY-MM'),
       horizonte_dias
  FROM barridos;

CREATE VIEW v_retraso_publicacion (mes, concesiones, retraso_min, retraso_p50,
                                   retraso_p90, retraso_max, ventanas_barridas,
                                   dias_del_mes, horizonte_dias, p90_censurado) AS
WITH meses AS (
  SELECT to_char(fecha_concesion, 'YYYY-MM') AS mes,
         count(*) AS concesiones,
         min(retraso_publicacion) AS retraso_min,
         percentile_disc(0.5) WITHIN GROUP (ORDER BY retraso_publicacion) AS retraso_p50,
         percentile_disc(0.9) WITHIN GROUP (ORDER BY retraso_publicacion) AS retraso_p90,
         max(retraso_publicacion) AS retraso_max
    FROM concesion
   WHERE valid_to IS NULL
   GROUP BY 1
)
SELECT m.mes, m.concesiones, m.retraso_min, m.retraso_p50, m.retraso_p90, m.retraso_max,
       coalesce(v.ventanas_barridas, 0),
       (to_date(m.mes, 'YYYY-MM') + interval '1 month')::date - to_date(m.mes, 'YYYY-MM'),
       v.horizonte_dias,
       m.retraso_p90 >= v.horizonte_dias
  FROM meses m
  LEFT JOIN v_ventanas_barridas v ON v.mes = m.mes;

CREATE OR REPLACE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS
-- ---------------------------------------------------------------- concesiones
SELECT 'concesiones', 'cuarentena', NULL::text,
       (SELECT count(*) FROM cuarentena WHERE resuelta_en IS NULL)::numeric,
       ((SELECT count(*) FROM concesion WHERE valid_to IS NULL)
        + (SELECT count(*) FROM cuarentena WHERE resuelta_en IS NULL))::numeric,
       'registros de BDNS intentados (concesiones vigentes + cuarentena abierta)'
UNION ALL
SELECT 'concesiones', 'no atribuidos', NULL,
       count(*) FILTER (WHERE nif_beneficiario IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'dinero no atribuido', NULL,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE nif_beneficiario IS NULL), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'bandera blanda', NULL,
       count(*) FILTER (WHERE ayuda_supera_importe)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'descartes de L0', NULL,
       coalesce(sum(registros_descartados), 0)::numeric,
       coalesce(sum(registros + registros_descartados), 0)::numeric,
       'registros recibidos de BDNS'
  FROM l0_paginas
UNION ALL
SELECT 'concesiones', 'descartes de L0', ventana,        -- el mismo grano del libro diario
       sum(registros_descartados)::numeric,
       sum(registros + registros_descartados)::numeric,
       'registros recibidos de BDNS en la ventana'
  FROM l0_paginas GROUP BY ventana
-- ------------------------------------------------------------------ contratos
UNION ALL
SELECT 'contratos', 'cuarentena', NULL,
       (SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,
       ((SELECT count(DISTINCT documento_id) FROM contrato WHERE valid_to IS NULL)
        + (SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL))::numeric,
       'anuncios del BOE intentados (anuncios con contrato vigente + cuarentena abierta)'
UNION ALL
SELECT 'contratos', 'adjudicatario sin clave', NULL,
       count(*) FILTER (WHERE adjudicatario_sin_clave)::numeric,
       count(*)::numeric,
       'contratos vigentes'
  FROM v_adjudicacion
UNION ALL
SELECT 'contratos', 'dinero sin clave', NULL,
       coalesce(sum(importe_adjudicacion) FILTER (WHERE adjudicatario_sin_clave), 0),
       coalesce(sum(importe_adjudicacion), 0),
       'euros adjudicados vigentes'
  FROM v_adjudicacion
UNION ALL
SELECT 'contratos', 'comprador sin dominio mapeado', NULL,
       count(*) FILTER (WHERE dominio_politica = 0)::numeric,
       count(*)::numeric,
       'organos vigentes'
  FROM organo WHERE contratos_vigentes > 0
UNION ALL
SELECT 'contratos', 'completitud del sumario', ventana,
       almacenados::numeric, declarados::numeric,
       'anuncios 5A declarados por el sumario de la ventana'
  FROM (SELECT DISTINCT ON (ventana) ventana, declarados, almacenados
          FROM observaciones_boe
         ORDER BY ventana, observado_en DESC) AS u
 WHERE declarados IS NOT NULL          -- el filtro va FUERA: ver (k)
UNION ALL
SELECT 'contratos', 'ventanas cuya última observación es fallo', NULL,
       count(*) FILTER (WHERE desenlace = 'fallo')::numeric,
       count(*)::numeric,
       'ventanas del BOE observadas'
  FROM (SELECT DISTINCT ON (ventana) ventana, desenlace
          FROM observaciones_boe
         ORDER BY ventana, observado_en DESC) AS d
-- ------------------------------------------- compañeras de los nulos servidos
UNION ALL
SELECT 'concesiones', 'sin convocante en la dimension', NULL,
       count(*) FILTER (WHERE convocante_id IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM v_concesion_rollup
UNION ALL
SELECT 'contratos', 'comprador sin fila en organo', NULL,
       count(*) FILTER (WHERE nif_organo IS NOT NULL
                          AND dominio_politica IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes'
  FROM v_adjudicacion
-- ------------------------------------------------ tipo de entidad (0016, P1)
UNION ALL
SELECT 'concesiones', 'beneficiario sin tipo de entidad', NULL,
       count(*) FILTER (WHERE tipo_entidad = 'sin_clasificar')::numeric,
       count(*)::numeric,
       'entidades con NIF'
  FROM entidad WHERE nif IS NOT NULL
UNION ALL
SELECT 'concesiones', 'dinero de beneficiario sin tipo', NULL,
       coalesce(sum(c.ayuda_equivalente) FILTER (WHERE e.tipo_entidad = 'sin_clasificar'), 0),
       coalesce(sum(c.ayuda_equivalente), 0),
       'euros de ayuda_equivalente vigentes con fila en entidad'
  FROM concesion c JOIN entidad e ON e.nif = c.nif_beneficiario
 WHERE c.valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'beneficiario sin fila en entidad', NULL,
       count(*) FILTER (WHERE e.nif IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes con NIF'
  FROM concesion c LEFT JOIN entidad e ON e.nif = c.nif_beneficiario
 WHERE c.valid_to IS NULL AND c.nif_beneficiario IS NOT NULL
-- ------------------------------------------ retraso de publicación (0017, P2)
UNION ALL
SELECT 'concesiones', 'retraso negativo', NULL,
       count(*) FILTER (WHERE retraso_publicacion < 0)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'ventanas del mes barridas', mes,   -- al grano del mes: ver (g)
       ventanas_barridas::numeric,
       dias_del_mes::numeric,
       'dias del mes de concesion'
  FROM v_ventanas_barridas;
