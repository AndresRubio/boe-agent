-- 0021_cola_de_trabajo.sql -- la cola de trabajo de la decisión 21
-- (`ingestion/09-orquestacion.md`): una tabla, `cola_de_trabajo (fuente,
-- ventana)`, y dos filas de `v_cobertura` que cuentan los días que agotaron
-- sus intentos.
--
-- Diseño: `docs/superpowers/specs/2026-09-23-unidad-o1-cola-design.md`
-- (§2.1, §3, §4, decisiones DO1-1..DO1-6).
--
-- ## (a) Por qué una cola
--
-- Tres de las cuatro propiedades que la decisión 21 pedía ya las da el día
-- sin cola: es idempotente (`barrido.barrer` sondea y re-pagina sólo si no
-- cuadra), deja punto de control (`conteos_dia`, `observaciones_boe`) y se
-- reanuda dentro de un mega-día (`paginas_redactadas.reanudacion_almacenada`).
-- Lo que falta es la cuarta: **reintentar un día por su cuenta y dejar
-- constancia de los reintentos**. Hoy un día fallido se escribe `fallo` en
-- el libro, el rango sale con 1 y el siguiente intento es una persona
-- relanzando el rango: sin espera creciente, sin cuenta de intentos, sin
-- `dead_letter` y sin nada que diga que un día está EN CURSO -- un proceso
-- que muere a mitad de día deja páginas confirmadas en L0 y ninguna fila en
-- ninguna parte. Esta tabla es esa fila: un cerrojo (`en_curso` con su
-- `reclamada_en`, que el arrendamiento de `db/cola.py` caduca) y un
-- contador (`intentos`, `disponible_en`, `ultimo_error`). Un día que agota
-- sus intentos queda en `dead_letter` y SE VE -- en `v_cobertura`, abajo --,
-- nunca se descarta en silencio.
--
-- ## (b) Por qué `ventana` y no `dia date`
--
-- La spec la llama `work_item (fuente, dia)`. Todo libro de la casa guarda
-- el día como texto ISO en una columna llamada `ventana` (`l0_paginas`,
-- `l0_documentos`, `conteos_dia`, `observaciones_boe`), y la CHECK de abajo
-- es la misma de forma que la de `observaciones_boe_ventana_es_fecha_iso`:
-- comprueba la FORMA, no que la fecha exista -- quien fabrica la fecha es
-- `date`, no una cadena montada a mano, y una segunda definición de "fecha
-- válida" en SQL divergiría de la de `date.fromisoformat` (DO1-1). El
-- conjunto de `fuente` es cerrado, `{'bdns', 'boe'}`: `bdns_convocatorias`
-- no tiene ingesta, y un tercer valor es una migración nueva (DO1-2).
--
-- ## (c) Por qué no hay `ultima_pagina`
--
-- La spec la nombra como punto de reanudación. Ya existe sin columna: se
-- deriva de `l0_paginas` -- prefijo contiguo desde la página 0, un solo
-- `page_size`, un solo `total_elements` -- y `bdns.recorrer_dia` lo verifica
-- con una página de control. Una columna aquí sería una segunda afirmación
-- sobre el mismo hecho, y las dos copias divergen el día en que una se
-- escribe y la otra no (DO1-3; la spec 09 lleva la enmienda fechada).
--
-- ## (d) Por qué esta tabla se actualiza en su sitio, y ninguna otra
--
-- La regla de la casa es sólo-añadir: nada se borra, lo versionado lleva
-- `valid_from`/`valid_to`. Esta tabla es la excepción, y la única: una fila
-- de la cola no es un registro de lo que la fuente publicó, es un cerrojo
-- y un contador. Es derivada y recomputable -- cualquier fila se puede
-- tirar y volver a crear desde un rango, y lo que el día vale lo dicen los
-- libros, no la cola --, así que no se versiona y `db/cola.py` la reescribe
-- en su sitio al reclamar, completar y fallar. Lo que sí hereda de la
-- regla: **una fila no se borra nunca**. Un día muerto se queda en
-- `dead_letter`, que es de donde lo cuenta `v_cobertura`; la única salida
-- es `encolar(..., reabrir=True)`, explícita. Esta migración sólo crea: ni
-- borra, ni vacía, ni reescribe (`tests/db/test_cola_texto.py`).
--
-- ## (e) Las restricciones
--
-- La clave `(fuente, ventana)` rechaza el mismo día encolado dos veces. Los
-- cinco estados son los de la spec (DO1-4). `en_curso ⇔ reclamada_en` en
-- las dos direcciones: un reclamo sin hora no caducaría nunca, y una hora
-- sin reclamo sería un cerrojo que nadie tiene. `reclamada_en` existe
-- aparte de `actualizado_en` porque el arrendamiento necesita la hora del
-- reclamo y `actualizado_en` se mueve en cada escritura. El índice parcial
-- cubre sólo lo que `reclamar` puede devolver (`pendiente`, `fallido`, y
-- `en_curso` caducado); `hecho` y `dead_letter` no lo engordan. La cola
-- empieza vacía: nada se rellena desde `conteos_dia` (DO1-5).
--
-- ## (f) Por qué `v_cobertura` se re-crea aquí
--
-- Por lo mismo que en `0016`, `0017` y `0020`: la cola de fallos es una
-- compañera de cada libro, no un informe aparte (DO1-6), y `CREATE OR
-- REPLACE VIEW` no admite añadir una rama a un `UNION ALL`. El cuerpo de
-- abajo es el de `0020` carácter por carácter, comentarios incluidos,
-- seguido de dos `UNION ALL`, uno por libro:
--
--   'dias en dead_letter' (concesiones) -- filas de BDNS en `dead_letter` /
--     todas las filas de BDNS, sea cual sea su estado. Población `dias
--     encolados de BDNS`.
--   'dias en dead_letter' (contratos) -- lo mismo para `boe`. Población
--     `dias encolados del BOE`.
--
-- Sin `GROUP BY`: con la cola vacía cada fila sale como 0/0, una fila y no
-- una ausencia. Los dos libros nunca se suman. Ningún porcentaje.

CREATE TABLE cola_de_trabajo (
  fuente          text        NOT NULL,
  ventana         text        NOT NULL,
  estado          text        NOT NULL DEFAULT 'pendiente',
  intentos        integer     NOT NULL DEFAULT 0,
  ultimo_error    text,
  disponible_en   timestamptz NOT NULL DEFAULT now(),
  reclamada_en    timestamptz,
  actualizado_en  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (fuente, ventana),
  CONSTRAINT cola_de_trabajo_fuente_en_el_conjunto_cerrado
    CHECK (fuente IN ('bdns', 'boe')),
  CONSTRAINT cola_de_trabajo_estado_en_el_conjunto_cerrado
    CHECK (estado IN ('pendiente', 'en_curso', 'hecho', 'fallido', 'dead_letter')),
  CONSTRAINT cola_de_trabajo_ventana_es_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),
  CONSTRAINT cola_de_trabajo_intentos_no_negativos CHECK (intentos >= 0),
  CONSTRAINT cola_de_trabajo_error_no_vacio
    CHECK (ultimo_error IS NULL OR length(ultimo_error) > 0),
  CONSTRAINT cola_de_trabajo_en_curso_lleva_reclamada_en
    CHECK ((estado = 'en_curso') = (reclamada_en IS NOT NULL))
);

CREATE INDEX cola_de_trabajo_reclamable_idx
  ON cola_de_trabajo (fuente, disponible_en)
  WHERE estado IN ('pendiente', 'fallido', 'en_curso');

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
  FROM cola_de_trabajo WHERE fuente = 'boe';
