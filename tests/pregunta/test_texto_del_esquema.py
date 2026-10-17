"""El esquema que lee el modelo sale del catálogo, como lo ve el rol del chat (§5.2)."""

import pytest

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.pregunta import esquema, instrucciones
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db


@pytest.mark.usefixtures("conexion_migrada")
def test_el_texto(conexion_bd, dsn_contenedor):
    aplicar_roles(conexion_bd)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    try:
        texto = esquema.texto_del_esquema(conn)
    finally:
        conn.close()
    for relacion in esquema.RELACIONES_CHAT:
        assert f"\n{relacion} — " in f"\n{texto}", relacion
    assert "\nl0_documentos — " not in f"\n{texto}"     # B10: el día va en v_anuncio_publicado
    assert "importe_propio" in texto and "ayuda_equivalente" in texto
    assert "contenido" not in texto                   # el texto de un anuncio no
    assert "\ncontrato — " not in f"\n{texto}"        # la tabla que sólo lee el rol
    # C2: las dos columnas trampa no están en las columnas de su relación.
    lineas = texto.split("\n")
    for relacion, fuera in esquema.COLUMNAS_FUERA_DEL_CHAT.items():
        (i,) = [n for n, linea in enumerate(lineas) if linea.startswith(f"{relacion} — ")]
        columnas = {c.split(" ")[0] for c in lineas[i + 1].strip().split(", ")}
        assert columnas and columnas.isdisjoint(fuera), relacion


def test_sin_esquema_lo_dice(conexion_bd):
    with pytest.raises(EsquemaIncompleto):
        esquema.texto_del_esquema(conexion_bd)


@pytest.mark.usefixtures("conexion_migrada")
def test_la_huella_es_la_fijada(conexion_bd, dsn_contenedor):
    # La huella del prompt, fijada (diseño C1 a C8, «Two pins»): el texto del esquema como
    # lo lee el chat sobre la plantilla migrada con los roles, y los ejemplos. Cambiar una
    # regla, una descripción, una columna de una vista del chat o un ejemplo cambia la
    # huella, y esto falla en el mismo cambio: hay que fijar el valor nuevo en HUELLA, y
    # el modelo horneado con la vieja deja de servir (DW-19).
    aplicar_roles(conexion_bd)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    try:
        texto = esquema.texto_del_esquema(conn)
    finally:
        conn.close()
    assert instrucciones.huella(texto, instrucciones.cargar_ejemplos()) == instrucciones.HUELLA
