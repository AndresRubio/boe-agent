-- L1 de concesiones: una fila por versión de un registro `concesion`
-- normalizado desde `l0_paginas`, y `cuarentena`, donde va a parar el
-- registro que la normalización no puede completar.
--
-- Ver docs/superpowers/specs/storage/01-model.md,
-- docs/superpowers/specs/storage/02-importes.md,
-- docs/superpowers/specs/storage/05-versionado.md,
-- docs/superpowers/specs/ingestion/05-scope-rules.md,
-- docs/superpowers/specs/ingestion/06-validation.md y el brief de esta
-- tarea (.superpowers/sdd/unidad-4-l1/tarea-1-brief.md), que es donde vive
-- la medición completa sobre `tests/fixtures/concesiones_2026-09-03.json`
-- que justifica cada decisión de abajo. Ronda de arreglo 1
-- (`.superpowers/sdd/unidad-4-l1/revision-tarea-1.md`) añadió las
-- correcciones marcadas más abajo como "revisión" -- la migración todavía
-- no estaba aplicada en ninguna base cuando se hicieron, así que se
-- editó este mismo fichero en vez de crear un `0008`.
--
-- Tres correcciones sobre `storage/01-model.md`, medidas y no opinables:
--
--   (a) `finalidad` NO se guarda. El endpoint `concesiones/busqueda` no
--   devuelve ese campo en ninguno de los 600 registros medidos -- lo acepta
--   como filtro (`finalidad=999` sí filtra), luego BDNS lo conoce del lado
--   servidor, pero no lo publica en la concesión. Una columna que ningún
--   camino de código puede rellenar nunca es la guarda satisfecha mientras
--   la propiedad se incumple, aquí en forma de esquema: el invariante del
--   100% de cobertura que `ingestion/06-validation.md` exige sobre esa columna se
--   satisfaría vacuamente (siempre NULL) o fallaría siempre, y las dos
--   maneras dejan de informar nada. Se guarda `id_convocatoria`, que sí
--   viene en la respuesta; `finalidad` la traerá la unidad que ingiera
--   `convocatorias/busqueda`, donde el campo sí existe.
--
--   (b) `instrumento` en la fuente es texto libre, no un id, y no empareja
--   por igualdad exacta con `instrumentos.descripcion`: el registro trae
--   "SUBVENCIÓN y ENTREGA..." (`y` minúscula) frente a "SUBVENCIÓN Y
--   ENTREGA..." (`Y` mayúscula) en la taxonomía -- las dos formas llevan
--   el mismo espacio final; lo único que las distingue es la mayúscula.
--   Un `==` empareja 3 de 600 registros del día medido (las tres GARANTÍA, que
--   coinciden letra a letra) y deja el 99,5% restante sin id -- la trampa
--   exacta de un emparejamiento que "funciona" sobre el caso que un test
--   pequeño elegiría y falla en silencio sobre el resto. El parser
--   normaliza (casefold + colapsar espacios + strip) antes de emparejar, y
--   aquí `instrumento` es NOT NULL: un instrumento que no empareja tras
--   normalizar es CUARENTENA, no un NULL, porque decide si
--   `ayuda_equivalente` diverge de `importe` (02-importes.md) y por tanto
--   es portante para el dinero.
--
--   (c) El NIF no es un campo de la fuente: es el prefijo de `beneficiario`
--   ("J44511038 AGROGANADERIA BELLES Y BELLES SCP"). No hay `nifCif` en la
--   respuesta. `nif_beneficiario` es una EXTRACCIÓN nuestra y por eso puede
--   ser NULL (el cubo de "no identificado" de 05-scope-rules.md) sin que la
--   fila vaya a cuarentena: sigue siendo gasto público real y su importe
--   tiene que seguir cuadrando el total del organismo. `id_persona` (el
--   `idPersona` de la fuente) se guarda además, sin relación con
--   `nif_beneficiario`: es la clave de la propia BDNS, no una inferencia
--   nuestra, y tenerlas las dos permite a una unidad futura contrastar
--   nuestra extracción contra la agrupación que hace BDNS en vez de
--   creerse la suya propia.
--
-- Una cuarta precisión, añadida en la ronda de arreglo 1 porque el fichero
-- original la omitía sin decirlo (revisión, I7):
--
--   (d) `nivel1`/`nivel2`/`nivel3` guardan el valor CRUDO de la fuente, tal
--   cual llega, y esta unidad NO normaliza nada sobre ellos -- ni siquiera
--   la trampa de grafía del apartado (b), que aquí sigue sin resolver.
--   `01-model.md:20` y `05-scope-rules.md:27` piden una "normalised key +
--   raw retained" para el pagador; esta migración solo entrega el crudo.
--   La clave normalizada es la dimensión `convocante` (ver `01-model.md`,
--   "Payer dimensions"), que es otra unidad (S5) y todavía no existe. Hasta
--   que exista, cualquier `GROUP BY (nivel1, nivel2, nivel3)` sobre esta
--   tabla hereda el mismo riesgo de partir un organismo en dos variantes de
--   grafía que (b) documenta para `instrumento` -- documentado, no resuelto.
--
-- Nota sobre población y denominador, porque una migración que se congela
-- al aplicarse no puede llevar una cifra suelta sin decir sobre qué se
-- midió: las cifras de nulabilidad de más abajo (`descripcion_cooficial`,
-- `nivel2`, `nivel3`, `codigo_invente`, `url_br`) se miden sobre las 291
-- filas de ORGANIZACIÓN de
-- `tests/fixtures/concesiones_2026-09-03.json`, no sobre las 600 que
-- devuelve el endpoint. Es la población correcta porque las 309 filas de
-- persona física nunca llegan a esta tabla -- se filtran en el borde de
-- ingesta, antes de L0 (Global Constraint 1) --, así que medir sobre las
-- 600 mezclaría una población que nunca la puebla (sobre el día completo,
-- `codigo_invente` da 505/600 = 84,2%; sobre las 291 organizaciones que sí
-- llegan aquí da 199/291 = 68,4% -- son mediciones distintas, no la misma
-- cifra redondeada de dos formas). Donde se cita además una cifra de
-- `docs/superpowers/specs/ingestion/08-measurements.md` (67,8%, corpus de
-- 6.000 concesiones y 12 días de 2025), se marca explícitamente como una
-- medición de corpus, sobre otra población y otra fuente de datos: se
-- compara porque queda cerca, nunca se sustituye la una por la otra.
--
-- The load-bearing design decision de esta unidad: una fila de L1 es
-- función de DOS cosas -- el registro crudo y el parser -- así que la
-- detección de "¿ha cambiado esta fila?" mira DOS hashes, no uno:
--
--   `content_hash` -- sha256 de la forma canónica del registro crudo tal
--   como lo trae L0. Detecta que la FUENTE corrigió el registro.
--
--   `fila_hash` -- sha256 de la forma canónica de los valores YA
--   normalizados (los que de verdad se guardan en esta fila). Detecta que
--   el PARSER produce ahora algo distinto para el mismo crudo.
--
-- Si la comparación de "sin cambios" mirara solo `content_hash`, un
-- arreglo del parser no produciría ninguna escritura -- la fuente no se
-- movió, el hash coincide -- y la fila mal parseada se quedaría en disco
-- tal cual mientras el replay informa "sin cambios": el arreglo se habría
-- desplegado sin arreglar nada, y ninguna guarda se habría enterado. Es el
-- defecto característico de este proyecto (guarda satisfecha, propiedad
-- incumplida) por enésima vez, y la unidad 3 ya pagó su variante exacta
-- (`total_elements` fuera de la comparación de `l0.guardar_pagina`). La
-- regla, que vive en el módulo Python que envuelve esta tabla y no en el
-- esquema (no es expresable como CHECK): sin cambios si y solo si los DOS
-- hashes coinciden con los de la versión vigente; cualquier otra cosa
-- cierra esa versión (`valid_to`) y añade una nueva. `parser_version`
-- guarda entonces qué versión del parser produjo estos valores POR
-- PRIMERA VEZ, y no se toca cuando un parser nuevo reproduce los mismos
-- valores -- eso sigue siendo verdad.
--
-- `id` no es la primary key, igual que en las ocho tablas de taxonomía de
-- `0002`: puede haber varias filas por `id`, una por versión, y "la fila
-- actual" es la de `valid_to IS NULL`. `version_id` es un identity propio
-- de esta tabla -- no existía en las taxonomías porque nada necesitaba
-- referenciar una versión concreta desde fuera; aquí tampoco lo hace nada
-- todavía, pero darle una clave propia a cada fila (en vez de dejar la
-- tabla sin primary key alguna) es gratis y dimensiona lo que vendrá.
CREATE TABLE concesion (
  version_id            bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  id                    bigint      NOT NULL,   -- el id de BDNS; clave natural, no PK aquí
  cod_concesion         text        NOT NULL,
  fecha_concesion       date        NOT NULL,
  fecha_alta            date        NOT NULL,
  nif_beneficiario      text,                   -- NULL = cubo "no identificado" (c), no un defecto
  beneficiario_raw      text        NOT NULL,
  id_persona            bigint      NOT NULL,
  importe               numeric     NOT NULL,   -- SOLO DETALLE -- ver 02-importes.md
  ayuda_equivalente     numeric     NOT NULL,   -- AUTORITATIVO -- ver 02-importes.md
  ayuda_supera_importe  boolean     NOT NULL,   -- bandera blanda, ver 02-importes.md; NUNCA cuarentena
  instrumento           integer     NOT NULL,   -- id de instrumentos, tras normalizar y emparejar (b)
  instrumento_raw       text        NOT NULL,   -- el texto libre de la fuente, sin normalizar
  id_convocatoria       bigint      NOT NULL,   -- portará `finalidad` cuando se ingieran convocatorias (a)
  numero_convocatoria   text        NOT NULL,
  convocatoria          text        NOT NULL,
  descripcion_cooficial text,                   -- NULL en 234/291 = 80,4% de los registros de organización medidos
  nivel1                text        NOT NULL,   -- CRUDO, sin normalizar -- ver (d) arriba
  nivel2                text,                   -- CRUDO; nunca vacío en los 291 registros de organización medidos -- ver su CHECK más abajo
  nivel3                text,                   -- CRUDO; NULL en 5/291 = 1,7% de los registros de organización medidos
  codigo_invente        text,                   -- NULL en 199/291 = 68,4% de los registros de organización medidos -- ver la nota de población, arriba
  url_br                text,                   -- nunca vacío en los 291 registros de organización medidos; nullable por si acaso -- ver la nota de población, arriba
  tiene_proyecto        boolean     NOT NULL,
  content_hash          text        NOT NULL,   -- sha256 del registro crudo (detecta corrección de la fuente)
  fila_hash             text        NOT NULL,   -- sha256 de los valores normalizados (detecta cambio de parser)
  valid_from            timestamptz NOT NULL DEFAULT now(),
  valid_to              timestamptz,
  ingested_at           timestamptz NOT NULL DEFAULT now(),
  source_url            text        NOT NULL,
  parser_version        text        NOT NULL,

  -- sha256 en hexadecimal, las DOS columnas de hash que sostienen the
  -- load-bearing design decision de arriba. Un hash truncado o de otro
  -- algoritmo haría que la comparación de "¿cambió el crudo?" /
  -- "¿cambió lo que produce el parser?" comparase otra cosa -- mismo
  -- razonamiento que `l0_paginas_hash_es_sha256_hex`, aplicado a las dos
  -- columnas que aquí hacen ese trabajo por separado.
  CONSTRAINT concesion_hash_es_sha256_hex
    CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  CONSTRAINT concesion_fila_hash_es_sha256_hex
    CHECK (fila_hash ~ '^[0-9a-f]{64}$'),

  -- Una versión que termina antes de empezar no es una versión -- mismo
  -- razonamiento que protege `accion` en `conteos_dia`, aplicado aquí al
  -- intervalo de vigencia en vez de a un conjunto cerrado.
  CONSTRAINT concesion_vigencia_coherente
    CHECK (valid_to IS NULL OR valid_to >= valid_from),

  -- Cero es legítimo (una GARANTÍA sin coste real, o un importe de detalle
  -- que la fuente declara así); negativo describiría algo que dijo la
  -- fuente y que este proyecto quiere ver, no un CHECK que lo callara.
  --
  -- Revisión, C1: `numeric` en PostgreSQL admite además 'NaN' e
  -- 'Infinity' -- no son negativos, así que un `>= 0` desnudo los deja
  -- pasar, y en el orden de `numeric` NaN compara como MAYOR que
  -- cualquier valor finito (medido: `'NaN'::numeric >= 0` y
  -- `'NaN'::numeric > 1000` son las dos `true`; `x <> 'NaN'` sí funciona
  -- porque en `numeric`, al revés que en coma flotante IEEE, `NaN = NaN`
  -- es `true`). Una sola fila con `ayuda_equivalente = 'NaN'` convierte en
  -- NaN el `sum()` de todo el organismo, de todo el día, de cualquier
  -- agregado que la contenga -- exactamente el defecto característico del
  -- proyecto: la guarda dice "no son negativos" y lo que se incumple es
  -- "esto es un número". Arrastra además a `concesion_bandera_coherente`
  -- de aquí abajo (`'NaN'::numeric > 1000` también es `true`), así que sin
  -- este CHECK la tasa de banderas blandas que publica `02-importes.md`
  -- contaría esa fila como una divergencia real entre ayuda e importe.
  CONSTRAINT concesion_importes_no_negativos
    CHECK (importe           >= 0 AND importe           <> 'NaN' AND importe           < 'Infinity'
       AND ayuda_equivalente >= 0 AND ayuda_equivalente <> 'NaN' AND ayuda_equivalente < 'Infinity'),

  -- La restricción importante de esta migración. `ayuda_supera_importe` no
  -- es un campo que quien inserte rellene a su criterio: es una FUNCIÓN de
  -- las dos columnas de importe que tiene al lado (02-importes.md, "soft
  -- invariant"). Sin este CHECK, una tasa de banderas publicada podría ser
  -- cero mientras las filas la contradicen sin que nada se entere -- con
  -- él, la tasa se puede calcular desde cualquiera de los dos sitios (la
  -- columna booleana, o comparando las dos numéricas) y da lo mismo. Total
  -- respecto a NULL (las tres columnas son NOT NULL); no total respecto a
  -- NaN por sí sola, pero `concesion_importes_no_negativos` de arriba ya
  -- rechaza cualquier NaN/Infinity antes de que esta CHECK tenga ocasión
  -- de evaluarlos (revisión, C1).
  CONSTRAINT concesion_bandera_coherente
    CHECK (ayuda_supera_importe = (ayuda_equivalente > importe)),

  -- **Añadida por la revisión de costuras de la unidad 5 (C-1), y hay que
  -- justificar por qué se toca un fichero de la unidad 4.**
  --
  -- `migraciones/0008_entidades.sql` impone
  -- `entidad_id_persona_positivo CHECK (id_persona IS NULL OR
  -- id_persona > 0)` y **apoya en ella su clave primaria generada**
  -- (`'idp:' || id_persona::text`). Esta tabla no imponía nada
  -- equivalente: medido, `parsear` acepta `idPersona: 0` y `-1`, el
  -- espejo de `l1._revisar_escribible` devolvía `None`, la fila se
  -- escribía y la ventana informaba éxito. El daño no aparecía hasta la
  -- siguiente recomputación de la dimensión, y entonces era permanente:
  -- `CheckViolation` cruda -- fuera de `ErrorIngesta` --, transacción del
  -- llamante rota, y como la proyección de entidades es de toda la tabla
  -- y no tiene ventana, **un solo registro dejaba la dimensión entera sin
  -- poder construirse en cada reintento**.
  --
  -- Se cierra AQUÍ, y no sólo donde dolía, porque el defecto era
  -- exactamente que una restricción de la unidad 5 se apoyaba en una
  -- invariante que la unidad 4 no ofrecía. Arreglarlo sólo en el parser o
  -- sólo en la proyección lo habría dejado como convención -- que es el
  -- mismo patrón que la revisión señala aparte para `nif_beneficiario`.
  --
  -- Se puede editar este fichero porque **`0007` no se ha aplicado en
  -- ninguna base de datos**, exactamente el caso -- y el mismo trato --
  -- que `0008` documenta en su propia cabecera para sí mismo. Aplicada,
  -- esto habría tenido que ser un `0009`.
  --
  -- `NOT NULL` ya está en la columna, así que aquí no hace falta la rama
  -- `IS NULL` que sí lleva `0008` (allí la columna es nullable porque BOE
  -- no publica `idPersona`).
  --
  -- Su espejo en Python es la quinta comprobación de
  -- `l1._revisar_escribible`, que manda la fila a `cuarentena` en vez de
  -- abortar la ventana: una fila inescribible es un hecho sobre esa fila.
  -- Medido sobre las 291 organizaciones del fixture y sobre las 29.413 de
  -- la muestra de doce días: `idPersona` va de 5.543.201 a 22.286.265 y
  -- no falta en ninguna; **no he encontrado ningún cero ni ningún
  -- negativo**, que no es lo mismo que no exista ninguno -- y `idPersona`
  -- es un identificador interno de BDNS sin contrato público.
  CONSTRAINT concesion_id_persona_positivo
    CHECK (id_persona > 0),

  -- "Un valor vacío no es un dato". En los 291 registros de organización
  -- medidos (ver la nota de población, cabecera) `cod_concesion` y
  -- `beneficiario_raw` vienen siempre rellenos; si algún
  -- día llegan vacíos, es el parser el que tiene que mandar la fila a cuarentena
  -- (donde SÍ se ve, con el invariante `valor_fuera_de_rango` -- ver
  -- `cuarentena_invariante_valido` más abajo), no dejar pasar un '' que
  -- nadie mira aquí.
  CONSTRAINT concesion_cod_concesion_no_vacio
    CHECK (cod_concesion <> ''),
  CONSTRAINT concesion_beneficiario_no_vacio
    CHECK (beneficiario_raw <> ''),

  -- Revisión, I1: la misma regla, extendida a las demás columnas de texto
  -- NOT NULL que en los 291 registros de organización medidos vienen
  -- siempre rellenas -- `instrumento_raw`, `numero_convocatoria`,
  -- `convocatoria`, `nivel1` (`source_url` y `parser_version` no vienen de
  -- la fuente en absoluto, los produce nuestro propio código, así que no
  -- hay una cifra de fixture que medir sobre ellas: la guarda es contra un
  -- futuro bug nuestro, no contra un hueco de la fuente) -- y a
  -- `nif_beneficiario`, que SÍ es nullable pero cuyo cubo de "no
  -- identificado" es `nif_beneficiario IS NULL` (ver el comentario de la
  -- columna, arriba, y 05-scope-rules.md): una fila con
  -- `nif_beneficiario = ''` no cae en ese cubo, se cuenta como
  -- identificada sin identificar a nadie, y la "unattributed share" que
  -- publicaría un futuro `v_cobertura` se quedaría corta. `parser_version`
  -- con '' vaciaría de sentido la decisión portante de esta unidad ("qué
  -- versión produjo esto por primera vez"). Y `nivel1` es además la clave
  -- de agregación de todo el libro (05-scope-rules.md: "BDNS payer key:
  -- normalised (nivel1, nivel2, nivel3)"); un `nivel1 = ''` se convertiría
  -- en un organismo propio y silencioso en cualquier agregado por pagador.
  -- Antes de esta ronda solo `cod_concesion` y `beneficiario_raw` estaban
  -- protegidas: un solo INSERT metía '' en las siete columnas de abajo a
  -- la vez y la base lo aceptaba (verificado en la revisión).
  CONSTRAINT concesion_instrumento_raw_no_vacio
    CHECK (instrumento_raw <> ''),
  CONSTRAINT concesion_numero_convocatoria_no_vacio
    CHECK (numero_convocatoria <> ''),
  CONSTRAINT concesion_convocatoria_no_vacio
    CHECK (convocatoria <> ''),
  CONSTRAINT concesion_nivel1_no_vacio
    CHECK (nivel1 <> ''),
  CONSTRAINT concesion_source_url_no_vacio
    CHECK (source_url <> ''),
  CONSTRAINT concesion_parser_version_no_vacio
    CHECK (parser_version <> ''),
  CONSTRAINT concesion_nif_beneficiario_no_vacio
    CHECK (nif_beneficiario IS NULL OR nif_beneficiario <> ''),

  -- Revisión, I2: `nivel3` es nullable de verdad -- la fuente lo deja a
  -- NULL en 5/291 = 1,7% de los registros de organización medidos (ver la
  -- nota de población, cabecera), y eso no es un defecto. `nivel2` es
  -- nullable por si acaso -- nunca vacío en esos mismos 291 (ver su
  -- columna, arriba) -- pero permitir NULL y '' A LA VEZ en cualquiera de
  -- las dos es dejar que "ausente" tenga dos deletreos que nada
  -- normaliza. Medido en la
  -- revisión: dos filas del mismo organismo, una con `nivel2 = ''` y otra
  -- con `nivel2 = NULL`, producen dos claves de pagador distintas en
  -- cualquier `GROUP BY (nivel1, nivel2, nivel3)` -- el mismo organismo
  -- partido en dos. Es la misma trampa de grafía que el apartado (b) de
  -- la cabecera documenta para `instrumento` (el `y`/`Y` que empareja 3 de
  -- 600), aplicada aquí a la clave que agrupa el gasto en vez de a la
  -- taxonomía -- y sin la normalización de (d), doblemente importante no
  -- añadir una segunda fuente de fragmentación encima.
  CONSTRAINT concesion_nivel2_no_vacio
    CHECK (nivel2 IS NULL OR nivel2 <> ''),
  CONSTRAINT concesion_nivel3_no_vacio
    CHECK (nivel3 IS NULL OR nivel3 <> ''),

  -- La restricción del propietario, en el esquema. BDNS enmascara a las
  -- personas físicas con un `beneficiario` que empieza por '*'
  -- (`"****1234* NOMBRE APELLIDO"`); ninguna puede llegar a L1 ni aunque
  -- el código se equivoque (Global Constraint 1: una persona física en L1
  -- es un bug nuestro, y se lanza en crudo -- nunca se pone en cuarentena,
  -- porque cuarentena también es persistencia). Este CHECK es la ÚLTIMA
  -- línea, no la primera: el filtro real corre en el borde de ingesta,
  -- antes de L0, y el parser de esta unidad lo vuelve a comprobar antes de
  -- escribir. Que las tres líneas coincidan es la garantía; que solo
  -- exista esta sería confiar en que el código nunca cambie.
  --
  -- Revisión, I4: la versión original comprobaba solo el PREFIJO
  -- (`NOT LIKE '*%'`), y la base aceptaba `' ***7919** ...'` (un espacio
  -- delante) y `'7919***** ...'` (la máscara no empieza en la primera
  -- posición). Medido sobre los 600 registros de aquel fixture de un
  -- día: los 309 beneficiarios enmascarados contienen `*` -- los 309 en
  -- el mismo patrón de prefijo -- y NINGUNO de los 291 nombres de
  -- organización, en ningún campo, contiene un asterisco en ninguna
  -- posición. La red más ancha (`NOT LIKE '%*%'`) es estrictamente más
  -- fuerte, y SOBRE ESA POBLACIÓN -- 309 enmascarados, 291
  -- organizaciones, un solo día -- no costaba ni un falso rechazo. Eso
  -- es lo que este comentario dijo, sin más matiz, hasta 2026-09-14.
  --
  -- (Corregido 2026-09-14: la frase de arriba es falsa fuera de la
  -- población que la midió, y está medido que lo es -- se anota, no se
  -- borra, porque en este proyecto una cifra vieja se anota y no
  -- desaparece. Dos sondas en vivo, 2026-09-14:
  --
  --   (a) `grandesbeneficiarios` completo -- 149.057 filas leídas: 47
  --       llevan asterisco, en 16 organizaciones distintas repetidas
  --       por ejercicio (2022-2026); las 47 con NIF de forma societaria
  --       válida (P/B/G/R/W), y en 0 de 47 el asterisco cae dentro del
  --       primer token (el NIF).
  --   (b) cuatro días en vivo más fixtures -- 154.588 `beneficiario`
  --       examinados: 154 llevan el asterisco fuera del primer token
  --       con NIF societario válido -- 150 de ellas en una sola página
  --       (2025-11-03, página 219), 149 con NIF de forma `P`
  --       (ayuntamientos).
  --
  -- Esos 47 y esos 154 SON falsos rechazos de la red ancha. La
  -- hipótesis que circulaba para explicarlos -- "truncamiento a 40
  -- caracteres" -- también se midió y es falsa: 0 de los 47 miden 40
  -- caracteres con el asterisco en la posición 39. Las formas
  -- observadas son otras: asterisco suelto al final
  -- (`AYUNTAMIENTO DE MACASTRE *`), asterisco suelto en medio
  -- (`SHOREVIEW * S.L.`), asterisco pegado dentro de una palabra
  -- (`ASOC LGBTI* DIVERSAS`, que parece ser el nombre real), y un caso a
  -- 50 caracteres donde el asterisco cae justo donde iría la `Ñ` de
  -- `ESPAÑA`. Y el dato que decide que la posición del asterisco no
  -- basta sola como criterio: la misma forma de asterisco suelto al
  -- final aparece TAMBIÉN en personas físicas -- 15 de las 134.327
  -- enmascaradas de la sonda (b) la llevan --, así que un asterisco
  -- fuera del primer token no es, por sí solo, una marca de
  -- organización.
  --
  -- Si esos 47+154 casos son un defecto de la fuente que hay que
  -- tolerar o un defecto propio que hay que corregir es exactamente
  -- **D6-9** (`PROGRESS.md` §14b), decisión DEL PROPIETARIO y hoy
  -- ABIERTA. Mientras siga abierta, esta CHECK se queda ANCHA -- no
  -- porque sea gratis, que no lo es, sino porque estrechar el patrón
  -- sin decidir D6-9 antes arriesgaría dejar pasar justo la forma de
  -- asterisco que la persona física comparte con la organización.)
  CONSTRAINT concesion_beneficiario_no_enmascarado
    CHECK (beneficiario_raw NOT LIKE '%*%'),

  -- Revisión, I4: la misma última línea, extendida a `nif_beneficiario`.
  -- Es una EXTRACCIÓN nuestra del prefijo de `beneficiario_raw` (ver (c)
  -- en la cabecera), así que si el filtro de personas físicas fallase
  -- río arriba, el NIF "extraído" de una máscara sería la propia máscara
  -- (`'***7919**'`) -- y esta columna no tenía ninguna guarda.
  CONSTRAINT concesion_nif_beneficiario_no_enmascarado
    CHECK (nif_beneficiario IS NULL OR nif_beneficiario NOT LIKE '%*%')

  -- Sin FOREIGN KEY hacia `instrumentos(id)`, a propósito, y comprobado
  -- antes de escribir esta migración: `instrumentos` (0002) es una tabla
  -- VERSIONADA en la que `id` NO es primary key -- puede haber varias
  -- filas con el mismo `id`, una por versión histórica -- y lo único que
  -- impone "a lo sumo una vigente por id" es `instrumentos_id_actual_idx`,
  -- un ÍNDICE ÚNICO PARCIAL (`WHERE valid_to IS NULL`). PostgreSQL exige
  -- que una FOREIGN KEY referencie una PRIMARY KEY o una restricción
  -- UNIQUE de tabla completa; un índice único parcial no vale como
  -- destino de FK (confirmado en la revisión ejecutando el `ALTER TABLE`
  -- real: `ERROR: there is no unique constraint matching given keys for
  -- referenced table "instrumentos"`). Así que la integridad de
  -- `instrumento` la sostiene el PARSER -- que manda a cuarentena
  -- cualquier texto que no empareje tras normalizar, invariante
  -- `instrumento_desconocido` -- y no el esquema. Comparar con
  -- `cuarentena_l0_paginas_fk` más abajo, donde la FK SÍ es declarable.
);

-- El índice único parcial que hace imposible tener dos versiones vigentes
-- del mismo `id` -- mismo patrón que `instrumentos_id_actual_idx` y el
-- resto de tablas de `0002`. No es un CHECK ni una UNIQUE de tabla porque
-- tiene que ignorar las filas cerradas (`valid_to IS NOT NULL`): esas sí
-- pueden repetir `id`, una por versión histórica. Va como índice aparte,
-- fuera de la lista de columnas, porque un CHECK/UNIQUE de tabla no puede
-- expresar el `WHERE`.
CREATE UNIQUE INDEX concesion_id_actual_idx ON concesion (id) WHERE valid_to IS NULL;

-- El índice que sirve al paso de lápidas, y lo único que la unidad 6 añade
-- a este fichero (decisión O6-1 del propietario, 2026-09-13). La consulta,
-- en `db/l1.py`, dentro de `guardar_concesiones`:
--
--     SELECT version_id FROM concesion
--      WHERE fecha_concesion = %s AND valid_to IS NULL AND id <> ALL(%s)
--
-- Corre UNA VEZ POR VENTANA, siempre: 365 veces en un backfill de año. Las
-- otras tres consultas de esta tabla que van por ventana -- el `count(*)` de
-- la guarda de merma, el `EXISTS` de `LoteVacio` y `leer_ventana` -- llevan
-- ese mismo par de condiciones, así que este índice sirve a las cuatro.
--
-- POR QUÉ ENTRA AQUÍ Y NO EN UN `0009`. Porque este fichero todavía no se ha
-- aplicado a ninguna base. `aplicar()` es lo primero que hace cada `_main`, y
-- el checksum de una migración es el sha256 del fichero ENTERO, comentarios
-- incluidos (`db/migraciones.py`): el primer comando de backfill congela este
-- fichero para siempre, antes de la primera petición HTTP. Mientras siga sin
-- aplicarse, plegar el índice aquí es gratis; después, imposible.
--
-- Eso DEROGA el apartado (d) de la cabecera de `0008`, que dice que este
-- índice "sigue diferido" y que "va a `0009`". Se dice aquí, donde el índice
-- existe, y no allí: `0008` es de otra unidad y esta tarea no lo toca. Quien
-- lea aquel apartado tiene que leer también éste.
--
-- LA MEDICIÓN QUE ELIGIÓ ESTA FORMA, CON SU DENOMINADOR. El índice se difirió
-- en la unidad 4 con un `Seq Scan` de 1,4 ms sobre 2.739 filas, y esa cifra
-- viajó a `PROGRESS.md` como "measured unnecessary with EXPLAIN" SIN la
-- población sobre la que valía -- una cifra correcta que deja de serlo al
-- cambiar la población. El backfill de 2025 lleva esta tabla a ~0,86-1,0 M
-- filas (`_medido.md` §7.3 de la unidad 6: 14.394 organizaciones sobre
-- 328.266 registros recibidos = 4,38 %, extrapolado a los 19.688.482 de
-- 2025). Vuelto a medir sobre 985.755 filas fabricadas repartidas en 365 días
-- con la forma medida del año -- mediana 841 filas/día, p90 4.523, mega-día
-- 2025-11-03 con 219.912 --, `EXPLAIN (ANALYZE, BUFFERS)` de la consulta de
-- arriba, tabla de 428 MB:
--
--     ventana                     sin índice           con este índice
--     mediana    841  (0,085 %)    72,5 ms  54.735 buf    1,17 ms     51 buf
--     p90      4.523  (0,459 %)   134,3 ms  54.741 buf   30,7 ms     259 buf
--     mega   219.912  (22,309 %) 1.772,0 ms 54.741 buf 1.203,0 ms  12.413 buf
--
-- El día mediano -- el caso de 364 de los 365 -- deja de recorrer la tabla
-- entera y lee 51 páginas: 62 veces menos reloj. El mega-día mejora poco en
-- reloj porque allí manda el `id <> ALL(...)` sobre la lista entera de ids
-- vistos y no el barrido, pero aun así lee 4,4 veces menos.
--
-- AVISO SOBRE LA FILA «mega» DE ESA TABLA, escrito antes de que este fichero
-- se congele (2026-09-14). Sus 219.912 filas son una población FABRICADA a
-- partir de una extrapolación que la propia unidad 6 desmintió después: se
-- supuso que del mega-día sobrevivirían ~10 % de 2,2 M. La prueba de carga
-- paginó el día entero contra la fuente y son **4.446 filas vigentes**
-- (4.596 recibidas), o sea **0,20 %**, no el 4,38 % ni el 10 %. Remedido
-- sobre `concesion` real, el paso de lápidas tarda **52,8 ms** con los 4.398
-- ids reales y 63.842 ms con 219.912.
--
-- Qué cambia y qué no: **la decisión de crear este índice no cambia** -- la
-- sostiene el día mediano, que es 364 de los 365 casos, y ese número se midió
-- sobre una población con la forma real del año. Lo que es falso es la frase
-- de arriba «en el mega-día manda el `id <> ALL`»: es cierta para 219.912 ids
-- e irrelevante para 4.398. Se deja escrita y corregida en vez de borrada,
-- porque es el defecto de la casa dentro de un comentario -- un argumento
-- correcto sobre la población equivocada -- y este fichero va a congelarse
-- con él dentro en cuanto alguien aplique una migración.
--
-- Y POR QUÉ ESTA FORMA Y NO OTRA, medidas las cuatro sobre esa población:
--
--   * `(fecha_concesion, id)`: 30 MB frente a 5,1 MB y no mejora nada --
--     `id <> ALL(array)` es una negación, no es condición de índice, y `id`
--     en la clave no filtra ni una fila. En el mega-día sale PEOR
--     (1.371,4 ms frente a 1.203,0).
--   * `(fecha_concesion, id) INCLUDE (version_id)`: 38 MB, y compra un
--     `Index Only Scan` con `Heap Fetches: 0`... medido después de un
--     `VACUUM`. El paso de lápidas corre DENTRO de la transacción que acaba
--     de escribir la ventana, con el mapa de visibilidad sucio. Medido así,
--     sobre una ventana de 841 filas recién escrita y sin commit por medio:
--     `Heap Fetches: 841` y 55 páginas, frente a `Heap Fetches: 0` y 8
--     páginas de la misma ventana tras un `VACUUM`. Lo que el `INCLUDE`
--     compra se evapora exactamente donde esta consulta corre, y cuesta
--     siete veces el tamaño.
--   * `(fecha_concesion)` sin el `WHERE`: idéntico a éste mientras no haya
--     versiones cerradas -- que es como nace la tabla, así que la primera
--     medición no los distinguía. Repetida con el 25 % de versiones cerradas
--     que una tabla versionada acumula: 6.792 kB frente a 5.112 kB, y el
--     completo se trae 248 filas cerradas para descartarlas en el `Filter`
--     donde el parcial descarta 37. La diferencia crece con la historia.
--
-- Así que la forma es la mínima que sirve al filtro, y el `WHERE valid_to IS
-- NULL` es además el patrón de la casa: los ocho índices de `0002` y el de
-- arriba lo llevan los nueve, porque toda consulta a una tabla versionada de
-- este proyecto pregunta por lo vigente. (`0008` no cuenta aquí: sus tablas
-- no llevan `valid_to` -- la dimensión de entidades es recomputable, no
-- versionada -- y por eso no declara ningún índice parcial.)
CREATE INDEX concesion_fecha_concesion_actual_idx
  ON concesion (fecha_concesion) WHERE valid_to IS NULL;

-- `cuarentena`: registros que la normalización no pudo completar. Guarda
-- la REFERENCIA a la observación de L0 (fuente, endpoint, ventana,
-- page_size, página, fetched_at, posición dentro del `contenido` de esa
-- página), nunca una copia del registro. Dos razones, las dos vinculantes:
--
--   - L0 ya es la copia. Este proyecto pregunta a `l0_paginas` cuando
--     necesita el registro crudo de una fila en cuarentena, en vez de
--     mantener una segunda copia de la misma verdad que podría divergir de
--     la primera.
--   - Una copia en cuarentena sería persistencia ADICIONAL de un registro
--     que quizá no debería estar en ningún sitio -- justo lo que Global
--     Constraint 1 prohíbe para una persona física, y el mismo motivo por
--     el que ninguna otra fila rechazada necesita una copia propia: si L0
--     ya la tiene, guardarla dos veces no añade seguridad, añade una
--     segunda cosa que puede quedarse desincronizada de la primera.
--
-- Revisión, C2: ese argumento solo se sostiene si las coordenadas
-- resuelven a UNA fila de L0, y la versión original no lo hacía. Desde
-- `0005_l0_page_size.sql` el grano de `l0_paginas` es de SEIS columnas
-- (`fuente, endpoint, ventana, page_size, pagina, fetched_at`) -- 0005 lo
-- dice con todas las letras: *"`pagina` no identifica nada por sí sola. La
-- página 3 con pageSize=200 y la página 3 con pageSize=10000 son recortes
-- distintos de la fuente"*. Sin `page_size`, dos páginas de L0 así
-- empataban con la misma fila de cuarentena y `posicion` significaba un
-- registro distinto en cada una: la fila apuntaba a dos sitios y no decía
-- a cuál. `page_size` se añade aquí, al grano, y a una FOREIGN KEY real
-- contra `l0_paginas_grano` -- ver el comentario junto a esa FK, más abajo.
--
-- `parcial` (jsonb) es lo único que SÍ se guarda del contenido: lo que el
-- parser consiguió normalizar antes de rendirse, para depurar sin volver a
-- parsear el crudo. Nullable porque un fallo temprano (p.ej. el JSON del
-- registro ni siquiera tiene la forma esperada) puede no producir nada
-- parcial.
CREATE TABLE cuarentena (
  id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fuente         text        NOT NULL,
  endpoint       text        NOT NULL,
  ventana        text        NOT NULL,
  page_size      integer     NOT NULL,   -- revisión C2: junto a fuente/endpoint/ventana (arriba) y pagina/fetched_at (abajo), identifica una fila de L0
  pagina         integer     NOT NULL,
  fetched_at     timestamptz NOT NULL,   -- junto a fuente/endpoint/ventana/page_size/pagina: la observación exacta de L0
  posicion       integer     NOT NULL,   -- índice del registro dentro del `contenido` de esa página
  id_origen      bigint,                 -- el `id` del registro, si se pudo leer antes de fallar
  invariante     text        NOT NULL,   -- qué invariante violó -- conjunto cerrado, ver el CHECK de abajo
  detalle        text        NOT NULL,   -- por qué, legible por una persona
  parcial        jsonb,                  -- lo que sí se pudo normalizar antes de rendirse
  parser_version text        NOT NULL,
  detectada_en   timestamptz NOT NULL DEFAULT now(),
  resuelta_en    timestamptz,            -- NULL = sigue en cuarentena

  -- La misma etiqueta ISO que `l0_paginas.ventana` y `conteos_dia.ventana`,
  -- y comprobada aquí por el mismo motivo que en `conteos_dia`: confundir
  -- 'AAAA-MM-DD' con el 'dd/mm/aaaa' de la API escribiría una fila de
  -- cuarentena bajo una etiqueta que no empareja con ninguna página de L0.
  CONSTRAINT cuarentena_ventana_es_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),

  CONSTRAINT cuarentena_pagina_no_negativa
    CHECK (pagina >= 0),
  CONSTRAINT cuarentena_posicion_no_negativa
    CHECK (posicion >= 0),
  -- Mismo umbral que `l0_paginas_page_size_positivo` (0005): un `page_size`
  -- no puede ser cero ni negativo, es un tamaño de página real pedido a la
  -- fuente.
  CONSTRAINT cuarentena_page_size_positivo
    CHECK (page_size >= 1),

  -- Conjunto cerrado, CINCO valores tras la revisión (C3). Los cuatro
  -- primeros cubren fallos de PARSEO -- el registro no se pudo
  -- interpretar. El quinto, 'valor_fuera_de_rango', cubre lo que el
  -- esquema de `concesion` rechaza con sus propias CHECK más arriba: un
  -- campo con el TIPO correcto pero un VALOR que la tabla no admite -- un
  -- `importe` negativo, NaN o infinito (`concesion_importes_no_negativos`),
  -- o una cadena obligatoria vacía (cualquier `concesion_*_no_vacio`).
  -- Antes de este quinto valor esos rechazos solo cabían mal: como
  -- 'tipo_invalido' (mentira -- el tipo es correcto) o como
  -- 'campo_obligatorio_ausente' (mentira distinta -- el campo no está
  -- ausente, está vacío o tiene un valor fuera de rango). Es la misma
  -- forma que el defecto de la unidad 3 (un `CASE` al que le falta una
  -- rama) un nivel más arriba: aquí el conjunto no dejaba nada sin
  -- rechazar -- eso funcionaba -- pero forzaba a registrar mal casos
  -- legítimos y distinguibles, y el desglose de cuarentena por invariante
  -- informaba mal desde el primer día. Deliberadamente SIN
  -- 'persona_fisica': Global Constraint 1 -- una persona física nunca se
  -- pone en cuarentena, se lanza en crudo, porque una fila de cuarentena
  -- ES persistencia y persistir a esa persona es exactamente lo que la
  -- restricción prohíbe.
  CONSTRAINT cuarentena_invariante_valido
    CHECK (invariante IN (
      'instrumento_desconocido',
      'campo_obligatorio_ausente',
      'tipo_invalido',
      'fecha_invalida',
      'valor_fuera_de_rango'
    )),

  -- Un mensaje vacío no distingue nada -- mismo razonamiento que
  -- `conteos_dia_error_no_vacio`.
  CONSTRAINT cuarentena_detalle_no_vacio
    CHECK (detalle <> ''),
  -- Revisión, I1: la misma regla en las tres columnas de texto NOT NULL de
  -- esta tabla que no tenían guarda (`ventana` y `invariante` ya quedan
  -- cubiertas por sus propios CHECK de forma/conjunto cerrado; `detalle`,
  -- por la de arriba).
  CONSTRAINT cuarentena_fuente_no_vacio
    CHECK (fuente <> ''),
  CONSTRAINT cuarentena_endpoint_no_vacio
    CHECK (endpoint <> ''),
  CONSTRAINT cuarentena_parser_version_no_vacio
    CHECK (parser_version <> ''),

  -- No se puede resolver algo antes de detectarlo.
  CONSTRAINT cuarentena_resuelta_despues
    CHECK (resuelta_en IS NULL OR resuelta_en >= detectada_en),

  -- Revisión, I5: la restricción del propietario, también aquí -- ver el
  -- comentario de `concesion_beneficiario_no_enmascarado` más arriba. Una
  -- fila de cuarentena ES persistencia (ver el comentario de cabecera de
  -- esta tabla), así que Global Constraint 1 se aplica igual: ninguna
  -- persona física puede llegar aquí, ni en `detalle` (texto libre donde
  -- el mensaje de diagnóstico más natural del mundo -- "no pude parsear
  -- X" -- arrastraría el nombre) ni en `parcial` (que sin esta guarda
  -- admite una copia literal del registro crudo, justo lo que esta tabla
  -- se diseñó para no guardar). Medido sobre los 600 registros: los 309
  -- beneficiarios enmascarados contienen `*`, y ninguno de los 291
  -- registros de organización lo contiene en ningún campo.
  --
  -- (Corregido 2026-09-14: esto YA NO se cita como "el mismo margen
  -- gratuito que `concesion_beneficiario_no_enmascarado`" -- ese margen
  -- no es gratuito fuera del día que lo midió; ver el comentario
  -- corregido de esa CHECK, arriba, para el porqué con sus
  -- denominadores. Lo que sostiene ESTA guarda no es el coste sino
  -- Global Constraint 1 más D6-9 (`PROGRESS.md` §14b) seguir abierta.)
  --
  -- ESTO NO ES COMPLETO, y hay que decirlo: comprueba el patrón de
  -- enmascarado de BDNS (un '*' literal), no "esto es una persona física"
  -- en general. Un parser con un bug que copiase un nombre real sin
  -- ningún '*' -- por ejemplo por una columna trocada -- pasaría esta
  -- CHECK sin que el esquema se entere. La disciplina de no construir esa
  -- fila en primer lugar la sostiene el parser (que nunca debería ver una
  -- persona física aquí: se lanza antes, no se cuarentena); esto es solo
  -- la red adicional que el esquema sí puede tender, y queda anotado en el
  -- report de esta tarea para quien escriba el parser.
  CONSTRAINT cuarentena_detalle_no_enmascarado
    CHECK (detalle NOT LIKE '%*%'),
  CONSTRAINT cuarentena_parcial_no_enmascarado
    CHECK (parcial IS NULL OR parcial::text NOT LIKE '%*%'),

  -- El grano: reproyectar la misma observación de L0 con el mismo parser
  -- no puede duplicar la fila de cuarentena -- un replay no es una anomalía
  -- nueva. Con un parser DISTINTO sí se añade otra fila: es una
  -- observación nueva sobre el mismo registro, y saber que la versión 2
  -- del parser también lo rechazó (o, al revés, que dejó de rechazarlo) es
  -- información que este libro existe para conservar. `page_size` se añade
  -- aquí en la revisión (C2): sin él, dos páginas de L0 que solo difieren
  -- en `page_size` compartían grano y se confundían.
  CONSTRAINT cuarentena_grano
    UNIQUE (fuente, endpoint, ventana, page_size, pagina, fetched_at, posicion, parser_version),

  -- Revisión, C2: la FK que SÍ es posible aquí, al revés que
  -- `concesion.instrumento` contra `instrumentos` (ver ese comentario más
  -- arriba). `l0_paginas_grano` (0005) es una UNIQUE de tabla completa
  -- sobre exactamente estas seis columnas, así que la FK es declarable --
  -- confirmado en la revisión contra una Postgres real -- y es la ÚNICA
  -- integridad de esquema que esta migración puede sostener sin delegarla
  -- en el parser. Sin ella, una fila de cuarentena con la `ventana` o el
  -- `fetched_at` mal escritos sería un puntero colgante: el registro crudo
  -- que esta tabla renunció a copiar (ver el comentario de cabecera) se
  -- volvería irrecuperable, y la propia justificación de no copiarlo
  -- dejaría de sostenerse.
  CONSTRAINT cuarentena_l0_paginas_fk
    FOREIGN KEY (fuente, endpoint, ventana, page_size, pagina, fetched_at)
    REFERENCES l0_paginas (fuente, endpoint, ventana, page_size, pagina, fetched_at)
);
