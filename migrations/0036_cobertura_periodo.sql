-- 0036_cobertura_periodo.sql -- `v_cobertura` sigue el periodo de `0033`: con
-- un periodo puesto, cada compañera cuenta lo del periodo y lo dice en su
-- población; sin periodo, las filas de `0032` byte a byte y una más (unidad
-- A8b).
--
-- Diseño: `docs/superpowers/specs/2026-10-17-unidad-a8b-cobertura-periodo-design.md`
-- (§1.2 qué fecha tiene cada figura, DA8b-1 a DA8b-5 las decisiones, §4 lo
-- que fijan los tests). `pendientes.md` A8b: con un periodo, `metricas`
-- imprimía las métricas del periodo con las compañeras de todo lo cargado.
--
-- ## (a) La misma vista y las mismas columnas (DA8b-1)
--
-- `CREATE OR REPLACE VIEW v_cobertura` con el cuerpo de `0032` entero, el
-- predicado del periodo en las ramas que lo siguen, la marca de (b) en su
-- población y la fila de (e). Tres ramas llevan además un segundo brazo, el
-- de periodo, junto al cuerpo de `0032` (d), y los comentarios del cuerpo
-- que remitían a la cabecera de otra migración la nombran (`0014` (k),
-- `0017` (g), `0026` (e)). Nada más. Las columnas, sus nombres, tipos y
-- orden no cambian (`CREATE OR REPLACE VIEW` no deja otra cosa), así que el
-- texto del esquema del chat y la huella de su prompt (`3ef39f777eb8`)
-- tampoco. Sin ningún ajuste puesto cada fila de `0032` sale igual,
-- `poblacion` incluida, y la única fila nueva es la de (e): el chat, `cola
-- estado`, la `ficha`, la página de inicio y los ejemplos del prompt leen lo
-- de siempre más esa fila.
--
-- Se descartaron una segunda vista `v_cobertura_periodo` (una segunda copia
-- de un cuerpo de 450 líneas, una relación más en `RELACIONES_PAGINAS` y en
-- `roles_demo.sql`, y dos respuestas a la misma pregunta en un esquema), un
-- nombre de figura por periodo (el prompt nombra las figuras, C8) y poner el
-- periodo en `ventana` (cada lector elige las compañeras con `ventana IS
-- NULL`, y con periodo perdería 31 de 33 en silencio).
--
-- ## (b) La marca (DA8b-2)
--
-- `v_periodo` gana una tercera columna, `marca`, detrás de `desde` y `hasta`
-- (`CREATE OR REPLACE VIEW` deja añadir columnas al final): `''` cuando no
-- hay ningún ajuste puesto y `', del periodo'` cuando hay alguno. Cada rama
-- sin ventana que sigue el periodo escribe su población de `0032` seguida de
-- `(SELECT marca FROM v_periodo)`. Las dos filas de las dimensiones y la de
-- (e) no la llevan nunca; las filas con ventana tampoco, porque ya nombran su
-- día o su mes, y con un periodo sólo salen las de dentro. Quien lee aplica
-- una regla: una fila con ventana es de esa ventana; una sin ella siguió el
-- periodo si y sólo si su población acaba en la marca. Python la lleva en
-- `comandos/cobertura.MARCA_DEL_PERIODO`, atada a este literal por
-- `tests/db/test_cobertura_texto.py`. `marca` lee los ajustes con el
-- `nullif(..., '')` de `0033` (a): acabada una transacción con `SET LOCAL`,
-- la sesión devuelve `''`, y eso es no tener periodo.
--
-- ## (c) Qué es "en el periodo" en cada fila (DA8b-3, diseño §1.2)
--
-- El filtro va sobre las filas antes de deduplicarlas o agregarlas donde la
-- fecha es de la fila, así que las cuentas de distintos y las convocatorias
-- reagrupadas se calculan DENTRO del periodo.
--
--   * Concesiones: las concedidas en el periodo (`fecha_concesion`). Un
--     registro de `cuarentena`, por su `ventana`, que es el mismo día
--     (`guardar_concesiones` exige la ventana de su lote, `VentanaAjena`).
--   * `descartes de L0`, `ventanas de L0 sin reflejo en L1`, las dos `dias en
--     dead_letter`, `ventanas cuya última observación es fallo` y las dos
--     familias por día (`descartes de L0` y `completitud del sumario`): los
--     días cuya `ventana` cae en el periodo. `ventanas del mes barridas`: los
--     meses del periodo.
--   * `registros retirados` y `dinero retirado` de concesiones: la
--     `fecha_concesion` de la ÚLTIMA versión de cada registro, la que el
--     desempate de `0031` ya elige para el dinero, así que un registro cuyo
--     día corrigió la fuente cae en un solo mes. Con periodo, `registros
--     retirados` pasa al mismo `DISTINCT ON` que `dinero retirado` para tener
--     esa fecha; sin él, se queda en el `GROUP BY` de `0022`, que cuenta lo
--     mismo y cuesta menos (los dos brazos de (d)). El filtro va DETRÁS del
--     `DISTINCT ON`: delante, un mes vería como última una versión que no lo
--     es.
--   * `convocatoria sin ruta clasificada` y `dinero de convocatoria sin ruta`:
--     con periodo, las concesiones del periodo de `v_concesion_rollup`,
--     reagrupadas por `(id_convocatoria, nivel1)` después de filtrarlas, con
--     sólo `clase` de `v_ruta_convocatoria` (una por convocatoria, el
--     `DISTINCT`), como `v_metrica_ruta` en `0033` (d); sin periodo,
--     `v_ruta_convocatoria` tal cual, como en `0032` (d). El literal de la versión servida se
--     queda en `v_ruta_convocatoria` (`0027` (c),
--     `tests/db/test_ruta_convocatoria_texto.py`), que no lleva periodo: la
--     lee el chat. Una convocatoria que concede en dos meses cuenta en cada
--     uno y una vez sin periodo; su dinero sí suma.
--   * Contratos: los de los anuncios que el BOE publicó en el periodo
--     (`v_anuncio_publicado`, `0033` (b)), los de `contrato`, los de
--     `v_adjudicacion`, los de la cuarentena y los anuncios de L0 por igual.
--     El filtro va FUERA de `v_adjudicacion`, como en `0033` (c): un lote
--     compartido entra o sale entero. En `dinero retirado`, los dos términos.
--   * Sin periodo, por ser propiedades de una dimensión que no tiene fecha:
--     `beneficiario sin tipo de entidad` (`entidad`) y `comprador sin dominio
--     mapeado` (`organo` y su mapa de política). Su dinero, cuando lo hay
--     (`dinero de beneficiario sin tipo`), sí sigue el periodo. Una versión
--     "entidades con una concesión en el periodo" sería otra población con el
--     mismo nombre, y mes a mes no sumaría (diseño §1.2).
--
-- ## (d) El predicado (DA8b-4)
--
-- Cada ajuste se lee con una subconsulta escalar sobre `v_periodo`, que
-- PostgreSQL resuelve una vez por lectura (un InitPlan), y no con el `CROSS
-- JOIN v_periodo` de `0033`, que evalúa `current_setting(...)::date` en cada
-- fila (diseño §1.4: con un mes puesto, el doble de lo que cuesta sin
-- periodo; así, menos, y la rama puede usar
-- `concesion_fecha_concesion_actual_idx`).
--
-- Una fecha de concesión (`NOT NULL`, así que sin periodo no se pierde
-- ninguna):
--
--   fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
--   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
--
-- Una `ventana` de texto, contra el ajuste en texto ISO, sin convertirla
-- nunca a fecha: su CHECK (`^\d{4}-\d{2}-\d{2}$`) es de forma y no de
-- calendario (`0017` (g)), y un `::date` fallaría en la ventana que la CHECK
-- deja pasar y el calendario no. Las cadenas ISO de la misma forma ordenan
-- como fechas; el `COLLATE "C"` lo hace explícito, sin depender de la
-- intercalación de la base:
--
--   ((SELECT desde FROM v_periodo) IS NULL
--    OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
--   AND ((SELECT hasta FROM v_periodo) IS NULL
--    OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
--
-- y el mes de `ventanas del mes barridas` igual, con `'YYYY-MM'`. La forma
-- `IS NULL OR` y no un `coalesce` con un tope de texto: ninguna cadena tope
-- es mayor que toda ventana que la CHECK admite.
--
-- Un contrato, los dos brazos de `0033` (c), el primero como subconsulta
-- escalar:
--
--   (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
--   OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
--                        WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
--                          AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
--
-- Sin periodo, un contrato cuyo anuncio falta en L0 no se pierde de ninguna
-- cifra; con periodo, la subconsulta no está correlada y se resuelve una vez
-- (un hash). Un anuncio con dos días entraría en cada periodo que tocase uno
-- de ellos, como en `0033` (b) (0 en 5433).
--
-- Tres ramas cambian de forma con el periodo, no sólo de filtro:
-- `registros retirados` de concesiones y las dos de la ruta. Esas llevan dos
-- brazos en un `UNION ALL`, como los dos de contratos: uno con el cuerpo de
-- `0032` y `WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)`, y
-- otro con la forma del periodo y el `NOT` de esa condición. La condición no
-- lee ninguna fila, así que PostgreSQL la evalúa una vez y no ejecuta el
-- brazo que no toca (un One-Time Filter). Medido en 5433 el 2026-10-17, sin
-- periodo: `registros retirados` con el `DISTINCT ON` 230 ms frente a los 45
-- del `GROUP BY`, y cada rama de la ruta reagrupada 100 ms frente a 40. Con
-- los dos brazos, sin periodo la lectura entera tarda 1,50-1,57 s (1,42-1,64
-- con `0032`) y la tarjeta del chat de los dos libros 1,48-1,55 s
-- (1,45-1,49): la tarjeta se queda donde la dejó `0032` (diseño §1.4).
--
-- ## (e) Una fila nueva: `contrato sin fecha de publicación` (DA8b-5)
--
-- De los contratos vigentes (`v_adjudicacion`), los que no tienen fila en
-- `v_anuncio_publicado`. No sigue el periodo, y su población lo dice. Un
-- periodo deja esos contratos fuera de toda métrica y de toda compañera de
-- contratos; esta fila es el rastro, la compañera que `0035` (c) dejó para
-- A8b. Las concesiones no la necesitan: `fecha_concesion` es `NOT NULL`. Es
-- una fila y no una columna, así que la huella no cambia, pero la lista de
-- figuras del prompt (C8) no la nombra. 0 de 1.648 en 5433 (diseño §1.3).
--
-- ## (f) Lo que no cambia
--
-- Ninguna otra vista ni tabla, y esta migración no escribe datos. Las
-- métricas de `0033` y `0035` siguen con su `CROSS JOIN v_periodo`, que lee
-- `desde` y `hasta` por nombre: la columna nueva no les cambia nada. Una vista
-- dentro de otra se lee con los derechos de su dueño, así que ningún rol
-- necesita un `GRANT` sobre `v_periodo`, y `roles_demo.sql` no cambia. El
-- chat sigue sin poder poner un periodo (`0033` (a)): lee siempre todo lo
-- cargado. `0001`-`0035` no se editan.
--
-- Lo que no ve, dicho:
--
-- 1. Las dos de la cuarentena de BDNS cuentan registros distintos, y la
--    ventana es parte del registro (`0032` (c) 1): un registro cuya fecha
--    corrigió la fuente, en cuarentena en la ventana nueva y vigente en la
--    vieja, cuenta en los dos meses hasta que la vieja se reproyecte.
-- 2. `ventanas de L0 sin reflejo en L1` sigue sumando cada `(fuente,
--    endpoint)` de la ventana (`0032` (c) 3, R-2): el periodo sólo dice qué
--    ventanas cuenta.
-- 3. Con periodo, `registros retirados` y `dinero retirado` de concesiones no
--    pueden filtrar antes de su `DISTINCT ON` (la fecha es de la última
--    versión), así que cuestan lo mismo que sin él.

CREATE OR REPLACE VIEW v_periodo AS
SELECT nullif(current_setting('boe.periodo_desde', true), '')::date AS desde,
       nullif(current_setting('boe.periodo_hasta', true), '')::date AS hasta,
       CASE WHEN nullif(current_setting('boe.periodo_desde', true), '') IS NULL
             AND nullif(current_setting('boe.periodo_hasta', true), '') IS NULL
            THEN '' ELSE ', del periodo' END AS marca;

CREATE OR REPLACE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS
-- ---------------------------------------------------------------- concesiones
SELECT 'concesiones', 'cuarentena', NULL::text,          -- `0032` (B3): un registro, una vez
       (SELECT count(*)
          FROM (SELECT DISTINCT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena
                 WHERE resuelta_en IS NULL
                   AND ((SELECT desde FROM v_periodo) IS NULL
                        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT hasta FROM v_periodo) IS NULL
                        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
               ) AS abiertos)::numeric,
       (SELECT count(*)
          FROM (SELECT to_char(fecha_concesion, 'YYYY-MM-DD') AS ventana, 'id:' || id AS registro
                  FROM concesion
                 WHERE valid_to IS NULL
                   AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
                UNION
                SELECT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena
                 WHERE resuelta_en IS NULL
                   AND ((SELECT desde FROM v_periodo) IS NULL
                        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT hasta FROM v_periodo) IS NULL
                        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
               ) AS intentados)::numeric,
       'registros de BDNS intentados (con concesion vigente o cuarentena abierta, cada uno una vez)'
       || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'cuarentena con concesion vigente', NULL,  -- `0032` (B3): la compañera
       (SELECT count(*)
          FROM (SELECT DISTINCT q.ventana,
                       coalesce('id:' || q.id_origen, 'l0:' || q.page_size || '/' || q.pagina
                                || '/' || q.fetched_at || '/' || q.posicion)
                  FROM cuarentena q
                 WHERE q.resuelta_en IS NULL
                   AND EXISTS (SELECT 1 FROM concesion c
                                WHERE c.id = q.id_origen AND c.valid_to IS NULL)
                   AND ((SELECT desde FROM v_periodo) IS NULL
                        OR q.ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT hasta FROM v_periodo) IS NULL
                        OR q.ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
               ) AS con_vigente)::numeric,
       (SELECT count(*)
          FROM (SELECT DISTINCT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena
                 WHERE resuelta_en IS NULL
                   AND ((SELECT desde FROM v_periodo) IS NULL
                        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT hasta FROM v_periodo) IS NULL
                        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
               ) AS abiertos)::numeric,
       'registros de BDNS en cuarentena abierta (con concesion vigente: una version anterior del registro que sigue en L1)'
       || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'no atribuidos', NULL,
       count(*) FILTER (WHERE nif_beneficiario IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes' || (SELECT marca FROM v_periodo)
  FROM concesion
 WHERE valid_to IS NULL
   AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
UNION ALL
SELECT 'concesiones', 'dinero no atribuido', NULL,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE nif_beneficiario IS NULL), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente vigentes' || (SELECT marca FROM v_periodo)
  FROM concesion
 WHERE valid_to IS NULL
   AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
UNION ALL
SELECT 'concesiones', 'bandera blanda', NULL,
       count(*) FILTER (WHERE ayuda_supera_importe)::numeric,
       count(*)::numeric,
       'concesiones vigentes' || (SELECT marca FROM v_periodo)
  FROM concesion
 WHERE valid_to IS NULL
   AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
UNION ALL
SELECT 'concesiones', 'descartes de L0', NULL,
       coalesce(sum(registros_descartados), 0)::numeric,
       coalesce(sum(registros + registros_descartados), 0)::numeric,
       'registros recibidos de BDNS' || (SELECT marca FROM v_periodo)
  FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
               p.ventana, p.registros, p.registros_descartados
          FROM l0_paginas p
          JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                       fuente, endpoint, ventana, page_size
                  FROM l0_paginas
                 ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
               USING (fuente, endpoint, ventana, page_size)
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'concesiones', 'descartes de L0', ventana,        -- el mismo grano del libro diario
       sum(registros_descartados)::numeric,
       sum(registros + registros_descartados)::numeric,
       'registros recibidos de BDNS en la ventana'
  FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
               p.ventana, p.registros, p.registros_descartados
          FROM l0_paginas p
          JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                       fuente, endpoint, ventana, page_size
                  FROM l0_paginas
                 ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
               USING (fuente, endpoint, ventana, page_size)
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
 GROUP BY ventana
UNION ALL
SELECT 'concesiones', 'ventanas de L0 sin reflejo en L1', NULL,  -- `0032` (B4): cuenta contra cuenta
       count(*) FILTER (WHERE en_l0.registros <> coalesce(en_l1.registros, 0))::numeric,
       count(*)::numeric,
       'ventanas de BDNS con paginas en L0 (compara cuantos registros tiene su recorte vigente con cuantos tiene L1, concesion vigente o cuarentena abierta: dos errores que se compensan no se ven)'
       || (SELECT marca FROM v_periodo)
  FROM (SELECT ventana, sum(registros) AS registros
          FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
                       p.ventana, p.registros, p.registros_descartados
                  FROM l0_paginas p
                  JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                               fuente, endpoint, ventana, page_size
                          FROM l0_paginas
                         ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
                       USING (fuente, endpoint, ventana, page_size)
                 ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
         GROUP BY ventana) AS en_l0
  LEFT JOIN (SELECT ventana, count(*) AS registros
               FROM (SELECT to_char(fecha_concesion, 'YYYY-MM-DD') AS ventana, 'id:' || id AS registro
                       FROM concesion WHERE valid_to IS NULL
                     UNION
                     SELECT ventana,
                            coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                     || '/' || fetched_at || '/' || posicion)
                       FROM cuarentena WHERE resuelta_en IS NULL) AS intentados
              GROUP BY ventana) AS en_l1
       USING (ventana)
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
-- ------------------------------------------------------------------ contratos
UNION ALL
SELECT 'contratos', 'cuarentena', NULL,               -- `0030` (S9e): un anuncio, una vez
       (SELECT count(DISTINCT documento_id)
          FROM contrato_cuarentena
         WHERE resuelta_en IS NULL
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                     WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                       AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))))::numeric,
       (SELECT count(DISTINCT documento_id)
          FROM (SELECT documento_id FROM contrato WHERE valid_to IS NULL
                UNION
                SELECT documento_id FROM contrato_cuarentena WHERE resuelta_en IS NULL) AS intentados
         WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
            OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                 WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                   AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))::numeric,
       'anuncios del BOE intentados (con contrato vigente o cuarentena abierta, cada uno una vez)'
       || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'contratos', 'cuarentena con contrato vigente', NULL,  -- `0030` (S9e): la compañera
       (SELECT count(DISTINCT q.documento_id)
          FROM contrato_cuarentena q
         WHERE q.resuelta_en IS NULL
           AND EXISTS (SELECT 1 FROM contrato c
                        WHERE c.documento_id = q.documento_id AND c.valid_to IS NULL)
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR q.documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                       WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                         AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))))::numeric,
       (SELECT count(DISTINCT documento_id)
          FROM contrato_cuarentena
         WHERE resuelta_en IS NULL
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                     WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                       AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))))::numeric,
       'anuncios en cuarentena abierta (con algun contrato vigente: lotes escritos en esta u otra pasada, o versiones anteriores que siguen vigentes)'
       || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'contratos', 'formalizaciones de L0 sin contrato ni cuarentena', NULL,  -- `0032` (B4): la modalidad del parser
       count(*) FILTER (WHERE NOT en_l1)::numeric,
       count(*)::numeric,
       'anuncios del BOE en L0 cuya ultima observacion es una formalizacion (la modalidad que lee el parser)'
       || (SELECT marca FROM v_periodo)
  FROM (SELECT EXISTS (SELECT 1 FROM contrato c
                        WHERE c.documento_id = u.documento_id AND c.valid_to IS NULL)
               OR EXISTS (SELECT 1 FROM contrato_cuarentena q
                           WHERE q.documento_id = u.documento_id AND q.resuelta_en IS NULL) AS en_l1
          FROM (SELECT DISTINCT ON (documento_id) documento_id, contenido
                  FROM l0_documentos
                 WHERE endpoint = 'anuncio'
                 ORDER BY documento_id, fetched_at DESC, id DESC) AS u
         WHERE btrim(substring(u.contenido FROM '<modalidad[^>]{0,}>([^<]{0,})<'), E' \t\n\r')
               = 'Formalización contrato'
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR u.documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                       WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                         AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))) AS f
UNION ALL
SELECT 'contratos', 'adjudicatario sin clave', NULL,
       count(*) FILTER (WHERE adjudicatario_sin_clave)::numeric,
       count(*)::numeric,
       'contratos vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
UNION ALL
SELECT 'contratos', 'dinero sin clave', NULL,          -- `0029` (S9c): una vez por lote
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote AND lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
UNION ALL
SELECT 'contratos', 'comprador sin dominio mapeado', NULL,   -- sin periodo: (c)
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
 WHERE declarados IS NOT NULL          -- el filtro va FUERA: ver `0014` (k)
   AND ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'contratos', 'ventanas cuya última observación es fallo', NULL,
       count(*) FILTER (WHERE desenlace = 'fallo')::numeric,
       count(*)::numeric,
       'ventanas del BOE observadas' || (SELECT marca FROM v_periodo)
  FROM (SELECT DISTINCT ON (ventana) ventana, desenlace
          FROM observaciones_boe
         ORDER BY ventana, observado_en DESC) AS d
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
-- ------------------------------------------- compañeras de los nulos servidos
UNION ALL
SELECT 'concesiones', 'sin convocante en la dimension', NULL,
       count(*) FILTER (WHERE convocante_id IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes' || (SELECT marca FROM v_periodo)
  FROM v_concesion_rollup
 WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
UNION ALL
SELECT 'contratos', 'comprador sin fila en organo', NULL,
       count(*) FILTER (WHERE nif_organo IS NOT NULL
                          AND dominio_politica IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
-- ------------------------------------------------ tipo de entidad (0016, P1)
UNION ALL
SELECT 'concesiones', 'beneficiario sin tipo de entidad', NULL,   -- sin periodo: (c)
       count(*) FILTER (WHERE tipo_entidad = 'sin_clasificar')::numeric,
       count(*)::numeric,
       'entidades con NIF'
  FROM entidad WHERE nif IS NOT NULL
UNION ALL
SELECT 'concesiones', 'dinero de beneficiario sin tipo', NULL,
       coalesce(sum(c.ayuda_equivalente) FILTER (WHERE e.tipo_entidad = 'sin_clasificar'), 0),
       coalesce(sum(c.ayuda_equivalente), 0),
       'euros de ayuda_equivalente vigentes con fila en entidad' || (SELECT marca FROM v_periodo)
  FROM concesion c JOIN entidad e ON e.nif = c.nif_beneficiario
 WHERE c.valid_to IS NULL
   AND c.fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND c.fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
UNION ALL
SELECT 'concesiones', 'beneficiario sin fila en entidad', NULL,
       count(*) FILTER (WHERE e.nif IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes con NIF' || (SELECT marca FROM v_periodo)
  FROM concesion c LEFT JOIN entidad e ON e.nif = c.nif_beneficiario
 WHERE c.valid_to IS NULL AND c.nif_beneficiario IS NOT NULL
   AND c.fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND c.fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
-- ------------------------------------------ retraso de publicación (0017, P2)
UNION ALL
SELECT 'concesiones', 'retraso negativo', NULL,
       count(*) FILTER (WHERE retraso_publicacion < 0)::numeric,
       count(*)::numeric,
       'concesiones vigentes' || (SELECT marca FROM v_periodo)
  FROM concesion
 WHERE valid_to IS NULL
   AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
UNION ALL
SELECT 'concesiones', 'ventanas del mes barridas', mes,   -- al grano del mes: ver `0017` (g)
       ventanas_barridas::numeric,
       dias_del_mes::numeric,
       'dias del mes de concesion'
  FROM v_ventanas_barridas
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR mes >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR mes < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM') COLLATE "C")
-- --------------------------- compañera del comprador ausente (0019, P7)
-- `comprador sin fila en organo` cuenta sólo contratos CON `nif_organo`;
-- el contrato que no publica comprador quedaba sin fila aquí y sólo tenía
-- su cuota en `db/organos.py`. `v_metrica_concentracion_organo` y el eje
-- `dominio_politica` de `v_metrica_composicion` lo dejan fuera, así que
-- necesita compañera.
UNION ALL
SELECT 'contratos', 'contrato sin comprador', NULL,
       count(*) FILTER (WHERE nif_organo IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
-- --------------------------- el contrato sin fecha de publicación (0036, A8b)
-- La fila de (e): sin periodo, y siempre sobre todos los contratos vigentes.
-- Un `LEFT JOIN` a los anuncios distintos y no un `NOT EXISTS`: correlado,
-- PostgreSQL leería `v_anuncio_publicado` una vez por contrato (medido en
-- 5433, 2026-10-17: 570-650 ms frente a unos 10).
UNION ALL
SELECT 'contratos', 'contrato sin fecha de publicación', NULL,
       count(*) FILTER (WHERE f.documento_id IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes (sin anuncio en L0: fuera de todo periodo)'
  FROM v_adjudicacion a
  LEFT JOIN (SELECT DISTINCT documento_id FROM v_anuncio_publicado) AS f
         ON f.documento_id = a.documento_id
-- ------------------------------------------ la cola de trabajo (0021, O1)
-- Un día que agotó `MAXIMO_INTENTOS` queda en `dead_letter` y no se borra;
-- ésta es la cifra que lo hace visible, por libro. Denominador: todas las
-- filas de la fuente, sea cual sea su estado.
UNION ALL
SELECT 'concesiones', 'dias en dead_letter', NULL,
       count(*) FILTER (WHERE estado = 'dead_letter')::numeric,
       count(*)::numeric,
       'dias encolados de BDNS' || (SELECT marca FROM v_periodo)
  FROM cola_de_trabajo
 WHERE fuente = 'bdns'
   AND ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'contratos', 'dias en dead_letter', NULL,
       count(*) FILTER (WHERE estado = 'dead_letter')::numeric,
       count(*)::numeric,
       'dias encolados del BOE' || (SELECT marca FROM v_periodo)
  FROM cola_de_trabajo
 WHERE fuente = 'boe'
   AND ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
-- --------------------------------------------- lo retirado (0022, D6-3)
UNION ALL
SELECT 'concesiones', 'registros retirados', NULL,       -- dos brazos: ver (c) y (d)
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'registros de BDNS vistos alguna vez (cod_concesion distintos)' || (SELECT marca FROM v_periodo)
  FROM (SELECT vigente                                  -- sin periodo: el `GROUP BY` de `0022`
          FROM (SELECT cod_concesion, bool_or(valid_to IS NULL) AS vigente
                  FROM concesion GROUP BY cod_concesion) AS g
         WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
        UNION ALL
        SELECT vigente                                  -- con periodo: el `DISTINCT ON` de `dinero retirado`
          FROM (SELECT DISTINCT ON (cod_concesion) fecha_concesion,
                       bool_or(valid_to IS NULL) OVER (PARTITION BY cod_concesion) AS vigente
                  FROM concesion ORDER BY cod_concesion, valid_from DESC, version_id DESC) AS u
         WHERE NOT (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
           AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
           AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)) AS r
UNION ALL
SELECT 'concesiones', 'dinero retirado', NULL,        -- `0031` (S9f): desempate
       coalesce(sum(ayuda_equivalente) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente de la ultima version de cada registro visto' || (SELECT marca FROM v_periodo)
  FROM (SELECT DISTINCT ON (cod_concesion) ayuda_equivalente, fecha_concesion,
               bool_or(valid_to IS NULL) OVER (PARTITION BY cod_concesion) AS vigente
          FROM concesion ORDER BY cod_concesion, valid_from DESC, version_id DESC) AS u
 WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
UNION ALL
SELECT 'contratos', 'registros retirados', NULL,       -- `0029` (S9c): al grano de la clave
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'adjudicaciones del BOE vistas alguna vez (documento, lote y adjudicatario)' || (SELECT marca FROM v_periodo)
  FROM (SELECT bool_or(valid_to IS NULL) AS vigente
          FROM contrato
         WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
            OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                 WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                   AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
         GROUP BY documento_id, coalesce(lote, '-'),
                  clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)) AS r
UNION ALL
SELECT 'contratos', 'dinero retirado', NULL,           -- `0029` (S9c): al grano del lote; `0031` (S9f): desempate
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0)
       + (SELECT coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0)
            FROM v_adjudicacion
           WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
              OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                   WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                     AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))),
       'euros adjudicados vigentes una vez por lote, mas los de la ultima version de cada lote retirado'
       || (SELECT marca FROM v_periodo)
  FROM (SELECT bool_or(vigente) AS vigente, max(importe_adjudicacion) AS euros
          FROM (SELECT DISTINCT ON (documento_id, coalesce(lote, '-'),
                                    clave_adjudicatario(nif_adjudicatario, adjudicatario_raw))
                       documento_id, coalesce(lote, '-') AS lote, importe_adjudicacion,
                       bool_or(valid_to IS NULL) OVER (
                         PARTITION BY documento_id, coalesce(lote, '-'),
                                      clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)
                       ) AS vigente
                  FROM contrato
                 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
                 ORDER BY documento_id, coalesce(lote, '-'),
                          clave_adjudicatario(nif_adjudicatario, adjudicatario_raw),
                          valid_from DESC, version_id DESC) AS u
         GROUP BY documento_id, lote) AS l
-- ------------------------------------ el procedimiento (0026, S6b)
-- La compañera del NULO que `v_metrica_procedimiento` sirve como fila:
-- lotes sin código de procedimiento. En filas de `anuncios_l1/4` o
-- posterior, su anuncio no lo publicó; en las anteriores, ver `0026` (e).
UNION ALL
SELECT 'contratos', 'lote sin procedimiento', NULL,    -- `0029` (S9c): por lote
       count(*) FILTER (WHERE representa_al_lote AND procedimiento_codigo IS NULL)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
-- ------------------------------------------ la ruta de concesión (0027, P5b)
-- Dos brazos, ver (c) y (d): sin periodo, `v_ruta_convocatoria` como en `0032`;
-- con él, las concesiones del periodo reagrupadas por convocatoria y `nivel1`
-- después de filtrarlas, con la `clase` de `v_ruta_convocatoria`.
UNION ALL
SELECT 'concesiones', 'convocatoria sin ruta clasificada', NULL,
       count(*) FILTER (WHERE clase IS NULL)::numeric,
       count(*)::numeric,
       'convocatorias con concesiones vigentes' || (SELECT marca FROM v_periodo)
  FROM (SELECT clase
          FROM v_ruta_convocatoria
         WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
        UNION ALL
        SELECT r.clase
          FROM (SELECT id_convocatoria, nivel1
                  FROM v_concesion_rollup
                 WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
                 GROUP BY id_convocatoria, nivel1) AS g
          LEFT JOIN (SELECT DISTINCT id_convocatoria, clase FROM v_ruta_convocatoria) AS r
                 ON r.id_convocatoria = g.id_convocatoria
         WHERE NOT (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)) AS v
UNION ALL
SELECT 'concesiones', 'dinero de convocatoria sin ruta', NULL,
       coalesce(sum(euros) FILTER (WHERE clase IS NULL), 0),
       coalesce(sum(euros), 0),
       'euros de ayuda_equivalente vigentes' || (SELECT marca FROM v_periodo)
  FROM (SELECT clase, euros
          FROM v_ruta_convocatoria
         WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
        UNION ALL
        SELECT r.clase, g.euros
          FROM (SELECT id_convocatoria, nivel1, sum(ayuda_equivalente) AS euros
                  FROM v_concesion_rollup
                 WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
                 GROUP BY id_convocatoria, nivel1) AS g
          LEFT JOIN (SELECT DISTINCT id_convocatoria, clase FROM v_ruta_convocatoria) AS r
                 ON r.id_convocatoria = g.id_convocatoria
         WHERE NOT (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)) AS v
-- ----------------------------------------- el importe a 0,00 (0028, S9b)
-- Lotes vigentes adjudicados a 0,00 euros, lo que el BOE publica para
-- acuerdos marco, concesiones y servicios sin coste. Misma población que
-- 'lote sin procedimiento'.
UNION ALL
SELECT 'contratos', 'lote adjudicado en 0,00 euros', NULL,  -- `0029` (S9c): por lote
       count(*) FILTER (WHERE representa_al_lote AND importe_lote = 0)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
-- ------------------------------ varios adjudicatarios en un lote (0029, S9c)
-- Los lotes vigentes con más de un adjudicatario, y su dinero: el que
-- `v_metrica_concentracion_organo` sirve como `euros_compartidos` y deja
-- fuera de `euros_top1` y del HHI. Un lote compartido sin ninguna clave no
-- cuenta en el dinero compartido sino en 'dinero sin clave' (DS9c-5).
UNION ALL
SELECT 'contratos', 'lote con varios adjudicatarios', NULL,
       count(*) FILTER (WHERE representa_al_lote AND adjudicatarios_del_lote > 1)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
UNION ALL
SELECT 'contratos', 'dinero en lotes compartidos', NULL,
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                            AND adjudicatarios_del_lote > 1
                                            AND NOT lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote (un lote compartido sin ninguna clave cuenta en dinero sin clave)'
       || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date));
