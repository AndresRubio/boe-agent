-- 0042_corridas.sql -- la tabla de corridas de la tubería programada (unidad T2).
--
-- Una fila en `corrida` por cada pasada de la tubería, una en `corrida_fuente`
-- por cada fuente que la pasada tocó y una en `publicacion` por cada destino
-- al que se publicó el volcado. Nada actualiza ni borra una fila: la
-- tubería sólo inserta, y lo que la corrida siguiente necesita saber (un
-- bloqueo de hoy, el corte de la última proyección terminada, los días por
-- proyectar, el día en que paró una fuente) se lee de la fila más nueva.
--
-- Por qué tres tablas (diseño de T2 §2.1, DT2-1): el código lee por fuente y
-- quiere columnas con tipo y con `CHECK`; la publicación ocurre después de
-- escribir la fila de la corrida, porque el volcado tiene que llevar la fila
-- de la corrida que lo produjo. `cuentas` guarda lo que sólo leen personas,
-- para que su forma pueda crecer sin otra migración.
--
-- `maquina` y su `CHECK` están aquí para T3: añadir la columna después
-- costaría una migración propia. Desde T2c el rol de las páginas de la demo lee
-- cuatro columnas de `corrida` (`roles_demo.sql`, `COLUMNAS_DE_LA_WEB`); el chat
-- no recibe nada. Ninguna tabla lleva índice (crecen una fila al día).

CREATE TABLE corrida (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  maquina           text NOT NULL,
  imagen            text NOT NULL,          -- el commit del que salió la imagen
  empezada_en       timestamptz NOT NULL,   -- el reloj de la base al empezar
  acabada_en        timestamptz NOT NULL DEFAULT now(),
  hoy               date NOT NULL,          -- el día en Madrid al empezar
  semanal           boolean NOT NULL,       -- las fases semanales llegaron al final
  resultado         text NOT NULL,
  copia_de_seguridad text,                  -- el nombre de la copia; NULL si no se hizo
  avisos            text[] NOT NULL,        -- lo que va al dueño, como claves estables
  cuentas           jsonb NOT NULL,         -- cuentas y segundos por paso, para personas
  CONSTRAINT corrida_maquina_en_el_conjunto
    CHECK (maquina IN ('mac', 'aws')),
  CONSTRAINT corrida_resultado_en_el_conjunto
    CHECK (resultado IN ('al_dia', 'incompleta', 'fallida', 'parada_dura', 'rechazada')),
  CONSTRAINT corrida_acaba_despues_de_empezar
    CHECK (acabada_en >= empezada_en)
);

CREATE TABLE corrida_fuente (
  corrida_id        bigint NOT NULL REFERENCES corrida (id),
  fuente            text NOT NULL,
  desde             text,                   -- la ventana reclamada, días ISO; NULL si se omitió
  hasta             text,
  omitida           text,                   -- por qué la fuente no corrió, o NULL
  pasadas           integer NOT NULL,
  peticiones        integer NOT NULL,
  parada            text,
  dia_parado        text,                   -- el día devuelto al parar
  dias_cerrados     integer NOT NULL,
  dias_hechos       integer NOT NULL,
  dias_repaginados  integer,                -- BDNS: días cuyo conteo se movió
  parada_dura       text,                   -- el nombre de la clase, o NULL
  corte_de_proyeccion timestamptz,          -- el reloj al leer sus días; NULL si no proyectó
  proyeccion_terminada boolean NOT NULL,
  sin_proyectar     text[] NOT NULL,        -- días por proyectar, para la corrida siguiente
  PRIMARY KEY (corrida_id, fuente),
  CONSTRAINT corrida_fuente_fuente_en_el_conjunto
    CHECK (fuente IN ('bdns', 'boe')),
  CONSTRAINT corrida_fuente_parada_en_el_conjunto
    CHECK (parada IN ('bloqueo', 'tope', 'fallos_seguidos'))
);

CREATE TABLE publicacion (
  corrida_id        bigint NOT NULL REFERENCES corrida (id),
  destino           text NOT NULL,
  hecha_en          timestamptz NOT NULL DEFAULT now(),
  sha256            text NOT NULL,
  bytes             bigint NOT NULL,
  PRIMARY KEY (corrida_id, destino),
  CONSTRAINT publicacion_destino_en_el_conjunto
    CHECK (destino IN ('volcado', 'copia_local')),
  CONSTRAINT publicacion_no_vacia
    CHECK (bytes > 0)
);
