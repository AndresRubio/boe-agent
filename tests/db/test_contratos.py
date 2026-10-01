"""El almacén de contratos: append-only, y el camino sin cambios no escribe."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from boe_agent.db import contratos
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.parseo import anuncios
from boe_agent.parseo.anuncios import Contrato, ContratoEnCuarentena
from tests.conftest import _con_base_de_datos

pytestmark = pytest.mark.db


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _contrato(**cambios) -> Contrato:
    base = {
        "documento_id": "BOE-B-2025-8960",
        "lote": None,
        "adjudicatario_raw": "Suministros Fabricados Uno, S.A.",
        "nif_adjudicatario": "A08435356",
        "importe_adjudicacion": Decimal("4526.60"),
        "nif_organo": "Q2826000H",
        "organo_raw": "Agencia Estatal de Administración Tributaria",
        "nuts_organo": "ES300",
        "departamento_codigo": "E05108",
        "departamento_raw": "MINISTERIO DE HACIENDA",
        "procedimiento_codigo": "1",
        "procedimiento_raw": "Abierto",
        "tipo_contrato_codigo": "1",
        "tipo_contrato_raw": "Suministros",
        "fila_hash": "c" * 64,
    }
    base.update(cambios)
    return Contrato(**base)


def _ahora(conn):
    """El reloj de la base, que es el que pone `l0_documentos.fetched_at` y
    `contrato.valid_from`. El de Python no vale: el contenedor puede ir
    desfasado del anfitrión."""
    return conn.execute("SELECT clock_timestamp()").fetchone()[0]


def _guardar(conn, *, fetched_at=None, **cambios) -> str:
    """`fetched_at` por defecto es "ahora": unos bytes observados después de
    toda versión ya escrita, que es lo que un contrato cambiado significa en
    las pruebas que no hablan de reparseo."""
    return contratos.guardar_contrato(
        conn, _contrato(**cambios), source_url="https://www.boe.es/x",
        fetched_at=_ahora(conn) if fetched_at is None else fetched_at,
    )


#: Las coordenadas del anuncio que estas pruebas cuarentenan. Con nombre
#: porque el grano de `contrato_cuarentena` las lleva dentro y varias pruebas
#: tienen que volver a nombrarlas exactamente: escribirlas a mano en cada una
#: haría que un cambio de ventana pasara por "no había fila" en vez de por el
#: camino que se quiere probar.
DOCUMENTO_CUARENTENA = "BOE-B-2025-9999"
VENTANA_CUARENTENA = "2025-03-12"


def _anclar(
    conn,
    *,
    documento_id: str = DOCUMENTO_CUARENTENA,
    ventana: str = VENTANA_CUARENTENA,
    fuente: str = "boe",
    endpoint: str = "anuncio",
) -> datetime:
    """Deja en L0 el documento del que una cuarentena va a colgar.

    Hace falta desde que `contrato_cuarentena_l0_documentos_fk` existe: una
    cuarentena es un puntero a los bytes exactos que la produjeron, y sin
    fila en `l0_documentos` ese puntero no apunta a nada. Antes estas pruebas
    inventaban las coordenadas y la base las aceptaba, que es justo lo que la
    FK vino a impedir. El camino real --`proyeccion_boe.proyectar_ventana`--
    nunca las inventó: saca las cinco de la propia fila de L0.

    Devuelve el `fetched_at` almacenado, que es la quinta coordenada.
    """
    fetched_at = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documentos (fuente, endpoint, ventana,"
            " documento_id, fetched_at, contenido, content_hash, source_url,"
            " parser_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (fuente, endpoint, ventana, documento_id, fetched_at,
             "<x/>", "a" * 64, "https://www.boe.es/x", "boe_l0/1"),
        )
    conn.commit()
    return fetched_at


def _cuarentenar(conn, fetched_at, *, detalle: str = "no trae valor") -> str:
    """Cuarentena el anuncio anclado por `_anclar`, sobre esa misma
    observación. Devuelve el desenlace."""
    return contratos.poner_en_cuarentena(
        conn,
        ContratoEnCuarentena(DOCUMENTO_CUARENTENA, "sin_importe", detalle, None),
        fuente="boe", endpoint="anuncio", ventana=VENTANA_CUARENTENA,
        fetched_at=fetched_at,
    )


class _CursorConUnIntruso:
    """Un cursor que deja correr a otra conexión justo después del `SELECT` de
    atajo de `poner_en_cuarentena`, y una sola vez.

    Es la única forma de que la carrera ocurra en un test **determinista**: el
    hueco que se quiere abrir está entre dos sentencias de la misma función, y
    con dos hilos de verdad el test pasaría o no según el planificador."""

    def __init__(self, cur, intruso):
        self._cur = cur
        self._intruso = intruso

    def execute(self, consulta, parametros=None):
        resultado = self._cur.execute(consulta, parametros)
        if consulta.lstrip().startswith("SELECT 1 FROM contrato_cuarentena"):
            self._intruso()
        return resultado

    def __getattr__(self, nombre):
        return getattr(self._cur, nombre)

    def __enter__(self):
        self._cur.__enter__()
        return self

    def __exit__(self, *excepcion):
        return self._cur.__exit__(*excepcion)


class _ConexionConUnIntruso:
    """La conexión de siempre, con `cursor()` envuelto. Se llama al intruso
    una sola vez: la segunda sentencia tiene que encontrarse la fila ya
    puesta, no otra."""

    def __init__(self, conn, intruso):
        self._conn = conn
        self._pendiente = [intruso]

    def cursor(self):
        return _CursorConUnIntruso(self._conn.cursor(), self._una_vez)

    def _una_vez(self):
        if self._pendiente:
            self._pendiente.pop()()

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)


def _ultimo_id(conn) -> int | None:
    """`last_value` de la secuencia de `contrato_cuarentena`, o `None` si
    todavía no ha dado ninguno. Es cómo se comprueba que un camino no escribió:
    una fila insertada y borrada no dejaría rastro en `count(*)` y sí aquí."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_sequence_last_value("
            " pg_get_serial_sequence('contrato_cuarentena', 'id'))"
        )
        return cur.fetchone()[0]


class TestGuardar:
    def test_la_primera_vez_es_nuevo(self, conn):
        assert _guardar(conn) == "nuevo"

    def test_vuelve_con_lo_que_se_guardo(self, conn):
        _guardar(conn)
        assert contratos.vigentes(conn, "BOE-B-2025-8960") == [
            ("BOE-B-2025-8960", None, "Suministros Fabricados Uno, S.A.",
             "A08435356", Decimal("4526.60"))
        ]


class TestLaProcedencia:
    def test_la_fila_guarda_la_version_del_parser_que_la_produjo(self, conn):
        """Sin esto, `contrato` era la única L1 cuyo `parser_version` no
        comprobaba nadie: `paginas_redactadas`, `taxonomias`,
        `concesiones_versionadas` y `documentos_integros` sí lo hacen."""
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT parser_version, source_url FROM contrato")
            assert cur.fetchone() == (anuncios.PARSER_VERSION, "https://www.boe.es/x")


class TestReejecutar:
    def test_el_mismo_contrato_no_escribe_nada(self, conn):
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT ingested_at FROM contrato")
            antes = cur.fetchone()[0]
        assert _guardar(conn) == "sin_cambios"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contrato")
            assert cur.fetchone() == (1, antes)

    def test_un_contrato_cambiado_cierra_el_viejo_y_lo_conserva(self, conn):
        _guardar(conn)
        assert _guardar(conn, importe_adjudicacion=Decimal("5000.00"),
                        fila_hash="d" * 64) == "modificado"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == 2
            cur.execute(
                "SELECT importe_adjudicacion FROM contrato"
                " WHERE valid_to IS NOT NULL"
            )
            # El viejo sigue ahí, intacto: nada se borra.
            assert cur.fetchone()[0] == Decimal("4526.60")
            cur.execute(
                "SELECT importe_adjudicacion FROM contrato WHERE valid_to IS NULL"
            )
            assert cur.fetchone()[0] == Decimal("5000.00")

    def test_el_lote_nulo_no_colisiona_consigo_mismo(self, conn):
        # En Postgres dos NULL no colisionan en un UNIQUE. Sin el `coalesce`
        # del índice, los 27 de 30 anuncios sin lote se duplicarían en
        # silencio -- que es justo la mayoría de la población.
        _guardar(conn)
        _guardar(conn, importe_adjudicacion=Decimal("1.00"), fila_hash="e" * 64)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 1


def _foto(conn) -> list[tuple]:
    """Cada versión de `contrato` con lo que una escritura movería: su
    `xmin` (la transacción que la escribió por última vez), `valid_to` e
    `ingested_at`. Dos fotos iguales son cero escrituras sobre la tabla."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT version_id, xmin::text, valid_to, ingested_at FROM contrato"
            " ORDER BY version_id"
        )
        return cur.fetchall()


#: Dos adjudicatarios del mismo lote, como los publica un acuerdo marco.
UNO_DEL_LOTE = dict(
    lote="1", nif_adjudicatario="A47329180",
    adjudicatario_raw="Suministros Fabricados Uno, S.A.", fila_hash="c" * 64,
)
OTRO_DEL_LOTE = dict(
    lote="1", nif_adjudicatario="B46066361",
    adjudicatario_raw="Servicios Fabricados Dos, S.L.", fila_hash="d" * 64,
)


class TestVariosAdjudicatariosEnUnLote:
    """S9c, §2.1: el grano es `(documento_id, lote, clave del adjudicatario)`.
    Con el de `0010` el segundo adjudicatario de un lote cerraba al primero, y
    cada corrida volvía a cambiarlos de sitio."""

    def test_dos_adjudicatarios_de_un_lote_son_dos_nuevos(self, conn):
        assert [_guardar(conn, **UNO_DEL_LOTE), _guardar(conn, **OTRO_DEL_LOTE)] == [
            contratos.CONTRATO_NUEVO, contratos.CONTRATO_NUEVO,
        ]
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 2

    def test_volver_a_guardarlos_es_sin_cambios_y_no_escribe_nada(self, conn):
        _guardar(conn, **UNO_DEL_LOTE)
        _guardar(conn, **OTRO_DEL_LOTE)
        antes = _foto(conn)

        assert [_guardar(conn, **UNO_DEL_LOTE), _guardar(conn, **OTRO_DEL_LOTE)] == [
            contratos.CONTRATO_SIN_CAMBIOS, contratos.CONTRATO_SIN_CAMBIOS,
        ]
        assert _foto(conn) == antes

    def test_el_cambio_de_uno_no_cierra_al_otro(self, conn):
        _guardar(conn, **UNO_DEL_LOTE)
        _guardar(conn, **OTRO_DEL_LOTE)

        assert _guardar(
            conn, **{**UNO_DEL_LOTE, "importe_adjudicacion": Decimal("5000.00"),
                     "fila_hash": "e" * 64},
        ) == contratos.CONTRATO_MODIFICADO

        with conn.cursor() as cur:
            cur.execute(
                "SELECT nif_adjudicatario, importe_adjudicacion FROM contrato"
                " WHERE valid_to IS NULL ORDER BY nif_adjudicatario"
            )
            assert cur.fetchall() == [
                ("A47329180", Decimal("5000.00")), ("B46066361", Decimal("4526.60")),
            ]

    def test_el_mismo_nif_con_otra_caja_es_el_mismo_adjudicatario(self, conn):
        # La clave es `upper(nif)`: la fuente varía la caja (`0025` §(b)).
        _guardar(conn, **UNO_DEL_LOTE)
        assert _guardar(
            conn, **{**UNO_DEL_LOTE, "nif_adjudicatario": "a47329180", "fila_hash": "e" * 64},
        ) == contratos.CONTRATO_MODIFICADO
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 1

    def test_vigentes_los_ordena_por_lote_y_por_clave(self, conn):
        _guardar(conn, **OTRO_DEL_LOTE)
        _guardar(conn, **UNO_DEL_LOTE)
        assert [f[3] for f in contratos.vigentes(conn, "BOE-B-2025-8960")] == [
            "A47329180", "B46066361",
        ]


class TestLaClaveLaCalculaLaBase:
    def test_claves_devuelve_lote_y_clave_de_cada_contrato_en_su_orden(self, conn):
        # La clave se define una vez, en `0029`; Python la pide, no la copia.
        assert contratos.claves(
            conn,
            [
                _contrato(lote="1", nif_adjudicatario="a08435356"),
                _contrato(nif_adjudicatario="****1234*", adjudicatario_raw="Ana Pérez"),
                _contrato(nif_adjudicatario=None, adjudicatario_raw="Luis Gómez"),
            ],
        ) == [("1", "A08435356"), (None, "Ana Pérez"), (None, "Luis Gómez")]


class TestCerrarAusentes:
    """S9c, §2.1: lo que el anuncio ya no trae se cierra, lote a lote. Aquí
    la función sola; el conductor la prueba con anuncios de verdad en
    `tests/comandos/test_proyeccion_boe.py`."""

    def test_sin_nada_que_cerrar_no_escribe_nada(self, conn):
        _guardar(conn, **UNO_DEL_LOTE)
        _guardar(conn, **OTRO_DEL_LOTE)
        antes = _foto(conn)

        assert contratos.cerrar_ausentes(
            conn, "BOE-B-2025-8960", [("1", "A47329180"), ("1", "B46066361")],
        ) == []
        assert _foto(conn) == antes

    def test_cierra_la_clave_ausente_y_la_devuelve(self, conn):
        _guardar(conn, **UNO_DEL_LOTE)
        _guardar(conn, **OTRO_DEL_LOTE)

        assert contratos.cerrar_ausentes(
            conn, "BOE-B-2025-8960", [("1", "A47329180")],
        ) == [("1", "B46066361")]
        with conn.cursor() as cur:
            # Cerrada, no borrada.
            cur.execute(
                "SELECT nif_adjudicatario, valid_to IS NULL FROM contrato"
                " ORDER BY nif_adjudicatario"
            )
            assert cur.fetchall() == [("A47329180", True), ("B46066361", False)]

    def test_un_lote_rechazado_no_se_toca(self, conn):
        _guardar(conn, **UNO_DEL_LOTE)
        _guardar(conn, **{**OTRO_DEL_LOTE, "lote": "2"})

        assert contratos.cerrar_ausentes(
            conn, "BOE-B-2025-8960", [], lotes_rechazados=["2"],
        ) == [("1", "A47329180")]
        with conn.cursor() as cur:
            cur.execute(
                "SELECT lote FROM contrato WHERE valid_to IS NULL ORDER BY lote"
            )
            assert cur.fetchall() == [("2",)]


#: Unos bytes observados mucho antes de cualquier `valid_from` de estas pruebas.
OBSERVADO_ANTES = datetime(2025, 1, 15, tzinfo=timezone.utc)

#: Lo que el parser `/3` producía: sin los cuatro campos de `<analisis>`.
SIN_ANALISIS = dict(
    procedimiento_codigo=None, procedimiento_raw=None,
    tipo_contrato_codigo=None, tipo_contrato_raw=None,
)


class TestUnCambioDelParserNoEsUnaCorreccion:
    """S6b, §7 del diseño. `concesiones_versionadas` distingue `corregida` de
    `reparseada`; `contrato` no lo hacía, y un cambio de `PARSER_VERSION`
    re-escribía cada contrato vigente como `modificado`, que en la historia
    se lee "el BOE corrigió esto". `contrato` no tiene `content_hash`: los
    bytes se juzgan por la observación de L0 que se está proyectando."""

    def test_los_mismos_bytes_con_otro_parser_son_reparseado(self, conn, monkeypatch):
        monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")
        assert _guardar(conn, fetched_at=OBSERVADO_ANTES, **SIN_ANALISIS) == "nuevo"
        monkeypatch.undo()

        desenlace = _guardar(conn, fetched_at=OBSERVADO_ANTES, fila_hash="d" * 64)

        assert desenlace == contratos.CONTRATO_REPARSEADO
        # Append-only igual que `modificado`: la vieja se cierra y se conserva.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT parser_version, valid_to IS NULL FROM contrato"
                " ORDER BY version_id"
            )
            assert cur.fetchall() == [
                ("anuncios_l1/3", False), (anuncios.PARSER_VERSION, True),
            ]

    def test_bytes_observados_despues_son_modificado_aunque_cambie_el_parser(
        self, conn, monkeypatch
    ):
        # Cuando se mueven las dos cosas manda la corrección, la afirmación
        # más fuerte: la misma regla que `concesiones_versionadas`.
        monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")
        _guardar(conn, fetched_at=OBSERVADO_ANTES, **SIN_ANALISIS)
        monkeypatch.undo()

        assert _guardar(conn, fila_hash="d" * 64) == contratos.CONTRATO_MODIFICADO

    def test_bytes_observados_en_el_instante_de_la_vigente_son_los_mismos(
        self, conn, monkeypatch
    ):
        # La frontera: `fetched_at == valid_from` dice que esos bytes ya
        # estaban cuando se escribió la vigente.
        monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")
        _guardar(conn, fetched_at=OBSERVADO_ANTES, **SIN_ANALISIS)
        monkeypatch.undo()
        (valid_from,) = conn.execute("SELECT valid_from FROM contrato").fetchone()

        assert _guardar(conn, fetched_at=valid_from, fila_hash="d" * 64) == (
            contratos.CONTRATO_REPARSEADO
        )

    @pytest.mark.parametrize(
        "fetched_at", [datetime(2025, 1, 15), None], ids=["sin_zona", "none"]
    )
    def test_un_fetched_at_sin_zona_se_rechaza_antes_de_escribir(self, conn, fetched_at):
        # Comparar un `datetime` sin zona (o `None`) con `valid_from` lanza
        # `TypeError`, y lo lanzaba DESPUÉS del `commit`: la versión nueva
        # quedaba escrita y el llamante recibía un error en vez del desenlace.
        _guardar(conn)

        with pytest.raises(ValueError, match="fetched_at"):
            contratos.guardar_contrato(
                conn, _contrato(fila_hash="d" * 64),
                source_url="https://www.boe.es/x", fetched_at=fetched_at,
            )

        with conn.cursor() as cur:
            cur.execute("SELECT fila_hash, valid_to IS NULL FROM contrato")
            assert cur.fetchall() == [("c" * 64, True)]

    def test_los_cuatro_desenlaces_son_cuatro_textos(self):
        assert contratos.DESENLACES_DE_CONTRATO == (
            "nuevo", "sin_cambios", "modificado", "reparseado",
        )


class TestLoQueLaFuentePuedeRomper:
    def test_un_importe_negativo_es_ContratoIncoherente(self, conn):
        # El parser no produce negativos (ninguno en 1.648 contratos de enero
        # y febrero de 2025); `Contrato` no valida, así que se construye aquí
        # para ejercer la guarda que queda, `contrato_importe_no_negativo`.
        with pytest.raises(contratos.ContratoIncoherente):
            _guardar(conn, importe_adjudicacion=Decimal("-1"))

    def test_y_la_conexion_sigue_usable_despues(self, conn):
        # Sin el rollback, todo lo que viniera detrás moriría con
        # `InFailedSqlTransaction`: un fallo en el anuncio 3 de 46 produciría
        # 43 errores en cascada que no son suyos.
        with pytest.raises(contratos.ContratoIncoherente):
            _guardar(conn, importe_adjudicacion=Decimal("-1"))
        assert _guardar(conn) == "nuevo"

    def test_un_importe_de_cero_se_guarda(self, conn):
        # `0028` (S9b): el BOE publica adjudicaciones a 0,00 euros (acuerdos
        # marco, concesiones, servicios sin coste) y se guardan tal cual.
        assert _guardar(conn, importe_adjudicacion=Decimal("0.00")) == "nuevo"
        with conn.cursor() as cur:
            cur.execute("SELECT importe_adjudicacion FROM contrato")
            assert cur.fetchall() == [(Decimal("0.00"),)]

    def test_un_hash_roto_NO_es_ContratoIncoherente(self, conn):
        # Es nuestro. Sube crudo para que no se lo trague el
        # `except ErrorIngesta` del conductor.
        import psycopg

        with pytest.raises(psycopg.errors.CheckViolation):
            _guardar(conn, fila_hash="no-es-un-sha256")


class TestCuarentena:
    def test_lo_que_no_se_entendio_queda_anotado(self, conn):
        fetched_at = _anclar(conn)
        contratos.poner_en_cuarentena(
            conn,
            ContratoEnCuarentena("BOE-B-2025-9999", "sin_importe", "no trae valor", None),
            fuente="boe", endpoint="anuncio", ventana="2025-03-12",
            fetched_at=fetched_at,
        )
        assert contratos.cuarentena_pendiente(conn, "2025-03-12") == [
            ("BOE-B-2025-9999", "sin_importe", "no trae valor")
        ]

    def test_conserva_lo_que_si_se_pudo_leer(self, conn):
        fetched_at = _anclar(conn)
        contratos.poner_en_cuarentena(
            conn,
            ContratoEnCuarentena(
                "BOE-B-2025-9999", "sin_importe", "x", {"adjudicatarios": 2}
            ),
            fuente="boe", endpoint="anuncio", ventana="2025-03-12",
            fetched_at=fetched_at,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT parcial FROM contrato_cuarentena")
            assert cur.fetchone()[0] == {"adjudicatarios": 2}

    def test_un_invariante_desconocido_se_rechaza(self, conn):
        # Conjunto cerrado a propósito: uno nuevo obliga a pasar por la
        # migración, que es donde se decide si de verdad es nuevo.
        import psycopg

        with pytest.raises(psycopg.errors.CheckViolation):
            contratos.poner_en_cuarentena(
                conn,
                ContratoEnCuarentena("BOE-B-2025-9999", "me_lo_invento", "x", None),
                fuente="boe", endpoint="anuncio", ventana="2025-03-12",
                fetched_at=datetime.now(timezone.utc),
            )

    def test_volver_a_proyectar_el_mismo_anuncio_roto_no_lo_anota_dos_veces(self, conn):
        """Un replay no es una anomalía nueva. Lo decide
        `contrato_cuarentena_grano`, no el `SELECT` de atajo."""
        fetched_at = _anclar(conn)

        primero = _cuarentenar(conn, fetched_at)
        segundo = _cuarentenar(conn, fetched_at)

        assert (primero, segundo) == (
            contratos.CUARENTENA_NUEVA, contratos.CUARENTENA_REPLAY
        )
        assert len(contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA)) == 1

    def test_el_replay_no_gasta_ni_un_valor_de_la_secuencia(self, conn):
        """"Cero escrituras" es literal: ni una fila, ni un `id` quemado. Un
        día estable con cuarentenas crónicas se reproyecta a diario."""
        fetched_at = _anclar(conn)
        _cuarentenar(conn, fetched_at)
        antes = _ultimo_id(conn)

        _cuarentenar(conn, fetched_at)

        assert _ultimo_id(conn) == antes

    def test_otra_version_del_parser_sobre_el_mismo_anuncio_deja_su_propia_anotacion(
        self, conn, monkeypatch
    ):
        """Que otra versión del parser también lo rechace es un hecho distinto
        de que lo rechazara la anterior, y es justo lo que este libro conserva."""
        fetched_at = _anclar(conn)
        _cuarentenar(conn, fetched_at)

        # Derivada de la vigente y no escrita a mano: con `anuncios_l1/5`
        # literal, la subida de S9c a `/5` dejó esta "otra" versión igual a la
        # vigente y el test sin objeto.
        monkeypatch.setattr(anuncios, "PARSER_VERSION", f"{anuncios.PARSER_VERSION}-siguiente")
        assert _cuarentenar(conn, fetched_at) == contratos.CUARENTENA_NUEVA

        # La anotación es suya: dos filas pendientes, las dos conservadas...
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL"
            )
            assert cur.fetchone()[0] == 2
        # ...pero el parte nombra anuncios, y éste es uno (S6b, §7, decisión
        # del controlador del 2026-09-25).
        assert len(contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA)) == 1


class TestElAnuncioQueSeArreglaYVuelveARomperse:
    """La divergencia que la unidad 9 dejó abierta: `contrato_cuarentena_grano`
    **no** incluye `resuelta_en`, así que una rotura nueva sobre un grano ya
    resuelto choca con la fila vieja. Lo que se hace con ella es reabrirla.

    No es hipotético aunque el parser sea determinista:
    `marcar_cuarentena_resuelta` cierra por `(ventana, documento_id)`, que es
    más grueso que el grano, así que una pasada con el parser B cierra la fila
    que dejó el parser A y volver a A --revertir el bump de `PARSER_VERSION`--
    rompe otra vez ese mismo grano."""

    def test_vuelve_a_la_lista_de_pendientes_en_vez_de_desaparecer_del_parte(
        self, conn
    ):
        """**La afirmación que importa**, y la que un `ON CONFLICT DO NOTHING`
        rompería en silencio: `cuarentena_pendiente` filtra por `resuelta_en
        IS NULL`, así que tragarse la colisión borraría del parte un anuncio
        que de verdad está roto. Medido en la unidad 4 con este mismo grano
        (Critical 2 de `0007`): `cuarentenados=289` con
        `cuarentena_pendiente=0`."""
        fetched_at = _anclar(conn)
        _cuarentenar(conn, fetched_at)
        contratos.marcar_cuarentena_resuelta(
            conn, ventana=VENTANA_CUARENTENA, documento_id=DOCUMENTO_CUARENTENA
        )
        assert contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA) == []

        desenlace = _cuarentenar(conn, fetched_at, detalle="sigue sin traer valor")

        assert desenlace == contratos.CUARENTENA_REABIERTA
        pendientes = contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA)
        assert [fila[0] for fila in pendientes] == [DOCUMENTO_CUARENTENA]
        assert pendientes[0][2].startswith("sigue sin traer valor")

    def test_el_parte_dice_desde_cuando_se_le_creia_arreglado(self, conn):
        """Reabrir no puede borrar en silencio que una vez se resolvió: el
        `detalle` --que es lo que la tercera guarda imprime-- fecha la
        resolución anterior. `detectada_en` no puede decirlo: una fila es una
        fila y se queda con la PRIMERA detección."""
        fetched_at = _anclar(conn)
        _cuarentenar(conn, fetched_at)
        contratos.marcar_cuarentena_resuelta(
            conn, ventana=VENTANA_CUARENTENA, documento_id=DOCUMENTO_CUARENTENA
        )
        with conn.cursor() as cur:
            cur.execute("SELECT resuelta_en FROM contrato_cuarentena")
            (resuelta_en,) = cur.fetchone()

        _cuarentenar(conn, fetched_at)

        (detalle,) = [
            fila[2] for fila in contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA)
        ]
        assert "ya se había resuelto" in detalle
        assert str(resuelta_en.year) in detalle
        assert f"{resuelta_en.month:02d}-{resuelta_en.day:02d}" in detalle

    def test_el_regreso_no_inventa_una_segunda_anotacion(self, conn):
        """Una fila por grano sigue siendo una fila por grano: reabrir es lo
        contrario de duplicar, y `detectada_en` no se mueve."""
        fetched_at = _anclar(conn)
        _cuarentenar(conn, fetched_at)
        with conn.cursor() as cur:
            cur.execute("SELECT detectada_en FROM contrato_cuarentena")
            (detectada_en,) = cur.fetchone()
        contratos.marcar_cuarentena_resuelta(
            conn, ventana=VENTANA_CUARENTENA, documento_id=DOCUMENTO_CUARENTENA
        )

        _cuarentenar(conn, fetched_at)

        with conn.cursor() as cur:
            cur.execute("SELECT count(*), min(detectada_en) FROM contrato_cuarentena")
            assert cur.fetchone() == (1, detectada_en)

    def test_si_otro_proceso_se_adelanta_no_le_pisa_la_anotacion(
        self, conn, dsn_contenedor
    ):
        """La carrera que el `SELECT` de atajo **no** puede cerrar, y que por
        eso cierra el `WHERE ... resuelta_en IS NOT NULL` del `DO UPDATE`.

        El atajo lee "no hay fila pendiente" y entre esa lectura y el `INSERT`
        otra conexión deja una. La sentencia es una sola, así que el motor ve
        el conflicto: sin ese `WHERE`, el `DO UPDATE` se dispararía contra una
        fila **pendiente**, cuyo `resuelta_en` es `NULL`, y concatenarlo
        dejaría el `detalle` entero en `NULL` -- una `NotNullViolation` en
        medio de la proyección de un mes por una fila que ya estaba bien
        anotada. Con el `WHERE`, el desenlace es el que de verdad ha pasado:
        un replay."""
        fetched_at = _anclar(conn)
        intruso = conectar(_con_base_de_datos(dsn_contenedor, conn.info.dbname))
        try:
            desenlace = contratos.poner_en_cuarentena(
                _ConexionConUnIntruso(
                    conn, lambda: _cuarentenar(intruso, fetched_at, detalle="el intruso")
                ),
                ContratoEnCuarentena(DOCUMENTO_CUARENTENA, "sin_importe", "el tarde", None),
                fuente="boe", endpoint="anuncio", ventana=VENTANA_CUARENTENA,
                fetched_at=fetched_at,
            )
        finally:
            intruso.close()

        assert desenlace == contratos.CUARENTENA_REPLAY
        assert contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA) == [
            (DOCUMENTO_CUARENTENA, "sin_importe", "el intruso")
        ]

    def test_diez_ciclos_no_dejan_diez_notas_pegadas(self, conn):
        """El `detalle` se reconstruye desde el de hoy (`EXCLUDED.detalle`) y
        no desde el ya anotado, así que la nota no se acumula. Un `detalle`
        que creciera en cada ciclo dejaría ilegible justo la línea que el
        operador lee."""
        fetched_at = _anclar(conn)
        for _ in range(10):
            _cuarentenar(conn, fetched_at)
            contratos.marcar_cuarentena_resuelta(
                conn, ventana=VENTANA_CUARENTENA, documento_id=DOCUMENTO_CUARENTENA
            )
        _cuarentenar(conn, fetched_at)

        (detalle,) = [
            fila[2] for fila in contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA)
        ]
        assert detalle.count("ya se había resuelto") == 1


class TestElCompradorLlegaAL1:
    """`0013` le da cinco columnas al comprador en `contrato`. Las cuatro
    pruebas de esta clase son la contrapartida de `db/contratos.py`: que las
    cinco viajen tal cual, que su ausencia sea legítima, que no rompan el
    camino sin cambios y que un comprador distinto sí sea un cambio."""

    def test_las_cinco_columnas_guardan_lo_que_el_parser_saco(self, conn):
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT nif_organo, organo_raw, nuts_organo,"
                " departamento_codigo, departamento_raw FROM contrato"
            )
            assert cur.fetchone() == (
                "Q2826000H", "Agencia Estatal de Administración Tributaria",
                "ES300", "E05108", "MINISTERIO DE HACIENDA",
            )

    def test_un_contrato_sin_comprador_se_guarda_igual(self, conn):
        # `nif_organo` es nullable: nada se descarta en silencio.
        _guardar(
            conn, nif_organo=None, organo_raw=None, nuts_organo=None,
            departamento_codigo=None, departamento_raw=None,
        )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT nif_organo, organo_raw, nuts_organo,"
                " departamento_codigo, departamento_raw FROM contrato"
            )
            assert cur.fetchone() == (None, None, None, None, None)

    def test_el_camino_sin_cambios_sigue_sin_escribir_nada(self, conn):
        # La disciplina de `0010`: mismo `fila_hash`, cero escrituras, y
        # `ingested_at` no se mueve.
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT ingested_at FROM contrato")
            antes = cur.fetchone()[0]
        assert _guardar(conn) == "sin_cambios"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contrato")
            assert cur.fetchone() == (1, antes)

    def test_un_comprador_distinto_sobre_el_mismo_grano_abre_version_nueva(self, conn):
        # El comprador entra en `fila_hash`, así que cambiarlo es un cambio.
        _guardar(conn)
        assert _guardar(
            conn, nif_organo="Q2801660H", organo_raw="ADIF - Presidencia",
            fila_hash="d" * 64,
        ) == "modificado"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == 2
            cur.execute(
                "SELECT nif_organo, organo_raw FROM contrato"
                " WHERE valid_to IS NOT NULL"
            )
            # El viejo sigue ahí, intacto: nada se borra.
            assert cur.fetchone() == (
                "Q2826000H", "Agencia Estatal de Administración Tributaria",
            )
            cur.execute(
                "SELECT nif_organo, organo_raw FROM contrato"
                " WHERE valid_to IS NULL"
            )
            assert cur.fetchone() == ("Q2801660H", "ADIF - Presidencia")


class TestElProcedimientoLlegaAL1:
    """`0026` le da cuatro columnas al procedimiento y al tipo de contrato
    (S6b): que viajen tal cual y que su ausencia se guarde como `NULL`."""

    def _cuatro(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT procedimiento_codigo, procedimiento_raw,"
                " tipo_contrato_codigo, tipo_contrato_raw FROM contrato"
            )
            return cur.fetchone()

    def test_las_cuatro_columnas_guardan_lo_que_el_parser_saco(self, conn):
        _guardar(conn)
        assert self._cuatro(conn) == ("1", "Abierto", "1", "Suministros")

    def test_un_anuncio_sin_procedimiento_se_guarda_con_nulos(self, conn):
        _guardar(conn, procedimiento_codigo=None, procedimiento_raw=None)
        assert self._cuatro(conn) == (None, None, "1", "Suministros")


def rutas_de_la_captura() -> list[str]:
    """Los anuncios de los días que capturó la unidad 7 (los 30 contratos de
    sus 29 formalizaciones), leídos del manifiesto y no de un `glob`.

    Por qué: S9c añadió a `tests/fixtures/boe/anuncios/` dos anuncios de otro
    día (2696 y 1075) con varios adjudicatarios por lote, y las pruebas que
    cuentan sobre la captura (`test_adjudicatarios.py`, `test_metricas.py`)
    hablan de los 30 contratos del día capturado: sus cuentas y sus cifras
    son de esa población. El manifiesto es el único sitio donde consta qué
    anuncio es de qué captura
    (`tests/bdd/test_bdd_unidad_8.py::_declarados_del_dia`). Aquí no la usa
    nadie desde la tarea 2 de S9c: `TestLaFixturaEnteraEntra` lee el
    directorio entero. Se queda aquí porque las otras dos la importan de aquí.
    """
    import json
    from pathlib import Path

    manifiesto = json.loads(
        Path("tests/fixtures/boe/manifiesto.json").read_text(encoding="utf-8")
    )
    capturados = {
        identificador
        for dia in manifiesto.values()
        if isinstance(dia, dict)
        for identificador in dia.get("guardados", [])
    }
    return [
        f"tests/fixtures/boe/anuncios/{identificador}.xml"
        for identificador in sorted(capturados)
    ]


class TestLaFixturaEnteraEntra:
    def test_los_68_contratos_de_la_fixtura_se_guardan(self, conn):
        """El corpus real contra el esquema real. Si alguna CHECK estuviera
        mal calibrada, lo dice aquí y no en producción.

        El directorio entero, no sólo la captura de la unidad 7: con el grano
        de S9c (`0029`) cada adjudicatario de un lote es su propio contrato,
        así que los 35 de `BOE-B-2025-2696` y los 3 de `BOE-B-2025-1075`
        entran todos `nuevo`. Con el grano de `0010` se pisaban: el segundo
        adjudicatario de un lote salía `modificado` y cerraba al primero."""
        import glob

        from boe_agent.parseo import anuncios

        guardados = 0
        for ruta in sorted(glob.glob("tests/fixtures/boe/anuncios/*.xml")):
            identificador = ruta.split("/")[-1][:-4]
            texto = open(ruta, encoding="utf-8").read()
            try:
                salida = anuncios.parsear(texto, identificador)
            except anuncios.NoEsUnaFormalizacion:
                continue
            assert not isinstance(salida, ContratoEnCuarentena), identificador
            for contrato in salida:
                assert contratos.guardar_contrato(
                    conn, contrato, source_url="https://www.boe.es/x",
                    fetched_at=datetime(2025, 3, 12, tzinfo=timezone.utc),
                ) == "nuevo"
                guardados += 1
        # 30 de la captura + 35 de 2696 + 3 de 1075, y todos vigentes.
        assert guardados == 68
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 68
            # S6b: el `codigo=""` de tres anuncios de la captura llega como
            # NULL, nunca `''` (la CHECK lo habría rechazado arriba); 2696 no
            # trae procedimiento en sus 35 y 1075 es abierto en sus 3.
            cur.execute(
                "SELECT procedimiento_codigo, count(*) FROM contrato"
                " GROUP BY 1 ORDER BY 1"
            )
            assert cur.fetchall() == [("1", 27), ("3", 3), (None, 38)]
