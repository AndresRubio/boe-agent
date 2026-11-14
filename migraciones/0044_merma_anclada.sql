-- 0044_merma_anclada.sql -- el recorte de L0 que leyó cada proyección de un día de
-- BDNS, para anclar la cota de una merma (diseño B6 §2.2, decisión DB6-11), y la
-- merma que una persona acepta para un día (diseño B6 §2.3, decisión DB6-12).
--
-- ## (a) Para qué
--
-- Una merma confirmada admite tantas lápidas como registros menos declara la
-- fuente frente al día que L1 reflejaba. Ese día es el total del recorte que leyó
-- la última proyección de la ventana que llegó a confirmarse, y esta tabla lo
-- guarda: una fila por cada recorte distinto que una proyección confirmó, con su
-- `total_elements` y el `fetched_at` de su página más nueva (`observada_en`). El
-- ancla de una ventana es su fila más nueva. La escribe `db/mermas.py`, dentro de
-- la transacción de la proyección, y sólo cuando el recorte leído no es el de la
-- fila más nueva: proyectar el mismo L0 otra vez no escribe nada.
--
-- ## (b) Por qué guardada
--
-- Derivarla de las vigencias de L1 no sirve: una proyección que no escribe nada no
-- deja rastro, así que un cambio sólo en personas físicas dejaría el ancla en una
-- observación vieja y aflojaría la cota. Tampoco sirve la historia de L0: el total
-- inmediatamente anterior dejaba atascada para siempre una merma que se recupera
-- en parte, y el mayor total declarado dimensionaba la cota con una merma aplicada
-- hace tiempo (`PROGRESS.md` §103).
--
-- ## (c) Lo que no hace
--
-- No rellena filas para las ventanas ya proyectadas: afirmaría, para una ventana
-- cuya merma ya está en L0 y aún no se ha proyectado, un ancla que ninguna
-- proyección leyó. Hasta su primera proyección con esta tabla, el ancla de una
-- ventana sin fila es el total de la observación de L0 anterior al recorte
-- (`Declaracion.total_anterior`). Nada actualiza ni borra una fila. Ningún rol de
-- la demo la lee; el rol de la tubería la escribe por sus derechos por defecto
-- (`despliegue/rol_tuberia.sql`).
--
-- ## (d) merma_aceptada
--
-- Lo que una persona que ha mirado la fuente acepta para un día de BDNS y la regla
-- automática no puede aplicar: una merma por encima de su cota, o un día que la
-- fuente declara vacío (`proyeccion --aceptar-merma AAAA-MM-DD TOTAL "motivo"`). Una
-- fila por aceptación: el día, el total que la persona vio (el del recorte vigente,
-- o 0), el instante y el motivo. La escribe `db/mermas.py` en la misma transacción
-- que la proyección que la aplica. Una aceptación vale mientras sea más nueva que la
-- página más nueva de L0 de la ventana: en cuanto un recorrido escribe otra, el
-- recorte vuelve a hablar. Es de sólo inserciones y ningún rol de la demo la lee.

CREATE TABLE recorte_proyectado (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fuente            text NOT NULL,
  endpoint          text NOT NULL,
  ventana           text NOT NULL,          -- el día, ISO
  total_elements    integer NOT NULL,       -- el total que declara el recorte leído
  observada_en      timestamptz NOT NULL,   -- el `fetched_at` de su página más nueva
  proyectada_en     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT recorte_proyectado_fuente_no_vacia
    CHECK (fuente <> ''),
  CONSTRAINT recorte_proyectado_endpoint_no_vacio
    CHECK (endpoint <> ''),
  CONSTRAINT recorte_proyectado_ventana_es_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),
  CONSTRAINT recorte_proyectado_total_no_negativo
    CHECK (total_elements >= 0)
);

-- La fila más nueva de una ventana: `ORDER BY id DESC LIMIT 1` sobre su prefijo.
CREATE INDEX recorte_proyectado_por_ventana_idx
  ON recorte_proyectado (fuente, endpoint, ventana, id);

CREATE TABLE merma_aceptada (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fuente            text NOT NULL,
  endpoint          text NOT NULL,
  ventana           text NOT NULL,          -- el día, ISO
  total_elements    integer NOT NULL,       -- el total que la persona vio: el del recorte, o 0
  aceptada_en       timestamptz NOT NULL DEFAULT now(),
  motivo            text NOT NULL,          -- por qué se acepta, en palabras de quien lo acepta
  CONSTRAINT merma_aceptada_fuente_no_vacia
    CHECK (fuente <> ''),
  CONSTRAINT merma_aceptada_endpoint_no_vacio
    CHECK (endpoint <> ''),
  CONSTRAINT merma_aceptada_ventana_es_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),
  CONSTRAINT merma_aceptada_total_no_negativo
    CHECK (total_elements >= 0),
  CONSTRAINT merma_aceptada_motivo_no_vacio
    CHECK (btrim(motivo) <> '')
);

-- La aceptación más nueva de una ventana: `ORDER BY id DESC LIMIT 1` sobre su prefijo.
CREATE INDEX merma_aceptada_por_ventana_idx
  ON merma_aceptada (fuente, endpoint, ventana, id);
