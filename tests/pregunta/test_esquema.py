"""Las listas de la demo (diseño §3, §5.2) y el bloque de permisos que generan."""

import re
from pathlib import Path

from boe_agent.db import corridas
from boe_agent.pregunta import esquema

ROLES_SQL = Path(__file__).parents[2] / "despliegue" / "roles_demo.sql"


def test_el_fichero_de_roles_lleva_el_bloque_que_genera_el_codigo():
    texto = ROLES_SQL.read_text(encoding="utf-8")
    inicio = texto.index(esquema.MARCA_INICIO) + len(esquema.MARCA_INICIO) + 1
    fin = texto.index(esquema.MARCA_FIN)
    assert texto[inicio:fin] == esquema.bloque_de_permisos()


def test_cada_relacion_que_ve_el_modelo_tiene_su_linea():
    for relacion in esquema.RELACIONES_CHAT:
        linea = esquema.DESCRIPCIONES[relacion]
        assert linea and len(linea) <= 160 and "\n" not in linea, relacion
    assert set(esquema.DESCRIPCIONES) == set(esquema.RELACIONES_CHAT)


def test_lo_que_el_chat_no_ve():
    # B10: l0_documentos sale del chat; el día de un anuncio lo da v_anuncio_publicado.
    fuera = {"contrato", "cuarentena", "contrato_cuarentena", "l0_paginas", "l0_documentos",
             "conteos_dia", "observaciones_boe", "cola_de_trabajo", "migracion", "chunk",
             "corrida", "corrida_fuente", "publicacion", "recorte_proyectado",
             "merma_aceptada"}
    assert fuera.isdisjoint(esquema.RELACIONES_CHAT)
    assert "l0_documentos" not in esquema.DESCRIPCIONES
    assert "l0_documentos" not in esquema.bloque_de_permisos()
    assert not hasattr(esquema, "COLUMNAS_L0_DOCUMENTOS")
    assert "v_anuncio_publicado" in esquema.VISTAS


def test_la_composicion_dice_como_se_lee():
    # C5: cada eje reparte el mismo dinero de su libro; sumar ejes o libros lo multiplica.
    linea = esquema.DESCRIPCIONES["v_metrica_composicion"]
    for palabra in ("concesiones", "instrumento", "nivel1", "tipo_entidad", "contratos",
                    "dominio_politica", "libro", "eje", "no sumes ejes ni libros"):
        assert palabra in linea, palabra


def _concesiones_y_lista(bloque: str) -> tuple[list[str], list[str]]:
    """Las líneas `GRANT` del bloque y las de la lista del chat, sin el `SET` que la abre
    ni el `';` que la cierra."""
    lineas = bloque.splitlines()
    inicio = lineas.index(f"SET {esquema.AJUSTE_RELACIONES_CHAT} = '")
    assert lineas[-1] == "';"
    return lineas[:inicio], lineas[inicio + 1:-1]


def _concesion_de_columnas(tabla: str, columnas: tuple[str, ...]) -> str:
    return (f"DO $$ BEGIN IF to_regclass('public.{tabla}') IS NOT NULL THEN"
            f" GRANT SELECT ({', '.join(columnas)}) ON public.{tabla}"
            f" TO {esquema.ROL_PAGINAS}; END IF; END $$;")


def _concesion_de_guardada(relacion: str) -> str:
    return (f"DO $$ BEGIN IF to_regclass('public.{relacion}') IS NOT NULL THEN"
            f" GRANT SELECT ON public.{relacion} TO {esquema.ROL_PAGINAS}; END IF; END $$;")


def test_la_web_lee_de_corrida_sus_columnas_y_ninguna_mas():
    assert esquema.COLUMNAS_PAGINAS["corrida"] == corridas.COLUMNAS_DE_LA_WEB
    assert set(esquema.COLUMNAS_PAGINAS) == {"corrida"}
    assert "corrida" not in esquema.RELACIONES_PAGINAS


def test_el_bloque_lleva_una_linea_condicional_por_tabla_de_columnas():
    concesiones, _ = _concesiones_y_lista(esquema.bloque_de_permisos())
    lineas = [l for l in concesiones if l.startswith("DO $$")]
    assert lineas == [
        *(_concesion_de_columnas(t, c) for t, c in esquema.COLUMNAS_PAGINAS.items()),
        *(_concesion_de_guardada(r) for r in sorted(esquema.RELACIONES_PAGINAS_GUARDADAS)),
    ]
    assert "IF to_regclass('public.corrida') IS NOT NULL" in lineas[0]
    assert "GRANT SELECT (id, hoy, acabada_en, resultado) ON public.corrida" in lineas[0]


def test_el_bloque_no_concede_nada_fuera_de_las_listas():
    concesiones, _ = _concesiones_y_lista(esquema.bloque_de_permisos())
    permitidas = {
        *(f"GRANT SELECT ON public.{r} TO {esquema.ROL_PAGINAS};"
          for r in esquema.RELACIONES_PAGINAS),
        *(_concesion_de_columnas(t, c) for t, c in esquema.COLUMNAS_PAGINAS.items()),
        *(_concesion_de_guardada(r) for r in esquema.RELACIONES_PAGINAS_GUARDADAS),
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
    # Una línea por relación, en orden, con las columnas que no ve tras un `-`: lo que el
    # DO de roles_demo.sql convierte en vistas de demo_chat.
    _, lista = _concesiones_y_lista(esquema.bloque_de_permisos())
    assert lista == [
        " ".join((r, *(f"-{c}" for c in esquema.COLUMNAS_FUERA_DEL_CHAT.get(r, ()))))
        for r in sorted(esquema.RELACIONES_CHAT)
    ]


def test_las_columnas_fuera_del_chat():
    assert esquema.COLUMNAS_FUERA_DEL_CHAT == {
        "concesion": ("content_hash", "fila_hash", "importe"),
        "v_adjudicacion": ("importe_adjudicacion",)}
    _, lista = _concesiones_y_lista(esquema.bloque_de_permisos())
    assert "concesion -content_hash -fila_hash -importe" in lista
    assert "v_adjudicacion -importe_adjudicacion" in lista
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


def test_el_anuncio_publicado_dice_que_hay_anuncios_sin_contrato():
    # C9: p06 y p24 contaron v_anuncio_publicado sola, que tiene todo anuncio descargado
    # (en la copia de puntuación, 1.764 anuncios, 1.238 con contrato vigente).
    linea = esquema.DESCRIPCIONES["v_anuncio_publicado"]
    assert "tenga o no contrato vigente" in linea
    assert "al contar contratos o anuncios con contrato, únelo a v_adjudicacion" in linea
