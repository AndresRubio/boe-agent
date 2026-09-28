"""Tests de `boe_agent.dominio.clasificador_ruta.clasificar` (P5): títulos
inventados, una prueba por regla de la guía de P4 y las trampas conocidas.
Puros: sin red, sin base."""

from __future__ import annotations

from datetime import date

import pytest

from boe_agent.dominio.clasificador_ruta import (
    ESTRATOS_EVALUADOS,
    METODO,
    VERSION,
    Clasificacion,
    clasificar,
    evaluar,
    normalizar,
)
from boe_agent.dominio.ruta_concesion import CLASES, ConjuntoSinEtiquetar, Etiqueta, Par, cargar_etiquetas, cargar_prueba, cargar_prueba_febrero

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


# Ronda de revisión 1: títulos inventados que fijan los arreglos y las piezas
# añadidas por el implementador. Ninguno viene del conjunto de prueba.

CASOS_CON_REGLA = [
    # El nombre de la regla es el código de la guía (se compara con `nota`).
    ("Convenio de colaboración con la Peña Ciclista, subvención nominativa", "convenio", "R1+D"),
    ("Convenio de colaboración con la Peña Ciclista", "convenio", "R1"),
    ("Pagos directos a la agricultura, campaña 2026", "concurrencia_competitiva", "R4-PAC"),
    ("Subvención directa al Orfeón del Pueblo", "concesion_directa", "R2"),
    ("Premios de fotografía 2026", "concurrencia_competitiva", "R3"),
    ("Ayudas en régimen de concurrencia no competitiva para el comercio", "concurrencia_competitiva", "R4"),
    ("Asignaciones a los grupos políticos, primer trimestre", "concesion_directa", "R5"),
    ("Subvención a la Asociación de Mayores El Roble", "concesion_directa", "R6"),
    ("Se convocan ayudas para el alquiler de vivienda", "concurrencia_competitiva", "R7"),
    # R2: piezas propias.
    ("Subvención excluida de concurrencia a la Fundación del Mar", "concesion_directa", "R2"),
    ("Ayuda sin concurrencia a la Hermandad de Pescadores", "concesion_directa", "R2"),
    ("Subvencions directes a entitats esportives", "concesion_directa", "R2"),
    # R2, MINOR 6: la concesión directa dicha con otras palabras.
    ("Subvenciones concedidas de forma directa a entidades del tercer sector", "concesion_directa", "R2"),
    ("Ayudas otorgadas directamente a los municipios afectados por el temporal", "concesion_directa", "R2"),
    # R3 y R4 en gallego.
    ("Axudas en réxime de concorrencia competitiva para o comercio", "concurrencia_competitiva", "R3"),
    ("Axudas en réxime de concorrencia non competitiva", "concurrencia_competitiva", "R4"),
    # R4-PAC, MINOR 5: el nombre oficial del pago a jóvenes y el singular.
    ("Ayuda complementaria a la renta para jóvenes agricultores 2026", "concurrencia_competitiva", "R4-PAC"),
    ("Pago directo a los agricultores, campaña 2026", "concurrencia_competitiva", "R4-PAC"),
    # R6, IMPORTANT 1: los destinatarios únicos más comunes.
    ("Subvención al Ayuntamiento de Villanueva para la piscina", "concesion_directa", "R6"),
    ("Subvenció a l'Ajuntament de Vic", "concesion_directa", "R6"),
    ("Axuda ao Concello de Lalín", "concesion_directa", "R6"),
    ("Subvención a la Comunidad de Regantes del Canal", "concesion_directa", "R6"),
    ("Subvención a la Sociedad Cultural La Amistad", "concesion_directa", "R6"),
    ("Subvención a la Cooperativa Agraria San Isidro", "concesion_directa", "R6"),
    ("Subvención al Colegio Oficial de Médicos", "concesion_directa", "R6"),
    ("Subvención a la Mancomunidad del Valle", "concesion_directa", "R6"),
    ("Subvención a la Diputación Provincial para el archivo", "concesion_directa", "R6"),
    ("Subvención a la Comarca del Bajo Río", "concesion_directa", "R6"),
    ("Ayuda a la Entidad Local Menor de Fuentes", "concesion_directa", "R6"),
    ("SUBVENCIÓN COFRADÍA DEL SANTO ENTIERRO", "concesion_directa", "R6"),
    ("Subvención a la Banda de Música La Lira", "concesion_directa", "R6"),
    # R6: los plurales siguen fuera.
    ("Subvenciones a ayuntamientos de la comarca", "sin_determinar", "ninguna"),
    ("Subvención a cooperativas agrarias", "sin_determinar", "ninguna"),
    # R6, IMPORTANT 2: la banda ancha no es una banda de música.
    ("Subvención para banda ancha en zonas rurales", "sin_determinar", "ninguna"),
    ("Ayuda a la banda ancha ultrarrápida", "sin_determinar", "ninguna"),
    # R6: "para" introduce la finalidad, no el destinatario.
    ("Subvención para la sociedad de la información", "sin_determinar", "ninguna"),
    # R7: piezas propias.
    ("Bases para la concesión de ayudas al pequeño comercio", "concurrencia_competitiva", "R7"),
    ("BBRR ayudas al pequeño comercio 2026", "concurrencia_competitiva", "R7"),
    ("Resolució per la qual es convoquen ajuts a la creació", "concurrencia_competitiva", "R7"),
    ("Convócanse axudas para a mellora de vivendas", "concurrencia_competitiva", "R7"),
    # R7, MINOR 3: participio y "convocante" no son una convocatoria (R8).
    ("Resolución por la que se conceden las ayudas convocadas por Orden de 3 de marzo", "sin_determinar", "ninguna"),
    ("Resolución de la entidad convocante sobre la justificación de ayudas", "sin_determinar", "ninguna"),
    # R3, MINOR 4: el concurso de acreedores no es un concurso.
    ("Ayudas a trabajadores de empresas en concurso de acreedores", "sin_determinar", "ninguna"),
    # MINOR 7: sin tolerancias de errata sacadas de un solo título.
    ("Ayuda excecional a la vivienda", "sin_determinar", "ninguna"),
]


@pytest.mark.parametrize("titulo,clase,regla", CASOS_CON_REGLA, ids=[c[0][:40] for c in CASOS_CON_REGLA])
def test_clase_y_regla(titulo, clase, regla):
    assert clasificar(titulo) == Clasificacion(clase, regla)


D, C, V, S = "concesion_directa", "concurrencia_competitiva", "convenio", "sin_determinar"


def _conjunto():
    """(nivel1, etiquetada, predicha, veces). Hecho a mano:
    ESTADO 30: 8 D→D, 2 D→C, 18 C→C, 2 C→D.
    AUTONOMICA 30: 5 V→V, 20 S→S, 5 S→D.
    LOCAL 30: 30 C→C.  OTROS: ninguna."""
    plan = [
        ("ESTADO", D, D, 8), ("ESTADO", D, C, 2), ("ESTADO", C, C, 18), ("ESTADO", C, D, 2),
        ("AUTONOMICA", V, V, 5), ("AUTONOMICA", S, S, 20), ("AUTONOMICA", S, D, 5),
        ("LOCAL", C, C, 30),
    ]
    etiquetas, predicha = [], {}
    for nivel1, etiquetada, pred, veces in plan:
        for _ in range(veces):
            n = len(etiquetas) + 1
            titulo = f"T{n}"
            etiquetas.append(Etiqueta(n, nivel1, titulo, etiquetada, "x", date(2026, 9, 25), ""))
            predicha[titulo] = pred
    return tuple(etiquetas), (lambda t: Clasificacion(predicha[t], "fija"))


def _por_estrato():
    etiquetas, falsa = _conjunto()
    return {e.estrato: e for e in evaluar(etiquetas, falsa)}


def test_orden_de_estratos():
    etiquetas, falsa = _conjunto()
    assert tuple(e.estrato for e in evaluar(etiquetas, falsa)) == ESTRATOS_EVALUADOS


def test_estado_a_mano():
    e = _por_estrato()["ESTADO"]
    assert e.filas == 30
    assert e.matriz[(D, D)] == 8 and e.matriz[(D, C)] == 2 and e.matriz[(C, C)] == 18 and e.matriz[(C, D)] == 2
    assert sum(e.matriz.values()) == 30 and len(e.matriz) == 16
    assert e.precision[D] == Par(8, 10, "predichas concesion_directa en ESTADO")
    assert e.exhaustividad[D] == Par(8, 10, "etiquetadas concesion_directa en ESTADO")
    assert e.precision[V] == Par(0, 0, "predichas convenio en ESTADO")
    assert e.directa_etiquetada == Par(10, 30, "convocatorias de ESTADO")
    assert e.directa_predicha == Par(10, 30, "convocatorias de ESTADO")


def test_autonomica_distingue_precision_de_exhaustividad():
    e = _por_estrato()["AUTONOMICA"]
    assert e.precision[S] == Par(20, 20, "predichas sin_determinar en AUTONOMICA")
    assert e.exhaustividad[S] == Par(20, 25, "etiquetadas sin_determinar en AUTONOMICA")
    assert e.precision[D] == Par(0, 5, "predichas concesion_directa en AUTONOMICA")
    assert e.exhaustividad[D] == Par(0, 0, "etiquetadas concesion_directa en AUTONOMICA")
    assert e.directa_etiquetada == Par(0, 30, "convocatorias de AUTONOMICA")
    assert e.directa_predicha == Par(5, 30, "convocatorias de AUTONOMICA")


def test_otros_sin_filas_da_pares_sobre_cero():
    e = _por_estrato()["OTROS"]
    assert e.filas == 0 and sum(e.matriz.values()) == 0
    assert e.directa_etiquetada == Par(0, 0, "convocatorias de OTROS")
    assert all(p.denominador == 0 for p in e.precision.values())


def test_todos_suma_los_estratos():
    e = _por_estrato()["TODOS"]
    assert e.filas == 90
    assert e.matriz[(C, C)] == 48 and e.matriz[(S, D)] == 5
    assert e.precision[D] == Par(8, 15, "predichas concesion_directa en TODOS")
    assert e.exhaustividad[C] == Par(48, 50, "etiquetadas concurrencia_competitiva en TODOS")


def test_bajo_el_minimo_lanza():
    # Un estrato con menos de 30 *filas* está exento (DP4-4), así que recortar
    # filas no dispara nada: ESTADO conserva sus 30 filas y pierde 5 etiquetas.
    etiquetas, falsa = _conjunto()
    sin_cinco = tuple(
        e._replace(ruta_concesion=None, etiquetador=None, fecha_etiqueta=None) if i < 5 else e
        for i, e in enumerate(etiquetas)
    )
    with pytest.raises(ConjuntoSinEtiquetar, match="ESTADO 25/30"):
        evaluar(sin_cinco, falsa)


#: La matriz de prueba de regex-v1, de la única medición (P5, tarea 6,
#: 2026-09-25). Sólo celdas no nulas, clave `(etiquetada, predicha)`. Una
#: versión nueva no hereda esta medida (DP5-5): su prueba es la de otros meses
#: (DP5-9).
MATRIZ_PRUEBA = {
    "regex-v1": {
        "ESTADO": {(D, D): 3, (D, S): 6, (C, C): 25, (S, S): 20},
        "AUTONOMICA": {(D, D): 2, (D, S): 1, (C, C): 26, (C, S): 1, (V, V): 9, (S, S): 21},
        "LOCAL": {(D, D): 24, (D, C): 1, (D, S): 6, (C, C): 10, (V, V): 13, (S, S): 6},
        "OTROS": {},
        "TODOS": {(D, D): 29, (D, C): 1, (D, S): 13, (C, C): 61, (C, S): 1, (V, V): 22, (S, S): 47},
    },
}


def test_solo_regex_v1_reclama_la_matriz_de_prueba():
    # DP5-5/DP5-9: ninguna otra versión puede reclamar la medida de prueba de
    # regex-v1; una versión nueva mide sobre otro conjunto (otros meses).
    assert set(MATRIZ_PRUEBA) == {"regex-v1"}


def test_la_matriz_de_prueba_de_la_version_vigente_esta_fijada():
    fijada = MATRIZ_PRUEBA.get(VERSION)
    if fijada is None:
        # Una versión nueva no reclama la medida de prueba de regex-v1.
        assert VERSION != "regex-v1"
        return
    medida = {e.estrato: {k: v for k, v in e.matriz.items() if v} for e in evaluar(cargar_prueba())}
    assert medida == fijada


#: La matriz de febrero de regex-v1, de la única corrida sobre el sorteo de
#: febrero de 2025 (P5c, tarea 3, 2026-09-28): la segunda medida, con etiquetas
#: puestas a ciegas y comiteadas antes de medir (DP5c-5). Sólo celdas no nulas,
#: clave `(etiquetada, predicha)`, copiadas de esa salida y no ajustadas. Los
#: meses no se suman (DP5c-6): esta matriz no se mezcla con `MATRIZ_PRUEBA`.
MATRIZ_PRUEBA_FEBRERO = {
    "regex-v1": {
        "ESTADO": {(D, D): 10, (D, C): 1, (D, S): 2, (C, C): 38, (S, S): 9},
        "AUTONOMICA": {(D, D): 15, (D, S): 4, (C, C): 16, (V, V): 7, (S, S): 18},
        "LOCAL": {(D, D): 25, (D, C): 1, (D, V): 1, (D, S): 14, (C, C): 2, (V, V): 14, (S, S): 3},
        "OTROS": {(D, D): 3, (C, C): 12, (V, V): 2},
        "TODOS": {(D, D): 53, (D, C): 2, (D, V): 1, (D, S): 20, (C, C): 68, (V, V): 23, (S, S): 30},
    },
}


def test_solo_regex_v1_reclama_la_matriz_de_febrero():
    # Una versión nueva mide sobre otro conjunto (otros meses), no hereda ésta.
    assert set(MATRIZ_PRUEBA_FEBRERO) == {"regex-v1"}


def test_la_matriz_de_febrero_de_la_version_vigente_esta_fijada():
    fijada = MATRIZ_PRUEBA_FEBRERO.get(VERSION)
    if fijada is None:
        assert VERSION != "regex-v1"
        return
    medida = {
        e.estrato: {k: v for k, v in e.matriz.items() if v}
        for e in evaluar(cargar_prueba_febrero())
    }
    assert medida == fijada
