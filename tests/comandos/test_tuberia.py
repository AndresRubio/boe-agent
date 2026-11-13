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
import shutil
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from tests.apoyo.conexiones import dsn_de_la_base, no_abre
from tests.apoyo.registro import capturado
from tests.comandos.test_barrido import FuenteFalsa, registros
from tests.comandos.test_barrido_boe import BoeFalso

from boe_agent.comandos import registro, tuberia
from boe_agent.db import cerrojo, corridas
from boe_agent.db import cola as db_cola
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, EstadoDelEsquema, aplicar
from boe_agent.db.taxonomias import cargar
from boe_agent.dominio.calendario import dias_del_rango
from boe_agent.fuentes import bdns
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
    # Task 6 no proyecta todavía: cada fuente lleva su lista sin tocar.
    assert bdns_fila["proyeccion_terminada"] is False
    assert bdns_fila["corte_de_proyeccion"] is None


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
