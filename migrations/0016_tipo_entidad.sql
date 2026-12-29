-- 0016_tipo_entidad.sql -- `entidad.tipo_entidad` (unidad P1) y las tres
-- filas de `v_cobertura` que dicen sobre cuánto se sostiene.
--
-- Diseño: `docs/superpowers/specs/2026-09-22-unidad-p1-tipo-entidad-design.md`
-- (§2, §3.3, decisiones DP1-1..DP1-3).
--
-- ## (a) Por qué es una columna escrita y no una generada
--
-- `forma_juridica` y `es_ute` son columnas generadas porque dependen sólo
-- de su propia fila. `tipo_entidad` depende de DOS ficheros publicados
-- (`datos/tipo_entidad_prefijos.csv` y la lista curada de `Q` en
-- `datos/tipo_entidad_excepciones.csv`), y una columna generada no puede
-- ver ninguno. La escribe `db/entidades.py::_upsert_entidades` con
-- `boe_agent.dominio.tipo_entidad.tipo_de`, en el INSERT y en el `DO
-- UPDATE`: cambiar el mapeo es volver a correr `entidades`, nunca
-- re-ingerir. Tampoco va en `concesion`: una fila versionada cuyo hash
-- dependiera de un CSV se re-versionaría entera por una línea editada.
--
-- ## (b) Por qué el `DEFAULT 'sin_clasificar'` se queda
--
-- Es lo que deja a las 27.374 filas que ya existen en la base de
-- desarrollo (5433) ganar la columna al aplicarse este fichero, y es el
-- valor verdadero de una fila que ninguna proyección ha clasificado aún.
-- Se queda después: el único escritor nombra siempre la columna, así que
-- el DEFAULT nunca alcanza una fila por el camino del código. `NOT NULL`
-- porque el desconocido tiene nombre -- un NULO aquí sería "nunca se
-- miró" disfrazado de "se miró y no se sabe".
--
-- El codominio son cinco literales, sin `persona_fisica` (DP1-2:
-- `forma_juridica IS NULL AND nif IS NOT NULL` ya lo dice). Está escrito
-- dos veces, aquí y en `boe_agent.dominio.tipo_entidad.TIPOS`, y lo que
-- impide que diverjan es un test que lee este texto
-- (`tests/dominio/test_tipo_entidad.py::TestElCodominioSeEscribeUnaVez`).
--
-- ## (c) Por qué `v_cobertura` se re-crea aquí y `0014` no se toca
--
-- `0014` está congelada desde el primer run real (checksum verificado:
-- editarla es `MigracionAlterada`). Su apartado (g) ya lo preveía: "una
-- fila más en el `CREATE OR REPLACE` de una migración futura". El cuerpo
-- de abajo es el de `0014` copiado LITERAL, seguido de tres `UNION ALL`;
-- `CREATE OR REPLACE VIEW` exige la misma lista de columnas en el mismo
-- orden, y es la misma: `(libro, figura, ventana, numerador, denominador,
-- poblacion)`. Ningún porcentaje, como en `0014` (f).
--
-- ## (d) Las tres filas y sus poblaciones
--
--   'beneficiario sin tipo de entidad' -- filas de `entidad` con
--     `tipo_entidad = 'sin_clasificar'` / filas de `entidad` con NIF.
--     Población `entidades con NIF`: una entidad de la procedencia
--     `id_persona` no tiene prefijo que mirar y no engorda el denominador.
--   'dinero de beneficiario sin tipo' -- `ayuda_equivalente` de las
--     concesiones vigentes cuya fila de `entidad` es `sin_clasificar` / la
--     de las concesiones vigentes CON fila en `entidad`. El JOIN es
--     `INNER` a propósito: el dinero de una concesión cuyo NIF la
--     dimensión aún no conoce no está en ninguno de los dos lados, porque
--     su tipo no es "sin clasificar" sino "no mirado".
--   'beneficiario sin fila en entidad' -- la compañera que esa ausencia
--     exige (regla de S8: un JOIN que puede fallar sirve su propia cifra):
--     concesiones vigentes con NIF y sin fila en `entidad` / concesiones
--     vigentes con NIF. Población `concesiones vigentes con NIF`.
--
-- Cifras de enero de 2025 (diseño §1.2), para leer las filas cuando se
-- sirvan: los `Q` son 496 NIF y 14,08 M€, el 1,44 % del dinero; la lista
-- curada de veinte filas no los cubre todos, y los 414 colegios
-- (≈ 0,59 % del dinero) leerán `sin_clasificar` a sabiendas. `V` también
-- (D-1, abierta). P7 puede calcular un cociente con estos pares; no puede
-- definir un cuarto.

ALTER TABLE entidad
  ADD COLUMN tipo_entidad text NOT NULL DEFAULT 'sin_clasificar',
  ADD CONSTRAINT entidad_tipo_en_el_conjunto_cerrado
    CHECK (tipo_entidad IN ('empresa','sin_animo_lucro','administracion','otros','sin_clasificar'));

CREATE INDEX entidad_por_tipo ON entidad (tipo_entidad);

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
 WHERE c.valid_to IS NULL AND c.nif_beneficiario IS NOT NULL;
