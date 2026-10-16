# Cited excerpts — `unidad-5-entidades/rerevision-tarea-2.md`

Source: `.superpowers/sdd/unidad-5-entidades/rerevision-tarea-2.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## Mayor 1 (re-revisión; «revisión ronda 2, Mayor 1» in `0008`)

Cited by: `tests/db/test_entidades_esquema.py:1306`, `migraciones/0008_entidades.sql:550`.

Source lines 397–441:

~~~~~text
### Mayor 1 — `es_ute` ya no cumple `es_ute = (forma_juridica = 'U')`, y la migración sigue afirmando que sí

El cambio de M3 partió la identidad que la propia columna documenta. La migración
dice, en el comentario de `es_ute`:

> `es_ute = (forma_juridica = 'U')`, y por tanto NULL cuando no hay NIF. Se
> deriva de `nif` y no de `forma_juridica` porque PostgreSQL no deja que una
> columna generada referencie a otra columna generada; **el resultado es
> idéntico, `left(nif, 1)` es la misma expresión**.

Ya no lo es. Medido contra una Postgres real:

```
 nif | forma_juridica | es_ute | (forma_juridica = 'U') | coinciden?
   ('12345678Z', None,  False, None, False)
   ('K2866001G', None,  False, None, False)
   ('Q2866001G', 'Q',   False, False, True)
   ('U02560001', 'U',   True,  True,  True)
   ('X1234567L', None,  False, None, False)
   (None,        None,  None,  None,  True)

 filas donde la regla del spec y la columna NO coinciden: [(3,)]
```

Tres de seis. Para un DNI, un NIE o un `K`/`L`/`M`, la columna dice `false`
("no es una UTE") y la regla del spec da NULL ("no hay dato"), que es justo la
distinción que `_constraints.md` 6 obliga a mantener y que M4 defiende media
página más arriba **en el mismo comentario**.

Por qué es Mayor y no cosmético, en tres partes:

1. Es **un comentario que dice algo falso en un fichero que se congela por
   checksum**, que es exactamente la clase de defecto que tres de los arreglos de
   esta ronda (m3, m4, M5) existen para corregir. Y esta ronda lo introdujo.
2. `postproceso/01-derivadas.md` define `es_ute` como `forma_juridica = 'U'`,
   marcado **objective**. Quien implemente la derivada leyendo el spec obtendrá
   NULL donde la columna da `false`. El esquema y el spec divergen y nada lo
   vigila.
3. No hay ningún test que compare las dos expresiones. `TestEsUteEsVerdadSoloParaLaU`
   sólo barre iniciales de NIF válidos, y ahí las dos coinciden; la divergencia
   vive justo en la población que O1 manda conservar.

Cuál de los dos valores es el correcto no lo decido yo —`false` para una persona
física es defendible— pero **uno de los tres textos tiene que cambiar**, y el
único que todavía se puede cambiar sin un `0009` es el de la migración.
~~~~~

## Mayor 2 (re-revisión; «revisión ronda 2, Mayor 2» in `0008`)

Cited by: `tests/db/test_entidades_esquema.py:1207`, `tests/db/test_entidades_esquema.py:1212`, `tests/db/test_entidades_esquema.py:1270`, `migraciones/0008_entidades.sql:1140`.

Source lines 443–476:

~~~~~text
### Mayor 2 — la red de completitud no tiene dimensión de trigger: un `BEFORE INSERT` ensancha `entidad.nif` con 122 verdes

`TestCompletitudRestriccionesEntidades` se describe como una red triple:
`pg_constraint`, `pg_index` y `pg_attribute.attnotnull`. `TestFormaDeLasColumnas`
añade la cuarta, el conjunto de columnas. Ninguna mira `pg_trigger` ni `pg_proc`.

`RR-M1d` — se añade al final de la migración una función y un trigger
`BEFORE INSERT` que normaliza guiones:

```
    MUTACION APLICADA: migraciones/0008_entidades.sql +11/-0 lineas
    objetivos: tests/test_entidades_esquema.py
    ULTIMA LINEA: 122 passed in 17.00s
    VEREDICTO: *** NO ES LO ESPERADO *** (esperaba rojo)
```

Y esto es lo que permite de verdad, medido contra una Postgres real:

```
sin trigger: 'J-07517430' rechazado por entidad_nif_es_una_forma_publicada
con trigger: la fila entra como [('nif:J07517430', 'J07517430', 'J')]
triggers no internos sobre `entidad`: 1 -- la red de completitud no mira pg_trigger
```

Un NIF con guiones —uno de los cuatro valores que la propia migración nombra como
prohibidos, y uno de los tres medidos en el cubo sin NIF— entra en `entidad.nif`
fabricado, con su clave `nif:` y su `forma_juridica`, y la tanda entera sigue
verde. La promesa "nunca se fabrica un NIF" está atada por tres redes sobre **la
CHECK** y por ninguna sobre **la tabla**.

Es la misma forma que M7 (*"una columna que nadie declaró"*) un escalón más
arriba: un trigger que nadie declaró. La diferencia es que un trigger puede
reescribir valores, no sólo existir. El arreglo es una línea más en la red:
`pg_trigger WHERE NOT tgisinternal` vacío para las dos tablas.
~~~~~

## Menor 3 (re-revisión, ronda 2)

Cited by: `tests/dominio/test_mascara.py:327`, `tests/dominio/test_mascara.py:334`.

Source lines 549–571:

~~~~~text
### Menor 3 — el barrido de máscara no mira nada de lo que va antes del primer `CONSTRAINT`

`constraints_que_mencionan` parte el SQL por las marcas `CONSTRAINT\s+(\w+)` y
recorre los trozos **entre** marcas: todo lo anterior a la primera queda fuera del
barrido. Una guarda de máscara escrita en línea sobre la columna —forma
perfectamente idiomática, y sin nombre— vive ahí.

`RR-BARRIDO-CIEGO` — se añade `CHECK (nombre_preferido NOT LIKE '*%')` (la
máscara **estrechada**, el hueco exacto del Critical original) en línea sobre la
columna:

```
    MUTACION APLICADA: migraciones/0008_entidades.sql +1/-1 lineas
    objetivos: tests/test_mascara.py
    ULTIMA LINEA: 22 passed in 0.04s
    VEREDICTO: *** NO ES LO ESPERADO *** (esperaba rojo)
```

Para `entidad` y `entidad_nombre` la red de completitud lo taparía por el nombre
automático que PostgreSQL le pone. Para una tabla futura sin esa red, no hay
nada — que es literalmente el argumento con el que el test existe. El docstring
de `constraints_que_mencionan` nombra dos limitaciones (`/* */` y literales
multilínea) y no ésta.
~~~~~

## Menor 4 (re-revisión)

Cited by: `tests/db/test_entidades_esquema.py:1358`.

Source lines 573–582:

~~~~~text
### Menor 4 — la afirmación que m3 corrigió sigue sin test

El apartado (1)(iii) dice ahora: *"sí puede nombrarlas con `DEFAULT`, que es la
forma idiomática y funciona (`VALUES (DEFAULT, ...)` deja que la columna se
calcule)"*. No hay ningún test en la suite que ejecute un
`INSERT ... VALUES (DEFAULT, ...)` sobre `entidad` (`grep DEFAULT` sobre
`tests/test_entidades_esquema.py` sólo devuelve docstrings). La afirmación
anterior era falsa y sin test; la nueva es cierta y sigue sin test. En un fichero
que se congela, una afirmación sobre comportamiento sin test es lo mismo que la
que se acaba de corregir, con mejor suerte.
~~~~~

## Menor 5 («revisión ronda 2, Menor 5» in `0008`)

Cited by: `migraciones/0008_entidades.sql:761`.

Source lines 584–631:

~~~~~text
### Menor 5 — arreglar `boe_agent.nif` exigirá un `0009` en cuanto `0008` se aplique

La divergencia del salto de línea **es real**, verificada sobre el módulo:

```
'Q2866001G\n'  CIF True   DNI False  NIE False
'12345678Z\n'  CIF False  DNI True   NIE False  | tiene_forma_de_persona_fisica: True
'X1234567L\n'  CIF False  DNI False  NIE True   | tiene_forma_de_persona_fisica: True
'Q2866001G\n\n' -> ninguno    'Q2866001G\r' -> ninguno
```

Afecta a las tres formas y también a `tiene_forma_de_persona_fisica`, no sólo al
NIF. `extraer_nif` no puede producirlo (`split()`), como dice el informe.

**Y el test que "se retira solo" hace exactamente lo que dice.** `RR-AUTORRETIRO`
— se arregla `nif.py` (los tres `$` pasan a `\Z`), que es la condición bajo la
cual el test declara que se cae:

```
    MUTACION APLICADA: src/boe_agent/nif.py +3/-3 lineas
    ULTIMA LINEA: 1 failed, 28 passed in 5.46s
    FAILED ...::test_el_unico_punto_en_que_la_base_y_el_oraculo_discrepan
    E   AssertionError: boe_agent.nif ya no acepta un salto de línea final:
        retira este test y devuelve el valor a _NO_SON_NIF_PUBLICADO
```

Se cae **ruidosamente y con la instrucción dentro del mensaje**. No es un test
que deje de probar en silencio: la aserción de la precondición va primero, y es
la que falla. Bien construido.

**Lo que el informe no dice, y hay que enrutar.** Ese mismo arreglo pone rojo
otro test, y no es el del auto-retiro (`RR-ACOPLE`):

```
    objetivos: tests/test_nif.py
    ULTIMA LINEA: 1 failed, 33 passed in 0.05s
    FAILED ...::test_la_check_lleva_exactamente_los_tres_patrones_del_modulo
    E   AssertionError: entidad_nif_es_una_forma_publicada lleva
        ['^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]$', ...], pero boe_agent.nif define
        CIF='^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]\Z', ...
```

El test de texto compara los patrones del módulo **carácter a carácter** contra
los literales de `0008`. Arreglar `nif.py` obliga a reescribir la CHECK. Mientras
`0008` no esté aplicado, es una línea más en el mismo commit; el día que lo esté,
es un `0009` obligatorio o un rojo permanente. **Es un motivo concreto para
enrutar el arreglo de `nif.py` ANTES de aplicar `0008`**, y el informe no lo
menciona.
~~~~~
