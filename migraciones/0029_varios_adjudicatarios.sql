-- 0029_varios_adjudicatarios.sql -- un lote puede tener varios adjudicatarios,
-- y cada uno es su propio contrato vigente; el dinero del lote cuenta una
-- vez (unidad S9c).
--
-- Diseño: `docs/superpowers/specs/2026-10-01-unidad-s9c-varios-adjudicatarios-design.md`
-- (§1 medido, §2.1 el grano, §2.2 el dinero, §6 las decisiones).
--
-- ## (a) Lo medido
--
-- Medido en 5433 después de la reproyección de enero y febrero de 2025 de
-- S9b (2026-09-30/10-01, sólo lectura): el parser sacó 1.648 contratos y
-- quedaban 1.542 vigentes, **106 adjudicatarios perdidos**. 20 lotes de 4
-- anuncios tienen varios adjudicatarios, 126 filas: `BOE-B-2025-6071` (6
-- lotes, 72), `BOE-B-2025-2696` (5 lotes, 35), `BOE-B-2025-105` (8 lotes,
-- 17, todos a 0,00) y `BOE-B-2025-1075` (1 lote, 2). De 220 versiones
-- cerradas, **213 las cerró otro adjudicatario del mismo lote** (el baile de
-- las dos corridas del 2026-09-30) y 7 el mismo adjudicatario (el reparseo
-- de S6b, legítimo). En cada anuncio el número de campos `Nombre` del bloque
-- de adjudicatarios es el de adjudicatarios parseados: el parser no pierde
-- ninguno, así que 106 es exacto. 87 adjudicatarios llevan el NIF
-- enmascarado (`****1234*`) y ningún lote repite máscara. La clave de (d)
-- es única sobre los 1.648 contratos parseados.
--
-- ## (b) El comentario de `0010` sobre el grano queda superado
--
-- `0010` declara "un solo contrato vigente por documento y lote"
-- (`contrato_vigente_unico` sobre `(documento_id, coalesce(lote, '-'))`).
-- Con varios adjudicatarios en un lote, cada uno cerraba al anterior y sólo
-- quedaba vigente el último, y **cada reproyección los volvía a cambiar de
-- sitio**. `0010` está aplicada y congelada, así que su comentario no se
-- toca: queda superado por éste. Su razón para el `coalesce` sigue en pie.
--
-- ## (c) Las decisiones del dueño
--
-- - **DS9c-1** (2026-09-30): el grano es `(documento_id, lote, clave del
--   adjudicatario)`, y la clave es el NIF y, si no lo hay, el nombre.
-- - **DS9c-4** (2026-10-01): un NIF enmascarado no es un NIF; la clave cae al
--   nombre. Dos personas distintas pueden compartir máscara.
-- - **DS9c-5** (2026-10-01): un lote compartido cuyos adjudicatarios no
--   tienen ninguno clave cuenta como `sin clave`, no como compartido. Lo
--   aplican `v_adjudicacion.lote_sin_clave` y la partición del dinero de
--   (g), abajo: `euros_sin_clave` de `v_metrica_concentracion_organo` y de
--   `v_metrica_procedimiento`, y las filas 'dinero sin clave' y 'dinero en
--   lotes compartidos' de `v_cobertura`.
-- - **DS9c-2** (2026-10-01): el dinero de un lote compartido cuenta una vez,
--   por su mayor importe publicado; ninguna cifra por adjudicatario lo suma.
--   Lo aplican las vistas de abajo, (e) a (j).
-- - **DS9c-3** (2026-09-30): las 213 versiones falsas de 5433 se borran,
--   pero **no aquí**: una migración nunca borra. Es una transacción aparte,
--   impresa antes de confirmar, después de fusionar (diseño §2.3).
--
-- ## (d) La clave, definida una vez
--
-- `clave_adjudicatario(nif, nombre)`: el nombre cuando el NIF falta o lleva
-- la máscara, y `upper(nif)` si no (`upper` porque la fuente varía la caja,
-- `0025` §(b)). `IMMUTABLE` porque va en la expresión de un índice. La
-- llaman el índice, `db/contratos.py` y las vistas; quien ordene por ella lo
-- hace con `COLLATE "C"`. Que nadie la copie: dos definiciones de quién es
-- el mismo adjudicatario discreparían en silencio.
--
-- El índice nuevo no puede fallar sobre los datos de hoy: su clave es más
-- ancha que la vieja, así que lo que no chocaba antes tampoco choca ahora.

CREATE FUNCTION clave_adjudicatario(nif text, nombre text)
RETURNS text
LANGUAGE sql IMMUTABLE
AS $$
  SELECT CASE WHEN nif IS NULL OR nif LIKE '%*%' THEN nombre ELSE upper(nif) END
$$;

DROP INDEX contrato_vigente_unico;

CREATE UNIQUE INDEX contrato_vigente_unico
  ON contrato (documento_id, coalesce(lote, '-'),
               clave_adjudicatario(nif_adjudicatario, adjudicatario_raw))
  WHERE valid_to IS NULL;

-- ---------------------------------------------------------------------------
-- Las vistas: el dinero de un lote compartido cuenta una vez (diseño §2.2).
-- ---------------------------------------------------------------------------
--
-- ## (e) Lo medido, y la decisión del dueño (DS9c-2)
--
-- En estos acuerdos marco cada lote lleva un contrato numerado por
-- adjudicatario, y el BOE imprime un "Valor de la oferta seleccionada" por
-- contrato. En 19 de los 20 lotes de varios adjudicatarios imprime **la
-- misma cifra en todos**: el techo del acuerdo para el lote, que comparten
-- (lote 10 de 6071: 26 adjudicatarios a 190.000.000 cada uno). Sumado por
-- adjudicatario, 6071 y 2696 darían 9.090 millones; una vez por lote, 680.
-- DS9c-2 (2026-10-01): el dinero de un lote compartido cuenta una vez, por
-- su mayor importe publicado, y ninguna cifra por adjudicatario lo suma.
--
-- ## (f) `v_adjudicacion`: cinco columnas al final
--
-- Su cuerpo de `0026`, entero, pasa a ser la subconsulta `a`, y fuera van
-- las columnas nuevas, detrás de las que había (`CREATE OR REPLACE VIEW`
-- sólo admite eso; las que dependen de ella leen por posición):
--
--   * `adjudicatarios_del_lote`: filas vigentes del mismo
--     `(documento_id, coalesce(lote, '-'))`;
--   * `importe_lote`: el mayor importe de las filas vigentes del lote, en
--     todas sus filas;
--   * `representa_al_lote`: verdadero en una sola fila por lote, la de la
--     `clave_adjudicatario` más baja en `COLLATE "C"` (la clave es única en
--     el lote por `contrato_vigente_unico`, así que no hay empate);
--   * `lote_sin_clave`: ninguno de los adjudicatarios vigentes del lote
--     tiene clave (`adjudicatario_sin_clave` en todas sus filas);
--   * `importe_propio`: el importe de la fila si el lote tiene un solo
--     adjudicatario, y NULO si no.
--
-- Por qué la subconsulta: `lote_sin_clave` necesita el predicado de la
-- máscara, y `v_adjudicacion` es su definición ÚNICA
-- (`tests/dominio/test_mascara.py`). Fuera de `a` se lee la columna
-- `a.adjudicatario_sin_clave`; repetir el `LIKE` haría dos copias que se
-- comportan igual hasta el día en que divergen.
--
-- Las ventanas se calculan sobre todas las filas vigentes, antes del
-- `WHERE` de quien lee la vista: filtrar por un NIF no le quita al lote
-- sus otros adjudicatarios. Cada lectura de la vista calcula ventanas sobre
-- todo `contrato` vigente (1.648 contratos parseados en 5433, diseño §1;
-- a vigilar en el backfill entero).
--
-- **La regla.** `importe_lote` sólo se suma bajo `representa_al_lote`, y
-- sólo en agrupaciones y filtros constantes en el lote (columnas del
-- anuncio: órgano, procedimiento, dominio), nunca bajo un filtro por
-- adjudicatario. La única excepción es (h), `euros_compartidos` de
-- `v_metrica_solapamiento`, que es por NIF a propósito.
--
-- ## (g) La partición del dinero de contratos (DS9c-2, DS9c-5)
--
-- Cada lote cae en una sola parte:
--
--   * total       = `sum(importe_lote) FILTER (WHERE representa_al_lote)`;
--   * sin clave   = lo mismo `AND lote_sin_clave`: los lotes de un
--                   adjudicatario sin clave y los compartidos en los que
--                   **ninguno** tiene clave (DS9c-5);
--   * compartidos = lo mismo `AND adjudicatarios_del_lote > 1 AND NOT
--                   lote_sin_clave`;
--   * propio con clave = `sum(importe_propio) FILTER (WHERE NOT
--                   adjudicatario_sin_clave)`.
--
-- propio + sin clave + compartidos = total. "Compartido" se escribe
-- `adjudicatarios_del_lote > 1` y nunca como el nulo de `importe_propio`:
-- un `FILTER` sobre un nulo es la forma de una cifra de cobertura, y las
-- métricas no las definen (`tests/db/test_metricas_texto.py`).
--
-- ## (h) Dónde se aplica
--
--   * `v_metrica_composicion`, rama de contratos: `euros` = total.
--   * `v_metrica_concentracion_organo`: `euros` = total y `euros_sin_clave`
--     = sin clave, por órgano, de una subconsulta por lote (`l`); el reparto
--     por adjudicatario (`euros_top1`, `hhi`, `con_clave`) sale del dinero
--     propio con clave; y detrás, `euros_compartidos`. `adjudicatarios`
--     cuenta los adjudicatarios con clave, también los que sólo tienen
--     lotes compartidos (su propio es 0). Así `top1 = euros_top1 / euros`
--     lleva el dinero compartido en el denominador, y el HHI es sólo sobre
--     el dinero propio; las dos cosas van dichas también encima de la vista.
--   * `v_metrica_solapamiento`: `euros_contratos` es el dinero propio del
--     NIF (0 si sólo tiene lotes compartidos); detrás, `euros_compartidos`:
--     sus lotes compartidos, cada uno por su `importe_lote` una vez. Por
--     NIF: sumar esa columna entre NIF cuenta un lote tantas veces como
--     adjudicatarios con clave tenga.
--   * `v_metrica_procedimiento`: `euros` = total, `euros_sin_clave` = sin
--     clave, y `lotes` = `count(*) FILTER (WHERE representa_al_lote)`, que
--     cuenta también el anuncio sin lotes (es un lote).
--
-- Los lectores en Python (`organos`, `ficha`, `metricas`) los cambia la
-- tarea 4 de S9c; esta migración no toca código: crea la función de la clave,
-- cambia el índice y las vistas.
--
-- ## (i) `v_cobertura`
--
-- El cuerpo de `0028` fila a fila, con estos cambios y ninguno más
-- (`tests/db/test_varios_adjudicatarios_texto.py` lo ata):
--
--   * 'dinero sin clave': numerador, sin clave; denominador, total;
--     población "euros adjudicados vigentes, una vez por lote";
--   * 'registros retirados' (contratos): al grano de la clave, las claves
--     sin versión vigente sobre las claves vistas alguna vez; población
--     "adjudicaciones del BOE vistas alguna vez (documento, lote y
--     adjudicatario)";
--   * 'dinero retirado' (contratos): al grano del lote (DS9c-9). Un lote
--     está retirado sólo cuando ninguna de sus claves es vigente, y vale el
--     mayor importe de las últimas versiones de sus claves; numerador, el
--     dinero de los lotes retirados; denominador, total + ese numerador.
--     **Retirar a un adjudicatario de un lote vivo no retira dinero**;
--   * 'lote sin procedimiento' y 'lote adjudicado en 0,00 euros': por lote
--     (`representa_al_lote`; el cero, `importe_lote = 0`), población "lotes
--     vigentes".
--
-- Las filas por contrato vigente ('adjudicatario sin clave', 'comprador sin
-- fila en organo', 'contrato sin comprador') siguen por fila: cada
-- adjudicatario de un lote marco tiene su propio contrato. Y detrás, dos
-- filas: 'lote con varios adjudicatarios' (lotes compartidos sobre lotes) y
-- 'dinero en lotes compartidos' (compartidos sobre total).
--
-- `0026`, `0027` y `0028` sólo extendían `v_cobertura`; ésta cambia cinco
-- filas, y re-crea vistas que `0025` y `0026` definían: por eso las
-- ataduras de texto de `0025`, `0026` y `0028` dicen ahora "hasta `0029`".

CREATE OR REPLACE VIEW v_adjudicacion AS
SELECT a.*,
       count(*) OVER lote AS adjudicatarios_del_lote,
       max(a.importe_adjudicacion) OVER lote AS importe_lote,
       row_number() OVER (lote ORDER BY clave_adjudicatario(a.nif_adjudicatario,
                                                            a.adjudicatario_raw) COLLATE "C") = 1
                                            AS representa_al_lote,
       bool_and(a.adjudicatario_sin_clave) OVER lote AS lote_sin_clave,
       CASE WHEN count(*) OVER lote = 1 THEN a.importe_adjudicacion END AS importe_propio
FROM (SELECT k.documento_id,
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
      WHERE k.valid_to IS NULL) AS a
WINDOW lote AS (PARTITION BY a.documento_id, coalesce(a.lote, '-'));

-- ## (j) Las cuatro métricas, en la disciplina de `0019`
--
-- Cada una es el cuerpo de su última definición (`0019`, `0025`, `0026`) con
-- los cambios de (h) y nada más; `libro` sigue primero, y ninguna define una
-- cifra de cobertura.

CREATE OR REPLACE VIEW v_metrica_composicion AS
SELECT 'concesiones'::text AS libro,
       'tipo_entidad'::text AS eje,
       coalesce(e.tipo_entidad, '(nulo)') AS valor,
       count(*)                 AS filas,
       sum(r.ayuda_equivalente) AS euros
  FROM v_concesion_rollup AS r
  JOIN entidad AS e ON e.nif = r.nif_beneficiario
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'nivel1', coalesce(nivel1, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
 GROUP BY 3
UNION ALL
SELECT 'concesiones', 'instrumento', coalesce(instrumento::text, '(nulo)'),
       count(*), sum(ayuda_equivalente)
  FROM v_concesion_rollup
 GROUP BY 3
UNION ALL
SELECT 'contratos', 'dominio_politica', dominio_politica::text,
       count(*), sum(importe_lote) FILTER (WHERE representa_al_lote)
  FROM v_adjudicacion
 WHERE dominio_politica IS NOT NULL
 GROUP BY 3;

-- `top1 = euros_top1 / euros` lleva en el denominador el dinero de los
-- lotes compartidos, que no es de ningún adjudicatario; el HHI es sólo
-- sobre el dinero propio con clave (`con_clave`). `euros_compartidos`, al
-- final, es la parte del denominador que ningún adjudicatario reparte.
CREATE OR REPLACE VIEW v_metrica_concentracion_organo AS
SELECT 'contratos'::text AS libro,
       nif_organo,
       sum(contratos)::bigint                              AS contratos,
       count(*) FILTER (WHERE NOT sin_clave)               AS adjudicatarios,
       euros_lotes                                         AS euros,
       euros_lotes_sin_clave                               AS euros_sin_clave,
       max(euros) FILTER (WHERE NOT sin_clave)             AS euros_top1,
       round(sum((euros / nullif(con_clave, 0)) ^ 2)
             FILTER (WHERE NOT sin_clave) * 10000, 2)      AS hhi,
       euros_lotes_compartidos                             AS euros_compartidos
FROM (SELECT b.*,
             sum(CASE WHEN sin_clave THEN 0 ELSE euros END)
               OVER (PARTITION BY nif_organo) AS con_clave
        FROM (SELECT nif_organo,
                     adjudicatario_sin_clave AS sin_clave,
                     CASE WHEN adjudicatario_sin_clave THEN NULL
                          ELSE upper(nif_adjudicatario) END AS nif,
                     count(*)                  AS contratos,
                     coalesce(sum(importe_propio), 0) AS euros
                FROM v_adjudicacion
               WHERE nif_organo IS NOT NULL
               GROUP BY 1, 2, 3) AS b) AS c
JOIN (SELECT nif_organo,
             sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros_lotes,
             coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                                  AND lote_sin_clave), 0) AS euros_lotes_sin_clave,
             coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                                  AND adjudicatarios_del_lote > 1
                                                  AND NOT lote_sin_clave), 0) AS euros_lotes_compartidos
        FROM v_adjudicacion
       WHERE nif_organo IS NOT NULL
       GROUP BY nif_organo) AS l USING (nif_organo)
GROUP BY nif_organo, euros_lotes, euros_lotes_sin_clave, euros_lotes_compartidos;

CREATE OR REPLACE VIEW v_metrica_solapamiento AS
SELECT 'contratos'::text AS libro,
       k.nif,
       k.contratos,
       k.euros_contratos,
       coalesce(g.concesiones, 0)  AS concesiones,
       coalesce(g.euros, 0)        AS euros_concesiones,
       k.euros_compartidos
FROM (SELECT upper(nif_adjudicatario)         AS nif,
             count(*)                  AS contratos,
             coalesce(sum(importe_propio), 0) AS euros_contratos,
             coalesce(sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1), 0)
                                       AS euros_compartidos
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

CREATE OR REPLACE VIEW v_metrica_procedimiento AS
SELECT 'contratos'::text AS libro,
       procedimiento_codigo,
       string_agg(DISTINCT procedimiento_raw, ' | ' ORDER BY procedimiento_raw)
                                                          AS procedimientos_raw,
       count(DISTINCT documento_id)                       AS anuncios,
       count(*) FILTER (WHERE representa_al_lote)         AS lotes,
       sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros,
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote AND lote_sin_clave), 0)
                                                          AS euros_sin_clave
  FROM v_adjudicacion
 GROUP BY procedimiento_codigo;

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
SELECT 'contratos', 'dinero sin clave', NULL,          -- `0029` (S9c): una vez por lote
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote AND lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote'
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
SELECT 'contratos', 'registros retirados', NULL,       -- `0029` (S9c): al grano de la clave
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'adjudicaciones del BOE vistas alguna vez (documento, lote y adjudicatario)'
  FROM (SELECT bool_or(valid_to IS NULL) AS vigente
          FROM contrato
         GROUP BY documento_id, coalesce(lote, '-'),
                  clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)) AS r
UNION ALL
SELECT 'contratos', 'dinero retirado', NULL,           -- `0029` (S9c): al grano del lote
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0)
       + (SELECT coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0)
            FROM v_adjudicacion),
       'euros adjudicados vigentes una vez por lote, mas los de la ultima version de cada lote retirado'
  FROM (SELECT bool_or(vigente) AS vigente, max(importe_adjudicacion) AS euros
          FROM (SELECT DISTINCT ON (documento_id, coalesce(lote, '-'),
                                    clave_adjudicatario(nif_adjudicatario, adjudicatario_raw))
                       documento_id, coalesce(lote, '-') AS lote, importe_adjudicacion,
                       bool_or(valid_to IS NULL) OVER (
                         PARTITION BY documento_id, coalesce(lote, '-'),
                                      clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)
                       ) AS vigente
                  FROM contrato
                 ORDER BY documento_id, coalesce(lote, '-'),
                          clave_adjudicatario(nif_adjudicatario, adjudicatario_raw),
                          valid_from DESC) AS u
         GROUP BY documento_id, lote) AS l
-- ------------------------------------ el procedimiento (0026, S6b)
-- La compañera del NULO que `v_metrica_procedimiento` sirve como fila:
-- lotes sin código de procedimiento. En filas de `anuncios_l1/4` o
-- posterior, su anuncio no lo publicó; en las anteriores, ver (e).
UNION ALL
SELECT 'contratos', 'lote sin procedimiento', NULL,    -- `0029` (S9c): por lote
       count(*) FILTER (WHERE representa_al_lote AND procedimiento_codigo IS NULL)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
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
SELECT 'contratos', 'lote adjudicado en 0,00 euros', NULL,  -- `0029` (S9c): por lote
       count(*) FILTER (WHERE representa_al_lote AND importe_lote = 0)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
  FROM v_adjudicacion
-- ------------------------------ varios adjudicatarios en un lote (0029, S9c)
-- Los lotes vigentes con más de un adjudicatario, y su dinero: el que
-- `v_metrica_concentracion_organo` sirve como `euros_compartidos` y deja
-- fuera de `euros_top1` y del HHI. Un lote compartido sin ninguna clave no
-- cuenta en el dinero compartido sino en 'dinero sin clave' (DS9c-5).
UNION ALL
SELECT 'contratos', 'lote con varios adjudicatarios', NULL,
       count(*) FILTER (WHERE representa_al_lote AND adjudicatarios_del_lote > 1)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
  FROM v_adjudicacion
UNION ALL
SELECT 'contratos', 'dinero en lotes compartidos', NULL,
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                            AND adjudicatarios_del_lote > 1
                                            AND NOT lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote (un lote compartido sin ninguna clave cuenta en dinero sin clave)'
  FROM v_adjudicacion;
