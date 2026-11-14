"""`web.app.leer_cargado`: la secuencia que lee lo recargable, sin base (T2c, diseño §12.2)."""

from datetime import UTC, datetime

from boe_agent.db import corridas
from boe_agent.pregunta import esquema
from boe_agent.web import app as web_app

SELLO = corridas.Sello(arranque=datetime(2026, 11, 14, 8, 0, tzinfo=UTC), base=16384, corrida=3)
LISTAS = {"nivel1": {"concesion": frozenset({"ESTADO"})}}


class _Conexion:
    def __init__(self, nombre, pasos):
        self.nombre, self.pasos = nombre, pasos

    def rollback(self):
        self.pasos.append(("rollback", self.nombre))


class _Reloj:
    def __init__(self):
        self.ahora = 100.0

    def __call__(self):
        return self.ahora


def _preparar(monkeypatch, pasos, reloj=None):
    def sello(conn):
        pasos.append(("sello", conn.nombre))
        if reloj is not None:
            reloj.ahora += 1.0      # no cuenta: va antes de las listas
        return SELLO

    def periodo(conn):
        pasos.append(("periodo", conn.nombre))
        if reloj is not None:
            reloj.ahora += 4.0      # no cuenta
        return ("## periodo: x",)

    def listas(conn):
        pasos.append(("listas", conn.nombre))
        if reloj is not None:
            reloj.ahora += 2.5
        return LISTAS

    monkeypatch.setattr(corridas, "sello", sello)
    monkeypatch.setattr(web_app, "leer_periodo_cargado", periodo)
    monkeypatch.setattr(esquema, "listas_cerradas", listas)


def test_lee_el_sello_primero_y_deshace_antes_del_periodo_y_las_listas(monkeypatch):
    # Por qué el sello primero: lo que se lee después sólo puede ser más nuevo que él, y la
    # recarga siguiente vería la diferencia; leído después, un cambio quedaría escondido.
    pasos: list = []
    _preparar(monkeypatch, pasos)
    cargado, _ = web_app.leer_cargado(_Conexion("paginas", pasos), _Conexion("chat", pasos))
    assert pasos == [("sello", "paginas"), ("rollback", "paginas"), ("periodo", "paginas"),
                     ("listas", "chat")]
    assert (cargado.sello, cargado.periodo, cargado.listas_cerradas) == (
        SELLO, ("## periodo: x",), LISTAS)


def test_cuenta_en_milesimas_solo_las_listas(monkeypatch):
    reloj = _Reloj()
    _preparar(monkeypatch, [], reloj)
    _, listas_s = web_app.leer_cargado(_Conexion("p", []), _Conexion("c", []), reloj=reloj)
    assert listas_s == 2.5
