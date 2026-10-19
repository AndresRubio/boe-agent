"""La portada, sin base (C13, diseño 2026-10-19): los accesos llevan primero a las
páginas, que calculan cada cifra con reglas fijas, y el chat va el último, como
un borrador."""

import re
from html import unescape

from boe_agent.web.app import PLANTILLAS, contexto_de_pagina


def _portada() -> str:
    contexto = contexto_de_pagina("qué hay cargado", [], clave="inicio", activo="inicio",
                                  sin_enlace=frozenset())
    return PLANTILLAS.env.get_template("lineas.html").render(**contexto)


def _accesos(html: str) -> list[tuple[str, str, str]]:
    """(clase, ruta, texto visible) de cada acceso, en orden."""
    nav = html.split('<nav class="accesos"', 1)[1].split("</nav>", 1)[0]
    return [(clase, ruta, " ".join(unescape(re.sub(r"<[^>]+>", " ", cuerpo)).split()))
            for clase, ruta, cuerpo in re.findall(
                r'<a class="(acceso[^"]*)" href="([^"]+)">(.*?)</a>', nav, re.S)]


def test_los_accesos_empiezan_por_las_paginas_y_acaban_en_el_chat():
    rutas = [ruta for _, ruta, _ in _accesos(_portada())]
    assert rutas == ["/buscar", "/ficha", "/metricas", "/cobertura", "/retrasos", "/preguntar"]


def test_el_unico_acceso_resaltado_es_buscar():
    resaltados = [ruta for clase, ruta, _ in _accesos(_portada()) if "principal" in clase.split()]
    assert resaltados == ["/buscar"]


def test_el_acceso_al_chat_dice_que_su_respuesta_es_un_borrador():
    (texto,) = [t for _, ruta, t in _accesos(_portada()) if ruta == "/preguntar"]
    assert "borrador" in texto
    assert not re.search(r"\d", texto)  # el pie promete "sin cifras añadidas"
