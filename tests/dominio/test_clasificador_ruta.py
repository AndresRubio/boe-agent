"""Tests de `boe_agent.dominio.clasificador_ruta.clasificar` (P5): títulos
inventados, una prueba por regla de la guía de P4 y las trampas conocidas.
Puros: sin red, sin base."""

from __future__ import annotations

import pytest

from boe_agent.dominio.clasificador_ruta import METODO, VERSION, Clasificacion, clasificar, normalizar
from boe_agent.dominio.ruta_concesion import CLASES, cargar_etiquetas, cargar_prueba

CASOS = [
    # R1: convenio
    ("Convenio de colaboración entre el Ayuntamiento de Villanueva y la Asociación Cultural El Olivo 2025", "convenio"),
    ("Conveni de col·laboració amb l'Associació de Veïns del Carme", "convenio"),
    # R1+D: convenio aunque diga nominativa (decisión del dueño, P4)
    ("CONVENIO DE SUBVENCIÓN NOMINATIVA AL CLUB ATLETISMO RIBERA 2025", "convenio"),
    # R2: directa explícita
    ("Subvención nominativa a la Asociación de Vecinos San Roque para 2025", "concesion_directa"),
    ("Concesión directa de una subvención a la Federación Provincial de Bandas de Música", "concesion_directa"),
    ("Subvencions previstes nominativament en el pressupost municipal 2025", "concesion_directa"),
    ("Subvención excepcional a la Fundación Hospital de la Villa", "concesion_directa"),
    # R3: competitiva explícita
    ("Convocatoria de subvenciones en régimen de concurrencia competitiva para asociaciones juveniles 2025", "concurrencia_competitiva"),
    ("Concurso de escaparates navideños 2024", "concurrencia_competitiva"),
    ("Premios a la innovación educativa 2025", "concurrencia_competitiva"),
    # R4: abierta no competitiva y pagos de la PAC -> concurrencia_competitiva
    ("Subvenciones en régimen de concurrencia no competitiva para la digitalización de comercios", "concurrencia_competitiva"),
    ("Pagos directos a la agricultura y la ganadería, campaña 2025", "concurrencia_competitiva"),
    # R5: asignaciones a grupos políticos
    ("Asignación económica al grupo político municipal Vecinos por Alameda, enero 2025", "concesion_directa"),
    # R6: un destinatario nombrado, en singular
    ("Subvención a la Asociación Protectora de Animales La Huella", "concesion_directa"),
    # R7: convocatoria abierta
    ("Resolución por la que se convocan ayudas para la contratación de personas desempleadas", "concurrencia_competitiva"),
    ("Bases reguladoras de las ayudas a la rehabilitación de fachadas en el casco histórico", "concurrencia_competitiva"),
    # R8 y trampas: sin determinar
    ("Línea Directa de Innovación del CDTI para medianas empresas", "sin_determinar"),
    ("Línea ICO Empresas y Emprendedores 2025", "sin_determinar"),
    ("Ayudas para la mejora de explotaciones ganaderas", "sin_determinar"),
    ("Subvenciones a asociaciones culturales del municipio", "sin_determinar"),
]


@pytest.mark.parametrize("titulo,clase", CASOS, ids=[c[0][:40] for c in CASOS])
def test_cada_regla_de_la_guia(titulo, clase):
    assert clasificar(titulo).clase == clase


def test_la_linea_directa_de_innovacion_no_es_concesion_directa():
    assert clasificar("LÍNEA DIRECTA DE INNOVACIÓN").clase != "concesion_directa"


def test_las_ayudas_directas_de_la_pac_no_son_concesion_directa():
    titulo = "Ayudas directas a la agricultura y la ganadería y otros regímenes de ayuda, campaña 2025"
    assert clasificar(titulo).clase != "concesion_directa"


def test_convenio_gana_a_nominativa_en_cualquier_orden():
    assert clasificar("Subvención nominativa en el marco del convenio con la Fundación Mar").clase == "convenio"


def test_mayusculas_acentos_y_espacios_no_cambian_la_clase():
    a = clasificar("CONCESIÓN   DIRECTA de subvención a la Cofradía del Carmen")
    b = clasificar("concesion directa de subvencion a la cofradia del carmen")
    assert a == b and a.clase == "concesion_directa"


def test_normalizar():
    assert normalizar("  CONCESIÓN\tDirecta  ") == "concesion directa"


def test_sin_patron_es_sin_determinar_con_regla_ninguna():
    assert clasificar("Xyzzy 2025") == Clasificacion("sin_determinar", "ninguna")


def test_constantes():
    assert (METODO, VERSION) == ("regex", "regex-v1")


def test_la_clasificacion_es_inmutable():
    c = clasificar("Premios de pintura 2025")
    with pytest.raises(Exception):
        c.clase = "convenio"


@pytest.mark.parametrize("cargar", [cargar_etiquetas, cargar_prueba], ids=["desarrollo", "prueba"])
def test_toda_clase_devuelta_esta_en_clases(cargar):
    # Guarda del diseño §4. Sólo afirma pertenencia: no imprime ni cuenta nada
    # del conjunto de prueba (DP5-4, DP5-5).
    assert all(clasificar(e.convocatoria).clase in CLASES for e in cargar())
