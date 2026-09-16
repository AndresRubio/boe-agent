"""Punto de entrada de la unidad 2: ingerir un día de BDNS en L0.

    python -m boe_agent.comandos.ingesta_de_un_dia 2026-09-03

Un día, no un rango: el barrido de varios es la unidad 3
(`comandos/barrido.py`). Vivía dentro de `boe_agent.db.paginas_redactadas`,
y era **el sexto** punto de entrada del proyecto -- el que no se movió con
los otros cinco cuando se creó este paquete, porque nadie lo contó. Sacarlo
deja a `db/paginas_redactadas.py` sin `conexion`, sin `migraciones` y sin
`sys`, que es lo que un módulo de almacén no tiene por qué saber: quién
abre la conexión y cuándo se aplican migraciones lo decide quien conduce.
"""

from datetime import date
import sys

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.paginas_redactadas import ingerir_dia
from boe_agent.red.cliente import Cliente


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes e ingiere un día
    en L0, contra la base configurada en BOE_AGENT_DSN.

    Un script, no un CLI: sin argparse, sin opciones. El día se pasa en ISO
    como único argumento, porque esta unidad ingiere un día y el barrido de
    varios es la unidad 3.
    """
    if len(sys.argv) != 2:
        raise SystemExit(
            "uso: python -m boe_agent.comandos.ingesta_de_un_dia AAAA-MM-DD"
        )
    dia = date.fromisoformat(sys.argv[1])

    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        with Cliente() as cliente:
            # Se informa de cada página según se confirma: si la descarga se
            # rompe a mitad, lo ya escrito es estado real y el operador tiene
            # que poder verlo sin consultar la base.
            resumen = ingerir_dia(
                conn,
                cliente,
                dia,
                al_completar=lambda pagina, estado: print(
                    f"página {pagina}: {estado}"
                ),
            )
            print(resumen)
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
