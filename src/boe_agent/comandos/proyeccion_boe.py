"""El conductor de la unidad 8: L0 de documentos -> L1 de contratos.

    python -m boe_agent.comandos.proyeccion_boe 2025-03-12

**No sale a la red.** Lee lo que la unidad 7 almacenó en `l0_documentos` y
escribe en `contrato`. Reprocesar un día es gratis y no molesta a la fuente:
es la razón de que L0 exista.

## Qué cuenta como qué

Tres destinos, y ninguno se confunde con otro:

- **Formalización** -> uno o más contratos en L1.
- **Licitación** (y `Otros`) -> nada, y **no es un defecto**: convoca, no
  adjudica. 16 de los 47 anuncios medidos. Se cuenta aparte para que el
  operador vea que se miraron.
- **Adjudica y no se entiende** -> cuarentena, con las coordenadas de L0 para
  poder reprocesarla sin red.

## Una ventana vacía es un error

Proyectar un día que no se ha recogido devolvería ceros, y "ese día no tuvo
contratos" es una afirmación distinta de "ese día no se ha recogido". Es el
cuarto invariante del proyecto: un resultado vacío es un estado de error.
"""

from __future__ import annotations

import sys
from typing import NamedTuple

from boe_agent.db import contratos as db_contratos
from boe_agent.db import documentos_integros as docs
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.parseo import anuncios


class VentanaSinDocumentos(ErrorIngesta):
    """No hay nada de ese día en L0. Recógelo antes de proyectarlo."""


class Resultado(NamedTuple):
    ventana: str
    documentos: int
    formalizaciones: int
    sin_adjudicacion: int
    contratos: int
    sin_cambios: int
    cuarentenados: int


def proyectar_ventana(conn, ventana: str) -> Resultado:
    """Proyecta a L1 todos los anuncios de una ventana ya recogida."""
    filas = docs.anuncios_de(conn, ventana)
    if not filas:
        raise VentanaSinDocumentos(
            f"{ventana}: no hay anuncios en l0_documentos. "
            f"Recógelo primero con `recogida_boe {ventana}`."
        )

    formalizaciones = sin_adjudicacion = escritos = sin_cambios = cuarentenados = 0
    for documento_id, contenido, source_url, fetched_at in filas:
        try:
            salida = anuncios.parsear(contenido, documento_id)
        except anuncios.NoEsUnaFormalizacion:
            sin_adjudicacion += 1
            continue

        formalizaciones += 1
        if isinstance(salida, anuncios.ContratoEnCuarentena):
            db_contratos.poner_en_cuarentena(
                conn, salida, fuente=docs.FUENTE_BOE,
                endpoint=docs.ENDPOINT_ANUNCIO, ventana=ventana,
                fetched_at=fetched_at,
            )
            cuarentenados += 1
            continue

        for contrato in salida:
            estado = db_contratos.guardar_contrato(
                conn, contrato, source_url=source_url
            )
            escritos += 1
            if estado == "sin_cambios":
                sin_cambios += 1

    return Resultado(
        ventana, len(filas), formalizaciones, sin_adjudicacion,
        escritos, sin_cambios, cuarentenados,
    )


def _main() -> None:
    if len(sys.argv) != 2:
        print("uso: python -m boe_agent.comandos.proyeccion_boe AAAA-MM-DD",
              file=sys.stderr)
        raise SystemExit(2)
    ventana = sys.argv[1]

    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        r = proyectar_ventana(conn, ventana)
        # Se leen **antes** de cerrar. La primera versión las leía después,
        # dentro del `if` de abajo, y reventaba con "the connection is closed"
        # -- pero sólo cuando había cuarentenas, que es el camino que un día
        # en verde no recorre nunca. Lo destapó escribir el primer test de
        # `_main`, no leer el código.
        pendientes = db_contratos.cuarentena_pendiente(conn, ventana) if r.cuarentenados else []
    finally:
        conn.close()

    print(
        f"{r.ventana}: {r.documentos} anuncios leídos de L0 -> "
        f"{r.formalizaciones} formalizaciones, {r.sin_adjudicacion} sin adjudicación"
    )
    print(
        f"{r.ventana}: {r.contratos} contratos proyectados "
        f"({r.sin_cambios} sin cambios)"
    )
    if r.cuarentenados:
        # Nombrados, no contados: un número suelto no dice cuál mirar.
        print(
            f"{r.ventana}: {r.cuarentenados} de {r.formalizaciones} "
            f"formalizaciones en cuarentena", file=sys.stderr,
        )
        for documento_id, invariante, detalle in pendientes:
            print(f"  {documento_id}: {invariante} -- {detalle}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    _main()
