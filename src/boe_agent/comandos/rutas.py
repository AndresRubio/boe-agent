"""Punto de entrada que clasifica la ruta de concesión de cada convocatoria (P5b).

    python -m boe_agent.comandos.rutas

Capa `comandos/`: abre la conexión, aplica las migraciones pendientes,
conduce `db.rutas.clasificar_rutas`, confirma e imprime. Lee los títulos de
`concesion` y escribe `ruta_convocatoria`; **no hace ninguna petición**.

Invariantes:
- No imprime ningún reparto por clase ni ningún porcentaje: la horquilla es
  de `comandos/metricas.py`, al lado de su error medido, y una cuota suelta
  aquí sería la cifra única que el dueño descartó (PROGRESS §35, decisión 2).
- Correrlo dos veces seguidas no escribe nada la segunda vez.

Spec: `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md` (DP5b-6).
"""

from boe_agent.db.escritura import abrir
from boe_agent.db.rutas import ResultadoRutas, clasificar_rutas


def _informar(resultado: ResultadoRutas) -> None:
    """Imprime lo que hizo la pasada: cuántas convocatorias, cuántas filas
    nuevas, cambiadas, sin cambios y retenidas, y el par de las que tienen
    más de un título vigente. No toca la base y no sale a la red."""
    varios = resultado.con_varios_titulos
    print(
        f"{resultado.version}: {resultado.convocatorias_vigentes} convocatorias con"
        f" concesiones vigentes; {resultado.nuevas} nuevas, {resultado.cambiadas} cambiadas,"
        f" {resultado.sin_cambios} sin cambios; {resultado.retenidas} filas retenidas sin"
        " concesiones vigentes"
    )
    print(
        f"  con más de un título vigente: {varios.numerador}/{varios.denominador}"
        f"  [{varios.poblacion}]"
    )
    print("  la horquilla y su error medido: python -m boe_agent.comandos.metricas")


def _main() -> None:
    """Aplica las migraciones pendientes, clasifica contra la base de
    `BOE_AGENT_DSN`, confirma e imprime. Cierra siempre la conexión. Antes de
    aplicar toma el cerrojo de corrida; si otra corrida lo tiene, el comando
    sale con 3 (`registro.correr`).

    Transacción: dos, como `comandos/convocantes.py`. `escritura.abrir`
    confirma por dentro; la de la clasificación la confirma este script.

    Por qué aplica migraciones: escribe en `ruta_convocatoria`, que es de
    `0027`. Correrlo contra la base de desarrollo congela esa migración, y
    por eso es decisión del dueño, no de quien construye."""
    conn = abrir()
    try:
        resultado = clasificar_rutas(conn)
        conn.commit()
        _informar(resultado)
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("rutas", _main)
