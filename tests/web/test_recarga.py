"""La recarga de la web (T2c, diseño §12.2): una comprobación como mucho por
minuto, una a la vez, sin tocar lo que sirve si algo falla. Todo sin base: el
reloj y los lectores son falsos."""

from datetime import UTC, datetime
import threading

import psycopg
import pytest

from boe_agent.db.corridas import Sello
from boe_agent.web.recarga import INTERVALO, MULTIPLO_MAXIMO, Cargado, Recarga, en_hilo
from tests.apoyo.registro import capturado

ARRANQUE = datetime(2026, 11, 14, 8, 0, tzinfo=UTC)
SELLO_A = Sello(arranque=ARRANQUE, base=16384, corrida=None)
SELLO_B = Sello(arranque=ARRANQUE, base=16384, corrida=7)
LINEA_SECRETA = "Periodo: línea que no debe llegar al registro"


def _cargado(sello, periodo=("a", "b")):
    return Cargado(sello=sello, periodo=periodo, listas_cerradas={})


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Lector:
    """Un lector que cuenta llamadas y devuelve (o lanza) lo que se le pone."""

    def __init__(self, resultado):
        self.resultado = resultado
        self.llamadas = 0

    def __call__(self):
        self.llamadas += 1
        if isinstance(self.resultado, Exception):
            raise self.resultado
        return self.resultado


def _recarga(inicial, sello, lectura=None, iniciar=lambda tarea: tarea()):
    reloj = Reloj()
    leer_sello = Lector(sello)
    leer = Lector(lectura if lectura is not None else (_cargado(SELLO_B), 1.5))
    r = Recarga(inicial, leer_sello=leer_sello, leer=leer, reloj=reloj, iniciar=iniciar)
    return r, leer_sello, leer, reloj


def test_no_comprueba_antes_del_intervalo():
    r, leer_sello, _, reloj = _recarga(_cargado(SELLO_A), SELLO_A)
    reloj.t += INTERVALO - 0.001
    r.tocar()
    assert leer_sello.llamadas == 0


def test_comprueba_justo_al_cumplirse_el_intervalo():
    r, leer_sello, _, reloj = _recarga(_cargado(SELLO_A), SELLO_A)
    reloj.t += INTERVALO
    r.tocar()
    assert leer_sello.llamadas == 1


def test_tras_una_comprobacion_espera_otro_intervalo():
    r, leer_sello, _, reloj = _recarga(_cargado(SELLO_A), SELLO_A)
    reloj.t += INTERVALO
    r.tocar()
    reloj.t += INTERVALO - 0.001
    r.tocar()
    assert leer_sello.llamadas == 1
    reloj.t += 0.001
    r.tocar()
    assert leer_sello.llamadas == 2


def test_el_mismo_sello_no_lee_nada_mas_ni_registra():
    inicial = _cargado(SELLO_A)
    r, _, leer, reloj = _recarga(inicial, SELLO_A)
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()
    assert leer.llamadas == 0
    assert r.actual is inicial
    assert eventos.todos() == []


def test_un_sello_distinto_cambia_lo_que_sirve_y_lo_cuenta():
    nuevo = _cargado(SELLO_B, periodo=(LINEA_SECRETA, "x", "y"))
    r, _, leer, reloj = _recarga(_cargado(SELLO_A), SELLO_B, lectura=(nuevo, 1.5))
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()
    assert r.actual is nuevo
    assert leer.llamadas == 1
    [e] = eventos.de("web.recarga")
    assert e["level"] == "INFO"
    assert e["cambio"] == ["corrida"]
    assert e["periodo_lineas"] == 3
    assert e["listas_s"] == 1.5
    assert isinstance(e["segundos"], float) and e["segundos"] >= 0
    assert LINEA_SECRETA not in eventos.texto


def test_el_cambio_nombra_todas_las_partes_que_difieren_en_orden():
    otro = Sello(arranque=datetime(2026, 11, 15, tzinfo=UTC), base=99, corrida=7)
    r, _, _, reloj = _recarga(_cargado(SELLO_A), otro, lectura=(_cargado(otro), 0.1))
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()
    [e] = eventos.de("web.recarga")
    assert e["cambio"] == ["arranque", "base", "corrida"]


def test_los_segundos_se_miden_desde_el_principio_de_la_comprobacion():
    reloj = Reloj()

    def leer():
        reloj.t += 2.3456
        return _cargado(SELLO_B), 1.0

    r = Recarga(_cargado(SELLO_A), leer_sello=lambda: SELLO_B, leer=leer, reloj=reloj,
                iniciar=lambda tarea: tarea())
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()
    [e] = eventos.de("web.recarga")
    assert e["segundos"] == pytest.approx(2.346, abs=1e-9)


def test_si_falla_el_sello_se_conserva_lo_que_hay_y_no_se_filtra_el_mensaje():
    inicial = _cargado(SELLO_A)
    r, leer_sello, leer, reloj = _recarga(inicial, psycopg.OperationalError("MARCA-SECRETA"))
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()
    assert r.actual is inicial
    [e] = eventos.de("web.recarga_fallida")
    assert e["level"] == "WARNING"
    assert e["paso"] == "sello" and e["excepcion"] == "OperationalError"
    assert "MARCA-SECRETA" not in eventos.texto
    assert leer.llamadas == 0
    # el siguiente intento, pasada la espera doblada, se hace y recarga
    leer_sello.resultado = SELLO_B
    reloj.t += 2 * INTERVALO   # tras un fallo, la espera se dobla
    r.tocar()
    assert leer_sello.llamadas == 2
    assert r.actual.sello == SELLO_B


def test_si_falla_la_lectura_se_conserva_lo_que_hay_y_se_reintenta():
    inicial = _cargado(SELLO_A)
    r, _, leer, reloj = _recarga(inicial, SELLO_B,
                                 lectura=psycopg.OperationalError("MARCA-SECRETA"))
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()
    assert r.actual is inicial
    [e] = eventos.de("web.recarga_fallida")
    assert e["paso"] == "lectura" and e["excepcion"] == "OperationalError"
    assert "MARCA-SECRETA" not in eventos.texto
    nuevo = _cargado(SELLO_B)
    leer.resultado = (nuevo, 0.2)
    reloj.t += 2 * INTERVALO   # tras un fallo, la espera se dobla
    r.tocar()
    assert leer.llamadas == 2
    assert r.actual is nuevo


def test_una_excepcion_cualquiera_no_escapa_del_hilo():
    r, _, _, reloj = _recarga(_cargado(SELLO_A), RuntimeError("x"))
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()
    assert eventos.de("web.recarga_fallida")[0]["excepcion"] == "RuntimeError"


def test_un_hilo_que_no_arranca_no_rompe_la_peticion_ni_la_siguiente_comprobacion():
    # Revisión de la tarea 2: sin limpiar la marca, ninguna comprobación volvería a empezar.
    intentos = []

    def iniciar(tarea):
        intentos.append(tarea)
        if len(intentos) == 1:
            raise RuntimeError("MARCA-SECRETA: can't start new thread")
        tarea()

    r, leer_sello, _, reloj = _recarga(_cargado(SELLO_A), SELLO_B, iniciar=iniciar)
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()                                   # no lanza
    [e] = eventos.de("web.recarga_fallida")
    assert e["paso"] == "hilo" and e["excepcion"] == "RuntimeError"
    assert "MARCA-SECRETA" not in eventos.texto and leer_sello.llamadas == 0
    reloj.t += 2 * INTERVALO   # tras un fallo, la espera se dobla
    r.tocar()
    assert len(intentos) == 2 and r.actual.sello == SELLO_B


def test_un_fallo_tras_leer_tampoco_escapa_ni_deja_la_marca():
    # Una lectura que devuelve algo que no es un `Cargado` falla después de leer.
    r, _, leer, reloj = _recarga(_cargado(SELLO_A), SELLO_B, lectura=("no es un par",))
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()
    assert eventos.de("web.recarga_fallida")[0]["paso"] == "lectura"
    leer.resultado = (_cargado(SELLO_B), 0.1)
    reloj.t += 2 * INTERVALO   # tras un fallo, la espera se dobla
    r.tocar()
    assert r.actual.sello == SELLO_B


def test_dos_toques_con_una_comprobacion_en_marcha_inician_una_sola():
    pendientes = []
    r, _, _, reloj = _recarga(_cargado(SELLO_A), SELLO_A, iniciar=pendientes.append)
    reloj.t += INTERVALO
    r.tocar()
    reloj.t += INTERVALO * 5
    r.tocar()
    assert len(pendientes) == 1


def test_al_acabar_la_comprobacion_se_puede_iniciar_otra_pasado_el_intervalo():
    pendientes = []
    r, _, _, reloj = _recarga(_cargado(SELLO_A), SELLO_A, iniciar=pendientes.append)
    reloj.t += INTERVALO
    r.tocar()
    pendientes[0]()
    reloj.t += INTERVALO
    r.tocar()
    assert len(pendientes) == 2


def test_la_marca_de_en_marcha_se_limpia_aunque_la_comprobacion_falle():
    pendientes = []
    r, _, _, reloj = _recarga(_cargado(SELLO_A), RuntimeError("x"), iniciar=pendientes.append)
    reloj.t += INTERVALO
    r.tocar()
    pendientes[0]()
    reloj.t += 2 * INTERVALO   # tras un fallo, la espera se dobla
    r.tocar()
    assert len(pendientes) == 2


def test_sin_sello_no_se_comprueba_nunca():
    r, leer_sello, leer, reloj = _recarga(_cargado(None), SELLO_B)
    for _ in range(3):
        reloj.t += INTERVALO * 100
        r.tocar()
    assert leer_sello.llamadas == 0 and leer.llamadas == 0


def test_en_hilo_corre_la_tarea_en_un_hilo_demonio_con_nombre():
    visto = {}
    hecho = threading.Event()

    def tarea():
        hilo = threading.current_thread()
        visto["nombre"], visto["demonio"] = hilo.name, hilo.daemon
        hecho.set()

    en_hilo(tarea)
    assert hecho.wait(5)
    assert visto == {"nombre": "boe-recarga", "demonio": True}
    for h in threading.enumerate():
        if h.name == "boe-recarga":
            h.join(5)


# --- La espera tras un fallo (revisión del líder, N-1) ------------------------------------


def test_tras_un_fallo_la_espera_se_dobla_y_un_acierto_la_devuelve():
    r, leer_sello, leer, reloj = _recarga(_cargado(SELLO_A), RuntimeError("x"))
    reloj.t += INTERVALO
    with capturado() as eventos:
        r.tocar()                                   # falla: la espera pasa a dos intervalos
    assert eventos.de("web.recarga_fallida")[0]["espera_s"] == 2 * INTERVALO
    reloj.t += 2 * INTERVALO - 0.001
    r.tocar()
    assert leer_sello.llamadas == 1
    reloj.t += 0.001
    r.tocar()                                       # falla otra vez: cuatro intervalos
    assert leer_sello.llamadas == 2
    reloj.t += 4 * INTERVALO - 0.001
    r.tocar()
    assert leer_sello.llamadas == 2
    leer_sello.resultado = SELLO_A                  # la copia vuelve a contestar
    reloj.t += 0.001
    r.tocar()
    assert leer_sello.llamadas == 3
    reloj.t += INTERVALO                            # un acierto devuelve la espera a uno
    r.tocar()
    assert leer_sello.llamadas == 4 and leer.llamadas == 0


def test_la_espera_no_pasa_de_su_tope():
    r, leer_sello, _, reloj = _recarga(_cargado(SELLO_A), RuntimeError("x"))
    tope = INTERVALO * MULTIPLO_MAXIMO
    reloj.t += INTERVALO
    for _ in range(10):                             # 2, 4, ... hasta el tope, y se queda
        with capturado() as eventos:
            r.tocar()
        reloj.t += tope
    assert eventos.de("web.recarga_fallida")[0]["espera_s"] == tope
    assert leer_sello.llamadas == 10


def test_una_recarga_que_acaba_bien_devuelve_la_espera_a_un_intervalo():
    r, leer_sello, leer, reloj = _recarga(
        _cargado(SELLO_A), SELLO_B, lectura=psycopg.OperationalError("x"))
    reloj.t += INTERVALO
    r.tocar()                                       # la lectura falla: dos intervalos
    leer.resultado = (_cargado(SELLO_B), 0.1)
    reloj.t += 2 * INTERVALO
    r.tocar()                                       # recarga
    assert r.actual.sello == SELLO_B and leer_sello.llamadas == 2
    reloj.t += INTERVALO
    r.tocar()
    assert leer_sello.llamadas == 3
