"""La demo empaquetada (`despliegue/`) pasa a `web` lo que `comandos.web` lee y
nombra el modelo de la huella de hoy (diseño del chat C1 a C8, §3 C7 y *Two
pins*). Sin base: se leen los ficheros como texto.

Por qué como texto y no con un lector de YAML: el proyecto no depende de uno, y
lo que se fija es una línea por variable, que el texto dice sin ambigüedad."""

import re
from pathlib import Path

from boe_agent.comandos import web
from boe_agent.pregunta import instrucciones

DESPLIEGUE = Path(__file__).parents[2] / "despliegue"
COMPOSE = DESPLIEGUE / "docker-compose.demo.yml"
LEEME = DESPLIEGUE / "LEEME.md"

#: Los límites del chat (G1), opcionales: vacíos, `comandos.web` toma su valor por defecto.
LIMITES = ("BOE_DEMO_COSTE_MAXIMO", "BOE_DEMO_PREGUNTAS_POR_MINUTO",
           "BOE_DEMO_PREGUNTAS_POR_DIA", "BOE_DEMO_CABECERA_IP")


def entorno_del_servicio(texto: str, servicio: str) -> dict[str, str]:
    """Las claves y valores de `environment:` del servicio `servicio`, con las
    sangrías de `docker-compose.demo.yml` (dos espacios por nivel)."""
    lineas = texto.splitlines()
    inicio = lineas.index(f"  {servicio}:")
    entorno: dict[str, str] = {}
    dentro = False
    for linea in lineas[inicio + 1:]:
        if linea.strip() == "" or linea.lstrip().startswith("#"):
            continue
        sangria = len(linea) - len(linea.lstrip(" "))
        if sangria <= 2:
            break                       # el servicio siguiente o el fin de `services`
        if sangria == 4:
            dentro = linea.strip() == "environment:"
            continue
        if dentro and sangria == 6:
            clave, valor = linea.strip().split(": ", 1)
            entorno[clave] = valor
    return entorno


def test_el_lector_de_compose_ve_el_entorno_de_cada_servicio():
    # Que la prueba de abajo mire algo: `db` y `web` tienen variables distintas.
    texto = COMPOSE.read_text(encoding="utf-8")
    assert "POSTGRES_DB" in entorno_del_servicio(texto, "db")
    assert "POSTGRES_DB" not in entorno_del_servicio(texto, "web")
    assert "BOE_DEMO_DSN_CHAT" in entorno_del_servicio(texto, "web")


def test_web_recibe_cada_variable_que_lee_comandos_web():
    """C7: una variable que `comandos.web` lee y compose no pasa no llega nunca
    al contenedor, aunque esté puesta en la consola. La lista sale del código
    del comando, así que una variable nueva falla aquí hasta que compose la pase."""
    leidas = set(re.findall(r'"(BOE_DEMO_[A-Z_]+)"', Path(web.__file__).read_text(encoding="utf-8")))
    assert set(LIMITES) <= leidas                                  # el lector ve el código
    entorno = entorno_del_servicio(COMPOSE.read_text(encoding="utf-8"), "web")
    assert leidas - set(entorno) == set()


def test_los_limites_pasan_vacios_si_no_se_ponen():
    # `${VAR:-}`: lo puesto en la consola llega, y sin nada llega "" (el valor por defecto).
    entorno = entorno_del_servicio(COMPOSE.read_text(encoding="utf-8"), "web")
    assert {v: entorno.get(v) for v in LIMITES} == {v: "${" + v + ":-}" for v in LIMITES}
    vacio = dict.fromkeys(LIMITES, "")
    assert web.limites_del_entorno(vacio) == web.limites_del_entorno({})


def test_el_modelo_por_defecto_es_el_de_la_huella_de_hoy():
    entorno = entorno_del_servicio(COMPOSE.read_text(encoding="utf-8"), "web")
    assert entorno["BOE_DEMO_MODELO"] == (
        "${BOE_DEMO_MODELO:-" + instrucciones.nombre_horneado("gemma4:latest", instrucciones.HUELLA)
        + "}")


def test_leeme_hornea_y_nombra_el_modelo_de_la_huella_de_hoy():
    texto = LEEME.read_text(encoding="utf-8")
    modelo = instrucciones.nombre_horneado("gemma4:latest", instrucciones.HUELLA)
    (crear,) = [linea for linea in texto.splitlines() if linea.startswith("ollama create ")]
    assert crear.split()[2] == modelo
    assert set(re.findall(r"boe-demo-gemma4:[0-9a-f]{12}", texto)) == {modelo}
