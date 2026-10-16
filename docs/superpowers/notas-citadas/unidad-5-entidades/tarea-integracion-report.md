# Cited excerpts — `unidad-5-entidades/tarea-integracion-report.md`

Source: `.superpowers/sdd/unidad-5-entidades/tarea-integracion-report.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## I-1 (integración)

Cited by: `tests/apoyo/migracion_texto.py:290`, `migraciones/0008_entidades.sql:595`, `tests/db/test_entidades_esquema.py:1142`, `tests/dominio/test_nif.py:134`, `tests/dominio/test_nif.py:160`, `tests/dominio/test_nif.py:283`, `tests/dominio/test_nif.py:338`, `tests/dominio/test_nif.py:495`.

Source lines 64–90:

~~~~~text
## I-1 — `forma_juridica`

**La discrepancia era real y estaba viva**, no era un riesgo futuro:
`forma_juridica("K1234567A")` daba `"K"` en Python y NULL en la base;
`forma_juridica("12345678Z")` daba `"1"` —un dígito presentado como forma
jurídica— y NULL en la base.

**Manda la definición del esquema.** El argumento es el del brief y lo he
comprobado: la población que O1.3 obliga a contar es `nif IS NOT NULL AND
forma_juridica IS NULL`; con la versión de Python esa población era **vacía por
construcción**, así que cualquier cuota calculada por ese lado publicaba un cero
donde hay gente. `forma_juridica` devuelve ahora `str | None`.

`es_ute` **no se mueve**: la columna generada es `left(nif, 1) = 'U'`, `U` está
entre las diecisiete, y `None == "U"` es `False`, así que las dos caras siguen
coincidiendo sobre todo NIF no nulo. Lo que Python no puede representar es el
tercer caso (`nif IS NULL → NULL`), porque `_normalizado_no_vacio` rechaza el
vacío antes; está dicho en el docstring.

**El aviso del docstring nombraba el peligro equivocado, y está corregido.**
Decía que *«una `CHECK (forma_juridica ~ '^[A-Z]$')` sería incompatible con este
contrato»*. **Nadie escribió esa CHECK.** Lo que `0008` escribió es una columna
generada con un `CASE ... END` que devuelve NULL, y contra eso el contrato
incondicional no chocaba de forma ruidosa sino en silencio. Quien integrase
habría buscado la CHECK, no la habría encontrado, y habría dado la costura por
resuelta — así que el aviso era **peor que no tener aviso**. Esa
generalización queda escrita en `_lecciones.md`.
~~~~~

## I-2 / I-7 (integración)

Cited by: `migraciones/0008_entidades.sql:760`, `tests/db/test_entidades_esquema.py:829`, `tests/db/test_entidades_esquema.py:885`, `tests/dominio/test_nif.py:360`, `tests/fixtures/README.md:362`.

Source lines 92–117:

~~~~~text
## I-2 / I-7 — `\Z`, y en el mismo commit

Las **seis** expresiones públicas (`DNI`, `NIE`, `CIF` y también `K`, `L`, `M`:
un ancla distinta entre patrones hermanos es la costura de la que nace la
siguiente divergencia) y los tres literales de la CHECK, en el commit `8c0082a`.

Los dos rojos que el brief anunciaba llegaron exactamente donde decía. El
primero, al cambiar sólo `nif.py`:

```
FAILED tests/test_nif.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo::test_la_check_lleva_exactamente_los_tres_patrones_del_modulo
E   AssertionError: entidad_nif_es_una_forma_publicada lleva ['^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]$', ...],
    pero boe_agent.nif define CIF='^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]\\Z', ...
```

**Para PostgreSQL el cambio no altera nada de lo que la CHECK acepta**: sin
*newline-sensitive matching*, el `$` de una ARE ya emparejaba sólo al final de
la cadena. Quien se mueve es Python; el `.sql` lo sigue hasta el carácter para
que el test de texto pueda seguir comparándolos. Está escrito en la migración.

**El test que «se retira solo» se retiró de verdad, y su valor volvió al
corpus.** Ésa es la mitad que importaba: retirarlo sin devolver `'Q2866001G\n'`
a `_NO_SON_NIF_PUBLICADO` habría dejado el caso sin vigilar en silencio, que es
el defecto de la casa con cara de limpieza. **Comprobado con mutación, no
afirmado** — ver M6: si la CHECK vuelve a aceptar el salto de línea, el rojo
llega ahora por el camino normal (`test_lo_que_el_oraculo_no_reconoce_la_base_lo_rechaza[Q2866001G\n]`).
~~~~~

## I-3 (integración)

Cited by: `tests/dominio/test_nif.py:261`, `tests/dominio/test_nif.py:316`, `tests/fixtures/README.md:380`, `tests/fixtures/guarda_persona_fisica.py:64`, `tests/fixtures/guarda_persona_fisica.py:354`, `tests/fixtures/test_poblaciones.py:201`.

Source lines 119–140:

~~~~~text
## I-3 — la mitad K/L/M

Tres casos negativos: `K12345678`, `L00000000`, `M99999999` — control
**numérico**, que el RGAT exige alfabético; malformados, y no un CIF español
válido tampoco. `extraer_nif` los produce de verdad, y eso se comprueba en el
propio test en vez de suponerse (una rama que ninguna población alcanza pasa
todas las pruebas sin existir).

**La discrepancia entre ramas se cierra por la propiedad, no por la etiqueta.**
No elijo una de las dos respuestas: lo que se fija es que **ninguna de las dos
los deja pasar por organización** — `forma_juridica` da `None` para los tres, así
que caen en la población de O1.3, y la guarda de fixturas los marca por prefijo.
Y la diferencia queda escrita **como decisión**: la guarda decide qué se comitea
a git, donde la regla es «en la duda, persona»; el predicado de `src/` responde
sobre la forma. `TestLaGuardaDeFixturasEsMasAnchaAProposito` la fija en las dos
direcciones.

De paso, una afirmación que se descubre falsa: el comentario del corte 2 prometía
que «el día que `boe_agent.nif` se ensanche a K/L/M, la primera condición
absorberá a la segunda». **Ese día llegó y la absorción no fue completa.**
Corregido en la cabecera del módulo y junto al código, y atado por
`test_la_segunda_condicion_del_corte_2_no_es_redundante`.
~~~~~

## I-4 (integración)

Cited by: `migraciones/0008_entidades.sql:503`, `tests/db/test_entidades_esquema.py:1128`, `tests/fixtures/README.md:380`, `tests/fixtures/README.md:381`, `tests/fixtures/guarda_persona_fisica.py:64`.

Source lines 142–162:

~~~~~text
## I-4 — afirmaciones obsoletas

**Tres** ficheros, no dos: a los dos que venían de `u5/esquema`
(`migraciones/0008_entidades.sql`, `tests/test_entidades_esquema.py`) se suma
`tests/fixtures/guarda_persona_fisica.py`, que venía de `u5/fixturas` y decía lo
mismo con otras palabras («sólo empareja DNI y NIE»). Los tres corregidos. El de
la migración es el que más importa: una afirmación falsa dentro de un fichero
que se congela por checksum es la que más dura.

Y el argumento de la migración se sostiene **mejor** sin esa frase, cosa que he
escrito allí: la población de O1.3 es computable desde el esquema *sin depender
de ningún predicado de Python*, que es exactamente para lo que se puso.

**Barrido de vocabulario, no sólo de cifras** (la lección de la tarea 4): busqué
por frase y no por número — `sólo mira DNI`, `sólo empareja DNI`, `dos formas de
persona`, `NIF prefix`, `forma_juridica = 'U'`, `curated`, `sole key`,
`synthetic`. De ahí salieron dos enmiendas que ninguna lista previa nombraba:
`storage/03-entidades.md` (el esbozo de DDL, tabla hermana de la que ya se
corrigió una vez) y `storage/01-model.md:13`, que seguía dibujando
`nif_beneficiario text -> entidad` como FK — la pata que le faltaba a la
enmienda O2.
~~~~~

## I-6 (integración)

Cited by: `migraciones/0008_entidades.sql:595`, `migraciones/0008_entidades.sql:598`, `docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md:56`, `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md:33`, `tests/db/test_entidades.py:362`.

Source lines 180–191:

~~~~~text
## I-6 — los siete pendientes de la tarea 2 y `m-5` de la tarea 1

| | qué he hecho |
|---|---|
| 1. enmiendas de spec (O2 + las dos nuevas) | **Cerrado.** `01-derivadas.md` (las dos filas y un apartado con el razonamiento), `storage/03-entidades.md` (DDL y nota), `PLAN.md` O1.3, y `storage/01-model.md`, que era la pata que faltaba de O2 y que nadie había listado. |
| 2. `_columnas_con_nulabilidad` | **Ya estaba cerrado** por la ronda 2 de la tarea 2 (pasa por `sin_comentarios`, con tests en las dos direcciones). Comprobado en el código, no creído. |
| 3. índice de `fecha_concesion` y `sin_observacion_vigente` → `0009` | **Se queda.** No es de esta tarea y sigue siendo una colisión potencial: **no existe ningún `0009` en ninguna de las 24 ramas locales**, comprobado con `git ls-tree` rama por rama. |
| 4. `veces` cuenta filas vigentes, el esquema no puede imponerlo | **Se queda.** Es cierto y está dicho en la migración; imponerlo necesita la proyección, que es la tarea siguiente. |
| 5. «nunca se borra» es disciplina | **Ya corregido** por la ronda 2: desde M6 el esquema rechaza borrar la grafía preferida y vaciar las grafías de una entidad. Lo que sigue siendo disciplina es borrar una grafía **no** preferida. |
| 6. si un `idPersona` sin NIF aparece también con NIF | **Se queda.** Necesita un barrido nuevo contra la API en vivo, y el esquema ya no depende de que no pase. |
| 7. `AGENTS.md`/`PROGRESS.md` sin mencionar `0008` | **Se queda, y queda nombrado** en `PROGRESS.md` §14. `AGENTS.md` describe estado construido y el camino de código de esta unidad todavía no existe; escribirlo ahora sería describir una tabla que ningún código rellena. |
| `m-5` de la tarea 1 (el contraste patrón↔migración sin disparador) | **Cerrado, y comprobado ejecutándolo**: `TestElPatronDeLaMigracionNoSeMueveSinElCodigo` existe, `0008` está en el checkout y el `skipif` **no** salta — `4 passed in 0.01s`. El disparador que m-5 aplazaba ya está, y esta tarea le ha añadido dos tests más (las diecisiete letras). |
~~~~~
