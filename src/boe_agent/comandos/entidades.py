"""Punto de entrada para recomputar la dimensión de entidades.

    python -m boe_agent.comandos.entidades

Invariantes:
- La proyección es de toda la tabla vigente: este comando no toma ventana.
- Toda cifra impresa sale con su denominador y el nombre de su población.

Spec: `docs/superpowers/specs/storage/03-entidades.md`.
"""

from boe_agent.comandos.recomputo import recomputar  # el `_main` común de los recomputos
from boe_agent.db.entidades import ResultadoEntidades, proyectar_entidades

USO = (
    "uso: python -m boe_agent.comandos.entidades\n"
    "  (sin argumentos; aplica las migraciones pendientes y recalcula los beneficiarios en la base "
    "de BOE_AGENT_DSN)"
)


def _informar(resultado: ResultadoEntidades) -> None:
    """Imprime el reparto y las ocho cuotas del resultado, cada una con su
    denominador y el nombre de su población.

    Se imprime `numerador/denominador` y después el porcentaje, nunca el
    porcentaje solo: un porcentaje suelto no dice sobre qué población se
    mide, y dos poblaciones distintas del mismo día dan cifras distintas que
    nadie puede distinguir al leerlas."""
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
    recomputar(proyectar_entidades, _informar)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("entidades", _main, uso=USO, sin_argumentos=True)
