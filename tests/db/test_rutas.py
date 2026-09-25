"""`db/rutas.py` (unidad P5b, criterios P5b-C1 y P5b-C2 del diseño
`docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`).

Una fila por convocatoria con concesiones vigentes y versión, igual a
`clasificar(título)`; una segunda pasada no escribe (ni `xmin` ni
`clasificado_en` se mueven); un título cambiado que cambia de clasificación
reescribe sólo su fila, y uno que se clasifica igual no la toca; con varios
títulos vigentes gana el `valid_from` más reciente y, en empate, el
`version_id` mayor; la fila de una convocatoria que se quedó sin concesiones
vigentes se queda; dos versiones de una convocatoria conviven; la tabla
rechaza una quinta clase.

Sembrado con `_sembrar_concesiones` de `tests/db/test_vistas.py`: cada
llamada tiene que llevar las mismas claves en todas sus filas (las columnas
salen de la primera), y por eso `_g` pone siempre `valid_from` y `valid_to`.
"""

import psycopg
import pytest

from boe_agent.db.entidades import Cuota
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.rutas import ResultadoRutas, clasificar_rutas
from boe_agent.dominio.clasificador_ruta import METODO, VERSION, Clasificacion, clasificar
from tests.db.test_vistas import _sembrar_concesiones, _todo

pytestmark = pytest.mark.db

#: Títulos cuya clase con `regex-v1` está comprobada: R2, R5, R7 y ninguna.
DIRECTA = "RESOLUCION DE CONCESION DIRECTA DE UNA SUBVENCION AL CONSORCIO X"
GRUPOS = "ASIGNACION A LOS GRUPOS POLITICOS MUNICIPALES 2025"
ABIERTA = "CONVOCATORIA DE AYUDAS PARA LA MODERNIZACION DEL COMERCIO"
ICO = "LINEA ICO EMPRESAS Y EMPRENDEDORES 2025"

POBLACION = "convocatorias con concesiones vigentes"


def _g(i: int, id_convocatoria: int, titulo: str, *,
       valid_from: str = "2025-01-16 00:00:00+00", valid_to: str | None = None,
       **cambios) -> dict:
    """Una concesión con identidad propia a partir de `i`."""
    base = {
        "id": 940_000 + i,
        "cod_concesion": f"R{940_000 + i}",
        "content_hash": f"{940_000 + i:064x}",
        "fila_hash": f"{940_000 + i:064x}",
        "id_convocatoria": id_convocatoria,
        "convocatoria": titulo,
        "valid_from": valid_from,
        "valid_to": valid_to,
    }
    base.update(cambios)
    return base


def _filas(conn) -> list[tuple]:
    return sorted(_todo(
        conn, "SELECT id_convocatoria, version, clase, regla, metodo FROM ruta_convocatoria"
    ))


def _marcas(conn) -> dict[int, tuple]:
    """`id_convocatoria -> (xmin, clasificado_en)` de las filas de `VERSION`:
    si una fila se reescribe, su `xmin` cambia aunque los valores no."""
    return {
        i: (xmin, en)
        for i, xmin, en in _todo(
            conn,
            "SELECT id_convocatoria, xmin::text, clasificado_en FROM ruta_convocatoria"
            " WHERE version = %s",
            (VERSION,),
        )
    }


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@pytest.fixture
def sembrada(conn):
    _sembrar_concesiones(conn, [
        _g(0, 1, DIRECTA),
        _g(1, 1, DIRECTA),
        _g(2, 2, GRUPOS),
        _g(3, 3, ABIERTA),
        # Una convocatoria cuya única concesión ya no es vigente.
        _g(4, 4, ICO, valid_to="2025-01-20 00:00:00+00"),
    ])
    conn.commit()
    return conn


class TestUnaFilaPorConvocatoriaVigente:
    def test_la_fila_es_la_de_clasificar_el_titulo(self, sembrada):
        resultado = clasificar_rutas(sembrada)
        esperadas = sorted(
            (i, VERSION, clasificar(t).clase, clasificar(t).regla, METODO)
            for i, t in ((1, DIRECTA), (2, GRUPOS), (3, ABIERTA))
        )
        assert _filas(sembrada) == esperadas
        assert [f[3] for f in esperadas] == ["R2", "R5", "R7"]
        assert resultado == ResultadoRutas(VERSION, 3, 3, 0, 0, 0, Cuota(0, 3, POBLACION))

    def test_una_convocatoria_sin_concesion_vigente_no_da_fila(self, sembrada):
        clasificar_rutas(sembrada)
        assert 4 not in {f[0] for f in _filas(sembrada)}


class TestUnaSegundaPasadaNoEscribe:
    def test_ni_xmin_ni_clasificado_en_se_mueven(self, sembrada):
        clasificar_rutas(sembrada)
        sembrada.commit()
        antes = _marcas(sembrada)
        sembrada.rollback()
        resultado = clasificar_rutas(sembrada)
        sembrada.commit()
        assert _marcas(sembrada) == antes
        assert (resultado.nuevas, resultado.cambiadas, resultado.sin_cambios) == (0, 0, 3)


class TestUnTituloCambiado:
    def test_reescribe_solo_esa_fila(self, sembrada):
        clasificar_rutas(sembrada)
        sembrada.commit()
        antes = _marcas(sembrada)
        with sembrada.cursor() as cur:
            cur.execute(
                "UPDATE concesion SET valid_to = '2025-02-01 00:00:00+00'"
                " WHERE id = %s AND valid_to IS NULL",
                (940_003,),
            )
        _sembrar_concesiones(sembrada, [_g(10, 3, ICO, valid_from="2025-02-01 00:00:00+00")])
        sembrada.commit()
        resultado = clasificar_rutas(sembrada)
        sembrada.commit()
        despues = _marcas(sembrada)
        assert (resultado.nuevas, resultado.cambiadas, resultado.sin_cambios) == (0, 1, 2)
        assert despues[1] == antes[1] and despues[2] == antes[2]
        assert despues[3] != antes[3]
        assert (3, VERSION, "sin_determinar", "ninguna", METODO) in _filas(sembrada)

    def test_un_titulo_que_se_clasifica_igual_no_la_toca(self, sembrada):
        # Cabecera de `0027`, §(b): la fila se reescribe cuando cambia la
        # clasificación, no cuando cambia el título.
        otro = "RESOLUCION DE CONCESION DIRECTA DE UNA SUBVENCION AL CONSORCIO Z"
        assert otro != DIRECTA and clasificar(otro) == clasificar(DIRECTA)
        clasificar_rutas(sembrada)
        sembrada.commit()
        antes = _marcas(sembrada)
        with sembrada.cursor() as cur:
            cur.execute(
                "UPDATE concesion SET valid_to = '2025-02-01 00:00:00+00'"
                " WHERE id_convocatoria = 1 AND valid_to IS NULL"
            )
        _sembrar_concesiones(sembrada, [_g(11, 1, otro, valid_from="2025-02-01 00:00:00+00")])
        sembrada.commit()
        assert _todo(
            sembrada,
            "SELECT DISTINCT convocatoria FROM concesion"
            " WHERE id_convocatoria = 1 AND valid_to IS NULL",
        ) == [(otro,)]
        resultado = clasificar_rutas(sembrada)
        sembrada.commit()
        assert _marcas(sembrada) == antes
        assert (resultado.nuevas, resultado.cambiadas, resultado.sin_cambios) == (0, 0, 3)


class TestVariosTitulosVigentes:
    def test_toma_el_de_la_version_mas_reciente_y_lo_cuenta(self, sembrada):
        _sembrar_concesiones(sembrada, [
            _g(20, 5, ICO, valid_from="2025-01-10 00:00:00+00"),
            _g(21, 5, GRUPOS, valid_from="2025-01-30 00:00:00+00"),
        ])
        sembrada.commit()
        resultado = clasificar_rutas(sembrada)
        assert (5, VERSION, "concesion_directa", "R5", METODO) in _filas(sembrada)
        assert resultado.con_varios_titulos == Cuota(1, 4, POBLACION)

    def test_con_el_mismo_valid_from_gana_el_version_id_mayor(self, sembrada):
        # Dos llamadas, en este orden: `version_id` es identity, así que el
        # de GRUPOS es mayor. ICO va primero a propósito: sin el desempate
        # por `version_id DESC`, el orden de dos filas empatadas lo decide el
        # plan, y en la práctica sale el de inserción -- el de ICO.
        _sembrar_concesiones(sembrada, [_g(30, 6, ICO, valid_from="2025-01-30 00:00:00+00")])
        _sembrar_concesiones(sembrada, [_g(31, 6, GRUPOS, valid_from="2025-01-30 00:00:00+00")])
        sembrada.commit()
        version_id = dict(_todo(
            sembrada,
            "SELECT convocatoria, version_id FROM concesion WHERE id_convocatoria = 6",
        ))
        assert version_id[ICO] < version_id[GRUPOS]
        resultado = clasificar_rutas(sembrada)
        assert (6, VERSION, "concesion_directa", "R5", METODO) in _filas(sembrada)
        assert resultado.con_varios_titulos == Cuota(1, 4, POBLACION)


class TestSinConcesionesVigentes:
    def test_la_fila_se_queda_y_se_cuenta_retenida(self, sembrada):
        clasificar_rutas(sembrada)
        sembrada.commit()
        with sembrada.cursor() as cur:
            cur.execute(
                "UPDATE concesion SET valid_to = '2025-02-01 00:00:00+00'"
                " WHERE id_convocatoria = 2 AND valid_to IS NULL"
            )
        sembrada.commit()
        resultado = clasificar_rutas(sembrada)
        assert (2, VERSION, "concesion_directa", "R5", METODO) in _filas(sembrada)
        assert (resultado.convocatorias_vigentes, resultado.retenidas) == (2, 1)


class TestLasVersionesConviven:
    def test_dos_versiones_de_cada_convocatoria(self, sembrada):
        clasificar_rutas(sembrada)
        clasificar_rutas(
            sembrada,
            clasificar=lambda titulo: Clasificacion("sin_determinar", "ninguna"),
            version="regex-prueba",
            metodo="prueba",
        )
        filas = _filas(sembrada)
        assert len(filas) == 6
        assert [f for f in filas if f[1] == "regex-prueba"] == [
            (i, "regex-prueba", "sin_determinar", "ninguna", "prueba") for i in (1, 2, 3)
        ]
        assert [f[0] for f in filas if f[1] == VERSION] == [1, 2, 3]


_INSERTAR = (
    "INSERT INTO ruta_convocatoria (id_convocatoria, version, clase, regla, metodo)"
    " VALUES (%(id)s, %(version)s, %(clase)s, %(regla)s, %(metodo)s)"
)
_VALIDA = {"id": 1, "version": "v", "clase": "convenio", "regla": "R1", "metodo": "regex"}


class TestLaTabla:
    def test_la_check_rechaza_una_quinta_clase(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(_INSERTAR, {**_VALIDA, "clase": "otra"})
        conn.rollback()

    def test_la_clave_rechaza_dos_filas_de_una_version(self, conn):
        conn.execute(_INSERTAR, _VALIDA)
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(_INSERTAR, _VALIDA)
        conn.rollback()

    @pytest.mark.parametrize("columna", ["version", "regla", "metodo"])
    def test_ninguna_cadena_vacia(self, conn, columna):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(_INSERTAR, {**_VALIDA, columna: ""})
        conn.rollback()

    def test_clasificado_en_se_pone_solo(self, conn):
        conn.execute(_INSERTAR, _VALIDA)
        assert _todo(conn, "SELECT clasificado_en IS NOT NULL FROM ruta_convocatoria") == [(True,)]
        conn.rollback()
