"""El punto de entrada de la demo, sin servir nada (diseño §5.4)."""

import psycopg
import pytest

from boe_agent.comandos import web
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.pregunta import instrucciones
from boe_agent.pregunta.traductor import (
    Mensaje, ModeloNoResponde, SalidaNoValida, Traduccion,
)


class Falso:
    nombre = "falso"

    def __init__(self, salida):
        self.salida = salida

    def traducir(self, mensajes, *, timeout):
        if isinstance(self.salida, Exception):
            raise self.salida
        return self.salida


def test_sin_entorno_sale_con_dos_y_lo_nombra(monkeypatch, capsys):
    for variable in ("BOE_DEMO_DSN_PAGINAS", "BOE_DEMO_DSN_CHAT", "BOE_DEMO_MODELO"):
        monkeypatch.delenv(variable, raising=False)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "BOE_DEMO_DSN_PAGINAS" in capsys.readouterr().err


def test_calentar_cuando_cabe():
    assert web.calentar(Falso(Traduccion("SELECT 1", "x", "{}", 6000)), "E", ()) == 6000


@pytest.mark.parametrize("salida", (
    Traduccion("SELECT 1", "x", "{}", 7500),       # 7500 + 1024 > 8192
    Traduccion("SELECT 1", "x", "{}", None),       # Ollama no dijo cuántas
    SalidaNoValida("basura", 8000),
))
def test_calentar_cuando_no_cabe_o_no_se_sabe(salida):
    with pytest.raises(ValueError):
        web.calentar(Falso(salida), "E", ())


def test_calentar_con_una_salida_no_valida_que_cabe_cuenta_las_fichas():
    # El JSON puede salir mal en el calentamiento: lo que importa son las fichas.
    assert web.calentar(Falso(SalidaNoValida("basura", 5000)), "E", ()) == 5000


def test_calentar_deja_pasar_que_el_modelo_no_responde():
    with pytest.raises(ModeloNoResponde):
        web.calentar(Falso(ModeloNoResponde("http://x", "caído")), "E", ())


# --- `_main` con la base, el modelo y el servidor sustituidos --------------------------------


class _Conexion:
    cerrada = False

    def close(self):
        self.cerrada = True


@pytest.fixture
def entorno(monkeypatch):
    monkeypatch.setenv("BOE_DEMO_DSN_PAGINAS", "dsn-paginas")
    monkeypatch.setenv("BOE_DEMO_DSN_CHAT", "dsn-chat")
    monkeypatch.setenv("BOE_DEMO_MODELO", "falso:1b")
    monkeypatch.delenv("BOE_DEMO_MODELO_URL", raising=False)
    conexion = _Conexion()
    monkeypatch.setattr(web, "conectar", lambda dsn: conexion)
    monkeypatch.setattr(web.esquema, "texto_del_esquema", lambda conn: "E")
    monkeypatch.setattr(web, "prompt_del_modelo", lambda url, modelo: ("", ()))  # nada horneado
    return conexion


def _con_modelo(monkeypatch, salida):
    creados = []

    def fabrica(url, modelo, *, num_ctx, omitir=0):
        falso = Falso(salida)
        falso.nombre, falso.url, falso.num_ctx, falso.omitir = modelo, url, num_ctx, omitir
        creados.append(falso)
        return falso

    monkeypatch.setattr(web, "TraductorOllama", fabrica)
    return creados


def test_main_calienta_y_sirve_en_el_puerto_8000(entorno, monkeypatch, capsys):
    creados = _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 6000))
    servidos = []
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: servidos.append((app, kw)))
    web._main(["--host", "0.0.0.0"])
    assert servidos and servidos[0][1] == {"host": "0.0.0.0", "port": 8000}
    assert creados[0].url == "http://localhost:11434" and creados[0].num_ctx == 8192
    salida = capsys.readouterr().out
    assert "falso:1b listo" in salida and "6000 de 8192" in salida and "huella" in salida
    assert "prompt en el modelo" not in salida and creados[0].omitir == 0
    assert entorno.cerrada


def _horneado(monkeypatch, *, cambiar=None):
    """Hace que `/api/show` devuelva el prompt de la app para el esquema "E" (o, con `cambiar`,
    el sistema cambiado); devuelve cuántos ejemplos hay."""
    ejemplos = instrucciones.cargar_ejemplos()
    prefijo = instrucciones.mensajes("E", ejemplos, "")[:-1]
    sistema = prefijo[0].contenido + (cambiar or "")
    monkeypatch.setattr(web, "prompt_del_modelo",
                        lambda url, modelo: (sistema, tuple(prefijo[1:])))
    return len(ejemplos)


def test_main_con_el_prompt_horneado_omite_el_prefijo_y_lo_dice(entorno, monkeypatch, capsys):
    k = _horneado(monkeypatch)
    creados = _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 400))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    web._main([])
    assert creados[0].omitir == 1 + 2 * k
    salida = capsys.readouterr().out
    assert "prompt en el modelo" in salida
    assert f"huella {instrucciones.huella('E', instrucciones.cargar_ejemplos())}" in salida


def test_main_con_otro_prompt_horneado_sale_con_dos_nombrando_la_huella(entorno, monkeypatch,
                                                                        capsys):
    _horneado(monkeypatch, cambiar=" y algo más")
    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 400))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("no debía servir"))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert instrucciones.huella("E", instrucciones.cargar_ejemplos()) in err
    assert "falso:1b" in err and "otro prompt" in err


def test_main_sale_con_dos_si_api_show_no_responde(entorno, monkeypatch, capsys):
    def caido(url, modelo):
        raise ModeloNoResponde(url, "HTTP 404: model not found")

    monkeypatch.setattr(web, "prompt_del_modelo", caido)
    creados = _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 400))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2 and not creados
    assert "model not found" in capsys.readouterr().err


def test_main_no_sirve_si_el_prompt_no_cabe(entorno, monkeypatch, capsys):
    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 7500))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("no debía servir"))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "no cabe" in capsys.readouterr().err


def test_main_sale_con_dos_si_el_modelo_no_responde(entorno, monkeypatch, capsys):
    _con_modelo(monkeypatch, ModeloNoResponde("http://localhost:11434", "ConnectError: no"))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "el modelo no responde en http://localhost:11434" in err and "ConnectError" in err


def test_main_sale_con_dos_si_la_copia_esta_caida(entorno, monkeypatch, capsys):
    def caida(dsn):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(web, "conectar", caida)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "no se puede conectar a la copia de la demo" in capsys.readouterr().err


def test_main_sale_con_dos_si_a_la_copia_le_falta_esquema(entorno, monkeypatch, capsys):
    def incompleto(conn):
        raise EsquemaIncompleto("el chat no ve: concesion")

    monkeypatch.setattr(web.esquema, "texto_del_esquema", incompleto)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "el chat no ve: concesion" in capsys.readouterr().err
    assert entorno.cerrada
