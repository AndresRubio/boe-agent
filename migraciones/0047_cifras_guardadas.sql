-- 0047_cifras_guardadas.sql
--
-- Una vista materializada por cada relación que `/metricas` y `/cobertura`
-- leen sin periodo: `mv_<x>` guarda las filas de `v_<x>` (O-28). El 2026-12-27
-- `/metricas` tardaba 27-28 s recalculándolas en cada carga, con el Mac en
-- reposo (`hechos-medidos.md`).
--
-- Se llenan al aplicar este fichero, y `pg_restore` las recalcula sobre las
-- filas que restaura. En la base de carga quedan atrasadas tras cada carga,
-- y los comandos leen allí las vistas vivas.
--
-- Borrar una `v_<x>` exige borrar antes su `mv_<x>`. Una migración que cambie
-- las columnas de una `v_<x>` recrea su `mv_<x>`.
--
-- Diseño: `docs/superpowers/specs/2026-12-27-cifras-guardadas-design.md`.

CREATE MATERIALIZED VIEW mv_cobertura AS SELECT * FROM v_cobertura;
CREATE MATERIALIZED VIEW mv_cobertura_paginas AS SELECT * FROM v_cobertura_paginas;
CREATE MATERIALIZED VIEW mv_metrica_concentracion_convocante AS SELECT * FROM v_metrica_concentracion_convocante;
CREATE MATERIALIZED VIEW mv_metrica_dependencia_beneficiario AS SELECT * FROM v_metrica_dependencia_beneficiario;
CREATE MATERIALIZED VIEW mv_metrica_pares_repetidos AS SELECT * FROM v_metrica_pares_repetidos;
CREATE MATERIALIZED VIEW mv_metrica_composicion AS SELECT * FROM v_metrica_composicion;
CREATE MATERIALIZED VIEW mv_metrica_fin_de_mes AS SELECT * FROM v_metrica_fin_de_mes;
CREATE MATERIALIZED VIEW mv_metrica_concentracion_organo AS SELECT * FROM v_metrica_concentracion_organo;
CREATE MATERIALIZED VIEW mv_metrica_concentracion_organo_top3 AS SELECT * FROM v_metrica_concentracion_organo_top3;
CREATE MATERIALIZED VIEW mv_metrica_dependencia_adjudicatario AS SELECT * FROM v_metrica_dependencia_adjudicatario;
CREATE MATERIALIZED VIEW mv_metrica_pares_organo_adjudicatario AS SELECT * FROM v_metrica_pares_organo_adjudicatario;
CREATE MATERIALIZED VIEW mv_metrica_solapamiento AS SELECT * FROM v_metrica_solapamiento;
CREATE MATERIALIZED VIEW mv_metrica_procedimiento AS SELECT * FROM v_metrica_procedimiento;
CREATE MATERIALIZED VIEW mv_metrica_cpv AS SELECT * FROM v_metrica_cpv;
CREATE MATERIALIZED VIEW mv_metrica_pyme AS SELECT * FROM v_metrica_pyme;
CREATE MATERIALIZED VIEW mv_metrica_ruta AS SELECT * FROM v_metrica_ruta;
