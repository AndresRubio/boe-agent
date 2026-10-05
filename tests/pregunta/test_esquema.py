"""Las listas de la demo (diseño §3, §5.2) y el bloque de permisos que generan."""

from pathlib import Path

from boe_agent.pregunta import esquema

ROLES_SQL = Path(__file__).parents[2] / "despliegue" / "roles_demo.sql"


def test_el_fichero_de_roles_lleva_el_bloque_que_genera_el_codigo():
    texto = ROLES_SQL.read_text(encoding="utf-8")
    inicio = texto.index(esquema.MARCA_INICIO) + len(esquema.MARCA_INICIO) + 1
    fin = texto.index(esquema.MARCA_FIN)
    assert texto[inicio:fin] == esquema.bloque_de_permisos()


def test_cada_relacion_que_ve_el_modelo_tiene_su_linea():
    for relacion in (*esquema.RELACIONES_CHAT, "l0_documentos"):
        linea = esquema.DESCRIPCIONES[relacion]
        assert linea and len(linea) <= 160 and "\n" not in linea, relacion
    assert set(esquema.DESCRIPCIONES) == {*esquema.RELACIONES_CHAT, "l0_documentos"}


def test_lo_que_el_chat_no_ve():
    fuera = {"contrato", "cuarentena", "contrato_cuarentena", "l0_paginas", "l0_documentos",
             "conteos_dia", "observaciones_boe", "cola_de_trabajo", "migracion", "chunk"}
    assert fuera.isdisjoint(esquema.RELACIONES_CHAT)


def test_el_bloque_no_concede_nada_fuera_de_las_listas():
    lineas = esquema.bloque_de_permisos().splitlines()
    assert all(l.startswith("GRANT ") and l.endswith(";") for l in lineas)
    assert not any(" ALL " in l or "INSERT" in l or "UPDATE" in l for l in lineas)
