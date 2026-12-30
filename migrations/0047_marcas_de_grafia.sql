-- 0047_marcas_de_grafia.sql -- un nombre de comprador o de convocante puede
-- llevar un tabulador o un salto de línea.
--
-- Diseño: `docs/superpowers/specs/storage/01-model.md` (las dos dimensiones de
-- pagador). Decisión del dueño, 2026-12-27: el nombre se guarda como se publica.
--
-- ## (a) Lo que pasaba
--
-- `contrato` y `concesion` guardan el texto que publica la fuente, controles
-- incluidos. Las cuatro CHECK de `0012` y `0013` rechazaban `[\x00-\x1f]`
-- entero, así que un solo tabulador en un nombre hacía fallar el recomputo de
-- su dimensión con `CheckViolation`. El recomputo es de toda la tabla: fallaba
-- en cada corrida, y una corrida con un paso fallido no publica.
--
-- ## (b) Lo que protegen
--
-- `clave_grafia` y `clave` unen sus campos con U+001F y ponen U+001E donde la
-- fuente no publicó nada. Sólo esos dos caracteres, dentro de un campo, pueden
-- hacer que dos grafías distintas den la misma clave. Los otros controles no la
-- tocan. U+0000 no cabe en una columna `text`.
--
-- ## (c) Por qué cambian de nombre
--
-- Una guarda llamada `sin_control` que admite un tabulador diría una cosa y
-- haría otra. Es el criterio de `0028` con `contrato_importe_positivo`.
--
-- ## (d) Quién no deja llegar una marca hasta aquí
--
-- Los dos parsers, que mandan el registro a cuarentena. `parseo/anuncios.py`,
-- porque XML 1.0 no admite ninguno de los dos caracteres. `parseo/concesiones.py`,
-- porque JSON sí los admite, cuando vienen en un nivel. Una fila guardada antes
-- de esa regla no la cura el parser: hay que buscarla antes de aplicar esto.

ALTER TABLE convocante
  DROP CONSTRAINT convocante_niveles_sin_control,
  ADD CONSTRAINT convocante_niveles_sin_marcas
    CHECK (nivel1 || coalesce(nivel2, '') || coalesce(nivel3, '')
           !~ '[\x1e\x1f]');

ALTER TABLE convocante_grafia
  DROP CONSTRAINT convocante_grafia_sin_control,
  ADD CONSTRAINT convocante_grafia_sin_marcas
    CHECK (nivel1_raw || coalesce(nivel2_raw, '') || coalesce(nivel3_raw, '')
           !~ '[\x1e\x1f]');

ALTER TABLE organo
  DROP CONSTRAINT organo_sin_control,
  ADD CONSTRAINT organo_sin_marcas CHECK (nif_organo !~ '[\x1e\x1f]');

ALTER TABLE organo_grafia
  DROP CONSTRAINT organo_grafia_sin_control,
  ADD CONSTRAINT organo_grafia_sin_marcas
    CHECK (coalesce(organo_raw, '') || coalesce(nuts_raw, '')
        || coalesce(departamento_codigo_raw, '') || coalesce(departamento_raw, '')
           !~ '[\x1e\x1f]');
