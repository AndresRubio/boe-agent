# Cited excerpts — `unidad-5-entidades/revision-tarea-5.md`

Source: `.superpowers/sdd/unidad-5-entidades/revision-tarea-5.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## M-1 de la revisión

Cited by: `tests/db/test_entidades.py:1136`, `tests/db/test_entidades.py:1627`.

Source lines 152–174:

~~~~~text
### M-1 — La guarda de «sin red» sólo conoce dos nombres: una llamada de red de verdad dentro de `proyectar_entidades` deja la suite en verde

El brief nombraba el ataque exacto —
`from socket import socket as _sock` — y el detector escrito
(`_nombres_de_red_importados`) filtra por `n.rsplit(".", 1)[-1] in {"http",
"httpx"}`. `socket`, `ssl`, `urllib` y `urllib.request` pasan de largo, y no es
teórico: `socket`, `ssl`, `urllib` y `urllib.parse` **ya están en el grafo de
importación** del módulo hoy, arrastrados por psycopg.

Mutación aplicada dentro de `proyectar_entidades`, no un import decorativo sino
un `connect_ex` a una IP pública:

```
=== MUT-red
    sha256 b7f451731ad8 -> f9292c20dced  (aplicada)
    | 65 passed in 21.08s
    exit=0
```

La restricción 4 dice *«propiedad estructural, no promesa»*. Lo que está
impuesto es «el módulo no importa dos nombres concretos»; lo que se afirma es
«no puede tocar la red». `test_ninguna_funcion_publica_declara_un_parametro_cliente`
cierra bien la otra mitad (un `Cliente` recibido como parámetro), pero no ésta.
~~~~~

## M-2 de la revisión

Cited by: `tests/db/test_entidades.py:1655`.

Source lines 176–205:

~~~~~text
### M-2 — Esta proyección **pone a cero** las grafías del otro libro, y con suficientes se queda bloqueada a sí misma

La constante `FUENTE` promete lo contrario:

> *«cuando exista la tabla de BOE, su proyección escribirá aquí `'boe'` sin
> tocar estas filas, porque el grano de `entidad_nombre` incluye `fuente`»*

La inversa no se cumple. `_grafias_almacenadas` lee **todas** las filas sin
filtrar por `fuente`, y `del_lote` sólo contiene tríos con `FUENTE='bdns'`, así
que toda grafía `'boe'` es, para esta proyección, una grafía perdida.

```
133 grafias bdns + 5 de boe; las de boe antes: [9, 9, 9, 9, 9]
tras reproyectar SOLO BDNS, las de boe: [0, 0, 0, 0, 0]  retenidas_a_cero=5
```

Y por encima del umbral, el bloqueo. Con **una sola** grafía `'boe'` sobre dos
de BDNS:

```
DimensionMenguada: la proyección conserva 2 supervivientes de las 3 grafías
que tenían recuento, por debajo del 80% que exige UMBRAL_MERMA.
```

No hay bandera para saltárselo — por diseño — así que la proyección de BDNS
quedaría permanentemente rechazada por los datos que escribió la de BOE.

El §7.4 del informe declara que *«hoy la rama `'boe'` no la recorre nada»*. Eso
es cierto y es otra cosa: el problema no es que la rama esté vacía, es que el
camino de BDNS **sí** recorre las filas de BOE, y las destruye.
~~~~~

## M-3 de la revisión

Cited by: `tests/db/test_entidades.py:1706`.

Source lines 207–228:

~~~~~text
### M-3 — Una grafía larga aborta la proyección para siempre, también fuera de `ErrorIngesta`

`concesion.beneficiario_raw` es `text` sin tope; `entidad_nombre_grano` es un
btree. Con un nombre incompresible de 4.010 caracteres:

```
concesion ACEPTA un beneficiario_raw de 4010 caracteres
la proyeccion ABORTA: ProgramLimitExceeded: index row size 4048 exceeds btree
    version 4 maximum 2704 for index "entidad_nombre_grano"
   es ErrorIngesta? False
   transaccion del llamante rota: InFailedSqlTransaction
```

(Con texto repetitivo no salta: la compresión del índice lo absorbe. Hace falta
texto incompresible, cosa que un nombre real con mojibake se acerca a ser.)

El §7.2 lo declara como *«hay grafías que `concesion` acepta y `entidad_nombre`
no puede retener»*, y eso subestima el daño: no es que **esa** grafía se pierda,
es que **toda la dimensión** deja de poder construirse mientras esa fila esté
vigente en L1, porque la proyección es de toda la tabla, no tiene ventana y no
tiene cuarentena. Esto y C-2 son la misma carencia: **la proyección no tiene
frontera de errores**; `concesiones_versionadas.py` tiene `cuarentena` para esto y aquí no hay nada.
~~~~~

## M-4 de la revisión

Cited by: `tests/db/test_entidades.py:185`, `tests/db/test_entidades.py:608`.

Source lines 230–259:

~~~~~text
### M-4 — El espía de «append-only» mira la capa correcta pero **el escenario equivocado**: tres de los cuatro caminos de escritura no los ve nunca

El espía parchea `psycopg.Cursor.execute` / `executemany`, que es la capa
correcta — canario: un `DELETE FROM entidad_nombre WHERE false` metido en
`_upsert_entidades` sí lo caza:

```
=== Rcanario DELETE-en-camino-vigilado
    | FAILED tests/test_entidades.py::TestNadaSeBorraNunca::test_la_proyeccion_no_ejecuta_ningun_delete_ni_truncate
    | 1 failed, 64 passed in 18.05s
```

Pero su escenario es `_sembrar` + **una sola** `proyectar_entidades` sobre una
base recién migrada, y en esa pasada `_promover`, `_liberar_id_persona` y
`_retener_a_cero` salen por su `return` temprano. El mismo `DELETE` en cada uno
de los tres deja la suite entera en verde:

```
=== Rretener   | 65 passed in 17.92s   exit=0
=== Rpromover  | 65 passed in 17.60s   exit=0
=== Rliberar   | 65 passed in 18.07s   exit=0
```

La afirmación del informe («no hay ningún `DELETE`/`TRUNCATE`; test que espía
las sentencias») está vigilada sobre el camino de alta, que es justo el único
donde nadie escribiría un borrado. El control positivo del propio test
(`assert any(INSERT)`) se cumple y no detecta el hueco.

*(La propiedad de fondo sí se sostiene hoy por otras vías — ver §2 — pero la
guarda no es la que dice ser.)*
~~~~~

## M-5 de la revisión

Cited by: `tests/db/test_entidades.py:1806`.

Source lines 261–283:

~~~~~text
### M-5 — La restricción 6 está impuesta como «hay una cadena no vacía», no como «el nombre de la población es cierto»

`Cuota` obliga a llevar el nombre de la población, y eso es real y es bueno.
Lo que ningún test comprueba es que ese nombre **diga la verdad**. Sustituido
`POBLACION_CONCESIONES` por exactamente el denominador equivocado del incidente
que la restricción 6 existe para impedir:

```python
POBLACION_CONCESIONES = "registros recibidos de la API el dia entero"
```

```
=== PC-pob
    sha256 b7f451731ad8 -> 972d139ed342  (aplicada)
    | 65 passed in 18.34s
    exit=0
```

Los dos tests que la vigilan afirman `isinstance(str)` y `.strip()`. El texto
original dice literalmente *«no registros recibidos de la API»* porque la
confusión entre las dos poblaciones ya costó una decisión («84,2 %»); invertirlo
hasta decir lo contrario no rompe nada. Lo mismo vale para `POBLACION_DINERO` y
`POBLACION_ENTIDADES`.
~~~~~

## m-2 de la revisión

Cited by: `tests/db/test_entidades.py:1901`.

Source lines 301–312:

~~~~~text
### m-2 — La regla documentada de a qué NIF se pega el cubo es prosa

`DerivaNifIdPersona` documenta *«la del NIF menor en orden de puntos de
código»*. Cambiado `min(del_lote)` por `max(del_lote)` en `_nif_del_cubo`:

```
=== PC-min   | 65 passed in 18.00s   exit=0
```

No rompe la recomputabilidad (`max` también es determinista), pero la regla
publicada no está vigilada, y es la que decide a qué entidad se cuelga el
dinero de una fila sin NIF cuando su `idPersona` tiene varios.
~~~~~

## m-5 de la revisión

Cited by: `tests/db/test_entidades.py:1457`, `tests/db/test_entidades.py:1988`.

Source lines 332–346:

~~~~~text
### m-5 — `UMBRAL_MERMA` es una proporción del estado actual: la sangría lenta nunca salta

Doctrina heredada de `taxonomias` y `l1`, así que no es un descuido de esta
tarea, pero aquí tiene una consecuencia medida: 449 de 2.257 grafías
(19,9 %) puestas a cero en una sola pasada, sin aviso —

```
(c) borrado silencioso: 449 de 2257 grafias (19.9%) puestas a cero sin aviso;
    retenidas_a_cero=449; suma(veces) 2739 -> 2029
```

— y como el denominador de la pasada siguiente son las grafías que **quedan**
con recuento, cinco pasadas así dejan un tercio de la dimensión, todas legales.
`grafias_retenidas_a_cero` sí lo publica en el reparto; nada lo compara con
nada.
~~~~~

## m-6 de la revisión

Cited by: `tests/db/test_entidades.py:1861`, `tests/db/test_entidades.py:1879`.

Source lines 348–361:

~~~~~text
### m-6 — `es_ute` marca `true` a un identificador extranjero con forma de CIF

Confirmado, tal y como lo predijo la revisión de la tarea 2 y lo declara el
§7.1:

```
extraer_nif('U1234567A SOCIETE ETRANGERE SARL') = 'U1234567A'
entidad nif:U1234567A: es_ute=True forma_juridica='U'
```

Es Menor y no Mayor porque la detección exige un dato que el proyecto no tiene
y la exposición está medida (*no he encontrado ninguno* sobre 80 cadenas del
cubo sin NIF). Ver §4.1 para por qué la divulgación, aun siendo correcta,
declina el remedio que esta misma unidad usó para la misma forma de problema.
~~~~~
