# Fixtures

Capturas reales de la API de BDNS, congeladas para que la tanda de tests
corra sin red. Las ocho taxonomías (`finalidades.json`, `instrumentos.json`,
`actividades.json`, `regiones.json`, `beneficiarios.json`, `objetivos.json`,
`reglamentos.json`, `sectores.json`) son verbatim: son listas de etiquetas,
no contienen datos de nadie.

## `concesiones_2026-09-03.json` — parcialmente sintética, a propósito

**309 de sus 600 registros están fabricados. No los devuelvas a su valor
real.**

La restricción vinculante del propietario (`PROGRESS.md` §6) es que **no se
persista ninguna persona física en ninguna capa, ni siquiera en la cruda**.
Un fichero versionado en git es persistencia, y este repositorio puede
hacerse público. Pero el filtro de personas físicas no se puede demostrar
que filtra si su entrada no contiene registros que deba descartar. Las dos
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

Lo que se conserva verbatim en ellos —convocatoria, órgano concedente,
instrumento, fechas— describe **quién da la ayuda y bajo qué convocatoria**,
no quién la recibe, y se publica lícitamente.

Se conservan el **recuento** y la **posición dentro de la página** de cada
registro, de modo que la aritmética de paginación y el reparto
600 = 291 organizaciones + 309 personas físicas son reales: son los de la
descarga, no una invención.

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
