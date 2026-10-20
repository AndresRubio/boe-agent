# Cited excerpts — `unidad-6-backfill/_constraints.md`

Source: `.superpowers/sdd/unidad-6-backfill/_constraints.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## Regla 1 (`_constraints.md` 1): «Nunca se desenmascara, nunca se reidentifica…»

Cited by: `tests/comandos/test_conciliacion.py:21`.

Source lines 6–20:

~~~~~text
1. **Nunca se desenmascara, nunca se reidentifica, nunca se guarda lo que la
   fuente ocultó.** Un `beneficiario` con máscara no llega jamás a L1, y
   `PersonaFisicaEnL1` sigue siendo un aborto en crudo, nunca una cuarentena.
   Por la decisión **O1** (2026-09-13) los registros sin NIF español extraíble
   **se conservan con su nombre tal y como la fuente lo publicó** —incluidas las
   personas físicas extranjeras que BDNS publica sin máscara— porque hay que
   poder saber dónde está el dinero y quién lo recibió. Medido sobre 29.413
   organizaciones: 198 sin NIF (0,673%), de ellas **29 personas físicas
   extranjeras** (0,099%).

   **O1 es sobre la base de datos, no sobre el repositorio.** Un fichero
   comiteado es persistencia aparte: toda fixture nueva de esta unidad sustituye
   por registros fabricados a toda persona física, como hicieron las unidades 2
   y 5. Esta unidad captura un mega-día: **es la fixture más grande que el
   proyecto habrá comiteado nunca, y la que más fácil hace colar un nombre real.**
~~~~~

## Regla 2: «El NIF es la única clave de las entidades que tienen una…»

Cited by: `tests/comandos/test_conciliacion.py:190`.

Source lines 22–27:

~~~~~text
2. **El NIF es la única clave de las entidades que tienen una. Nunca se
   emparejan nombres.** El cubo sin NIF va por `idPersona` (decisión **O2**).
   Esta unidad introduce una segunda fuente —`grandesbeneficiarios`— que **no
   trae campo de NIF**: el NIF es el primer token de `beneficiario`. La
   conciliación se hace por NIF extraído y por `idPersona`, **jamás por nombre**,
   ni siquiera «solo para los que no casan».
~~~~~
