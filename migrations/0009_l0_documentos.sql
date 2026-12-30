-- L0 para documentos enteros: una fila por documento traído del BOE.
--
-- **Esta tabla NO es una capa de redacción, y su hermana sí.** Es la única
-- divergencia importante entre las dos, y se dice aquí porque
-- `0004_l0_paginas.sql` -- que afirma lo contrario para sí misma -- está
-- aplicada y su checksum cubre el fichero entero, comentarios incluidos:
-- no se puede editar nunca más. Así que este encabezado es el único sitio
-- dentro de `migraciones/` donde puede constar la diferencia.
--
--   l0_paginas      BDNS. El filtro de personas físicas corre ANTES, así que
--                   lo guardado es nuestra re-serialización de los
--                   supervivientes y el hash es sobre NUESTROS bytes.
--                   Repetir `source_url` devuelve MÁS registros de los que
--                   la fila contiene (600 frente a 291).
--   l0_documentos   BOE. No corre ningún filtro en el borde: en el BOE se
--                   quedan todos los adjudicatarios (05-scope-rules.md), que
--                   es la regla contraria a la de BDNS y una decisión del
--                   propietario, no una omisión. Así que `contenido` son los
--                   bytes exactos que mandó la fuente y el hash es sobre
--                   ellos. Repetir `source_url` devuelve EXACTAMENTE lo
--                   almacenado.
--
-- Consecuencia dicha en voz alta: algunos adjudicatarios del BOE son
-- personas físicas (autónomos que contratan con el Estado). Se conservan
-- porque el Estado los publica por obligación legal y su contrato es gasto
-- público. En git no entra ninguno: toda fixtura comprometida fabrica cada
-- nombre de persona física (decisión D7-7, 2026-09-16).
--
-- El grano es (fuente, endpoint, ventana, documento_id, fetched_at): una
-- fila = una petición HTTP. Sin `page_size` ni `total_elements` porque el
-- BOE no pagina: son 1 sumario + N documentos, cada uno entero. Sin
-- `registros` ni `registros_descartados` porque valdrían 1 y 0 en todas las
-- filas, y una columna con un solo valor posible no dice nada e invita a
-- sumarla.
--
-- `contenido` es `text` y no `xml`: el tipo `xml` de Postgres normaliza, y
-- los bytes que devolvería no serían los que se hashearon.
--
-- Sin `valid_from`/`valid_to`/`ingested_at`, igual que `l0_paginas`: una
-- fila de L0 no se sustituye nunca. Un documento que cambie añade una
-- observación con otro `fetched_at`, y las dos son válidas.

CREATE TABLE l0_documentos (
  id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fuente         text        NOT NULL,
  endpoint       text        NOT NULL,
  ventana        text        NOT NULL,
  documento_id   text        NOT NULL,
  fetched_at     timestamptz NOT NULL DEFAULT now(),
  contenido      text        NOT NULL,
  content_hash   text        NOT NULL,
  source_url     text        NOT NULL,
  parser_version text        NOT NULL,

  CONSTRAINT l0_documentos_grano
    UNIQUE (fuente, endpoint, ventana, documento_id, fetched_at),

  -- sha256 en hexadecimal.
  CONSTRAINT l0_documentos_hash_es_sha256_hex
    CHECK (content_hash ~ '^[0-9a-f]{64}$'),

  -- A diferencia de una página de L0, un documento vacío NUNCA es legítimo:
  -- allí el vacío lo puede producir nuestro filtro (una página entera de
  -- personas físicas), y aquí no hay filtro que lo produzca.
  CONSTRAINT l0_documentos_contenido_no_vacio
    CHECK (length(contenido) > 0),

  -- Dos endpoints existen. Un tercero significa que alguien cambió el grano.
  CONSTRAINT l0_documentos_endpoint_conocido
    CHECK (endpoint IN ('sumario', 'anuncio')),

  -- El par (endpoint, prefijo) es la clave. Un sumario archivado como
  -- anuncio corrompe la diferencia de conjuntos de la cobertura en silencio:
  -- el conjunto almacenado tendría un elemento de más que no está declarado,
  -- y el que falta de verdad no se vería.
  CONSTRAINT l0_documentos_prefijo_concuerda_con_endpoint
    CHECK (
      (endpoint = 'sumario' AND documento_id LIKE 'BOE-S-%')
      OR
      (endpoint = 'anuncio' AND documento_id LIKE 'BOE-B-%')
    ),

  CONSTRAINT l0_documentos_ventana_es_fecha_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),

  -- El año dentro del identificador tiene que ser el de la ventana. Caza un
  -- día traído a la ventana equivocada, que si no la cobertura por
  -- diferencia de conjuntos daría por completo.
  CONSTRAINT l0_documentos_anio_concuerda_con_ventana
    CHECK (split_part(documento_id, '-', 3) = left(ventana, 4))
);

CREATE INDEX l0_documentos_por_ventana
  ON l0_documentos (fuente, endpoint, ventana);
