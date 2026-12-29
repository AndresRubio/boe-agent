-- 0013_organos.sql -- la dimensión de pagador de BOE (S7) y el cierre del
-- hallazgo F6 que `0012` dejó abierto.
--
-- El comprador del BOE no lleva ninguna columna en `contrato` hoy: no
-- `nif_organo`, no `organo_raw`, no `nuts`, no `departamento`. La unidad
-- 16 (`00-decisions.md`) colapsó `anuncio` y `lote` dentro de `contrato` y
-- el comprador se cayó con los campos de la puja que esa decisión sí
-- nombraba -- nadie lo apuntó porque nada lo comprobaba. Este fichero le da
-- al comprador cinco columnas nuevas en `contrato`, y le da a esas columnas
-- una dimensión: `organo`, una fila por `nif_organo` publicado, y
-- `organo_grafia`, una fila por cada `(nombre, nuts, departamento)`
-- observado bajo ese NIF.
--
-- Diseño: `docs/superpowers/specs/2026-09-22-unidad-s7-organo-design.md`.
--
-- ## Las dos poblaciones medidas, y de cuál es cada cifra
--
-- Todo lo de abajo sale de las 47 XML de `tests/fixtures/boe/anuncios/`
-- (más `regresion/BOE-B-2026-29418.xml`, excluida de todo recuento), medido
-- el 2026-09-22 con cero peticiones en red y cero escrituras -- diseño §8.
-- Dos poblaciones, de tamaño distinto, y ninguna cifra de una se presenta
-- como si fuera de la otra:
--
--   Población A -- las 47 announcements (incluye `Licitación` y `Otros`,
--     que `contrato` nunca guarda).
--   Población B -- las 30 filas de `contrato` que esas 47 producen vía
--     `boe_agent.parseo.anuncios.parsear` (diseño §1.0).
--
--   Bloque «1. Poder adjudicador» / `nif_organo` presente: 43 de 47 (A),
--     30 de 30 (B).
--   `nif_organo` distintos: 26 (A), 18 (B).
--   `<departamento codigo>` distintos: 15 (A), 12 (B).
--   `nif_organo` que no cumple `dominio.nif.CIF`: 0 de 26 (A), 0 de 18 (B).
--   `nif_organo` con máscara (`*`): 0 de 26 (A), 0 de 18 (B).
--   NIFs bajo más de un `nombre`: 3 de 26 (A, 11,54%), 1 de 18 (B, 5,56%).
--   NIFs bajo más de un `nuts`: 1 de 26 (A, 3,85%), 1 de 18 (B, 5,56%).
--   NIFs bajo más de un `<departamento codigo>`: 0 (A), 0 (B).
--   `<departamento codigo>` bajo más de un nombre: 0 de 15 (A), 0 de 12 (B).
--
-- ## (a) Por qué las columnas del comprador son un `ALTER TABLE` y no una
--       edición de `0010`
--
-- `0010` no está aplicada en ninguna base persistente y por tanto SIGUE
-- siendo editable -- y aun así no se edita. Editarla no dejaría rastro de
-- cuándo llegó el comprador, y la licencia para editar una migración
-- descansa en un hecho que este repositorio ya recordó mal una vez
-- (`estado-actual.md`, la corrección de `ofertas_recibidas` del
-- 2026-09-17, que se apoyaba en una lectura de `0007`/`0008` que
-- `PROGRESS.md` §20 encontró equivocada desde el 2026-09-14). Un fichero
-- numerado nuevo deja un registro auditable; una edición en el sitio no
-- deja ninguno. Diseño DS7-1.
--
-- ## (b) Por qué `nif_organo` es nullable
--
-- 29 de 29 formalizaciones de la población A llevan comprador, y 4 de 47
-- announcements prueban que el bloque es opcional en la plantilla (ninguna
-- de las cuatro es una formalización: diseño §1.2). Una formalización sin
-- comprador se guarda y se cuenta, nunca se pone en cuarentena --
-- `0010`'s `contrato_cuarentena_invariante_conocido` es un conjunto cerrado
-- que este fichero no reabre, y un comprador ausente no es ninguno de sus
-- tres invariantes ("sin adjudicatarios", "sin importe", "xml ilegible").
--
-- ## (c) Por qué `nif_organo` no lleva CHECK de formato
--
-- 26 de 26 NIFs de comprador cumplen `dominio.nif.CIF` -- pero la columna
-- vecina para el adjudicatario admite máscaras a propósito (`0010`), y una
-- CHECK de formato congelada sobre dos días de corpus es la misma apuesta
-- que ese fichero ya rechazó. Lo que lleva es `nif_organo <> ''` (una
-- cadena vacía no es un dato, la misma regla I1 de `0007`) y el recuento de
-- filas que no cumplan `CIF` lo publica el comando, no una CHECK.
--
-- ## (d) Por qué `organo` no lleva `nombre` ni `nuts`
--
-- Tres NIFs de 26 (diseño §1.3) publican más de un nombre, y uno de ellos
-- también más de un NUTS -- distintas unidades internas de una misma
-- persona jurídica, no una grafía que haya derivado:
--
--   `Q2826000H` -- "Dirección del Servicio de Gestión Económica de la
--     Agencia Estatal de la Administración Tributaria" (NUTS `ES300`) y
--     "Delegación Especial de la Agencia Estatal de Administración
--     Tributaria en Cataluña" (NUTS `ES511`).
--   `Q2801660H` -- "ADIF - Presidencia" y "ADIF -Consejo de Administración".
--   `Q2820002J` -- "Dirección General del CIEMAT" y "Secretaría General del
--     CIEMAT".
--
-- Una columna escalar tendría que arbitrar entre valores igualmente reales
-- publicados por la misma fuente. En vez de eso baja a `organo_grafia`, una
-- fila por combinación observada, y `organo` se queda sólo con lo que el
-- corpus muestra que es de verdad una función del NIF. Diseño DS7-2.
--
-- ## (e) Por qué `dominio_politica` es `integer NOT NULL` con `0` = no
--       mapeado
--
-- El codominio es el id de `finalidad` (1..21, `tests/fixtures/finalidades.json`),
-- no texto: la razón de ser de la columna es un eje común con
-- `concesion.finalidad`, y si un lado guarda `9` y el otro `'SANIDAD'` todo
-- cruce necesita un paso de traducción que alguien puede hacer mal. `0` cae
-- fuera de ese rango y no puede colisionar. No lleva cota superior -- ese
-- fue el error de DS5-4, cerrar un conjunto dentro de un fichero congelado
-- -- y lo que la sustituye es el comando publicando el recuento de valores
-- distintos, para que un área 22 se vea en vez de abortar. Tampoco lleva FK
-- a `finalidades`: esa tabla es versionada, con varias filas por id, así
-- que no hay una sola fila a la que apuntar (el mismo motivo que
-- `regiones.id_padre` en `04-taxonomias.md`). Diseño §3.4, DS7-4.
--
-- `organo_grafia.organo_raw` es nullable porque el parser publica
-- `nif_organo` y `organo_raw` de forma independiente, así que un comprador
-- con NIF y sin nombre es publicable.
--
-- ## (f) El cierre de F6, y por qué vive aquí
--
-- `0012` le dio a `convocante` una CHECK de control de caracteres sobre sus
-- tres niveles NORMALIZADOS (`convocante_niveles_sin_control`) y no le dio
-- ninguna a las cuatro columnas CRUDAS de `convocante_grafia` -- verificable
-- con `grep CONSTRAINT migraciones/0012_convocantes.sql`. Un `\x1F` o un
-- `\x1E` dentro de un nivel crudo se absorbería en la codificación de
-- `clave_grafia` y dos triples crudos distintos podrían producir una sola
-- clave, en silencio, en la tabla cuyo único trabajo es retener lo que la
-- fuente publicó. `0012` está aplicada y su checksum cubre el fichero
-- entero -- no se puede corregir ahí. Se corrige aquí, con una
-- `ALTER TABLE ... ADD CONSTRAINT` sobre una tabla que nada ha escrito
-- todavía. Diseño §4.5, DS7-7.

ALTER TABLE contrato
  ADD COLUMN nif_organo          text,
  ADD COLUMN organo_raw          text,
  ADD COLUMN nuts_organo         text,   -- del ÓRGANO; `lote.nuts` sería otro hecho
  ADD COLUMN departamento_codigo text,
  ADD COLUMN departamento_raw    text;

ALTER TABLE contrato
  ADD CONSTRAINT contrato_nif_organo_no_vacio
    CHECK (nif_organo IS NULL OR nif_organo <> ''),
  ADD CONSTRAINT contrato_organo_raw_no_vacio
    CHECK (organo_raw IS NULL OR organo_raw <> ''),
  ADD CONSTRAINT contrato_nuts_organo_no_vacio
    CHECK (nuts_organo IS NULL OR nuts_organo <> ''),
  ADD CONSTRAINT contrato_departamento_codigo_no_vacio
    CHECK (departamento_codigo IS NULL OR departamento_codigo <> ''),
  ADD CONSTRAINT contrato_departamento_raw_no_vacio
    CHECK (departamento_raw IS NULL OR departamento_raw <> '');

CREATE TABLE organo (
  nif_organo          text PRIMARY KEY,
  departamento_codigo text,
  dominio_politica    integer NOT NULL,
  contratos_vigentes  integer NOT NULL,
  importe_adjudicacion_vigente numeric NOT NULL,
  grafias             integer NOT NULL,

  CONSTRAINT organo_nif_no_vacio CHECK (nif_organo <> ''),
  -- La misma guarda que `0012` no le dio a `convocante_grafia` y este
  -- fichero corrige por partida doble: aquí sobre la CLAVE misma de
  -- `organo`, que no es generada y por tanto no tiene una CHECK que la
  -- proteja por construcción.
  CONSTRAINT organo_sin_control CHECK (nif_organo !~ '[\x00-\x1f]'),
  CONSTRAINT organo_departamento_codigo_no_vacio
    CHECK (departamento_codigo IS NULL OR departamento_codigo <> ''),
  CONSTRAINT organo_dominio_no_negativo CHECK (dominio_politica >= 0),
  CONSTRAINT organo_contratos_no_negativos CHECK (contratos_vigentes >= 0),
  CONSTRAINT organo_grafias_positivas CHECK (grafias >= 1),
  -- Ni NaN ni Infinity, forma literal de `convocante_ayuda_finita` (`0012`)
  -- y de `contrato_importe_positivo` (`0010`): medido en este mismo
  -- proyecto que `'NaN'::numeric >= 0` es `true`, así que un `>= 0` desnudo
  -- deja pasar una fila que convierte en NaN el `sum()` de toda la tabla.
  CONSTRAINT organo_importe_finito
    CHECK (importe_adjudicacion_vigente >= 0
       AND importe_adjudicacion_vigente <> 'NaN'
       AND importe_adjudicacion_vigente < 'Infinity')
);

CREATE TABLE organo_grafia (
  nif_organo              text NOT NULL REFERENCES organo(nif_organo),

  -- El cuádruple CRUDO, verbatim de la fuente -- diseño §1.3: el grano de
  -- la fuente es más fino que su propia clave, y esto es lo que lo retiene.
  -- `organo_raw` es nullable porque el parser publica `nif_organo` y
  -- `organo_raw` de forma independiente: un comprador con NIF y sin nombre
  -- es publicable.
  organo_raw              text,
  nuts_raw                text,
  departamento_codigo_raw text,
  departamento_raw        text,

  -- `\x1F` separa los cuatro campos; `\x1E` marca el que la fuente no
  -- publicó -- la misma codificación de `convocante_grafia` (`0012`),
  -- importada en Python desde `dominio.convocante.SEPARADOR`/`AUSENTE` y no
  -- re-declarada aquí.
  clave_grafia            text GENERATED ALWAYS AS (
                            coalesce(organo_raw, E'\x1E') || E'\x1F' ||
                            coalesce(nuts_raw, E'\x1E') || E'\x1F' ||
                            coalesce(departamento_codigo_raw, E'\x1E') || E'\x1F' ||
                            coalesce(departamento_raw, E'\x1E')
                          ) STORED,

  veces                   integer NOT NULL,

  CONSTRAINT organo_grafia_grano PRIMARY KEY (nif_organo, clave_grafia),
  CONSTRAINT organo_grafia_organo_raw_no_vacio
    CHECK (organo_raw IS NULL OR organo_raw <> ''),
  CONSTRAINT organo_grafia_nuts_raw_no_vacio
    CHECK (nuts_raw IS NULL OR nuts_raw <> ''),
  CONSTRAINT organo_grafia_departamento_codigo_raw_no_vacio
    CHECK (departamento_codigo_raw IS NULL OR departamento_codigo_raw <> ''),
  CONSTRAINT organo_grafia_departamento_raw_no_vacio
    CHECK (departamento_raw IS NULL OR departamento_raw <> ''),
  -- El cierre de F6 (f), sobre esta tabla: `0012` le dio la equivalente a
  -- `convocante` y no a `convocante_grafia`. Aquí no se repite el olvido.
  CONSTRAINT organo_grafia_sin_control
    CHECK (coalesce(organo_raw,'') || coalesce(nuts_raw,'')
        || coalesce(departamento_codigo_raw,'') || coalesce(departamento_raw,'')
           !~ '[\x00-\x1f]'),
  CONSTRAINT organo_grafia_veces_no_negativas CHECK (veces >= 0)
);

CREATE INDEX organo_por_dominio ON organo (dominio_politica);

-- Lo que `0012` no le dio a esta tabla y no se le puede dar allí -- F6,
-- cerrado por `0013` sobre `0012` sin tocar `0012` (f), arriba.
ALTER TABLE convocante_grafia
  ADD CONSTRAINT convocante_grafia_sin_control
    CHECK (coalesce(nivel1_raw,'') || coalesce(nivel2_raw,'')
        || coalesce(nivel3_raw,'') !~ '[\x00-\x1f]');
