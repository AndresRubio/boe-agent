"""La costura de la cola (`db/cola.py`, unidad O1, diseño
`2026-09-23-unidad-o1-cola-design.md` §2.2, §2.3 y §5).

Cubre O1-C1 (dos conexiones reclaman ítems disjuntos y la segunda no se
bloquea), O1-C2 (la espera creciente exacta y que nada se reclama antes de
`disponible_en`), O1-C3 por el camino del dataclass (el quinto fallo da
`dead_letter` y la fila sigue ahí; la cifra de `v_cobertura` se mira también,
aunque su test propio es de la tarea 1), O1-C4 (`encolar` no resetea un
`hecho`; `reabrir=True` es la única salida de `dead_letter`), O1-C6 (el
arrendamiento caducado se reclama sin contar un intento) y B1 de la revisión
del 2026-10-15 (`rebarrer=True` re-arma los `hecho` y sólo ellos; diseño
`2026-10-15-revision-correcciones-design.md` §1) y, de la unidad T1a (diseño
`2026-11-11-unidad-t1-endurecimiento-design.md` §2.2), `devolver`, `sin_cerrar`
y la ventana de `reclamar`.

Todo `ahora` va fijado a mano: los tests no duermen, y la frontera de cada
comparación se prueba por los dos lados.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from boe_agent.db import cola
from boe_agent.db.cola import (
    ARRENDAMIENTO,
    ESPERA_BASE,
    MAXIMO_INTENTOS,
    Trabajo,
    TransicionInvalida,
    completar,
    devolver,
    encolar,
    extremos,
    fallar,
    reclamar,
    reparto,
    sin_cerrar,
)

pytestmark = pytest.mark.db

#: Un instante fijo y con zona: todos los tests cuentan desde aquí.
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
UN_MICRO = timedelta(microseconds=1)


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0021)."""
    return conexion_migrada


def _fila(conn, fuente: str, ventana: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT estado, intentos, ultimo_error, disponible_en, reclamada_en "
            "FROM cola_de_trabajo WHERE fuente = %s AND ventana = %s",
            (fuente, ventana),
        )
        fila = cur.fetchone()
        if fila is None:
            return None
        columnas = [d.name for d in cur.description]
    return dict(zip(columnas, fila, strict=True))


def _cuantas(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cola_de_trabajo")
        return cur.fetchone()[0]


def _encolar_y_confirmar(conn, ventanas, *, fuente="bdns", ahora=T0) -> dict:
    resultado = encolar(conn, fuente=fuente, ventanas=ventanas, ahora=ahora)
    conn.commit()
    return resultado


# ---------------------------------------------------------------- lo básico


def test_constantes_del_diseno():
    """DO1-7: los tres números, con los que el diseño apoya en medidas."""
    assert MAXIMO_INTENTOS == 5
    assert ESPERA_BASE == timedelta(minutes=5)
    assert ARRENDAMIENTO == timedelta(hours=3)


@pytest.mark.parametrize(
    "llamada",
    [
        lambda c: encolar(c, fuente="bdns", ventanas=["2025-01-01"]),
        lambda c: reclamar(c, fuente="bdns"),
        lambda c: completar(c, Trabajo("bdns", "2025-01-01", 0)),
        lambda c: fallar(c, Trabajo("bdns", "2025-01-01", 0), error="x"),
        lambda c: devolver(c, Trabajo("bdns", "2025-01-01", 0)),
        lambda c: reparto(c, fuente="bdns", ventanas=["2025-01-01"]),
        lambda c: sin_cerrar(c, fuente="bdns"),
        lambda c: extremos(c, fuente="bdns"),
    ],
    ids=["encolar", "reclamar", "completar", "fallar", "devolver", "reparto", "sin_cerrar", "extremos"],
)
def test_toda_funcion_rechaza_autocommit(conn, llamada):
    conn.autocommit = True
    try:
        with pytest.raises(ValueError, match="autocommit"):
            llamada(conn)
    finally:
        conn.autocommit = False
    assert _cuantas(conn) == 0


def test_un_ahora_sin_zona_se_rechaza(conn):
    with pytest.raises(ValueError, match="zona"):
        reclamar(conn, fuente="bdns", ahora=datetime(2026, 1, 1, 12, 0))


def test_reclamar_n_menor_que_uno_se_rechaza(conn):
    with pytest.raises(ValueError):
        reclamar(conn, fuente="bdns", n=0)


def test_encolar_no_confirma_y_reclamar_si(conn):
    """`encolar` escribe en la transacción del llamante; `reclamar` confirma
    la suya, porque el reclamo tiene que verse desde otro proceso antes de que
    empiece el trabajo del día."""
    encolar(conn, fuente="bdns", ventanas=["2025-01-01"], ahora=T0)
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS
    conn.commit()

    reclamar(conn, fuente="bdns", ahora=T0)
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_encolar_cuenta_nuevas_y_ya_encoladas(conn):
    assert _encolar_y_confirmar(conn, ["2025-01-01", "2025-01-02"]) == {
        "nuevas": 2,
        "ya_encoladas": 0,
        "reabiertas": 0,
        "rearmadas": 0,
    }
    assert _encolar_y_confirmar(conn, ["2025-01-02", "2025-01-03"]) == {
        "nuevas": 1,
        "ya_encoladas": 1,
        "reabiertas": 0,
        "rearmadas": 0,
    }
    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["estado"] == "pendiente"
    assert fila["intentos"] == 0
    assert fila["disponible_en"] == T0


def test_encolar_una_ventana_repetida_en_la_lista_cuenta_una_vez(conn):
    assert _encolar_y_confirmar(conn, ["2025-01-01", "2025-01-01"]) == {
        "nuevas": 1,
        "ya_encoladas": 0,
        "reabiertas": 0,
        "rearmadas": 0,
    }


def test_encolar_sin_ventanas_devuelve_las_cuatro_claves_a_cero(conn):
    """El atajo de la lista vacía devuelve la misma forma que el camino
    largo: quien lee `rearmadas` no tiene que saber por cuál se fue."""
    assert encolar(conn, fuente="bdns", ventanas=[], rebarrer=True, ahora=T0) == {
        "nuevas": 0,
        "ya_encoladas": 0,
        "reabiertas": 0,
        "rearmadas": 0,
    }


def test_reclamar_devuelve_por_orden_de_ventana_y_hasta_n(conn):
    _encolar_y_confirmar(conn, ["2025-01-03", "2025-01-01", "2025-01-02"])

    trabajos = reclamar(conn, fuente="bdns", n=2, ahora=T0)

    assert trabajos == [
        Trabajo("bdns", "2025-01-01", 0),
        Trabajo("bdns", "2025-01-02", 0),
    ]
    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["estado"] == "en_curso"
    assert fila["reclamada_en"] == T0
    assert _fila(conn, "bdns", "2025-01-03")["estado"] == "pendiente"


def test_reclamar_no_cruza_de_fuente(conn):
    _encolar_y_confirmar(conn, ["2025-01-01"], fuente="boe")
    assert reclamar(conn, fuente="bdns", ahora=T0) == []
    assert reclamar(conn, fuente="boe", ahora=T0) == [Trabajo("boe", "2025-01-01", 0)]


def test_reclamar_en_cola_vacia_devuelve_lista_vacia(conn):
    assert reclamar(conn, fuente="bdns", ahora=T0) == []


def test_completar_deja_hecho_y_limpia_reclamo_y_error(conn):
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)
    fallar(conn, trabajo, error="sonda caída", ahora=T0)
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0 + ESPERA_BASE)

    completar(conn, trabajo)

    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["estado"] == "hecho"
    assert fila["reclamada_en"] is None
    assert fila["ultimo_error"] is None
    assert fila["intentos"] == 1
    assert reclamar(conn, fuente="bdns", ahora=T0 + timedelta(days=365)) == []


# ------------------------------------------------ transiciones que no son suyas


@pytest.mark.parametrize("operacion", ["completar", "fallar"])
@pytest.mark.parametrize("estado_previo", ["pendiente", "hecho", "inexistente"])
def test_completar_y_fallar_exigen_en_curso(conn, operacion, estado_previo):
    if estado_previo != "inexistente":
        _encolar_y_confirmar(conn, ["2025-01-01"])
    if estado_previo == "hecho":
        [t] = reclamar(conn, fuente="bdns", ahora=T0)
        completar(conn, t)
    antes = _fila(conn, "bdns", "2025-01-01")
    conn.commit()

    trabajo = Trabajo("bdns", "2025-01-01", 0)
    with pytest.raises(TransicionInvalida, match="2025-01-01"):
        if operacion == "completar":
            completar(conn, trabajo)
        else:
            fallar(conn, trabajo, error="x", ahora=T0)

    # La transacción se deshizo: la conexión sigue sirviendo y la fila no
    # cambió.
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    assert _fila(conn, "bdns", "2025-01-01") == antes


# ------------------------------------------------------------------- O1-C1


def test_o1_c1_dos_conexiones_reclaman_items_disjuntos_sin_bloquearse(conn, monkeypatch):
    """La primera conexión reclama y deja su transacción ABIERTA (su `commit`
    no hace nada), con la fila bloqueada; la segunda, con `statement_timeout`
    de 2 s, tiene que saltarse esa fila y llevarse la otra. Sin `SKIP LOCKED`
    la segunda espera al cerrojo de la primera y el timeout la cancela."""
    _encolar_y_confirmar(conn, ["2025-01-01", "2025-01-02"])

    segunda = psycopg.connect(conn.info.dsn, password=conn.info.password)
    try:
        monkeypatch.setattr(conn, "commit", lambda: None)
        primeros = reclamar(conn, fuente="bdns", ahora=T0)
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS

        segunda.execute("SET statement_timeout = '2s'")
        segunda.commit()
        segundos = reclamar(segunda, fuente="bdns", ahora=T0)

        assert primeros == [Trabajo("bdns", "2025-01-01", 0)]
        assert segundos == [Trabajo("bdns", "2025-01-02", 0)]
    finally:
        segunda.close()
        monkeypatch.undo()
        conn.rollback()


# ------------------------------------------------------------------- O1-C2


def test_o1_c2_tras_fallar_no_se_reclama_hasta_disponible_en(conn):
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)

    t1 = T0 + timedelta(minutes=7)
    assert fallar(conn, trabajo, error="sonda caída", ahora=t1) == "fallido"
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["intentos"] == 1
    assert fila["ultimo_error"] == "sonda caída"
    assert fila["reclamada_en"] is None
    assert fila["disponible_en"] - t1 == ESPERA_BASE * 2 ** (1 - 1)

    # Ni en el instante del fallo ni un microsegundo antes de la espera.
    assert reclamar(conn, fuente="bdns", ahora=t1) == []
    assert reclamar(conn, fuente="bdns", ahora=fila["disponible_en"] - UN_MICRO) == []

    [trabajo] = reclamar(conn, fuente="bdns", ahora=fila["disponible_en"])
    assert trabajo == Trabajo("bdns", "2025-01-01", 1)

    # La segunda espera dobla la primera, exacta.
    t2 = fila["disponible_en"] + timedelta(seconds=30)
    assert fallar(conn, trabajo, error="otra vez", ahora=t2) == "fallido"
    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["intentos"] == 2
    assert fila["disponible_en"] - t2 == ESPERA_BASE * 2 ** (2 - 1)
    assert reclamar(conn, fuente="bdns", ahora=fila["disponible_en"] - UN_MICRO) == []


# ------------------------------------------------------------------- O1-C3


def test_o1_c3_el_quinto_fallo_da_dead_letter_y_la_fila_sigue(conn):
    _encolar_y_confirmar(conn, ["2025-01-01", "2025-01-02", "2025-01-03"])
    # Las otras dos se completan para que el denominador no sea el trivial.
    for otro in reclamar(conn, fuente="bdns", n=3, ahora=T0)[1:]:
        completar(conn, otro)
    # La primera vuelve a pendiente por la única vía que hay: fallar.
    trabajo = Trabajo("bdns", "2025-01-01", 0)

    ahora = T0
    estados = []
    for intento in range(1, MAXIMO_INTENTOS + 1):
        estados.append(fallar(conn, trabajo, error=f"fallo {intento}", ahora=ahora))
        fila = _fila(conn, "bdns", "2025-01-01")
        if fila is None or fila["estado"] == "dead_letter":
            break
        ahora = fila["disponible_en"]
        [trabajo] = reclamar(conn, fuente="bdns", ahora=ahora)

    assert estados == ["fallido"] * (MAXIMO_INTENTOS - 1) + ["dead_letter"]
    assert _cuantas(conn) == 3
    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila is not None
    assert fila["estado"] == "dead_letter"
    assert fila["intentos"] == MAXIMO_INTENTOS
    assert fila["ultimo_error"] == f"fallo {MAXIMO_INTENTOS}"
    assert fila["reclamada_en"] is None

    # Nunca se vuelve a reclamar sola.
    assert reclamar(conn, fuente="bdns", ahora=ahora + timedelta(days=3650)) == []

    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerador, denominador FROM v_cobertura "
            "WHERE libro = 'concesiones' AND figura = 'dias en dead_letter'"
        )
        assert cur.fetchall() == [(1, 3)]
    conn.rollback()

    assert reparto(
        conn, fuente="bdns", ventanas=["2025-01-01", "2025-01-02", "2025-01-03"]
    )["dead_letter"] == 1


# ------------------------------------------------------------------- O1-C4


def test_o1_c4_encolar_un_hecho_no_lo_resetea_ni_con_reabrir(conn):
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)
    completar(conn, trabajo)

    assert _encolar_y_confirmar(conn, ["2025-01-01"]) == {
        "nuevas": 0,
        "ya_encoladas": 1,
        "reabiertas": 0,
        "rearmadas": 0,
    }
    assert _fila(conn, "bdns", "2025-01-01")["estado"] == "hecho"

    resultado = encolar(conn, fuente="bdns", ventanas=["2025-01-01"], reabrir=True, ahora=T0)
    conn.commit()
    assert resultado == {"nuevas": 0, "ya_encoladas": 1, "reabiertas": 0, "rearmadas": 0}
    assert _fila(conn, "bdns", "2025-01-01")["estado"] == "hecho"


def _llevar_a_dead_letter(conn, ventana: str) -> datetime:
    _encolar_y_confirmar(conn, [ventana])
    ahora = T0
    [trabajo] = reclamar(conn, fuente="bdns", ahora=ahora)
    while fallar(conn, trabajo, error="caída", ahora=ahora) != "dead_letter":
        fila = _fila(conn, "bdns", ventana)
        assert fila is not None, ventana
        ahora = fila["disponible_en"]
        [trabajo] = reclamar(conn, fuente="bdns", ahora=ahora)
    return ahora


def test_o1_c4_sin_reabrir_un_dead_letter_se_queda_donde_esta(conn):
    ahora = _llevar_a_dead_letter(conn, "2025-01-01")

    assert _encolar_y_confirmar(conn, ["2025-01-01"], ahora=ahora) == {
        "nuevas": 0,
        "ya_encoladas": 1,
        "reabiertas": 0,
        "rearmadas": 0,
    }
    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["estado"] == "dead_letter"
    assert fila["intentos"] == MAXIMO_INTENTOS


def test_o1_c4_reabrir_es_la_unica_salida_de_dead_letter(conn):
    ahora = _llevar_a_dead_letter(conn, "2025-01-01") + timedelta(days=1)

    resultado = encolar(
        conn, fuente="bdns", ventanas=["2025-01-01", "2025-01-02"], reabrir=True, ahora=ahora
    )
    conn.commit()

    assert resultado == {"nuevas": 1, "ya_encoladas": 1, "reabiertas": 1, "rearmadas": 0}
    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["estado"] == "pendiente"
    assert fila["intentos"] == 0
    assert fila["ultimo_error"] is None
    assert fila["disponible_en"] == ahora
    assert reclamar(conn, fuente="bdns", ahora=ahora) == [Trabajo("bdns", "2025-01-01", 0)]


def test_reabrir_no_toca_un_fallido(conn):
    """Un `fallido` sigue su espera: `reabrir` sólo saca de `dead_letter`."""
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)
    fallar(conn, trabajo, error="caída", ahora=T0)
    antes = _fila(conn, "bdns", "2025-01-01")

    encolar(conn, fuente="bdns", ventanas=["2025-01-01"], reabrir=True, ahora=T0)
    conn.commit()

    assert _fila(conn, "bdns", "2025-01-01") == antes


# ------------------------------------------------------------- rebarrer (B1)


def _fila_entera(conn, fuente: str, ventana: str) -> dict:
    """La fila con todas sus columnas, `actualizado_en` incluida: "no la
    toca" tiene que decirse de la fila entera, no de las cinco de `_fila`."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM cola_de_trabajo WHERE fuente = %s AND ventana = %s",
            (fuente, ventana),
        )
        fila = cur.fetchone()
        assert fila is not None, ventana
        columnas = [d.name for d in cur.description]
    return dict(zip(columnas, fila, strict=True))


def test_rebarrer_rearma_un_hecho_desde_cero_y_encola_los_nuevos(conn):
    """B1 (DR-1): el re-barrido de un día ya hecho. Vuelve a `pendiente` con
    el presupuesto de intentos entero y disponible desde `ahora` -- ni un
    microsegundo antes --, y la ventana que no estaba se encola igual."""
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)
    fallar(conn, trabajo, error="sonda caída", ahora=T0)
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0 + ESPERA_BASE)
    completar(conn, trabajo)
    assert _fila(conn, "bdns", "2025-01-01")["intentos"] == 1

    ahora = T0 + timedelta(days=1)
    resultado = encolar(
        conn, fuente="bdns", ventanas=["2025-01-01", "2025-01-02"], rebarrer=True, ahora=ahora
    )
    conn.commit()

    assert resultado == {"nuevas": 1, "ya_encoladas": 1, "reabiertas": 0, "rearmadas": 1}
    fila = _fila_entera(conn, "bdns", "2025-01-01")
    assert fila["estado"] == "pendiente"
    assert fila["intentos"] == 0
    assert fila["ultimo_error"] is None
    assert fila["reclamada_en"] is None
    assert fila["disponible_en"] == ahora
    assert fila["actualizado_en"] == ahora
    assert _fila(conn, "bdns", "2025-01-02")["estado"] == "pendiente"

    assert reclamar(conn, fuente="bdns", ahora=ahora - UN_MICRO) == []
    assert reclamar(conn, fuente="bdns", ahora=ahora) == [Trabajo("bdns", "2025-01-01", 0)]


def test_rebarrer_solo_mueve_los_hechos(conn):
    """`en_curso` es el reclamo de alguien, `fallido` ya tiene su espera,
    `dead_letter` espera a una persona (`reabrir`) y `pendiente` ya está por
    hacer: `rebarrer` no cambia ni una columna de ninguno."""
    # 09 muere primero: si no, `reclamar` (por orden de ventana) se la
    # llevaría con las demás.
    _llevar_a_dead_letter(conn, "2025-01-09")
    _encolar_y_confirmar(conn, ["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04"])
    # 01 hecho, 02 en_curso, 03 fallido, 04 pendiente.
    t_hecho, _t_en_curso, t_fallido = reclamar(conn, fuente="bdns", n=3, ahora=T0)
    completar(conn, t_hecho)
    fallar(conn, t_fallido, error="caída", ahora=T0)
    quietas = ["2025-01-02", "2025-01-03", "2025-01-04", "2025-01-09"]
    antes = {v: _fila_entera(conn, "bdns", v) for v in quietas}
    assert [antes[v]["estado"] for v in quietas] == [
        "en_curso",
        "fallido",
        "pendiente",
        "dead_letter",
    ]
    conn.commit()

    resultado = encolar(
        conn,
        fuente="bdns",
        ventanas=["2025-01-01", *quietas],
        rebarrer=True,
        ahora=T0 + timedelta(days=1),
    )
    conn.commit()

    assert resultado == {"nuevas": 0, "ya_encoladas": 5, "reabiertas": 0, "rearmadas": 1}
    assert {v: _fila_entera(conn, "bdns", v) for v in quietas} == antes
    assert _fila(conn, "bdns", "2025-01-01")["estado"] == "pendiente"


def test_rebarrer_y_reabrir_juntos_cuentan_cada_uno_lo_suyo(conn):
    """Dos banderas independientes: con las dos, el `hecho` se re-arma y el
    `dead_letter` se reabre, y cada uno cae en su clave."""
    ahora = _llevar_a_dead_letter(conn, "2025-01-09") + timedelta(days=1)
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)
    completar(conn, trabajo)

    resultado = encolar(
        conn,
        fuente="bdns",
        ventanas=["2025-01-01", "2025-01-09"],
        reabrir=True,
        rebarrer=True,
        ahora=ahora,
    )
    conn.commit()

    assert resultado == {"nuevas": 0, "ya_encoladas": 2, "reabiertas": 1, "rearmadas": 1}
    assert reclamar(conn, fuente="bdns", n=2, ahora=ahora) == [
        Trabajo("bdns", "2025-01-01", 0),
        Trabajo("bdns", "2025-01-09", 0),
    ]


# ------------------------------------------------------------------- O1-C6


def test_o1_c6_un_arrendamiento_caducado_se_reclama_sin_contar_intento(conn):
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)
    fallar(conn, trabajo, error="caída", ahora=T0)
    reclamada = T0 + ESPERA_BASE
    assert reclamar(conn, fuente="bdns", ahora=reclamada) == [Trabajo("bdns", "2025-01-01", 1)]

    # El proceso que la tenía muere sin completar ni fallar.
    # Joven: ni justo antes de caducar, ni en el instante exacto.
    assert reclamar(conn, fuente="bdns", ahora=reclamada + ARRENDAMIENTO - UN_MICRO) == []
    assert reclamar(conn, fuente="bdns", ahora=reclamada + ARRENDAMIENTO) == []

    tarde = reclamada + ARRENDAMIENTO + UN_MICRO
    assert reclamar(conn, fuente="bdns", ahora=tarde) == [Trabajo("bdns", "2025-01-01", 1)]
    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["estado"] == "en_curso"
    assert fila["intentos"] == 1
    assert fila["reclamada_en"] == tarde


# ------------------------------------------------------------------- reparto


def test_reparto_cuenta_los_cinco_estados_y_sin_encolar(conn):
    # 09 muere primero: si no, `reclamar` (por orden de ventana) se llevaría
    # las de antes.
    _llevar_a_dead_letter(conn, "2025-01-09")
    ventanas = [f"2025-01-0{d}" for d in range(1, 8)]
    _encolar_y_confirmar(conn, ventanas[:5])
    # 01 hecho, 02 en_curso, 03 fallido, 04 y 05 pendiente; 06 y 07 sin fila.
    t_hecho, _t_en_curso, t_fallido = reclamar(conn, fuente="bdns", n=3, ahora=T0)
    completar(conn, t_hecho)
    fallar(conn, t_fallido, error="caída", ahora=T0)

    resultado = reparto(conn, fuente="bdns", ventanas=ventanas + ["2025-01-09"])

    assert resultado == {
        "pendiente": 2,
        "en_curso": 1,
        "hecho": 1,
        "fallido": 1,
        "dead_letter": 1,
        "sin_encolar": 2,
    }
    assert sum(resultado.values()) == len(ventanas) + 1
    assert list(resultado) == [*cola.ESTADOS, "sin_encolar"]


def test_reparto_no_mira_la_otra_fuente(conn):
    _encolar_y_confirmar(conn, ["2025-01-01"], fuente="boe")
    resultado = reparto(conn, fuente="bdns", ventanas=["2025-01-01"])
    assert resultado["sin_encolar"] == 1
    assert sum(resultado.values()) == 1


def test_reparto_de_cero_ventanas_se_rechaza(conn):
    with pytest.raises(ValueError):
        reparto(conn, fuente="bdns", ventanas=[])


# ------------------------------------------------- devolver (diseño T1 §2.2)


def test_devolver_deja_pendiente_sin_reclamo_y_con_los_mismos_intentos(conn):
    """Un día que vuelve porque el cliente se paró no gasta un intento: el
    bloqueo o el tope no dicen nada del día (DT1-2). `ultimo_error` y
    `disponible_en` se quedan como estaban, y el día se puede reclamar en
    seguida."""
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)
    fallar(conn, trabajo, error="ConnectError: ", ahora=T0)
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0 + ESPERA_BASE)

    devolver(conn, trabajo)

    fila = _fila(conn, "bdns", "2025-01-01")
    assert fila["estado"] == "pendiente"
    assert fila["reclamada_en"] is None
    assert fila["intentos"] == 1
    assert fila["ultimo_error"] == "ConnectError: "
    assert fila["disponible_en"] == T0 + ESPERA_BASE
    assert reclamar(conn, fuente="bdns", ahora=T0 + ESPERA_BASE) == [
        Trabajo("bdns", "2025-01-01", 1)
    ]


def test_devolver_una_fila_que_no_esta_en_curso_lanza(conn):
    """Sólo quien tiene el reclamo devuelve: devolver un `hecho` lo reabriría
    por la puerta de atrás."""
    _encolar_y_confirmar(conn, ["2025-01-01"])
    [trabajo] = reclamar(conn, fuente="bdns", ahora=T0)
    completar(conn, trabajo)

    with pytest.raises(TransicionInvalida, match="hecho"):
        devolver(conn, trabajo)

    assert _fila(conn, "bdns", "2025-01-01")["estado"] == "hecho"


# ----------------------------------------------- sin_cerrar (diseño T1 §2.2)


def test_sin_cerrar_lista_lo_que_no_esta_hecho_y_reclamable_coincide_con_reclamar(conn):
    """Un `hecho`, un `fallido` en espera, un `en_curso` con el arrendamiento
    vivo, un `dead_letter` y un `pendiente`: salen los cuatro últimos, por
    orden de ventana. `reclamable` es el mismo predicado de `reclamar`, así que
    lo que dice reclamable es exactamente lo que `reclamar` se lleva."""
    _encolar_y_confirmar(
        conn, ["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04", "2025-01-05"]
    )
    [hecho] = reclamar(conn, fuente="bdns", ahora=T0)
    completar(conn, hecho)
    [caido] = reclamar(conn, fuente="bdns", ahora=T0)
    fallar(conn, caido, error="ReadTimeout: lectura agotada", ahora=T0)
    reclamar(conn, fuente="bdns", ahora=T0)  # 2025-01-03 queda en_curso
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE cola_de_trabajo SET estado = 'dead_letter', intentos = 5,"
            " ultimo_error = 'KeyError: x' WHERE fuente = 'bdns' AND ventana = '2025-01-04'"
        )
    conn.commit()

    filas = sin_cerrar(conn, fuente="bdns", ahora=T0 + UN_MICRO)
    conn.rollback()

    assert [(f.ventana, f.estado, f.intentos, f.reclamable) for f in filas] == [
        ("2025-01-02", "fallido", 1, False),
        ("2025-01-03", "en_curso", 0, False),
        ("2025-01-04", "dead_letter", 5, False),
        ("2025-01-05", "pendiente", 0, True),
    ]
    assert filas[0].ultimo_error == "ReadTimeout: lectura agotada"
    assert filas[0].disponible_en == T0 + ESPERA_BASE

    despues = T0 + ESPERA_BASE
    reclamables = {f.ventana for f in sin_cerrar(conn, fuente="bdns", ahora=despues) if f.reclamable}
    conn.rollback()
    assert reclamables == {"2025-01-02", "2025-01-05"}
    assert {t.ventana for t in reclamar(conn, fuente="bdns", n=10, ahora=despues)} == reclamables


# ------------------------------------------- la ventana de reclamar (T1 §2.3)


def test_reclamar_con_ventana_se_lleva_el_dia_de_dentro_y_deja_el_mas_antiguo(conn):
    """El re-barrido del domingo devuelve días viejos a la cola, y `reclamar`
    se lleva antes el más antiguo: sin ventana, una corrida diaria se los
    llevaría por delante de ayer (diseño T1 §2.3)."""
    _encolar_y_confirmar(conn, ["2025-01-01", "2025-01-05"])

    trabajos = reclamar(conn, fuente="bdns", ahora=T0, desde="2025-01-03", hasta="2025-01-10")

    assert trabajos == [Trabajo("bdns", "2025-01-05", 0)]
    assert _fila(conn, "bdns", "2025-01-01")["estado"] == "pendiente"


@pytest.mark.parametrize(
    ("desde", "hasta"),
    [("2025-01-03", None), (None, "2025-01-03"), ("2025-01-05", "2025-01-03")],
    ids=["sin_hasta", "sin_desde", "al_reves"],
)
def test_reclamar_rechaza_media_ventana_o_una_al_reves(conn, desde, hasta):
    """Una ventana al revés no se lleva nada, y eso se leería como "no hay nada
    que hacer"."""
    with pytest.raises(ValueError, match="ventana"):
        reclamar(conn, fuente="bdns", ahora=T0, desde=desde, hasta=hasta)


def test_extremos_ve_el_dia_mas_nuevo_aunque_este_pendiente(conn):
    """Diseño T2 §2.4: el primer día nuevo de la pasada diaria es el siguiente
    al más nuevo encolado. Un día re-armado por `rebarrer` ya no es `hecho`, y
    el más nuevo `hecho` retrocedería con cada re-barrido."""
    _encolar_y_confirmar(conn, ["2026-11-01", "2026-11-02", "2026-11-03"])
    for trabajo in reclamar(conn, fuente="bdns", n=3):
        completar(conn, trabajo)
    encolar(conn, fuente="bdns", ventanas=["2026-11-03"], rebarrer=True)
    conn.commit()

    assert _fila(conn, "bdns", "2026-11-03")["estado"] == "pendiente"
    assert extremos(conn, fuente="bdns") == ("2026-11-01", "2026-11-03")
    assert extremos(conn, fuente="boe") is None
