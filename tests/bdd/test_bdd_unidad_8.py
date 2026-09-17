"""Los criterios de aceptación de la unidad 8.

Registro de la casa: palabras clave en inglés, sustantivos del dominio en
español. Las etiquetas van en los escenarios y no en la Feature, para que los
dos que no necesitan base de datos no arrastren un contenedor detrás.
"""

from __future__ import annotations

import glob
import re
from decimal import Decimal
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.comandos import proyeccion_boe
from boe_agent.db import contratos as db_contratos
from boe_agent.db import documentos_integros as docs
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.parseo import anuncios
from tests.parseo.test_anuncios import CAMPOS_DE_L1

scenarios("features/unidades/unidad-8-el-parseo-no-pierde-adjudicaciones.feature")

FIXTURA = Path(__file__).parents[1] / "fixtures" / "boe"
VENTANA = "2025-03-12"
RENOMBRADO = "BOE-B-2025-8960"


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@pytest.fixture
def contexto() -> dict:
    return {}


def _declarados_del_dia() -> list[str]:
    """Los identificadores que el manifiesto declara para la ventana.

    **No un `glob` por prefijo.** La primera versión de esto filtraba con
    `BOE-B-2025-8*` y cargaba 43 de los 46 del día: 9001, 9002 y el del otro
    día se caían en silencio, mientras el escenario decía "the 47 anuncios".
    El manifiesto es lo que la unidad 7 escribió al capturar, y es el único
    sitio donde consta qué anuncio es de qué día.
    """
    import json

    manifiesto = json.loads((FIXTURA / "manifiesto.json").read_text(encoding="utf-8"))
    return manifiesto[VENTANA]["guardados"]


def _cargar(conn, contexto, renombrar: bool) -> None:
    crudos = {}
    for identificador in _declarados_del_dia():
        ruta = FIXTURA / "anuncios" / f"{identificador}.xml"
        texto = ruta.read_text(encoding="utf-8")
        if renombrar and identificador == RENOMBRADO:
            texto = texto.replace("Adjudicatarios", "Agraciados")
        crudos[identificador] = texto
        docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana=VENTANA, documento_id=identificador, contenido=texto,
            source_url=f"https://www.boe.es/diario_boe/xml.php?id={identificador}",
        )
    assert len(crudos) == 46, f"se cargaron {len(crudos)} de 46"
    contexto["crudos"] = crudos


@given("the 46 anuncios of 2025-03-12 are in l0_documentos")
def _dado_cargados(conn, contexto):
    _cargar(conn, contexto, renombrar=False)


@given("the 46 anuncios of 2025-03-12 are in l0_documentos, with one heading renamed")
def _dado_cargados_con_uno_roto(conn, contexto):
    _cargar(conn, contexto, renombrar=True)


@given("the regresión anuncio BOE-B-2026-29418", target_fixture="contexto")
def _dado_el_de_regresion():
    identificador = "BOE-B-2026-29418"
    return {
        "identificador": identificador,
        "texto": (FIXTURA / "regresion" / f"{identificador}.xml").read_text(
            encoding="utf-8"
        ),
    }


@given(
    "the anuncio BOE-B-2025-9001, whose oferta seleccionada exceeds its "
    "oferta de mayor coste",
    target_fixture="contexto",
)
def _dado_el_de_precio_unitario():
    identificador = "BOE-B-2025-9001"
    texto = (FIXTURA / "anuncios" / f"{identificador}.xml").read_text(encoding="utf-8")
    # El control positivo del escenario: si la fixtura dejara de tener la
    # anomalía, lo que sigue ya no probaría lo que dice probar.
    assert "627.792,00 euros" in texto and "32,45 euros" in texto
    return {"identificador": identificador, "texto": texto}


@when("the ventana 2025-03-12 is proyectada")
def _cuando_se_proyecta(conn, contexto):
    contexto["resultado"] = proyeccion_boe.proyectar_ventana(conn, VENTANA)


@then("every formalización yielded at least one contrato, and none was cuarentenada")
def _entonces_todas_rinden(conn, contexto):
    r = contexto["resultado"]
    assert r.formalizaciones > 0
    assert r.cuarentenados == 0
    assert r.contratos >= r.formalizaciones


@then("the licitaciones were counted apart, never as a defect")
def _entonces_las_licitaciones_se_cuentan(contexto):
    r = contexto["resultado"]
    assert r.sin_adjudicacion > 0
    assert r.documentos == r.formalizaciones + r.sin_adjudicacion


@then(
    "the number of contratos in L1 equals the number of Nombre fields the raw "
    "XML declares under Adjudicatarios"
)
def _entonces_las_cuentas_cuadran(conn, contexto):
    """El lado declarado se cuenta **fuera** del parser, por regex sobre el
    crudo: derivar los dos lados del mismo recorrido haría invisible un defecto
    del recorrido para el criterio que existe para cazarlo."""
    declarados = 0
    for texto in contexto["crudos"].values():
        m = re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios[^<]*</dt>\s*<dd>", texto)
        if m is None:
            continue
        declarados += len(
            re.findall(rf"<dt>\s*{m.group(1)}(?:\.\d+)+\)?\s*Nombre:?\s*</dt>", texto)
        )
    assert declarados > 0, "la fixtura dejó de declarar adjudicatarios"
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
        assert cur.fetchone()[0] == declarados


@then("that anuncio is in cuarentena naming the invariante it broke")
def _entonces_esta_en_cuarentena(conn, contexto):
    pendientes = db_contratos.cuarentena_pendiente(conn, VENTANA)
    assert [p[0] for p in pendientes] == [RENOMBRADO]
    assert pendientes[0][1] == "sin_adjudicatarios"
    assert "Adjudicatarios" in pendientes[0][2]


@then("the rest of the día was proyectado anyway")
def _entonces_el_resto_sigue(contexto):
    assert contexto["resultado"].contratos > 0
    assert contexto["resultado"].cuarentenados == 1


@then(
    "it is a formalización whose Adjudicatarios block hangs from root 5, not 12"
)
def _entonces_es_plantilla_b(contexto):
    m = re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios", contexto["texto"])
    assert m is not None and m.group(1) == "5"


@then("parsing it yields exactly one contrato of 4946512.18 euros")
def _entonces_el_importe_de_49_millones(contexto):
    """La regresión histórica, por importe e identificador y no por nombre.

    El §03 la cuenta así: un parser anclado en el número dejó caer en silencio
    una adjudicación de 4,9 M€. El nombre del adjudicatario está fabricado en
    esta fixtura por la D7-7, así que lo que se ata es lo que de verdad se
    perdía: el dinero y el anuncio.
    """
    salida = anuncios.parsear(contexto["texto"], contexto["identificador"])
    assert isinstance(salida, list) and len(salida) == 1
    assert salida[0].importe_adjudicacion == Decimal("4946512.18")
    assert salida[0].documento_id == "BOE-B-2026-29418"


@then(
    "the contrato carries 627792.00 euros and its fields are exactly the closed"
    " set of decision 16"
)
def _entonces_solo_un_importe(contexto):
    salida = anuncios.parsear(contexto["texto"], contexto["identificador"])
    assert salida[0].importe_adjudicacion == Decimal("627792.00")
    # La lista blanca vive en un solo sitio: una copia aquí envejecería sola,
    # que es exactamente lo que le pasó a la frase de `05-scope-rules.md`.
    assert anuncios.Contrato._fields == CAMPOS_DE_L1
