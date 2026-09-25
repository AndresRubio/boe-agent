-- 0026_procedimiento.sql -- el procedimiento de adjudicación y el tipo de
-- contrato en `contrato` (unidad S6b), y la mezcla de procedimientos que P7
-- imprimía como `no computable:`.
--
-- Diseño (aprobado por el dueño el 2026-09-25, `PROGRESS.md` §35, decisión 4):
-- `docs/superpowers/specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md`.
--
-- ## (a) De dónde salen, medido
--
-- Todo anuncio del BOE guardado trae un bloque `<analisis>` en sus metadatos
-- con `<tipo codigo>` y `<procedimiento codigo>`; un procedimiento que la
-- fuente no da se escribe `<procedimiento codigo=""/>`. Dos poblaciones, y
-- ninguna cifra de una se presenta como de la otra:
--
--   5433, sólo lectura, 2026-09-25: los 18 anuncios del 2025-01-15.
--     Procedimiento: `1 Abierto` 15, `3 Negociado sin publicidad` 1, vacío 2.
--     Tipo: `2 Servicios` 11, `1 Suministros` 6, `3 Obras` 1.
--   La fixtura, 47 XML de `tests/fixtures/boe/anuncios/`: 29
--     formalizaciones producen 30 filas de `contrato`. Procedimiento por
--     fila: `1` 24, `3` 3, vacío 3. Tipo por fila: `2` 23, `1` 6, `3` 1.
--
-- Un día y 3 códigos son una anécdota, no un vocabulario.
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
-- quiere decir "la fuente no lo publicó" y es legítimo; `''` no quiere decir
-- nada. El parser convierte `codigo=""` en `NULL`. **No hay CHECK sobre qué
-- códigos existen**: con 18 anuncios de un día a la vista, cerrar el
-- conjunto en un fichero que se congela al aplicarse sería la apuesta que
-- `0013` (c) ya rechazó. Se guardan el código y el texto tal cual, sin
-- mapear (decisión 4 del dueño).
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
