"""Punto de entrada para recomputar la dimensión de convocantes.

    python -m boe_agent.comandos.convocantes

Invariantes:
- La proyección es de toda la tabla vigente: este comando no toma ventana.
- Toda cifra impresa sale con su denominador y el nombre de su población.

Spec: `docs/superpowers/specs/storage/01-model.md`.
"""

from boe_agent.db.convocantes import ResultadoConvocantes, proyectar_convocantes
from boe_agent.db.escritura import abrir

USO = (
    "uso: python -m boe_agent.comandos.convocantes\n"
    "  (sin argumentos; aplica las migraciones pendientes y recalcula los convocantes en la base "
    "de BOE_AGENT_DSN)"
)


def _informar(resultado: ResultadoConvocantes) -> None:
    """Imprime el reparto y las cinco cuotas del resultado, cada una con su
    denominador y el nombre de su población, y bajo la última una línea por
    convocante escrito sin código por traer dos.

    Se imprime `numerador/denominador` y después el porcentaje, nunca el
    porcentaje solo: un porcentaje suelto no dice sobre qué población se
    mide, y dos poblaciones distintas del mismo día dan cifras distintas que
    nadie puede distinguir al leerlas."""
    print(
        f"{resultado.concesiones_vigentes} concesiones vigentes; "
        f"convocantes: {resultado.convocantes_vigentes} vigentes, "
        f"{resultado.convocantes_nuevos} nuevos, "
        f"{resultado.convocantes_actualizados} actualizados, "
        f"{resultado.convocantes_retenidos_a_cero} retenidos a cero; "
        f"grafías: {resultado.grafias_nuevas} nuevas, "
        f"{resultado.grafias_actualizadas} actualizadas, "
        f"{resultado.grafias_retenidas_a_cero} retenidas a cero; "
        f"{resultado.niveles1_distintos} primeros niveles distintos"
    )
    for etiqueta, cuota in (
        ("cobertura", resultado.cuota_cobertura),
        ("con código INVENTE", resultado.cuota_con_codigo_invente),
        ("con varias grafías", resultado.cuota_con_varias_grafias),
        ("recuentos conservados", resultado.cuota_recuentos_conservados),
        ("con dos códigos INVENTE, escritos sin código", resultado.cuota_incoherentes),
    ):
        porcentaje = (
            "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        )
        print(
            f"  {etiqueta}: {cuota.numerador}/{cuota.denominador} = "
            f"{porcentaje}  [{cuota.poblacion}]"
        )
    for niveles, codigos in resultado.incoherentes:
        print(f"    {niveles}: {', '.join(codigos)} -> escrito sin código INVENTE")


def _main() -> None:
    """Aplica las migraciones pendientes, recomputa la dimensión entera contra
    la base de `BOE_AGENT_DSN`, confirma e imprime el reparto. Antes de aplicar
    toma el cerrojo de corrida; si otra corrida lo tiene, el comando sale con 3
    (`registro.correr`).

    Transacción: dos. `escritura.abrir` confirma por dentro; la de la
    proyección es de este script, que la confirma aquí.

    El orden importa: una migración confirmada antes de una proyección fallida
    deja el esquema puesto y la dimensión intacta."""
    conn = abrir()
    try:
        resultado = proyectar_convocantes(conn)
        conn.commit()
        _informar(resultado)
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("convocantes", _main, uso=USO, sin_argumentos=True)
