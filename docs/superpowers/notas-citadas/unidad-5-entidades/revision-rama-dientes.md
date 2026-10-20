# Cited excerpts — `unidad-5-entidades/revision-rama-dientes.md`

Source: `.superpowers/sdd/unidad-5-entidades/revision-rama-dientes.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## M-1 (revisión de dientes)

Cited by: `tests/bdd/test_entidades.py:798`.

Source lines 72–138:

~~~~~text
### M-1. El `Then` que certifica el rechazo por dimensión vacía fija la prosa, no recuenta nada, y la única cifra que nombra es la magnitud equivocada

`tests/test_bdd_unidad_5.py:820-826`:

```python
@then("it refuses as an empty dimensión over a base that holds recuentos")
def _rechaza_por_vacia(contexto):
    error = contexto.get("error")
    assert isinstance(error, entidades.DimensionVacia), contexto.get("resultado")
    assert "grafías con recuento" in str(error)
    assert "resultado" not in contexto
```

Son dos defectos en cinco líneas, y los dos están nombrados como defectos en el
propio `.feature` que este paso implementa.

**(a) Fija el vocabulario de una excepción.** El escenario hermano
(`_rechaza_por_menguada`) lleva un docstring entero explicando por qué **no**
se fija la prosa: *«La versión anterior de este paso exigía la palabra
"supervivientes", y la ronda de arreglo la cambió a "recuentos" al cerrar su
Crítico 1. Fijar la prosa de una excepción es exactamente la misma clase de
error que afirmar un número de grafías.»* La corrección se aplicó a un paso y
no al de al lado.

*Mutación **A5**, control positivo (esperaba verde): se reescribe la redacción
del mensaje de `DimensionVacia` **conservando la cifra, el denominador y la
guarda**.*

```
@@ -822,5 +822,5 @@ def _verificar_no_vacia(
             f"no hay ninguna concesión vigente y la dimensión sostiene "
-            f"{grafias_con_recuento} grafías con recuento: aplicar esto las "
-            f"pondría todas a cero y devolvería un reparto de aspecto "
-            f"normal. No se escribe nada"
+            f"{grafias_con_recuento} nombres que todavía llevan recuentos: "
+            f"aplicar esto los pondría todos a cero y devolvería un reparto "
+            f"de aspecto normal. No se escribe nada"
```

```
>       assert "grafías con recuento" in str(error)
E       AssertionError: assert 'grafías con recuento' in 'no hay ninguna concesión
        vigente y la dimensión sostiene 133 nombres que todavía llevan recuentos: ...'

tests/test_bdd_unidad_5.py:824: AssertionError
FAILED tests/test_bdd_unidad_5.py::test_burying_every_current_concesion_does_not_empty_the_dimensión
1 failed in 3.30s
```

`tests/test_entidades.py::TestDimensionVacia::test_enterrarlo_todo_no_vacia_la_dimension`
**no** cayó con esta mutación: ése comprueba `str(len(antes)) in str(excinfo.value)`,
que es una cifra. El paso de aceptación es el débil de los dos.

**(b) Y la cifra que el mensaje nombra es 133, no 1.925.** Léase la salida de
arriba: sobre `Q2866001G`, el rechazo dice *«la dimensión sostiene **133**»*
mientras `_lo_que_sostenia_la_dimension(contexto)` —el ayudante que el paso
hermano sí usa— devuelve `(1925, 133)`. 133 son **cadenas distintas**; 1.925 son
los **recuentos** que la dimensión sostenía. Es exactamente la magnitud que el
Crítico 1 de la ronda de arreglo obligó a cambiar en `DimensionMenguada`, viva
en `DimensionVacia`. El título del paso dice *«over a base that holds
recuentos»* y el paso no recuenta nada: no hay ninguna aserción que compare el
mensaje contra `entidad_nombre`.

**Lo que habría hecho falta:** el paso hermano ya está escrito y sirve de
plantilla —recontar `sostenia` y `sobreviviria` contra las tablas y exigirlos
en el mensaje—, y `DimensionVacia` debería nombrar los recuentos además de las
grafías.
~~~~~

## M-2 (revisión de dientes)

Cited by: `tests/db/test_entidades.py:1159`.

Source lines 140–186:

~~~~~text
### M-2. La restricción global 4 se certifica contra una lista blanca escrita a mano, que **ya está desfasada**

`tests/test_bdd_unidad_5.py:947-962` implementa el `Given` *«the public
functions of boe_agent.db.entidades»* y el `Then` *«each of them declares
exactly the parameters it is allowed to declare»*. El `Given` no devuelve nada
(`return {}`) y el `Then` recorre un diccionario literal:

```python
esperadas = {
    "proyectar_entidades": ["conn"],
    "cuota_de_no_atribuidos": ["conn"],
    "cuota_de_dinero_no_atribuido": ["conn"],
    "cuota_de_nif_sin_forma_juridica": ["conn"],
    "_main": [],
}
```

**`cuota_de_utes` no está en esa lista, y es pública desde la ronda de arreglo
de la tarea 5** (`src/boe_agent/db/entidades.py:1118`). No hace falta mutar
nada para ver que la lista envejece sola: ya envejeció. El gemelo de
`tests/test_entidades.py:1243` sí la incluye, así que las dos copias de la
misma lista **ya discrepan** — que es el defecto que esta unidad persiguió en
`boe_agent.nif` y en `boe_agent.mascara` un piso más abajo.

*Mutación **A4**: se añade una función pública nueva que recibe un cliente.*

```python
def cuota_de_prueba(conn: psycopg.Connection, cliente) -> Cuota:
    """Funcion publica nueva que recibe un cliente. No deberia poder existir."""
    return Cuota(0, 0, "poblacion de prueba")
```

```
1293 passed, 8 deselected, 1 xfailed, 164 warnings in 130.17s
```

La tanda **entera**, con la restricción 4 incumplida en el fichero. La
restricción dice *«Ninguna función que escriba en `entidad` o `entidad_nombre`
recibe un `Cliente`… Es una propiedad estructural, no una promesa»*. Hoy es una
promesa: lo que se comprueba es que cinco nombres escritos a mano tienen la
firma esperada.

**Lo que habría hecho falta:** derivar el conjunto del módulo
(`inspect.getmembers` sobre los nombres sin `_` inicial, más `_main`) y exigir
que ese conjunto sea exactamente el declarado — así una función nueva obliga a
declararla, que es el mismo patrón que `TestCompletitudRestriccionesEntidades`
ya aplica al catálogo de PostgreSQL en `test_entidades_esquema.py`.
~~~~~

## M-3 (revisión de dientes)

Cited by: `tests/bdd/test_entidades.py:1000`.

Source lines 188–217:

~~~~~text
### M-3. El `Then` que certifica la restricción global 6 sólo mira dos clases de línea; una cifra suelta se publica entera

`tests/test_bdd_unidad_5.py:998-1022`, paso *«every cifra it published carries
its denominador and the name of its población»*. Mira (a) las líneas que
empiezan por dos espacios, contra `_LINEA_DE_CUOTA`, y (b) el converso, las
líneas que contienen `%`. Una cifra publicada **sin sangría y sin porcentaje**
no entra en ninguna de las dos.

*Mutación **A12**, esperaba rojo: el CLI publica una cifra suelta.*

```python
def _informar_de_mas(resultado: ResultadoEntidades) -> None:
    print(f"entidades sin clasificar: {resultado.entidades_retenidas}")
```

```
125 passed in 36.62s
```

Verde en `test_bdd_unidad_5.py` y en `test_entidades.py`. La restricción 6 dice
*«Toda cifra publicada lleva su denominador y el nombre de su población»*, el
escenario se llama por ella, y una cifra publicada sin ninguna de las dos cosas
pasa. No es hipotético: la propia línea de reparto que ya imprime `_informar`
(`"1925 concesiones vigentes; entidades: 1 nuevas, …"`) está compuesta
íntegramente de cifras sueltas y es la que el paso deja fuera por construcción.

**Lo que habría hecho falta:** decidir explícitamente qué línea es reparto y
cuál es cifra publicada —y exigirlo en las dos direcciones—, o exigir que
**toda** línea de la salida que contenga un número case con una de dos formas
declaradas. Lo que no puede quedarse es que el criterio dependa de la sangría.
~~~~~

## m-2 (revisión de dientes)

Cited by: `tests/db/test_entidades.py:1255`.

Source lines 300–329:

~~~~~text
### m-2. El espía de sentencias clasifica por la primera palabra: un `DELETE` que no empiece por `DELETE` no lo ve

`_EspiaSQL.de_tipo` (`tests/test_bdd_unidad_5.py:256-257`) y su gemelo de
`tests/test_entidades.py:789-793` hacen
`s.lstrip().upper().startswith(("DELETE", "TRUNCATE"))`.

*Mutación **A7**, auditoría del arnés: dos `DELETE` de verdad, con `WHERE
false` para que **sólo el espía** pueda verlos.*

```python
cur.execute("-- limpieza\nDELETE FROM entidad_nombre WHERE false")
cur.execute(
    "WITH borradas AS ("
    "  DELETE FROM entidad_nombre WHERE false RETURNING id"
    ") SELECT count(*) FROM borradas"
)
```

```
125 passed in 37.51s
```

Las dos sentencias llegan a Postgres y el escenario *«no DELETE and no TRUNCATE
reached the base»* sigue verde: «ningún DELETE» es una propiedad del espía, no
de la proyección. **Defensa en profundidad, dicha para no exagerar el
hallazgo:** la variante dañina —sustituir el upsert por borrar-y-reinsertar
dentro de un CTE, mutación **A7b**— sí cae, con 21 tests rojos, porque los
tests de contenido la ven. Lo que queda descubierto es justo el caso para el
que el escenario existe: el borrado cuyo contenido resultante es
indistinguible.
~~~~~

## m-3 (revisión de dientes)

Cited by: `tests/apoyo/migracion_texto.py:58`, `tests/dominio/test_mascara.py:193`, `tests/dominio/test_nif.py:425`, `tests/dominio/test_nif.py:433`.

Source lines 331–353:

~~~~~text
### m-3. Si la migración se renombra, cinco tests de atadura dejan de vigilar sin un solo rojo

`tests/test_nif.py:446-449` cuelga un `@pytest.mark.skipif(ruta(_MIGRACION_ENTIDADES) is None)`
de toda la clase `TestElPatronDeLaMigracionNoSeMueveSinElCodigo`;
`tests/test_mascara.py:168-170` hace lo mismo con un `pytest.skip` por
parámetro. Son los tests que atan `boe_agent.nif` y `boe_agent.mascara` al
texto del esquema — precisamente los que existen porque *«una CHECK y su
constante se separan el día que alguien toque una de las dos»*.

*Mutación **A21**: la migración se supersede por un `0009` y la constante no se
mueve con ella.*

```
................................................................ssss.    [100%]
65 passed, 4 skipped in 0.04s
```

*Mutación **A22**, lo mismo en `test_mascara.py`:* `25 passed, 1 skipped`. El
barrido de completitud (`test_ninguna_check_de_mascara_del_esquema_se_queda_fuera_de_la_lista`)
no lo tapa: compara **nombres** de restricción, y los nombres siguen estando.

Código de salida 0 en los dos casos. Un `skip` es un test que dejó de vigilar y
no lo dice en la línea de resumen que nadie lee.
~~~~~

## m-5 (revisión de dientes)

Cited by: `tests/db/test_entidades_esquema.py:1260`.

Source lines 379–400:

~~~~~text
### m-5. El escáner de triggers y reglas no tiene control positivo propio

`tests/test_entidades_esquema.py::TestNadaReescribeLoQueSeEscribe`. Su docstring
cuenta que un `BEFORE INSERT` de once líneas se coló con la tanda en 122
verdes, y la red que se añadió para eso es `_triggers_de` / `_reglas_de`. Nada
en la tanda comprueba que esas dos consultas **puedan ver** un trigger o una
regla: si `to_regclass` devolviera NULL o `tgisinternal` se leyera al revés,
los cuatro tests pasarían vacíos. El espía SQL, al lado, sí lleva su canario
(`assert espia.de_tipo("INSERT") != []`).

*Mutación **A18**, que es el canario que falta: se mete en `0008` el trigger
exacto que la re-revisión midió colándose.*

```
E         'entidad_normaliza_nif'
tests/test_entidades_esquema.py:1554: AssertionError
FAILED tests/test_entidades_esquema.py::TestNadaReescribeLoQueSeEscribe::test_ningun_trigger_se_interpone[entidad]
1 failed, 129 passed in 18.93s
```

**El escáner funciona** — lo he comprobado, no lo doy por bueno. Lo que falta
es que eso esté en la tanda y no en este informe.
~~~~~

## m-6 (revisión de dientes)

Cited by: `tests/bdd/test_entidades.py:223`, `tests/bdd/test_entidades.py:898`.

Source lines 402–410:

~~~~~text
### m-6. Los `Then` de la relación de grafías comparan contra toda la tabla, no contra la entidad

`_la_relacion_de_grafias`, `_las_veces_cuadran`, `_el_resto_cuadra_con_la_tabla`
y `_el_cli_dejo_la_dimension` contrastan las grafías de **una** entidad contra
`_recuento_por_beneficiario(conn)`, que agrupa `concesion` entera sin filtrar
por NIF. Es correcto sobre `concesiones_nif_Q2866001G.json`, que trae un solo
NIF, y deja de serlo en silencio el día que alguien apunte esos pasos a una
población con dos. No es un defecto hoy; es una aserción cuya corrección
depende de una propiedad de la fixtura que no está escrita en el paso.
~~~~~

## m-7 (revisión de dientes)

Cited by: `tests/bdd/test_entidades.py:750`.

Source lines 412–419:

~~~~~text
### m-7. Un rechazo sin denominador revienta el paso en vez de fallarlo

Con la mutación **A9**, `_el_dinero_no_es_la_misma_cifra`
(`tests/test_bdd_unidad_5.py:766`) muere con
`TypeError: type NoneType doesn't define __round__ method` en vez de con su
aserción. El rojo llega, que es lo que importa, pero llega sin decir qué
propiedad se incumplió — y `Cuota.porcentaje` devuelve `None` **por diseño**,
así que ese `None` es un valor esperable del dominio y no un accidente.
~~~~~
