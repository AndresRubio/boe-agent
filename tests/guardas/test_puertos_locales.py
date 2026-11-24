"""Los compose del Mac publican sus puertos sólo en 127.0.0.1.

5433 y 5434 llevan superusuarios con claves escritas en el repositorio, y el Mac
puede estar en una red ajena. Sin base: se leen los ficheros como texto."""

from pathlib import Path

import pytest

RAIZ = Path(__file__).parents[2]
COMPOSE_LOCALES = (RAIZ / "docker-compose.yml", RAIZ / "despliegue" / "docker-compose.demo.yml")


def puertos_publicados(texto: str) -> list[str]:
    """Cada entrada de cada lista `ports:`, sin el guion ni las comillas."""
    puertos: list[str] = []
    sangria_de_ports: int | None = None
    for linea in texto.splitlines():
        contenido = linea.strip()
        if contenido == "" or contenido.startswith("#"):
            continue
        sangria = len(linea) - len(linea.lstrip(" "))
        if contenido == "ports:":
            sangria_de_ports = sangria
            continue
        if sangria_de_ports is not None and sangria > sangria_de_ports and contenido.startswith("- "):
            puertos.append(contenido[2:].strip().strip("\"'"))
            continue
        sangria_de_ports = None
    return puertos


def test_el_lector_ve_los_puertos_de_cada_servicio():
    texto = (
        "services:\n  db:\n    ports:\n      # nota\n      - \"127.0.0.1:1:2\"\n"
        "    environment:\n      A: b\n  web:\n    ports:\n      - 3:4\n"
    )
    assert puertos_publicados(texto) == ["127.0.0.1:1:2", "3:4"]


@pytest.mark.parametrize("compose", COMPOSE_LOCALES, ids=lambda ruta: ruta.name)
def test_cada_puerto_se_publica_solo_en_localhost(compose):
    puertos = puertos_publicados(compose.read_text(encoding="utf-8"))
    assert puertos, f"{compose.name} no publica ningún puerto: el lector ya no lo entiende"
    assert [p for p in puertos if not p.startswith("127.0.0.1:")] == []
