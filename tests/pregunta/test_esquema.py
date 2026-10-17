"""Las listas de la demo (diseño §3, §5.2) y el bloque de permisos que generan."""

import re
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


def _concesiones_y_lista(bloque: str) -> tuple[list[str], list[str]]:
    """Las líneas `GRANT` del bloque y las de la lista del chat, sin el `SET` que la abre
    ni el `';` que la cierra."""
    lineas = bloque.splitlines()
    inicio = lineas.index(f"SET {esquema.AJUSTE_RELACIONES_CHAT} = '")
    assert lineas[-1] == "';"
    return lineas[:inicio], lineas[inicio + 1:-1]


def test_el_bloque_no_concede_nada_fuera_de_las_listas():
    concesiones, _ = _concesiones_y_lista(esquema.bloque_de_permisos())
    permitidas = {
        *(f"GRANT SELECT ON public.{r} TO {esquema.ROL_PAGINAS};"
          for r in esquema.RELACIONES_PAGINAS),
        *(f"GRANT EXECUTE ON FUNCTION public.{f} TO {esquema.ROL_PAGINAS};"
          for f in esquema.FUNCIONES),
        # El chat no lee nada de public (DW-22): sólo ejecuta lo que sus vistas llaman.
        *(f"GRANT EXECUTE ON FUNCTION public.{f} TO {esquema.ROL_CHAT};"
          for f in esquema.FUNCIONES_DE_LAS_VISTAS_DEL_CHAT),
        # El dueño de los envoltorios ejecuta la lista con sus propios derechos (G1 §2.5).
        *(f"GRANT EXECUTE ON FUNCTION public.{f} TO {esquema.ROL_DEFINIDOR};"
          for f in esquema.FUNCIONES),
    }
    assert set(concesiones) == permitidas and len(concesiones) == len(permitidas)


def test_la_lista_del_chat_es_la_que_ve_el_modelo():
    # Una línea por relación, en orden, con las columnas que no ve tras un `-`, y
    # l0_documentos con sus dos columnas: lo que el DO de roles_demo.sql convierte en
    # vistas de demo_chat.
    _, lista = _concesiones_y_lista(esquema.bloque_de_permisos())
    assert lista == [
        " ".join((r, *(f"-{c}" for c in esquema.COLUMNAS_FUERA_DEL_CHAT.get(r, ()))))
        for r in sorted(esquema.RELACIONES_CHAT)
    ] + ["l0_documentos " + " ".join(esquema.COLUMNAS_L0_DOCUMENTOS)]


def test_las_dos_columnas_trampa_no_llegan_al_chat():
    # C2: el importe facial de una concesión y el de una adjudicación repetido por lote.
    assert esquema.COLUMNAS_FUERA_DEL_CHAT == {
        "concesion": ("importe",), "v_adjudicacion": ("importe_adjudicacion",)}
    _, lista = _concesiones_y_lista(esquema.bloque_de_permisos())
    assert "concesion -importe" in lista and "v_adjudicacion -importe_adjudicacion" in lista
    assert "concesion" not in lista and "v_adjudicacion" not in lista
    assert set(esquema.COLUMNAS_FUERA_DEL_CHAT) <= set(esquema.RELACIONES_CHAT)


def test_ninguna_descripcion_nombra_una_columna_que_el_chat_no_ve():
    # La de cada relación no nombra la suya, e importe_adjudicacion no sale en ninguna
    # (la de organo nombra importe_adjudicacion_vigente, otra columna). «el importe
    # facial» de v_concesion_rollup es una idea, no una columna.
    for relacion, columnas in esquema.COLUMNAS_FUERA_DEL_CHAT.items():
        for columna in columnas:
            assert not re.search(rf"(?<!\w){columna}(?!\w)", esquema.DESCRIPCIONES[relacion])
    for nombre, linea in esquema.DESCRIPCIONES.items():
        assert not re.search(r"(?<!\w)importe_adjudicacion(?!\w)", linea), nombre


def test_la_del_organo_dice_que_su_total_cuenta_cada_lote_una_vez():
    linea = esquema.DESCRIPCIONES["organo"]
    assert "importe_adjudicacion_vigente" in linea and "cada lote una vez" in linea
