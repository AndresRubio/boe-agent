"""El punto de entrada de la demo, sin servir nada (diseño §5.4)."""

from datetime import UTC, datetime

import psycopg
import pytest

from boe_agent.comandos import web
from boe_agent.db import corridas
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.pregunta import instrucciones
from tests.apoyo.registro import capturado
from boe_agent.pregunta.traductor import (
    ModeloNoResponde, SalidaNoValida, Traduccion,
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


#: El sello que "lee" la copia de los tests de `_main`.
SELLO = corridas.Sello(arranque=datetime(2026, 11, 14, 8, 0, tzinfo=UTC), base=16384, corrida=5)


class _Conexion:
    cerrada = False

    def rollback(self):
        pass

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
    monkeypatch.setattr(web.esquema, "listas_cerradas", lambda conn: {"nivel1": {"concesion": frozenset({"ESTADO"})}})
    monkeypatch.setattr(web, "prompt_del_modelo", lambda url, modelo: ("", ()))  # nada horneado
    from boe_agent.web import app as web_app
    monkeypatch.setattr(web_app, "leer_periodo_cargado", lambda conn: ("## periodo: x",))
    monkeypatch.setattr(corridas, "sello", lambda conn: SELLO)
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
    # Sin el registro de accesos de uvicorn (G1 §2.6): imprimiría la URL con la pregunta.
    assert servidos and servidos[0][1] == {"host": "0.0.0.0", "port": 8000, "access_log": False}
    assert creados[0].url == "http://localhost:11434" and creados[0].num_ctx == 8192
    salida = capsys.readouterr().out
    assert "falso:1b listo" in salida and "6000 de 8192" in salida and "huella" in salida
    assert "prompt en el modelo" not in salida and creados[0].omitir == 0
    assert entorno.cerrada


def test_main_deja_web_listo_con_el_modelo_y_los_limites(entorno, monkeypatch):
    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 6000))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setenv("BOE_DEMO_PREGUNTAS_POR_MINUTO", "2")
    with capturado() as eventos:
        web._main([])
    [listo] = eventos.de("web.listo")
    assert listo["modelo"] == "falso:1b" and listo["fichas"] == 6000 and listo["num_ctx"] == 8192
    assert len(listo["huella"]) == 12 and listo["prompt_en_el_modelo"] is False
    assert listo["por_minuto"] == 2 and "coste_maximo" in listo
    assert "dsn-paginas" not in eventos.texto and "dsn-chat" not in eventos.texto   # sin los DSN


class _Reloj:
    """Sólo avanza cuando un paso sustituido dice cuánto tardó: las cuentas salen exactas."""

    def __init__(self):
        self.ahora = 1000.0

    def __call__(self):
        return self.ahora

    def paso(self, segundos, devuelve):
        def hacer(*args, **kwargs):
            self.ahora += segundos
            return devuelve

        return hacer


def test_main_dice_en_web_listo_cuanto_tardo_el_arranque_y_las_listas(entorno, monkeypatch):
    # Cada paso tarda una potencia de dos: si la cuenta se deja uno, el total dice cuál.
    from boe_agent.web import app as web_app

    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 6000))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    reloj = _Reloj()
    monkeypatch.setattr(web, "conectar", reloj.paso(1.0, entorno))   # dos veces: chat y páginas
    monkeypatch.setattr(web.esquema, "texto_del_esquema", reloj.paso(4.0, "E"))
    monkeypatch.setattr(web.esquema, "listas_cerradas", reloj.paso(8.1254, {"nivel1": {}}))
    monkeypatch.setattr(web_app, "leer_periodo_cargado", reloj.paso(16.0, ("## periodo: x",)))
    monkeypatch.setattr(web, "calentar", reloj.paso(32.0, 6000))
    monkeypatch.setattr(web_app, "crear_app", reloj.paso(64.0, object()))   # tras el evento
    with capturado() as eventos:
        web._main([], reloj=reloj)
    [listo] = eventos.de("web.listo")
    assert listo["listas_s"] == 8.125      # sólo las listas, en milésimas
    assert listo["arranque_s"] == 62.125   # 1 + 1 + 4 + 8.1254 + 16 + 32, sin `crear_app`


def test_web_listo_cuenta_las_lineas_del_periodo_y_no_las_lleva(entorno, monkeypatch):
    # Salen de `v_cobertura`, y un evento no lleva filas de la base. La app sí recibe el
    # bloque: es con lo que acaba cada tarjeta del chat (B8).
    from boe_agent.web import app as web_app

    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 6000))
    configuraciones = _configuraciones(monkeypatch)
    bloque = ("## periodo: todo lo cargado", "las fechas", "enero: 41178 de 41178")
    monkeypatch.setattr(web_app, "leer_periodo_cargado", lambda conn: bloque)
    with capturado() as eventos:
        web._main([])
    [listo] = eventos.de("web.listo")
    assert listo["periodo_lineas"] == 3 and "periodo" not in listo
    assert not any(linea in eventos.texto for linea in bloque)
    assert configuraciones[0].cargado.periodo == bloque


def test_main_pasa_los_limites_del_entorno_a_la_app(entorno, monkeypatch):
    # G1: la puerta de coste, el cupo y la cabecera de la dirección vienen del entorno.
    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 6000))
    import uvicorn

    from boe_agent.web import app as web_app
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    configuraciones = []
    monkeypatch.setattr(web_app, "crear_app",
                        lambda config: configuraciones.append(config) or object())
    for variable, valor in (("BOE_DEMO_COSTE_MAXIMO", "5"), ("BOE_DEMO_PREGUNTAS_POR_MINUTO", "2"),
                            ("BOE_DEMO_PREGUNTAS_POR_DIA", "3"), ("BOE_DEMO_CABECERA_IP", "X-Real-IP")):
        monkeypatch.setenv(variable, valor)
    web._main([])
    (config,) = configuraciones
    assert (config.coste_maximo, config.cabecera_ip) == (5.0, "X-Real-IP")
    assert (config.cupo.por_minuto, config.cupo.por_dia) == (2, 3)
    # D4: las listas cerradas, leídas de la copia al arrancar, llegan a la app.
    assert config.cargado.listas_cerradas == {"nivel1": {"concesion": frozenset({"ESTADO"})}}


def test_los_limites_por_defecto_y_uno_mal_escrito():
    limites = web.limites_del_entorno({})
    assert limites == {"coste_maximo": 10_000_000.0, "por_minuto": 6, "por_dia": 500,
                       "cabecera_ip": ""}
    with pytest.raises(ValueError, match="BOE_DEMO_PREGUNTAS_POR_DIA"):
        web.limites_del_entorno({"BOE_DEMO_PREGUNTAS_POR_DIA": "muchas"})
    with pytest.raises(ValueError, match="BOE_DEMO_PREGUNTAS_POR_MINUTO"):
        web.limites_del_entorno({"BOE_DEMO_PREGUNTAS_POR_MINUTO": "0"})   # cero sería ninguna
    for crudo in ("nan", "inf", "-1", "mucho"):                            # apagarían la puerta
        with pytest.raises(ValueError, match="BOE_DEMO_COSTE_MAXIMO"):
            web.limites_del_entorno({"BOE_DEMO_COSTE_MAXIMO": crudo})
    assert web.limites_del_entorno({"BOE_DEMO_COSTE_MAXIMO": "0"})["coste_maximo"] == 0.0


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


def test_main_sale_con_dos_si_la_lectura_de_las_listas_no_acaba(entorno, monkeypatch, capsys):
    # `QueryCanceled` es un `OperationalError`: sin él sería una traza y la salida 1.
    def cancelada(conn):
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(web.esquema, "listas_cerradas", cancelada)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "no se puede leer la copia de la demo" in err and "statement timeout" in err
    assert entorno.cerrada


# --- B8: el periodo de los datos se lee una vez, al arrancar, con el rol de las páginas ---


def _configuraciones(monkeypatch):
    import uvicorn

    from boe_agent.web import app as web_app
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    configuraciones = []
    monkeypatch.setattr(web_app, "crear_app",
                        lambda config: configuraciones.append(config) or object())
    return configuraciones


def test_main_lee_el_periodo_una_vez_con_el_rol_de_las_paginas(entorno, monkeypatch):
    from boe_agent.web import app as web_app

    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 6000))
    configuraciones = _configuraciones(monkeypatch)
    abiertas = []

    def conectar(dsn):
        abiertas.append((dsn, _Conexion()))
        return abiertas[-1][1]

    lecturas = []
    monkeypatch.setattr(web, "conectar", conectar)
    monkeypatch.setattr(web_app, "leer_periodo_cargado",
                        lambda conn: lecturas.append(conn) or ("## periodo: leído",))
    web._main([])
    (config,) = configuraciones
    assert config.cargado.periodo == ("## periodo: leído",)
    (paginas,) = [conn for dsn, conn in abiertas if dsn == "dsn-paginas"]
    assert lecturas == [paginas] and paginas.cerrada


@pytest.mark.parametrize("fallo, mensaje", (
    (EsquemaIncompleto("faltan: v_cobertura"), "faltan: v_cobertura"),
    # Ya conectó: lo que falló es la lectura, y con la caché fría suele ser el límite del rol.
    (psycopg.errors.QueryCanceled("canceling statement due to statement timeout"),
     "no se puede leer la copia"),
))
def test_main_sale_con_dos_si_el_periodo_no_se_puede_leer(entorno, monkeypatch, capsys,
                                                         fallo, mensaje):
    from boe_agent.web import app as web_app

    def falla(conn):
        raise fallo

    monkeypatch.setattr(web_app, "leer_periodo_cargado", falla)
    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("no debía servir"))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert mensaje in capsys.readouterr().err
    assert entorno.cerrada


# --- T2c: el sello de la copia se lee antes que el periodo y llega a la app ------------------


def test_main_lee_el_sello_con_las_paginas_antes_del_periodo_y_lo_pasa_a_la_app(
        entorno, monkeypatch):
    # Por qué antes: lo que se lee después del sello sólo puede ser más nuevo que él, y la
    # recarga compara sellos; un sello leído después del periodo podría esconder un cambio.
    from boe_agent.web import app as web_app

    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 6000))
    configuraciones = _configuraciones(monkeypatch)
    abiertas = []

    def conectar(dsn):
        abiertas.append((dsn, _Conexion()))
        return abiertas[-1][1]

    orden = []
    monkeypatch.setattr(web, "conectar", conectar)
    monkeypatch.setattr(corridas, "sello", lambda conn: orden.append(("sello", conn)) or SELLO)
    monkeypatch.setattr(web_app, "leer_periodo_cargado",
                        lambda conn: orden.append(("periodo", conn)) or ("## periodo: leído",))
    web._main([])
    (config,) = configuraciones
    assert config.cargado.sello == SELLO
    (paginas,) = [conn for dsn, conn in abiertas if dsn == "dsn-paginas"]
    assert orden == [("sello", paginas), ("periodo", paginas)]


def test_main_abre_las_paginas_antes_que_el_chat_y_cierra_las_dos(entorno, monkeypatch):
    _con_modelo(monkeypatch, Traduccion("SELECT 1", "x", "{}", 6000))
    _configuraciones(monkeypatch)
    abiertas = []

    def conectar(dsn):
        abiertas.append((dsn, _Conexion()))
        return abiertas[-1][1]

    monkeypatch.setattr(web, "conectar", conectar)
    web._main([])
    assert [dsn for dsn, _ in abiertas] == ["dsn-paginas", "dsn-chat"]
    assert all(conn.cerrada for _, conn in abiertas)


def test_main_si_el_chat_no_conecta_cierra_las_paginas_y_sale_con_dos(entorno, monkeypatch,
                                                                      capsys):
    paginas = _Conexion()

    def conectar(dsn):
        if dsn == "dsn-chat":
            raise psycopg.OperationalError("connection refused")
        return paginas

    monkeypatch.setattr(web, "conectar", conectar)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2 and paginas.cerrada
    assert "no se puede conectar a la copia de la demo" in capsys.readouterr().err


def test_main_si_falla_la_lectura_del_sello_sale_con_dos_y_cierra_las_dos(entorno, monkeypatch,
                                                                         capsys):
    abiertas = []

    def conectar(dsn):
        abiertas.append(_Conexion())
        return abiertas[-1]

    def cae(conn):
        raise psycopg.OperationalError("server closed the connection")

    monkeypatch.setattr(web, "conectar", conectar)
    monkeypatch.setattr(corridas, "sello", cae)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "no se puede leer la copia de la demo" in capsys.readouterr().err
    assert len(abiertas) == 2 and all(conn.cerrada for conn in abiertas)
