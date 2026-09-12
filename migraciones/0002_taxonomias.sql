-- Dimensiones de taxonomía de BDNS: 8 tablas de referencia (finalidades,
-- instrumentos, actividades, regiones, beneficiarios, objetivos,
-- reglamentos, sectores), todas append-only.
--
-- BDNS advierte que sus datos son "de naturaleza dinámica ... sometidos a
-- correcciones" y no expone fecha de modificación alguna. El hash de
-- contenido (content_hash) es la única manera de detectar que un registro
-- cambió tras publicarse, y cuando eso ocurre la versión anterior necesita
-- un sitio adonde ir -- por eso `id` NO es primary key en ninguna de estas
-- tablas: puede haber varias filas con el mismo `id`, una por versión. "La
-- fila actual" es la que tiene `valid_to IS NULL`; un registro que
-- desaparece del origen se marca (tombstone) en vez de borrarse, porque la
-- desaparición es en sí misma una observación que vale la pena conservar.
--
-- El índice único parcial de más abajo, uno por tabla, es lo que hace
-- cierto "a lo sumo una fila actual por id": sustituye a la primary key
-- que `id` no puede ser aquí.
--
-- Ver docs/superpowers/specs/storage/05-versionado.md y
-- docs/superpowers/specs/storage/04-taxonomias.md.

CREATE TABLE finalidades (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
CREATE UNIQUE INDEX finalidades_id_actual_idx ON finalidades (id) WHERE valid_to IS NULL;

CREATE TABLE instrumentos (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
CREATE UNIQUE INDEX instrumentos_id_actual_idx ON instrumentos (id) WHERE valid_to IS NULL;

CREATE TABLE actividades (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
CREATE UNIQUE INDEX actividades_id_actual_idx ON actividades (id) WHERE valid_to IS NULL;

CREATE TABLE beneficiarios (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
CREATE UNIQUE INDEX beneficiarios_id_actual_idx ON beneficiarios (id) WHERE valid_to IS NULL;

CREATE TABLE objetivos (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
CREATE UNIQUE INDEX objetivos_id_actual_idx ON objetivos (id) WHERE valid_to IS NULL;

CREATE TABLE reglamentos (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
CREATE UNIQUE INDEX reglamentos_id_actual_idx ON reglamentos (id) WHERE valid_to IS NULL;

CREATE TABLE sectores (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
CREATE UNIQUE INDEX sectores_id_actual_idx ON sectores (id) WHERE valid_to IS NULL;

-- regiones: árbol NUTS aplanado (bdns.aplanar_regiones), con jerarquía
-- (id_padre, nivel) además de las columnas comunes.
--
-- Sin FOREIGN KEY en id_padre, a propósito: con varias versiones por id no
-- hay una única fila a la que id_padre pueda apuntar sin ambigüedad (¿la
-- versión vigente del padre? ¿la que estaba vigente cuando se observó el
-- hijo?). Una FK exigiría elegir una de las dos y mentiría sobre la otra.
-- Se deja sin restringir en base de datos; el test de carga valida en la
-- aplicación que todo id_padre no nulo corresponde a algún id cargado.
CREATE TABLE regiones (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  id_padre       integer,
  nivel          integer     NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
CREATE UNIQUE INDEX regiones_id_actual_idx ON regiones (id) WHERE valid_to IS NULL;
