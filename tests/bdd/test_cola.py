"""Bindings de pytest-bdd para la unidad O1 ("ningún día se pierde en
silencio"): un día fallido vuelve a ser reclamable sólo cuando ha pasado su
espera, el quinto fallo lo imprime `comandos.cola` como `dead_letter` y la
fila sigue en la tabla, y un arrendamiento caducado se retoma sin contar
intento. Criterios O1-C2, O1-C3 (por el conductor) y O1-C6 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-o1-cola-design.md` §2.2-§2.4, §5).

## La regla que ordena todos los pasos de este fichero

Cada `Then` lanza su propio `SELECT` o su propio `reclamar`, o lee su propia
salida capturada; los `Given` siembran por `db/cola.py` con `ahora` fijado a
mano, sin dormir. La fuente del escenario 2 se escribe aquí: un transporte
que se corta en cada petición, sin importar las fuentes falsas de
`tests/comandos/`, para que el escenario se entienda leyendo este fichero.
No sale ni un socket.
"""

import sys
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.comandos import cola as comando_cola
from boe_agent.db import cola
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.red.cliente import Cliente

scenarios("features/unidades/unidad-o1-ningun-dia-se-pierde-en-silencio.feature")

VENTANA = "2026-01-30"
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
UN_MICRO = timedelta(microseconds=1)


class _ConexionQueNoSeCierra:
    """`_main` cierra la conexión que abre; el `Then` necesita seguir
    leyendo la base después."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _transporte_cortado(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("")


def _fila(conn) -> tuple | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT estado, intentos FROM cola_de_trabajo "
            "WHERE fuente = 'bdns' AND ventana = %s",
            (VENTANA,),
        )
        fila = cur.fetchone()
    conn.rollback()
    return fila


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


# ---------------------------------------------------------------------------
# Given
# ---------------------------------------------------------------------------


@given("a bdns day queued and claimed at T0", target_fixture="contexto")
def _encolado_y_reclamado(conn):
    cola.encolar(conn, fuente="bdns", ventanas=[VENTANA], ahora=T0)
    conn.commit()
    [trabajo] = cola.reclamar(conn, fuente="bdns", ahora=T0)
    return {"trabajo": trabajo}


@given("a bdns day that has already failed four times", target_fixture="contexto")
def _cuatro_fallos(conn):
    # En el pasado a propósito: `procesar` reclama con el reloj de Postgres,
    # y la cuarta espera (40 min desde el cuarto fallo) ya ha vencido.
    antes = datetime(2025, 1, 1, tzinfo=timezone.utc)
    cola.encolar(conn, fuente="bdns", ventanas=[VENTANA], ahora=antes)
    conn.commit()
    for n in range(cola.MAXIMO_INTENTOS - 1):
        instante = antes + timedelta(days=n)
        [trabajo] = cola.reclamar(conn, fuente="bdns", ahora=instante)
        cola.fallar(conn, trabajo, error="caída previa", ahora=instante)
    assert _fila(conn) == ("fallido", cola.MAXIMO_INTENTOS - 1)
    return {}


@given(
    "a bdns day that failed once and was claimed again at T1",
    target_fixture="contexto",
)
def _reclamado_tras_un_fallo(conn):
    cola.encolar(conn, fuente="bdns", ventanas=[VENTANA], ahora=T0)
    conn.commit()
    [trabajo] = cola.reclamar(conn, fuente="bdns", ahora=T0)
    cola.fallar(conn, trabajo, error="caída", ahora=T0)
    t1 = T0 + cola.ESPERA_BASE
    [retomado] = cola.reclamar(conn, fuente="bdns", ahora=t1)
    # Y aquí el proceso "muere": nadie completa ni falla el reclamo.
    return {"t1": t1, "trabajo": retomado}


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when("it fails at T0")
def _falla(conn, contexto):
    assert cola.fallar(conn, contexto["trabajo"], error="caída", ahora=T0) == "fallido"


@when("cola procesar bdns runs against a source whose transport is cut")
def _procesar(conn, contexto, monkeypatch, capsys):
    monkeypatch.setattr(comando_cola, "conectar", lambda: _ConexionQueNoSeCierra(conn))
    monkeypatch.setattr(
        comando_cola,
        "Cliente",
        lambda: Cliente(transport=httpx.MockTransport(_transporte_cortado), reintentos=1),
    )
    monkeypatch.setattr(sys, "argv", ["cola", "procesar", "bdns"])
    codigo = 0
    try:
        comando_cola._main()
    except SystemExit as salida:
        codigo = salida.code
    contexto["codigo"] = codigo
    contexto["salida"] = capsys.readouterr().out


# ---------------------------------------------------------------------------
# Then
# ---------------------------------------------------------------------------


@then("nothing is claimable one microsecond before T0 plus 5 minutes")
def _nada_antes_de_la_espera(conn):
    assert cola.reclamar(conn, fuente="bdns", ahora=T0 + cola.ESPERA_BASE - UN_MICRO) == []


@then("the day is claimed at T0 plus 5 minutes carrying one attempt")
def _reclamado_tras_la_espera(conn):
    assert cola.reclamar(conn, fuente="bdns", ahora=T0 + timedelta(minutes=5)) == [
        cola.Trabajo("bdns", VENTANA, 1)
    ]


@then(parsers.parse('the day is printed as "{linea}"'))
def _impreso(contexto, linea):
    assert contexto["salida"].splitlines()[0] == linea


@then("the row is still in the table as dead_letter with 5 attempts")
def _sigue_en_la_tabla(conn):
    assert _fila(conn) == ("dead_letter", 5)


@then("v_cobertura publishes concesiones dias en dead_letter as 1/1")
def _companera(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerador, denominador, poblacion FROM v_cobertura "
            "WHERE libro = 'concesiones' AND figura = 'dias en dead_letter'"
        )
        assert cur.fetchall() == [(1, 1, "dias encolados de BDNS")]
    conn.rollback()


@then("the exit code is 1")
def _salida_1(contexto):
    assert contexto["codigo"] == 1


@then("nothing is claimable at T1 plus 3 hours")
def _nada_dentro_del_arrendamiento(conn, contexto):
    assert cola.reclamar(conn, fuente="bdns", ahora=contexto["t1"] + cola.ARRENDAMIENTO) == []


@then(
    "the day is claimed one microsecond after T1 plus 3 hours still carrying one attempt"
)
def _retomado(conn, contexto):
    ahora = contexto["t1"] + timedelta(hours=3) + UN_MICRO
    assert cola.reclamar(conn, fuente="bdns", ahora=ahora) == [
        cola.Trabajo("bdns", VENTANA, 1)
    ]


@then("its row still says 1 attempt")
def _fila_con_un_intento(conn):
    assert _fila(conn) == ("en_curso", 1)
