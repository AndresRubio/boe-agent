-- 0039_cpv_pyme_paginas.sql -- el CPV de cada anuncio (A2b) y la marca PYME
-- de cada adjudicación (A3b), servidos a las páginas y no al chat.
--
-- Diseño: `docs/superpowers/specs/2026-10-19-unidad-a2b-a3b-paginas-design.md`
-- (§1 lo medido, DAb-1 a DAb-5, DA2b-n y DA3b-n las decisiones, §4 lo que
-- fijan los tests). `0034` (A2 y A3) guardó `cpv_codigos`, `cpv_raw` y
-- `es_pyme` en `contrato`, y nada los servía. El dueño pidió el 2026-10-19
-- servirlos en `metricas`, `/metricas`, `ficha` y `/ficha` sin tocar el chat.
--
-- ## (a) Lo medido
--
-- 5433, sólo lectura, 2026-10-19 (`0001` a `0038` aplicadas), cada consulta
-- dentro de `BEGIN READ ONLY; ... ROLLBACK;` (diseño §1). Sobre las 1.648
-- filas vigentes de `contrato` (1.238 anuncios, 1.541 lotes):
--
--   CPV: `cpv_codigos` no vacío en las 1.648; 2.153 apariciones, todas de
--     ocho cifras; 49 códigos distintos en 40 divisiones. El CPV es del
--     anuncio: ningún anuncio tiene dos listas distintas entre sus filas.
--     1.451 pares (anuncio, código). Lotes sin lista legible: 0 de 1.541.
--     Ninguna tabla de CPV cargada; las únicas etiquetas son las del BOE, una
--     por línea de `cpv_raw` (`NNNNNNNN etiqueta`), una por código.
--   `es_pyme`: `true` en 882 filas, `NULL` en 766, `false` en ninguna (la
--     CHECK de `0034` lo prohíbe). 11 lotes mezclan adjudicatarios marcados y
--     sin marca, y suman 488,3 M€. La frase «El adjudicatario
--     es una PYME.» sale en 683 anuncios, justo los 683 con alguna fila
--     `true`, y ningún anuncio lo dice con otras palabras.
--
-- ## (b) Vistas que el chat no ve (DAb-1)
--
--   v_cpv_anuncio        una fila por (anuncio vigente, código publicado):
--     documento_id, cpv_codigo, cpv_etiqueta
--   v_adjudicacion_pyme  una fila por fila de `v_adjudicacion`: sus columnas
--     y `es_pyme`
--   v_cobertura_paginas  las dos compañeras, con las columnas de `v_cobertura`
--
-- Ninguna está en `pregunta/esquema.VISTAS` ni en `TABLAS_DEL_CHAT`:
-- `texto_del_esquema` no las nombra y la huella del prompt del chat sigue
-- siendo `27f0f04ff1fd`, como con las tres de `0035` y la de `0038`. Las lee
-- el rol de las páginas (`RELACIONES_PAGINAS` y el bloque generado de
-- `despliegue/roles_demo.sql`). Las dos primeras existen para que cada unión
-- tenga una sola definición: tres lectores necesitan la marca por
-- adjudicación y tres los códigos y etiquetas de un anuncio, y una copia de
-- la clave o de la regla de la etiqueta en cada uno divergiría sin avisar.
--
-- ## (c) Los códigos y sus etiquetas (DA2b-1)
--
-- Los códigos salen de `cpv_codigos`, la lista ya leída. Un anuncio con la
-- lista a `NULL` (una línea ilegible, o ningún elemento) no tiene fila, y esa
-- ausencia es lo que cuenta `lote sin CPV legible`. Un código repetido dentro
-- de una lista da una fila (`DISTINCT ON`): `0034` guarda los repetidos, y
-- sin esto un lote contaría dos veces bajo un mismo código. Hoy no hay
-- ninguno; el parser lo permite.
--
-- La etiqueta es el texto tras la primera línea de `cpv_raw` que empieza por
-- el código y un espacio. `(?n)` hace que `^`, `$` y `.` vayan línea a línea.
-- El código son ocho cifras ASCII por la regla del parser (`_LINEA_CPV`), así
-- que no hace falta escaparlo dentro del patrón. Si dos filas de un anuncio
-- dieran alguna vez dos etiquetas a un código, `DISTINCT ON` se queda con la
-- menor en `COLLATE "C"`, y la elección no depende de la colación de la base.
-- Si las filas de un anuncio discreparan en sus listas (0 hoy), sus códigos
-- son la unión.
--
-- ## (d) La marca por adjudicación (DA3b-1)
--
-- `v_adjudicacion` más `contrato.es_pyme`, unidas por la clave de
-- `contrato_vigente_unico`: `documento_id`, `coalesce(lote, '-')` y
-- `clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)` a los dos lados,
-- con `k.valid_to IS NULL`. El índice hace la unión única, y
-- `adjudicatario_raw` es `NOT NULL`, así que la clave nunca es `NULL` y cada
-- fila de `v_adjudicacion` encuentra exactamente la suya: la vista tiene
-- tantas filas como `v_adjudicacion`, un NIF enmascarado o en minúsculas
-- incluido. `clave_adjudicatario` sigue teniendo una definición (`0029`), y
-- el predicado de la máscara sigue sólo en `v_adjudicacion` (`a.*` trae
-- `adjudicatario_sin_clave`).
--
-- ## (e) Las compañeras, fuera de `v_cobertura` (DAb-2, DA3b-3)
--
-- El diseño de A2/A3 (DA-4) pide dos compañeras cuando se sirvan el CPV o la
-- marca. No van en `v_cobertura`: `tests/pregunta/test_figuras_de_cobertura.py`
-- ata sus figuras a `FIGURAS_DE_COBERTURA`, que el prompt interpola, y una
-- figura nueva movería la huella. Tampoco dentro de las métricas: ninguna
-- métrica define una cifra de cobertura
-- (`tests/db/test_definiciones_vigentes.py::TestNingunaMetricaDefineCobertura`).
-- Así que `v_cobertura_paginas` es una segunda vista de cobertura, con los
-- nombres y tipos de columna de `v_cobertura`, que sólo leen las páginas:
--
--   lote sin CPV legible          lotes cuyo anuncio no tiene fila en
--                                 `v_cpv_anuncio` / todos los lotes
--                                 [lotes vigentes]
--   adjudicatario sin marca PYME  filas de `v_adjudicacion_pyme` con `es_pyme
--                                 IS NULL` / todas [contratos vigentes]
--
-- La figura dice «sin marca» y nunca «no PYME»: la fuente no publica un no,
-- y la búsqueda de §1 no halló otra redacción. Un `NULL` aquí es un anuncio
-- que no lo dice, nunca una empresa que no sea PYME. La guarda contra un
-- cambio de redacción del BOE (contar los pares sin etiqueta que no son la
-- frase) pide cambiar el parser y re-proyectar, y no se construye aquí:
-- sigue en `pendientes.md` para la primera carga de meses nuevos.
--
-- ## (f) El periodo, y lo que no cambia
--
-- Las dos compañeras siguen el periodo como las filas de
-- contratos de `v_cobertura` (`0036`) y las métricas de `0037`: el predicado
-- de dos brazos sobre `documento_id`, con `v_periodo` leída en subconsultas
-- escalares y nunca unida, así que un lote entra o sale entero. Las
-- compañeras añaden `(SELECT marca FROM v_periodo)` a su población, y
-- `metricas.lineas_companeras` las pone bajo `(del periodo)` sin código nuevo.
--
-- `v_adjudicacion`, `v_cobertura`, `v_periodo`, `v_anuncio_publicado` y
-- `contrato` se leen y no se tocan.

CREATE VIEW v_cpv_anuncio (documento_id, cpv_codigo, cpv_etiqueta) AS
SELECT DISTINCT ON (k.documento_id, x.cpv_codigo)
       k.documento_id,
       x.cpv_codigo,
       substring(k.cpv_raw FROM ('(?n)^' || x.cpv_codigo || ' (.*)$'))
  FROM contrato AS k
  CROSS JOIN LATERAL unnest(k.cpv_codigos) AS x(cpv_codigo)
 WHERE k.valid_to IS NULL
 ORDER BY k.documento_id, x.cpv_codigo,
          substring(k.cpv_raw FROM ('(?n)^' || x.cpv_codigo || ' (.*)$')) COLLATE "C";

CREATE VIEW v_adjudicacion_pyme AS
SELECT a.*, k.es_pyme
  FROM v_adjudicacion AS a
  JOIN contrato AS k
    ON k.valid_to IS NULL
   AND k.documento_id = a.documento_id
   AND coalesce(k.lote, '-') = coalesce(a.lote, '-')
   AND clave_adjudicatario(k.nif_adjudicatario, k.adjudicatario_raw)
       = clave_adjudicatario(a.nif_adjudicatario, a.adjudicatario_raw);

CREATE VIEW v_cobertura_paginas (libro, figura, ventana, numerador, denominador, poblacion) AS
SELECT 'contratos'::text, 'lote sin CPV legible'::text, NULL::text,
       count(*) FILTER (WHERE a.representa_al_lote AND c.documento_id IS NULL)::numeric,
       count(*) FILTER (WHERE a.representa_al_lote)::numeric,
       'lotes vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion AS a
  LEFT JOIN (SELECT DISTINCT documento_id FROM v_cpv_anuncio) AS c
    ON c.documento_id = a.documento_id
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR a.documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                           WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                             AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
UNION ALL
SELECT 'contratos', 'adjudicatario sin marca PYME', NULL,
       count(*) FILTER (WHERE es_pyme IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion_pyme
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date));
