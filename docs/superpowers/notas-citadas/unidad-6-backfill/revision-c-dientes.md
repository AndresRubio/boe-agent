# Cited excerpts — `unidad-6-backfill/revision-c-dientes.md`

Source: `.superpowers/sdd/unidad-6-backfill/revision-c-dientes.md`, ignored by git, last modified 2026-09-14.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## H1 («el hallazgo mayor de la revisión de dientes»)

Cited by: `tests/comandos/test_proyeccion.py:3104`.

Source lines 117–170:

~~~~~text
### H1 (grave) — El parte parcial de una corrida parada se puede borrar entero con la suite en VERDE. Es C-48 otra vez.

**Esto es la respuesta a la pregunta que traía el encargo** («¿se puede borrar
algo entero con la suite verde?»): **sí**. Las 19 líneas del bloque

```python
        try:
            _verificar_cuota_de_cuarentena_del_rango(…)
        except CuotaDeCuarentenaDeRangoExcedida as excedida:
            excedida.resumen = dict(resumen)
            excedida.resumen["ventanas_con_fallo"] = list(resumen["ventanas_con_fallo"])
            raise
```

se pueden colapsar a la llamada pelada y la suite entera sigue en
**1561 passed, 10 deselected, 1 xfailed** (M31). También basta con borrar
sólo las dos líneas del traslado (M13), mismo verde.

**Escenario concreto (medido, no supuesto).** Con M13 aplicada, un rango de
365 días a la tasa que `UMBRAL_CUARENTENA` confirma a propósito
(4.573/4.596), atravesando `proyectar` y `_main`:

```
excedida.resumen = None
lo que _main imprime:
  resumen PARCIAL (la corrida se paró, el rango NO está completo): None
```

El operador que para un backfill de un año recibe la palabra `None` donde
debía estar el parte —cuántas ventanas se confirmaron, cuántas filas se
escribieron, cuántas quedaron en cuarentena— y **ningún test se entera**.

**Por qué el test que debería verlo no lo ve, y es exactamente el patrón
C-48.** `TestLaCuotaDeRangoSobrePoblacionReal::test_main_sale_con_codigo_no_cero_y_el_parte_no_dice_rango_completo`
afirma dos cosas sobre `stdout`:

```python
assert "PARCIAL" in salida          # lo pone la cadena literal del print, no el parte
assert VENTANA_REAL_2025 in salida  # "2025-11-20"
```

`"2025-11-20"` es **a la vez** (a) la línea que `_informar` imprime por cada
ventana confirmada (`f"{resultado.ventana}: {resultado.leidos} leídos, …"`),
(b) el primer día del rango, y (c) contenido del parte parcial. El verde lo
sostiene (a), que se imprime pase lo que pase con el parte. Es la misma forma
del defecto que C-48: *un test que pasa por coincidencia de cadenas, sobre un
valor que es varias cosas a la vez*.

**Lo que falta**, dicho sin escribirlo: una afirmación sobre
`excedida.resumen` (o sobre la salida) que nombre una cifra del parte que
`_informar` **no** imprima — por ejemplo el acumulado `leidos`/`cuarentenados`
del rango, o `ventanas`.

---
~~~~~
