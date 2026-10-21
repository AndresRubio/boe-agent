"""Punto de entrada para recomputar la dimensión de entidades.

    python -m boe_agent.comandos.entidades

Capa `comandos/`: abre la conexión, aplica migraciones, conduce la proyección
e imprime. No sabe nada del esquema; `db/entidades.py` no sabe nada de quién
abre la conexión ni de si alguien va a mostrar el resultado.

Invariantes:
- La proyección es de toda la tabla vigente: este comando no toma ventana.
- Toda cifra impresa sale con su denominador y el nombre de su población.

Spec: `docs/superpowers/specs/storage/03-entidades.md`.
"""

from boe_agent.db.conexion import conectar
from boe_agent.db.entidades import ResultadoEntidades, proyectar_entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar


def _informar(resultado: ResultadoEntidades) -> None:
    """Imprime por pantalla el reparto y las ocho cuotas del resultado, cada
    una con su denominador y el nombre de su población. No devuelve nada, no
    toca la base y no sale a la red.

    Por qué: se imprime `numerador/denominador` y **después** el porcentaje,
    nunca el porcentaje solo. Un porcentaje suelto no dice sobre qué
    población se mide, y dos poblaciones distintas del mismo día dan cifras
    distintas que nadie puede distinguir al leerlas."""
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
        ("sin tipo de entidad", resultado.cuota_sin_clasificar),
        ("dinero sin tipo de entidad", resultado.cuota_dinero_sin_clasificar),
    ):
        porcentaje = (
            "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        )
        print(
            f"  {etiqueta}: {cuota.numerador}/{cuota.denominador} = "
            f"{porcentaje}  [{cuota.poblacion}]"
        )


def _main() -> None:
    """Aplica las migraciones pendientes, recomputa la dimensión entera contra
    la base configurada en `BOE_AGENT_DSN`, confirma e imprime el reparto.
    Cierra siempre la conexión. Un script, no un CLI: sin argparse y sin
    opciones, y sin rango de fechas porque la proyección es de toda la tabla
    vigente.

    Transacción: **dos**, no una. `migraciones.aplicar` commitea por dentro;
    la de la proyección es de este script, que la confirma aquí.

    Por qué el orden es ése: una migración confirmada antes de una proyección
    fallida deja el esquema puesto y la dimensión intacta."""
    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        resultado = proyectar_entidades(conn)
        conn.commit()
        _informar(resultado)
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("entidades", _main)
