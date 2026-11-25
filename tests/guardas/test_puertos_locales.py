"""Los compose del Mac publican sus puertos sólo en 127.0.0.1.

5433 y 5434 llevan superusuarios con claves escritas en el repositorio, y el Mac
puede estar en una red ajena. Sin base: se leen los ficheros como texto, porque el
proyecto no depende de un lector de YAML. El lector entiende la lista de bloque, con
el guion más sangrado que `ports:` o a su altura, y se niega a cualquier otra forma
para que un puerto escrito de otro modo no pase sin leerse.

Spec: `docs/superpowers/specs/pruebas.md`, la fila de `tests/guardas/`."""

from pathlib import Path

import pytest

RAIZ = Path(__file__).parents[2]
COMPOSE_LOCALES = (RAIZ / "docker-compose.yml", RAIZ / "despliegue" / "docker-compose.demo.yml")


def puertos_publicados(texto: str) -> list[str]:
    """Cada entrada de cada lista `ports:`, sin el guion ni las comillas.

    Lanza `ValueError` ante un `ports:` con algo detrás en su línea (la lista en una
    línea, un comentario) o sin ninguna entrada debajo."""
    puertos: list[str] = []
    sangria_de_ports: int | None = None
    entradas = 0

    def cerrar(numero: int) -> None:
        if sangria_de_ports is not None and entradas == 0:
            raise ValueError(f"línea {numero}: un `ports:` sin entradas en forma de bloque")

    for numero, linea in enumerate(texto.splitlines(), start=1):
        contenido = linea.strip()
        if contenido == "" or contenido.startswith("#"):
            continue
        sangria = len(linea) - len(linea.lstrip(" "))
        if contenido.startswith("ports:"):
            if contenido != "ports:":
                raise ValueError(f"línea {numero}: `ports:` lleva algo detrás: {contenido!r}")
            sangria_de_ports, entradas = sangria, 0
            continue
        if sangria_de_ports is not None and sangria >= sangria_de_ports and contenido.startswith("- "):
            puertos.append(contenido[2:].strip().strip("\"'"))
            entradas += 1
            continue
        cerrar(numero)
        sangria_de_ports = None
    cerrar(len(texto.splitlines()))
    return puertos


def test_el_lector_ve_los_puertos_de_cada_servicio():
    texto = (
        "services:\n  db:\n    ports:\n\n      # nota\n      - \"127.0.0.1:1:2\"\n"
        "    environment:\n      A: b\n  web:\n    ports:\n      - 3:4\n"
    )
    assert puertos_publicados(texto) == ["127.0.0.1:1:2", "3:4"]


def test_el_lector_ve_la_lista_a_la_altura_de_ports():
    texto = "services:\n  db:\n    ports:\n    - \"5433:5432\"\n    environment:\n      A: b\n"
    assert puertos_publicados(texto) == ["5433:5432"]


def test_el_lector_cierra_la_lista_ante_un_guion_menos_sangrado():
    texto = "- db:\n    ports:\n      - 1:2\n- web\n"
    assert puertos_publicados(texto) == ["1:2"]


@pytest.mark.parametrize("linea", ('ports: ["5433:5432"]', "ports:  # nota"))
def test_el_lector_se_niega_a_un_ports_con_algo_detras(linea):
    texto = f"services:\n  db:\n    image: x\n  web:\n    {linea}\n      - \"5433:5432\"\n"
    with pytest.raises(ValueError, match="lleva algo detrás"):
        puertos_publicados(texto)


@pytest.mark.parametrize("texto", (
    "services:\n  db:\n    ports:\n    environment:\n      A: b\n  web:\n    ports:\n      - 1:2\n",
    "services:\n  web:\n    ports:\n      - 1:2\n  db:\n    ports:\n",
), ids=("en-medio", "al-final"))
def test_el_lector_se_niega_a_un_ports_sin_entradas(texto):
    with pytest.raises(ValueError, match="sin entradas"):
        puertos_publicados(texto)


@pytest.mark.parametrize("compose", COMPOSE_LOCALES, ids=lambda ruta: ruta.name)
def test_cada_puerto_se_publica_solo_en_localhost(compose):
    puertos = puertos_publicados(compose.read_text(encoding="utf-8"))
    assert puertos, f"{compose.name} no publica ningún puerto: el lector ya no lo entiende"
    assert [p for p in puertos if not p.startswith("127.0.0.1:")] == []
