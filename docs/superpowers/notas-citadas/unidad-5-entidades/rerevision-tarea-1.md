# Cited excerpts — `unidad-5-entidades/rerevision-tarea-1.md`

Source: `.superpowers/sdd/unidad-5-entidades/rerevision-tarea-1.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## NUEVO-1 («la re-revisión de la tarea 1»)

Cited by: `tests/fixtures/test_poblaciones.py:233`.

Source lines 447–521:

~~~~~text
#### NUEVO-1. La mitad `K`/`L`/`M` del predicado no tiene ni un solo caso negativo: una implementación sólo-de-prefijo pasa la suite entera

`nif.py:224`:

```python
return bool(DNI.match(nif) or NIE.match(nif) or K.match(nif) or L.match(nif) or M.match(nif))
```

La tabla de `TestTieneFormaDePersonaFisica` tiene cuatro casos `True` con
prefijo K/L/M (`K1234567A`, `L1234567A`, `M1234567A`, `M123ABC4Z`) y tres casos
`False` (`J44511038`, `U40262008`, `Q2866001G`) — **ninguno de los tres empieza
por K, L ni M**. Consecuencia: nada distingue las tres expresiones citadas al
artículo de una comprobación de prefijo pelada.

**Mutación MUT-C (mía).** Sustituir la mitad K/L/M por
`nif[0] in ("K", "L", "M")` — que no es una mutación de laboratorio: es
literalmente `PREFIJOS_NIF_PERSONA_FISICA` de
`tests/fixtures/guarda_persona_fisica.py` en la rama `u5/fixturas`.

Prueba de aplicación:

```
MUT-C sustituida
 src/boe_agent/nif.py | 5 ++++-
224:    # MUT-C (revisor): la mitad K/L/M reducida a "el prefijo es K, L o M",
```

Resultado:

```
245 passed in 0.72s
```

**Verde entera.** Y no es una mutación equivalente — cambia la respuesta sobre
valores que `extraer_nif` produce de verdad:

```
  K12345678: extraer_nif='K12345678'  predicado: False -> True
  L00000000: extraer_nif='L00000000'  predicado: False -> True
  M99999999: extraer_nif='M99999999'  predicado: False -> True
```

**Qué está mal.** Todo el aparato de la cita —RD 1065/2007, «siete caracteres
alfanuméricos», «carácter de verificación alfabético», treinta líneas de
docstring— sostiene una restricción de forma que **la suite no vigila en la
dirección que importa**. La mutación MUT-B (estrechar el cuerpo a `[0-9]{7}`) sí
se detecta, con un solo rojo (`M123ABC4Z`), así que la clase de caracteres está
protegida contra *estrecharse*; contra *ensancharse a cualquier cosa*, no hay
nada. Es la forma exacta del defecto de la casa, una vuelta más arriba: la cita
está, el test está, y la propiedad citada no está protegida.

**El fallo concreto que permite, y no es hipotético.** Los tres valores de
arriba son justo donde las dos ramas ya discrepan hoy:

| valor | `extraer_nif` | `construccion/unidad-5` | `u5/fixturas` (prefijo) |
|---|---|---|---|
| `K1234567A` | `K1234567A` | persona física | sospechoso |
| `K12345678` | `K12345678` | **organización** | **sospechoso** |
| `L00000000` | `L00000000` | **organización** | **sospechoso** |

La mitad de los valores con prefijo K/L/M que la extracción publica (los que
llevan control **dígito**, 30 de los 60 medidos arriba) se clasifican como
organización por este módulo y como persona por la guarda de fixturas. No es un
choque de tests —la suite de fixturas está verde— es un choque de **criterio**,
silencioso, entre «la única definición de NIF del proyecto» y la guarda que
decide qué se comitea. Y va en la dirección peligrosa: `K12345678` no es un CIF
válido (la Orden EHA/451/2008 no reserva `K`/`L`/`M` a personas jurídicas) ni un
K/L/M válido (su control debería ser alfabético); es un valor malformado, y este
módulo responde la respuesta tranquilizadora.

**Arreglo sugerido (no lo aplico).** Un caso negativo en la tabla:
`("K12345678", ...)` con la respuesta que se decida, más la decisión escrita de
qué es un K/L/M con control no alfabético — organización, persona, o ninguna de
las dos. Sin ese caso, la tabla no distingue las dos posturas y la integración
elegirá una por accidente.
~~~~~
