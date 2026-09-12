-- Coherencia temporal de las versiones en las 8 tablas de taxonomía:
-- una fila cerrada no puede haberse cerrado antes de abrirse.
--
-- En un almacén append-only cuyo estado actual es `WHERE valid_to IS NULL`,
-- un intervalo invertido no rompe ninguna consulta: simplemente describe
-- una versión que dejó de valer antes de empezar a valer, y ninguna
-- consulta lo contradice. La restricción es lo que convierte esa
-- imposibilidad en un error en vez de en un dato.
--
-- `valid_to IS NULL` queda exento: es el estado normal de la fila vigente,
-- no una fecha. Y se exige `>=`, no `>`, porque una fila creada y cerrada
-- dentro de la misma transacción recibe el mismo `now()` en ambas columnas
-- (now() es el instante de inicio de la transacción, no del enunciado):
-- con `>` el propio camino de "modificados" de `cargar` sería ilegal si
-- alguna vez insertara y cerrara la misma versión en un solo lote.
--
-- Va en su propia migración en vez de editar 0002 porque 0002 ya está
-- aplicada y su checksum registrado: modificar su fichero haría que el
-- ejecutor lanzara MigracionAlterada, que es el ejecutor funcionando bien.

ALTER TABLE finalidades
  ADD CONSTRAINT finalidades_valid_to_no_precede_a_valid_from
  CHECK (valid_to IS NULL OR valid_to >= valid_from);

ALTER TABLE instrumentos
  ADD CONSTRAINT instrumentos_valid_to_no_precede_a_valid_from
  CHECK (valid_to IS NULL OR valid_to >= valid_from);

ALTER TABLE actividades
  ADD CONSTRAINT actividades_valid_to_no_precede_a_valid_from
  CHECK (valid_to IS NULL OR valid_to >= valid_from);

ALTER TABLE regiones
  ADD CONSTRAINT regiones_valid_to_no_precede_a_valid_from
  CHECK (valid_to IS NULL OR valid_to >= valid_from);

ALTER TABLE beneficiarios
  ADD CONSTRAINT beneficiarios_valid_to_no_precede_a_valid_from
  CHECK (valid_to IS NULL OR valid_to >= valid_from);

ALTER TABLE objetivos
  ADD CONSTRAINT objetivos_valid_to_no_precede_a_valid_from
  CHECK (valid_to IS NULL OR valid_to >= valid_from);

ALTER TABLE reglamentos
  ADD CONSTRAINT reglamentos_valid_to_no_precede_a_valid_from
  CHECK (valid_to IS NULL OR valid_to >= valid_from);

ALTER TABLE sectores
  ADD CONSTRAINT sectores_valid_to_no_precede_a_valid_from
  CHECK (valid_to IS NULL OR valid_to >= valid_from);
