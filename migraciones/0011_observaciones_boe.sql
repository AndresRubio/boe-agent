-- El libro de observaciones del BOE: una fila por cada vez que se intenta
-- un día y se averigua cómo salió.
--
-- ## Por qué existe, y por qué no puede ser `conteos_dia`
--
-- BDNS tiene **dos testigos independientes** del universo de un día: una
-- sonda `pageSize=1` devuelve `totalElements` por una petición, al margen
-- de lo que hayamos almacenado. El BOE tiene **uno**: el sumario ES la
-- declaración Y es el documento. Dentro de un día eso basta y sobra --la
-- cobertura es una diferencia de conjuntos exacta contra el sumario
-- almacenado en `l0_documentos`, sin gastar red--, pero **a lo largo de un
-- rango no hay nada que atestigüe que un día llegó a intentarse**.
--
-- El agujero es concreto y está medido. Un domingo devuelve 404 y
-- `recogida_boe` vuelve antes de escribir nada, así que en `l0_documentos`
-- **`sin_edicion` y `nunca_intentado` son la misma ausencia**: 4 días de
-- los 31 de enero de 2025 (13%) y 52 de los 365 del año (14,2%). Sin esta
-- tabla, "hemos barrido el mes" es indemostrable, y las dos salidas que
-- quedan son mentiras opuestas: dar todos los domingos por completos (un
-- atajo de calendario, que informaría de una caída real del BOE en domingo
-- como si fuera un domingo normal) o darlos por nunca intentados (con lo
-- que `completo` es inalcanzable para cualquier rango de más de seis días).
--
-- Y `conteos_dia` no sirve, aunque tenga columna `fuente`. Sus CHECK
-- codifican la semántica de BDNS y están congeladas:
-- `conteos_dia_total_elements_positivo` **prohíbe el cero**, y
-- `conteos_dia_accion_coherente` exige un `error` relleno para la única
-- acción que admite no traer conteo. Un día del BOE con edición y sin
-- sección 5A --medido, y **no raro**: 3 de los 27 días de publicación de
-- enero de 2025, el 11%-- es una observación CON ÉXITO cuyo conteo es cero,
-- y en aquella tabla es inescribible salvo declarándola fallida. `0006`
-- está aplicada y su checksum cubre el fichero entero: no se arregla
-- editándola.
--
-- ## Las cifras contra las que están calibradas estas restricciones
--
-- **Enero de 2025 entero, los 31 días, medido el 2026-09-17 con 31
-- peticiones en vivo.** Es la única población de la que este fichero habla,
-- y se dice aquí entera porque **un CHECK no se puede anotar después**: en
-- cuanto esta migración se aplique, su checksum la congela.
--
--   - **27 días de publicación**; 4 domingos ausentes (05, 12, 19 y 26).
--     Todos los domingos dieron 404; todos los no-domingos publicaron.
--     Ningún día desafió el calendario en ninguna de las dos direcciones.
--   - **3 días con edición real y ninguna sección 5A** (`SinSeccion5A`):
--     2025-01-01, 2025-01-06 y **2025-01-07, un martes corriente, no
--     festivo**. El **11%** de los días de publicación.
--   - **905 anuncios declarados** en el mes. Por día de publicación:
--     **mínimo 0, máximo 89, media 33,5**; sobre los 24 días que sí
--     llevaron 5A: mínimo 6, máximo 89, media 37,7. Un reparto de ~15x.
--   - El sumario declara su propio identificador, `BOE-S-2025-N`. **La
--     hipótesis de la secuencia se cumplió en los 27 días de publicación**:
--     N es el día del año menos los domingos transcurridos. Se conoce un
--     fallo fuera del mes (2025-08-15, desviado en +1), así que es una
--     regularidad fuerte y **no un invariante**.
--   - Ni un `SumarioIlegible` en todo el mes; ninguna limitación de ritmo a
--     1 petición/segundo.
--
-- **Donde no hay medición, aquí no hay CHECK, y se dice cuál falta.** Un
-- límite congelado para siempre sin nada que lo respalde es peor que no
-- tenerlo.
--
-- ## Por qué la tabla lleva el nombre de la fuente y no una columna `fuente`
--
-- Es la diferencia con `conteos_dia`, y es deliberada. El conjunto cerrado
-- de `desenlace` de más abajo es el del BOE --un boletín que publica una
-- edición al día, o no publica-- y no significa nada para ninguna otra
-- fuente. Una columna `fuente` invitaría a meter aquí una segunda fuente
-- bajo unas CHECK calibradas sobre el BOE, que es exactamente el error de
-- `0006` un nivel más arriba. Además sería una columna con un solo valor
-- posible, que `0009` ya rechazó por decir nada e invitar a sumarse.
--
-- Tampoco lleva `endpoint`: el grano es la observación de un DÍA, no de una
-- petición. Un día cuesta 1 sumario + N anuncios y esta fila resume los
-- N+1; las peticiones sueltas ya están en `l0_documentos`, una fila cada
-- una.
--
-- ## El grano, y qué significa reobservar
--
-- `(ventana, observado_en)`: una fila por observación. Append-only, como
-- `l0_documentos` y `conteos_dia` y por el mismo motivo -- una observación
-- es un instante, no un estado a corregir--: el día que estuvo incompleto
-- estuvo incompleto, y completarlo después añade una fila, no reescribe la
-- vieja.
--
-- **Pero una observación IDÉNTICA no escribe nada**, igual que
-- `guardar_documento` y `guardar_pagina`: `registrar_observacion` compara
-- lo observado --desenlace, sumario, cifras, error-- contra la última fila
-- del día y, si coincide, no emite SQL. Sin eso, un mes re-barrido cinco
-- veces tendría 155 filas describiendo 31 hechos.
--
-- **La consecuencia, dicha en voz alta**: este libro contesta *«¿se intentó
-- este día y cómo salió?»*, y **no** contesta *«¿cuándo se miró por última
-- vez?»* -- `observado_en` es el instante de la PRIMERA vez que se observó
-- ese resultado, no el de la última comprobación. Eso último sí lo contesta
-- `conteos_dia` para BDNS, que por eso graba cada sonda. Aquí se ha
-- preferido la idempotencia, y lo que cuesta queda escrito.
--
-- ## `desenlace`, el conjunto cerrado
--
--   'completo'    -- el sumario declaró N anuncios 5A (N > 0) y el almacén
--                    los tiene todos. La diferencia de conjuntos contra
--                    `l0_documentos` es vacía.
--   'incompleto'  -- el sumario declaró N y el almacén tiene menos.
--                    **No observado en enero de 2025**: ningún anuncio que
--                    un sumario real declarase dejó de llegar. La rama
--                    existe por construcción del conjunto, no por medición.
--   'sin_5a'      -- hubo edición y **declaró CERO** anuncios de
--                    contratación. 3 de 27 días de publicación (11%). Es
--                    un éxito, no un fallo, y esta fila es el único sitio
--                    de todo el sistema donde ese cero queda como cifra:
--                    en `l0_documentos` el día deja su sumario y ni un
--                    anuncio, que es la misma forma que tiene un día cuyos
--                    anuncios no llegaron.
--   'sin_edicion' -- se pidió y contestó 404, y es domingo. **La fila que
--                    esta tabla existe para poder escribir.** No declara
--                    cero: nadie declaró nada, porque no hubo edición que
--                    declarase. Por eso `declarados` va a NULL y no a 0, y
--                    es la distinción que ningún atajo de calendario da.
--   'fallo'       -- el día no se pudo cerrar: un `SumarioIlegible`, un
--                    404 entre semana, un corte de transporte. Lleva
--                    diagnóstico y conserva lo que llegase a averiguarse.
--
-- Cinco, y no cuatro: `sin_5a` y `sin_edicion` son **hechos distintos
-- sobre el día** y colapsarlos es la conflación que `Seccion5AAusente`
-- llevaba dentro antes de partirse en dos excepciones hermanas.

CREATE TABLE observaciones_boe (
  id           bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  ventana      text        NOT NULL,
  observado_en timestamptz NOT NULL DEFAULT now(),
  desenlace    text        NOT NULL,
  sumario_id   text,                  -- 'BOE-S-AAAA-N', NULL si no hubo edición
  declarados   integer,               -- anuncios 5A que el sumario declaró
  almacenados  integer,               -- cuántos de ésos tiene L0
  error        text,                  -- sólo para 'fallo'

  -- El grano. Dos observaciones del mismo día no pueden compartir instante:
  -- serían la misma fila contada dos veces.
  --
  -- Consecuencia que conviene saber antes de tropezarla: **`now()` en
  -- Postgres es `transaction_timestamp()`**, el instante en que arrancó la
  -- transacción, no el del INSERT. Dos observaciones distintas del mismo
  -- día escritas en una MISMA transacción colisionan aquí. No es un
  -- problema para `registrar_observacion`, que confirma cada fila y por
  -- tanto abre transacción nueva; sí lo es para quien escriba a mano, que
  -- tiene que pasar `observado_en` explícito.
  CONSTRAINT observaciones_boe_grano
    UNIQUE (ventana, observado_en),

  -- La misma etiqueta ISO que `l0_documentos.ventana`, y por el mismo
  -- motivo comprobada aquí: el barrido de un rango fabrica fechas por
  -- aritmética, y una etiqueta con otra forma escribiría una observación
  -- real bajo una ventana que no empareja con ninguna fila de L0 -- la
  -- cobertura del día se calcularía contra un conjunto almacenado vacío y
  -- nadie se quejaría.
  --
  -- **Comprueba la FORMA, no que la fecha exista**: '2025-13-45' pasa,
  -- igual que en `l0_documentos_ventana_es_fecha_iso` (el agujero que D7-9
  -- dejó a propósito). Se repite el mismo agujero a sabiendas y no se
  -- estrecha: una comprobación de calendario en SQL sería una segunda
  -- definición de "fecha válida" al lado de la de `date.fromisoformat`, y
  -- las dos copias de una regla divergen. Quien fabrica la fecha es
  -- `date`, no una cadena montada a mano.
  CONSTRAINT observaciones_boe_ventana_es_fecha_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),

  -- El conjunto cerrado de arriba. Quien decide qué desenlace escribir es
  -- siempre nuestro propio código; una violación describe un desenlace mal
  -- escrito o un estado nuevo sin decidir todavía, nunca algo que hizo la
  -- fuente. Los tres que enero de 2025 produjo de verdad son 'completo'
  -- (24 días), 'sin_5a' (3) y 'sin_edicion' (4); 'incompleto' y 'fallo' no
  -- se observaron en el mes y están por construcción.
  CONSTRAINT observaciones_boe_desenlace_valido
    CHECK (desenlace IN
      ('completo', 'incompleto', 'sin_5a', 'sin_edicion', 'fallo')),

  -- La coherencia entre el desenlace y las cuatro columnas que lo
  -- describen, **total sobre los cinco** -- un `CASE` con las cinco ramas y
  -- un `ELSE false`, no una fórmula parcial. Es la lección de
  -- `conteos_dia_accion_coherente`: una coherencia que sólo cubriera
  -- 'fallo' dejaría a los otros cuatro sin regla, y sin `ELSE` un desenlace
  -- desconocido daría NULL, que en un CHECK **pasa**.
  --
  -- Rama a rama, y cada una dice qué distinción protege:
  --
  --   'sin_edicion' -- sin sumario y **sin cifras**. Un 0 aquí diría
  --                    "declaró cero", que es 'sin_5a': son los dos hechos
  --                    que toda esta tabla existe para separar, y si la
  --                    misma fila pudiera escribirse de las dos maneras la
  --                    separación sería sólo una convención de quien llama.
  --   'sin_5a'      -- hubo edición (luego hay identificador, y los 27 días
  --                    de publicación de enero lo declararon) y
  --                    `declarados = 0`. `almacenados = 0` también: un día
  --                    sin 5A no puede tener anuncios 5A almacenados.
  --   'completo'    -- `almacenados = declarados`, y `declarados > 0`. El
  --                    `> 0` es **definicional, no un límite sobre la
  --                    fuente**: un cero declarado es 'sin_5a', y dos
  --                    representaciones del mismo hecho son dos respuestas
  --                    a una sola pregunta. El mínimo medido sobre los 24
  --                    días con 5A es 6, y **ese 6 no está aquí**: sobre un
  --                    mes no hay base para un suelo, y un día real de 1
  --                    anuncio ya existe fuera del mes (2025-08-15).
  --   'incompleto'  -- `almacenados < declarados`, con `declarados > 0` por
  --                    lo mismo. Un 'incompleto' que estuviera completo, o
  --                    al revés, es la guarda satisfecha mientras la
  --                    propiedad se incumple.
  --   'fallo'       -- **sólo** exige diagnóstico. No se le pide nada a las
  --                    cifras a propósito: el día cuyo sumario llegó y cuyo
  --                    recorrido se cayó después tiene que conservar lo que
  --                    alcanzó a averiguar -- es el caso que obligó a `0006`
  --                    a partir su `error` en dos columnas para no perderlo.
  --                    Aquí no hace falta partir nada porque el BOE es una
  --                    sola cadena de peticiones, no una sonda y una acción.
  --                    **Enero no produjo ni un fallo**, así que esta rama
  --                    no está calibrada contra nada y por eso es la
  --                    permisiva: apretarla sería inventarse la forma de un
  --                    fallo que nadie ha visto.
  --
  -- **Cada rama declara sus NOT NULL antes de comparar, y eso no es
  -- verbosidad.** Un CHECK que devuelve NULL **pasa**, así que
  -- `declarados = 0` con `declarados` a NULL no rechaza: acepta. La primera
  -- versión de esta restricción tenía justo ese agujero y un `sin_5a` sin
  -- ninguna cifra entraba -- el día con edición y cero anuncios habría
  -- quedado indistinguible del día sin edición, que es el único hecho que
  -- esta tabla existe para separar. Se dice aquí porque es exactamente la
  -- clase de defecto que no se puede corregir después: el fichero se
  -- congela con lo que tenga.
  --
  -- El `ELSE false` cierra el resto: sin él, un desenlace desconocido daría
  -- NULL y pasaría esta restricción entera, apoyándose en que
  -- `..._desenlace_valido` lo cace. Con él, **un desenlace nuevo tiene que
  -- venir a esta CHECK a decir qué columnas le corresponden**, que es donde
  -- se decide si de verdad es uno nuevo. El precio, dicho para que nadie lo
  -- descubra depurando: sobre un desenlace inventado saltan las dos CHECK,
  -- y Postgres evalúa las de una tabla **por orden alfabético de nombre**,
  -- así que la que se nombra en el error es `..._desenlace_coherente`.
  CONSTRAINT observaciones_boe_desenlace_coherente
    CHECK (
      CASE desenlace
        WHEN 'sin_edicion' THEN
          sumario_id IS NULL AND declarados IS NULL
          AND almacenados IS NULL AND error IS NULL
        WHEN 'sin_5a' THEN
          sumario_id IS NOT NULL AND error IS NULL
          AND declarados IS NOT NULL AND almacenados IS NOT NULL
          AND declarados = 0 AND almacenados = 0
        WHEN 'completo' THEN
          sumario_id IS NOT NULL AND error IS NULL
          AND declarados IS NOT NULL AND almacenados IS NOT NULL
          AND declarados > 0 AND almacenados = declarados
        WHEN 'incompleto' THEN
          sumario_id IS NOT NULL AND error IS NULL
          AND declarados IS NOT NULL AND almacenados IS NOT NULL
          AND declarados > 0 AND almacenados < declarados
        WHEN 'fallo' THEN
          error IS NOT NULL
        ELSE false
      END
    ),

  -- El identificador del sumario, tal y como lo declara la fuente: los 27
  -- sumarios de enero de 2025 traen 'BOE-S-2025-N'. Es la misma forma que
  -- `l0_documentos_prefijo_concuerda_con_endpoint` exige para un sumario,
  -- y aquí no es una copia ociosa: un día que falla después de leer el
  -- identificador conserva el número **sin** que L0 tenga ninguna fila suya.
  --
  -- **Lo que este CHECK deliberadamente NO comprueba es la secuencia.** N
  -- fue el día del año menos los domingos transcurridos en los 27 días de
  -- enero, pero se conoce un fallo fuera del mes --2025-08-15, desviado en
  -- +1-- así que es una regularidad fuerte y no un invariante. Congelarla
  -- aquí rechazaría un día real del BOE para siempre. Su sitio es una
  -- CONSULTA sobre el rango: un hueco en la secuencia es evidencia gratis
  -- de un día que nunca vimos, y por eso `sumario_id` se guarda.
  --
  -- La viola **la fuente**, no este código: el número lo escribe el BOE.
  CONSTRAINT observaciones_boe_sumario_id_bien_formado
    CHECK (sumario_id IS NULL OR sumario_id ~ '^BOE-S-\d{4}-\d+$'),

  -- El año del identificador tiene que ser el de la ventana, igual que en
  -- `l0_documentos_anio_concuerda_con_ventana` y por lo mismo: caza un día
  -- anotado bajo la ventana equivocada, que si no la cobertura del rango
  -- daría por observado un día que nadie observó **y** por no intentado uno
  -- que sí. También la viola la fuente.
  CONSTRAINT observaciones_boe_sumario_anio_concuerda_con_ventana
    CHECK (sumario_id IS NULL
           OR split_part(sumario_id, '-', 3) = left(ventana, 4)),

  -- **El cero es legítimo y no lleva suelo**: 3 de los 27 días de
  -- publicación de enero de 2025 (11%) declararon cero anuncios 5A con
  -- edición publicada. Ésta es exactamente la CHECK que `0006` escribió al
  -- revés (`total_elements > 0`) y por la que aquel libro no se puede
  -- reutilizar.
  --
  -- **Y no lleva techo.** El máximo medido es 89 en un día, la media 33,5 y
  -- el reparto ~15x sobre un solo mes: no hay base para ninguna cifra, y un
  -- techo congelado rechazaría un día grande real. Lo único que se afirma
  -- es que un NEGATIVO es imposible, y eso no es una medición sino una
  -- propiedad de contar: `declarados` es el tamaño de un conjunto que
  -- construimos nosotros recorriendo la 5A, no una cifra que la fuente
  -- declare, así que un negativo es un bug de este código.
  --
  -- Sólo alcanza a la rama 'fallo': en las otras cuatro la coherencia de
  -- arriba ya fija el valor. Está por esa rama, que es la que se deja libre.
  CONSTRAINT observaciones_boe_declarados_no_negativo
    CHECK (declarados IS NULL OR declarados >= 0),

  CONSTRAINT observaciones_boe_almacenados_no_negativo
    CHECK (almacenados IS NULL OR almacenados >= 0),

  -- Un diagnóstico vacío no distingue nada: una fila que declare un fallo
  -- sin decir por qué es tan inútil como no tener la columna. La escribe
  -- siempre nuestro código, nunca la fuente.
  CONSTRAINT observaciones_boe_error_no_vacio
    CHECK (error IS NULL OR error <> '')
);

-- La consulta del rango es *la última observación de cada día de este
-- calendario*, un `DISTINCT ON`/`LATERAL` por ventana y `observado_en`
-- descendente. Un mes son 31 sondas de dos columnas sobre una tabla que
-- crece un puñado de filas al día, así que el índice no es por tamaño: es
-- porque esa consulta es la única que este libro sirve, y ordenarla es
-- gratis aquí.
CREATE INDEX observaciones_boe_por_ventana
  ON observaciones_boe (ventana, observado_en DESC);
