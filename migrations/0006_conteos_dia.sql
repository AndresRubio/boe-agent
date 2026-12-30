-- El libro de conteos: una fila por cada vez que el barrido (unidad 3)
-- pregunta a la fuente cuántos registros declara un día, y anota qué hizo
-- al respecto.
--
-- Decisión de coordinación, no renegociable aquí: este libro es un
-- REGISTRO DE OBSERVACIONES, no una caché de la verdad. La línea base
-- contra la que el barrido compara "¿ha cambiado este día?" es
-- `l0.cobertura()` -- lo que L0 sostiene realmente --, nunca el último
-- conteo que este propio libro guardó. Si la línea base fuera el último
-- *conteo* registrado aquí, un día cuya sonda tuvo éxito pero cuyo
-- re-paginado se cayó a mitad volvería a sondear el mismo número la
-- próxima vez, coincidiría consigo mismo y el barrido informaría "sin
-- cambios" para siempre sobre un agujero: el defecto de guarda satisfecha
-- mientras la propiedad se incumple, sostenido en el disco. Ver
-- PLAN.md, "The load-bearing design decision".
--
-- Entonces, ¿para qué sirve esta tabla, si no es la línea base? Para tres
-- cosas que L0 no puede contestar por sí solo:
--   - Que un día verificado y sin cambios no escribe NADA en `l0_paginas`
--     (`guardar_pagina` devuelve `sin_cambios` sin emitir ningún INSERT):
--     sin este libro no hay manera de distinguir "comprobado hoy, sin
--     cambios" de "nunca se ha mirado".
--   - El historial de cómo se mueven los conteos: un día se movió un
--     13,9% en 24 horas ocho días después de la fecha de concesión, y otro
--     ganó un registro catorce meses después (`AGENTS.md`).
--   - Cuándo se comprobó un día por última vez, que es lo que necesita el
--     re-barrido periódico completo.
--
-- Por eso es APPEND-ONLY -- igual que `l0_paginas` y por el mismo motivo:
-- cada sonda es una observación de un instante, no un estado a corregir --
-- y por eso NO lleva una columna "conteo actual" que se sobrescriba: eso
-- sería exactamente la caché que la decisión de arriba prohíbe.
--
-- El grano es (fuente, endpoint, ventana, observado_en): una fila por
-- sonda. `ventana` es la misma etiqueta ISO que `l0_paginas.ventana`
-- ('AAAA-MM-DD'), no el 'dd/mm/aaaa' que exige la API -- mismo motivo que
-- allí: ordena bien y no depende del formato de la fuente. Y aquí, a
-- diferencia de `l0_paginas`, sí se comprueba con un CHECK (ver más abajo):
-- el barrido es el primer módulo del proyecto que fabrica fechas por
-- aritmética en vez de recibirlas de una única ruta guardada, y las dos
-- formas de la misma fecha van a convivir en su mismo ámbito
-- (`_fecha_bdns` da 'dd/mm/aaaa' para la petición, `date.isoformat()` da
-- 'AAAA-MM-DD' para la etiqueta). Confundirlas es un error de una línea
-- que, sin el CHECK, escribiría un conteo real bajo una ventana que no
-- empareja con ninguna fila de L0 y no se quejaría nadie.
--
-- `total_elements` y `error` describen la SONDA -- el `pageSize=1` que
-- pregunta cuántos registros declara la fuente -- y son mutuamente
-- excluyentes: la sonda o produce un número, o produce un fallo, nunca las
-- dos cosas ni ninguna. Restricción 4 del proyecto ("un fallo nunca se
-- convierte en un cero") y restricción 5 ("un vacío sospechoso es un
-- error, no un dato") viven aquí como CHECK, no como algo que quien llame
-- tenga que recordar.
--
-- `error_accion` es una columna distinta y describe algo distinto: por qué
-- falló lo que el barrido hizo DESPUÉS de la sonda -- el re-paginado, o la
-- comprobación de que `l0.cobertura` cuadra. Separarla de `error` es una
-- corrección sobre el diseño original de esta migración (fila de revisión
-- I2): un único par `total_elements`/`error` obligaba a elegir entre "la
-- sonda tuvo éxito" y "algo falló", y el caso que más le importa al libro
-- -- la sonda funciona, declara un número, y el re-paginado que ese número
-- dispara se cae -- es precisamente el día cuyo conteo se movió lo
-- bastante para disparar un re-paginado (PLAN.md, "The history of how
-- counts move"). Con `error_accion` aparte, ese día conserva su
-- `total_elements` de sonda Y el diagnóstico del fallo posterior, sin que
-- el xor de abajo tenga que ceder ninguno de los dos.
--
-- `accion` es lo que el barrido decidió hacer con esta observación, sobre
-- un conjunto cerrado:
--   'ingerida'    -- el día no tenía ninguna cobertura en L0; se ingirió
--                    entero por primera vez.
--   'repaginada'  -- L0 tenía cobertura, pero no cuadraba con la sonda (o
--                    `l0.cobertura` no pudo declarar un número); se
--                    volvió a paginar el día entero.
--   'sin_cambios' -- L0 tenía cobertura y cuadraba con la sonda; no se
--                    escribió nada en `l0_paginas`, pero queda constancia
--                    de que se comprobó.
--   'vacia'       -- la fuente declara la ventana vacía (`bdns.VentanaVacia`).
--                    Un día así es INREPRESENTABLE en `l0_paginas`
--                    (`l0_paginas_pagina_no_vacia` lo impide, y
--                    `recorrer_dia` lanza en vez de guardar una página
--                    vacía): esta fila del libro es el ÚNICO sitio de todo
--                    el sistema donde un día confirmado vacío puede
--                    quedar registrado. No es un fallo -- es un hecho
--                    verificado -- y por eso es una acción propia y no un
--                    caso de 'fallo': un contador de fallos que la sumara,
--                    o un re-barrido que la tratara como "sin verificar",
--                    estarían informando de una anomalía sobre un día
--                    normal.
--   'fallo'       -- la sonda o el re-paginado fallaron de verdad; no hay
--                    conteo fiable que registrar y el día queda para el
--                    siguiente barrido.
--
-- `accion` y el par `error`/`error_accion` son, sin la restricción de más
-- abajo, dos formas independientes de decir "esto no salió bien", y dos
-- formas que pueden discrepar son una sola pregunta con dos respuestas
-- (revisión, hallazgo I2): una fila `accion='sin_cambios'` con `error`
-- relleno, o una fila `accion='fallo'` sin ningún error, se aceptaban
-- ambas antes de este CHECK. `conteos_dia_accion_coherente` lo cierra
-- exigiendo, para cada valor de `accion`, exactamente el patrón de
-- columnas que le corresponde -- y es total sobre el conjunto cerrado
-- (un `CASE` con las cinco ramas, no una fórmula parcial), porque una
-- restricción de coherencia que solo cubriera 'fallo' seguiría dejando a
-- 'vacia' -- que también necesita `error` relleno -- sin regla, y sería el
-- mismo defecto un nivel más arriba.
CREATE TABLE conteos_dia (
  id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fuente         text        NOT NULL,
  endpoint       text        NOT NULL,
  ventana        text        NOT NULL,
  observado_en   timestamptz NOT NULL DEFAULT now(),
  total_elements integer,
  error          text,
  error_accion   text,
  accion         text        NOT NULL,

  -- El grano, declarado en el esquema. Dos sondas del mismo día no pueden
  -- compartir instante de observación: serían la misma fila contada dos
  -- veces.
  CONSTRAINT conteos_dia_grano
    UNIQUE (fuente, endpoint, ventana, observado_en),

  -- La misma etiqueta que `l0_paginas.ventana`, y aquí sí comprobada: ver
  -- el razonamiento completo arriba, junto al comentario del grano.
  CONSTRAINT conteos_dia_ventana_es_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),

  -- Sobre la SONDA, y solo sobre ella (ver el comentario de arriba sobre
  -- `error_accion`). Quien decide si esta fila lleva el número de la
  -- sonda o su fallo es siempre quien llama a `registrar_observacion` --
  -- la fuente no rellena las dos columnas por sí misma --, así que una
  -- violación de esta restricción describe un fallo de quien llama, no
  -- una anomalía de la fuente.
  CONSTRAINT conteos_dia_conteo_xor_error
    CHECK ((total_elements IS NULL) <> (error IS NULL)),

  -- Estrictamente positivo. `total_elements` llega aquí tal cual lo
  -- declaró la fuente -- `registrar_observacion` no le da sentido, igual
  -- que `l0._leer_sobre` tampoco se lo daba a la cifra que comprueba
  -- `l0_paginas_total_elements_no_negativo` --, así que un 0 o un
  -- negativo describen algo que dijo la fuente, no un bug de este código.
  -- Un día genuinamente vacío es 'vacia' (ver arriba), nunca un 0 aquí.
  CONSTRAINT conteos_dia_total_elements_positivo
    CHECK (total_elements IS NULL OR total_elements > 0),

  -- El conjunto cerrado de arriba. Quien decide qué `accion` escribir es
  -- siempre nuestro propio código (el barrido); una violación describe una
  -- acción mal escrita o un estado nuevo sin decidir todavía, nunca algo
  -- que hizo la fuente.
  CONSTRAINT conteos_dia_accion_valida
    CHECK (accion IN ('ingerida', 'repaginada', 'sin_cambios', 'vacia', 'fallo')),

  -- La coherencia entre `accion` y el par `error`/`error_accion`, total
  -- sobre las cinco acciones (ver el razonamiento arriba). Combinada con
  -- el xor de más arriba: para las tres acciones de éxito, `error IS
  -- NULL` fuerza (vía el xor) `total_elements IS NOT NULL` -- una acción
  -- de éxito ya no se puede registrar sin el conteo que la justifica.
  -- Para 'vacia', `error IS NOT NULL` fuerza (vía el xor) `total_elements
  -- IS NULL`. Y 'fallo' admite las dos formas del fallo -- la sonda no
  -- dio número (`error` relleno) o la sonda sí dio número pero lo que
  -- vino después falló (`error_accion` relleno, `error` vacío) --, que es
  -- exactamente el caso sonda-OK/re-paginado-caído que esta migración
  -- separó en dos columnas para no perder.
  CONSTRAINT conteos_dia_accion_coherente
    CHECK (
      CASE accion
        WHEN 'vacia' THEN error IS NOT NULL AND error_accion IS NULL
        WHEN 'fallo' THEN error IS NOT NULL OR  error_accion IS NOT NULL
        ELSE              error IS NULL     AND error_accion IS NULL
      END
    ),

  -- Un mensaje de error vacío no distingue nada: una fila que declare un
  -- fallo o una ventana vacía sin decir por qué es tan inútil como no
  -- tener la columna. Bajo impacto -- estas dos columnas las escribe
  -- siempre nuestro propio código, nunca la fuente --, pero es gratis de
  -- imponer aquí y ahora.
  CONSTRAINT conteos_dia_error_no_vacio
    CHECK (error IS NULL OR error <> ''),
  CONSTRAINT conteos_dia_error_accion_no_vacio
    CHECK (error_accion IS NULL OR error_accion <> '')
);
