"""La línea de frescura de `/` y `/cobertura` (T2c, diseño §12.4).

Capa `web/`, pura: recibe lo que leyó `db.corridas.ultima_corrida` y devuelve
el texto. No juzga cuánto hace de la corrida: una tubería parada se ve como
una fecha vieja.
"""

from boe_agent.db import corridas
from boe_agent.dominio.calendario import ZONA_DE_MADRID

TEXTO_DEL_RESULTADO = {
    corridas.AL_DIA: "al día",
    corridas.INCOMPLETA: "incompleta",
    corridas.FALLIDA: "fallida",
    corridas.PARADA_DURA: "parada por un dato incoherente",
    corridas.RECHAZADA: "rechazada",
}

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
        resto = f"Datos al día hasta el {estado.al_dia_hasta.isoformat()}."
    return (f"Última corrida de la tubería: {cuando} (hora de Madrid), "
            f"{TEXTO_DEL_RESULTADO[estado.resultado]}. {resto}")
