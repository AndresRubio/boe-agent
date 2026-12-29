# Fixtures

Capturas reales de la API de BDNS, congeladas para que la tanda de tests
corra sin red. Las ocho taxonomías (`finalidades.json`, `instrumentos.json`,
`actividades.json`, `regiones.json`, `beneficiarios.json`, `objetivos.json`,
`reglamentos.json`, `sectores.json`) son verbatim: son listas de etiquetas
y no contienen datos de nadie.

Los ficheros de concesiones son cuatro y **no son intercambiables**:

| fichero | qué población es | para qué criterio existe |
|---|---|---|
| `concesiones_2026-09-03.json` | un día entero de BDNS, 600 registros, 309 fabricados | unidades 2, 3 y 4 (paginación, filtro, parseo) |
| `concesiones_nif_Q2866001G.json` | una entidad bajo 133 grafías | «un NIF resuelve a una sola entidad» |
| `concesiones_nif_U02560001.json` | una UTE con 180 concesiones | la bandera de UTE |
| `organizaciones_2025-11-20.json` | las organizaciones de un día denso | la cuota de no atribuidos |

Y tres ficheros de código los acompañan, todos bajo `tests/fixtures/`:

| fichero | qué es |
|---|---|
| `guarda_persona_fisica.py` | los tres cortes de la guarda de persona física, **una sola definición** |
| `capturar_unidad_5.py` | captura y reconstruye las tres fixturas de la unidad 5 |
| `test_poblaciones.py` | que cada fixtura contiene la población que dice contener, y que la guarda no señala a nadie |

`test_poblaciones.py` está ahí, y no junto a los demás `test_*.py`, por la
frontera de ficheros de la tarea que lo escribió. Moverlo a `tests/` cuesta
una línea (la constante `FIXTURES`), y se comprobó corriendo la sonda:
durante una ronda fue falso, porque el módulo pasó a
depender de que pytest metiera `tests/fixtures/` en `sys.path`. Hoy el
`sys.path` lo pone el propio módulo a partir de `FIXTURES`, así que el
import sigue a la constante.

## `concesiones_2026-09-03.json` — parcialmente sintética, a propósito

**309 de sus 600 registros están fabricados. No los devuelvas a su valor
real.**

La restricción vinculante del propietario (`PROGRESS.md` §6) es que **de
BDNS no se persista ninguna persona física en ninguna capa, ni siquiera en
la cruda** (del BOE se quedan todas: es la regla contraria, también del
propietario, `05-scope-rules.md`), y que **ninguna de las dos fuentes
meta una persona física en git**. Esa segunda mitad es la que manda aquí y
**no tiene excepciones**: un fichero versionado en git es persistencia, este
repositorio puede hacerse público, y la decisión D7-7 (2026-09-16) extiende
la misma sustitución a las fixturas del BOE. Pero no se puede demostrar que
el filtro de personas físicas filtra si su entrada no contiene registros que
deba descartar. Las dos
cosas se resuelven a la vez sustituyendo cada registro enmascarado por uno
fabricado de la misma forma:

| Campo | En los 309 registros sintéticos |
|---|---|
| `beneficiario` | cuatro formas de máscara (`***7919** …`, `****1676* …`, `*****5838 …`, `**3757*** …`) con dígitos variados y un nombre obviamente falso (`PERSONA SINTETICA 001`). Todas empiezan por `*`, que es lo único de lo que depende la regla |
| `id`, `idPersona` | `900000000 + N` |
| `codConcesion` | `SB000900001`, `SINT0900002`, `SB-SINT-90003`… |
| `importe`, `ayudaEquivalente` | repartidos entre 49,84 y 11.599,84 € |
| todo lo demás | verbatim del registro real |

**Por qué los valores varían y no son un único literal.** Si los 309
compartieran un mismo prefijo y un mismo rango de importe, las
comprobaciones de extremo a extremo ("quedan 291 registros", "se
descartaron 309") no podrían distinguir qué predicado usó el filtro: un
filtro que descartase por `importe < 1000`, o por el prefijo literal,
daría los mismos totales que el que descarta por `beneficiario` que
empieza por `*`. Variando las formas, solo la regla real produce 291/309.
El predicado está además fijado por su cuenta en
`TestEsPersonaFisica`.

`id` e `idPersona` sí siguen en un rango reservado (`9000000xx`) a
propósito, y esa correlación se acepta: sirve para que cualquiera vea de
un vistazo qué registros son fabricados, y ningún código mira el `id`
para decidir si un registro es una persona física.

Lo que se conserva verbatim en ellos (convocatoria, órgano concedente,
instrumento, fechas) describe **quién da la ayuda y bajo qué convocatoria**,
no quién la recibe, y se publica lícitamente.

Se conservan el recuento y la posición dentro de la página de cada
registro, de modo que la aritmética de paginación y el reparto
600 = 291 organizaciones + 309 personas físicas son reales, los de la
descarga.

Los 291 registros de organización son verbatim de la API. Son datos que la
administración publica por obligación legal y son el objeto mismo del
proyecto.

### Deriva medida: el día creció de 527 a 600 en 24 horas

`PROGRESS.md` §5 registra 527 registros para 2026-09-03, medidos el
2026-09-11 (252 personas físicas / 275 organizaciones). Medido de nuevo el
**2026-09-12**: **600** (309 / 291). El día creció un **13,9 % en un día**,
ocho días después de la fecha de concesión.

**No son altas de un día nuevo.** Los 600 registros tienen `fechaAlta`
menor o igual que 2026-09-11 (distribución: 03-09 → 208, 04-09 → 63,
05-09 → 8, 06-09 → 7, 07-09 → 50, 08-09 → 64, 09-09 → 85, 10-09 → 16,
11-09 → 99). `fechaAlta` tiene resolución de día, así que los 73 registros
que faltaban entraron **más tarde del mismo 2026-09-11**, después de la
medición. Por eso la cifra de 527 no es reconstruible: no hay ningún campo
que distinga los 73 dentro de los 99 dados de alta ese día.

La fixture congela la descarga del 2026-09-12 y los tests afirman
600/291/309. Las cifras 527/275/252 de `PROGRESS.md` §5 y de
`ingestion/IMPLEMENTATION-ORDER.md` quedan como lo que son: una medición
válida de un instante anterior.

## Cómo volver a capturarla

`docs/superpowers/specs/ingestion/02-api-bdns.md` da el contrato de la
petición. La descarga fueron tres páginas de `pageSize=200`
(`fechaDesde=fechaHasta=03/09/2026`), 200/200/200. Quien la recapture debe
volver a sanear: sustituir **todos** los registros cuyo `beneficiario`
empiece por `*`, no solo los que se parezcan a un nombre, y comprobar
después que ninguna cadena enmascarada real sobrevive en el fichero.

**Y hay más sitios que actualizar de los que esta lista solía decir.** El
309 de esta fixtura está cableado en **al menos seis**:
`tests/apoyo/servidor_concesiones.py` (`PERSONAS_FISICAS`, y `ORGANIZACIONES =
291`), `tests/bdd/test_proyeccion.py` (`REGISTROS_DEL_DIA = 291`),
`tests/fixtures/test_poblaciones.py`
(`test_la_guarda_detecta_la_fixture_vieja`, que usa esos 309 como columna
de control de que la guarda detecta lo que dice detectar),
`tests/parseo/test_concesiones.py:325` (`assert len(personas) == 309`) y
`tests/db/test_entidades_esquema.py:1371`. Desenmascarar un
solo registro pone en rojo unos 40 tests repartidos por siete ficheros.
Quitar una de las copias no se nota, porque las demás siguen
sosteniendo la constante en silencio.

> Corregido 2026-09-13 (revisión de rama, m-3): este párrafo decía
> **«cuatro sitios»** y **«las otras tres»**. La cuenta ya se había
> revisado una vez en esta rama (de ahí el «hay un sitio más que
> actualizar del que esta lista solía decir» con que abría) y **aun así
> quedó corta**: faltaba `tests/parseo/test_concesiones.py:325`, que ya
> existía en `fba2a32`, y `tests/db/test_entidades_esquema.py:1371`, que
> **esta rama añadió**. Por eso ahora dice «al menos seis» y no un número
> cerrado: la cuenta exacta es justo lo que se ha equivocado dos veces.

---

# Las tres fixtures de la unidad 5 — poblaciones donde el test puede fallar

**Por qué existen.** Dos de los tres criterios de «hecho cuando» de la
unidad 5 **no tienen ni una sola instancia natural** en
`concesiones_2026-09-03.json`:

| criterio | población en `concesiones_2026-09-03.json` |
|---|---|
| cuota de no atribuidos | **0** registros sin NIF, sobre 291 organizaciones |
| bandera de UTE | **0** NIF con prefijo `U`, sobre 291 organizaciones |
| `Q2866001G` bajo muchas grafías | 4 registros, **1** grafía |

Un test que afirme «la cuota de no atribuidos es 0 %» sobre esa población
pasa para siempre y no vigila nada. Es el defecto de la casa (una guarda
satisfecha mientras la propiedad que protege se incumple) en su forma más
barata. Estos tres ficheros traen poblaciones **donde esos tests se pueden
poner rojos**, y cada uno se rompió a propósito para comprobarlo antes de
comitearse.

**La fixture del día no se tocó.** Sostiene las cifras de aceptación de las
unidades 2, 3 y 4 (600 / 291 / 309 y los hashes de contenido); añadirle un
solo registro las rompería todas. Por eso las poblaciones nuevas van en
ficheros nuevos.

**Todos se capturaron el 2026-09-13** con el cliente del proyecto
(`boe_agent.red.cliente.Cliente` + `boe_agent.fuentes.bdns`), secuencialmente y
con pausa entre páginas, nunca con `httpx` a pelo: la escalera de
validación es lo que distingue un bloqueo del WAF (HTML con status 200) de
un dato.

## Antes de nada: `nifCif` filtra, y está probado que filtra

Dos de los tres ficheros se capturan con `nifCif`, y en esta API *nada es
un filtro hasta que una prueba diferencial lo demuestre*: un parámetro que
no reconoce lo descarta en silencio y devuelve la tabla entera con status
200. Medido el 2026-09-13, antes de capturar nada:

| consulta | `totalElements` |
|---|---|
| sin filtro | 29.605.348 |
| `nifCif=Q2866001G` | 5.867 |
| `nifCif=U02560001` | 180 |
| `nifCif=ZZZZZZZZZ` (valor bogus) | **0** |
| `ZZZnifCif=Q2866001G` (nombre de parámetro bogus) | **29.605.348** |

Valor bogus → 0, valor válido → estrictamente menos que sin filtro, y un
nombre de parámetro mal escrito devuelve la tabla entera, que es justo el
modo de fallo que la prueba existe para detectar. Además, **durante la
captura se comprobó registro a registro** que el primer token de cada
`beneficiario` es el NIF pedido: es la versión en tiempo de ejecución de la
misma regla, el equivalente de lo que `bdns._verificar_dia` hace con la
fecha.

## `concesiones_nif_Q2866001G.json` — un NIF, 133 grafías, una entidad

```
https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda?page=0&pageSize=1000&nifCif=Q2866001G
```

Seis páginas de `pageSize=1000`, 5.867 de 5.867 declarados, 0 descartados
por el filtro de persona física. En la fuente: **133 grafías distintas, un
solo `idPersona`, un solo primer token**, `fechaConcesion` de 2022-01-01 a
2026-09-10.

**El criterio NO es el número 42.** La spec decía «42 distinct spellings» y
es correcta *para la ventana 2026-YTD* (hoy da 375 registros y exactamente
42), pero 2025 da 100 y el corpus entero da 133: **42 es propiedad de una
ventana móvil, no de la entidad.** Ningún test debe afirmar un número de
grafías de la fuente; el test afirma *una entidad*, y afirma el número de
grafías **de este fichero**, que es una propiedad del fichero.

**Adelgazamiento, que es la única decisión de forma que hubo aquí.** El
fichero trae **1.925 de los 5.867 registros**, todos verbatim:

- las **132 grafías no dominantes, enteras**: 1.530 registros;
- de la grafía dominante (4.337 registros, el 73,9 % del corpus),
  **uno de cada 11** → 395.

El fichero es por tanto una **subsecuencia de la respuesta, en su orden**
(la API devuelve `fechaConcesion` descendente). Tres cosas que el paso de
11 conserva a propósito, y por las que no vale cualquier otro número:

1. **Las 133 grafías siguen estando.** Es la propiedad entera del fichero.
2. **La dominante sigue ganando por goleada** (395 frente a 191 de la
   segunda, ×2,07), así que `nombre_preferido` por frecuencia tiene un
   ganador estricto. Un techo plano («máximo 100 por grafía») habría
   empatado la primera con la segunda y dejado la elección a merced del
   orden de iteración, un fallo que no se ve hasta comparar dos
   ejecuciones.
3. **El span de fechas de la dominante se conserva** (2022-02-04 →
   2026-09-10). Quedarse con los 395 primeros la habría reducido a los
   últimos meses.

`total_elements` (5.867) y `registros_en_la_fuente` quedan en la cabecera
junto a `registros_verbatim` (1.925) para que la diferencia esté declarada
y no parezca una descarga incompleta.

## `concesiones_nif_U02560001.json` — una UTE de verdad

```
https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda?page=0&pageSize=1000&nifCif=U02560001
```

Una página, **180 registros verbatim**, un solo NIF, un solo `idPersona`,
2 grafías. `forma_juridica` = `U`, así que `es_ute` sale `true` para los
180.

**Por qué una consulta por NIF y no un día.** Las UTE son **5 de 29.413
organizaciones (0,017 %)** en la muestra de doce días de `_medido.md`, 32
veces más raras que el «4 de 726» de `03-entidades.md`; y el 2,4 % de
`05-scope-rules.md` es una cifra de adjudicatarios de BOE que no es
trasladable a BDNS. Ningún día alcanza para ejercitar la bandera.

**Y por qué no una UTE declarada a mano:** fabricar el registro fabricaría
el prefijo `U`, que es lo único que la bandera lee. El
test pasaría comprobando su propio dato de entrada.

## `organizaciones_2025-11-20.json` — la cuota de no atribuidos

```
https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda?page=0&pageSize=10000&fechaDesde=20%2F11%2F2025&fechaHasta=20%2F11%2F2025
```

Tres páginas de `pageSize=10000` vía `bdns.recorrer_dia`, que es quien
formatea la fecha en un solo sitio. **23.246 recibidos = 2.739
organizaciones + 20.507 personas físicas descartadas.**

| | |
|---|---|
| organizaciones (lo que trae el fichero) | **2.739**, verbatim |
| sin NIF español | **144** |
| **cuota de no atribuidos** | **5,257 %** |
| entidades distintas entre los sin NIF (`idPersona`) | **31** |
| primeros tokens distintos entre los sin NIF | **31**, 1:1 con los `idPersona` |
| NIF con prefijo `U` | **4** |

**Este fichero no es una página de la API.** Son los supervivientes del
filtro de persona física, que es exactamente lo que `l0_paginas` almacena
(`AGENTS.md`: *«BDNS's L0 is a redaction layer, not raw bytes; BOE's is the
raw bytes»*; la mitad citada es la de BDNS, y es la que aplica a este
fichero). Los 20.507
descartados **no están aquí, ni verbatim ni fabricados**: lo que la fuente
enmascaró no se guarda, y fabricar 20.507 registros para conservar la
aritmética de página habría dado un fichero de 20 MB para sostener una
cifra que la cabecera ya declara. Por eso el nombre empieza por
`organizaciones_` y no por `concesiones_`: quien lo lea no debe confundir
2.739 con «el día entero». La resta la comprobaban
`test_poblaciones.py::TestCuotaDeNoAtribuidos::test_la_declaracion_del_dia_es_internamente_coherente`
y `test_poblaciones.py::test_las_paginas_declaradas_suman_lo_recibido`; desde el 2026-10-13 el
fichero entero está fijado por su huella (`TestLaCapturaEstaCongelada`, `HUELLAS`), que no deja
cambiar ni una cifra de la cabecera, y la resta se vuelve a mirar a mano al recapturar (paso 3
de abajo).

> Corregido 2026-09-13 (revisión de rama, m-2): esta frase citaba
> `test_la_aritmetica_del_dia_cuadra`, que **no existe**: el
> identificador devuelve «no tests collected», así que quien fuera a
> comprobar la resta concluía que nadie la comprueba. Los dos de arriba
> resuelven y pasan.

**Por qué el día entero y no sólo los 144.** Porque la cuota es el
criterio, y **su denominador es tan real como su numerador**. Quedarse con
los 144 daría el 100 %; recortar los 2.595 atribuidos daría una cuota
inventada con formato JSON.

**Por qué este día.** Es el más denso de los doce medidos (5,26 % frente al
0,673 % de la muestra agrupada, y 0,00 % el día de la fixture vieja). Los
144 sin NIF **no son «falta el primer token»**: todos traen un
identificador, sólo que extranjero: numéricos largos de cooperación al
desarrollo, números fiscales alemanes con barras de asociaciones de
emigrantes españoles, y el registro consular de centros españoles en el
exterior. El cubo de no atribuidos de BDNS es, casi enteramente, gasto
español fuera de España.

**Aviso sobre una fecha.** El brief y el `PLAN.md` de la unidad citan este
día como «2026-11-20». Es un error de tecleo: `contar_dia(2026-11-20)`
devuelve **0** (es una fecha futura, y `recorrer_dia` lanzaría
`VentanaVacia`), y **2025-11-20** devuelve los 23.246 que la tabla de
`_medido.md` recoge. El día bueno es 2025-11-20. *(2026-10-16, E13: el
`PLAN.md` ya no lo dice. Se corrigió después: su §O2 trae 2025-11-20, y la
errata queda registrada en «El coordinador se equivocó», punto 1
([copia](../../docs/superpowers/notas-citadas/unidad-5-entidades/PLAN.md)).
El brief no se corrigió.)*

## La comprobación de persona física, y qué encontró

**Un fichero en git es persistencia**, y la restricción vinculante del
propietario es que en git no entre ninguna persona física, venga de la
fuente que venga. (La otra mitad, *en ninguna capa, ni en la cruda*, es
sólo de BDNS: el BOE conserva a todos sus adjudicatarios en
`l0_documentos`, `05-scope-rules.md`. La mitad que gobierna este directorio
es la de git, y esa **no se ha estrechado**: D7-7 la extiende al BOE.)
La decisión del propietario de **conservar los registros sin NIF con su
nombre (`PLAN.md` §O1) es una decisión sobre la base de datos, no sobre
git**: la medición encontró **29 de 29.413 organizaciones que son personas
físicas extranjeras que BDNS publica con nombre y apellidos y sin la
máscara `*`**, invisibles para `bdns.es_persona_fisica`.

La guarda vive en **`tests/fixtures/guarda_persona_fisica.py`**, en un
módulo propio y no dentro del script ni dentro del test, **porque la usan
los dos**: `capturar_unidad_5.py` la aplica antes de escribir y
`test_poblaciones.py` sobre lo que quedó escrito. Dos copias se
comportarían igual hasta el día exacto en que divergieran, que es el día en
que se comitea a una persona; `TestUnaSolaGuarda` lo fija con un test de
identidad de objeto (`is`), como `tests/dominio/test_mascara.py` hace con el suyo.

Tres cortes, cualquiera de los cuales **aborta la escritura entera**:

1. **máscara en cualquier posición** (`contiene_mascara`), no sólo al
   principio. La primera versión usaba `es_mascara_inicial` y dejaba pasar
   `"<CIF válido> ***1234* <nombre>"`. Eso es exactamente la forma del
   Crítico C-1 ya registrado en el proyecto: la `CHECK` de
   `migraciones/0007_l1_concesiones.sql` se ensanchó a `NOT LIKE '%*%'`
   mientras el predicado que la alimentaba seguía mirando el prefijo. Esta
   guarda tiene que rechazar **lo mismo que rechaza el esquema**, o la
   fixture rompería a quien la usara: esa fila es inescribible en L1 y
   **también** en cuarentena.
2. **NIF con forma de persona física**: DNI (`^[0-9]{8}[A-Z]\Z`), NIE
   (`^[XYZ][0-9]{7}[A-Z]\Z`) **y los prefijos `K`, `L` y `M`**. Los tres
   últimos los asigna la AEAT a personas físicas y la expresión de CIF del
   proyecto (`^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]\Z`) los acepta como si fueran
   organizaciones.

   > Corregido 2026-09-13 (revisión de rama, m-5): estos literales
   > terminaban en **`$`** (`^[0-9]{8}[A-Z]$`, `^[XYZ][0-9]{7}[A-Z]$`).
   > **Las seis expresiones públicas de `boe_agent.dominio.nif` terminan en `\Z`
   > desde la integración** (I-2/I-7), y el motivo por el que se cambiaron
   > es justo que el `$` de Python **no** es el `$` de POSIX: acepta un
   > salto de línea final, así que `boe_agent.dominio.nif` daba por bueno
   > `'Q2866001G\n'` y la `CHECK` del esquema lo rechazaba. Un lector que
   > copiase los literales viejos de aquí reintroducía el defecto que esta
   > rama cerró.

   Fuente: AEAT, *Guía práctica de cumplimentación del
   modelo censal 036*, anexo «Composición del NIF · Personas físicas»:
   *«L, para los españoles residentes en el extranjero; K, para los
   españoles que, residiendo en España, sean menores de 14 años»*, y la
   `M` para extranjeros sin NIE.

   **Corregido 2026-09-13 (revisión de rama, M-6).** Este párrafo decía
   hasta hoy que *«`boe_agent.dominio.nif.tiene_forma_de_persona_fisica` tiene este
   mismo hueco y su arreglo es una tarea de `src/`; aquí se cubre sin
   tocarlo»*. **Ya no es cierto, y era el fichero al que remitían las dos
   copias que la integración sí corrigió**
   (`guarda_persona_fisica.py:55-61`, I-3/I-4, y
   `migraciones/0008_entidades.sql`, I-4). Ese predicado **reconoce K/L/M
   desde la ronda de arreglo 1 de la tarea 1**:
   `nif.py` es `DNI.match(nif) or NIE.match(nif) or K.match(nif) or
   L.match(nif) or M.match(nif)`, fijado por
   `tests/dominio/test_nif.py::TestTieneFormaDePersonaFisica::test_dni_nie_k_l_m_son_forma_de_persona_fisica_cif_no`.

   **La absorción no fue completa, y lo que queda es deliberado.** El hueco
   residual es más estrecho que el que este README describía: un K/L/M con
   carácter de verificación **numérico** (`K12345678`, `L00000000`,
   `M99999999`), que el RGAT no reconoce como K/L/M (por eso el predicado
   de `src/` dice `False`) y que esta guarda marca igual, **por prefijo, a
   propósito**. La diferencia va en la dirección segura y se fijó
   deliberadamente en
   `tests/fixtures/test_poblaciones.py::TestLaGuardaDeFixturasEsMasAnchaAProposito`:
   la guarda es más ancha porque decide qué se **comitea a git**, donde la
   regla sigue siendo «en la duda, persona» (`_constraints.md` 1), mientras
   que el predicado de `src/` responde sobre la forma. *(2026-10-16, E13:
   la frase no está en `_constraints.md` 1, que sólo da la premisa (un
   fichero en git es persistencia aparte, y O1 es sobre la base de datos).
   «En la duda, persona» es la regla de esta guarda: la escribió el informe
   de la tarea 3, y el de la integración la fijó como decisión en su I-3
   ([copia](../../docs/superpowers/notas-citadas/unidad-5-entidades/tarea-integracion-report.md)).)*
3. **sin NIF español: por defecto, FABRICAR.** Es el único corte que ve la
   población del hallazgo de `_medido.md`, y **ninguna heurística sobre el
   nombre decide aquí**.

   Se intentó dos veces y se perdió las dos. La primera versión emparejaba
   subcadenas sobre un centenar de raíces y dejaba pasar **doce de trece**
   nombres con forma de persona, porque `CASA`, `GALLEGO`, `ESPAÑOL`,
   `CÁMARA`, `GRUPO` y `UNIÓN` son apellidos corrientes. La segunda exigía
   token completo o prefijo de token, y seguía dejando pasar tres formas:
   un nombre de pila compuesto que se sale del techo de tokens; dos
   apellidos distintos donde uno **empieza** por una raíz (`SCHULE`,
   `CENTRO`, `GOVERN`, `BUREAU`); y unas iniciales `E. V.` que el propio
   código unía en una sigla de la lista. **Cada raíz que se añade para
   cerrar un caso abre un apellido, y cada raíz que se quita para no
   sobre-disparar abre un nombre de persona.** El que escribe la lista va
   siempre por detrás.

   La salida es la que este proyecto ya usa cuando una población es pequeña
   y estable: **curar en vez de heurizar**, como argumenta `03-entidades.md`
   con esas palabras para `Q`/`V`. Y aquí encaja de verdad, que es lo que
   no pasaba con `V`: la población sin NIF de este día son **31 entidades**,
   se leyeron **una a una**, y `ENTIDADES_SIN_NIF_REVISADAS` es esa
   adjudicación escrita: `idPersona` → (primer token, **huella**, forma
   jurídica observada), tres campos, como dice el apartado de
   mantenimiento sesenta líneas más abajo y como declara la firma
   (`guarda_persona_fisica.py:178`, `dict[int, tuple[str, str, str]]`).

   > Corregido 2026-09-13 (revisión de rama, m-4): esta frase describía la
   > adjudicación con **dos** campos, «(primer token, forma jurídica
   > observada)», y el que se dejaba fuera era precisamente **la
   > huella**, que es lo que `_lecciones.md` registra como la lección de
   > este corte: *anclar a un identificador estable no ancla el
   > contenido*. La adjudicación por `(idPersona, primer token)` seguía
   > verde al cambiar el nombre por debajo; la huella de la cadena exacta
   > revisada es lo que cerró ese hueco, y era el campo que faltaba en la
   > descripción.

   Reparto: 19 `e.V.` alemanas, 5 centros de españoles en el
   exterior, 2 fundaciones, y una de cada una de Ltd., asociación, órgano
   municipal, empresa de servicios y oficina de ONG.

   De modo que un registro sin NIF cuyo `idPersona` no esté adjudicado es
   sospecha **sin que se le mire el nombre**; una adjudicación sólo vale
   para el primer token con el que se revisó; y la heurística léxica que
   queda es **red de seguridad que sólo puede añadir sospechas**, nunca
   conservar nada.

**Con esto la guarda deja de emparejar nombres para decidir.** La clave es
`idPersona`, un identificador **de la fuente**: la misma clave alternativa que el
propietario eligió en `PLAN.md` §O2 para el cubo de no atribuidos. La
decisión 2 de `ingestion/00-decisions.md` prohíbe emparejar nombres; esta
guarda ya no lo hace.

**En la duda, persona.** Un falso positivo cuesta un rojo y una
adjudicación; comitear a una persona no se deshace.

Resultado de los tres cortes sobre los tres ficheros: **4.844 registros
revisados, cero sospechas, cero registros fabricados.** Ninguna de las
cinco formas de identificador con las que `_medido.md` caracterizó a las 29
personas físicas extranjeras aparece en este día.

**Que la guarda comprueba algo** no se da por supuesto: «cero sospechas»
tiene exactamente la forma de una guarda vacua. `TestLosTresCortes`
ejercita cada corte con registros **fabricados**, y usa
`concesiones_2026-09-03.json` como **columna de control**: sobre sus 309
registros enmascarados a propósito la guarda señala exactamente 309.

Se afirma: **los tres cortes no señalan ninguno de los 4.844 registros
comiteados.** No se afirma que no haya personas físicas en otras capturas
de BDNS: las hay, medidas, en otros dos días.

## Cómo volver a capturarlas

```bash
uv run python -m tests.fixtures.capturar_unidad_5 capturar /tmp/crudo
uv run python -m tests.fixtures.capturar_unidad_5 construir /tmp/crudo
```

Dos fases a propósito: `capturar` es lo único que toca la red (diez
peticiones secuenciales con pausa) y `construir` es determinista, así que
se puede rehacer la fixtura, cambiar el adelgazamiento o volver a pasar la
guarda **sin volver a descargar 23.246 registros**. El directorio crudo no
se comitea: puede contener personas físicas que aún no han pasado la
guarda. `construir` **aborta sin escribir nada** si la guarda señala un
solo registro.

Quien recapture tiene que:

1. **Volver a pasar los tres cortes**: `construir` los pasa solo y aborta
   sin escribir nada si señalan algo.

   **Mirar cada sospecha antes de fabricar nada.** Una sospecha no es un
   veredicto: es la guarda diciendo «esto no lo ha revisado nadie». Un
   registro sin NIF de un día nuevo **siempre** sale señalado, porque
   `ENTIDADES_SIN_NIF_REVISADAS` es de un día concreto. Fabricar por
   inercia lo que sólo había que adjudicar convierte una organización real
   en un registro inventado, que es la forma silenciosa de degradar la
   fixtura.

   Para cada sospecha, una de dos, y **las dos tienen camino verde**:

   - **es una organización** → **adjudícala**. Añade su `idPersona` a
     `ENTIDADES_SIN_NIF_REVISADAS` con **tres** campos:

     ```python
     <idPersona>: ("<primer token>", "<huella>", "<forma jurídica observada>"),
     ```

     La **huella** se calcula con
     `guarda_persona_fisica.huella_beneficiario(beneficiario)` sobre la
     cadena exacta que acabas de revisar, y es lo que ancla la adjudicación
     a lo que de verdad miraste. La **forma jurídica** es la justificación
     que hace auditable la decisión sin persistir el nombre.

   - **es o puede ser una persona** → **sustitúyela por un registro
     fabricado y decláralo en la casilla de fabricados.** Son tres gestos y
     hacen falta los tres:

     1. sustituye el registro por uno fabricado de la misma forma (mismas
        claves, misma posición, mismo recuento), como se hizo con los 309
        de `concesiones_2026-09-03.json`. Dentro del cubo de no atribuidos,
        dale además un `idPersona` y un primer token **fabricados** (rango
        reservado `9000000xx`, como la fixtura vieja), para conservar el
        1:1 entre `idPersona` y primer token que la decisión O2 necesita;
     2. declara esa entidad en **`ENTIDADES_SIN_NIF_FABRICADAS`**, con la
        misma forma de tres campos, y en el tercero **qué sustituye**, que
        es la *forma* y nunca el nombre: «persona física extranjera sin máscara,
        identificador numérico de 12 dígitos»;
     3. declara el registro en `_LEEME` y en `registros_sinteticos`, que
        existe para que un cero sea una afirmación y no un olvido.

     **Por qué hay una casilla aparte y no se adjudica el fabricado en la
     lista de revisadas.** Se probó a hacerlo sin ella y **el
     procedimiento no tenía salida verde**: dejarlo en la lista de
     revisadas obliga a escribir una «forma jurídica observada» que nadie
     observó, es decir, mentir justo donde el mecanismo guarda su
     justificación; quitar la adjudicación lo deja en `sin revisar` para siempre; y darle
     un CIF lo saca del cubo de no atribuidos y **mueve el numerador de la
     cuota**, que es el criterio de aceptación de la unidad. Un registro
     fabricado no es una sospecha sin resolver ni una entidad real
     revisada: es un tercer estado y tiene su propia casilla.

   **En la duda, persona.** Y nunca al revés: no se baja la guarda para que
   pase.
2. **Conservar el 1:1 entre `idPersona` y primer token** en cualquier
   registro que fabrique dentro del cubo de no atribuidos: la decisión O2
   es *una entidad por `idPersona`*, y fundir dos borraría una entidad
   real.
3. **Actualizar `HUELLAS` en `test_poblaciones.py`**, el sha256 de cada
   fichero, en el mismo commit que la recaptura: ajustar la cabecera no basta
   para poner el test verde sobre una población que ya no existe, porque
   cualquier byte cambiado lo pone rojo. Antes de escribir la huella nueva,
   comprobar a mano lo que hasta el 2026-10-13 comprobaban tests que la huella
   hizo redundantes: en F3, organizaciones + descartados = recibidos =
   `total_elements`; en los tres, que las páginas declaradas suman lo
   recibido. La huella fija un fichero; no dice que el fichero nuevo cuadre.

4. **Contar con que la deriva cosmética pondrá la fixtura roja.** La huella
   es `sha256` de la cadena exacta: un espacio doblado, un espacio final,
   un cambio de mayúsculas o una corrección de mojibake dan `cambio de
   beneficiario`. Es deliberado (cero falsos negativos), y en un corpus
   donde una sola entidad aparece bajo 133 grafías con cinco familias de
   mojibake, **va a pasar**. Cuando pase, se vuelve a mirar el registro y
   se **re-adjudica** con la huella nueva. Esa revisión es la ocasión de
   comprobar que sigue siendo la misma organización.

### El coste de la lista curada, dicho con su número

La adjudicación sustituyó a una heurística léxica que decidía por el
nombre, y eso fue lo correcto: la heurística perdía una carrera
armamentística sin final (cada raíz que cerraba un caso abría un
apellido), y decidir por el nombre es lo que la decisión 2 de
`ingestion/00-decisions.md` prohíbe. Pero **tiene un precio y conviene
saberlo antes de capturar, no después**:

| sobre un día NUEVO, sin adjudicar | registros sin NIF resueltos automáticamente |
|---|---|
| heurística léxica (la que había) | **144 de 144** |
| lista curada (la que hay) | **0 de 144** |

**El 100 % de la población sin NIF de cualquier día nuevo pasa al ojo de
quien recaptura.** Se eligió así: el juicio queda escrito y auditable en
vez de disuelto en una lista de raíces. Pero significa que
recapturar un día denso **no es apretar un botón**: 2025-11-20 trae 144
registros y 31 entidades que adjudicar una a una.

Y significa una segunda cosa, que está en el docstring de la guarda y se
repite aquí porque es donde se lee: **la red de seguridad no te va a salvar
de una adjudicación equivocada.** Sólo ve nombres que repiten un apellido
con cuatro tokens o menos; la forma española corriente (`APELLIDO1 NOMBRE
APELLIDO2`, dos apellidos distintos) no repite ninguno y es invisible para
ella. La defensa es la revisión.

Las cifras se moverán: el corpus de `Q2866001G` creció 3 registros en dos
días durante la medición, y el día de la fixture vieja pasó de 527 a 600 a
668 en nueve días. Por eso cada fichero lleva su fecha escrita al lado; la
deriva no es un fallo de la captura.

---

# `grandesbeneficiarios_2026-09-13.json` — la unidad 6 (tarea 5)

**Qué es.** Las 18 filas que el endpoint agregado `grandesbeneficiarios`
tiene para **cuatro organizaciones grandes**, traídas una a una con
`nifCif`. Verbatim, 0 registros fabricados, 0 sospechas de la guarda de
tres cortes. Se reconstruye con
`tests/fixtures/capturar_grandes_beneficiarios.py`.

**No es una página del endpoint, y no describe su reparto.** La primera
versión iba a ser la página 0 con `pageSize=1000`, por la misma razón por
la que `organizaciones_2025-11-20.json` trae el día entero: el
denominador de una cuota es tan real como su numerador. Se capturó, se
midió, y la página 0 no servía:

| sobre las 1.000 filas de la página 0 del agregado | |
|---|---|
| sin NIF español extraíble | **941** |
| con máscara `*` en `beneficiario` | **1** |
| con NIF de forma de persona física (DNI) | **1** |

El agregado viene ordenado por `beneficiario` **descendente**, así que la
página 0 es la cola de identificadores extranjeros que empiezan por
dígito: el 94 % de sus filas no cruza, frente al 0,82 % del conjunto
(`_medido.md` §4.3). Comitearla habría exigido **fabricar 941
registros** (la guarda señala los 941, y hace bien), y el resultado
habría sido una fixtura casi enteramente inventada que ya no mide nada de
la fuente. **La cuota con NIF extraíble del agregado (32.665 de 32.934
filas de 2025, 99,183 %) está medida en `_medido.md`, no aquí, y ningún
test la afirma sobre este fichero.**

**Por qué estas cuatro entidades.** Por el estado de la conciliación que
hacen posible **fallar**, no por tamaño:

| NIF | filas | qué ejercita |
|---|---|---|
| `U02560001` | 4 | **casan al céntimo**: `concesiones_nif_U02560001.json` trae sus 180 concesiones íntegras, así que las sumas por año coinciden de verdad |
| `Q2866001G` | 5 | **discrepan**: `concesiones_nif_Q2866001G.json` está adelgazada (1.925 de 5.867), así que su suma de L1 es menor **por construcción y sin haber tocado un dato** |
| `A85309219` | 4 | **sin contrapartida en L1**: no hay ni una concesión suya en el repositorio |
| `Q2818002D` | 5 | **sin contrapartida en L1**, un segundo caso para que el estado no dependa de una sola entidad |

Las dos primeras son las **únicas** dos entidades para las que este
repositorio tiene concesiones con las que cruzar, y una casa mientras la
otra no.

**Lo que este fichero no puede contener, dicho para que no se lea como un
cero de la fuente:**

- **Ninguna fila sin NIF extraíble.** Es el cubo de no atribuidos y ahí
  viven las personas físicas extranjeras que BDNS publica sin máscara; la
  decisión O1 del propietario las conserva **en la base de datos, nunca
  en el repositorio**. Ese cubo se ejercita con filas **fabricadas dentro
  de `tests/comandos/test_conciliacion.py`**, que no es una fixtura: sus
  `idPersona`, sus identificadores y sus nombres son inventados de cabo a
  rabo.
- **Ninguna fila enmascarada**, y no por falta de población: hay al menos
  una en las primeras 1.000 filas del agregado (un solo `*`, en posición
  interior). El corte 1 de la guarda rechaza cualquier `*` en cualquier
  posición y **no tiene salida por fabricación** (marca la sospecha antes
  de llegar al corte 3), así que una fila enmascarada no es comiteable ni
  sustituyéndola.

**La guarda se le pasa, aunque `test_poblaciones.py` no lo haga.**
`TODAS`, en ese fichero, es una lista fija y no un `glob`, y cada uno de
sus ficheros declara `reconstruible_con = capturar_unidad_5.py`, que aquí
sería falso. El fichero nuevo pasa los tres cortes en
`tests/comandos/test_conciliacion.py::TestLaGuardaSobreLaFixturaNueva`, con la
**misma función**, no una copia.

**Sobre `nifCif` en este endpoint.** La unidad 5 dejó explícitamente sin
probar si `nifCif` filtra en `grandesbeneficiarios`. Probado el
2026-09-13, con las tres piezas que exige el invariante: `nifCif=Q2866001G`
→ 5, `nifCif=ZZZZZZZZZ` → **0**, `ZZZnifCif=Q2866001G` → **148.916**, la
tabla entera. Y `ejercicio` **no** filtra: `2025`, `1999` y `ZZZbogus=1`
devuelven las 148.916. Lo vigila en vivo
`tests/fuentes/test_filtros_diferenciales.py::test_los_filtros_de_grandesbeneficiarios_hacen_lo_que_parece_que_hacen`,
y en cada descarga lo vigila `bdns._verificar_nif`, que exige el NIF
pedido como primer token de **toda** fila recibida.

---

# `boe/` — la unidad 7. Tres días, 90 identidades fabricadas

Capturada el 2026-09-16 con `uv run python -m tests.fixtures.capturar_unidad_7`.
50 peticiones a 1,0 s, más 50 de una primera captura que hubo que tirar (abajo).

| Día | Qué es | Sumario | Anuncios |
|---|---|---|---:|
| 2025-03-12 | miércoles normal | sí | 46 |
| 2025-03-09 | domingo | **no**: `AusenciaEsperada` | — |
| 2025-08-15 | viernes festivo, un solo departamento y **en forma `texto`** | sí | 1 |

El tercer día no estaba en el plan. Se añadió porque es el único medido cuyo
departamento de la 5A cuelga sus items de `texto` y no de `item` (diseño §1.4),
que es la forma que causó un defecto de pérdida silenciosa. Sin él la regresión
sólo quedaría fijada de manera sintética.

Del domingo no se guarda cuerpo: el peldaño 3 de la escalera levanta
`AusenciaEsperada` antes de que `get_texto` devuelva nada. Lo que la fixtura
tiene que fijar es **que levanta**, y eso cabe en `manifiesto.json`.

## Lo que no entró en git: 102 sustituciones, cuatro carriers

    firma          47   la línea de firma del anuncio: `..., <NOMBRE>.`
    adjudicatario  30   todo `Nombre:` dentro del bloque `Adjudicatarios`
    titulo         13   todo tratamiento (`don`, `doña`, `D.`…) del sumario
    domicilio      12   calle, localidad y código postal junto a un NIF enmascarado

**El tercero no estaba en el plan de la tarea 7.** El conductor almacena el
sumario **entero**, no sólo su 5A, y la sección 2A (*Nombramientos*) lleva
nombres: 10 de 16 títulos del 2025-03-12. La 5A no lleva ninguno: la
exposición estaba entera en las secciones que la unidad no lee pero sí guarda.

**No se clasifica.** `05-scope-rules.md` dice que la distinción
autónomo/sociedad no se puede hacer desde lo que la fuente publica, así que en
los campos que pueden llevar una persona se fabrica **todo**, sociedades
incluidas. Fabricar de más cuesta literalidad; fabricar de menos cuesta
comitear a una persona.

La fuente lo confirma: **el BOE enmascara NIF con la misma convención que
BDNS**, cosa que ningún documento del proyecto decía antes del 2026-09-16. Hay
dos enmascarados (`****6603*`, `****1945*`) sobre 54 NIF distintos, y se
conservan tal cual: *nunca desenmascarar, nunca reidentificar, nunca almacenar
lo que la fuente decidió retener.*

**El domicilio que va con un NIF enmascarado también se fabrica** (2026-12-29): la
calle, la localidad y el código postal de cuatro adjudicatarios en tres
anuncios. La máscara es la forma que tiene el BOE de decir que ahí hay una
persona física. El domicilio de una sociedad, con su NIF entero, se queda.

## Dos defectos de la primera captura, dichos porque los dos enseñan algo

**1. El patrón de adjudicatarios casó cero veces sobre 47 anuncios**, y no
porque no hubiera adjudicatarios: hay 26 bloques. Exigía la palabra y el `<dd>`
en el mismo par, y la palabra está en el **padre** (`12. Adjudicatarios:`)
mientras el nombre está en el **hijo** (`12.1) Nombre:`). Y el número tampoco
sirve: medido sobre lo capturado, `12.` es *Adjudicatarios* en 26 anuncios y
*Tipo de procedimiento* en 14. Es literalmente el aviso que encabeza
`03-api-boe.md` («Field numbers are not a schema»), y el script cayó en él.
Sólo la suerte de que esos 26 adjudicatarios fueran sociedades evitó comitear a
alguien.

**2. La lista de nombres fabricados era de seis, y se repartía con `% 6`.**
Resultado: **28 adjudicatarios distintos en 6 nombres y 31 firmantes en 10**.
La fixtura decía que la misma empresa se llevó siete contratos ese día.
Sustituir una identidad por otra es el objetivo; **fundir varias en una es
fabricar un hecho sobre la fuente**, que es justo lo que este repositorio
existe para no publicar. El generador es ahora combinatorio (400 razones
sociales, 100 personas) y **levanta** si alguna vez repitiera.

Los originales ya estaban sobrescritos cuando se vio, así que la captura se
tiró entera y se repitió. De ahí las 100 peticiones.

## Cómo volver a capturarla

```bash
rm -rf tests/fixtures/boe
uv run python -m tests.fixtures.capturar_unidad_7
uv run pytest tests/fixtures/test_fixtura_boe.py -q
```

Son ~50 peticiones a un servicio público. `tests/fixtures/test_fixtura_boe.py`
comprueba sobre **lo escrito** (no sobre el script, que se puede haber
cambiado entre capturar y comitear) que no hay nombre sin fabricar tras un
tratamiento, ni adjudicatario sin fabricar, ni NIF entero con forma de DNI o
NIE, ni domicilio sin fabricar junto a un NIF enmascarado, y que los distintos
siguen siendo distintos. Las tres primeras guardas están
comprobadas por mutación: plantar un nombre real de adjudicatario, un `don
<nombre>` en un sumario y un DNI en un campo fiscal pone roja a cada una.

## Dos anuncios de S9c (2026-10-01): `BOE-B-2025-2696` y `BOE-B-2025-1075`

Acuerdos marco con **varios adjudicatarios por lote**, cada uno con su contrato
numerado y su «Valor de la oferta seleccionada» (diseño
`2026-10-01-unidad-s9c-varios-adjudicatarios-design.md` §3). 2696: 5 lotes, 35
contratos, el mismo techo en cada contrato de un lote. 1075: el lote 1 con dos
contratos de valor distinto (26.174.725,00 y 26.255.000,00 euros).

No salen de una captura nueva sino de `l0_documentos` (el controlador los copió
de L0; ninguna petición). **No entraron byte a byte**: antes de comitearlos se
les pasó el mismo `Sustituidor` de `sustitucion_boe.py` (D7-7): 38 nombres de
adjudicatario (12 originales distintos) y 2 líneas de firma. Se sembró con
los nombres ya comiteados, para que ningún fabricado nuevo coincidiera con
uno de otra fixtura (fundir identidades, el defecto 2 de arriba). Todo lo
demás (claves, NIF, importes, metadatos) es el byte de la fuente. Los tests
casan por NIF, nunca por nombre.

No son del día capturado, pero las pruebas de base de datos leen el
directorio entero desde que `0029` (S9c) da un contrato vigente a cada
adjudicatario de un lote y cuenta su dinero una vez por lote: 68 contratos,
los 30 de la captura y los 38 de estos dos
(`tests/db/test_contratos.py::TestLaFixturaEnteraEntra`,
`tests/db/test_adjudicatarios.py`, `tests/db/test_metricas.py`). Lo que
afirman de ellos se calcula de las filas guardadas.

## Un anuncio de S9d (2026-10-01): `BOE-B-2025-385`

Un acuerdo marco **sin lotes y con dos adjudicatarios del mismo contrato**: el
bloque de adjudicatarios lleva dos entradas `12.1)` y `12.2)`, las dos con la
cabecera `Contrato esDONES/2024/0001:`, y el de valores el mismo
2.017.174,00 euros en `13.1` y `13.2` (diseño
`2026-10-01-unidad-s9d-contrato-compartido-design.md` §1). Es el único de las
1.238 formalizaciones de enero y febrero de 2025 donde dos entradas sin lote
nombran el mismo contrato.

Sale de `l0_documentos`, como los dos de S9c (el controlador lo copió de L0;
ninguna petición), y pasó por el mismo `Sustituidor` antes de comitearse: 2
nombres de adjudicatario y 1 línea de firma. Se sembró con los 40
adjudicatarios y los 34 firmantes ya comiteados y se saltó cada índice del
generador que habría repetido uno de ellos (el `RuntimeError` de
`_fabricar` lo dijo con el primer firmante). El `diff` contra el fichero de L0
son esas tres líneas; claves, NIF, importes y estructura son el byte de la
fuente.

Con él, el directorio da 70 contratos: los 68 de arriba y los 2 de 385, los
dos en el lote `1` desde `anuncios_l1/6`.
