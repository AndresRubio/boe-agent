# Cited excerpts — `unidad-5-entidades/revision-tarea-1.md`

Source: `.superpowers/sdd/unidad-5-entidades/revision-tarea-1.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## M-1 (ronda de arreglo 1)

Cited by: `tests/dominio/test_nif.py:35`, `tests/dominio/test_nif.py:66`.

Source lines 48–111:

~~~~~text
### M-1. El test que dice vigilar «no se valida el dígito de control» usa un DNI cuyo dígito de control es CORRECTO

`tests/test_nif.py:44-50`,
`test_nif_mal_digito_de_control_no_se_valida_y_se_acepta`:

```python
assert extraer_nif("12345678Z NOMBRE CUALQUIERA SL") == "12345678Z"
```

**Qué está mal.** La letra de control de `12345678` es exactamente `Z`
(`"TRWAGMYFPDXBNJZSQVHLCKE"[12345678 % 23]` = `"…"[14]` = `Z`). El valor que el
test usa para demostrar que «un NIF mal calculado se acepta» es un DNI
perfectamente **bien** calculado. El test no puede distinguir un `extraer_nif`
que no valida de uno que sí valida. Lo mismo vale para el `X1234567L` de
`TestExtraccionDeNifParametrizada` (`tests/test_nif.py:78,80`): también es un NIE
con la letra correcta.

Comprobado:

```
12345678Z DNI valido? True
X1234567L NIE valido? True
Y1234567L NIE valido? False
Z1234567L NIE valido? False
```

(`Y1234567L` y `Z1234567L` sí son inválidos, pero sólo aparecen en
`TestTieneFormaDePersonaFisica`, que no pasa por `extraer_nif`.)

La restricción 3 del brief es explícita y razonada: *«No valides el dígito de
control. Es una decisión tomada y razonada… un NIF mal calculado sigue siendo la
clave que publicó la fuente, y rechazarlo perdería el gasto. Consérvala, con su
razón.»* La decisión está conservada **en el docstring** (`nif.py:44-49`) y no
está conservada en ningún test.

**El fallo concreto que permite.** Alguien «limpia los datos» añadiendo
validación de letra de control a `extraer_nif`. Toda concesión cuyo
`beneficiario` empiece por un DNI o NIE con la letra mal calculada — y BDNS
publica claves sin corregir, que es la razón de ser de la decisión — pasa de
`nif_beneficiario = "<clave>"` a `nif_beneficiario = None`, es decir, cae en el
cubo de «no identificado» (`concesiones.py:58`). En la unidad 5 eso es
directamente la **cuota de no atribuidos**, que la Global Constraint 6 declara
entregable con su denominador. La cifra publicada saldría inflada y la suite
entera seguiría en verde.

**Evidencia (mutación R-1, mía).** Añadida validación de letra de control para
DNI y NIE dentro de `extraer_nif` (`nif.py:76-78`), suite completa:

```
mutacion R-1 aplicada
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
927 passed, 8 deselected, 1 xfailed, 110 warnings in 86.19s (0:01:26)
```

927 de 927 en verde con la restricción 3 del brief incumplida. Restaurado,
`git status --short` vacío.

**Nota de alcance.** El defecto es heredado: el mismo valor y la misma
afirmación existen desde antes en
`tests/test_parseo_concesiones.py:425-436`. Esta tarea lo copió literalmente al
fichero que pasa a ser la tabla de verdad de la definición consolidada, así que
la copia nueva vuelve a certificar lo que no vigila. El arreglo es un valor con
la letra de control **incorrecta** (p. ej. `12345678A`, cuya letra correcta es
`Z`), en los dos ficheros.
~~~~~

## M-2 (ronda de arreglo 1)

Cited by: `tests/dominio/test_nif.py:36`, `tests/dominio/test_nif.py:230`.

Source lines 113–191:

~~~~~text
### M-2. `tiene_forma_de_persona_fisica` dice «las dos formas de persona física» y deja fuera tres prefijos de persona física que `extraer_nif` sí acepta

`nif.py:101-113`:

```python
return bool(DNI.match(nif) or NIE.match(nif))
```

con el docstring *«`True` si `nif` tiene forma de DNI o de NIE — **las dos formas
de persona física**, frente al CIF de una organización.»*

**Qué está mal.** «Las dos formas de persona física» es falso. El NIF español
reserva a personas físicas, además del DNI y el NIE, los prefijos **`K`**
(españoles menores de 14 años), **`L`** (españoles residentes en el extranjero
sin DNI) y **`M`** (extranjeros sin NIE). Y la clase de caracteres del `CIF`
consolidado, `[A-HJ-NP-SUVW]`, contiene el rango `J-N`, es decir **incluye `K`,
`L` y `M`**. Resultado: `extraer_nif` extrae esos NIF de buena fe como si fueran
un CIF, y el predicado que existe para responder «¿es esto una persona física?»
responde **`False`**.

Comprobado:

```
K1234567A extraer= K1234567A | CIF.match= True | persona_fisica= False
L1234567A extraer= L1234567A | CIF.match= True | persona_fisica= False
M1234567A extraer= M1234567A | CIF.match= True | persona_fisica= False
X1234567L extraer= X1234567L | CIF.match= False | persona_fisica= True
12345678Z extraer= 12345678Z | CIF.match= False | persona_fisica= True
```

Es la forma exacta del defecto de la casa: el predicado queda satisfecho
(«no es persona física») mientras la propiedad que protege (ninguna persona
física se confunde con una organización) se incumple.

**El fallo concreto que permite.** Con la corrección de la Global Constraint 1
del 2026-09-13 (decisión O1 del propietario), una forma de DNI/NIE deja de ser un
aborto y pasa a ser **una cifra contada y publicada**. La razón que da la propia
corrección es que *«BDNS publica personas físicas extranjeras con nombre y
apellidos sin la máscara»* — y el prefijo que la ley reserva justamente a
«extranjeros sin NIE» es **`M`**. Es decir: la población que motivó O1 es la que
más probabilidades tiene de traer el prefijo que este predicado no mira.
Entrada `"M1234567A JOHN SMITH"` → `extraer_nif` devuelve `M1234567A`, el
predicado dice `False`, la fila entra en `entidad` como organización, y la cifra
publicada de personas físicas sale por debajo de la real sin que nada avise.

Lo mismo contamina la propia medición que la constraint cita: *«0 DNI y 0 NIE
sobre 29.215 NIF»* se midió con esta misma definición de dos formas, así que
hereda el mismo punto ciego.

**Exposición medida, con su denominador y su población.** Sobre las 291
organizaciones del fixture `tests/fixtures/concesiones_2026-09-03.json` (600
registros, 309 sintéticos enmascarados):

```
prefijos: {'A': 17, 'B': 79, 'E': 10, 'F': 6, 'G': 80, 'H': 1, 'J': 10, 'P': 44, 'Q': 7, 'R': 8, 'V': 29}
K/L/M: ninguno
U (UTE): 0
DNI/NIE: 0
```

Y en la tabla medida de `docs/superpowers/specs/storage/03-entidades.md:26-41`,
sobre 726 beneficiarios organización, tampoco hay fila `K`, `L` ni `M`.
**No he encontrado ninguno**, que no es lo mismo que *no existe ninguno*: la
medición de 29.215 NIF citada arriba no buscaba `K`/`L`/`M`.

**Por qué Mayor y no Crítico.** `tiene_forma_de_persona_fisica` no tiene hoy
ningún llamante (comprobado con `grep -rn` sobre `src` y `tests`: fuera de
`nif.py` sólo aparece en `tests/test_nif.py`), así que nada se persiste ni se
publica todavía a partir de él. Para la tarea que implemente D7 debería tratarse
como bloqueante.

**Por qué se cuenta como hallazgo y no como «el brief lo pedía así».** El brief
sí dice *«un predicado que responda si un NIF tiene forma de persona física (DNI
o NIE)»*, y la constraint también. Pero la restricción 1 del brief obliga a
decirlo: *«Si al mover el código encuentras algo que crees que está mal, no lo
arregles en silencio: dilo en el informe y déjalo igual.»* El informe no lo
menciona, y el docstring afirma como hecho del mundo («las dos formas de persona
física») algo que no lo es, con lo que la tarea D7 leerá una afirmación falsa
como si estuviera verificada.
~~~~~

## m-3 (ronda de arreglo 1)

Cited by: `tests/dominio/test_nif.py:38`, `tests/dominio/test_nif.py:179`, `tests/dominio/test_nif.py:214`, `tests/dominio/test_nif.py:298`.

Source lines 197–233:

~~~~~text
### m-3. Las tres funciones nuevas no normalizan, `extraer_nif` sí, y ningún test fija el contrato en ninguna de las dos direcciones

`extraer_nif` hace `.upper()` (`nif.py:76`). `forma_juridica` (`nif.py:90`),
`es_ute` (`nif.py:98`) y `tiene_forma_de_persona_fisica` (`nif.py:113`) no hacen
nada. Medido:

```
'u40262008' forma_juridica= 'u' | es_ute= False | persona_fisica= False
'x1234567l' forma_juridica= 'x' | es_ute= False | persona_fisica= False
'12345678z' forma_juridica= '1' | es_ute= False | persona_fisica= False
' U40262008' forma_juridica= ' ' | es_ute= False | persona_fisica= False
```

Una UTE en minúsculas no es una UTE; un NIE en minúsculas no es una persona
física; un NIF con un espacio delante tiene forma jurídica `" "`. Las tres
respuestas son la respuesta tranquilizadora, que es la peor que puede dar un
predicado que vigila algo.

**Los tests no fijan nada de esto.** Mutación R-4 (mía): hacer que
`forma_juridica` y `tiene_forma_de_persona_fisica` **normalicen**
(`nif.strip().upper()`), es decir cambiar su contrato:

```
R-4 aplicada: forma_juridica y tiene_forma_de_persona_fisica ahora NORMALIZAN
235 passed in 0.70s
```

Verde entero. Ningún test distingue la versión que normaliza de la que no, así
que ninguna de las dos está protegida.

**Por qué Menor y no Mayor.** Hoy no hay ningún camino que llegue en minúsculas:
el único productor de NIF del proyecto es `extraer_nif`, que devuelve mayúsculas,
y `concesion.nif_beneficiario` sale de ahí. El riesgo es el llamante futuro que
pase el prefijo crudo de `beneficiario` en vez de la salida de `extraer_nif` —
que es precisamente lo que hará la proyección de entidades si lee `beneficiario`
en lugar de `nif_beneficiario`. Basta con una precondición escrita en el docstring
**y un test que la fije** (o normalizar, y fijarlo igual).
~~~~~

## m-4 (ronda de arreglo 1)

Cited by: `tests/dominio/test_nif.py:39`, `tests/dominio/test_nif.py:188`, `tests/dominio/test_nif.py:220`, `tests/dominio/test_nif.py:305`.

Source lines 235–251:

~~~~~text
### m-4. `forma_juridica("")` y `es_ute("")` lanzan `IndexError`: la decisión que se tomó para `extraer_nif` no se llevó a las tres funciones escritas en el mismo commit

```
'' forma_juridica= IndexError: string index out of range | es_ute= IndexError | persona_fisica= False
```

La tarea dedicó su única decisión de comportamiento a **quitar** un `IndexError`
de `extraer_nif` sobre la cadena vacía, con el argumento — bueno — de que es *«un
detalle de `.split()`, no una decisión de dominio»*. `nif[0]` sobre cadena vacía
es el mismo detalle, de `[0]` en vez de `.split()`, y en las dos funciones
nuevas nadie lo miró: no hay guarda, no hay precondición en el docstring más allá
de «de un NIF ya extraído», y no hay test. Además las tres funciones discrepan
entre sí sobre la cadena vacía (dos lanzan, una devuelve `False`).

No he encontrado ningún camino que las llame con `""` hoy (no tienen llamantes,
ver M-2). Es deuda de contrato en una API pública recién creada, no un fallo en
producción.
~~~~~

## m-6 (ronda de arreglo 1)

Cited by: `tests/dominio/test_nif.py:160`.

Source lines 270–277:

~~~~~text
### m-6. `forma_juridica` devuelve un dígito para un DNI, y el test lo certifica como correcto

`tests/test_nif.py:107` fija `forma_juridica("12345678Z") == "1"`. Es coherente
con el docstring («objetiva, sin interpretación») y es una decisión defendible,
pero conviene que quien escriba la migración de `entidad` la vea antes de
escribir la columna: una `CHECK (forma_juridica ~ '^[A-Z]$')` — la forma natural
de escribirla — entraría en conflicto directo con esta función y con este test.
Hoy no hay columna, así que no hay fallo; es un aviso de costura.
~~~~~
