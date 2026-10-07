"""El esquema que lee el modelo sale del catálogo, como lo ve el rol del chat (§5.2)."""

import pytest

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, EsquemaIncompleto, aplicar
from boe_agent.pregunta import esquema
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db


def test_el_texto(conexion_bd, dsn_contenedor):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    aplicar_roles(conexion_bd)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    try:
        texto = esquema.texto_del_esquema(conn)
    finally:
        conn.close()
    for relacion in (*esquema.RELACIONES_CHAT, "l0_documentos"):
        assert f"\n{relacion} — " in f"\n{texto}", relacion
    assert "importe_propio" in texto and "ayuda_equivalente" in texto
    assert "contenido" not in texto                   # el texto de un anuncio no
    assert "\ncontrato — " not in f"\n{texto}"        # la tabla que sólo lee el rol


def test_sin_esquema_lo_dice(conexion_bd):
    with pytest.raises(EsquemaIncompleto):
        esquema.texto_del_esquema(conexion_bd)
