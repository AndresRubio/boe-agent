-- 0027_ruta_convocatoria.sql -- la ruta de concesión de cada convocatoria,
-- guardada por versión del clasificador y servida como horquilla (unidad P5b).
--
-- Diseño: `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`
-- (§1 medido, §3 DP5b-1..9, §4 criterios P5b-C1..C8). Propuesta aprobada por
-- el dueño el 2026-09-25: `2026-09-25-unidad-p5b-ruta-en-horquilla-propuesta.md`
-- (PROGRESS §35, decisiones 1 y 2). Es el paso 4 de
-- `postproceso/03-clasificacion.md`.
--
-- ## (a) La tabla: una fila por (convocatoria, versión)
--
-- `ruta_convocatoria` guarda lo que `regex-v1` (o una versión posterior) lee
-- en el título de cada convocatoria con concesiones vigentes: la clase, la
-- regla de la guía de P4 que la decidió, el método y la versión. La clave es
-- `(id_convocatoria, version)` para que dos versiones convivan (DP5b-1): la
-- medida de `regex-v1` no se hereda, y una versión nueva no pisa la anterior.
-- La CHECK de `clase` lleva los cuatro literales de
-- `boe_agent.dominio.ruta_concesion.CLASES`; el SQL no puede importar
-- Python, y `tests/db/test_ruta_convocatoria_texto.py` ata las dos listas.
-- `regla` no lleva CHECK de valores: una versión posterior puede traer
-- reglas nuevas. El título no se guarda: título y versión determinan la
-- fila, y el título está en `concesion`.
--
-- ## (b) Derivada, recomputable, nunca borrada
--
-- La escribe `python -m boe_agent.comandos.rutas` (`db/rutas.py`), que sólo
-- escribe las filas nuevas o cambiadas: una fila que no cambia no recibe ni
-- un `UPDATE`. Si el título de una convocatoria cambia en la fuente, su fila
-- de la misma versión se reescribe en su sitio, como las dimensiones
-- derivadas (`entidad`, `convocante`). Una convocatoria que se queda sin
-- concesiones vigentes conserva su fila: no se borra nada, y no se sirve
-- porque las vistas parten de las concesiones vigentes (DP5b-5).
--
-- ## (c) `v_ruta_convocatoria`: la versión servida, en un solo sitio
--
-- Una fila por (convocatoria, nivel1) con concesiones vigentes, leída de
-- `v_concesion_rollup` (sin `importe`), con su clase y su regla de la
-- versión SERVIDA, que es el literal `'regex-v1'` (DP5b-2). Una versión
-- nueva es una migración que re-crea esta vista pequeña con las mismas
-- columnas; `tests/db/test_ruta_convocatoria_texto.py` ata el literal a
-- `clasificador_ruta.VERSION`, así que cambiar la versión en el código sin
-- esa migración pone la suite en rojo. Sin fila de esa versión, `clase` sale
-- NULO: la convocatoria no desaparece (DP5b-4). No hay tabla `convocatoria`:
-- título y `nivel1` salen de las concesiones vigentes. Una convocatoria en
-- dos `nivel1` contaría una vez en cada uno; en 5433, lectura sólo
-- (2026-09-25), 0 de 1.135.
--
-- ## (d) `v_metrica_ruta`: la horquilla, nunca una cuota
--
-- Una fila por (versión, nivel1): convocatorias y euros (`ayuda_equivalente`)
-- de las convocatorias CON ruta, y por cada una de las cuatro clases su par
-- de convocatorias y euros, lado a lado. R5 (asignaciones a grupos
-- políticos) y R6 (un destinatario nombrado) salen además en su propio par,
-- los dos dentro de `concesion_directa`. Ningún porcentaje y ninguna cifra de
-- cobertura, como en `0019`: la vista empieza por `libro` y lo que deja fuera
-- lo cuenta `v_cobertura`. El dueño descartó la cuota única de concesión
-- directa (PROGRESS §35, decisión 2): en ESTADO, `sin_determinar` reúne
-- 170,3 M€ de 294,1 M€ (lectura sólo en 5433, 2026-09-25), y una cuota de
-- directas sería una cuota de la minoría del dinero que el título deja leer.
--
-- ## (e) Dos compañeras nuevas en `v_cobertura`
--
-- `convocatoria sin ruta clasificada` y `dinero de convocatoria sin ruta`:
-- lo que `v_metrica_ruta` deja fuera, en convocatorias y en euros. La vista
-- se re-crea entera con `CREATE OR REPLACE VIEW`: el cuerpo de la migración
-- anterior que la definía va aquí carácter por carácter, y las dos filas se
-- añaden detrás. `tests/db/test_ruta_convocatoria_texto.py` busca esa
-- migración anterior al ejecutarse, sin nombrarla, y ata el prefijo.
--
-- ## (f) Enero de 2025 en 5433, lectura sólo (2026-09-25)
--
-- 41.178 concesiones vigentes en 1.135 convocatorias; 0 con más de un título
-- vigente; 0 en más de un `nivel1`. Esta migración no está aplicada allí:
-- aplicarla, y correr `rutas`, es decisión del dueño.

CREATE TABLE ruta_convocatoria (
  id_convocatoria bigint      NOT NULL,
  version         text        NOT NULL,
  clase           text        NOT NULL,
  regla           text        NOT NULL,
  metodo          text        NOT NULL,
  clasificado_en  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ruta_convocatoria_pk PRIMARY KEY (id_convocatoria, version),
  CONSTRAINT ruta_convocatoria_clase_es_una_de_las_cuatro
    CHECK (clase IN ('concesion_directa', 'concurrencia_competitiva', 'convenio', 'sin_determinar')),
  CONSTRAINT ruta_convocatoria_version_no_vacia CHECK (version <> ''),
  CONSTRAINT ruta_convocatoria_regla_no_vacia CHECK (regla <> ''),
  CONSTRAINT ruta_convocatoria_metodo_no_vacio CHECK (metodo <> '')
);
