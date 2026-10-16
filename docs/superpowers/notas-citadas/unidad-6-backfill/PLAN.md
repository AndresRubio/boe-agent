# Cited excerpts — `unidad-6-backfill/PLAN.md`

Source: `.superpowers/sdd/unidad-6-backfill/PLAN.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## El criterio de «hecho cuando», corregido por medición

Cited by: `tests/bdd/features/unidades/unidad-6-el-rango-sabe-que-dias-no-se-intentaron.feature:2`.

Source lines 16–39:

~~~~~text
## El criterio de «hecho cuando», corregido por medición

El spec dice: *«per-entity totals reconcile against `grandesbeneficiarios`;
2025-12-01 completes; L1 volume measured and recorded»*. **Dos de sus tres
cláusulas están mal, y las dos se verificaron midiendo:**

| cláusula del spec | qué se midió | corrección |
|---|---|---|
| «2025-12-01 completes» | **2025-11-03 = 2.199.126** > 2025-12-01 = 2.147.632 (sonda propia del coordinador, dos veces) | el caso de carga es **2025-11-03** |
| «totals reconcile» | casan **al céntimo con `ayudaEquivalente`** (19/19 celdas entidad-año); con `importe` sólo 17/19 | el criterio **nombra la columna** |
| «L1 volume measured» | correcta | — |

La cifra 2.147.632 es exacta; por eso nadie lo cazó. Un criterio que apunta al
segundo día más grande se cumple sin haber probado la carga máxima: es el defecto
de la casa en el propio enunciado del criterio.

**Criterio de esta unidad, entonces:**

1. Los totales por entidad concilian contra `grandesbeneficiarios` **sumando
   `ayudaEquivalente`**, y la conciliación **publica su cobertura con denominador**.
2. **2025-11-03** completa —220 páginas, 2.199.126 registros— y 2025-12-01 también.
3. El volumen de L1 de 2025 se mide y se registra.
4. **Nuevo, y sin él los tres anteriores son falsificables**: el barrido sabe decir
   qué días del rango **no se intentaron nunca**, y un rango incompleto no sale con 0.
~~~~~

## El defecto de la casa en esta unidad

Cited by: `tests/comandos/test_conciliacion.py:29`, `tests/comandos/test_conciliacion.py:254`.

Source lines 116–127:

~~~~~text
## El defecto de la casa en esta unidad

Cuarenta y una instancias antes de empezar; la tarea 1 cazó la **42** antes de que
existiera (`instrumentos` vacía → todo a cuarentena → cuatro guardas correctas
componiendo un silencio, tres procesos saliendo con 0).

**La forma que va a tomar aquí, dicha antes de empezar:** una conciliación que
informa «casan todas» sobre las entidades que consiguió cruzar, y un barrido que
informa «365 días completos» habiendo saltado en silencio los que fallaron. Las dos
son la cara 5 —*un barrido roto devuelve cero, y el cero se lee como limpio*—. Toda
tarea que toque conciliación o rango **dice en su informe cómo su cifra distingue el
cero-por-vacío del cero-por-roto**.
~~~~~
