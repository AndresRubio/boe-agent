-- 0012_convocantes.sql -- la dimensión de pagador de BDNS (S5).
--
-- Recoge el aplazamiento que `0007_l1_concesiones.sql`, apartado (d), deja
-- dicho con nombre: allí `nivel1`/`nivel2`/`nivel3` se guardan CRUDOS y la
-- clave normalizada "es otra unidad (S5)". Esta es.
--
-- Qué NO hace, y es deliberado:
--
--   (a) NO toca `concesion`. Ni columna nueva, ni FK en ninguno de los dos
--   sentidos. El motivo es el que `01-model.md` da para `-> entidad`: una
--   FK invierte el orden de escritura y dejaría L1 sin poder escribirse
--   hasta que estuviera poblada una tabla DERIVADA de L1. Lo que sustituye
--   a la FK es un test: tras proyectar, todo triple crudo de una
--   `concesion` vigente tiene fila en `convocante_grafia`.
--
--   (b) NO versiona. Estas dos tablas son derivadas y recomputables: su
--   historia ya está en la de `concesion`. Sin `content_hash`, sin
--   `valid_from`, sin `valid_to`, sin lápida. Una lápida aquí no
--   significaría nada: un convocante no desaparece de la fuente, deja de
--   aparecer entre las filas vigentes, y eso ya se ve en su recuento a cero.
--
--   (c) NO pone CHECK sobre los valores de `nivel1`. En las dos poblaciones
--   medidas son cuatro y sólo cuatro (ESTADO, AUTONOMICA, LOCAL, OTROS),
--   y aun así no se cierra el conjunto: el día que la fuente publique un
--   quinto, un CHECK en un fichero congelado aborta la proyección y no hay
--   más remedio que otra migración. En su lugar el comando PUBLICA el
--   recuento de primeros niveles distintos, para que un quinto se vea.
--
-- Población y denominador de las cifras de este fichero, medidas el
-- 2026-09-22 en lectura contra la base de desarrollo (enero de 2025
-- cargado, `PROGRESS.md` §16), sobre las 41.170 filas VIGENTES de
-- `concesion` -- no sobre los 2.468.555 registros recibidos, que incluyen
-- 2.427.385 personas físicas descartadas en el borde y que nunca llegan
-- aquí. Donde se compara con la fixture de un día
-- (`tests/fixtures/concesiones_2026-09-03.json`, 291 organizaciones de 600
-- recibidas) se dice cuál es cuál: son mediciones distintas, no la misma
-- cifra redondeada de dos maneras.
--
--   421 convocantes distintos de 41.170 filas vigentes.
--   `nivel2` NULL en 0 de 41.170 (y en 0 de 291): el esquema lo permite,
--     la población no lo ha enseñado nunca, y sus tests son sintéticos.
--   `nivel3` NULL en 251 de 41.170 (0,610 %) = 12 de los 421 convocantes.
--   `codigo_invente` NULL en 26.575 de 41.170 (64,55 %); lo llevan 66 de
--     los 421 convocantes (15,68 %). En la fixture, 199 de 291 (68,38 %).
--     La cifra de corpus que cita `05-scope-rules.md` (67,8 %) es una
--     TERCERA población, de 12 días de 2025: se compara, no se sustituye.
--   `codigo_invente` en conflicto dentro de un convocante: 0 de 421 y 0 de
--     48. Por eso vive aquí como columna llana -- y por eso el proyector
--     RECHAZA en vez de arbitrar el día que sean dos.
--
-- La decisión portante: la clave es una columna GENERADA, no una UNIQUE de
-- tres columnas. Una UNIQUE de tres columnas no restringe nada cuando dos
-- son nulables -- en Postgres los NULL son distintos entre sí por defecto,
-- así que los 12 convocantes con `nivel3` NULL podrían insertarse dos
-- veces y la restricción lo permitiría, en silencio, justo sobre las filas
-- frágiles. Se descartan las dos alternativas: `NULLS NOT DISTINCT`
-- clavaría un mínimo de Postgres 15 dentro de un fichero que nadie podrá
-- editar, y un centinela de cadena vacía re-crearía en `convocante` el bug
-- que `0007` prohíbe con `concesion_nivel3_no_vacio`. La columna generada
-- es el patrón de `entidad.clave` (`0008`), por sus mismos motivos: la
-- calcula la base, así que ningún INSERT puede escribirla distinta, y le
-- da al upsert una sola columna sobre la que arbitrar.

CREATE TABLE convocante (
  id             bigserial PRIMARY KEY,

  -- Los tres niveles YA normalizados por `dominio.convocante`. La base no
  -- normaliza: sólo junta. Una copia de la normalización en SQL sería una
  -- segunda definición de la clave, y divergiría.
  nivel1         text NOT NULL,
  nivel2         text,
  nivel3         text,

  -- La clave. `\x1f` separa niveles; `\x1e` marca el nivel que la fuente
  -- no publicó. Ninguno de los dos puede aparecer dentro de un nivel, y
  -- las CHECK de abajo lo comprueban en vez de suponerlo: medido, 0 de las
  -- 1.251 cadenas de nivel del corpus lleva ningún carácter de control.
  clave          text GENERATED ALWAYS AS (
                   nivel1 || E'\x1F' ||
                   coalesce(nivel2, E'\x1E') || E'\x1F' ||
                   coalesce(nivel3, E'\x1E')
                 ) STORED,

  -- El `codigoInvente` de la fuente donde lo hay. Nullable en 355 de los
  -- 421 convocantes medidos (84,32 %), y nada depende de él
  -- (`05-scope-rules.md`): es un puente futuro, no una clave.
  codigo_invente text,

  -- Recuentos de la proyección, recalculados enteros en cada pasada. Son
  -- de la población VIGENTE: un convocante que deja de aparecer conserva
  -- su fila con estos a cero, nunca se borra.
  concesiones_vigentes      integer NOT NULL,
  ayuda_equivalente_vigente numeric NOT NULL,
  grafias                   integer NOT NULL,

  CONSTRAINT convocante_clave_unica UNIQUE (clave),
  CONSTRAINT convocante_nivel1_no_vacio CHECK (nivel1 <> ''),
  CONSTRAINT convocante_nivel2_no_vacio CHECK (nivel2 IS NULL OR nivel2 <> ''),
  CONSTRAINT convocante_nivel3_no_vacio CHECK (nivel3 IS NULL OR nivel3 <> ''),
  CONSTRAINT convocante_niveles_sin_control
    CHECK (coalesce(nivel1, '') || coalesce(nivel2, '') || coalesce(nivel3, '')
           !~ '[\x00-\x1f]'),
  CONSTRAINT convocante_codigo_invente_no_vacio
    CHECK (codigo_invente IS NULL OR codigo_invente <> ''),
  CONSTRAINT convocante_concesiones_no_negativas CHECK (concesiones_vigentes >= 0),
  CONSTRAINT convocante_grafias_positivas CHECK (grafias >= 1),
  -- Ni NaN ni Infinity: en el orden de `numeric`, NaN compara como MAYOR
  -- que cualquier finito, así que un `>= 0` desnudo los deja pasar y una
  -- sola fila así convierte en NaN el `sum()` de toda la tabla. La forma
  -- es la de `0007`, literal, porque está medida: `x = x` NO sirve -- en
  -- `numeric`, al revés que en IEEE, `NaN = NaN` es `true` --, y `<> 'NaN'`
  -- sí. Es la guarda que `0010` no llevaba y `0007` sí.
  CONSTRAINT convocante_ayuda_finita
    CHECK (ayuda_equivalente_vigente >= 0
           AND ayuda_equivalente_vigente <> 'NaN'
           AND ayuda_equivalente_vigente < 'Infinity')
);

CREATE TABLE convocante_grafia (
  convocante_id  bigint NOT NULL REFERENCES convocante(id),

  -- El triple CRUDO, verbatim de la fuente. Es lo que `01-model.md` y
  -- `05-scope-rules.md` piden retener, para los tres niveles y no sólo
  -- para el tercero.
  nivel1_raw     text NOT NULL,
  nivel2_raw     text,
  nivel3_raw     text,

  clave_grafia   text GENERATED ALWAYS AS (
                   nivel1_raw || E'\x1F' ||
                   coalesce(nivel2_raw, E'\x1E') || E'\x1F' ||
                   coalesce(nivel3_raw, E'\x1E')
                 ) STORED,

  veces          integer NOT NULL,

  CONSTRAINT convocante_grafia_grano PRIMARY KEY (convocante_id, clave_grafia),
  CONSTRAINT convocante_grafia_nivel1_no_vacio CHECK (nivel1_raw <> ''),
  CONSTRAINT convocante_grafia_nivel2_no_vacio
    CHECK (nivel2_raw IS NULL OR nivel2_raw <> ''),
  CONSTRAINT convocante_grafia_nivel3_no_vacio
    CHECK (nivel3_raw IS NULL OR nivel3_raw <> ''),
  CONSTRAINT convocante_grafia_veces_no_negativas CHECK (veces >= 0)
);

-- El único índice que una consulta de verdad necesita: el join desde
-- `concesion` es por el triple CRUDO, con igualdad exacta y sin evaluar
-- ninguna normalización en SQL.
CREATE UNIQUE INDEX convocante_grafia_por_triple
  ON convocante_grafia (clave_grafia);
