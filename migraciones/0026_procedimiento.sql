-- 0026_procedimiento.sql -- el procedimiento de adjudicación y el tipo de
-- contrato en `contrato` (unidad S6b), y la mezcla de procedimientos que P7
-- imprimía como `no computable:`.
--
-- Diseño (aprobado por el dueño el 2026-09-25, `PROGRESS.md` §35, decisión 4):
-- `docs/superpowers/specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md`.
--
-- ## (a) De dónde salen, medido
--
-- Todo anuncio del BOE guardado trae un bloque `<analisis>`, hermano de
-- `<metadatos>` bajo `<documento>` y no parte de él, con `<tipo codigo>`
-- y `<procedimiento codigo>`; un procedimiento que la fuente no da se
-- escribe `<procedimiento codigo=""/>`. Dos poblaciones, y
-- ninguna cifra de una se presenta como de la otra:
--
--   5433, sólo lectura, 2026-09-25: los 18 anuncios del 2025-01-15.
--     Procedimiento: `1 Abierto` 15, `3 Negociado sin publicidad` 1, vacío 2.
--     Tipo: `2 Servicios` 11, `1 Suministros` 6, `3 Obras` 1.
--   La fixtura, 47 XML de `tests/fixtures/boe/anuncios/`: 29
--     formalizaciones producen 30 filas de `contrato`. Procedimiento por
--     fila: `1` 24, `3` 3, vacío 3. Tipo por fila: `2` 23, `1` 6, `3` 1.
--
-- Un día, dos códigos y el vacío son una anécdota, no un vocabulario.
--
-- ## (b) Por qué no son datos de la puja (decisión 16)
--
-- La decisión 16 guarda ganadores e importes finales y deja fuera lo que
-- describe a los licitadores: ofertas mayor y menor, recuento de ofertas y
-- de ofertas de pymes. El procedimiento y el tipo de contrato describen cómo
-- contrató el COMPRADOR: los publica el anuncio una vez, son los mismos para
-- todo licitador y se conocen antes de la primera oferta. La decisión 17 ya
-- nombra el procedimiento como la señal de competencia que le queda al BOE.
-- Los dos conjuntos cerrados de la decisión 16 (`Contrato._fields` y las
-- columnas de `contrato`) crecen en exactamente estos cuatro nombres, con
-- nota fechada en `specs/storage/00-decisions.md`.
--
-- ## (c) `NULL` o no vacío, y ninguna CHECK sobre el código
--
-- Cada columna lleva la regla I1 de `0007` en la forma de `0013`: `NULL`
-- es legítimo; `''` no quiere decir nada. En una fila escrita por
-- `anuncios_l1/4` o posterior, `NULL` quiere decir "la fuente no dio
-- código"; en una escrita antes, sólo que aquel parser no leía
-- `<analisis>` (ver (e)). El parser convierte `codigo=""` en `NULL`.
-- **No hay CHECK sobre qué códigos existen**: con 18 anuncios de un día
-- a la vista, cerrar el conjunto en un fichero que se congela al aplicarse
-- sería la apuesta que `0013` (c) ya rechazó. Se guardan el código y el
-- texto tal cual, sin mapear (decisión 4 del dueño).
--
-- ## (d) El grano: el procedimiento es del anuncio, la fila es del lote
--
-- `contrato` lleva una fila por lote y adjudicatario, y el procedimiento se
-- repite en cada lote de un mismo anuncio. Quien lo agregue cuenta `lotes` y
-- `anuncios` (`count(DISTINCT documento_id)`), nunca "contratos".
--
-- ## (e) Lo que cuesta
--
-- `PARSER_VERSION` pasa a `anuncios_l1/4` y `fila_hash` cubre las cuatro
-- columnas, así que la próxima proyección vuelve a versionar cada contrato
-- vigente (7 en 5433 hoy). `proyeccion_boe` los cuenta como `reparseados`,
-- no como corregidos: los bytes de L0 no han cambiado. Aplicar este fichero
-- en 5433 es decisión del dueño.
--
-- Las filas escritas antes de `anuncios_l1/4` se quedan con las cuatro
-- columnas a `NULL` hasta que `proyeccion_boe` re-proyecte su día, y esa
-- pasada tiene que seguir a la aplicación. Hasta entonces esos `NULL` no
-- dicen nada de la fuente: en 5433, 'lote sin procedimiento' (g) leería
-- 7/7 y la fila NULA de `v_metrica_procedimiento` (h) se llevaría los
-- 2.491.588,51 € enteros.

ALTER TABLE contrato
  ADD COLUMN procedimiento_codigo text,   -- `<analisis>/<procedimiento codigo>`
  ADD COLUMN procedimiento_raw    text,   -- su texto, tal cual se publicó
  ADD COLUMN tipo_contrato_codigo text,   -- `<analisis>/<tipo codigo>`
  ADD COLUMN tipo_contrato_raw    text;   -- su texto, tal cual se publicó

ALTER TABLE contrato
  ADD CONSTRAINT contrato_procedimiento_codigo_no_vacio
    CHECK (procedimiento_codigo IS NULL OR procedimiento_codigo <> ''),
  ADD CONSTRAINT contrato_procedimiento_raw_no_vacio
    CHECK (procedimiento_raw IS NULL OR procedimiento_raw <> ''),
  ADD CONSTRAINT contrato_tipo_contrato_codigo_no_vacio
    CHECK (tipo_contrato_codigo IS NULL OR tipo_contrato_codigo <> ''),
  ADD CONSTRAINT contrato_tipo_contrato_raw_no_vacio
    CHECK (tipo_contrato_raw IS NULL OR tipo_contrato_raw <> '');

-- ## (f) Las tres vistas: `v_adjudicacion` lleva las cuatro columnas
--
-- `v_adjudicacion` es la superficie de servicio del BOE (`0014`) y la única
-- definición del predicado de la máscara (`adjudicatario_sin_clave`). Se
-- re-crea con su cuerpo de `0014` carácter por carácter y las cuatro
-- columnas nuevas AL FINAL, que es lo único que `CREATE OR REPLACE VIEW`
-- permite añadir: `v_cobertura` y las métricas dependen de ella por
-- posición de columna. `tests/db/test_procedimiento_texto.py` lo ata.

CREATE OR REPLACE VIEW v_adjudicacion AS
SELECT k.documento_id,
       k.lote,
       k.adjudicatario_raw,
       k.nif_adjudicatario,
       (k.nif_adjudicatario IS NULL
        OR k.nif_adjudicatario LIKE '%*%')  AS adjudicatario_sin_clave,
       k.importe_adjudicacion,
       k.nif_organo,
       k.organo_raw,
       k.nuts_organo,
       k.departamento_codigo,
       k.departamento_raw,
       o.dominio_politica,                  -- NULL = sin fila en `organo`; 0 = sin mapear
       k.procedimiento_codigo,              -- `0026` (S6b): del anuncio, repetido en cada lote
       k.procedimiento_raw,
       k.tipo_contrato_codigo,
       k.tipo_contrato_raw
FROM contrato AS k
LEFT JOIN organo AS o ON o.nif_organo = k.nif_organo
WHERE k.valid_to IS NULL;

-- ## (g) `v_cobertura`: una fila más, detrás
--
-- El cuerpo de `0023` carácter por carácter y una fila al final, como hicieron
-- `0021` y `0022`: 'lote sin procedimiento', por lotes vigentes. Su población
-- es la de 'contrato sin comprador' ("contratos vigentes"), dicha con el
-- nombre de su grano, que es el lote (diseño §7).
--
-- Y cambia UNA expresión del cuerpo de `0023`, dos veces: la fila
-- `contratos · cuarentena` cuenta anuncios pendientes, cada `(ventana,
-- documento_id)` una vez, y no filas. `contrato_cuarentena_grano` lleva
-- `parser_version`, así que un anuncio que dos versiones del parser no
-- entienden tiene dos filas pendientes; las dos se conservan (son la
-- historia), pero su población se llama "anuncios del BOE intentados" y
-- contarlas como dos anuncios la inflaba: 2/30 donde se intentaron 29
-- (§7 del diseño; decisión del controlador del 2026-09-25: se arregla en
-- lo que se informa, no en los datos).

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
  FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
               p.ventana, p.registros, p.registros_descartados
          FROM l0_paginas p
          JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                       fuente, endpoint, ventana, page_size
                  FROM l0_paginas
                 ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
               USING (fuente, endpoint, ventana, page_size)
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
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
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0 GROUP BY ventana
-- ------------------------------------------------------------------ contratos
UNION ALL
SELECT 'contratos', 'cuarentena', NULL,
       (SELECT count(DISTINCT (ventana, documento_id)) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,
       ((SELECT count(DISTINCT documento_id) FROM contrato WHERE valid_to IS NULL)
        + (SELECT count(DISTINCT (ventana, documento_id)) FROM contrato_cuarentena WHERE resuelta_en IS NULL))::numeric,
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
  FROM v_ventanas_barridas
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
       'contratos vigentes'
  FROM v_adjudicacion
-- ------------------------------------------ la cola de trabajo (0021, O1)
-- Un día que agotó `MAXIMO_INTENTOS` queda en `dead_letter` y no se borra;
-- ésta es la cifra que lo hace visible, por libro. Denominador: todas las
-- filas de la fuente, sea cual sea su estado.
UNION ALL
SELECT 'concesiones', 'dias en dead_letter', NULL,
       count(*) FILTER (WHERE estado = 'dead_letter')::numeric,
       count(*)::numeric,
       'dias encolados de BDNS'
  FROM cola_de_trabajo WHERE fuente = 'bdns'
UNION ALL
SELECT 'contratos', 'dias en dead_letter', NULL,
       count(*) FILTER (WHERE estado = 'dead_letter')::numeric,
       count(*)::numeric,
       'dias encolados del BOE'
  FROM cola_de_trabajo WHERE fuente = 'boe'
-- --------------------------------------------- lo retirado (0022, D6-3)
UNION ALL
SELECT 'concesiones', 'registros retirados', NULL,
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'registros de BDNS vistos alguna vez (cod_concesion distintos)'
  FROM (SELECT cod_concesion, bool_or(valid_to IS NULL) AS vigente
          FROM concesion GROUP BY cod_concesion) AS r
UNION ALL
SELECT 'concesiones', 'dinero retirado', NULL,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente de la ultima version de cada registro visto'
  FROM (SELECT DISTINCT ON (cod_concesion) ayuda_equivalente,
               bool_or(valid_to IS NULL) OVER (PARTITION BY cod_concesion) AS vigente
          FROM concesion ORDER BY cod_concesion, valid_from DESC) AS u
UNION ALL
SELECT 'contratos', 'registros retirados', NULL,
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'adjudicaciones del BOE vistas alguna vez (documento y lote distintos)'
  FROM (SELECT documento_id, coalesce(lote, '-') AS lote, bool_or(valid_to IS NULL) AS vigente
          FROM contrato GROUP BY documento_id, coalesce(lote, '-')) AS r
UNION ALL
SELECT 'contratos', 'dinero retirado', NULL,
       coalesce(sum(importe_adjudicacion) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(importe_adjudicacion), 0),
       'euros de importe_adjudicacion de la ultima version de cada adjudicacion vista'
  FROM (SELECT DISTINCT ON (documento_id, coalesce(lote, '-')) importe_adjudicacion,
               bool_or(valid_to IS NULL) OVER (PARTITION BY documento_id, coalesce(lote, '-')) AS vigente
          FROM contrato ORDER BY documento_id, coalesce(lote, '-'), valid_from DESC) AS u
-- ------------------------------------ el procedimiento (0026, S6b)
-- La compañera del NULO que `v_metrica_procedimiento` sirve como fila:
-- lotes sin código de procedimiento. En filas de `anuncios_l1/4` o
-- posterior, su anuncio no lo publicó; en las anteriores, ver (e).
UNION ALL
SELECT 'contratos', 'lote sin procedimiento', NULL,
       count(*) FILTER (WHERE procedimiento_codigo IS NULL)::numeric,
       count(*)::numeric,
       'lotes vigentes (filas vigentes de contrato)'
  FROM v_adjudicacion;

-- ## (h) `v_metrica_procedimiento`, en la disciplina de `0019`
--
-- `libro` primero; una fila por `procedimiento_codigo`, y la fila NULA
-- también (en filas de `anuncios_l1/4` o posterior, la fuente no dio
-- código; en las anteriores, ver (e); su compañera es la fila (g)); los
-- textos publicados bajo cada código, todos, sin elegir uno; `anuncios` y
-- `lotes` como recuentos, nunca "contratos"; `euros` y `euros_sin_clave`
-- (el dinero de lotes cuyo adjudicatario no tiene clave, que el predicado de
-- `v_adjudicacion` define). Ninguna cuota ni porcentaje: la mezcla se lee
-- como pares contra la suma de la columna, y las filas la particionan. Para
-- `anuncios` eso sólo vale mientras todos los lotes de un anuncio lleven el
-- mismo código: lo garantiza el parser, no lo impone la base. Ninguna
-- cifra de cobertura propia (`tests/db/test_procedimiento_texto.py`).
-- Agrupa por el código y no por el texto: el texto es verbatim y puede
-- variar para un mismo código.

CREATE VIEW v_metrica_procedimiento AS
SELECT 'contratos'::text AS libro,
       procedimiento_codigo,
       string_agg(DISTINCT procedimiento_raw, ' | ' ORDER BY procedimiento_raw)
                                                          AS procedimientos_raw,
       count(DISTINCT documento_id)                       AS anuncios,
       count(*)                                           AS lotes,
       sum(importe_adjudicacion)                          AS euros,
       coalesce(sum(importe_adjudicacion) FILTER (WHERE adjudicatario_sin_clave), 0)
                                                          AS euros_sin_clave
  FROM v_adjudicacion
 GROUP BY procedimiento_codigo;
