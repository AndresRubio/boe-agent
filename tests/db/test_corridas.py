"""`db/corridas.py` (unidad T2a, diseño de T2 §2.3): escribir una corrida y
leer lo que la siguiente necesita. Las filas se construyen con dos ayudantes
cuyos valores por defecto son una corrida `al_dia` de hoy con las dos fuentes
limpias."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest
from psycopg import errors

from boe_agent.comandos.fuentes_de_corrida import FUENTES
from boe_agent.db import corridas
from boe_agent.db.conexion import conectar
from boe_agent.db.corridas import Corrida, CorridaFuente
from tests.apoyo.conexiones import dsn_de_la_base

pytestmark = pytest.mark.db

HOY = date(2026, 11, 13)
EMPEZADA = datetime(2026, 11, 13, 4, 0, tzinfo=timezone.utc) - timedelta(days=1)


def _corrida(**cambios) -> Corrida:
    base = Corrida(
        maquina=corridas.MAQUINA_MAC,
        imagen="abc1234",
        empezada_en=EMPEZADA,
        hoy=HOY,
        semanal=False,
        resultado=corridas.AL_DIA,
        copia_de_seguridad=None,
        avisos=(),
        cuentas={},
    )
    return replace(base, **cambios)


def _fuente(fuente: str, **cambios) -> CorridaFuente:
    base = CorridaFuente(
        fuente=fuente,
        desde="2026-11-01",
        hasta="2026-11-12",
        omitida=None,
        pasadas=1,
        peticiones=10,
        parada=None,
        dia_parado=None,
        dias_cerrados=12,
        dias_hechos=12,
        dias_repaginados=None,
        parada_dura=None,
        corte_de_proyeccion=None,
        proyeccion_terminada=True,
        sin_proyectar=(),
    )
    return replace(base, **cambios)


def _registrar(conn, corrida: Corrida, *fuentes: CorridaFuente) -> int:
    return corridas.registrar(conn, corrida, fuentes or (_fuente("bdns"), _fuente("boe")))


def test_registrar_escribe_una_corrida_y_sus_fuentes_y_confirma(conexion_migrada, dsn_contenedor):
    conn = conexion_migrada
    nuevo = _registrar(
        conn,
        _corrida(avisos=("dead_letter:bdns:2026-10-03",), cuentas={"segundos": {"bdns": 3}}),
    )
    otra = conectar(dsn_de_la_base(dsn_contenedor, conn.info.dbname))
    try:
        filas = otra.execute("SELECT id, avisos, cuentas FROM corrida").fetchall()
        fuentes = otra.execute("SELECT fuente FROM corrida_fuente ORDER BY fuente").fetchall()
    finally:
        otra.close()
    assert filas == [(nuevo, ["dead_letter:bdns:2026-10-03"], {"segundos": {"bdns": 3}})]
    assert fuentes == [("bdns",), ("boe",)]


def test_si_una_fuente_no_entra_no_queda_ninguna_fila(conexion_migrada):
    conn = conexion_migrada
    with pytest.raises(errors.CheckViolation):
        corridas.registrar(conn, _corrida(), (_fuente("bdns"), _fuente("boe", parada="cap")))
    assert conn.execute("SELECT count(*) FROM corrida").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM corrida_fuente").fetchone() == (0,)


def test_registrar_exige_una_transaccion_explicita(conexion_migrada):
    conexion_migrada.autocommit = True
    with pytest.raises(ValueError, match="autocommit"):
        _registrar(conexion_migrada, _corrida())


def test_bloqueadas_hoy_ve_el_bloqueo_de_hoy_y_no_el_de_ayer(conexion_migrada):
    conn = conexion_migrada
    _registrar(
        conn, _corrida(hoy=date(2026, 11, 13)),
        _fuente("bdns", parada=corridas.PARADA_BLOQUEO), _fuente("boe"),
    )
    _registrar(
        conn, _corrida(hoy=date(2026, 11, 12)),
        _fuente("bdns"), _fuente("boe", parada=corridas.PARADA_BLOQUEO),
    )
    assert corridas.bloqueadas_hoy(conn, hoy=date(2026, 11, 13)) == frozenset({"bdns"})


def test_ultima_proyeccion_terminada_salta_la_que_no_acabo(conexion_migrada):
    conn = conexion_migrada
    t1 = datetime(2026, 11, 10, 5, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 11, 11, 5, 0, tzinfo=timezone.utc)
    assert corridas.ultima_proyeccion_terminada(conn, fuente="bdns") is None
    _registrar(conn, _corrida(), _fuente("bdns", corte_de_proyeccion=t1, proyeccion_terminada=True))
    _registrar(conn, _corrida(), _fuente("bdns", corte_de_proyeccion=t2, proyeccion_terminada=False))
    assert corridas.ultima_proyeccion_terminada(conn, fuente="bdns") == t1
    assert corridas.ultima_proyeccion_terminada(conn, fuente="boe") is None


def test_primera_empezada_en_es_la_mas_vieja_sea_cual_sea_su_resultado(conexion_migrada):
    conn = conexion_migrada
    assert corridas.primera_empezada_en(conn) is None
    _registrar(conn, _corrida(empezada_en=EMPEZADA))
    _registrar(conn, _corrida(empezada_en=EMPEZADA - timedelta(hours=2),
                              resultado=corridas.RECHAZADA))
    _registrar(conn, _corrida(empezada_en=EMPEZADA + timedelta(hours=2)))
    assert corridas.primera_empezada_en(conn) == EMPEZADA - timedelta(hours=2)


def test_sin_proyectar_es_el_de_la_fila_mas_nueva(conexion_migrada):
    conn = conexion_migrada
    _registrar(conn, _corrida(), _fuente("bdns", sin_proyectar=("2026-11-01",)))
    _registrar(conn, _corrida(), _fuente("bdns", sin_proyectar=()))
    assert corridas.sin_proyectar(conn, fuente="bdns") == ()
    assert corridas.sin_proyectar(conn, fuente="boe") == ()
    _registrar(conn, _corrida(), _fuente("bdns", sin_proyectar=("2026-11-05", "2026-11-06")))
    assert corridas.sin_proyectar(conn, fuente="bdns") == ("2026-11-05", "2026-11-06")


def test_avisos_anteriores_salta_las_rechazadas(conexion_migrada):
    conn = conexion_migrada
    assert corridas.avisos_anteriores(conn) == frozenset()
    _registrar(conn, _corrida(resultado=corridas.INCOMPLETA, avisos=("dead_letter:bdns:2026-10-03",)))
    _registrar(conn, _corrida(resultado=corridas.RECHAZADA, avisos=()), )
    assert corridas.avisos_anteriores(conn) == frozenset({"dead_letter:bdns:2026-10-03"})


def test_avisos_anteriores_salta_una_corrida_sin_fuentes(conexion_migrada):
    """Una corrida cuya copia de seguridad falló no miró las fuentes (T2b):
    sus avisos no borran los de la anterior."""
    conn = conexion_migrada
    _registrar(conn, _corrida(resultado=corridas.INCOMPLETA, avisos=("dead_letter:bdns:2026-10-03",)))
    corridas.registrar(conn, _corrida(resultado=corridas.FALLIDA, avisos=("copia:VolcadoIlegible",)), ())
    assert corridas.avisos_anteriores(conn) == frozenset({"dead_letter:bdns:2026-10-03"})


def test_registrar_publicacion_escribe_y_confirma(conexion_migrada, dsn_contenedor):
    conn = conexion_migrada
    corrida_id = _registrar(conn, _corrida())
    suma = "ab" * 32

    corridas.registrar_publicacion(
        conn, corrida_id=corrida_id, destino=corridas.DESTINO_VOLCADO, sha256=suma, octetos=4096
    )

    otra = conectar(dsn_de_la_base(dsn_contenedor, conn.info.dbname))
    try:
        filas = otra.execute("SELECT corrida_id, destino, sha256, bytes FROM publicacion").fetchall()
    finally:
        otra.close()
    assert filas == [(corrida_id, "volcado", suma, 4096)]


def test_registrar_publicacion_que_falla_no_deja_nada_abierto(conexion_migrada):
    conn = conexion_migrada
    corrida_id = _registrar(conn, _corrida())
    with pytest.raises(errors.CheckViolation):
        corridas.registrar_publicacion(
            conn, corrida_id=corrida_id, destino="aws", sha256="ab" * 32, octetos=1
        )
    assert conn.execute("SELECT count(*) FROM publicacion").fetchone() == (0,)


def test_paradas_recientes_de_la_mas_nueva_a_la_mas_vieja(conexion_migrada):
    conn = conexion_migrada
    for dia in ("2026-11-01", None, "2026-11-03"):
        _registrar(conn, _corrida(), _fuente("bdns", dia_parado=dia))
    assert corridas.paradas_recientes(conn, fuente="bdns", n=2) == ["2026-11-03", None]
    assert corridas.paradas_recientes(conn, fuente="boe", n=2) == []


def test_semanal_hecha_desde_el_domingo(conexion_migrada):
    conn = conexion_migrada
    domingo = date(2026, 11, 15)
    assert corridas.semanal_hecha_desde(conn, domingo=domingo) is False
    _registrar(conn, _corrida(hoy=date(2026, 11, 14), semanal=True))
    assert corridas.semanal_hecha_desde(conn, domingo=domingo) is False
    _registrar(conn, _corrida(hoy=date(2026, 11, 15), semanal=True))
    assert corridas.semanal_hecha_desde(conn, domingo=domingo) is True


def test_las_constantes_son_los_check_de_0042(conexion_migrada):
    def definicion(restriccion: str) -> str:
        fila = conexion_migrada.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s",
            (restriccion,),
        ).fetchone()
        assert fila is not None, restriccion
        return fila[0]

    def literales(texto: str) -> set[str]:
        return set(re.findall(r"'([a-z_]+)'::text", texto))

    assert literales(definicion("corrida_resultado_en_el_conjunto")) == set(corridas.RESULTADOS)
    paradas = {
        corridas.PARADA_BLOQUEO, corridas.PARADA_TOPE, corridas.PARADA_FALLOS_SEGUIDOS,
    }
    assert literales(definicion("corrida_fuente_parada_en_el_conjunto")) == paradas
    assert corridas.RESULTADOS == (
        corridas.AL_DIA, corridas.INCOMPLETA, corridas.FALLIDA,
        corridas.PARADA_DURA, corridas.RECHAZADA,
    )
    assert literales(definicion("corrida_fuente_fuente_en_el_conjunto")) == set(FUENTES)
    assert literales(definicion("publicacion_destino_en_el_conjunto")) == set(corridas.DESTINOS)
    assert corridas.DESTINOS == (corridas.DESTINO_VOLCADO, corridas.DESTINO_COPIA_LOCAL)
    # `aws` es de T3; la tubería de T2 sólo escribe `mac`.
    assert corridas.MAQUINA_MAC in literales(definicion("corrida_maquina_en_el_conjunto"))


# --- T2c: los lectores de la web ------------------------------------------------------


def test_ultima_corrida_sin_tabla(conexion_bd):
    assert corridas.ultima_corrida(conexion_bd) == corridas.SinCorridas(corridas.SIN_TABLA)
    assert corridas.sello(conexion_bd).corrida is None


def test_ultima_corrida_sin_filas(conexion_migrada):
    assert corridas.ultima_corrida(conexion_migrada) == corridas.SinCorridas(corridas.VACIA)


def test_ultima_corrida_es_la_de_id_mayor_y_al_dia_hasta_viene_de_la_al_dia_mas_nueva(
    conexion_migrada,
):
    conn = conexion_migrada
    _registrar(conn, _corrida(hoy=date(2026, 11, 12)))
    _registrar(conn, _corrida(hoy=date(2026, 11, 13)))
    _registrar(conn, _corrida(hoy=date(2026, 11, 14), resultado=corridas.INCOMPLETA))
    (acabada_en,) = conn.execute(
        "SELECT acabada_en FROM corrida ORDER BY id DESC LIMIT 1").fetchone()
    (ahora,) = conn.execute("SELECT now()").fetchone()
    ultima = corridas.ultima_corrida(conn)
    assert ultima == corridas.UltimaCorrida(
        acabada_en=acabada_en, resultado=corridas.INCOMPLETA, al_dia_hasta=date(2026, 11, 12),
        leida_en=ahora)
    assert ultima.leida_en != ultima.acabada_en      # es el reloj de ahora, no el de la fila


def test_ultima_corrida_sin_ninguna_al_dia(conexion_migrada):
    _registrar(conexion_migrada, _corrida(resultado=corridas.INCOMPLETA))
    ultima = corridas.ultima_corrida(conexion_migrada)
    assert isinstance(ultima, corridas.UltimaCorrida) and ultima.al_dia_hasta is None


@contextmanager
def _rol_con_columnas(conn, nombre: str, columnas: tuple[str, ...]) -> Iterator[None]:
    """Un rol sin login con `USAGE` en `public` y `SELECT` sólo en `columnas` de `corrida`,
    creado y confirmado antes de entrar y borrado al salir, también si la prueba falla.

    Por qué se confirma antes: un rol es del clúster, y si la creación se deshiciera con
    la transacción de la prueba, el borrado del `finally` fallaría y taparía el error."""
    conn.execute(f"DROP ROLE IF EXISTS {nombre}")
    conn.execute(f"CREATE ROLE {nombre} NOLOGIN")
    conn.execute(f"GRANT USAGE ON SCHEMA public TO {nombre}")
    if columnas:
        conn.execute(f"GRANT SELECT ({', '.join(columnas)}) ON public.corrida TO {nombre}")
    conn.commit()
    try:
        yield
    finally:
        conn.rollback()
        conn.execute(f"DROP OWNED BY {nombre}")
        conn.execute(f"DROP ROLE {nombre}")
        conn.commit()


@pytest.mark.parametrize("columnas", (
    (),
    ("id",),
    # Todas menos una: `bool_and` y no `bool_or` (revisión de la tarea 1).
    corridas.COLUMNAS_DE_LA_WEB[:-1],
), ids=("ninguna", "una", "todas_menos_una"))
def test_sin_permiso_de_columnas_no_lanza(conexion_migrada, columnas):
    conn = conexion_migrada
    _registrar(conn, _corrida())
    with _rol_con_columnas(conn, "rol_t2c_sin_permiso", columnas):
        conn.execute("SET LOCAL ROLE rol_t2c_sin_permiso")
        assert corridas.ultima_corrida(conn) == corridas.SinCorridas(corridas.SIN_PERMISO)
        assert corridas.sello(conn).corrida is None


def test_con_la_concesion_por_columnas_el_rol_lee(conexion_migrada):
    conn = conexion_migrada
    nuevo = _registrar(conn, _corrida())
    with _rol_con_columnas(conn, "rol_t2c_con_permiso", corridas.COLUMNAS_DE_LA_WEB):
        conn.execute("SET LOCAL ROLE rol_t2c_con_permiso")
        assert corridas.sello(conn).corrida == nuevo
        assert isinstance(corridas.ultima_corrida(conn), corridas.UltimaCorrida)


def test_sello_sigue_a_la_ultima_corrida(conexion_migrada):
    antes = corridas.sello(conexion_migrada)
    assert antes.corrida is None
    nuevo = _registrar(conexion_migrada, _corrida())
    despues = corridas.sello(conexion_migrada)
    assert despues.corrida == nuevo
    assert (despues.arranque, despues.base) == (antes.arranque, antes.base)


def test_sello_distingue_dos_bases_del_cluster(conexion_migrada, dsn_contenedor):
    otra = conectar(dsn_de_la_base(dsn_contenedor, "postgres"))
    try:
        assert corridas.sello(otra).base != corridas.sello(conexion_migrada).base
        assert corridas.sello(otra).arranque == corridas.sello(conexion_migrada).arranque
    finally:
        otra.close()
