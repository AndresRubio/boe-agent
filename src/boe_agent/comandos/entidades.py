"""Punto de entrada de la unidad 5: recomputar la dimensión de entidades.

    python -m boe_agent.comandos.entidades

Vivía dentro de `boe_agent.db.entidades` por el mismo motivo -- y con el
mismo efecto -- que el de la unidad 1: era el único sitio desde el que ese
módulo de almacén importaba `conexion` y `migraciones`, y sacarlo de ahí
deja a `db/entidades.py` sin saber quién abre la conexión ni quién decide
cuándo se aplican migraciones. Mismo comando y mismo comportamiento.

`_informar` viene con él porque imprime, y quien imprime es el comando:
`proyectar_entidades` devuelve un `ResultadoEntidades` y no sabe si alguien
lo va a mostrar por pantalla, meterlo en un informe o descartarlo.
"""

from boe_agent.db.conexion import conectar
from boe_agent.db.entidades import ResultadoEntidades, proyectar_entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar


def _informar(resultado: ResultadoEntidades) -> None:
    """El reparto y sus cuotas -- las **seis** que imprime el bucle de
    abajo --, cada una con su denominador y el nombre de su población.
    (Decía "las tres cuotas" hasta la revisión de rama M-8, 2026-09-13.)

    Se imprimen `numerador/denominador` y **después** el porcentaje, en ese
    orden y nunca el porcentaje solo: `_constraints.md` 6 lo exige, y el
    motivo tiene nombre propio en este proyecto -- "84,2 %" le costó a una
    sesión anterior una decisión equivocada porque nadie podía ver que el
    denominador era el día entero y no las organizaciones."""
    print(
        f"{resultado.concesiones_vigentes} concesiones vigentes; "
        f"entidades: {resultado.entidades_nuevas} nuevas, "
        f"{resultado.entidades_actualizadas} actualizadas, "
        f"{resultado.entidades_promovidas} promovidas, "
        f"{resultado.entidades_liberadas} liberadas, "
        f"{resultado.entidades_retenidas} retenidas, "
        f"{resultado.entidades_hundidas} hundidas; "
        f"grafías: {resultado.grafias_nuevas} nuevas, "
        f"{resultado.grafias_actualizadas} actualizadas, "
        f"{resultado.grafias_retenidas_a_cero} retenidas a cero, "
        f"{resultado.grafias_inretenibles} inretenibles"
    )
    for etiqueta, cuota in (
        ("recuentos conservados", resultado.cuota_recuentos_conservados),
        ("peor hundimiento", resultado.peor_hundimiento),
        ("no atribuidos", resultado.cuota_no_atribuidos),
        ("dinero no atribuido", resultado.cuota_dinero_no_atribuido),
        ("NIF sin forma jurídica", resultado.cuota_nif_sin_forma_juridica),
        ("UTEs", resultado.cuota_utes),
    ):
        porcentaje = (
            "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        )
        print(
            f"  {etiqueta}: {cuota.numerador}/{cuota.denominador} = "
            f"{porcentaje}  [{cuota.poblacion}]"
        )


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y recomputa la
    dimensión entera contra la base configurada en `BOE_AGENT_DSN`. Un
    script, no un CLI: sin argparse y sin opciones, igual que
    `taxonomias._main`.

        python -m boe_agent.comandos.entidades

    No toma rango de fechas, y eso es la API haciéndose visible: la
    proyección es de toda la tabla vigente, no de una ventana.

    **Son dos transacciones, no una** (revisión de costuras, m-6): la
    versión anterior de este docstring decía "confirma aquí, una sola vez",
    y `migraciones.aplicar` comitea por dentro. El orden es el correcto y no
    hay nada a medias -- una migración confirmada antes de una proyección
    fallida deja el esquema puesto y la dimensión intacta, que es lo
    deseable --, pero la frase describía una atomicidad que no existe. Lo
    que sí es cierto y es lo que importa: **la transacción de la proyección
    es del llamante**, y en este camino el llamante es este script."""
    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        resultado = proyectar_entidades(conn)
        conn.commit()
        _informar(resultado)
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
