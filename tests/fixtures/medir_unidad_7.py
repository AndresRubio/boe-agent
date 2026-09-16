"""Las tres medidas que el diseño de la unidad 7 exige antes de congelar el DDL.

    uv run python -m tests.fixtures.medir_unidad_7

**No es un test y no corre en CI**: sale a la red. Tres peticiones, que es el
presupuesto que el propietario autorizó para esto el 2026-09-16.

Se invoca con `-m` y no como fichero suelto por lo mismo que los otros dos
scripts de captura: un fichero suelto mete su propio directorio en `sys.path`
y reabre la puerta al import por azar que `tests/fixtures/__init__.py` cerró.

## La cabecera bajo la que se mide

`red/cliente.py` manda `Accept: application/json` para todo, y el endpoint de
anuncios sirve `application/xml`. BOE contesta 200 igualmente, y **así se
midió el §1**. Decisión del propietario del 2026-09-16: se queda como está, y
queda escrito que los 200 se obtuvieron pidiendo JSON. Cambiar la cabecera
habría invalidado todo lo medido antes, porque una petición distinta es un
experimento distinto.
"""

import json
from datetime import date

from boe_agent.fuentes import boe
from boe_agent.red.cliente import Cliente

#: El anuncio del 2025-03-12 sobre el que se midió el §1.
ANUNCIO_DE_REFERENCIA = "BOE-B-2025-8957"

#: Viernes, y festivo (Asunción). El candidato a día ligero: si algún día
#: colapsa `departamento` o `seccion` a objeto suelto, es uno así.
DIA_LIGERO = date(2025, 8, 15)


def estabilidad_de_bytes(cliente: Cliente) -> None:
    """¿El mismo documento traído dos veces es idéntico byte a byte?

    El criterio "reejecutar no escribe nada" lo da por hecho y **nadie lo
    midió**. Contra un transporte simulado los bytes son estables por
    construcción, así que el test pasa mientras la propiedad viva falla: si
    BOE reserializa el XML en cada petición --otro orden de atributos, otro
    espaciado-- el hash cambia sin que el documento cambie, y cada reejecución
    añadiría una observación falsa de "modificado".
    """
    url = boe.url_anuncio(ANUNCIO_DE_REFERENCIA)
    a = cliente.get_texto(url)
    b = cliente.get_texto(url)
    print(f"[1-2] {ANUNCIO_DE_REFERENCIA} traído dos veces:")
    print(f"      idéntico={a == b}  len={len(a)}/{len(b)}")
    if a != b:
        i = next(j for j, (x, y) in enumerate(zip(a, b)) if x != y)
        print(f"      primera divergencia en el carácter {i}:")
        print(f"        a: {a[max(0, i-40):i+40]!r}")
        print(f"        b: {b[max(0, i-40):i+40]!r}")


def dia_ligero(cliente: Cliente, dia: date) -> None:
    """¿`departamento` o `seccion` colapsan a objeto suelto en un día ligero?

    El §1.1 midió el artefacto del serializador sólo sobre `item`, en dos
    miércoles con 14 y 15 departamentos. La normalización se aplica a los tres
    niveles porque es una propiedad del serializador y no de `item`; esto es
    lo único que podría falsificarlo.
    """
    texto = cliente.get_texto(boe.url_sumario(dia))
    sumario = json.loads(texto)["data"]["sumario"]
    diario = sumario["diario"]
    print(f"[3] {dia.isoformat()} ({dia.strftime('%A')}):")
    print(f"      diario={type(diario).__name__}")
    d0 = diario[0] if isinstance(diario, list) else diario
    sec = d0["seccion"]
    print(f"      seccion={type(sec).__name__}"
          f" n={len(sec) if isinstance(sec, list) else 1}")
    codigos = [x.get("codigo") for x in (sec if isinstance(sec, list) else [sec])]
    print(f"      códigos={codigos}")
    for x in (sec if isinstance(sec, list) else [sec]):
        if x.get("codigo") != boe.SECCION_CONTRATACION:
            continue
        dep = x["departamento"]
        n_dep = len(dep) if isinstance(dep, list) else 1
        print(f"      5A departamento={type(dep).__name__} n={n_dep}")
        sueltos = sum(
            1 for d in (dep if isinstance(dep, list) else [dep])
            if not isinstance(d.get("item"), list)
        )
        print(f"      departamentos con `item` suelto: {sueltos}/{n_dep}")
        print(f"      identificadores 5A: {len(boe.identificadores_5a(json.loads(texto)))}")


if __name__ == "__main__":
    with Cliente() as cliente:
        estabilidad_de_bytes(cliente)
        dia_ligero(cliente, DIA_LIGERO)
