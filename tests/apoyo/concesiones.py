"""De una fixture de BDNS a filas de `concesion`, sin pasar por el conductor.

`sembrar` escribe la tabla directamente: pasar por
`concesiones_versionadas.guardar_concesiones` obligaría a trocear cada fixture
en ventanas de un día. Lo que sí se conserva es el parser real, así que
`nif_beneficiario` y `ayuda_equivalente` son los que extrae el código de
producción."""

import json
from pathlib import Path
from typing import Any

from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    indice_de_instrumentos,
    parsear,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: Las fixtures de concesiones, por su nombre, para que una renombrada rompa
#: aquí y no desaparezca en silencio.
F_CRUZ_ROJA = "concesiones_nif_Q2866001G.json"
F_UTE = "concesiones_nif_U02560001.json"
F_DIA_SIN_NIF = "organizaciones_2025-11-20.json"

COLUMNAS = list(Concesion._fields) + ["source_url", "parser_version"]


def cargar(nombre: str) -> Any:
    """El JSON de la fixture `nombre`: un objeto o, como `instrumentos.json`,
    una lista; cada llamante sabe cuál lee. Recién leído en cada llamada, así
    que se puede mutar."""
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


INSTRUMENTOS = indice_de_instrumentos(
    [(t["id"], t["descripcion"]) for t in cargar("instrumentos.json")]
)


def parsear_todos(registros: list[dict]) -> list[Concesion]:
    """Las `Concesion` de `registros`, por el parser real. Exige que todas
    parseen: si alguna cayera en cuarentena, la población de la prueba sería
    más pequeña que la declarada sin que nada lo dijera."""
    concesiones = []
    for registro in registros:
        resultado = parsear(registro, instrumentos=INSTRUMENTOS)
        assert isinstance(resultado, Concesion), resultado
        concesiones.append(resultado)
    return concesiones


def concesiones_de(nombre: str) -> list[Concesion]:
    """Las `Concesion` de la fixture `nombre` (`parsear_todos`)."""
    return parsear_todos(cargar(nombre)["registros"])


def sembrar(
    conn, concesiones: list[Concesion], *, source_url: str = "https://fixture/concesiones"
) -> None:
    """Escribe versiones vigentes de `concesion` directamente. No confirma."""
    marcadores = ", ".join(f"%({c})s" for c in COLUMNAS)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(COLUMNAS)}) VALUES ({marcadores})",
            [
                {**c._asdict(), "source_url": source_url, "parser_version": PARSER_VERSION}
                for c in concesiones
            ],
        )


def enterrar_donde(conn, tabla: str, condicion: str, parametros=()) -> int:
    """Pone lápida a las versiones vigentes de `tabla` que cumplen `condicion`
    y devuelve cuántas: lo que hace el almacén cuando la fuente deja de
    publicar un registro. No confirma."""
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {tabla} SET valid_to = now() WHERE valid_to IS NULL AND {condicion}",
            parametros,
        )
        return cur.rowcount


def enterrar(conn, ids) -> int:
    """`enterrar_donde` para esos `id` de `concesion`."""
    return enterrar_donde(conn, "concesion", "id = ANY(%s)", (list(ids),))
