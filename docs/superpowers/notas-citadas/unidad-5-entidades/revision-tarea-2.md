# Cited excerpts — `unidad-5-entidades/revision-tarea-2.md`

Source: `.superpowers/sdd/unidad-5-entidades/revision-tarea-2.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The review as a whole (ronda de arreglo 1): what it reviewed

Cited by: `migraciones/0008_entidades.sql:26`.

Source lines 1–7:

~~~~~text
# Revisión de la tarea 2 — `migraciones/0008_entidades.sql` y sus tests

Rama `u5/esquema` (`f4d2942`), worktree
`/private/tmp/claude-501/.../scratchpad/wt/esquema`. Diff revisado:
`git diff construccion/unidad-5..u5/esquema` — 4 ficheros, 1.603 líneas añadidas
(`migraciones/0008_entidades.sql`, `tests/test_entidades_esquema.py`,
`tests/test_mascara.py`, `tests/test_nif.py`).
~~~~~

## M1 («la revisión», ronda de arreglo 1)

Cited by: `tests/db/test_entidades_esquema.py:851`.

Source lines 133–179:

~~~~~text
### M1 — «Nunca se fabrica un NIF» se puede desactivar sin un solo test rojo: basta con que la cuarta alternativa no sea un regex

`test_no_sobra_ni_falta_ninguna_forma` afirma en su docstring:

> «Las tres, ni una más: un cuarto patrón en la migración sería una forma de
> identificador que `extraer_nif` nunca produce, así que la columna admitiría algo
> que ningún camino de código puede escribir.»

El test cuenta `len(_patrones_del_check(...)) == 3`, y `_patrones_del_check` sólo
ve literales de la forma `~ '...'`. Una alternativa que no sea un regex es
invisible. Y el test `@db` `test_lo_que_la_fuente_no_publico_como_nif_no_entra` es
una lista escrita a mano de siete valores, no una propiedad.

**MUT‑5.** Añadí una cuarta alternativa a la CHECK:

```sql
           OR nif ~ '^[XYZ][0-9]{7}[A-Z]$'
           OR nif LIKE 'BDNS:%'),
```

Salida real de **toda** la suite:

```
997 passed, 8 deselected, 1 xfailed, 110 warnings in 85.49s (0:01:25)
```

Entradas → resultado incorrecto, verificado contra Postgres 16 con la CHECK
mutada:

```
INSERT INTO entidad (nif, id_persona, nombre_preferido)
  VALUES ('BDNS:6276670', 999, 'CUBO SINTETICO');
      clave       |     nif      | forma_juridica | es_ute
------------------+--------------+----------------+--------
 nif:BDNS:6276670 | BDNS:6276670 | B              | f
```

`'BDNS:6276670'` es, literalmente, uno de los dos ejemplos que el apartado (1)(i)
de la propia migración nombra como *«un valor con forma de clave publicada que
nadie publicó… precisamente la clase de dato que este proyecto existe para no
crear»*. Y de propina `forma_juridica` sale `'B'`: una forma jurídica fabricada.
997 verdes.

*Arreglo:* que el test textual no cuente patrones sino que compare el
`pg_get_constraintdef` completo (como sí hace
`test_el_conjunto_cerrado_es_exactamente_esos_dos` para `fuente`), o que la
comparación sea sobre la definición normalizada del catálogo y no sobre el `.sql`.
~~~~~

## M2 («la revisión», ronda de arreglo 1)

Cited by: `tests/db/test_entidades_esquema.py:923`.

Source lines 181–207:

~~~~~text
### M2 — `es_ute` no tiene ni un solo caso negativo que lo ate: ensancharlo a `V` deja la suite en 997 verdes

Los tests fijan tres puntos: `U02560001 → true`, `Q2866001G → false`,
`NULL → NULL`. No hay ningún otro prefijo probado. `es_ute` es uno de los dos
criterios de «hecho cuando» que `_constraints.md` señala como el terreno más
fértil del proyecto para el defecto de la casa.

**MUT‑10.**

```sql
  es_ute  boolean GENERATED ALWAYS AS (left(nif, 1) IN ('U', 'V')) STORED,
```

```
997 passed, 8 deselected, 1 xfailed, 110 warnings in 87.73s (0:01:27)
```

Consecuencia medida: `V` son **475 de las 29.215 organizaciones con NIF** del
barrido (`barrido_agregados.json`, `pool.prefijos`) y **29 de las 291
organizaciones del fixture** (contadas por mí sobre
`tests/fixtures/concesiones_2026-09-03.json`). Es decir: el 9,97 % del fixture y
el 1,63 % del barrido pasarían a publicarse como UTEs — y el propio apartado
(3)(a) de la migración explica que `V` son A.I.E., *«cada película estrena su
propia A.I.E.»*. Ninguna prueba se entera.

*Arreglo:* un caso negativo con un prefijo vecino y con población medida — `V`
es el obvio: `V` → `false`, con los 475/29.215 como denominador.
~~~~~

## M3 («Revisión, M3»)

Cited by: `migraciones/0008_entidades.sql:475`, `tests/db/test_entidades_esquema.py:1109`.

Source lines 209–265:

~~~~~text
### M3 — Los prefijos `K`, `L` y `M` son personas físicas, el patrón los admite, y el predicado que O1.3 usa para contarlas no los ve

**Verificado contra fuente primaria**, no repetido de la revisión paralela:

- Real Decreto 1065/2007, art. 19.2 (texto consolidado,
  <https://www.boe.es/buscar/act.php?id=BOE-A-2007-15984>): *«la L para los
  españoles residentes en el extranjero»*, *«la K para los españoles que,
  residiendo en España, sean menores de 14 años»*. Art. 20.1–20.2 reserva la `M`
  a *«una letra inicial, que será la M»* para extranjeros sin NIE. Texto
  consolidado y vigente: la `M` se sigue asignando hoy.
- Orden EHA/451/2008, arts. 2–5
  (<https://www.boe.es/boe/dias/2008/02/26/pdfs/A11374-11376.pdf>) fija la tabla de
  personas jurídicas: A, B, C, D, E, F, G, H, J, N, P, Q, R, S, U, V, W — con
  *«U. Uniones Temporales de Empresas.»* **`K`, `L` y `M` no aparecen en esa
  tabla.**

El patrón del proyecto, `^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]$`, incluye `[J-N]` y por
tanto admite `K`, `L` y `M`. Verificado contra el esquema real:

```
INSERT INTO entidad (nif, id_persona, nombre_preferido) VALUES ('K1234567A', 222, 'MENOR DE 14');
    nif    | forma_juridica | es_ute
-----------+----------------+--------
 K1234567A | K              | f
 L1234567B | L              | f
 M1234567C | M              | f
```

Qué hace este esquema con ellos: los acepta y guarda la letra en
`forma_juridica`, columna cuyo comentario la describe como *«la letra inicial del
NIF tal y como la publica la fuente»* en el contexto de forma **jurídica**. Para
un `K`/`L`/`M` no hay forma jurídica ninguna: es el marcador de una persona
física. (Lo mismo, y peor, con un DNI: verificado, `12345678Z` da
`forma_juridica = '1'` — un dígito.)

¿Es consistente con O1? **Con la mitad.** O1 manda *conservarlas* y el esquema las
conserva; O1.3 manda *contarlas y publicarlas* (`sin_clasificar`, cuota de
cuarentena) y el predicado que lo haría posible,
`boe_agent.nif.tiene_forma_de_persona_fisica`, sólo mira `DNI` y `NIE`, así que
devuelve `False` para `K1234567A`. Una persona física con NIF `K`/`L`/`M` se
guardaría **como organización y sin contarse**: la cifra que O1.3 exige publicar
saldría silenciosamente baja. Es el defecto de la casa exacto — la guarda
(«0 DNI y 0 NIE sobre 29.215», congelada en el apartado (3)(e) de `0008`) está
satisfecha mientras la propiedad que protege («sabemos qué filas son personas
físicas») no lo está para tres familias de letras que la CHECK admite a propósito.

Cuántas hay hoy: **cero**. Lo he contado yo sobre `barrido_agregados.json`
(`pool.prefijos`): los 29.215 NIF se reparten en A, B, C, D, E, F, G, H, J, N, P,
Q, R, S, U, V, W y **ninguno** en K, L ni M. Es *no he encontrado ninguno*, no
*no existe ninguno* — y la diferencia importa porque `L` (españoles residentes en
el extranjero) es justo la población de las asociaciones de emigrantes que llenan
el cubo sin NIF.

*Arreglo (no es de esta tarea, pero nace aquí):* `tiene_forma_de_persona_fisica`
tiene que cubrir `K`, `L`, `M`; y el apartado (3)(e) de `0008`, que ya no se puede
editar, quedará diciendo que la cuestión se cerró con una medición que no miró
esas tres letras.
~~~~~

## M4 («Revisión, M4»)

Cited by: `migraciones/0008_entidades.sql:612`, `migraciones/0008_entidades.sql:648`.

Source lines 267–312:

~~~~~text
### M4 — El contraejemplo con el que se justifica `es_ute = NULL` no es un contraejemplo: `U800349X` es un NRT andorrano y `FUNDACIÓ RAMON LLULL` es una fundación

La migración (y el docstring de
`test_sin_nif_no_se_inventa_ni_forma_juridica_ni_bandera`, palabra por palabra)
justifican NULL frente a `false` así:

> «hay un contraejemplo medido, no teórico: `U800349X FUNDACIÓ RAMON LLULL` está
> en el cubo sin NIF — su identificador empieza por `U` pero tiene seis dígitos,
> no siete… Con `false` por defecto, esa fila diría que no es UTE sin que nadie lo
> haya mirado.»

He mirado ese registro más de lo que lo miró la implementadora:

1. **No empareja el patrón de CIF, y eso es correcto** — `U` + 6 dígitos + letra
   son 8 caracteres; la Orden EHA/451/2008 art. 2 exige *«Un número aleatorio de
   siete dígitos»*, 9 caracteres en total. Esa parte del comentario es exacta.
2. **Pero la `U` no significa lo que el comentario da por hecho.** El formato
   letra + 6 dígitos + letra de control es el del **NRT andorrano** (OCDE,
   *Andorra — Information on Tax Identification Numbers*,
   <https://www.oecd.org/content/dam/oecd/en/topics/policy-issue-focus/aeoi/andorra-tin.pdf>),
   y en esa tabla la `U` designa **entidades parapúblicas**, no Uniones Temporales
   de Empresas. La Fundació Ramon Llull tiene sede en Andorra (Govern de
   Catalunya, <https://govern.cat/gov/notes-premsa/96226/>: *«van constituir la
   Fundació Ramon Llull al Principat d'Andorra»*). Esa `U` no es evidencia de nada
   sobre UTEs.
3. **Y la entidad es una fundación, no una UTE.** Así que `false` habría sido, en
   ese registro concreto, la respuesta **correcta**. El ejemplo no muestra un caso
   donde `false` mentiría; muestra uno donde acertaría. Está citado en contra de la
   conclusión que sostiene.

He buscado el contraejemplo que sí valdría —una UTE sin NIF extraíble— en las 80
cadenas de `barrido_agregados.json::sin_nif_verbatim`: **no hay ninguna**; el cubo
son organismos internacionales, centros de emigrantes, registros consulares y NIF
con guiones. La decisión NULL‑y‑no‑`false` me parece **correcta** por el argumento
de fondo («`false` afirma sin evidencia»), pero la evidencia con la que se apuntala
en un fichero que ya no se puede editar es falsa, y está copiada además en un
docstring de test.

**Lo que el registro sí revela, y nadie nombra.** La regla del spec
`es_ute = (forma_juridica = 'U')` es correcta *para un CIF español*. La CHECK no
establece que un valor sea un CIF español: establece que tenga su **forma**. Un
identificador extranjero con forma `U` + 7 dígitos + [0-9A-J] —el NRT andorrano
tiene 6, pero nada garantiza que el siguiente formato que aparezca en el cubo no
tenga 7— entraría en `nif`, y `es_ute` saldría `true` para algo que no es una UTE.
Eso es un hallazgo **sobre la regla del spec combinada con la CHECK**, no sólo
sobre la columna, y no está escrito ni en la migración ni en ningún test.
~~~~~

## M5 («Revisión, M5»)

Cited by: `migraciones/0008_entidades.sql:161`, `migraciones/0008_entidades.sql:217`, `migraciones/0008_entidades.sql:368`, `migraciones/0008_entidades.sql:1084`.

Source lines 314–379:

~~~~~text
### M5 — «La misma entidad no produce dos claves» sólo vale para filas coexistentes; a lo largo de su vida la clave sí cambia, y la transición es inexpresable

El apartado (1)(iv) cierra el hueco «la misma entidad llega una vez con NIF y otra
sin él» con `entidad_id_persona_unico`. Eso es cierto **para dos filas a la vez**.
No cubre la misma entidad en el tiempo. Medido por mí contra Postgres 16 con
`0001..0008` puestas:

```
=== dia 1: la entidad llega sin NIF espanol extraible ===
INSERT ... VALUES (NULL, 6276670, 'RYANAIR LTD') ON CONFLICT (clave) DO UPDATE ...
INSERT INTO entidad_nombre ... VALUES ('idp:6276670','RYANAIR LTD','bdns',114);
    clave
-------------
 idp:6276670

=== dia 2: la fuente publica ya un NIF para ese mismo idPersona ===
INSERT ... VALUES ('A28015865', 6276670, 'RYANAIR LTD') ON CONFLICT (clave) DO UPDATE ...
ERROR:  duplicate key value violates unique constraint "entidad_id_persona_unico"
DETAIL:  Key (id_persona)=(6276670) already exists.
```

El upsert que la propia migración recomienda (`ON CONFLICT (clave)`) **no captura
esa violación**: el lote entero aborta. Y la vía alternativa tampoco existe:

```
UPDATE entidad SET nif='B96863766' WHERE id_persona=6276670;
ERROR:  update or delete on table "entidad" violates foreign key constraint
        "entidad_nombre_entidad_fk" on table "entidad_nombre"
DETAIL:  Key (clave)=(idp:6276670) is still referenced from table "entidad_nombre".
```

Es decir: una entidad `idp:` **que ya tenga grafías no puede adquirir un NIF
nunca**, salvo borrando sus grafías — que es justo lo que la tabla existe para no
hacer. Y sin grafías, el `UPDATE` sí pasa y la clave cambia **en silencio**
(`idp:6276670 → nif:B96863766`), con `forma_juridica` y `es_ute` recalculados.

Tres caminos reales llevan ahí, ninguno exótico:
(a) BDNS empieza a publicar NIF para un beneficiario que antes no lo traía;
(b) **nuestra propia extracción mejora** — hay tres registros medidos con NIF
español y guiones (`J-07517430-5`, `J08520905-0`, `J-08520905-0`) que hoy no
extraen y extraerían el día que alguien normalice el guion;
(c) el mismo `idPersona` aparece en unos registros con prefijo de NIF y en otros
sin él dentro de la misma ventana — y esto **no está medido**: el 1:1 de
`_medido.md` Q4 se calculó sobre las 29.215 organizaciones **con** NIF
(`nif_multi_idpersona: {}`, `idpersona_multi_nif: {}`), así que no dice nada sobre
si un `idPersona` del cubo sin NIF aparece también con NIF. El esquema convierte
una premisa no medida en un fallo duro.

**Y la única protección que hay está sin probar.** La FK es `NO ACTION` por
omisión, lo que la migración no comenta: su comentario razona la ausencia de
`ON DELETE` (*«nada borra nunca en este esquema»*) y **no menciona `ON UPDATE`**,
que es precisamente la que importa cuando la clave del padre es una columna
generada que puede cambiar con la fila viva.

**MUT‑17.** Cambié la FK a `ON UPDATE CASCADE` — la reclave silenciosa se
propagaría a todas las grafías:

```
121 passed in 10.42s
```

Verde. Ningún test de este fichero ejecuta un solo `UPDATE`.

*Arreglo:* un test que fije el comportamiento de la FK ante un cambio de clave, y
un párrafo —o mejor, una decisión— sobre qué debe hacer la proyección cuando un
`idPersona` adquiere un NIF.
~~~~~

## M6 («Revisión, M6»)

Cited by: `migraciones/0008_entidades.sql:673`, `migraciones/0008_entidades.sql:678`, `migraciones/0008_entidades.sql:1097`, `tests/db/test_entidades_esquema.py:999`.

Source lines 381–413:

~~~~~text
### M6 — `nombre_preferido` no tiene ninguna atadura con las grafías observadas, y eso es la mitad *aplicable* de la decisión 2

La decisión 2 (*«nunca se emparejan nombres»*) y `_constraints.md` 2 dicen que
`nombre_preferido` se elige *«por frecuencia sobre cadenas exactas»*. La migración
concluye: *«El esquema no puede imponer esa forma de elegir, pero sí puede dejar
dicho aquí que cualquier otra la incumple.»*

Eso es cierto para **la frecuencia**. No lo es para **la pertenencia**: «es una de
las grafías observadas» sí es expresable en el esquema, y no se expresa ni se
menciona. Verificado:

```
UPDATE entidad SET nombre_preferido = 'Cruz Roja (normalizado, nunca publicado asi)' ...
               nombre_preferido               |     nombre_raw
----------------------------------------------+--------------------
 Cruz Roja (normalizado, nunca publicado asi) | CRUZ ROJA ESPANOLA
```

Una proyección que normalizara agresivamente, quitara acentos o eligiera por
parecido —los cuatro caminos que `_constraints.md` 2 nombra como prohibidos—
escribiría ahí una cadena que la fuente nunca publicó, y ni el esquema ni ningún
test se enterarían. Es la superficie donde esta unidad es *«más fácil de violar
por comodidad»*, con la guarda documentada y no puesta.

Del mismo hueco: **una entidad sin ninguna grafía es escribible** (verificado, 1
fila), pese a que el `NOT NULL` de `nombre_preferido` se justifica con *«toda
entidad nace de al menos un registro observado»*.

*Arreglo posible y no considerado:* `UNIQUE (entidad_clave, nombre_raw)` y una
`FOREIGN KEY (clave, nombre_preferido) REFERENCES entidad_nombre(...)
DEFERRABLE INITIALLY DEFERRED`. Puede que se descarte —el orden de escritura
obliga a diferirla, y `fuente` está en el grano—, pero se descarta razonándolo,
no omitiéndolo.
~~~~~

## m1 («Revisión, m1»)

Cited by: `migraciones/0008_entidades.sql:828`, `migraciones/0008_entidades.sql:990`, `tests/db/test_entidades_esquema.py:1027`.

Source lines 447–456:

~~~~~text
### m1 — `nombre_preferido` y `nombre_raw` admiten una cadena de sólo espacios

`CHECK (nombre_preferido <> '')` no rechaza `'   '`. Verificado: las dos tablas
aceptan `'   '`. El comentario de la CHECK dice que existe para que la entidad no
se quede *«sin nombre que mostrar, que es lo único para lo que existe la
columna»* — y `'   '` deja exactamente eso. Hereda la forma de `0007`
(`concesion_beneficiario_no_vacio`), donde el parser sí rechaza aguas arriba; pero
el argumento entero de la guarda duplicada es *«no fiarse de la clasificación que
trae el llamante»*, y aquí el espejo es más débil que el original. `btrim(x) <> ''`
lo habría cerrado.
~~~~~

## m2 («Revisión, m2»)

Cited by: `migraciones/0008_entidades.sql:1049`.

Source lines 458–471:

~~~~~text
### m2 — `entidad_nombre_grano` pone un techo silencioso a «nunca pierde una grafía ya observada»

El índice único sobre `(entidad_clave, nombre_raw, fuente)` es un btree, y una
grafía incompresible de ~3.000 bytes es irrepresentable:

```
ERROR:  index row size ... exceeds btree version 4 maximum ...
HINT:  Values larger than 1/3 of a buffer page cannot be indexed.
```

`concesion.beneficiario_raw` no tiene ese techo, así que existe un nombre que L1
acepta y que la dimensión no puede retener: la grafía no se «pierde», aborta la
ventana. Distancia al techo hoy: el `beneficiario` más largo del fixture son **135
caracteres sobre 600 registros**. Latente, pero no dicho.
~~~~~

## m3 («Revisión, m3»)

Cited by: `migraciones/0008_entidades.sql:129`.

Source lines 473–487:

~~~~~text
### m3 — «Un `INSERT` no puede nombrar `clave`, `forma_juridica` ni `es_ute`» es falso

Apartado (1)(iii). Sí puede, con `DEFAULT`, y es la forma idiomática de hacerlo:

```
INSERT INTO entidad (clave, nif, id_persona, nombre_preferido)
  VALUES (DEFAULT, 'A28015865', 777, 'CON DEFAULT');
     clave
---------------
 nif:A28015865
```

El test `test_no_se_puede_escribir_una_columna_generada` sólo prueba valores
reales, así que la afirmación del comentario es más fuerte que la prueba que la
respalda — y el comentario ya no se puede corregir.
~~~~~

## m4 («Revisión, m4»)

Cited by: `migraciones/0008_entidades.sql:799`.

Source lines 489–495:

~~~~~text
### m4 — Una cifra del fichero congelado no es verificable con los artefactos entregados

*«sobre el cubo sin NIF de 2025-11-20, de 6.276.670 a 21.549.371»* (comentario de
`entidad_id_persona_positivo`). `q3_utes_y_sinnif.json` sólo conserva
`top_por_registros`, 10 de los 31 `idPersona` de ese día; el mínimo y el máximo
sobre los 31 no se pueden reconstruir. La cifra hermana —fixture, 5.543.201 a
22.286.265, ninguno ausente— **sí** la he verificado y es exacta.
~~~~~

## m5 («Revisión, m5»)

Cited by: `migraciones/0008_entidades.sql:47`, `tests/db/test_entidades_esquema.py:1060`.

Source lines 497–507:

~~~~~text
### m5 — El fichero congelado ancla cifras a un fixture mutable, sin ningún test que las fije

«291 organizaciones» y «309 beneficiarios enmascarados» son propiedades de
`tests/fixtures/concesiones_2026-09-03.json` (verificadas: 291 + 309 = 600). Nada
en la suite afirma 291. Hay una tarea hermana escribiendo en `tests/fixtures/`
ahora mismo; si el fixture se recaptura, el comentario congelado queda mintiendo y
nada se pone rojo. Añadido: el barrido mide ese mismo día en vivo con **354**
organizaciones sobre 668 recibidos, frente a las 291 sobre 600 del fixture. Las
dos cifras son correctas —el fixture es una captura de 600 de un día que hoy tiene
668— pero la migración declara dos poblaciones en su cabecera y no advierte de que
una de ellas ya se ha movido.
~~~~~

## «La revisión midió el coste del TDD invertido»

Cited by: `tests/db/test_entidades_esquema.py:781`.

Source lines 663–673:

~~~~~text
**Sobre el TDD invertido.** La implementadora declaró honestamente que escribió la
migración antes que los tests. Lo que hay que medir no es la infracción sino su
coste, y el coste **se ve**: los tests que describen en vez de constreñir son
exactamente los que se dejaron llevar por lo que el esquema ya decía —
`es_ute` probado sólo donde la migración lo tenía en verde (M2), el patrón de NIF
contado en vez de comparado (M1, C1), las columnas listadas en un comentario en vez
de afirmadas (M7), y cero tests de `UPDATE` porque la migración no habla de
`UPDATE` (M5). Los tests que sí constriñen —los 65 `@db` de rechazo, uno por
restricción con el nombre exacto— son los que el brief especificaba de antemano.
El patrón es nítido: **donde el brief dictó la prueba, la prueba constriñe; donde
la prueba salió de leer el esquema, describe.**
~~~~~

## The review as a whole (ronda de arreglo 1): its count of findings

Cited by: `migraciones/0008_entidades.sql:26`.

Source lines 694–703:

~~~~~text
# Recuento

**Crítico: 1.** C1.
**Mayores: 7.** M1–M7.
**Menores: 8.** m1–m8.

Donde no he encontrado nada, lo digo así: **no he encontrado ninguna colisión de
claves**, **no he encontrado ninguna grafía que el esquema pierda por debajo del
techo del btree**, y **no he encontrado ningún NIF con prefijo `K`, `L` o `M` en
las 29.215 organizaciones medidas** — que no es lo mismo que decir que no existan.
~~~~~
