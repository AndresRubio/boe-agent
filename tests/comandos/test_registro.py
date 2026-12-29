"""El sobre de cada línea del registro y el ciclo de un comando (diseño
2026-10-20-registro). Sin base ni red."""

import io
import json
import logging

import pytest

from boe_agent.comandos import registro
from boe_agent.db.cerrojo import CorridaEnCurso
from tests.apoyo.registro import capturado

log = logging.getLogger("boe_agent.prueba")


def test_una_linea_json_con_su_sobre_y_sus_campos():
    with capturado("barrido") as eventos:
        log.info("barrido.dia", extra={"campos": {"ventana": "2025-01-03", "registros": 12}})
    [linea] = eventos.texto.splitlines()
    datos = json.loads(linea)
    assert linea.startswith("{")
    assert datos["evento"] == "barrido.dia" and datos["level"] == "INFO"
    assert datos["logger"] == "boe_agent.prueba" and datos["componente"] == "barrido"
    assert len(datos["ejecucion"]) == 12 and datos["ts"].endswith("Z")
    assert datos["ventana"] == "2025-01-03" and datos["registros"] == 12


def test_un_campo_no_reescribe_el_sobre():
    with capturado("web") as eventos:
        log.info("x", extra={"campos": {"ts": "ayer", "componente": "otro", "n": 1}})
    [datos] = eventos.todos()
    assert datos["ts"] != "ayer" and datos["componente"] == "web" and datos["n"] == 1


def test_una_excepcion_deja_su_clase_y_no_su_mensaje():
    with capturado() as eventos:
        try:
            raise ValueError("postgresql://usuario:clave@host/boe")
        except ValueError:
            log.error("fallo", exc_info=True)
    [datos] = eventos.todos()
    assert datos["excepcion"] == "ValueError" and "clave" not in eventos.texto


def test_lo_que_no_es_json_sale_como_texto():
    from datetime import date
    from decimal import Decimal

    with capturado() as eventos:
        log.info("x", extra={"campos": {"dia": date(2025, 1, 3), "importe": Decimal("1.50")}})
    [datos] = eventos.todos()
    assert datos["dia"] == "2025-01-03" and datos["importe"] == "1.50"


def test_configurar_dos_veces_no_duplica_las_lineas():
    with capturado() as eventos:
        segundo = io.StringIO()
        registro.configurar("otra", flujo=segundo, entorno={})
        log.info("una")
    assert eventos.texto == "" and len(segundo.getvalue().splitlines()) == 1


def test_el_nivel_sale_del_entorno_y_uno_raro_para():
    with capturado(nivel="WARNING") as eventos:
        log.info("se calla")
        log.warning("sale")
    assert [e["evento"] for e in eventos.todos()] == ["sale"]
    with pytest.raises(SystemExit, match=registro.VARIABLE_NIVEL):
        registro.configurar("x", flujo=io.StringIO(), entorno={registro.VARIABLE_NIVEL: "MUCHO"})


@pytest.fixture
def correr(monkeypatch):
    """`registro.correr` hacia el búfer de `capturado`: `correr` configura el
    registro hacia stderr, así que aquí `configurar` no hace nada y vale el de
    `capturado`. Devuelve las líneas, también si `principal` lanza."""
    def correr_(principal, lanza=None, **opciones):
        with capturado() as eventos, monkeypatch.context() as parche:
            parche.setattr(registro, "configurar", lambda componente: "prueba")
            if lanza is None:
                registro.correr("prueba", principal, uso="uso: prueba", **opciones)
            else:
                with pytest.raises(lanza):
                    registro.correr("prueba", principal, uso="uso: prueba", **opciones)
        return eventos.todos()

    return correr_


def test_correr_un_comando_que_acaba_bien(correr):
    instantes = iter([10.0, 12.5])
    inicio, fin = correr(lambda: None, argumentos=["2025-01-01", "2025-01-31"],
                         reloj=lambda: next(instantes))
    assert inicio["evento"] == "comando.inicio"
    assert inicio["argumentos"] == ["2025-01-01", "2025-01-31"] and isinstance(inicio["pid"], int)
    assert fin["evento"] == "comando.fin" and fin["salida"] == 0 and fin["segundos"] == 2.5
    assert fin["level"] == "INFO"


def test_sin_argumentos_no_se_registran(correr):
    # `buscar` y `ficha` reciben lo que alguien tecleó.
    inicio, _fin = correr(lambda: None)
    assert "argumentos" not in inicio


@pytest.mark.parametrize("codigo, salida", ((2, 2), ("faltan variables", 1), (None, 0)))
def test_correr_registra_el_codigo_de_salida(correr, codigo, salida):
    def principal():
        raise SystemExit(codigo)

    *_, fin = correr(principal, lanza=SystemExit)
    assert fin["evento"] == "comando.fin" and fin["salida"] == salida
    assert fin["level"] == ("INFO" if salida == 0 else "ERROR")


def test_una_excepcion_sin_capturar_deja_su_clase_y_salida_1(correr):
    def principal():
        raise KeyError("x")

    lineas = correr(principal, lanza=KeyError)
    assert [e["evento"] for e in lineas] == ["comando.inicio", "comando.excepcion", "comando.fin"]
    assert lineas[1]["excepcion"] == "KeyError" and lineas[2]["salida"] == 1


def _no_corre():
    raise AssertionError("corrió el comando")


@pytest.mark.parametrize("opcion", ["-h", "--help"])
def test_pedir_la_ayuda_imprime_el_uso_y_no_corre_ni_registra_nada(
        correr, monkeypatch, capsys, opcion):
    monkeypatch.setattr("sys.argv", ["prueba", opcion])
    assert correr(_no_corre) == []
    assert capsys.readouterr().out == "uso: prueba\n"


def test_un_argumento_de_mas_ensena_el_uso_y_no_corre(correr, monkeypatch):
    monkeypatch.setattr("sys.argv", ["prueba", "2025-01"])
    lineas = correr(_no_corre, lanza=SystemExit, sin_argumentos=True)
    assert [e["evento"] for e in lineas] == ["comando.inicio", "comando.fin"]
    assert lineas[-1]["salida"] == 1


def test_un_comando_con_argumentos_recibe_los_suyos(correr, monkeypatch):
    monkeypatch.setattr("sys.argv", ["prueba", "2025-01"])
    assert [e["evento"] for e in correr(lambda: None)] == ["comando.inicio", "comando.fin"]


def test_una_corrida_en_curso_sale_con_3_lo_dice_y_no_es_una_caida(correr, capsys):
    """Diseño T1 §2.8: un comando a mano que encuentra el cerrojo tomado sale
    con 3 y dice por qué. No es una caída: WARNING, como una parada pedida."""
    def principal():
        raise CorridaEnCurso("otra sesión tiene el cerrojo de corrida")

    lineas = correr(principal, lanza=SystemExit)

    assert lineas[-1]["evento"] == "comando.fin" and lineas[-1]["salida"] == 3
    assert lineas[-1]["level"] == "WARNING"
    assert "comando.excepcion" not in [e["evento"] for e in lineas]
    assert "CorridaEnCurso: otra sesión tiene el cerrojo de corrida" in capsys.readouterr().err


def test_una_corrida_en_curso_sale_con_el_codigo_de_salida_3(monkeypatch):
    def principal():
        raise CorridaEnCurso("otra sesión")

    with capturado(), monkeypatch.context() as parche:
        parche.setattr(registro, "configurar", lambda componente: "prueba")
        with pytest.raises(SystemExit) as salida:
            registro.correr("prueba", principal, uso=None)
    assert salida.value.code == registro.SALIDA_CORRIDA_EN_CURSO == 3


def _python(*argumentos):
    import subprocess
    import sys

    return subprocess.run([sys.executable, *argumentos], capture_output=True, text=True,
                          timeout=120, check=False)


def test_sin_configurar_un_warning_no_sale_por_stderr_fuera_de_pytest():
    # En un proceso propio, sin el manejador que pytest cuelga del raíz: sin el
    # `NullHandler` del paquete, `logging` escribiría este WARNING por stderr.
    hecho = _python("-c", "import logging, boe_agent;"
                          " logging.getLogger('boe_agent.red.cliente').warning('http.reintento')")
    assert hecho.returncode == 0 and hecho.stderr == ""


def test_un_comando_de_verdad_deja_su_inicio_y_su_fin_por_stderr():
    # `evaluar_ruta` no abre base ni red: el bloque `__main__` entero, de punta a punta.
    hecho = _python("-m", "boe_agent.comandos.evaluar_ruta")
    assert hecho.returncode == 0
    lineas = [json.loads(linea) for linea in hecho.stderr.splitlines() if linea.startswith("{")]
    assert [e["evento"] for e in lineas] == ["comando.inicio", "comando.fin"]
    assert {e["componente"] for e in lineas} == {"evaluar_ruta"}
    assert len({e["ejecucion"] for e in lineas}) == 1 and lineas[-1]["salida"] == 0
    assert '"evento"' not in hecho.stdout                 # la salida de siempre, sin registro


def _comandos_con_logger():
    from pathlib import Path

    import boe_agent.comandos as paquete

    carpeta = Path(paquete.__file__).parent
    return sorted(p for p in carpeta.glob("*.py") if "logging.getLogger(" in p.read_text())


@pytest.mark.parametrize("fichero", _comandos_con_logger(), ids=lambda p: p.stem)
def test_el_logger_de_un_comando_cuelga_del_proyecto_tambien_bajo_python_m(fichero):
    # Con `python -m`, el módulo se llama `__main__`: un `getLogger(__name__)` cae
    # fuera de `boe_agent` y sus eventos no llegan al manejador (revisión,
    # 2026-10-20). `run_path` con otro nombre reproduce justo eso sin correr `_main`.
    import runpy

    espacio = runpy.run_path(str(fichero), run_name="__main_de_prueba__")
    assert espacio["log"].name == f"boe_agent.comandos.{fichero.stem}"


def test_un_sigterm_deja_su_comando_fin_con_143():
    import signal
    import subprocess
    import sys

    guion = ("import time\nfrom boe_agent.comandos import registro\n"
             "registro.correr('prueba', lambda: (print('listo', flush=True), time.sleep(30)), uso=None)\n")
    proceso = subprocess.Popen([sys.executable, "-c", guion], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        assert proceso.stdout.readline().strip() == "listo"
        proceso.send_signal(signal.SIGTERM)
        _salida, error = proceso.communicate(timeout=20)
    finally:
        proceso.kill()
    lineas = [json.loads(linea) for linea in error.splitlines() if linea.startswith("{")]
    assert proceso.returncode == 143
    assert lineas[-1]["evento"] == "comando.fin" and lineas[-1]["salida"] == 143
    assert lineas[-1]["level"] == "WARNING"            # una parada pedida, no una caída
