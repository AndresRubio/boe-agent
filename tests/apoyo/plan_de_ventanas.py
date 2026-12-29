"""Un `proyectar` con población de rango y sin Postgres, para probar cómo acumula
el conductor, cuándo para y qué dice haber hecho."""

import ast
from datetime import date

import pytest

from boe_agent.comandos import proyeccion
from boe_agent.comandos.proyeccion import ResultadoVentana


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


def plan_de_ventanas(monkeypatch, plan):
    """Sustituye `proyectar_ventana` por un plan `ventana -> (leidos,
    cuarentenados)` (o una excepción que lanzar), y devuelve la lista de
    ventanas que el conductor llega a **intentar**.

    Es la única forma de meterle a `proyectar` población de RANGO de
    verdad -- cientos de ventanas, con los tamaños medidos -- sin pedirle
    a Postgres 365 días de mega-día. Lo que se prueba aquí es el
    conductor: cómo acumula, cuándo para y qué dice haber hecho; lo que
    se prueba contra la base, con las 2.739 organizaciones reales del
    2025-11-20, está más abajo."""
    intentadas: list[str] = []

    def falso_proyectar_ventana(conn, *, ventana):
        intentadas.append(ventana)
        efecto = plan(ventana)
        if isinstance(efecto, Exception):
            raise efecto
        leidos, cuarentenados = efecto
        return ResultadoVentana(
            ventana=ventana,
            leidos=leidos,
            nuevas=leidos - cuarentenados,
            sin_cambios=0,
            corregidas=0,
            reparseadas=0,
            desplazadas=0,
            lapidas=0,
            cuarentenados=cuarentenados,
            reabiertas=0,
            sustituidas=0,
        )

    monkeypatch.setattr(proyeccion, "proyectar_ventana", falso_proyectar_ventana)
    return intentadas


def parte_impreso(salida: str, rotulo: str) -> dict:
    """El parte que `_main` imprime, leído como diccionario. Que se pueda
    leer así es la mitad del asunto: `excedida.resumen = None` imprime la
    palabra `None` y aquí no hay nada que leer."""
    lineas = [linea for linea in salida.splitlines() if linea.startswith(rotulo)]
    assert len(lineas) == 1, f"esperaba una línea que empiece por {rotulo!r}: {salida!r}"
    return ast.literal_eval(lineas[0][lineas[0].index("{") :])


#: Un año entero, que es la escala a la que este backfill va a correr.
ENERO = date(2025, 1, 1)
NOCHEVIEJA = date(2025, 12, 31)
