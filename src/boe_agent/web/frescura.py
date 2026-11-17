"""La línea de frescura de `/` y `/cobertura`.

Capa `web/`, pura: recibe lo que leyó `db.corridas.ultima_corrida` y devuelve
el texto. Juzga una cosa: si los datos van más atrasados de lo que deja la
corrida diaria (`ATRASO_TOLERADO`), y entonces lo dice con los días que van.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md` §12.4.
"""

from boe_agent.db import corridas
from boe_agent.dominio.calendario import ZONA_DE_MADRID, hoy_en_madrid

TEXTO_DEL_RESULTADO = {
    corridas.AL_DIA: "al día",
    corridas.INCOMPLETA: "incompleta",
    corridas.FALLIDA: "fallida",
    corridas.PARADA_DURA: "parada por un dato incoherente",
    corridas.RECHAZADA: "rechazada",
}

# Días de atraso que no se avisan. Tras la corrida de las 09:00 los datos llegan hasta
# ayer (un día de atraso) y antes de ella hasta anteayer (dos): más de dos días es que
# la corrida diaria dejó de llegar.
ATRASO_TOLERADO = 2

_A_MANO = "Esta copia no registra ninguna corrida de la tubería: sus datos se cargaron a mano."
_SIN_PERMISO = "Esta copia no deja a la web leer sus corridas."


def linea(estado: corridas.UltimaCorrida | corridas.SinCorridas) -> str:
    """El texto de la línea de frescura para lo que la copia deja ver de sus corridas."""
    if isinstance(estado, corridas.SinCorridas):
        return _SIN_PERMISO if estado.motivo == corridas.SIN_PERMISO else _A_MANO
    cuando = estado.acabada_en.astimezone(ZONA_DE_MADRID).strftime("%Y-%m-%d %H:%M")
    if estado.al_dia_hasta is None:
        resto = "Ninguna corrida ha quedado al día todavía."
    else:
        # Con el día de Madrid de `leida_en`, el reloj de la base: el mismo que escribió la fila.
        dias = (hoy_en_madrid(estado.leida_en) - estado.al_dia_hasta).days
        fecha = estado.al_dia_hasta.isoformat()
        if dias > ATRASO_TOLERADO:
            resto = (f"Datos al día hasta el {fecha}, hace {dias} días: "
                     "más atrasados de lo que deja la corrida diaria.")
        else:
            resto = f"Datos al día hasta el {fecha}."
    return (f"Última corrida de la tubería: {cuando} (hora de Madrid), "
            f"{TEXTO_DEL_RESULTADO[estado.resultado]}. {resto}")
