-- L0: una fila por página HTTP traída, con sus registros supervivientes
-- re-serializados canónicamente y hasheados.
--
-- L0 es una capa de REDACCIÓN, no los bytes crudos de la respuesta
-- (docs/superpowers/specs/ingestion/07-layers.md). El filtro de personas
-- físicas corre en el borde de ingesta, *antes* de esta tabla: lo que aquí
-- se guarda son las organizaciones supervivientes, re-serializadas por
-- nosotros. Ninguna persona física llega a disco en ninguna capa, que es
-- la restricción vinculante del proyecto. La consecuencia, dicha en voz
-- alta porque es incómoda: repetir el `source_url` de una fila devuelve
-- más registros de los que la fila contiene -- 600 frente a 291 para el
-- 2026-09-03 --, y esa divergencia es deliberada, no una corrupción.
--
-- El grano es (fuente, endpoint, ventana, pagina, fetched_at): una fila =
-- una petición HTTP, así que la procedencia es 1:1 con ella. La detección
-- de correcciones por registro vive en L1, donde ya está el versionado.
--
-- `contenido` es `text` y NO `jsonb`, deliberadamente. jsonb reordena las
-- claves y descarta el espacio insignificante: los bytes que devolvería no
-- serían los bytes que se hashearon, y cada re-ejecución parecería un
-- cambio. El hash es sobre *nuestra* serialización -- eso es lo que la
-- convierte en algo que hay que mantener determinista -- así que la
-- columna tiene que conservar los bytes exactos. Se pierde la posibilidad
-- de consultar dentro con operadores JSON; L1 es la capa que existe para
-- eso.
--
-- Sin `valid_from`/`valid_to`/`ingested_at`, a diferencia de las ocho
-- tablas de taxonomía: una fila de L0 no se sustituye nunca por otra, así
-- que no hay intervalo de vigencia que cerrar. Una página cuyo contenido
-- cambie añade una fila nueva con otro `fetched_at`, y las dos son
-- observaciones válidas de dos momentos distintos. El estado actual de una
-- página es su fila de `fetched_at` más alto, no una fila marcada.
--
-- `fetched_at` toma `now()` al escribir, que es el instante de la petición
-- salvo por los milisegundos que van de recibir la respuesta a confirmar
-- la fila. Se nombra por lo que significa -- cuándo se le pidió esto a la
-- fuente -- y no por cuándo se escribió, porque es lo primero lo que hace
-- falta para interpretar el dato.

CREATE TABLE l0_paginas (
  id                    bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fuente                text        NOT NULL,
  endpoint              text        NOT NULL,
  ventana               text        NOT NULL,
  pagina                integer     NOT NULL,
  fetched_at            timestamptz NOT NULL DEFAULT now(),
  contenido             text        NOT NULL,
  content_hash          text        NOT NULL,
  registros             integer     NOT NULL,
  registros_descartados integer     NOT NULL,
  source_url            text        NOT NULL,
  parser_version        text        NOT NULL,

  -- El grano, declarado en el esquema y no solo en la documentación.
  CONSTRAINT l0_paginas_grano
    UNIQUE (fuente, endpoint, ventana, pagina, fetched_at),

  CONSTRAINT l0_paginas_pagina_no_negativa
    CHECK (pagina >= 0),

  -- `registros = 0` es legítimo y tiene que poder guardarse: una página
  -- entera de personas físicas deja cero supervivientes y un contador de
  -- descartes alto. En los días grandes (2025-12-01, ~94 % personas
  -- físicas) habrá páginas así, y no guardarlas perdería justo la cifra
  -- que permite declarar la cobertura. No contradice el invariante "un
  -- resultado vacío es un error, no un dato": ahí el vacío llega de la
  -- fuente; aquí lo produce nuestro filtro y viene explicado por
  -- `registros_descartados`.
  CONSTRAINT l0_paginas_registros_no_negativos
    CHECK (registros >= 0),
  CONSTRAINT l0_paginas_descartados_no_negativos
    CHECK (registros_descartados >= 0),

  -- Una página que ni conserva ni descarta nada no es una página: el
  -- recorrido no llama a guardar con el `content` vacío.
  CONSTRAINT l0_paginas_pagina_no_vacia
    CHECK (registros + registros_descartados > 0),

  -- sha256 en hexadecimal. Un hash truncado o de otro algoritmo haría que
  -- la comparación de "sin cambios" comparase cosas distintas.
  CONSTRAINT l0_paginas_hash_es_sha256_hex
    CHECK (content_hash ~ '^[0-9a-f]{64}$')
);
