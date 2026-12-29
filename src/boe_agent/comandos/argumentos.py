"""Las fechas que un comando recibe, leídas antes de conectar.

Un comando que escribe aplica las migraciones pendientes al abrir la base, y
eso no se deshace: una fecha imposible o un rango al revés acaban aquí, en un
`SystemExit` con el motivo y el uso del comando.

No es un punto de entrada: lo usan los `_main` de los comandos que piden días.
"""

from datetime import date

from boe_agent.dominio.calendario import dias_del_rango


def leer_dia(texto: str, uso: str) -> date:
    """El día ISO de `texto`. Lanza `SystemExit` con el motivo y `uso` si no lo es."""
    try:
        return date.fromisoformat(texto)
    except ValueError as exc:
        raise SystemExit(f"{exc}\n{uso}") from exc


def leer_rango(desde: str, hasta: str, uso: str) -> tuple[date, date]:
    """Los dos extremos del rango. Lanza `SystemExit` con el motivo y `uso` si
    alguno no es un día o si van al revés, que lo decide `dias_del_rango`."""
    extremos = leer_dia(desde, uso), leer_dia(hasta, uso)
    try:
        dias_del_rango(*extremos)
    except ValueError as exc:
        raise SystemExit(f"{exc}\n{uso}") from exc
    return extremos
