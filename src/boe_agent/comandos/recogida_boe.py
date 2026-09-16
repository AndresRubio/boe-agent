"""Recoge un día del BOE: sumario -> identificadores 5A -> un XML por
anuncio -> L0.

    python -m boe_agent.comandos.recogida_boe 2025-03-12

Aplica las migraciones pendientes antes de nada. Sale 0 si el día está
completo -- y un día sin edición y un día sin 5A están completos -- y 1 si
falta algún anuncio que el sumario declaró.

**Exporta `BOE_AGENT_DSN`**: el valor por defecto apunta al puerto 5432 y la
base de desarrollo escucha en el 5433.

## Tres desenlaces, y ninguno se lee como otro

- **sin edición**: domingo con 404. El día no publicó. La petición se hizo
  igual: la ausencia se observa, no se supone.
- **sin 5A**: el día publicó edición y esa edición no trae anuncios de
  contratación. Medido el 2025-01-01 -- miércoles corriente, secciones `1`,
  `2A`, `2B` y `3`. Es un día **completo con cero anuncios**.
- **incompleto**: el sumario declaró anuncios y alguno no está en disco.

Los dos primeros salen 0 y el tercero 1, pero eso no es lo que los separa:
son **hechos distintos sobre el día** y el operador que busque días sin
edición no puede encontrarse dentro un miércoles que sí publicó. De ahí dos
banderas en `Resultado` y dos frases distintas en la salida, no una.

## El orden de escritura

El sumario se guarda **antes** de recorrerlo, no después:

1. Se pide el sumario. Un 404 aquí sólo es ausencia esperada en domingo.
2. Se exige su identificador (`SumarioIlegible` si no lo declara): sin clave
   no hay nada bajo lo que guardarlo, así que este paso va antes de escribir.
3. **Se almacena.**
4. Se recorre la 5A. `SinSeccion5A` cierra el día como completo con cero
   anuncios; `SumarioIlegible` **no se captura** y aborta.
5. Se piden y se guardan los anuncios, un commit por documento.

Recorrer antes de escribir tiraría a la basura un sumario válido cada vez
que el día no trae 5A -- justo la evidencia de que ese día no tuvo nada que
contratar -- y dejaría el día sin describirse a sí mismo, que es lo contrario
de lo que el orden de escritura existe para conseguir.
"""

import json
import sys
from datetime import date
from typing import NamedTuple

from boe_agent.db import documentos_integros as docs
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes import boe
from boe_agent.red.cliente import AusenciaEsperada, Cliente


class Resultado(NamedTuple):
    """Lo que se sabe del día después de recogerlo.

    `sin_edicion` y `sin_5a` son **dos hechos distintos** y nunca son ciertos
    a la vez: el primero dice que el BOE no publicó, el segundo que publicó y
    no había contratación. Colapsarlos en una bandera es la conflación que
    `Seccion5AAusente` llevaba dentro antes de partirse en dos.
    """

    declarados: int
    almacenados: int
    faltan: list[str]
    sin_edicion: bool
    sin_5a: bool


def recoger_dia(conn, cliente: Cliente, dia: date) -> Resultado:
    ventana = dia.isoformat()

    # 1. El sumario. La petición se hace siempre: cerrar el día por
    #    calendario cumpliría "los domingos no dan error" sin preguntar, y no
    #    vería jamás una edición extraordinaria de domingo.
    try:
        texto, url = cliente.get_texto_con_url(boe.url_sumario(dia))
    except AusenciaEsperada:
        if boe.es_ausencia_de_edicion(dia):
            return Resultado(0, 0, [], sin_edicion=True, sin_5a=False)
        # Entre semana un 404 es una anomalía: una caída del BOE o una URL
        # mal montada. Ensanchar la ausencia esperada a cualquier 404
        # convertiría eso en un día vacío en silencio.
        raise

    sumario = json.loads(texto)

    # 2. Sin identificador no hay clave bajo la que archivar el sumario, así
    #    que `SumarioIlegible` aquí es fatal y correcto.
    identificador_sumario = boe.identificador_del_sumario(sumario)

    # 3. El sumario se escribe ANTES de recorrerlo y antes que los anuncios:
    #    una caída a mitad deja un día que se describe a sí mismo -- el
    #    universo declarado está en disco y la diferencia de conjuntos dice
    #    exactamente qué falta --, y un día sin 5A conserva la prueba de que
    #    no tuvo nada que contratar.
    docs.guardar_documento(
        conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_SUMARIO,
        ventana=ventana, documento_id=identificador_sumario,
        contenido=texto, source_url=url,
    )

    # 4. El recorrido. `SinSeccion5A` es un día completo con cero anuncios;
    #    `SumarioIlegible` es una forma que no conocemos y **no se captura**:
    #    son hermanas y ninguna hereda de la otra precisamente para que este
    #    `except` no se lleve la otra por delante.
    try:
        declarados = boe.identificadores_5a(sumario)
    except boe.SinSeccion5A:
        return Resultado(0, 0, [], sin_edicion=False, sin_5a=True)

    # 5. Un commit por documento: una caída deja un día parcial que se
    #    completa al repetir, sin sostener una transacción a lo largo de
    #    cincuenta peticiones.
    for identificador in declarados:
        try:
            cuerpo, url_doc = cliente.get_texto_con_url(boe.url_anuncio(identificador))
        except AusenciaEsperada:
            # Un anuncio que el sumario declara y no está es un documento
            # que falta, nunca una ausencia esperada. Se anota y el día sale
            # incompleto; no se traga.
            continue
        boe.exigir_documento(cuerpo, identificador)
        docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana=ventana, documento_id=identificador,
            contenido=cuerpo, source_url=url_doc,
        )

    almacenados = docs.documentos_de(conn, ventana)
    faltan = [i for i in declarados if i not in almacenados]
    return Resultado(
        len(declarados), len(almacenados), faltan, sin_edicion=False, sin_5a=False
    )


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y recoge un día
    del BOE contra la base configurada en `BOE_AGENT_DSN`.

    Un script, no un CLI: sin argparse, sin opciones. El día se pasa en ISO
    como único argumento, y se valida **antes** de conectar.
    """
    if len(sys.argv) != 2:
        raise SystemExit(
            "uso: python -m boe_agent.comandos.recogida_boe AAAA-MM-DD"
            "  (exporta BOE_AGENT_DSN: el puerto por defecto es 5432 y la"
            " base de desarrollo escucha en 5433)"
        )
    dia = date.fromisoformat(sys.argv[1])

    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        with Cliente() as cliente:
            r = recoger_dia(conn, cliente, dia)
    finally:
        conn.close()

    if r.sin_edicion:
        # El BOE no publicó. No se nombra la 5A: no hay sección que echar en
        # falta en una edición que no existe.
        print(f"{dia}: sin edición (404 observado, no supuesto)")
        raise SystemExit(0)

    if r.sin_5a:
        # Publicó, y no había nada que contratar. El sumario queda en disco:
        # es la prueba del cero, y sin él el día no se describe a sí mismo.
        print(
            f"{dia}: edición publicada sin sección 5A: 0 anuncios de "
            f"contratación declarados (el sumario queda almacenado)"
        )
        raise SystemExit(0)

    print(f"{dia}: {r.almacenados} de {r.declarados} anuncios declarados almacenados")
    if r.faltan:
        # La cifra va con su denominador y con los nombres. Un recuento solo
        # deja al operador sin saber qué volver a pedir.
        print(
            f"faltan {len(r.faltan)} de {r.declarados}: {', '.join(r.faltan)}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    _main()
