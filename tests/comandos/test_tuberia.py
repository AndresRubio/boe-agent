"""La corrida programada (`comandos/tuberia.py`, diseño
`2026-11-12-unidad-t2-tuberia-mac-design.md` §2.6 y §11), del cerrojo al
llenado de L0 y la fila de la corrida.

Se conduce `correr` directamente sobre una base migrada, con un `ahora` fijo
(`VIERNES`, salvo donde la prueba dice otro), una `fabrica` de clientes con el
transporte de mentira y un `cargar_taxonomias` que apunta sus llamadas. **No
sale ni un socket**: la BDNS falsa es la `FuenteFalsa` de
`tests/comandos/test_barrido.py` y el BOE, el `BoeFalso` de
`tests/comandos/test_barrido_boe.py`, detrás de `httpx.MockTransport`. Se
importan en vez de copiarse, como hace `tests/comandos/test_cola.py`.

Todo se comprueba contra efectos observables: las filas de `corrida`, de
`corrida_fuente` y de la cola leídas de la base, y las peticiones que llegaron
a cada fuente falsa.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest

from tests.apoyo import servidor_concesiones
from tests.apoyo.conexiones import dsn_de_la_base, no_abre
from tests.apoyo.registro import capturado
from tests.comandos.test_barrido import FuenteFalsa, registros
from tests.comandos.test_barrido_boe import BoeFalso
from tests.comandos.test_proyeccion import _cargar_dia_pequeno_en_l0
from tests.db.test_entidades import F_UTE, _concesiones, _fila, _sembrar
from tests.db.test_vistas import _sembrar_contratos

from boe_agent.comandos import cola, proyeccion, proyeccion_boe, registro, tuberia
from boe_agent.db import cerrojo, corridas
from boe_agent.db import cola as db_cola
from boe_agent.db import convocantes as db_convocantes
from boe_agent.db import entidades as db_entidades
from boe_agent.db import organos as db_organos
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, EstadoDelEsquema, aplicar
from boe_agent.db.taxonomias import cargar
from boe_agent.dominio.calendario import dias_del_rango
from boe_agent.dominio.tipo_entidad import organismos_fuera
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import PersonaFisicaEnL1, TaxonomiaInstrumentosVacia
from boe_agent.red.cliente import Cliente

pytestmark = pytest.mark.db

MADRID = ZoneInfo("Europe/Madrid")

#: Un viernes: `hoy` es 2026-11-13 y `ayer`, 2026-11-12.
VIERNES = datetime(2026, 11, 13, 8, 0, tzinfo=MADRID)
SABADO = datetime(2026, 11, 14, 8, 0, tzinfo=MADRID)
DOMINGO = datetime(2026, 11, 15, 9, 0, tzinfo=MADRID)
LUNES = datetime(2026, 11, 16, 9, 0, tzinfo=MADRID)

FIXTURES = Path(__file__).parents[1] / "fixtures"


def _d(iso: str) -> date:
    return date.fromisoformat(iso)


def _isos(desde: str, hasta: str) -> list[str]:
    return [dia.isoformat() for dia in dias_del_rango(_d(desde), _d(hasta))]


@pytest.fixture
def conn(conexion_migrada):
    """La base migrada con la taxonomía de instrumentos cargada, como la
    encuentra la corrida en 5433."""
    datos = json.loads((FIXTURES / "instrumentos.json").read_text(encoding="utf-8"))
    cargar(conexion_migrada, "instrumentos", datos, source_url="https://fixture/instrumentos")
    return conexion_migrada


def _sembrar_cola(conn, fuente: str, desde: str, hasta: str) -> None:
    """Encola `[desde, hasta]` de `fuente` y lo deja `hecho`, por `db.cola`."""
    db_cola.encolar(conn, fuente=fuente, ventanas=_isos(desde, hasta))
    conn.commit()
    for trabajo in db_cola.reclamar(
        conn, fuente=fuente, n=len(_isos(desde, hasta)), desde=desde, hasta=hasta
    ):
        db_cola.completar(conn, trabajo)


def _matar(conn, fuente: str, ventana: str, error: str) -> None:
    """Deja `ventana` en `dead_letter` con `error`, como tras cinco fallos."""
    conn.execute(
        "UPDATE cola_de_trabajo SET estado = 'dead_letter', intentos = %s, "
        "ultimo_error = %s WHERE fuente = %s AND ventana = %s",
        (db_cola.MAXIMO_INTENTOS, error, fuente, ventana),
    )
    conn.commit()


def _boe_tranquilo(desde: str, hasta: str) -> BoeFalso:
    """Un BOE que publica cada día de `[desde, hasta]` sin sección 5A."""
    boe = BoeFalso()
    for dia in dias_del_rango(_d(desde), _d(hasta)):
        boe.sin_5a(dia)
    return boe


class Fabrica:
    """La `fabrica` de clientes de la corrida: uno nuevo por llamada, con el
    transporte de mentira de su fuente y `reintentos=1`. Más de `limite`
    clientes en una corrida lanzan `AssertionError` (resolución C del plan):
    una pasada que se repitiera sin fin falla en vez de colgarse.

    Con `bloquear_el_primero_de_bdns`, el primer cliente de BDNS contesta todo
    con la página de bloqueo del WAF y no llega a la `FuenteFalsa`: en una
    corrida semanal ese cliente es el de las taxonomías, que va antes del
    llenado."""

    def __init__(self, bdns_falsa: FuenteFalsa, boe_falso: BoeFalso, *,
                 tope: int | None = 1000, limite: int | None = None,
                 bloquear_el_primero_de_bdns: bool = False) -> None:
        self.falsas: dict[str, FuenteFalsa | BoeFalso] = {"bdns": bdns_falsa, "boe": boe_falso}
        self.tope = tope
        self.limite = limite
        self.bloquear_el_primero_de_bdns = bloquear_el_primero_de_bdns
        self.construidos: list[str] = []

    def __call__(self, fuente: str) -> Cliente:
        if self.limite is not None and len(self.construidos) >= self.limite:
            raise AssertionError(f"más de {self.limite} clientes")
        primero_de_bdns = fuente == "bdns" and "bdns" not in self.construidos
        self.construidos.append(fuente)
        if primero_de_bdns and self.bloquear_el_primero_de_bdns:
            transporte = httpx.MockTransport(
                lambda peticion: httpx.Response(200, content=b"<html>Rechazada</html>")
            )
        else:
            transporte = httpx.MockTransport(self.falsas[fuente].handler)
        return Cliente(transport=transporte, reintentos=1, tope=self.tope)


class TaxonomiasQuePiden:
    """Un `cargar_taxonomias` que pide de verdad la primera taxonomía por el
    cliente que recibe (`bdns.traer_taxonomia`) y apunta cada llamada."""

    def __init__(self) -> None:
        self.llamadas = 0

    def __call__(self, conn, cliente) -> None:
        self.llamadas += 1
        bdns.traer_taxonomia(cliente, bdns.TAXONOMIAS[0])


class Taxonomias:
    """El `cargar_taxonomias` de la corrida: apunta cada llamada y, si se le
    da, lanza `error`."""

    def __init__(self, error: Exception | None = None) -> None:
        self.llamadas = 0
        self.error = error

    def __call__(self, conn, cliente) -> None:
        self.llamadas += 1
        if self.error is not None:
            raise self.error


@pytest.fixture
def correr(conn, tmp_path):
    """Corre `tuberia.correr` sobre `conn` con `ahora`, la fábrica y el doble de
    las taxonomías que se le den."""

    def _correr(fabrica: Fabrica, *, ahora: datetime = VIERNES,
                taxonomias_: Taxonomias | None = None) -> tuberia.Informe:
        return tuberia.correr(
            conn,
            configuracion=tuberia.Configuracion(imagen="abc1234", datos=tmp_path),
            ahora=ahora,
            fabrica=fabrica,
            cargar_taxonomias=taxonomias_ if taxonomias_ is not None else Taxonomias(),
        )

    return _correr


def _consultar(conn, consulta: str, parametros: tuple = ()) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        columnas = [c.name for c in cur.description]
        filas = [dict(zip(columnas, fila, strict=True)) for fila in cur.fetchall()]
    conn.rollback()
    return filas


def _corrida(conn, corrida_id: int) -> dict:
    [fila] = _consultar(conn, "SELECT * FROM corrida WHERE id = %s", (corrida_id,))
    return fila


def _fuente(conn, corrida_id: int, fuente: str) -> dict:
    [fila] = _consultar(
        conn, "SELECT * FROM corrida_fuente WHERE corrida_id = %s AND fuente = %s",
        (corrida_id, fuente),
    )
    return fila


def _cola(conn, fuente: str) -> dict[str, dict]:
    return {
        fila["ventana"]: fila
        for fila in _consultar(
            conn,
            "SELECT ventana, estado, intentos, ultimo_error FROM cola_de_trabajo "
            "WHERE fuente = %s ORDER BY ventana",
            (fuente,),
        )
    }


def _toda_la_cola(conn) -> list[dict]:
    return _consultar(conn, "SELECT * FROM cola_de_trabajo ORDER BY fuente, ventana")


def _organizaciones(dia: str, desde: int, cuantas: int) -> list[dict]:
    """`cuantas` organizaciones reales del fixture de 2026-09-03 a partir de la
    número `desde`, con `fechaConcesion` reescrita a `dia`: proyectan limpias,
    a diferencia de `registros()`, cuyos registros sintéticos acaban todos en
    cuarentena (`CuarentenaExcesiva`)."""
    organizaciones = [
        {**r, "fechaConcesion": dia}
        for r in servidor_concesiones.registros_del_dia()
        if not es_persona_fisica(r)
    ]
    return organizaciones[desde:desde + cuantas]


def _concesiones_del_dia(conn, dia: str) -> int:
    [fila] = _consultar(
        conn, "SELECT count(*) AS n FROM concesion WHERE fecha_concesion = %s AND valid_to IS NULL",
        (_d(dia),),
    )
    return fila["n"]


def _proyectadas(eventos, fuente: str) -> list[str]:
    """Las ventanas de `fuente` que la corrida proyectó, por sus eventos
    `proyeccion.ventana`."""
    return [e["ventana"] for e in eventos.de("proyeccion.ventana") if e["fuente"] == fuente]


def _claves(informe: tuberia.Informe) -> set[str]:
    return {a.clave for a in informe.avisos}


# --- El esquema ------------------------------------------------------------


def test_con_0042_pendiente_se_niega_sin_escribir(conexion_bd, tmp_path, capsys):
    """Review Focus 4. El dueño aún no aplicó `0042`: la corrida no aplica
    migraciones, sale con 2, lo dice por stderr y no escribe nada."""
    sin_0042 = tmp_path / "sin_0042"
    sin_0042.mkdir()
    for fichero in DIRECTORIO_POR_DEFECTO.glob("*.sql"):
        if fichero.name != "0042_corridas.sql":
            shutil.copy(fichero, sin_0042 / fichero.name)
    aplicar(conexion_bd, sin_0042)
    _sembrar_cola(conexion_bd, "bdns", "2026-11-01", "2026-11-09")
    antes = _toda_la_cola(conexion_bd)

    informe = tuberia.correr(
        conexion_bd,
        configuracion=tuberia.Configuracion(imagen="abc1234", datos=tmp_path),
        ahora=VIERNES,
        fabrica=Fabrica(FuenteFalsa(), BoeFalso(), limite=0),
        cargar_taxonomias=Taxonomias(AssertionError("no se cargan")),
    )

    assert informe.resultado == "rechazada"
    assert informe.salida == 2
    assert informe.corrida_id is None
    assert "0042_corridas" in capsys.readouterr().err
    [fila] = _consultar(conexion_bd, "SELECT to_regclass('public.corrida') AS t")
    assert fila["t"] is None
    assert _toda_la_cola(conexion_bd) == antes


def test_un_esquema_alterado_escribe_una_rechazada_sin_fuentes(conn, correr, monkeypatch):
    """Con `0042` aplicada, la negativa deja su fila de `corrida` y ninguna de
    `corrida_fuente`, y no toca la cola."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    antes = _toda_la_cola(conn)
    monkeypatch.setattr(
        tuberia.migraciones, "estado",
        lambda conn_, directorio: EstadoDelEsquema((), (), ("0007_x",)),
    )

    informe = correr(Fabrica(FuenteFalsa(), BoeFalso(), limite=0))

    assert (informe.resultado, informe.salida) == ("rechazada", 2)
    corrida = _corrida(conn, informe.corrida_id)
    assert corrida["resultado"] == "rechazada"
    assert corrida["semanal"] is False
    assert corrida["avisos"] == []
    assert corrida["cuentas"]["esquema"]["alteradas"] == ["0007_x"]
    assert _consultar(conn, "SELECT * FROM corrida_fuente") == []
    assert _toda_la_cola(conn) == antes


# --- Las ventanas ----------------------------------------------------------


def test_las_ventanas_acaban_ayer_en_madrid(conn, correr):
    _sembrar_cola(conn, "bdns", "2026-07-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-07-01", "2026-11-09")
    fuente = FuenteFalsa()
    boe = _boe_tranquilo("2026-11-10", "2026-11-12")

    informe = correr(Fabrica(fuente, boe))

    bdns_fila = _fuente(conn, informe.corrida_id, "bdns")
    assert (bdns_fila["desde"], bdns_fila["hasta"]) == ("2026-07-16", "2026-11-12")
    assert "2026-07-16" in fuente.sondas and "2026-11-12" in fuente.sondas
    assert max(fuente.sondas) == "2026-11-12"
    boe_fila = _fuente(conn, informe.corrida_id, "boe")
    assert (boe_fila["desde"], boe_fila["hasta"]) == ("2026-11-10", "2026-11-12")
    assert boe.sumarios_pedidos == ["2026-11-10", "2026-11-11", "2026-11-12"]
    assert _corrida(conn, informe.corrida_id)["cuentas"]["profunda"]["hasta"] == "2026-07-15"
    assert bdns_fila["proyeccion_terminada"] is True
    assert bdns_fila["corte_de_proyeccion"] is not None


def test_una_cola_vacia_no_se_carga_sola(conn, correr):
    """Review Focus 5. Una base nueva se carga a mano (DT2-7)."""
    fuente, boe = FuenteFalsa(), BoeFalso()

    informe = correr(Fabrica(fuente, boe))

    for nombre in ("bdns", "boe"):
        fila = _fuente(conn, informe.corrida_id, nombre)
        assert fila["omitida"] == "cola vacía"
        assert (fila["desde"], fila["hasta"], fila["pasadas"]) == (None, None, 0)
    assert fuente.peticiones == [] and boe.peticiones == []
    assert _toda_la_cola(conn) == []


def test_una_cola_joven_no_encola_dias_anteriores_a_su_primer_dia(conn, correr):
    """Review Focus 2, departure 3: el re-barrido de 120 días no estira hacia
    atrás una cola más joven."""
    _sembrar_cola(conn, "bdns", "2026-10-01", "2026-11-09")

    informe = correr(Fabrica(FuenteFalsa(), BoeFalso()))

    db_cola_extremos = db_cola.extremos(conn, fuente="bdns")
    conn.rollback()
    assert db_cola_extremos == ("2026-10-01", "2026-11-12")
    assert _fuente(conn, informe.corrida_id, "bdns")["desde"] == "2026-10-01"


def test_tras_semanas_apagado_la_ventana_empieza_en_el_primer_dia_nuevo(conn, correr):
    """Review Focus 1. La cola acaba mucho antes de `ayer - 119`: la ventana
    empieza en el primer día nuevo y llega a ayer, y la pasada profunda no
    re-arma un rango que ya tenía esos días nuevos `pendiente`."""
    _sembrar_cola(conn, "bdns", "2026-05-01", "2026-06-01")
    _sembrar_cola(conn, "boe", "2026-05-01", "2026-06-01")

    informe = correr(Fabrica(FuenteFalsa(), _boe_tranquilo("2026-06-02", "2026-11-12")))

    assert _fuente(conn, informe.corrida_id, "bdns")["desde"] == "2026-06-02"
    cola = _cola(conn, "bdns")
    assert all(cola[v]["estado"] == "hecho" for v in _isos("2026-06-02", "2026-11-12"))
    assert _corrida(conn, informe.corrida_id)["cuentas"]["profunda"]["rearmada"] is False


# --- Las paradas -----------------------------------------------------------


def _bloquear_la_sonda(numero: int):
    """Un `alterar` que contesta la sonda número `numero` con la página de
    bloqueo del WAF (HTML con status 200)."""
    vistas: list[str] = []

    def alterar(peticion, cuerpo):
        if peticion.page_size == 1:
            vistas.append(peticion.ventana)
            if len(vistas) == numero:
                return httpx.Response(200, content=b"<html>Rechazada</html>")
        return cuerpo

    return alterar


def test_un_bloqueo_en_bdns_deja_correr_al_boe_y_la_siguiente_corrida_del_dia_no_vuelve(
    conn, correr
):
    """DT2-6: un bloqueo para su fuente el resto del día en Madrid; la otra
    fuente sigue. La cola llega más atrás que `ayer - 120`, así que la pasada
    profunda, que el bloqueo impide, deja la semanal por hacer."""
    _sembrar_cola(conn, "bdns", "2026-07-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-01", "2026-11-09")
    fuente = FuenteFalsa(alterar=_bloquear_la_sonda(2))
    fabrica = Fabrica(fuente, _boe_tranquilo("2026-11-10", "2026-11-12"))
    taxos = Taxonomias()

    primera = correr(fabrica, taxonomias_=taxos)
    assert taxos.llamadas == 1
    assert _corrida(conn, primera.corrida_id)["semanal"] is False

    fila = _fuente(conn, primera.corrida_id, "bdns")
    assert (fila["parada"], fila["dia_parado"]) == ("bloqueo", "2026-07-17")
    assert all(_cola(conn, "boe")[v]["estado"] == "hecho" for v in _isos("2026-11-10", "2026-11-12"))
    assert primera.resultado == "incompleta" and primera.salida == 1

    pedidas = len(fuente.peticiones)
    segunda = correr(fabrica, taxonomias_=taxos)

    assert _fuente(conn, segunda.corrida_id, "bdns")["omitida"] == "bloqueo de hoy"
    assert len(fuente.peticiones) == pedidas
    # La semanal sigue por hacer, y aun así las taxonomías no van a una BDNS
    # que hoy ya bloqueó.
    assert taxos.llamadas == 1
    assert _corrida(conn, segunda.corrida_id)["semanal"] is False


def test_un_bloqueo_al_cargar_las_taxonomias_bloquea_bdns_para_la_corrida(conn, correr):
    """Departure 6 con DT2-6: el cliente de las taxonomías encuentra el WAF, y
    BDNS cuenta como bloqueada. No se llena, su fila dice `bloqueo` para que la
    corrida siguiente del día la omita, y el BOE sigue."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-01", "2026-11-09")
    fuente = FuenteFalsa()
    fabrica = Fabrica(fuente, _boe_tranquilo("2026-11-10", "2026-11-12"),
                      bloquear_el_primero_de_bdns=True)
    taxos = TaxonomiasQuePiden()

    informe = correr(fabrica, taxonomias_=taxos)

    assert taxos.llamadas == 1
    fila = _fuente(conn, informe.corrida_id, "bdns")
    assert (fila["parada"], fila["pasadas"], fila["peticiones"]) == ("bloqueo", 0, 0)
    assert fuente.peticiones == []
    assert fabrica.construidos.count("bdns") == 1
    assert all(_cola(conn, "boe")[v]["estado"] == "hecho" for v in _isos("2026-11-10", "2026-11-12"))
    assert "taxonomias:BloqueoWAF" in {a.clave for a in informe.avisos}
    assert informe.resultado == "incompleta"
    assert _corrida(conn, informe.corrida_id)["semanal"] is False
    assert "bdns" in corridas.bloqueadas_hoy(conn, hoy=VIERNES.date())
    conn.rollback()


def test_una_pasada_que_llega_al_tope_tras_cerrar_dias_se_repite(conn, correr):
    """Respuesta 2 del dueño (§9): una pasada que llegó a su tope tras cerrar
    algún día se repite con un cliente nuevo; una que no cerró ninguno, no
    (resoluciones B y C del plan)."""
    _sembrar_cola(conn, "bdns", "2026-11-08", "2026-11-09")
    fuente = FuenteFalsa()
    fabrica = Fabrica(fuente, BoeFalso(), tope=3, limite=5)

    informe = correr(fabrica)

    fila = _fuente(conn, informe.corrida_id, "bdns")
    assert fila["pasadas"] >= 2
    assert fila["parada"] is None
    cola = _cola(conn, "bdns")
    assert all(cola[v]["estado"] == "hecho" for v in _isos("2026-11-08", "2026-11-12"))

    # Un día con registros: la sonda gasta el tope de 1, la página se niega y
    # el día vuelve sin que la pasada cierre ninguno.
    fuente.poner(_d("2026-11-08"), registros(_d("2026-11-08"), 3))
    otra = Fabrica(fuente, BoeFalso(), tope=1, limite=5)

    informe = correr(otra, ahora=SABADO)

    fila = _fuente(conn, informe.corrida_id, "bdns")
    assert (fila["pasadas"], fila["parada"], fila["dia_parado"]) == (1, "tope", "2026-11-08")


def test_tres_dias_fallidos_seguidos_paran_la_fuente(conn, correr):
    """Respuesta 3 del dueño (§9): tres días seguidos fallidos paran la
    fuente para el resto de la corrida."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")

    def cortar(peticion, cuerpo):
        raise httpx.ConnectError("")

    informe = correr(Fabrica(FuenteFalsa(alterar=cortar), BoeFalso()))

    fila = _fuente(conn, informe.corrida_id, "bdns")
    assert fila["parada"] == "fallos_seguidos"
    cola = _cola(conn, "bdns")
    assert [cola[v]["estado"] for v in _isos("2026-11-01", "2026-11-03")] == ["fallido"] * 3
    assert all(
        (cola[v]["estado"], cola[v]["intentos"]) == ("pendiente", 0)
        for v in _isos("2026-11-04", "2026-11-12")
    )


def test_una_persona_en_l0_para_la_fuente_como_parada_dura(conn, correr, monkeypatch, capsys):
    """Una `ParadaDura` acaba su fuente y marca la corrida; la otra fuente
    sigue. Ni la persona ni su identificador llegan a la salida o al registro."""
    _sembrar_cola(conn, "bdns", "2026-11-08", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-01", "2026-11-09")
    monkeypatch.setattr(bdns, "filtrar_personas_fisicas", lambda registros_: (registros_, 0))
    con_persona = registros(_d("2026-11-10"), 4)
    con_persona[2] = {**con_persona[2], "beneficiario": "****1234* NOMBRE INVENTADO"}
    fuente = FuenteFalsa({"2026-11-10": con_persona})

    with capturado() as eventos:
        informe = correr(Fabrica(fuente, _boe_tranquilo("2026-11-10", "2026-11-12")))
    salida = capsys.readouterr()

    assert (informe.resultado, informe.salida) == ("parada_dura", 1)
    assert _fuente(conn, informe.corrida_id, "bdns")["parada_dura"] == "PersonaFisicaEnL0"
    assert all(_cola(conn, "boe")[v]["estado"] == "hecho" for v in _isos("2026-11-10", "2026-11-12"))
    assert "parada_dura:bdns:PersonaFisicaEnL0" in {a.clave for a in informe.avisos}
    for texto in (salida.out, salida.err, eventos.texto):
        assert "****1234*" not in texto
        assert "NOMBRE INVENTADO" not in texto


# --- La fase semanal -------------------------------------------------------


def test_el_domingo_reabre_un_timeout_y_carga_las_taxonomias_y_el_lunes_no(conn, correr):
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    _matar(conn, "bdns", "2026-11-05", "ReadTimeout: la fuente no contesto")
    taxos = Taxonomias()

    domingo = correr(Fabrica(FuenteFalsa(), BoeFalso()), ahora=DOMINGO, taxonomias_=taxos)

    assert _cola(conn, "bdns")["2026-11-05"]["estado"] == "hecho"
    assert taxos.llamadas == 1
    assert _corrida(conn, domingo.corrida_id)["semanal"] is True

    lunes = correr(Fabrica(FuenteFalsa(), BoeFalso()), ahora=LUNES, taxonomias_=taxos)

    assert taxos.llamadas == 1
    assert _corrida(conn, lunes.corrida_id)["semanal"] is False


def test_un_domingo_perdido_se_hace_el_lunes(conn, correr):
    """Respuesta 6 del dueño (§9): sin semanal desde el domingo, el lunes la
    hace."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    taxos = Taxonomias()

    informe = correr(Fabrica(FuenteFalsa(), BoeFalso()), ahora=LUNES, taxonomias_=taxos)

    assert taxos.llamadas == 1
    assert _corrida(conn, informe.corrida_id)["semanal"] is True


def test_unas_taxonomias_que_fallan_dejan_la_semanal_por_hacer(conn, correr):
    """Departure 6, y la resolución G: con las taxonomías falladas la pasada
    profunda no corre, porque la semanal vuelve en la corrida siguiente y un
    rango re-armado cada vez volvería a pedirlo entero."""
    _sembrar_cola(conn, "bdns", "2026-07-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-01", "2026-11-09")
    boe = _boe_tranquilo("2026-11-10", "2026-11-13")
    taxos = Taxonomias(RuntimeError("la taxonomía no llegó"))
    fuente = FuenteFalsa()

    informe = correr(Fabrica(fuente, boe), taxonomias_=taxos)

    corrida = _corrida(conn, informe.corrida_id)
    assert corrida["semanal"] is False
    assert corrida["cuentas"]["profunda"]["corrida"] is False
    assert not set(_isos("2026-07-01", "2026-07-15")) & set(fuente.sondas)
    assert informe.resultado != "al_dia"
    assert "taxonomias:RuntimeError" in {a.clave for a in informe.avisos}

    correr(Fabrica(FuenteFalsa(), boe), ahora=SABADO, taxonomias_=taxos)

    assert taxos.llamadas == 2


def test_una_semanal_cortada_se_reanuda_sin_rearmar(conn, correr):
    """DT2-16. La pasada profunda se bloquea en su cuarto día; la corrida del
    día siguiente reclama lo que quedó abierto y no vuelve a armar el rango,
    así que los tres días que ya hizo no se vuelven a sondear."""
    _sembrar_cola(conn, "bdns", "2026-07-06", "2026-11-09")
    profundos = _isos("2026-07-06", "2026-07-15")

    def bloquear_el_cuarto(peticion, cuerpo):
        if peticion.page_size == 1 and peticion.ventana == profundos[3]:
            return httpx.Response(200, content=b"<html>Rechazada</html>")
        return cuerpo

    fuente = FuenteFalsa(alterar=bloquear_el_cuarto)

    primera = correr(Fabrica(fuente, BoeFalso()))

    cola = _cola(conn, "bdns")
    assert [cola[v]["estado"] for v in profundos[:3]] == ["hecho"] * 3
    assert [cola[v]["estado"] for v in profundos[3:]] == ["pendiente"] * 7
    assert _fuente(conn, primera.corrida_id, "bdns")["parada"] == "bloqueo"
    assert _corrida(conn, primera.corrida_id)["semanal"] is False

    fuente.alterar = None
    sondas_antes = len(fuente.sondas)

    segunda = correr(Fabrica(fuente, BoeFalso()), ahora=SABADO)

    nuevas = fuente.sondas[sondas_antes:]
    assert set(profundos[3:]) <= set(nuevas)
    assert not set(profundos[:3]) & set(nuevas)
    cuentas = _corrida(conn, segunda.corrida_id)["cuentas"]
    assert cuentas["profunda"]["rearmada"] is False
    assert _corrida(conn, segunda.corrida_id)["semanal"] is True


# --- Lo que la corrida encuentra al empezar --------------------------------


def test_un_dia_huerfano_se_cobra_antes_de_llenar(conn, correr):
    """Respuesta 4 del dueño (§9): un `en_curso` sin dueño bajo el cerrojo se
    falla con un intento antes de llenar."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    db_cola.encolar(conn, fuente="bdns", ventanas=["2026-11-05"], rebarrer=True)
    conn.commit()
    [huerfano] = db_cola.reclamar(conn, fuente="bdns", desde="2026-11-05", hasta="2026-11-05")
    assert huerfano.intentos == 0

    informe = correr(Fabrica(FuenteFalsa(), BoeFalso()))

    fila = _cola(conn, "bdns")["2026-11-05"]
    assert (fila["estado"], fila["intentos"]) in {("fallido", 1), ("hecho", 1)}
    assert fila["estado"] == "hecho" or fila["ultimo_error"].startswith("CorridaInterrumpida:")
    assert _corrida(conn, informe.corrida_id)["cuentas"]["huerfanas"]["bdns"] == ["2026-11-05"]


def test_la_segunda_corrida_del_dia_no_repite_la_semanal_ni_los_avisos(conn, correr):
    """Review Focus 3: el arranque al iniciar sesión y la corrida de las 9."""
    _sembrar_cola(conn, "bdns", "2026-07-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-07-01", "2026-11-09")
    _matar(conn, "bdns", "2026-07-01", "KeyError: una clave que nadie esperaba")
    taxos = Taxonomias()
    boe = _boe_tranquilo("2026-11-10", "2026-11-12")

    primera = correr(Fabrica(FuenteFalsa(), boe), taxonomias_=taxos)
    segunda = correr(Fabrica(FuenteFalsa(), boe), taxonomias_=taxos)

    assert taxos.llamadas == 1
    assert _corrida(conn, primera.corrida_id)["semanal"] is True
    clave = "dead_letter:bdns:2026-07-01"
    assert tuberia.Aviso(clave, nuevo=True) in primera.avisos
    assert tuberia.Aviso(clave, nuevo=False) in segunda.avisos
    nuevos_en_la_primera = {a.clave for a in primera.avisos if a.nuevo}
    assert not {a.clave for a in segunda.avisos if a.nuevo} & nuevos_en_la_primera


def test_un_paso_que_falla_al_planear_es_paso_fallido_con_su_fila(conn, correr, monkeypatch):
    """Lo que el diseño deja abierto y Task 7 decide: una excepción al planear
    (aquí, `rebarrer`) es un paso fallido de su fuente, la corrida queda
    `fallida` con su fila y el otro libro sigue."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-01", "2026-11-09")

    def roto(*args, **kwargs):
        raise RuntimeError("marca-del-plan")

    monkeypatch.setattr(cola, "rebarrer", roto)

    informe = correr(Fabrica(FuenteFalsa(), _boe_tranquilo("2026-11-10", "2026-11-12")))

    assert informe.resultado == "fallida"
    assert "paso_fallido:bdns:plan:RuntimeError" in _claves(informe)
    assert _fuente(conn, informe.corrida_id, "bdns")["pasadas"] == 0
    assert all(_cola(conn, "boe")[v]["estado"] == "hecho" for v in _isos("2026-11-10", "2026-11-12"))
    assert "marca-del-plan" not in json.dumps(_corrida(conn, informe.corrida_id), default=str)


def test_un_plan_de_bdns_que_falla_no_da_la_semanal_por_hecha(conn, correr, monkeypatch):
    """Revisión final de T2a, P3: si `extremos` falla al planear BDNS, la
    pasada profunda se queda sin rango, y la semanal no cuenta como hecha
    aunque la reapertura y las taxonomías salieran bien."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-01", "2026-11-09")
    real = db_cola.extremos

    def extremos(conn_, *, fuente):
        if fuente == "bdns":
            raise RuntimeError("marca-de-extremos")
        return real(conn_, fuente=fuente)

    monkeypatch.setattr(db_cola, "extremos", extremos)
    taxos = Taxonomias()

    informe = correr(Fabrica(FuenteFalsa(), _boe_tranquilo("2026-11-10", "2026-11-12")),
                     taxonomias_=taxos)

    assert "paso_fallido:bdns:plan:RuntimeError" in _claves(informe)
    assert taxos.llamadas == 1
    assert _corrida(conn, informe.corrida_id)["semanal"] is False


# --- La proyección ---------------------------------------------------------


def test_se_proyecta_el_dia_que_l0_toco_y_no_el_que_no(conn, correr):
    """DT2-5. Sin proyección anterior, la primera corrida proyecta lo que ella
    misma trajo: el 2026-11-05, guardado antes de empezar, no. La segunda lee
    desde el corte de la primera y, sin nada nuevo en la fuente, no proyecta
    nada."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    _cargar_dia_pequeno_en_l0(conn, ventana="2026-11-05", cuantos=5)
    fuente = FuenteFalsa({
        "2026-11-05": _organizaciones("2026-11-05", 0, 5),
        "2026-11-12": _organizaciones("2026-11-12", 5, 5),
    })

    primera = correr(Fabrica(fuente, BoeFalso()))

    fila = _fuente(conn, primera.corrida_id, "bdns")
    assert fila["corte_de_proyeccion"] is not None
    assert fila["proyeccion_terminada"] is True
    assert fila["sin_proyectar"] == []
    assert _concesiones_del_dia(conn, "2026-11-05") == 0
    assert _concesiones_del_dia(conn, "2026-11-12") == 5

    with capturado() as eventos:
        segunda = correr(Fabrica(fuente, BoeFalso()), ahora=SABADO)

    assert _proyectadas(eventos, "bdns") == []
    fila = _fuente(conn, segunda.corrida_id, "bdns")
    assert fila["proyeccion_terminada"] is True
    assert fila["corte_de_proyeccion"] > _fuente(conn, primera.corrida_id, "bdns")["corte_de_proyeccion"]


def test_un_dia_en_cuarentena_excesiva_pasa_a_la_corrida_siguiente(conn, correr, monkeypatch):
    """R6. Un día cuyos registros acaban todos en cuarentena no se proyecta:
    queda en `sin_proyectar` y es un aviso nuevo. Arreglada la causa, la
    corrida siguiente lo proyecta aunque L0 no se haya movido. El día por
    proyectar es lo único que separa la primera corrida de `al_dia`."""
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-09", "2026-11-09")
    fuente = FuenteFalsa({"2026-11-12": registros(_d("2026-11-12"), 3)})
    boe = _boe_tranquilo("2026-11-10", "2026-11-13")

    primera = correr(Fabrica(fuente, boe))

    fila = _fuente(conn, primera.corrida_id, "bdns")
    assert fila["sin_proyectar"] == ["2026-11-12"]
    assert fila["proyeccion_terminada"] is True
    assert tuberia.Aviso("sin_proyectar:bdns:2026-11-12", nuevo=True) in primera.avisos
    assert primera.resultado == "incompleta"

    monkeypatch.setattr(proyeccion, "UMBRAL_CUARENTENA", 1.0)
    with capturado() as eventos:
        segunda = correr(Fabrica(fuente, boe), ahora=SABADO)

    assert _proyectadas(eventos, "bdns") == ["2026-11-12"]
    assert _fuente(conn, segunda.corrida_id, "bdns")["sin_proyectar"] == []
    assert "sin_proyectar:bdns:2026-11-12" not in _claves(segunda)
    assert segunda.resultado == "al_dia"


def test_un_dia_arrastrado_sobrevive_a_una_corrida_que_salta_la_fuente(conn, correr, monkeypatch):
    """§2.3: una fuente que no proyecta escribe la lista anterior sin tocarla.
    La primera corrida arrastra un día; la segunda del día bloquea BDNS y lo
    sigue arrastrando; la tercera la omite por el bloqueo y escribe la misma
    lista; la del día siguiente, con la causa arreglada, lo proyecta."""
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    fuente = FuenteFalsa({"2026-11-12": registros(_d("2026-11-12"), 3)})

    primera = correr(Fabrica(fuente, BoeFalso()))
    assert _fuente(conn, primera.corrida_id, "bdns")["sin_proyectar"] == ["2026-11-12"]

    fuente.alterar = _bloquear_la_sonda(1)
    segunda = correr(Fabrica(fuente, BoeFalso()))
    assert _fuente(conn, segunda.corrida_id, "bdns")["parada"] == "bloqueo"

    tercera = correr(Fabrica(fuente, BoeFalso()))

    fila = _fuente(conn, tercera.corrida_id, "bdns")
    assert fila["omitida"] == "bloqueo de hoy"
    assert fila["sin_proyectar"] == ["2026-11-12"]
    assert (fila["proyeccion_terminada"], fila["corte_de_proyeccion"]) == (False, None)
    assert "sin_proyectar:bdns:2026-11-12" in _claves(tercera)

    fuente.alterar = None
    monkeypatch.setattr(proyeccion, "UMBRAL_CUARENTENA", 1.0)
    cuarta = correr(Fabrica(fuente, BoeFalso()), ahora=SABADO)

    assert _fuente(conn, cuarta.corrida_id, "bdns")["sin_proyectar"] == []


def test_un_error_de_psycopg_al_proyectar_no_lleva_su_mensaje(conn, correr, monkeypatch, capsys):
    """`CODING_STANDARDS.md`, *Exception text in events and rows*: el día queda
    por proyectar con su clase y su SQLSTATE, y el mensaje no llega a la
    salida, al registro ni a la fila."""
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    fuente = FuenteFalsa({"2026-11-12": _organizaciones("2026-11-12", 0, 5)})
    real = proyeccion.proyectar

    def con_fallo(conn_, desde, hasta, **kwargs):
        if desde == _d("2026-11-12"):
            raise psycopg.errors.CheckViolation("marca-secreta-123")
        return real(conn_, desde, hasta, **kwargs)

    monkeypatch.setattr(proyeccion, "proyectar", con_fallo)

    with capturado() as eventos:
        informe = correr(Fabrica(fuente, BoeFalso()))
    salida = capsys.readouterr()

    assert _fuente(conn, informe.corrida_id, "bdns")["sin_proyectar"] == ["2026-11-12"]
    assert re.search(r"bdns 2026-11-12: CheckViolation( \(sqlstate 23514\))?$", salida.out, re.M)
    fila = json.dumps(_corrida(conn, informe.corrida_id), default=str)
    for texto in (salida.out, salida.err, eventos.texto, fila):
        assert "marca-secreta-123" not in texto


def test_una_parada_dura_al_proyectar_deja_los_dias_que_no_alcanzo(
    conn, correr, monkeypatch, capsys
):
    """Revisión de Task 7, 2: un día arrastrado y uno nuevo; una `ParadaDura`
    en el primero deja los dos por proyectar, con su motivo, y la corrida
    siguiente los proyecta."""
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    fuente = FuenteFalsa({"2026-11-11": registros(_d("2026-11-11"), 3)})
    primera = correr(Fabrica(fuente, BoeFalso()))
    assert _fuente(conn, primera.corrida_id, "bdns")["sin_proyectar"] == ["2026-11-11"]

    fuente.poner(_d("2026-11-13"), _organizaciones("2026-11-13", 0, 5))
    real = proyeccion.proyectar

    def persona(conn_, desde, hasta, **kwargs):
        if desde == _d("2026-11-11"):
            raise PersonaFisicaEnL1("una persona llegó a L1")
        return real(conn_, desde, hasta, **kwargs)

    monkeypatch.setattr(proyeccion, "proyectar", persona)
    capsys.readouterr()
    segunda = correr(Fabrica(fuente, BoeFalso()), ahora=SABADO)

    fila = _fuente(conn, segunda.corrida_id, "bdns")
    assert fila["sin_proyectar"] == ["2026-11-11", "2026-11-13"]
    assert (fila["parada_dura"], fila["proyeccion_terminada"]) == ("PersonaFisicaEnL1", False)
    assert segunda.resultado == "parada_dura"
    salida = capsys.readouterr().out.splitlines()
    assert "sin proyectar: bdns 2026-11-13: no alcanzado: PersonaFisicaEnL1" in salida

    monkeypatch.setattr(proyeccion, "proyectar", real)
    monkeypatch.setattr(proyeccion, "UMBRAL_CUARENTENA", 1.0)
    tercera = correr(Fabrica(fuente, BoeFalso()), ahora=DOMINGO)

    assert _fuente(conn, tercera.corrida_id, "bdns")["sin_proyectar"] == []
    assert _concesiones_del_dia(conn, "2026-11-13") == 5


def test_sin_taxonomia_de_instrumentos_la_proyeccion_es_paso_fallido(conn, correr, monkeypatch):
    """Revisión de Task 7, 2: `TaxonomiaInstrumentosVacia` acaba la proyección
    de BDNS como paso fallido y los días que no alcanzó se quedan."""
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    fuente = FuenteFalsa({
        "2026-11-11": _organizaciones("2026-11-11", 0, 5),
        "2026-11-12": _organizaciones("2026-11-12", 5, 5),
    })

    def sin_taxonomia(conn_, desde, hasta, **kwargs):
        raise TaxonomiaInstrumentosVacia("cero instrumentos")

    monkeypatch.setattr(proyeccion, "proyectar", sin_taxonomia)

    informe = correr(Fabrica(fuente, BoeFalso()))

    assert informe.resultado == "fallida"
    assert "paso_fallido:bdns:proyeccion:TaxonomiaInstrumentosVacia" in _claves(informe)
    fila = _fuente(conn, informe.corrida_id, "bdns")
    assert fila["sin_proyectar"] == ["2026-11-11", "2026-11-12"]
    assert fila["proyeccion_terminada"] is False


def test_un_dia_entero_en_cuarentena_del_boe_cuenta_sus_retirados(conn, correr, monkeypatch):
    """Revisión de Task 7, 2: el día del BOE se confirmó antes de que saltara
    `DiaEnteroEnCuarentena`, así que lo que retiró cuenta para la puerta; el
    día se queda por proyectar."""
    _sembrar_contratos(conn, [{}])
    conn.commit()
    _sembrar_cola(conn, "boe", "2026-11-11", "2026-11-11")

    def entero(conn_, desde, hasta, **kwargs):
        conn_.execute("UPDATE contrato SET valid_to = now() WHERE valid_to IS NULL")
        conn_.commit()
        parada = proyeccion_boe.DiaEnteroEnCuarentena(
            "todo a cuarentena", formalizaciones=1, cuarentenados=1,
            proyectadas=(desde.isoformat(),), sin_intentar=(), con_fallo=(),
        )
        parada.resumen = {"retirados": 1, "ventanas_con_fallo": [], "motivos_de_fallo": {}}
        raise parada

    monkeypatch.setattr(proyeccion_boe, "proyectar", entero)

    informe = correr(Fabrica(FuenteFalsa(), _boe_tranquilo("2026-11-12", "2026-11-12")))

    assert _fuente(conn, informe.corrida_id, "boe")["sin_proyectar"] == ["2026-11-12"]
    assert "sin_proyectar:boe:2026-11-12" in _claves(informe)
    assert "menguada:contratos" not in _claves(informe)
    assert informe.resultado != "fallida"


def test_lo_que_trajo_una_primera_corrida_parada_se_proyecta_en_la_siguiente(
    conn, correr, monkeypatch
):
    """Revisión de Task 7, 3: sin ninguna proyección terminada, la corrida lee
    L0 desde el principio de la primera corrida, no desde el suyo."""
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    filtro = bdns.filtrar_personas_fisicas
    monkeypatch.setattr(bdns, "filtrar_personas_fisicas", lambda registros_: (registros_, 0))
    con_persona = registros(_d("2026-11-11"), 4)
    con_persona[2] = {**con_persona[2], "beneficiario": "****1234* NOMBRE INVENTADO"}
    fuente = FuenteFalsa({
        "2026-11-10": _organizaciones("2026-11-10", 0, 5),
        "2026-11-11": con_persona,
    })

    primera = correr(Fabrica(fuente, BoeFalso()))
    assert primera.resultado == "parada_dura"
    assert _concesiones_del_dia(conn, "2026-11-10") == 0

    monkeypatch.setattr(bdns, "filtrar_personas_fisicas", filtro)
    fuente.poner(_d("2026-11-11"), [])
    segunda = correr(Fabrica(fuente, BoeFalso()), ahora=SABADO)

    assert _fuente(conn, segunda.corrida_id, "bdns")["proyeccion_terminada"] is True
    assert _concesiones_del_dia(conn, "2026-11-10") == 5


# --- Los recomputos --------------------------------------------------------


def test_un_organo_incoherente_sigue_sin_ser_nuevo_si_no_se_recomputa(conn, correr, monkeypatch):
    """Revisión de Task 7, 4: una corrida cuyo recomputo de órganos no corrió
    repite el incoherente de la anterior, y no como nuevo."""
    _sembrar_cola(conn, "boe", "2026-11-09", "2026-11-09")
    real = db_organos.proyectar_organos

    def con_incoherente(conn_):
        return real(conn_)._replace(incoherentes=(("S2800001A", ("E00001", "L00002")),))

    monkeypatch.setattr(db_organos, "proyectar_organos", con_incoherente)
    primera = correr(Fabrica(FuenteFalsa(), _boe_tranquilo("2026-11-10", "2026-11-12")))
    clave = "organo_incoherente:S2800001A"
    assert tuberia.Aviso(clave, nuevo=True) in primera.avisos

    def roto(conn_):
        raise RuntimeError("el recomputo no corrió")

    monkeypatch.setattr(db_organos, "proyectar_organos", roto)
    segunda = correr(Fabrica(FuenteFalsa(), _boe_tranquilo("2026-11-10", "2026-11-13")),
                     ahora=SABADO)

    assert "paso_fallido:boe:organos:RuntimeError" in _claves(segunda)
    assert tuberia.Aviso(clave, nuevo=False) in segunda.avisos


def test_una_parada_dura_al_recomputar_es_parada_dura_y_no_sigue(conn, correr, monkeypatch):
    """DT2-10. Los recomputos corren aunque la proyección no escribiera nada.
    Una `ParadaDura` en el primero de BDNS para los que le siguen; el BOE
    recomputa igual."""
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-09", "2026-11-09")

    def menguada(conn_):
        raise db_entidades.DimensionMenguada("la dimensión menguó")

    convocantes: list[int] = []
    organos: list[int] = []
    organos_de_verdad = db_organos.proyectar_organos

    def contar_organos(conn_):
        organos.append(1)
        return organos_de_verdad(conn_)

    monkeypatch.setattr(db_entidades, "proyectar_entidades", menguada)
    monkeypatch.setattr(db_convocantes, "proyectar_convocantes", lambda conn_: convocantes.append(1))
    monkeypatch.setattr(db_organos, "proyectar_organos", contar_organos)

    informe = correr(Fabrica(FuenteFalsa(), _boe_tranquilo("2026-11-10", "2026-11-12")))

    assert (informe.resultado, informe.salida) == ("parada_dura", 1)
    assert "parada_dura:bdns:DimensionMenguada" in _claves(informe)
    assert _fuente(conn, informe.corrida_id, "bdns")["parada_dura"] == "DimensionMenguada"
    assert convocantes == []
    assert organos == [1]


# --- La puerta -------------------------------------------------------------


def test_menos_vigentes_que_lapidas_falla_la_puerta(conn, correr, monkeypatch):
    """F6. Una concesión vigente se cierra durante la proyección sin que su
    resumen la cuente como lápida: hay menos vigentes que antes menos las
    lápidas, y la corrida no puede publicar."""
    sembradas = _concesiones(F_UTE)[:3]
    _sembrar(conn, sembradas)
    conn.commit()
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    # El día se proyecta sin escribir ninguna concesión: todo a cuarentena,
    # con el umbral abierto para que no sea `CuarentenaExcesiva`.
    monkeypatch.setattr(proyeccion, "UMBRAL_CUARENTENA", 1.0)
    fuente = FuenteFalsa({"2026-11-12": registros(_d("2026-11-12"), 3)})
    real = proyeccion.proyectar

    def y_cierra_una(conn_, desde, hasta, **kwargs):
        resumen = real(conn_, desde, hasta, **kwargs)
        conn_.execute(
            "UPDATE concesion SET valid_to = now() WHERE id = %s AND valid_to IS NULL",
            (sembradas[0].id,),
        )
        conn_.commit()
        return resumen

    monkeypatch.setattr(proyeccion, "proyectar", y_cierra_una)

    informe = correr(Fabrica(fuente, BoeFalso()))

    assert informe.resultado == "fallida"
    assert "menguada:concesiones" in _claves(informe)
    assert "menguada:contratos" not in _claves(informe)


# --- Los avisos ------------------------------------------------------------


def test_un_q_de_la_lista_de_fuera_no_es_aviso_y_otro_si_una_vez(conn, correr):
    """R3. Dos organismos `Q` sin tipo por encima del listón: el que está en
    `tipo_entidad_fuera.csv` no es aviso; el otro sí, nuevo la primera vez."""
    apartado = sorted(organismos_fuera())[0]
    base = _concesiones(F_UTE)[0]

    def q(i: int, nif: str):
        return _fila(
            base, i, nif_beneficiario=nif,
            beneficiario_raw=f"{nif} ORGANISMO DE PRUEBA (SINTETICO)",
            id_persona=base.id_persona + i * 1_000_000,
            importe=Decimal("2000000.00"), ayuda_equivalente=Decimal("2000000.00"),
            ayuda_supera_importe=False,
        )

    _sembrar(conn, [q(301, apartado), q(302, "Q2826004J")])
    db_entidades.proyectar_entidades(conn)
    conn.commit()

    primera = correr(Fabrica(FuenteFalsa(), BoeFalso()))
    segunda = correr(Fabrica(FuenteFalsa(), BoeFalso()), ahora=SABADO)

    def de_q(informe):
        return {a for a in informe.avisos if a.clave.startswith("q_sin_clasificar:")}

    assert de_q(primera) == {tuberia.Aviso("q_sin_clasificar:Q2826004J", nuevo=True)}
    assert de_q(segunda) == {tuberia.Aviso("q_sin_clasificar:Q2826004J", nuevo=False)}


def test_dos_dias_que_fallan_igual_son_fallos_en_serie(conn, correr):
    """`pendientes.md`: dos días de una pasada que fallan con la misma clase
    son un aviso, no dos líneas sueltas."""
    _sembrar_cola(conn, "bdns", "2026-11-11", "2026-11-11")

    def cortar(peticion, cuerpo):
        raise httpx.ConnectError("")

    informe = correr(Fabrica(FuenteFalsa(alterar=cortar), BoeFalso()))

    cola_bdns = _cola(conn, "bdns")
    assert [cola_bdns[v]["estado"] for v in ("2026-11-11", "2026-11-12")] == ["fallido"] * 2
    assert "fallos_en_serie:bdns:ConnectError" in _claves(informe)


def test_el_mismo_dia_parado_tres_corridas_es_parada_repetida(conn, correr):
    """Departure 13: esta corrida y las dos anteriores pararon BDNS en el mismo
    día."""
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")

    def bloquear_el_diez(peticion, cuerpo):
        if peticion.page_size == 1 and peticion.ventana == "2026-11-10":
            return httpx.Response(200, content=b"<html>Rechazada</html>")
        return cuerpo

    fuente = FuenteFalsa(alterar=bloquear_el_diez)

    informes = [correr(Fabrica(fuente, BoeFalso()), ahora=ahora)
                for ahora in (VIERNES, SABADO, DOMINGO)]

    for informe in informes:
        assert _fuente(conn, informe.corrida_id, "bdns")["dia_parado"] == "2026-11-10"
    clave = "parada_repetida:bdns:2026-11-10"
    assert clave not in _claves(informes[1])
    assert tuberia.Aviso(clave, nuevo=True) in informes[2].avisos


# --- aviso.txt -------------------------------------------------------------


def test_una_corrida_al_dia_deja_el_aviso_vacio_y_sale_0(conn, correr, tmp_path):
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-01", "2026-11-09")
    aviso = tmp_path / tuberia.FICHERO_AVISO
    aviso.write_text("el aviso de ayer", encoding="utf-8")

    informe = correr(Fabrica(FuenteFalsa(), _boe_tranquilo("2026-11-10", "2026-11-12")))

    assert (informe.resultado, informe.salida) == ("al_dia", 0)
    assert aviso.read_text(encoding="utf-8") == ""


def test_una_corrida_incompleta_escribe_el_aviso(conn, correr, tmp_path):
    _sembrar_cola(conn, "bdns", "2026-11-01", "2026-11-09")
    _sembrar_cola(conn, "boe", "2026-11-01", "2026-11-09")
    fuente = FuenteFalsa(alterar=_bloquear_la_sonda(2))

    informe = correr(Fabrica(fuente, _boe_tranquilo("2026-11-10", "2026-11-12")))

    texto = (tmp_path / tuberia.FICHERO_AVISO).read_text(encoding="utf-8")
    assert (informe.resultado, informe.salida) == ("incompleta", 1)
    assert texto.startswith(f"boe-agent: corrida {informe.corrida_id} incompleta")
    assert len(texto) <= 400


def test_el_informe_acaba_con_los_avisos_y_los_dias_sin_proyectar(conn, correr, capsys):
    _sembrar_cola(conn, "bdns", "2026-11-09", "2026-11-09")
    fuente = FuenteFalsa({"2026-11-12": registros(_d("2026-11-12"), 3)})

    informe = correr(Fabrica(fuente, BoeFalso()))

    lineas = capsys.readouterr().out.splitlines()
    nuevos = sum(1 for a in informe.avisos if a.nuevo)
    cabecera = lineas.index(f"avisos ({len(informe.avisos)}, {nuevos} nuevos):")
    assert "  * nuevo: sin_proyectar:bdns:2026-11-12" in lineas[cabecera + 1:]
    assert lineas[-1] == "sin proyectar: bdns 2026-11-12: CuarentenaExcesiva"


# --- El punto de entrada ---------------------------------------------------


@pytest.mark.parametrize(
    "falta", ["BOE_AGENT_DSN", tuberia.VARIABLE_IMAGEN, tuberia.VARIABLE_DATOS]
)
def test_main_sin_variables_sale_con_2_sin_conectar(falta, monkeypatch, tmp_path, capsys):
    """Departure 4: cualquiera de las tres que falte es la negativa de salida
    2, antes de conectar."""
    monkeypatch.setenv("BOE_AGENT_DSN", "postgresql://nadie@127.0.0.1:1/nada")
    monkeypatch.setenv(tuberia.VARIABLE_IMAGEN, "abc1234")
    monkeypatch.setenv(tuberia.VARIABLE_DATOS, str(tmp_path))
    monkeypatch.delenv(falta)
    monkeypatch.setattr(tuberia, "conectar", no_abre("no debía conectar"))
    monkeypatch.setattr(sys, "argv", ["tuberia"])

    with pytest.raises(SystemExit) as salida:
        tuberia._main()

    assert salida.value.code == 2
    assert falta in capsys.readouterr().err


def test_main_con_el_cerrojo_tomado_sale_con_3(conexion_bd, dsn_contenedor, monkeypatch, tmp_path):
    """Otra sesión tiene el cerrojo de corrida: `CorridaEnCurso` llega a
    `registro.correr`, que sale con 3 sin que la corrida toque la base."""
    cerrojo.tomar(conexion_bd)
    monkeypatch.setenv("BOE_AGENT_DSN", dsn_de_la_base(dsn_contenedor, conexion_bd.info.dbname))
    monkeypatch.setenv(tuberia.VARIABLE_IMAGEN, "abc1234")
    monkeypatch.setenv(tuberia.VARIABLE_DATOS, str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["tuberia"])
    monkeypatch.setattr(registro.signal, "signal", lambda *a: None)
    monkeypatch.setattr(tuberia, "correr", lambda *a, **k: pytest.fail("corrió sin cerrojo"))

    # `correr` configura el registro hacia stderr: aquí vale el de `capturado`.
    with capturado() as eventos, monkeypatch.context() as parche:
        parche.setattr(registro, "configurar", lambda componente: "prueba")
        with pytest.raises(SystemExit) as salida:
            registro.correr("tuberia", tuberia._main, argumentos=[])

    assert salida.value.code == registro.SALIDA_CORRIDA_EN_CURSO
    assert eventos.de("comando.fin")[0]["salida"] == registro.SALIDA_CORRIDA_EN_CURSO


def test_main_cuando_la_corrida_revienta_deja_el_aviso_con_la_clase(
    conexion_bd, dsn_contenedor, monkeypatch, tmp_path
):
    """Lo que no es un paso (un lector entre pasos, `registrar`) acaba la
    corrida. `aviso.txt` lo dice igual, con la clase y sin el mensaje, para
    que el envoltorio no publique el aviso de ayer."""
    monkeypatch.setenv("BOE_AGENT_DSN", dsn_de_la_base(dsn_contenedor, conexion_bd.info.dbname))
    monkeypatch.setenv(tuberia.VARIABLE_IMAGEN, "abc1234")
    monkeypatch.setenv(tuberia.VARIABLE_DATOS, str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["tuberia"])
    (tmp_path / tuberia.FICHERO_AVISO).write_text("", encoding="utf-8")

    def revienta(*args, **kwargs):
        raise psycopg.errors.CheckViolation("marca-secreta-456")

    monkeypatch.setattr(tuberia, "correr", revienta)

    with pytest.raises(psycopg.errors.CheckViolation):
        tuberia._main()

    texto = (tmp_path / tuberia.FICHERO_AVISO).read_text(encoding="utf-8")
    assert texto.startswith("boe-agent: una corrida no terminó")
    assert "CheckViolation" in texto
    assert "marca-secreta-456" not in texto


def test_main_con_un_argumento_ensena_el_uso_y_sale_con_2(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["tuberia", "2026-11-01"])
    monkeypatch.setattr(tuberia, "conectar", no_abre("no debía conectar"))

    with pytest.raises(SystemExit) as salida:
        tuberia._main()

    assert salida.value.code == 2
    assert "uso:" in capsys.readouterr().err


def test_domingo_de():
    assert tuberia.domingo_de(_d("2026-11-15")) == _d("2026-11-15")
    assert tuberia.domingo_de(_d("2026-11-16")) == _d("2026-11-15")
    assert tuberia.domingo_de(_d("2026-11-14")) == _d("2026-11-08")


def test_configuracion_rechaza_un_directorio_de_datos_que_no_existe(tmp_path):
    entorno = {
        "BOE_AGENT_DSN": "postgresql://x@127.0.0.1:1/x",
        tuberia.VARIABLE_IMAGEN: "abc1234",
        tuberia.VARIABLE_DATOS: str(tmp_path / "no_existe"),
    }
    with pytest.raises(tuberia.ConfiguracionIncompleta, match=tuberia.VARIABLE_DATOS):
        tuberia.configuracion(entorno)
    entorno[tuberia.VARIABLE_DATOS] = str(tmp_path)
    assert tuberia.configuracion(entorno) == tuberia.Configuracion(
        imagen="abc1234", datos=tmp_path, maquina=corridas.MAQUINA_MAC
    )
    with pytest.raises(tuberia.ConfiguracionIncompleta, match="BOE_AGENT_DSN"):
        tuberia.configuracion({**entorno, "BOE_AGENT_DSN": "  "})


def test_informe_salida():
    assert tuberia.Informe(1, "al_dia", ()).salida == 0
    assert tuberia.Informe(None, "rechazada", ()).salida == 2
    for resultado in ("incompleta", "fallida", "parada_dura"):
        assert tuberia.Informe(1, resultado, ()).salida == 1
