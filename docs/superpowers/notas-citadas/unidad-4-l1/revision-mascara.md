# Cited excerpts — `unidad-4-l1/revision-mascara.md`

Source: `.superpowers/sdd/unidad-4-l1/revision-mascara.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## Hallazgos (the two Minors)

Cited by: `PROGRESS.md:1873`.

Source lines 74–92:

~~~~~text
## Hallazgos

- **Minor** — `tests/test_mascara.py:144-154`
  (`TestElPatronDeLaMigracionNoSeMueveSinElCodigo`): sólo ata la
  constante `MASCARA` contra el texto de la CHECK, no el cuerpo de
  `contiene_mascara`; reproduje la mutación 2 y, en efecto, esta clase
  concreta no se pone roja (0 de sus 4 parametrizaciones aparece en los
  29 fallos) — la atrapan `TestPredicados` y `TestElEspejoCoincideConElEsquema`
  en su lugar. Ya disclosed por el implementador y la cobertura combinada
  es sólida; no bloquea.
- **Minor** — `tests/test_mascara.py:892-909` (`_patron_not_like`):
  extracción del patrón `NOT LIKE` con una ventana fija de 300 caracteres
  tras la marca `CONSTRAINT {name}` en vez de un parseo real de la
  gramática SQL; funciona hoy porque cada CHECK de máscara cabe en una
  línea, y sigue el mismo estilo pragmático que ya usa
  `test_parseo_concesiones.py`. No es un defecto, es una observación de
  estilo.

No hay hallazgos Critical ni Important en ninguno de los dos ejes.
~~~~~
