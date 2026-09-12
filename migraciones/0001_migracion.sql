-- Tabla de contabilidad del propio ejecutor de migraciones.
-- Autobootstrap: esta es la migración que crea la tabla que `aplicar`
-- necesita para saber qué se ha aplicado ya.
CREATE TABLE migracion (
  version      text PRIMARY KEY,
  checksum     text        NOT NULL,
  aplicada_en  timestamptz NOT NULL DEFAULT now()
);
