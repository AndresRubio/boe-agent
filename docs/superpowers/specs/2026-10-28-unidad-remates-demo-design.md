# Unidad remates-demo: RV-5, RV-6 y RV-7 de la revisión de 2026-10-25. Diseño, 2026-10-28

Los tres hallazgos de interfaz que la revisión de 2026-10-25 dejó en
`pendientes.md` sin unidad: la cobertura calla que un mes pedido no está
cargado (RV-5), las páginas dan órdenes de terminal y una URL desconocida
contesta JSON (RV-6), y tres lecturas descuidadas (RV-7). Ninguno toca una
cifra ni el esquema: no hay migración y la huella del chat no cambia.

## 1. Lo comprobado el 2026-10-28 (en `main` `d4ff020`)

- RV-5 sigue: `cobertura 2024-05` contra 5434 imprime sus filas `0/0 = sin
  denominador` y acaba; ninguna línea dice que el mes no está barrido.
  `metricas 2024-05` sí lo dice, en su bloque del periodo.
- RV-6 sigue: `ficha.linea_sin_ficha` (línea 59) y `lineas_candidatas` (línea
  239) escriben `python -m boe_agent.comandos.…` y la página los pinta tal
  cual; `web/app.py` sólo maneja `EsquemaIncompleto`, `OperationalError` y
  `DataError`, así que `/loquesea` contesta `{"detail":"Not Found"}`; y
  `web/forma.py` escribe `concesiones en las 20 filas` a mano donde
  `comandos/retrasos.py` la construye con `MAXIMO_FILAS`.
- RV-7 sigue a medias: `buscar.leer_busqueda` lee los cinco corpus con cinco
  `leer`, cinco transacciones donde `ficha` y `metricas` usan una instantánea
  (`leer_varias`); la página de la ficha tira el código que
  `ficha.lineas_salida` devuelve; y `metricas._main` duplica el cuerpo de
  `medidas()` (los dos pares mes-fichero escritos dos veces, vía `_medir`).

## 2. Decisiones

### DR-1 (RV-5) `lineas_cobertura` dice los meses pedidos sin datos, sin tocar la lectura

Con un periodo, las filas con ventana que `leer_cobertura` ya trae son las del
periodo (`0036`), así que los meses pedidos que faltan se saben sin otra
consulta: los de `periodo.meses()` sin fila de `ventanas del mes barridas`
(concesiones) y sin día de `completitud del sumario` (contratos).
`lineas_cobertura` añade al final una línea por tramo de meses seguidos sin
datos, con la forma que ya existe (`_linea_sin_datos`, la de `lineas_periodo`):
`concesiones/ventanas del mes barridas/2024-05: ninguna ventana barrida; no hay
ceros, hay datos sin mirar`. Sin periodo, ni una línea cambia. El comando y la
página pintan lo mismo, como hasta ahora.

### DR-2 (RV-6) La web no da órdenes de terminal

`ficha.linea_sin_ficha`, `lineas_candidatas` y `lineas_salida` toman
`en_la_web` (por defecto `False`: el texto de siempre). Con él, la línea de
los casados sin NIF dice que la búsqueda de la página los lista, y la de las
candidatas que cada clave de la lista enlaza a su ficha (los NIF ya salen
enlazados por `enlaces.enlazar`). La página pasa `en_la_web=True`; el comando
no cambia.

### DR-3 (RV-6) Una URL desconocida contesta la página de error, no JSON

Un manejador de `starlette.exceptions.HTTPException` en `web/app.py` pinta la
página de error con el código de la excepción (404 la que importa; cubre
también 405). La línea es fija (`404: ninguna página tiene esa dirección`),
sin eco de la ruta tecleada, y el registro lleva sólo la clase y la ruta de la
plantilla, como los otros manejadores.

### DR-4 (RV-6) La etiqueta del recorte de `retrasos` se escribe una vez

`comandos/retrasos.py` gana `ETIQUETA_RECORTE = f"concesiones en las
{MAXIMO_FILAS} filas"`, usada en su propia línea y por
`web/forma.py:ETIQUETAS_NEUTRAS` (que hoy la copia a mano, sin atadura: si
`MAXIMO_FILAS` cambiara, la etiqueta dejaría de ser neutra en la página sin
que ningún test lo viera).

### DR-5 (RV-7) `buscar` lee los cinco corpus en una instantánea

`leer_busqueda` pasa de cinco `leer` a un `leer_varias` (`REPEATABLE READ,
READ ONLY`), tras el mismo `exigir_funciones` (que deshace su transacción al
salir). Una proyección que confirme entre dos corpus ya no puede partir el
resultado.

### DR-6 (RV-7) La página de la ficha usa el código que ya recibe

`lineas_de_ficha` devuelve también el estado HTTP: 404 cuando nada coincide
(`ficha.Ninguna`), 200 en el resto (candidatas y ficha vacía son páginas con
contenido; las dos negativas de la demo, enmascarado y persona, son una
política, no un recurso ausente). Las dos rutas lo pasan a `pagina`.

### DR-7 (RV-7) `metricas._main` llama a `medidas()` y `_medir` desaparece

`MedidaImposible` ya nombra el fichero en su mensaje, así que un solo
`except` imprime lo mismo que imprimían los dos `_medir` y sale con 2. Los
pares mes-fichero quedan escritos una vez, en `medidas()`.

## 3. Pruebas

Cada decisión entra en rojo primero, en el fichero de pruebas de su módulo:
el tramo sin datos de DR-1 en `tests/comandos/test_cobertura.py` y su página
en `tests/web/test_paginas.py`; las líneas web de DR-2 y el 404 de DR-3 en
`tests/web/`; la atadura de DR-4 en `tests/web/test_forma.py`; la instantánea
de DR-5 en `tests/comandos/test_buscar.py` (como está probada en `ficha`); el
404 de DR-6 en `tests/web/test_paginas.py`; DR-7 con las pruebas de
`metricas` que ya cubren la salida con 2 de una medida imposible.

## 4. Lo que no cambia

Ni cifras, ni esquema, ni migraciones, ni `roles_demo.sql`, ni el prompt del
chat. La salida de `cobertura` sin periodo es la misma byte a byte; la de
`metricas` también (DR-7 sólo quita código duplicado).
