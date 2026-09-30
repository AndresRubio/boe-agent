-- 0028_importe_cero.sql -- las adjudicaciones que el BOE publica a 0,00 euros
-- se guardan tal cual y se nombran en `v_cobertura` (unidad S9b).
--
-- Diseño: `docs/superpowers/specs/2026-09-30-unidad-s9b-importe-cero-design.md`
-- (§1 medido, §2.1 esta migración). Decisión del dueño, 2026-09-30: el
-- 0,00 se guarda como se publica.
--
-- ## (a) Lo medido
--
-- El dueño cargó enero y febrero de 2025 del BOE por la cola el 2026-09-30.
-- En doce días laborables todos los anuncios estaban guardados, pero un lote
-- a 0,00 euros rompía `contrato_importe_positivo` y el resto del día no se
-- proyectaba. El 0,00 es lo que el BOE publica, no un error del parser: en
-- L0 se lee "Valor de la oferta seleccionada: 0,00 euros". Parseados en
-- memoria los 1.764 anuncios guardados de los 48 días con edición (lectura
-- sólo, 2026-09-30): 1.238 formalizaciones, 1.648 contratos, 42 a 0,00 en
-- 19 anuncios (22 de ellos en `BOE-B-2025-105`), ninguno negativo, y
-- ninguna otra CHECK de la fuente rota por ningún contrato. Por tipo, 25
-- suministros y 17 servicios. 25 de los 42 vienen de anuncios que dicen
-- *acuerdo marco* (el dinero llega después, en los contratos basados en
-- él); el resto son concesiones de servicios (una cafetería, un restaurante
-- con máquinas expendedoras: los paga el usuario, no la administración) y
-- servicios sin coste (cuentas bancarias de un fondo de inversión). 0,00
-- quiere decir "el comprador no paga nada al adjudicar", y eso es un hecho
-- de la adjudicación.
--
-- ## (b) El comentario de `0010` queda superado
--
-- `0010` dice, sobre `contrato_importe_positivo`, que "un contrato
-- adjudicado en cero no es un dato, es el cuarto invariante". Se midió en un
-- solo día, 2025-01-15 (mínimo 4.526,60 euros). Dos meses dicen que es
-- falso. `0010` está aplicada y congelada, así que su comentario no se
-- toca: queda superado por éste.
--
-- ## (c) Por qué la guarda cambia de nombre
--
-- `contrato_importe_positivo` se retira y `contrato_importe_no_negativo` la
-- sustituye con `>= 0`. Una guarda que se llama "positivo" y admite el cero
-- es el defecto característico del proyecto: la guarda diciendo una cosa
-- mientras hace otra. Las dos cláusulas de `'NaN'` e `'Infinity'` se
-- quedan, por la razón que `0010` da (en el orden de `numeric`, NaN compara
-- como mayor que cualquier finito, así que un `>= 0` desnudo lo admite).
--
-- ## (d) Un invariante de cuarentena más
--
-- `contrato_cuarentena_invariante_conocido` se vuelve a añadir con el mismo
-- nombre y un valor más, `contrato_incoherente`: un lote que incumple una
-- CHECK de la fuente se cuarentena en vez de tirar su ventana (diseño
-- §2.2). El conjunto sigue cerrado.
--
-- ## (e) La compañera del cero en `v_cobertura`
--
-- 'lote adjudicado en 0,00 euros': lotes vigentes a cero sobre lotes
-- vigentes, sobre `v_adjudicacion`, la misma población que 'lote sin
-- procedimiento'. La vista se re-crea entera con `CREATE OR REPLACE VIEW`:
-- el cuerpo de `0027` va aquí copiado carácter por carácter y la fila se
-- añade detrás. `tests/db/test_importe_cero_texto.py` busca la migración
-- anterior que la definía, sin nombrarla, y exige que este cuerpo, sin
-- comentarios, empiece por el suyo y que lo añadido sea esta fila y nada
-- más. `metricas` y `ficha` la imprimen sin cambiar código: imprimen toda
-- compañera de `contratos`.
--
-- Ninguna otra vista se re-crea: `v_adjudicacion` sigue siendo de `0026`
-- y las dos métricas de `0025`, de `0025`. La unidad S9b no la aplica en
-- 5433: la aplica la primera orden que escribe allí después de fusionarla
-- (`proyeccion_boe`, DS9b-6), por encargo del dueño.

ALTER TABLE contrato
  DROP CONSTRAINT contrato_importe_positivo,
  ADD CONSTRAINT contrato_importe_no_negativo
    CHECK (importe_adjudicacion >= 0
       AND importe_adjudicacion <> 'NaN'
       AND importe_adjudicacion < 'Infinity');

ALTER TABLE contrato_cuarentena
  DROP CONSTRAINT contrato_cuarentena_invariante_conocido,
  ADD CONSTRAINT contrato_cuarentena_invariante_conocido
    CHECK (invariante IN ('xml_ilegible', 'sin_adjudicatarios', 'sin_importe', 'contrato_incoherente'));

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
  FROM v_adjudicacion
-- ------------------------------------------ la ruta de concesión (0027, P5b)
-- `v_metrica_ruta` sólo sirve las convocatorias con ruta de la versión
-- servida; estas dos filas cuentan las que no la tienen, en convocatorias y
-- en euros, sobre la misma población (`v_ruta_convocatoria`).
UNION ALL
SELECT 'concesiones', 'convocatoria sin ruta clasificada', NULL,
       count(*) FILTER (WHERE clase IS NULL)::numeric,
       count(*)::numeric,
       'convocatorias con concesiones vigentes'
  FROM v_ruta_convocatoria
UNION ALL
SELECT 'concesiones', 'dinero de convocatoria sin ruta', NULL,
       coalesce(sum(euros) FILTER (WHERE clase IS NULL), 0),
       coalesce(sum(euros), 0),
       'euros de ayuda_equivalente vigentes'
  FROM v_ruta_convocatoria
-- ----------------------------------------- el importe a 0,00 (0028, S9b)
-- Lotes vigentes adjudicados a 0,00 euros, lo que el BOE publica para
-- acuerdos marco, concesiones y servicios sin coste. Misma población que
-- 'lote sin procedimiento'.
UNION ALL
SELECT 'contratos', 'lote adjudicado en 0,00 euros', NULL,
       count(*) FILTER (WHERE importe_adjudicacion = 0)::numeric,
       count(*)::numeric,
       'lotes vigentes (filas vigentes de contrato)'
  FROM v_adjudicacion;
