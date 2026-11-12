"""Punto de entrada para recomputar la dimensión de compradores del BOE.

    python -m boe_agent.comandos.organos

Capa `comandos/`: abre la conexión, aplica migraciones, conduce la
proyección e imprime. No sabe nada del esquema; `db/organos.py` no sabe
nada de quién abre la conexión ni de si alguien va a mostrar el resultado.

Invariantes:
- La proyección es de toda la tabla vigente: este comando no toma ventana.
- Toda cifra impresa sale con su denominador y el nombre de su población.

Spec: `docs/superpowers/specs/2026-09-22-unidad-s7-organo-design.md`.
"""

from boe_agent.db.escritura import abrir
from boe_agent.db.organos import ResultadoOrganos, proyectar_organos


def _informar(resultado: ResultadoOrganos) -> None:
    """Imprime por pantalla el reparto y las nueve cuotas del resultado,
    cada una con su denominador y el nombre de su población, y bajo la
    última una línea por órgano con varios departamentos y otra por órgano
    escrito sin mapear por llevar a dominios distintos. No devuelve nada, no
    toca la base y no sale a la red.

    Por qué: se imprime `numerador/denominador` y **después** el
    porcentaje, nunca el porcentaje solo. Un porcentaje suelto no dice
    sobre qué población se mide, y dos poblaciones distintas del mismo día
    dan cifras distintas que nadie puede distinguir al leerlas."""
    print(
        f"{resultado.contratos_vigentes} contratos vigentes; "
        f"órganos: {resultado.organos_vigentes} vigentes, "
        f"{resultado.organos_nuevos} nuevos, "
        f"{resultado.organos_actualizados} actualizados, "
        f"{resultado.organos_retenidos_a_cero} retenidos a cero; "
        f"grafías: {resultado.grafias_nuevas} nuevas, "
        f"{resultado.grafias_actualizadas} actualizadas, "
        f"{resultado.grafias_retenidas_a_cero} retenidas a cero"
    )
    for etiqueta, cuota in (
        ("cobertura", resultado.cuota_cobertura),
        ("contratos con órgano", resultado.cuota_contratos_con_organo),
        ("con NIF válido", resultado.cuota_nif_valido),
        ("con dominio", resultado.cuota_con_dominio),
        ("con varias grafías", resultado.cuota_con_varias_grafias),
        ("retenidos a cero", resultado.cuota_retenidos_a_cero),
        ("dominios distintos", resultado.cuota_dominios_distintos),
        ("con varios departamentos del mismo dominio",
         resultado.cuota_varios_departamentos),
        ("con códigos de dominios distintos, escritos sin mapear",
         resultado.cuota_incoherentes),
    ):
        porcentaje = (
            "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        )
        print(
            f"  {etiqueta}: {cuota.numerador}/{cuota.denominador} = "
            f"{porcentaje}  [{cuota.poblacion}]"
        )
    for nif, codigos, dominio in resultado.organos_con_varios_departamentos:
        print(
            f"    {nif}: {', '.join(codigos)} -> departamento vacío, "
            f"dominio {dominio}"
        )
    for nif, codigos in resultado.incoherentes:
        print(f"    {nif}: {', '.join(codigos)} -> dominios distintos, escrito sin mapear")


def _main() -> None:
    """Aplica las migraciones pendientes, recomputa la dimensión entera
    contra la base configurada en `BOE_AGENT_DSN`, confirma e imprime el
    reparto. Cierra siempre la conexión. Un script, no un CLI: sin argparse
    y sin opciones, y sin rango de fechas porque la proyección es de toda
    la tabla vigente. Antes de aplicar toma el cerrojo de corrida; si otra
    corrida lo tiene, el comando sale con 3 (`registro.correr`).

    Transacción: **dos**, no una. `escritura.abrir` commitea por
    dentro; la de la proyección es de este script, que la confirma aquí.

    Por qué el orden es ése: una migración confirmada antes de una
    proyección fallida deja el esquema puesto y la dimensión intacta."""
    conn = abrir()
    try:
        resultado = proyectar_organos(conn)
        conn.commit()
        _informar(resultado)
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("organos", _main)
