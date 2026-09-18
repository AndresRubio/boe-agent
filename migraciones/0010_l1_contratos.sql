-- L1 para contratos: una fila por adjudicatario y lote de un anuncio del BOE.
--
-- Hermana de `concesion` y **no** una fila suya, por la misma razón por la que
-- `l0_documentos` es hermana de `l0_paginas`: una subvención y un contrato no
-- comparten grano ni reglas. Una concesión tiene un beneficiario y dos
-- importes (`importe` SOLO DETALLE, `ayuda_equivalente` AUTORITATIVO,
-- `02-importes.md`); un contrato tiene un lote, un adjudicatario por lote y
-- **un solo** importe que signifique algo.
--
-- ## La divergencia que más importa: aquí el `*` es legal
--
-- `0007` prohíbe el asterisco en cuatro columnas
-- (`concesion_beneficiario_sin_mascara` y hermanas) porque en BDNS una
-- máscara significa persona física y la restricción del propietario es que
-- ninguna se persista. **Aquí es al revés.** El BOE conserva a todos sus
-- adjudicatarios, autónomos incluidos, por decisión del propietario
-- (`05-scope-rules.md`), y además el propio BOE enmascara algunos NIF con la
-- misma convención que BDNS: medido el 2026-09-17 sobre los 30 contratos de
-- la fixtura, **4 (13,3%) traen el NIF enmascarado** -- `****6603*` -- al lado
-- de un nombre que la fuente sí publica entero.
--
-- Copiar aquí la CHECK de `0007` "por coherencia" rechazaría esas cuatro
-- filas. Se dice en este encabezado porque `0007` está aplicada y su checksum
-- cubre el fichero entero: no se puede anotar allí nunca más.
--
-- ## Por qué no hay ninguna columna de la puja
--
-- **La decisión 16** (`specs/storage/00-decisions.md`, *«winners and final
-- amounts only»*) descarta cuatro campos por su nombre:
-- `valor_oferta_mayor_coste`, `valor_oferta_menor_coste`,
-- `numero_ofertas_recibidas` y `numero_ofertas_pymes`. El propietario la
-- reafirmó el 2026-09-17: lo que se guarda es a cuánto y a quién se asigna el
-- dinero, no cómo evolucionan las pujas. `es_pyme` sobrevive allí porque
-- describe al **ganador**, no a los licitadores.
--
-- Hay además una razón medida, y **sólo alcanza a dos de los cuatro**: el
-- bloque `Valor de las ofertas` trae hasta tres campos que **no son
-- comparables entre sí** -- en 4 de 29 (13,8%) la seleccionada supera a la de
-- *mayor* coste, 627.792,00 € contra 32,45 €, porque son contratos a precio
-- unitario y las ofertas son tarifas--. El **recuento** de ofertas no tiene
-- ese defecto: es un entero comparable, y estuvo aquí como
-- `ofertas_recibidas` hasta el 2026-09-17, cuando esta migración todavía no se
-- había aplicado a ninguna base persistente. Salió por alcance, no por
-- calidad del dato.
--
-- Lo que eso cuesta está anotado en `specs/postproceso/04-metricas.md`
-- §*Removed by decision 16* -- la tasa de licitador único, 33,1% medida-- y
-- volver a traerlo es un `ALTER TABLE ... ADD COLUMN` en una migración nueva,
-- no una edición de ésta. `l0_documentos` conserva los bytes exactos, así que
-- el dato sigue estando: lo que no está es la columna que lo agregaría.
--
-- ## `lote` es texto, y `NULL` quiere decir algo
--
-- `NULL` = la fuente **no declaró lotes** (27 de 30 medidos). No se inventa un
-- lote `0`: eso afirmaría que hay uno.
--
-- Y es texto y no entero porque la numeración viene **rellenada con ceros** y
-- de forma desigual: en la misma fixtura conviven `001` y `1`. Guardar el
-- entero normalizaría lo que la fuente escribió; guardar el texto lo conserva,
-- al precio de que cualquier cruce entre anuncios tenga que normalizar. Es el
-- precio correcto: L1 no es el sitio donde se decide que `001` y `1` son lo
-- mismo.

CREATE TABLE contrato (
  version_id           bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  documento_id         text        NOT NULL,   -- `BOE-B-AAAA-N`, la clave natural del anuncio
  lote                 text,                   -- NULL = la fuente no declaró lotes
  adjudicatario_raw    text        NOT NULL,   -- crudo, sin normalizar
  nif_adjudicatario    text,                   -- puede venir ENMASCARADO; ver el encabezado
  importe_adjudicacion numeric     NOT NULL,   -- SÓLO la oferta seleccionada
  fila_hash            text        NOT NULL,   -- sha256 de lo normalizado (detecta cambio de parser)
  valid_from           timestamptz NOT NULL DEFAULT now(),
  valid_to             timestamptz,
  ingested_at          timestamptz NOT NULL DEFAULT now(),
  source_url           text        NOT NULL,
  parser_version       text        NOT NULL,

  CONSTRAINT contrato_fila_hash_es_sha256_hex
    CHECK (fila_hash ~ '^[0-9a-f]{64}$'),

  -- Medido: mínimo 4.526,60 €, máximo 1.288.142,90 €, ninguno <= 0. Un
  -- contrato adjudicado en cero no es un dato, es el cuarto invariante.
  --
  -- El `<> 'NaN'` y el `< 'Infinity'` no son adorno. `numeric` admite los dos,
  -- y en el orden de `numeric` NaN compara como MAYOR que cualquier finito,
  -- así que un `> 0` desnudo **los acepta** (medido contra este mismo fichero
  -- el 2026-09-18: `'NaN'::numeric > 0` es `true`, y una fila con NaN dejó en
  -- NaN el `sum()` y el `max()` de la tabla entera). Es la corrección que la
  -- revisión C1 le hizo a `concesion_importes_no_negativos` en `0007`, y aquí
  -- pesa más: `concesion` tiene dos columnas de dinero y un contrato tiene
  -- UNA, la que significa algo. Es el defecto característico del proyecto --la
  -- guarda diciendo "es positivo" mientras lo que se incumple es "esto es un
  -- número"-- y se arregla aquí porque después no se puede.
  CONSTRAINT contrato_importe_positivo
    CHECK (importe_adjudicacion > 0
       AND importe_adjudicacion <> 'NaN'
       AND importe_adjudicacion < 'Infinity'),

  CONSTRAINT contrato_documento_es_un_anuncio
    CHECK (documento_id LIKE 'BOE-B-%'),

  -- Numérico aunque se guarde como texto: `001` pasa, `uno` no.
  CONSTRAINT contrato_lote_es_numerico
    CHECK (lote IS NULL OR lote ~ '^\d+$'),

  CONSTRAINT contrato_adjudicatario_no_vacio
    CHECK (length(adjudicatario_raw) > 0),

  -- Una versión que termina antes de empezar no es una versión. Copiada de
  -- `concesion_vigencia_coherente` (`0007`) porque las dos tablas llevan el
  -- mismo par de columnas puesto por el mismo mecanismo -- `now()` al abrir
  -- la fila y `now()` al cerrarla-- y no hay razón para que difieran en qué
  -- consideran un intervalo. Es de este código: la fuente no escribe
  -- vigencias.
  CONSTRAINT contrato_vigencia_coherente
    CHECK (valid_to IS NULL OR valid_to >= valid_from),

  -- "Un valor vacío no es un dato", la misma regla que `0007` extendió a
  -- todas sus columnas de texto en la revisión I1. Aquí faltaba en las tres
  -- que no tenían guarda. `nif_adjudicatario` es nullable de verdad --el BOE
  -- publica anuncios sin NIF-- así que lo que se prohíbe es la cadena vacía,
  -- no la ausencia; `NULL` significa "no lo dijo" y `''` no significa nada.
  --
  -- Ojo con lo que esta CHECK **no** dice: el asterisco sigue siendo legal en
  -- esta columna, que es la divergencia con `0007` que explica el encabezado.
  -- `<> ''` no es `NOT LIKE '%*%'`.
  CONSTRAINT contrato_nif_adjudicatario_no_vacio
    CHECK (nif_adjudicatario IS NULL OR nif_adjudicatario <> ''),

  -- Éstas dos no vienen de la fuente en absoluto: las pone este código. Una
  -- fila de linaje vacía es una fila sin linaje.
  CONSTRAINT contrato_source_url_no_vacio
    CHECK (source_url <> ''),
  CONSTRAINT contrato_parser_version_no_vacio
    CHECK (parser_version <> '')
);

-- Un solo contrato vigente por documento y lote. `coalesce` porque en
-- Postgres dos NULL no colisionan en un UNIQUE, y sin él los 27 anuncios sin
-- lote podrían duplicarse en silencio -- que es justo la mayoría.
CREATE UNIQUE INDEX contrato_vigente_unico
  ON contrato (documento_id, coalesce(lote, '-')) WHERE valid_to IS NULL;

CREATE INDEX contrato_por_nif ON contrato (nif_adjudicatario) WHERE valid_to IS NULL;

-- Lo que adjudica y no se entiende. Anclado a las coordenadas de
-- `l0_documentos` --no a las de `l0_paginas`, que llevan `pagina` y
-- `page_size` y aquí no significan nada-- para que una cuarentena se pueda
-- reprocesar desde los bytes exactos que la produjeron, sin red.
CREATE TABLE contrato_cuarentena (
  id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fuente         text        NOT NULL,
  endpoint       text        NOT NULL,
  ventana        text        NOT NULL,
  documento_id   text        NOT NULL,
  fetched_at     timestamptz NOT NULL,
  invariante     text        NOT NULL,
  detalle        text        NOT NULL,
  parcial        jsonb,
  parser_version text        NOT NULL,
  detectada_en   timestamptz NOT NULL DEFAULT now(),
  resuelta_en    timestamptz,

  CONSTRAINT contrato_cuarentena_ventana_es_fecha_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),

  -- Conjunto cerrado a propósito: un invariante nuevo obliga a pasar por
  -- aquí, que es donde se decide si de verdad es uno nuevo.
  CONSTRAINT contrato_cuarentena_invariante_conocido
    CHECK (invariante IN ('xml_ilegible', 'sin_adjudicatarios', 'sin_importe')),

  -- La misma regla I1 de `0007` en las columnas de texto NOT NULL que aquí
  -- no tenían guarda (`ventana` e `invariante` ya quedan fijadas arriba, y
  -- `documento_id` lo fija la FK del final, que no puede apuntar a nada).
  -- Una cuarentena que no dice por qué lo es vale lo mismo que no tenerla.
  CONSTRAINT contrato_cuarentena_fuente_no_vacio
    CHECK (fuente <> ''),
  CONSTRAINT contrato_cuarentena_endpoint_no_vacio
    CHECK (endpoint <> ''),
  CONSTRAINT contrato_cuarentena_detalle_no_vacio
    CHECK (detalle <> ''),
  CONSTRAINT contrato_cuarentena_parser_version_no_vacio
    CHECK (parser_version <> ''),

  -- No se puede resolver algo antes de detectarlo. Igual que
  -- `cuarentena_resuelta_despues` en `0007`.
  CONSTRAINT contrato_cuarentena_resuelta_despues
    CHECK (resuelta_en IS NULL OR resuelta_en >= detectada_en),

  -- El grano, y es el que sostiene las guardas de la unidad 9.
  --
  -- Reproyectar la misma observación de L0 con el mismo parser no puede
  -- duplicar la fila: un replay no es una anomalía nueva. Con un
  -- `parser_version` DISTINTO sí se añade otra, porque saber que la versión 2
  -- del parser también lo rechazó --o que dejó de rechazarlo-- es justo lo
  -- que este libro conserva. Es el razonamiento de `cuarentena_grano` en
  -- `0007`, y aquí no es sólo higiene: la tasa de cuarentena por día y la
  -- acumulada del rango se cuentan sobre esta tabla y **detienen el barrido**
  -- al pasar sus umbrales. Sin este UNIQUE, cada reproyección infla el
  -- numerador y la guarda acaba disparándose contra sus propias repeticiones
  -- -- y reproyectar es lo barato y por tanto lo frecuente: la unidad 6 midió
  -- 22 minutos para recoger un mes y 7 segundos para proyectarlo, que es la
  -- razón de que recogida y proyección sean dos mandatos.
  --
  -- **Dos columnas de `0007` no tienen análogo aquí, y se dice para que la
  -- diferencia no sea muda.** `page_size` no existe: el BOE no pagina
  -- (`0009`). Y `posicion` tampoco: una página de BDNS lleva muchos
  -- registros y hacía falta decir cuál cayó, mientras que aquí una fila de
  -- L0 es UN documento entero y `anuncios.parsear` devuelve como mucho UNA
  -- `ContratoEnCuarentena` por documento -- todos sus caminos de cuarentena
  -- son `return`--. `documento_id` hace el papel que allí hacía `posicion`.
  --
  -- **`resuelta_en` NO está en el grano, y es deliberado.** Si estuviera, una
  -- fila resuelta dejaría de colisionar y cada ciclo romper-arreglar-romper
  -- añadiría un ejemplar más diciendo lo mismo. Al no estarlo, una rotura
  -- nueva sobre un grano **ya resuelto** choca contra esta UNIQUE, y lo que
  -- hace el único llamante --`db/contratos.py::poner_en_cuarentena`, que es
  -- el que nombra esta restricción en su `ON CONFLICT`-- es **reabrir** la
  -- fila: `resuelta_en = NULL` con el invariante y el detalle de hoy, más una
  -- nota que dice desde cuándo se la creía arreglada.
  --
  -- Reabrir no es la opción cómoda, es la única que no miente, y hay una
  -- medición detrás: `0007` tenía este mismo grano con un `ON CONFLICT DO
  -- NOTHING` y la revisión Critical 2 de la unidad 4 la midió tragándose la
  -- fila entera -- `cuarentenados=289` con `cuarentena_pendiente=0`, 289
  -- registros en ninguna de las dos tablas de L1--. Aquí saldría igual de
  -- caro: `contrato_cuarentena_pendiente`, el índice de más abajo, filtra por
  -- `resuelta_en IS NULL`, así que un anuncio roto que se tragase este
  -- `ON CONFLICT` **desaparecería del parte** de la tercera guarda de la
  -- unidad 9. Un anuncio roto del que no se informa es peor que una fila
  -- repetida: es el cuarto invariante con otra ropa.
  --
  -- Lo que reabrir **no** arregla, dicho para que no se confunda con una
  -- promesa: `detectada_en` se queda con la fecha de la PRIMERA detección de
  -- este grano, porque una fila es una fila. La fecha de la rotura de hoy no
  -- tiene columna; lo que queda es que la nota del `detalle` fecha la
  -- resolución anterior, así que el intervalo sigue siendo legible.
  CONSTRAINT contrato_cuarentena_grano
    UNIQUE (fuente, endpoint, ventana, documento_id, fetched_at, parser_version),

  -- El ancla, que hasta ahora era una promesa del encabezado y nada más.
  -- `l0_documentos_grano` (`0009`) es una UNIQUE de tabla completa sobre
  -- exactamente estas cinco columnas y en este orden, así que la FK es
  -- declarable. Sin ella, una cuarentena con la `ventana` o el `fetched_at`
  -- mal escritos es un puntero colgante: los bytes exactos que la
  -- produjeron se vuelven irrecuperables y "se puede reprocesar sin red"
  -- deja de ser cierto justo cuando hace falta. Es la revisión C2 de `0007`,
  -- que allí apuntaba a `l0_paginas`.
  --
  -- Da además una comprobación gratis: `0009` exige que un `documento_id` con
  -- `endpoint = 'anuncio'` empiece por `BOE-B-`, así que no hace falta
  -- repetir aquí ese prefijo -- no se puede referenciar una fila que no
  -- exista, y la que exista ya lo cumple.
  CONSTRAINT contrato_cuarentena_l0_documentos_fk
    FOREIGN KEY (fuente, endpoint, ventana, documento_id, fetched_at)
    REFERENCES l0_documentos (fuente, endpoint, ventana, documento_id, fetched_at)
);

CREATE INDEX contrato_cuarentena_pendiente
  ON contrato_cuarentena (ventana) WHERE resuelta_en IS NULL;
