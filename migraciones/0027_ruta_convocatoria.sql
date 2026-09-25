-- 0027_ruta_convocatoria.sql -- la ruta de concesión de cada convocatoria,
-- guardada por versión del clasificador y servida como horquilla (unidad P5b).
--
-- Diseño: `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`
-- (§1 medido, §3 DP5b-1..9, §4 criterios P5b-C1..C8). Propuesta aprobada por
-- el dueño el 2026-09-25: `2026-09-25-unidad-p5b-ruta-en-horquilla-propuesta.md`
-- (PROGRESS §35, decisiones 1 y 2). Es el paso 4 de
-- `postproceso/03-clasificacion.md`.
--
-- ## (a) La tabla: una fila por (convocatoria, versión)
--
-- `ruta_convocatoria` guarda lo que `regex-v1` (o una versión posterior) lee
-- en el título de cada convocatoria con concesiones vigentes: la clase, la
-- regla de la guía de P4 que la decidió (o `ninguna` si ninguna casa), el
-- método y la versión. La clave es `(id_convocatoria, version)` para que dos
-- versiones convivan (DP5b-1): la medida de `regex-v1` no se hereda, y una
-- versión nueva no pisa la anterior.
-- La CHECK de `clase` lleva los cuatro literales de
-- `boe_agent.dominio.ruta_concesion.CLASES`; el SQL no puede importar
-- Python, y `tests/db/test_ruta_convocatoria_texto.py` ata las dos listas.
-- `regla` no lleva CHECK de valores: una versión posterior puede traer
-- reglas nuevas. El título no se guarda: título y versión determinan la
-- fila, y el título está en `concesion`.
--
-- ## (b) Derivada, recomputable, nunca borrada
--
-- La escribe `python -m boe_agent.comandos.rutas` (`db/rutas.py`), que sólo
-- escribe las filas nuevas o cambiadas: una fila que no cambia no recibe ni
-- un `UPDATE`. La fila de una versión se reescribe en su sitio, como las
-- dimensiones derivadas (`entidad`, `convocante`), cuando cambia la
-- clasificación de su título vigente, `(clase, regla, metodo)`; un título
-- que cambia en la fuente y se clasifica igual no la toca. `clasificado_en`
-- dice cuándo cambió la clasificación por última vez, no cuándo se leyó el
-- título. Una convocatoria que se queda sin concesiones vigentes conserva
-- su fila: no se borra nada, y no se sirve porque las vistas parten de las
-- concesiones vigentes (DP5b-5).
--
-- ## (c) `v_ruta_convocatoria`: la versión servida, en un solo sitio
--
-- Una fila por (convocatoria, nivel1) con concesiones vigentes, leída de
-- `v_concesion_rollup` (sin `importe`), con su clase y su regla de la
-- versión SERVIDA, que es el literal `'regex-v1'` (DP5b-2). Una versión
-- nueva es una migración que re-crea esta vista pequeña con las mismas
-- columnas. `tests/db/test_ruta_convocatoria_texto.py` exige que el cuerpo
-- de la última migración que define esta vista lleve un solo literal
-- `version = '…'` y que sea `clasificador_ruta.VERSION`, así que cambiar la
-- versión en el código sin esa migración pone la suite en rojo. Sin fila
-- de esa versión, `clase` sale NULO: la convocatoria no desaparece
-- (DP5b-4). No hay tabla `convocatoria`: título y `nivel1` salen de las
-- concesiones vigentes. Una convocatoria en dos `nivel1` contaría una vez
-- en cada uno; en 5433, lectura sólo (2026-09-25), 0 de 1.135.
--
-- ## (d) `v_metrica_ruta`: la horquilla, nunca una cuota
--
-- Una fila por (versión, nivel1): convocatorias y euros (`ayuda_equivalente`)
-- de las convocatorias CON ruta, y por cada una de las cuatro clases su par
-- de convocatorias y euros, lado a lado. R5 (asignaciones a grupos
-- políticos) y R6 (un destinatario nombrado) salen además en su propio par,
-- los dos dentro de `concesion_directa`. Ningún porcentaje y ninguna cifra de
-- cobertura, como en `0019`: la vista empieza por `libro` y lo que deja fuera
-- lo cuenta `v_cobertura`. El dueño descartó la cuota única de concesión
-- directa (PROGRESS §35, decisión 2): en ESTADO, `sin_determinar` reúne
-- 170,3 M€ de 294,1 M€ (lectura sólo en 5433, 2026-09-25), y una cuota de
-- directas sería una cuota de la minoría del dinero que el título deja leer.
--
-- ## (e) Dos compañeras nuevas en `v_cobertura`
--
-- `convocatoria sin ruta clasificada` y `dinero de convocatoria sin ruta`:
-- lo que `v_metrica_ruta` deja fuera, en convocatorias y en euros. La vista
-- se re-crea entera con `CREATE OR REPLACE VIEW`: el cuerpo de la migración
-- anterior que la definía va aquí copiado carácter por carácter, y las dos
-- filas se añaden detrás. `tests/db/test_ruta_convocatoria_texto.py` busca
-- esa migración anterior al ejecutarse (la de mayor número antes de `0027`
-- que define la vista), sin nombrarla, y exige que el cuerpo de aquí, sin
-- comentarios, empiece carácter a carácter por el suyo, y que lo añadido
-- sean estas dos filas y nada más: dos `UNION ALL` y ninguna suma de
-- `importe`.
--
-- ## (f) Enero de 2025 en 5433, lectura sólo (2026-09-25)
--
-- 41.178 concesiones vigentes en 1.135 convocatorias; 0 con más de un título
-- vigente; 0 en más de un `nivel1`. Esta migración no está aplicada allí:
-- aplicarla, y correr `rutas`, es decisión del dueño.

CREATE TABLE ruta_convocatoria (
  id_convocatoria bigint      NOT NULL,
  version         text        NOT NULL,
  clase           text        NOT NULL,
  regla           text        NOT NULL,
  metodo          text        NOT NULL,
  clasificado_en  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ruta_convocatoria_pk PRIMARY KEY (id_convocatoria, version),
  CONSTRAINT ruta_convocatoria_clase_es_una_de_las_cuatro
    CHECK (clase IN ('concesion_directa', 'concurrencia_competitiva', 'convenio', 'sin_determinar')),
  CONSTRAINT ruta_convocatoria_version_no_vacia CHECK (version <> ''),
  CONSTRAINT ruta_convocatoria_regla_no_vacia CHECK (regla <> ''),
  CONSTRAINT ruta_convocatoria_metodo_no_vacio CHECK (metodo <> '')
);

CREATE VIEW v_ruta_convocatoria AS
SELECT c.id_convocatoria,
       c.nivel1,
       count(*)                 AS concesiones,
       sum(c.ayuda_equivalente) AS euros,
       r.clase,
       r.regla,
       r.version
  FROM v_concesion_rollup AS c
  LEFT JOIN ruta_convocatoria AS r
         ON r.id_convocatoria = c.id_convocatoria
        AND r.version = 'regex-v1'
 GROUP BY c.id_convocatoria, c.nivel1, r.clase, r.regla, r.version;

CREATE VIEW v_metrica_ruta AS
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
  FROM v_ruta_convocatoria
 WHERE clase IS NOT NULL
 GROUP BY version, nivel1;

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
  FROM v_ruta_convocatoria;
