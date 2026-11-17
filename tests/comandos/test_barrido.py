"""Tests del barrido de días (unidad 3, tarea 2): una sonda barata por día,
la comparación contra lo que L0 sostiene de verdad, y el re-paginado de
solo lo que cambió.

Los criterios 1, 2 y 3 de la unidad 3 viven aquí. Los tres se comprueban
contra **efectos observables** -- filas de `l0_paginas` contadas antes y
después, peticiones HTTP contadas una a una, filas del libro de conteos --
y nunca contra el resumen que devuelve la propia función bajo prueba: un
criterio que lee el valor que está comprobando es el defecto de este
proyecto en forma de criterio, y los criterios originales de la unidad 2
hubo que tirarlos justo por eso.

Ver `.superpowers/sdd/unidad-3-conteos/PLAN.md`.
"""

import json
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import httpx
import psycopg
import pytest

from tests.apoyo import servidor_concesiones
from tests.apoyo.conexiones import ConexionQueNoSeCierra, abrir_sin_cerrojo, no_abre
from tests.apoyo.registro import capturado
# `cliente_con` vive en test_bdns.py y `EspiaSQL` en test_l0.py; se
# importan en vez de copiarse por el mismo motivo que test_l0 importa el
# primero: dos copias del mismo protocolo de prueba pueden divergir sin
# que nada lo note.
from tests.fuentes.test_bdns import cliente_con
from tests.db.test_paginas_redactadas import EspiaSQL

from boe_agent.comandos import barrido, ingesta_de_un_dia
from boe_agent.comandos.barrido import barrer, dias_del_rango
from boe_agent.db import conteos, mermas, paginas_redactadas
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes import bdns
from boe_agent.red.cliente import PARADA_POR_BLOQUEO

# El rango de trabajo cruza un fin de mes de 31 días: es el sitio donde una
# aritmética de fechas hecha a mano se rompe, y donde BDNS no avisa de que
# se ha roto (ver `FuenteFalsa`).
ENERO_30 = date(2026, 1, 30)
ENERO_31 = date(2026, 1, 31)
FEBRERO_1 = date(2026, 2, 1)
FEBRERO_2 = date(2026, 2, 2)
CUATRO_DIAS = (ENERO_30, ENERO_31, FEBRERO_1, FEBRERO_2)


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0006)."""
    return conexion_migrada


def registros(dia: date, cuantos: int, *, version: int = 0) -> list[dict]:
    """`cuantos` concesiones de organizaciones fechadas en `dia`.

    Todas son organizaciones a propósito: el filtro de personas físicas es
    de la unidad 2 y tiene sus propios tests sobre la fixture real;
    mezclarlo aquí solo haría ilegibles los números de este fichero.

    `version` cambia el `importe` sin cambiar el número de registros, para
    poder distinguir "la fuente corrigió un dato" de "la fuente tiene otro
    número de registros"."""
    base = dia.toordinal() * 1000
    return [
        {
            "id": base + i,
            "beneficiario": f"A{base + i:08d} ORG {i}",
            "fechaConcesion": dia.isoformat(),
            "importe": 100.0 + i + version,
        }
        for i in range(cuantos)
    ]


def _como_lo_entiende_bdns(fecha: str) -> str:
    """El día (ISO) que BDNS entiende cuando se le manda `fecha` en
    dd/mm/aaaa, **con el desbordamiento incluido**.

    Medido en vivo el 2026-09-12: `fechaDesde=fechaHasta=32/13/2025` no da
    error -- devuelve status 200 con 7 registros del **2026-02-01**, mes 13
    y día 32 rodados hacia adelante. La fuente falsa lo reproduce porque es
    la única manera de que un test pueda distinguir "se pidió el día que se
    creía" de "se pidió otro día y la respuesta pareció normal": si el
    servidor de pruebas rechazara la fecha imposible, la guarda que impide
    generarla quedaría sin poder fallar."""
    partes = fecha.split("/")
    dia, mes, anio = (int(p) for p in partes)
    anio += (mes - 1) // 12
    mes = (mes - 1) % 12 + 1
    return (date(anio, mes, 1) + timedelta(days=dia - 1)).isoformat()


class Peticion(NamedTuple):
    """Una petición que llegó a la fuente falsa.

    `fecha` es lo que viajó tal cual en `fechaDesde`/`fechaHasta`, y
    `ventana` el día que la fuente entendió: los dos hacen falta, porque el
    fallo que importa es justamente que se separen."""

    fecha: str
    ventana: str
    page: int
    page_size: int


class FuenteFalsa:
    """El BDNS de mentira que ve el barrido: varios días a la vez.

    `servidor_concesiones.servidor` sirve un único día y devuelve la misma
    fixture sea cual sea la fecha pedida, así que no sirve para un barrido:
    no podría distinguir un día de otro ni delatar que se pidió el
    equivocado. Este servidor elige los registros según la fecha que
    realmente viajó en la petición, reproduce el desbordamiento de fechas
    imposibles de BDNS (ver `_como_lo_entiende_bdns`) y guarda cada
    petición, que es como se cuentan las peticiones HTTP salientes sin
    preguntarle al código bajo prueba cuántas cree que hizo.

    El sobre paginado lo monta `servidor_concesiones.sobre`, no una copia
    local: el contrato del sobre es el mismo y dos versiones podrían
    divergir."""

    def __init__(self, dias: dict[str, list[dict]] | None = None, *, alterar=None):
        self.dias = dict(dias or {})
        self.alterar = alterar
        self.peticiones: list[Peticion] = []

    def poner(self, dia: date, registros_del_dia: list[dict]) -> None:
        self.dias[dia.isoformat()] = registros_del_dia

    @property
    def sondas(self) -> list[str]:
        """Las ventanas sondeadas, en orden. La sonda se reconoce por
        `pageSize=1`, que es lo que pide `bdns.contar_dia`."""
        return [p.ventana for p in self.peticiones if p.page_size == 1]

    @property
    def recorridos(self) -> list[str]:
        """Las ventanas de las que se pidió alguna página de datos. Es la
        cifra con la que se comprueba "este día no se re-paginó": cero
        peticiones de recorrido, no un contador del resumen."""
        return [p.ventana for p in self.peticiones if p.page_size != 1]

    @property
    def fechas_pedidas(self) -> list[str]:
        return [p.fecha for p in self.peticiones]

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        desde, hasta = params.get("fechaDesde"), params.get("fechaHasta")
        assert desde == hasta, (
            f"el barrido pide ventanas de un día: fechaDesde={desde!r} "
            f"fechaHasta={hasta!r}"
        )
        try:
            ventana = _como_lo_entiende_bdns(desde)
        except (ValueError, TypeError):
            # Medido: el formato ISO (`2026-09-03`) devuelve HTTP 400. El
            # que no falla es el del día y el mes intercambiados, y ese sí
            # se sirve como cualquier otro.
            return httpx.Response(400, content=b'{"error":"fecha invalida"}')

        peticion = Peticion(
            fecha=desde,
            ventana=ventana,
            page=int(params.get("page", 0)),
            page_size=int(params.get("pageSize", 20)),
        )
        self.peticiones.append(peticion)

        cuerpo = servidor_concesiones.sobre(
            self.dias.get(ventana, []),
            pagina=peticion.page,
            page_size=peticion.page_size,
        )
        if self.alterar is not None:
            cuerpo = self.alterar(peticion, cuerpo)
            if isinstance(cuerpo, httpx.Response):
                return cuerpo
        return httpx.Response(
            200,
            content=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )


def fuente_con(dias, cuantos=5) -> FuenteFalsa:
    """Fuente falsa con `cuantos` registros en cada uno de `dias`."""
    return FuenteFalsa({d.isoformat(): registros(d, cuantos) for d in dias})


_COLUMNAS_L0 = (
    "id",
    "ventana",
    "page_size",
    "pagina",
    "total_elements",
    "fetched_at",
    "content_hash",
    "registros",
    "registros_descartados",
)


def filas_l0(conn) -> list[dict]:
    """Las filas de L0, y **cierra la transacción de solo lectura que abre**.

    Sin el rollback, un test que lee antes de barrer le pasaría a `barrer`
    una conexión con una transacción en curso, y `barrer` exige que no la
    haya: confirma una vez por día, así que arrastraría lo que hubiera
    pendiente. Es la misma disciplina que `migraciones.aplicar` y el
    camino "sin cambios" de `paginas_redactadas.guardar_pagina`."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {', '.join(_COLUMNAS_L0)} FROM l0_paginas "
            f"ORDER BY ventana, pagina, fetched_at, id"
        )
        columnas = [d.name for d in cur.description]
        filas = [dict(zip(columnas, fila, strict=True)) for fila in cur.fetchall()]
    conn.rollback()
    return filas


def observaciones(conn) -> list[dict]:
    """Las filas del libro. Cierra su transacción por el mismo motivo que
    `filas_l0`."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ventana, total_elements, error, error_accion, accion "
            "FROM conteos_dia ORDER BY id"
        )
        columnas = [d.name for d in cur.description]
        filas = [dict(zip(columnas, fila, strict=True)) for fila in cur.fetchall()]
    conn.rollback()
    return filas


def ingerir(conn, fuente: FuenteFalsa, dias, *, page_size=2) -> None:
    """Deja `dias` en L0 tal y como los habría dejado la unidad 2, sin
    pasar por el barrido: es la línea de partida de los tests que
    comprueban qué hace el barrido sobre lo ya ingerido."""
    with cliente_con(fuente.handler) as cliente:
        for dia in dias:
            ingesta_de_un_dia.ingerir_dia(conn, cliente, dia, page_size=page_size)


class ConexionFalsa:
    """Lo único que `barrer` mira antes de tocar nada: si la conexión está
    en autocommit y si trae una transacción en curso."""

    def __init__(self, *, autocommit=False, estado=psycopg.pq.TransactionStatus.IDLE):
        self.autocommit = autocommit
        self.info = SimpleNamespace(transaction_status=estado)


class TestPrecondiciones:
    def test_una_conexion_en_autocommit_se_rechaza(self):
        """Igual que `paginas_redactadas.guardar_pagina` y `conteos.registrar_observacion`:
        el barrido confirma una vez por día, y con autocommit no hay
        transacción que controlar."""
        with pytest.raises(ValueError, match="autocommit"):
            barrer(ConexionFalsa(autocommit=True), None, desde=ENERO_30,
                   hasta=FEBRERO_2)

    def test_un_rango_invertido_se_rechaza_antes_de_tocar_nada(self):
        with pytest.raises(ValueError):
            barrer(ConexionFalsa(), None, desde=FEBRERO_2, hasta=ENERO_30)

    def test_una_transaccion_en_curso_se_rechaza(self):
        """El barrido es dueño de la transacción: confirma una vez por día
        y la deshace cuando un día falla. Recibir una con trabajo dentro
        significa confirmar o descartar lo que otro dejó a medias, y eso
        no se puede hacer en silencio -- es el defecto por el que
        `paginas_redactadas.cobertura` tuvo que quitar su `rollback`, un piso más arriba.
        Se rechaza en la puerta en vez de documentarlo y confiar."""
        with pytest.raises(ValueError, match="transacción"):
            barrer(
                ConexionFalsa(estado=psycopg.pq.TransactionStatus.INTRANS),
                None,
                desde=ENERO_30,
                hasta=FEBRERO_2,
            )


@pytest.mark.db
class TestVentanaSinCambios:
    """Criterio 1: un barrido sobre una ventana ya ingerida no hace ningún
    INSERT en `l0_paginas` y da todos los días por sin cambios."""

    def test_no_escribe_en_l0_ni_pide_ninguna_pagina(self, conn, monkeypatch):
        fuente = fuente_con(CUATRO_DIAS)
        ingerir(conn, fuente, CUATRO_DIAS)
        antes = filas_l0(conn)
        assert antes, "la línea de partida tiene que tener filas que no cambiar"

        # Fuente nueva: así las peticiones contadas son solo las del
        # barrido, no las de la ingesta de partida.
        del_barrido = fuente_con(CUATRO_DIAS)
        espia = EspiaSQL(monkeypatch)
        with cliente_con(del_barrido.handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=2)

        # 1. Ninguna escritura en L0: ni el INSERT emitido...
        assert [s for s in espia.de_tipo("INSERT") if paginas_redactadas.TABLA in s] == []
        # ...ni las filas resultantes, `fetched_at` incluido.
        assert filas_l0(conn) == antes
        # 2. Una sonda por día y ni una sola página de datos.
        assert del_barrido.sondas == [d.isoformat() for d in CUATRO_DIAS]
        assert del_barrido.recorridos == []

    def test_deja_constancia_de_que_cada_dia_se_comprobo(self, conn):
        """Criterio 5, que es la razón de ser del libro: un día
        comprobado y sin cambios no escribe nada en L0, así que sin esta
        fila no habría manera de distinguir "verificado hoy" de "nunca
        mirado"."""
        fuente = fuente_con(CUATRO_DIAS)
        ingerir(conn, fuente, CUATRO_DIAS)

        with cliente_con(fuente_con(CUATRO_DIAS).handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=2)

        assert observaciones(conn) == [
            {
                "ventana": dia.isoformat(),
                "total_elements": 5,
                "error": None,
                "error_accion": None,
                "accion": conteos.ACCION_SIN_CAMBIOS,
            }
            for dia in CUATRO_DIAS
        ]

    def test_las_fechas_que_salen_son_las_del_rango_y_no_otras(self, conn):
        """La guarda del quinto modo de fallo: los días se generan con
        `date`/`timedelta` y se formatean en el único sitio guardado
        (`bdns._fecha_bdns`). Se comprueba lo que viajó en la petición y
        lo que la fuente entendió, porque ahí es donde se separarían."""
        del_barrido = fuente_con(CUATRO_DIAS)
        with cliente_con(del_barrido.handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=2)

        assert del_barrido.sondas == [
            "2026-01-30",
            "2026-01-31",
            "2026-02-01",
            "2026-02-02",
        ]
        assert [p.fecha for p in del_barrido.peticiones if p.page_size == 1] == [
            "30/01/2026",
            "31/01/2026",
            "01/02/2026",
            "02/02/2026",
        ]


@pytest.mark.db
class TestDiaNuevo:
    """Criterio 6: un día que no se ha visto nunca se ingiere, y se
    distingue en el libro de un día visto y sin cambios."""

    def test_un_dia_nunca_visto_se_ingiere_entero(self, conn):
        fuente = fuente_con([ENERO_30], cuantos=5)
        assert filas_l0(conn) == []

        with cliente_con(fuente.handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30, page_size=2)

        filas = filas_l0(conn)
        assert [f["ventana"] for f in filas] == ["2026-01-30"] * 3
        assert sum(f["registros"] for f in filas) == 5
        assert paginas_redactadas.cobertura(conn, ventana="2026-01-30")["total_elements"] == 5

    def test_el_libro_distingue_ingerida_de_sin_cambios(self, conn):
        with cliente_con(fuente_con([ENERO_30]).handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30, page_size=2)
        with cliente_con(fuente_con([ENERO_30]).handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30, page_size=2)

        assert [o["accion"] for o in observaciones(conn)] == [
            conteos.ACCION_INGERIDA,
            conteos.ACCION_SIN_CAMBIOS,
        ]


@pytest.mark.db
class TestCambioDetectado:
    """Criterio 2: que un solo día deje de cuadrar dispara exactamente un
    re-paginado, el de ese día."""

    def test_solo_el_dia_que_cambio_se_repagina(self, conn):
        """El caso medido: un día gana registros después de ingerido
        (+13,9% en 24 horas para el 2026-09-03, y un día de hace catorce
        meses ganando uno).

        Con días de una sola página, que es lo que produce el
        `pageSize=10.000` de producción para un día normal. El caso
        multipágina tiene su propio test -- es donde vivía el defecto que
        esta unidad encontró --: ver
        `test_un_dia_multipagina_que_crece_vuelve_a_cuadrar`."""
        ingerir(conn, fuente_con(CUATRO_DIAS), CUATRO_DIAS, page_size=10)
        antes = {f["id"]: f for f in filas_l0(conn)}

        del_barrido = fuente_con(CUATRO_DIAS)
        del_barrido.poner(FEBRERO_1, registros(FEBRERO_1, 7))
        with cliente_con(del_barrido.handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10)

        # Se pidieron páginas de un único día, y es el que cambió: las
        # peticiones salientes contadas una a una, no un contador del
        # resumen.
        assert set(del_barrido.recorridos) == {"2026-02-01"}
        assert del_barrido.sondas == [d.isoformat() for d in CUATRO_DIAS]
        # Las filas de los demás días siguen exactamente como estaban, y
        # las nuevas son todas del día que cambió.
        despues = filas_l0(conn)
        nuevas = [f for f in despues if f["id"] not in antes]
        assert {f["ventana"] for f in nuevas} == {"2026-02-01"}
        assert [f for f in despues if f["id"] in antes] == list(antes.values())
        # El día vuelve a cuadrar: el re-paginado no es un apunte en el
        # libro, es una curación comprobable contra L0.
        assert paginas_redactadas.cobertura(conn, ventana="2026-02-01")["total_elements"] == 7

        libro = {o["ventana"]: o for o in observaciones(conn)}
        assert libro["2026-02-01"]["accion"] == conteos.ACCION_REPAGINADA
        # El conteo anotado es el del recorrido, lo que de verdad se trajo.
        assert libro["2026-02-01"]["total_elements"] == 7
        assert [
            libro[d.isoformat()]["accion"] for d in CUATRO_DIAS if d != FEBRERO_1
        ] == [conteos.ACCION_SIN_CAMBIOS] * 3

    def test_un_total_corrompido_en_l0_dispara_un_unico_repaginado(self, conn):
        """La versión literal del criterio 2: se corrompe **lo
        almacenado** -- no lo que dice la fuente -- y el barrido tiene que
        notarlo y no dar el día por bueno.

        Es lo que hace falsificable que la línea base sea `paginas_redactadas.cobertura()`
        y no un conteo copiado en el libro: contra un conteo copiado, este
        día coincidiría consigo mismo y quedaría "sin cambios" para
        siempre sobre una fila corrupta.

        Y es el test de que el día **se cura**: el re-paginado trae una
        observación nueva con el total que la fuente declara de verdad, y
        el 6 corrupto deja de ser la última observación de esa página. Una
        pasada basta.

        Hasta la corrección de `paginas_redactadas.guardar_pagina` (unidad 3) no era así:
        la comparación miraba el contenido y los descartes, ninguno de los
        dos se había movido, y el total corrupto se quedaba donde estaba,
        de modo que el día se anotaba como fallo pasada tras pasada. La
        curación es lo que se esperaba de este camino desde el principio
        -- ver `barrido._resolver_dia` --, y ahora ocurre.

        **El primer barrido es parte del test, no atrezo.** Deja en el
        libro un conteo bueno de cada día, que es lo que hace falta para
        que el atajo prohibido pueda fallar: un barrido que comparase
        contra el último conteo del libro vería 5 == 5, daría el día por
        sin cambios y no pediría ni una página. La corrupción solo la ve
        quien le pregunta a L0."""
        ingerir(conn, fuente_con(CUATRO_DIAS), CUATRO_DIAS, page_size=10)
        with cliente_con(fuente_con(CUATRO_DIAS).handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10)

        with conn.cursor() as cur:
            cur.execute(
                "UPDATE l0_paginas SET total_elements = total_elements + 1 "
                "WHERE ventana = %s",
                ("2026-01-31",),
            )
        conn.commit()

        del_barrido = fuente_con(CUATRO_DIAS)
        with cliente_con(del_barrido.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10
            )

        # Exactamente un día re-paginado, y exactamente una vez: una sola
        # petición de página en todo el barrido.
        assert del_barrido.recorridos == ["2026-01-31"]
        libro = {o["ventana"]: o for o in observaciones(conn)}
        assert libro["2026-01-31"]["accion"] == conteos.ACCION_REPAGINADA
        # La sonda dio número y el recorrido lo confirmó: nada que anotar
        # en ninguna de las dos columnas de error.
        assert libro["2026-01-31"]["total_elements"] == 5
        assert libro["2026-01-31"]["error"] is None
        assert libro["2026-01-31"]["error_accion"] is None
        assert [
            libro[d.isoformat()]["accion"] for d in CUATRO_DIAS if d != ENERO_31
        ] == [conteos.ACCION_SIN_CAMBIOS] * 3
        assert resumen["fallos"] == 0
        assert resumen["repaginadas"] == 1
        # La curación se comprueba contra L0, no contra el apunte del
        # libro: el día vuelve a poder declarar su cobertura, con el total
        # que declara la fuente y no con el corrupto.
        assert paginas_redactadas.cobertura(conn, ventana="2026-01-31")["total_elements"] == 5

    def test_un_dia_multipagina_que_crece_vuelve_a_cuadrar(self, conn):
        """**El defecto que esta tarea encontró, ya cerrado.** Un día que
        crece y ocupa más de una página se cura con un solo re-paginado.

        Antes no: `paginas_redactadas.guardar_pagina` decidía si escribir comparando
        contenido y descartes, no el `total_elements` declarado, así que
        las páginas cuyo contenido no cambiaba conservaban el total viejo,
        `cobertura` veía dos totales conviviendo y el día no cuadraba por
        muchas veces que se re-paginase (medido aquí en su día: tres
        pasadas sin mover nada). Se arregló donde tenía que arreglarse --
        metiendo `total_elements` en la comparación de `guardar_pagina`,
        igual que en su día hubo que meter `registros_descartados` -- y no
        en el barrido, que no puede escribir en `l0_paginas` sin duplicar
        sus guardas.

        El caso medido: 5 registros a pageSize=2 (3 páginas) que pasan a 7
        (4 páginas). Y lo que se exige es lo mismo que en un día de una
        sola página: que **`cobertura` conteste**, no que un contador lo
        diga."""
        ingerir(conn, fuente_con(CUATRO_DIAS), CUATRO_DIAS, page_size=2)

        del_barrido = fuente_con(CUATRO_DIAS)
        del_barrido.poner(FEBRERO_1, registros(FEBRERO_1, 7))
        with cliente_con(del_barrido.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=2
            )

        assert set(del_barrido.recorridos) == {"2026-02-01"}
        # Una sola pasada del día: 4 páginas (0..3) y ni una más.
        assert len(del_barrido.recorridos) == 4
        libro = {o["ventana"]: o for o in observaciones(conn)}
        assert libro["2026-02-01"]["accion"] == conteos.ACCION_REPAGINADA
        assert libro["2026-02-01"]["total_elements"] == 7
        assert libro["2026-02-01"]["error_accion"] is None
        assert resumen["fallos"] == 0
        assert resumen["ventanas_con_fallo"] == []
        assert paginas_redactadas.cobertura(conn, ventana="2026-02-01") == {
            "paginas": 4,
            "page_size": 2,
            "total_elements": 7,
            "registros": 7,
            "descartados": 0,
            "recibidos": 7,
        }

    def test_un_dia_multipagina_que_pierde_una_pagina_se_repagina_y_cuadra(
        self, conn
    ):
        """Un día que encoge hasta perder una página entera se cura con un
        solo re-paginado.

        Medido aquí: 5 registros a pageSize=2 (3 páginas) que pasan a 3 (2
        páginas). La página 2 deja de pedirse y su última observación se
        queda en L0 declarando 5, pero queda más allá del final que declara
        la observación más nueva (`2 * 2 >= 3`) y el recorte no la lee: la
        ventana cuadra a 3 registros en 2 páginas.

        Por qué: hasta B6 este día se anotaba como fallo, no convergía y
        acababa en `dead_letter`; el corte de `_recorte_vigente` lo cierra
        sin tocar L0 (diseño B6 §2.1). Lo que se fija es que el barrido lo
        informa como sano y no pide más páginas que las dos que existen."""
        ingerir(conn, fuente_con(CUATRO_DIAS), CUATRO_DIAS, page_size=2)

        del_barrido = fuente_con(CUATRO_DIAS)
        del_barrido.poner(FEBRERO_1, registros(FEBRERO_1, 3))
        with cliente_con(del_barrido.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=2
            )

        assert set(del_barrido.recorridos) == {"2026-02-01"}
        # Una sola pasada del día: 2 páginas (0 y 1) y ni una más.
        assert len(del_barrido.recorridos) == 2
        libro = {o["ventana"]: o for o in observaciones(conn)}
        assert libro["2026-02-01"]["accion"] == conteos.ACCION_REPAGINADA
        assert libro["2026-02-01"]["total_elements"] == 3
        assert libro["2026-02-01"]["error_accion"] is None
        assert resumen["fallos"] == 0
        assert resumen["ventanas_con_fallo"] == []
        assert paginas_redactadas.cobertura(conn, ventana="2026-02-01") == {
            "paginas": 2,
            "page_size": 2,
            "total_elements": 3,
            "registros": 3,
            "descartados": 0,
            "recibidos": 3,
        }


@pytest.mark.db
class TestSondaQueFalla:
    """Criterio 3: una sonda que falla no se convierte en un conteo."""

    def test_un_fallo_de_transporte_no_se_convierte_en_conteo(self, conn):
        def alterar(peticion, cuerpo):
            if peticion.ventana == "2026-01-31" and peticion.page_size == 1:
                raise httpx.ConnectError("la red se cayó")
            return cuerpo

        ingerir(conn, fuente_con(CUATRO_DIAS), CUATRO_DIAS, page_size=10)
        antes = filas_l0(conn)

        del_barrido = FuenteFalsa(
            {d.isoformat(): registros(d, 5) for d in CUATRO_DIAS}, alterar=alterar
        )
        with cliente_con(del_barrido.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10
            )

        libro = {o["ventana"]: o for o in observaciones(conn)}
        # 1. No hay conteo para ese día, hay un error.
        assert libro["2026-01-31"]["total_elements"] is None
        assert "ConnectError" in libro["2026-01-31"]["error"]
        assert libro["2026-01-31"]["error_accion"] is None
        assert libro["2026-01-31"]["accion"] == conteos.ACCION_FALLO
        # 2. El día no se re-paginó: ni una petición de página suya.
        assert "2026-01-31" not in del_barrido.recorridos
        assert filas_l0(conn) == antes
        # 3. Los demás días se barrieron igual, los de después incluidos.
        assert [
            libro[d.isoformat()]["accion"] for d in CUATRO_DIAS if d != ENERO_31
        ] == [conteos.ACCION_SIN_CAMBIOS] * 3
        # 4. Y el barrido lo dice: el fallo no desaparece del parte.
        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == ["2026-01-31"]

    def test_una_sonda_que_declara_cero_sobre_un_dia_nunca_visto_es_vacia(self, conn):
        """El día no está en la fuente falsa, así que declara
        `totalElements: 0`. Un 0 no se guarda nunca como conteo: la
        columna ni siquiera lo admite
        (`conteos_dia_total_elements_positivo`) y un día vacío tampoco es
        representable en L0, de modo que esta fila es el único sitio de
        todo el sistema donde consta que ese día se miró y no había nada.

        Se anota como `vacia` y no como `fallo` porque lo que hay que
        hacer con cada uno es distinto -- un fallo se reintenta, un vacío
        confirmado no --, y por eso tampoco cuenta en el parte de
        fallos. Un domingo sin concesiones no puede dejar un cron en rojo
        para siempre.

        **L0 vacío es la premisa, no un detalle del montaje**: el mismo
        0 sobre un día que L0 sí tiene es una contradicción y se anota
        como fallo. Ver el test siguiente, que es su simétrico."""
        vacia = FuenteFalsa({})
        assert filas_l0(conn) == [], "la premisa es que L0 no tiene ese día"

        with cliente_con(vacia.handler) as cliente:
            resumen = barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30)

        assert vacia.recorridos == []
        assert filas_l0(conn) == []
        (observacion,) = observaciones(conn)
        assert observacion["total_elements"] is None
        assert observacion["error_accion"] is None
        assert observacion["accion"] == conteos.ACCION_VACIA
        assert resumen["vacias"] == 1
        assert resumen["fallos"] == 0

    def test_un_dia_que_l0_ya_tiene_y_la_fuente_pasa_a_declarar_vacio_es_un_fallo(
        self, conn
    ):
        """El crítico C1 de la revisión de rama.

        Que la fuente declare 0 para un día del que **L0 ya sostiene
        registros** no es un hecho comprobado: es una contradicción de
        plano entre lo almacenado y lo declarado. Puede ser que el día
        haya encogido a cero -- y entonces L0 no puede representarlo, así
        que alguien tiene que decidir qué se hace con lo que ya hay -- o
        puede ser una de las cinco formas que esta API tiene de fallar sin
        decirlo. Desde aquí no se distinguen, y las dos piden mirada
        humana.

        Anotarlo como `vacia` era informar de salud sobre esa
        contradicción: no contaba en `fallos`, el CLI salía con 0, y el
        día quedaba además marcado como **verificado** para el re-barrido
        periódico (`conteos._ACCIONES_QUE_VERIFICAN` incluye `vacia`),
        mientras `paginas_redactadas.cobertura` seguía publicando la cifra vieja con todo
        aplomo. La guarda -- el parte de fallos -- se cumplía mientras la
        propiedad que protege se incumplía.

        Lo que no cambia: no se re-pagina (traer un día que la fuente
        declara vacío solo puede volver a lanzar `VentanaVacia`) y no se
        borra nada de L0. El barrido informa; no decide qué hacer con lo
        que ya hay."""
        ingerir(conn, fuente_con([ENERO_30]), [ENERO_30], page_size=10)
        antes = filas_l0(conn)
        assert antes, "la premisa es que L0 SÍ tiene ese día"

        vacia = FuenteFalsa({})
        with cliente_con(vacia.handler) as cliente:
            resumen = barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30)

        (observacion,) = observaciones(conn)
        assert observacion["accion"] == conteos.ACCION_FALLO
        assert observacion["total_elements"] is None
        assert "0 registros" in observacion["error"]
        assert resumen["fallos"] == 1
        assert resumen["vacias"] == 0
        assert resumen["ventanas_con_fallo"] == ["2026-01-30"]
        # Ni se re-pagina ni se toca lo almacenado.
        assert vacia.recorridos == []
        assert filas_l0(conn) == antes
        # Y el día NO cuenta como verificado: el re-barrido periódico
        # tiene que volver a mirarlo. Es la mitad del crítico que no se
        # ve en el resumen.
        #
        # El corte se pone **una hora en el pasado** a propósito. Con un
        # corte en el futuro toda ventana saldría en la lista y la
        # aserción no podría fallar; con este, una observación que
        # verificara (como lo era `vacia`) dejaría la lista vacía, y solo
        # aparece la ventana que no tiene ninguna verificación en toda su
        # historia -- que es justo lo que se afirma.
        hace_una_hora = datetime.now(timezone.utc) - timedelta(hours=1)
        assert conteos.ventanas_no_verificadas_desde(
            conn, antes_de=hace_una_hora
        ) == ["2026-01-30"]

    def _barrer_un_cero_sobre_un_dia_que_l0_ya_tiene(self, conn) -> tuple[dict, dict]:
        """La sonda declara 0 (la fuente falsa no tiene el día) sobre un día que L0
        sí guarda. Devuelve el resumen y la fila que anotó el libro."""
        vacia = FuenteFalsa({})
        with cliente_con(vacia.handler) as cliente:
            resumen = barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30)
        (observacion,) = observaciones(conn)
        return resumen, observacion

    def test_un_cero_con_una_aceptacion_de_cero_mas_nueva_que_l0_es_vacia(self, conn):
        """Una persona que ha mirado la fuente aceptó el día vacío
        (`proyeccion --aceptar-merma AAAA-MM-DD 0`), después de la última página
        de L0: el 0 de la sonda ya no contradice a nadie, y el libro dice `vacia`
        (y la cola cierra el día). Diseño B6 §2.3."""
        ingerir(conn, fuente_con([ENERO_30]), [ENERO_30], page_size=10)
        mermas.aceptar_merma(
            conn, ventana=ENERO_30.isoformat(), total_elements=0, motivo="la web lo da vacío"
        )
        conn.commit()
        antes = filas_l0(conn)

        resumen, observacion = self._barrer_un_cero_sobre_un_dia_que_l0_ya_tiene(conn)

        assert observacion["accion"] == conteos.ACCION_VACIA
        assert observacion["total_elements"] is None
        assert resumen["vacias"] == 1
        assert resumen["fallos"] == 0
        assert filas_l0(conn) == antes

    def test_un_cero_sin_aceptacion_sigue_siendo_un_fallo(self, conn):
        ingerir(conn, fuente_con([ENERO_30]), [ENERO_30], page_size=10)

        resumen, observacion = self._barrer_un_cero_sobre_un_dia_que_l0_ya_tiene(conn)

        assert observacion["accion"] == conteos.ACCION_FALLO
        assert resumen["fallos"] == 1

    def test_un_cero_con_una_aceptacion_mas_vieja_que_l0_sigue_siendo_un_fallo(self, conn):
        """La persona aceptó el vacío y después L0 recibió otra página del día: la
        decisión no cubre lo que no vio."""
        mermas.aceptar_merma(
            conn, ventana=ENERO_30.isoformat(), total_elements=0, motivo="la web lo da vacío"
        )
        conn.commit()
        ingerir(conn, fuente_con([ENERO_30]), [ENERO_30], page_size=10)

        resumen, observacion = self._barrer_un_cero_sobre_un_dia_que_l0_ya_tiene(conn)

        assert observacion["accion"] == conteos.ACCION_FALLO
        assert resumen["fallos"] == 1

    def test_un_cero_tras_una_observacion_completa_con_registros_vuelve_a_ser_un_fallo(
        self, conn
    ):
        """La persona aceptó el vacío, la fuente se recuperó con los mismos registros
        (`sin_cambios`, sin escribir páginas) y después vuelve a declarar 0: la
        aceptación caducó con la observación completa, y el 0 contradice otra vez a
        L0 (diseño B6 §2.3)."""
        ingerir(conn, fuente_con([ENERO_30]), [ENERO_30], page_size=10)
        mermas.aceptar_merma(
            conn, ventana=ENERO_30.isoformat(), total_elements=0, motivo="la web lo da vacío"
        )
        conn.commit()
        conteos.registrar_observacion(
            conn,
            ventana=ENERO_30.isoformat(),
            accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=5,
            observado_en=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        conn.commit()

        vacia = FuenteFalsa({})
        with cliente_con(vacia.handler) as cliente:
            resumen = barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30)

        assert resumen["fallos"] == 1
        assert resumen["vacias"] == 0

    def test_un_cero_con_una_aceptacion_de_otro_total_sigue_siendo_un_fallo(self, conn):
        """Sólo la aceptación de 0 dice que el día está vacío."""
        ingerir(conn, fuente_con([ENERO_30]), [ENERO_30], page_size=10)
        mermas.aceptar_merma(
            conn, ventana=ENERO_30.isoformat(), total_elements=5, motivo="visto"
        )
        conn.commit()

        resumen, observacion = self._barrer_un_cero_sobre_un_dia_que_l0_ya_tiene(conn)

        assert observacion["accion"] == conteos.ACCION_FALLO
        assert resumen["fallos"] == 1

    def test_un_conteo_negativo_tampoco_es_un_conteo(self, conn):
        """`_leer_sobre` comprueba que `totalElements` sea un entero, no
        que tenga sentido -- por eso `l0_paginas` necesita un CHECK contra
        los negativos. La sonda tiene la misma exposición: un -1 no puede
        pasar por conteo ni desencadenar un recorrido."""

        def alterar(peticion, cuerpo):
            if peticion.page_size == 1:
                return {**cuerpo, "totalElements": -1}
            return cuerpo

        fuente = FuenteFalsa({ENERO_30.isoformat(): registros(ENERO_30, 5)},
                             alterar=alterar)
        with cliente_con(fuente.handler) as cliente:
            resumen = barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30)

        assert fuente.recorridos == []
        assert filas_l0(conn) == []
        (observacion,) = observaciones(conn)
        assert observacion["total_elements"] is None
        assert observacion["error"] is not None
        assert observacion["accion"] == conteos.ACCION_FALLO
        assert resumen["fallos"] == 1
        # Y no se confunde con un día vacío: son cosas distintas.
        assert resumen["vacias"] == 0

    def test_un_dia_cuyo_fallo_deja_la_transaccion_abortada_no_tumba_el_barrido(
        self, conn, monkeypatch
    ):
        """El motivo del `rollback` antes de anotar el fallo.

        Un fallo de la base a mitad de un día -- un `statement_timeout`
        en la consulta de cobertura, por ejemplo -- deja la transacción
        abortada: Postgres rechaza cualquier sentencia posterior hasta
        que alguien la cierre. Sin el rollback, la anotación del fallo
        fallaría a su vez, la excepción subiría por fuera del `except` de
        un día y **el barrido entero se caería por el único día que no
        debía tumbarlo**.

        Se simula con una consulta que revienta dentro de `cobertura` y
        se envuelve en el error de dominio que esa función declara, que
        es la forma que tendría el caso real."""
        original = paginas_redactadas.cobertura

        def cobertura_que_aborta(conn_, *, ventana, **kwargs):
            if ventana == "2026-01-31":
                try:
                    with conn_.cursor() as cur:
                        cur.execute("SELECT 1 / 0")
                except psycopg.errors.DivisionByZero as exc:
                    raise paginas_redactadas.CoberturaIrreconciliable(
                        "la consulta de cobertura no pudo terminar"
                    ) from exc
            return original(conn_, ventana=ventana, **kwargs)

        monkeypatch.setattr(paginas_redactadas, "cobertura", cobertura_que_aborta)

        fuente = fuente_con(CUATRO_DIAS)
        with cliente_con(fuente.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10
            )

        libro = {o["ventana"]: o for o in observaciones(conn)}
        assert libro["2026-01-31"]["accion"] == conteos.ACCION_FALLO
        assert libro["2026-01-31"]["total_elements"] == 5
        assert libro["2026-01-31"]["error_accion"] is not None
        # Los cuatro días se barrieron: el fallo no se llevó por delante
        # a los que venían detrás.
        assert resumen["dias"] == 4
        assert resumen["fallos"] == 1
        assert libro["2026-02-02"]["accion"] == conteos.ACCION_INGERIDA

    def test_un_bloqueo_del_waf_a_mitad_de_recorrido_para_el_barrido_tras_anotar_el_dia(
        self, conn
    ):
        """Diseño T1 §2.1. El bloqueo llega en mitad del re-paginado del día
        2 de 3: la página 0 ya confirmada se queda, el día se anota como fallo
        con el bloqueo por motivo, y el barrido sale del bucle sin pedir el día
        3, que no tiene fila en el libro. Sin esa salida el día 3 se anotaría
        como un `ClienteParado` más, uno por cada día que quedara del rango."""

        def alterar(peticion, cuerpo):
            if peticion.ventana == "2026-01-31" and peticion.page != 0:
                return httpx.Response(200, content=b"<html>Rechazada</html>")
            return cuerpo

        tres_dias = (ENERO_30, ENERO_31, FEBRERO_1)
        del_barrido = FuenteFalsa(
            {d.isoformat(): registros(d, 5) for d in tres_dias}, alterar=alterar
        )
        with cliente_con(del_barrido.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_1, page_size=2
            )
            assert cliente.parada is not None
            assert cliente.parada.motivo == PARADA_POR_BLOQUEO

        libro = observaciones(conn)
        assert [o["ventana"] for o in libro] == ["2026-01-30", "2026-01-31"]
        assert libro[1]["accion"] == conteos.ACCION_FALLO
        assert libro[1]["total_elements"] == 5
        assert "WAF" in libro[1]["error_accion"]
        # La página 0 del día roto se confirmó antes del bloqueo y sigue ahí.
        assert [f["pagina"] for f in filas_l0(conn) if f["ventana"] == "2026-01-31"] == [0]
        assert "2026-02-01" not in del_barrido.sondas
        assert (
            "el barrido recorrió 2 días de los 3 del rango pedido"
            in barrido.motivos_de_salida(resumen)
        )


def desplazar_la_pagina_1(ventana: str):
    """Un `alterar` para `FuenteFalsa`: la página 1 de `ventana` empieza por el
    último registro de la 0, como si entre las dos peticiones hubiera entrado
    un alta delante y salido una baja más abajo, con el total intacto."""

    def alterar(peticion, cuerpo):
        if peticion.ventana == ventana and peticion.page == 1:
            todos = registros(date.fromisoformat(ventana), 5)
            desde = peticion.page * peticion.page_size - 1
            cuerpo = {**cuerpo, "content": todos[desde : desde + peticion.page_size]}
        return cuerpo

    return alterar


@pytest.mark.db
class TestUnDiaQueSeDesplazaAMitadDePasada:
    """ING-1 de la revisión local del 2026-11-13, visto desde el barrido: la
    fuente de `recorrer_dia` ahora lanza `PaginacionIncompleta` sobre un día con
    un registro dos veces, y el día tiene que quedar anotado como fallo, nunca
    como `sin_cambios` ni como ingerido."""

    def test_el_dia_se_anota_como_fallo_y_la_pagina_repetida_no_se_escribe(self, conn):
        fuente = fuente_con(CUATRO_DIAS)
        fuente.alterar = desplazar_la_pagina_1(ENERO_31.isoformat())

        with cliente_con(fuente.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=2
            )

        libro = {o["ventana"]: o for o in observaciones(conn)}
        assert libro["2026-01-31"]["accion"] == conteos.ACCION_FALLO
        assert libro["2026-01-31"]["total_elements"] == 5
        assert "mismo registro" in libro["2026-01-31"]["error_accion"]
        # Los otros tres días se trajeron enteros, y el fallo no los frenó.
        assert [
            libro[d.isoformat()]["accion"] for d in CUATRO_DIAS if d != ENERO_31
        ] == [conteos.ACCION_INGERIDA] * 3
        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == ["2026-01-31"]
        # Sólo la página 0 del día roto llegó a L0.
        assert [f["pagina"] for f in filas_l0(conn) if f["ventana"] == "2026-01-31"] == [0]

    def test_mientras_dure_el_desplazamiento_el_dia_vuelve_a_fallar(self, conn):
        """Con el total sin moverse, lo que cuenta es que L0 no pueda declarar
        la cobertura: un segundo barrido no ve `sin_cambios` sino que
        re-pagina y vuelve a fallar."""
        fuente = fuente_con((ENERO_31,))
        fuente.alterar = desplazar_la_pagina_1(ENERO_31.isoformat())

        with cliente_con(fuente.handler) as cliente:
            barrer(conn, cliente, desde=ENERO_31, hasta=ENERO_31, page_size=2)
            resumen = barrer(conn, cliente, desde=ENERO_31, hasta=ENERO_31, page_size=2)

        assert [o["accion"] for o in observaciones(conn)] == [conteos.ACCION_FALLO] * 2
        assert resumen["fallos"] == 1 and resumen["sin_cambios"] == 0


@pytest.mark.db
class TestProgreso:
    def test_informa_de_cada_dia_segun_se_confirma_no_al_final(self, conn):
        """Igual que `ingerir_dia` informa por página: un parte que solo
        se emitiera al devolver se lo lleva por delante la excepción, y en
        un barrido del histórico (1.716 días) es además la única señal de
        avance.

        Se provoca un fallo que **no** es `ErrorIngesta` -- un bug, no una
        anomalía de la fuente -- para comprobar dos cosas a la vez: que lo
        informado antes ya estaba confirmado, y que un bug no se traga
        como si fuera un día malo."""
        completados: list = []

        def alterar(peticion, cuerpo):
            if peticion.ventana == "2026-02-01":
                raise RuntimeError("un bug, no una anomalía de la fuente")
            return cuerpo

        del_barrido = FuenteFalsa(
            {d.isoformat(): registros(d, 5) for d in CUATRO_DIAS}, alterar=alterar
        )
        with cliente_con(del_barrido.handler) as cliente:
            with pytest.raises(RuntimeError):
                barrer(
                    conn,
                    cliente,
                    desde=ENERO_30,
                    hasta=FEBRERO_2,
                    page_size=10,
                    al_completar=completados.append,
                )

        assert [r.ventana for r in completados] == ["2026-01-30", "2026-01-31"]
        assert [r.accion for r in completados] == [conteos.ACCION_INGERIDA] * 2
        # Lo informado está confirmado en el libro, no pendiente de una
        # transacción que la excepción se llevó.
        conn.rollback()
        assert [o["ventana"] for o in observaciones(conn)] == [
            "2026-01-30",
            "2026-01-31",
        ]


@pytest.mark.db
class TestCLI:
    """El punto de entrada. Un script, no un CLI, igual que
    `paginas_redactadas._main`: el rango se pasa como dos fechas ISO."""

    def test_sale_con_codigo_no_cero_cuando_algun_dia_falla(
        self, conn, monkeypatch, capsys
    ):
        """Un barrido que se traga el fallo de un día y sale con 0 es el
        falso "todo en orden" que esta unidad existe para impedir: nadie
        mira la salida de un cron que dice que fue bien."""

        def alterar(peticion, cuerpo):
            if peticion.ventana == "2026-01-31" and peticion.page_size == 1:
                raise httpx.ConnectError("la red se cayó")
            return cuerpo

        fuente = FuenteFalsa(
            {d.isoformat(): registros(d, 5) for d in CUATRO_DIAS}, alterar=alterar
        )
        _preparar_cli(monkeypatch, conn, fuente, "2026-01-30", "2026-02-02")

        with pytest.raises(SystemExit) as excinfo:
            barrido._main()

        assert excinfo.value.code != 0
        # Y el día que falló se nombra en la salida: un código de salida
        # sin decir cuál fue no sirve para arreglar nada.
        assert "2026-01-31" in capsys.readouterr().out

    def test_sin_los_dos_argumentos_no_barre_nada(self, monkeypatch):
        monkeypatch.setattr("sys.argv", ["barrido", "2026-01-30"])
        with pytest.raises(SystemExit):
            barrido._main()


def _preparar_cli(
    monkeypatch, conn, fuente: FuenteFalsa, desde: str, hasta: str,
    *, completitud: bool = False,
):
    """Sustituye lo que el CLI va a buscar por su cuenta: la conexión, el
    cliente HTTP y los argumentos. El modo que barre abre con `abrir` y
    `--completitud` (`completitud=True`) con `conectar`; la otra forma de
    abrir lanza, para que un modo que abriera con la equivocada se vea."""
    cliente = barrido.Cliente(
        transport=httpx.MockTransport(fuente.handler), reintentos=1
    )
    if completitud:
        monkeypatch.setattr(barrido, "abrir", no_abre("--completitud abre con conectar"))
        monkeypatch.setattr(barrido, "conectar", lambda: ConexionQueNoSeCierra(conn))
    else:
        monkeypatch.setattr(barrido, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr(
            barrido, "conectar", no_abre("el modo que barre abre con abrir, no con conectar")
        )
    monkeypatch.setattr(barrido, "Cliente", lambda *a, **k: cliente)
    monkeypatch.setattr("sys.argv", ["barrido", desde, hasta])



#: El mapeo `accion -> contador del resumen`, escrito **a mano y aparte**
#: del que usa el barrido. La duplicación es deliberada: si los tests
#: construyeran lo esperado con `barrido._CONTADOR`, cambiar ese diccionario
#: cambiaría a la vez el código y la expectativa, y un mapeo intercambiado
#: (`ingerida -> "sin_cambios"`) quedaría verde -- que es exactamente lo que
#: la revisión demostró con dos mutaciones supervivientes.
_CONTADOR_ESPERADO = {
    "ingerida": "ingeridas",
    "repaginada": "repaginadas",
    "sin_cambios": "sin_cambios",
    "vacia": "vacias",
    "fallo": "fallos",
}


class TestContadoresDelResumen:
    """El parte que lee una persona. El libro puede quedar perfecto y el
    resumen mentir: es la misma clase de cosa contra la que avisa el
    docstring de `paginas_redactadas.guardar_pagina` ("un dict de contadores de aspecto
    saludable sobre otra realidad"), un nivel más arriba."""

    def test_cada_accion_del_libro_tiene_su_contador(self):
        """El gemelo de
        `test_todo_estado_que_devuelve_guardar_pagina_tiene_contador`. Una
        acción nueva en `conteos.ACCIONES` sin contador aquí reventaría en
        mitad de un barrido largo con un `KeyError`; una entrada de más
        sería un contador que nunca se incrementa."""
        assert set(barrido._CONTADOR) == set(conteos.ACCIONES)
        assert barrido._CONTADOR == _CONTADOR_ESPERADO


@pytest.mark.db
class TestResumenContraElLibro:
    def test_los_cinco_contadores_cuadran_con_lo_que_quedo_en_el_libro(
        self, conn, monkeypatch
    ):
        """Un barrido con las cinco acciones a la vez, y el resumen
        comparado contra las filas que quedaron escritas -- no contra sí
        mismo.

        **Cada acción con un número de días distinto**, en quince días
        consecutivos que cruzan el fin de enero:

        - en L0 y sin cambios                  -> sin_cambios, 1 día
        - en L0 y la fuente ha crecido         -> repaginada,  2 días
        - nunca visto y con registros          -> ingerida,    3 días
        - nunca visto y la fuente vacía        -> vacia,       4 días
        - la sonda se cae                      -> fallo,       5 días

        La revisión intercambió `ingerida` y `sin_cambios` en
        `_CONTADOR` y la suite siguió verde: un backfill de 1.716 días
        podía informarse como "no ha cambiado nada". La primera versión de
        este test daba un día a cada acción, y con cinco unos un mapeo
        intercambiado da el mismo resumen, así que esa mutación seguía viva
        aquí (revisión de tests del 2026-10-13). Con cuentas distintas,
        cualquier permutación de `_CONTADOR` mueve alguna cifra. De paso
        fija que los contadores sumen los días barridos."""
        reparto = {
            "sin_cambios": 1,
            "repaginada": 2,
            "ingerida": 3,
            "vacia": 4,
            "fallo": 5,
        }
        dias = dias_del_rango(date(2026, 1, 24), date(2026, 2, 7))
        accion_de = dict(
            zip(
                dias,
                [accion for accion, n in reparto.items() for _ in range(n)],
                strict=True,
            )
        )
        en_l0 = [d for d, a in accion_de.items() if a in ("sin_cambios", "repaginada")]
        ingerir(conn, fuente_con(en_l0), en_l0, page_size=10)

        def alterar(peticion, cuerpo):
            if accion_de.get(date.fromisoformat(peticion.ventana)) == "fallo":
                raise httpx.ConnectError("la red se cayó")
            return cuerpo

        fuente = FuenteFalsa(
            {
                d.isoformat(): registros(d, 7 if a == "repaginada" else 5)
                for d, a in accion_de.items()
                if a in ("sin_cambios", "repaginada", "ingerida")
            },
            alterar=alterar,
        )
        with cliente_con(fuente.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=dias[0], hasta=dias[-1], page_size=10
            )

        # Lo que de verdad pasó, leído del libro y traducido a contadores
        # con el mapeo escrito a mano de este fichero.
        esperado = dict.fromkeys(_CONTADOR_ESPERADO.values(), 0)
        for observacion in observaciones(conn):
            esperado[_CONTADOR_ESPERADO[observacion["accion"]]] += 1

        assert esperado == {
            "sin_cambios": 1,
            "repaginadas": 2,
            "ingeridas": 3,
            "vacias": 4,
            "fallos": 5,
        }, "el montaje tiene que dar las cinco acciones, cada una con su cuenta"
        assert {clave: resumen[clave] for clave in esperado} == esperado
        assert resumen["dias"] == 15
        assert sum(esperado.values()) == resumen["dias"]


@pytest.mark.db
class TestBugsQueNoSeTragan:
    """Lo que el `except` de un día **no** puede capturar.

    `_FALLOS_DE_UN_DIA` significa "la fuente devolvió algo raro: anótalo y
    sigue". Hay fallos que son `ErrorIngesta` por herencia pero describen
    un bug **nuestro**, y tragárselos convierte el barrido en una máquina
    de reintentar un programa roto 1.716 veces contra una API pública
    detrás de un WAF. Es el mismo razonamiento que `paginas_redactadas` ya
    dejó escrito en
    `_CHECKS_DE_ESTE_CODIGO` ("convertir un bug en un fallo esperado es
    una guarda que se cumple mientras la propiedad que protege -- que los
    bugs salgan a la luz -- se incumple"), aplicado a la puerta de
    entrada."""

    def test_un_filtro_de_personas_fisicas_roto_para_el_barrido(
        self, conn, monkeypatch
    ):
        """`PersonaFisicaEnL0` salta cuando el filtro de alcance no se ha
        aplicado, y protege la restricción vinculante del proyecto **para
        BDNS**: no persistir personas físicas de esta fuente en ninguna
        capa. (El BOE no tiene filtro de borde que romper y no entra por
        este barrido; la guarda de aquí no se relaja por eso.) Anotarla como "un día
        malo" y seguir con los otros 1.715 es tratar un filtro roto como
        una anomalía de la fuente.

        Se simula desconectando el filtro, que es la forma verosímil del
        fallo (un refactor, un llamante que pase el contenido sin
        filtrar): no se toca la guarda, se rompe la propiedad que
        vigila."""
        monkeypatch.setattr(
            bdns, "filtrar_personas_fisicas", lambda registros_: (registros_, 0)
        )
        con_personas = registros(ENERO_30, 4)
        con_personas[2] = {**con_personas[2], "beneficiario": "****1234* NOMBRE"}
        fuente = FuenteFalsa(
            {
                ENERO_30.isoformat(): con_personas,
                ENERO_31.isoformat(): registros(ENERO_31, 5),
            }
        )

        with cliente_con(fuente.handler) as cliente:
            with pytest.raises(paginas_redactadas.PersonaFisicaEnL0):
                barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_31, page_size=10)

        # El barrido se para en el día roto: no hay fila de fallo que lo
        # normalice, y el día siguiente ni se sondea.
        assert observaciones(conn) == []
        assert fuente.sondas == ["2026-01-30"]

    def test_un_hash_roto_para_el_barrido(self, conn, monkeypatch):
        """`ContenidoAlterado` es el otro fallo de la familia: dice que lo
        que Postgres devuelve no son los bytes que se hashearon, y de esa
        afirmación depende que la unidad 4 pueda re-parsear desde L0 sin
        red. Su docstring nombra "nuestra propia función de hash rota"
        como una de las causas; eso es lo que se simula."""
        contador = iter(range(1000))
        original = paginas_redactadas.hash_canonico
        monkeypatch.setattr(
            paginas_redactadas,
            "hash_canonico",
            lambda canonico: original(f"{canonico}{next(contador)}"),
        )
        fuente = fuente_con([ENERO_30, ENERO_31])

        with cliente_con(fuente.handler) as cliente:
            with pytest.raises(paginas_redactadas.ContenidoAlterado):
                barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_31, page_size=10)

        assert observaciones(conn) == []
        assert fuente.sondas == ["2026-01-30"]


@pytest.mark.db
class TestInformePorDiaDelCLI:
    """El informe por día **del único llamante real**.

    `TestProgreso` prueba el mecanismo (`barrer(al_completar=...)`), pero
    la revisión desconectó `al_completar=_informar` de `_main` y vació
    `_informar`, y la suite siguió verde las dos veces: el test que
    parecía cubrirlo se conformaba con el `print(resumen)` del final, que
    es justo lo que el requisito prohíbe. Estos dos tests miran la salida
    línea a línea."""

    def test_imprime_una_linea_por_dia_ademas_del_resumen(
        self, conn, monkeypatch, capsys
    ):
        _preparar_cli(monkeypatch, conn, fuente_con(CUATRO_DIAS), "2026-01-30",
                      "2026-02-02")

        barrido._main()  # no lanza SystemExit: un barrido limpio sale con 0

        lineas = capsys.readouterr().out.splitlines()
        # Las cuatro primeras líneas, en orden y antes del resumen.
        assert lineas[:4] == [
            "2026-01-30: ingerida (5 registros)",
            "2026-01-31: ingerida (5 registros)",
            "2026-02-01: ingerida (5 registros)",
            "2026-02-02: ingerida (5 registros)",
        ]
        assert lineas[4].startswith("{"), "el resumen va después, no en lugar de"

    def test_los_dias_ya_hechos_estan_impresos_cuando_el_barrido_revienta(
        self, conn, monkeypatch, capsys
    ):
        """La mitad que ningún `print` final puede satisfacer: si el
        barrido muere, el resumen no se imprime nunca y lo único que le
        queda al operador son las líneas por día. Es la lección de
        `cargar_todas` que el propio docstring cita."""

        def alterar(peticion, cuerpo):
            if peticion.ventana == "2026-02-01":
                raise RuntimeError("un bug, no una anomalía de la fuente")
            return cuerpo

        fuente = FuenteFalsa(
            {d.isoformat(): registros(d, 5) for d in CUATRO_DIAS}, alterar=alterar
        )
        _preparar_cli(monkeypatch, conn, fuente, "2026-01-30", "2026-02-02")

        with pytest.raises(RuntimeError):
            barrido._main()

        salida = capsys.readouterr().out
        assert salida.splitlines() == [
            "2026-01-30: ingerida (5 registros)",
            "2026-01-31: ingerida (5 registros)",
        ]
        assert "{" not in salida, "el resumen no llegó a imprimirse, y aun así hay parte"


@pytest.mark.db
class TestTrabajoSinConfirmarDelLlamante:
    def test_el_trabajo_sin_confirmar_del_llamante_sobrevive(self, conn):
        """La versión con una base de datos de verdad de la precondición
        de arriba, y la que demuestra qué se estaba perdiendo: antes, el
        `rollback` del camino normal (un día nunca visto) se llevaba por
        delante lo que el llamante tuviera sin confirmar. La revisión lo
        ejecutó: una tabla creada y rellenada por el llamante desaparecía.

        Ahora el barrido se niega a empezar, y lo pendiente sigue ahí."""
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE trabajo_del_llamante (x int)")
            cur.execute("INSERT INTO trabajo_del_llamante VALUES (1)")

        fuente = fuente_con([ENERO_30])
        with cliente_con(fuente.handler) as cliente:
            with pytest.raises(ValueError, match="transacción"):
                barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30)

        with conn.cursor() as cur:
            cur.execute("SELECT x FROM trabajo_del_llamante")
            assert cur.fetchall() == [(1,)]
        conn.rollback()
        # Y no se hizo ni una petición: se rechaza en la puerta.
        assert fuente.peticiones == []


# --------------------------------------------------------------------------
# Unidad 6, tarea 2: la completitud de un rango.
# --------------------------------------------------------------------------

ENERO_1 = date(2025, 1, 1)
DICIEMBRE_31 = date(2025, 12, 31)


def _anotar(conn, ventana: str, accion: str, **extra) -> None:
    """Escribe una fila del libro sin pasar por el barrido, y confirma.

    Es la manera de dar población a `fallo` y a `vacia`, que en la base
    persistente del proyecto no tienen ni una instancia real (cara 4 del
    defecto de la casa)."""
    conteos.registrar_observacion(conn, ventana=ventana, accion=accion, **extra)
    conn.commit()


def _completitud(conn, desde: date, hasta: date) -> dict:
    """`completitud_del_rango` y el rollback de su transacción de lectura.

    La transacción es del llamante (restricción 9), así que la función no
    la cierra: en los tests la cierra esto, igual que `filas_l0`."""
    resultado = barrido.completitud_del_rango(conn, desde=desde, hasta=hasta)
    conn.rollback()
    return resultado


@pytest.mark.db
class TestCompletitudDelRango:
    """La consulta que faltaba: dado `[desde, hasta]`, en qué estado está
    cada día. Es la costura §3 del mapa de la unidad 6.

    La propiedad que estos tests vigilan, y es la única que importa: **la
    cifra se ancla en el calendario pedido, no en las filas encontradas**.
    Una consulta que contase los días que encontró diría "completo" sobre
    un rango que nadie ha mirado -- el cero-por-roto leído como
    cero-por-vacío, la cara 5 del defecto de la casa."""

    def test_un_ano_sin_ninguna_fila_no_es_completo(self, conn):
        """El cero-por-ROTO. 365 días, libro vacío: no es "nada que
        informar", son 365 días que nadie ha mirado."""
        resultado = _completitud(conn, ENERO_1, DICIEMBRE_31)

        assert resultado["dias_pedidos"] == 365
        assert resultado["nunca_intentados"] == 365
        assert resultado["cubiertos"] == 0
        assert resultado["completo"] is False

    def test_un_ano_entero_de_dias_vacios_confirmados_si_es_completo(self, conn):
        """El cero-por-VACÍO, y es el test hermano del de arriba: las dos
        situaciones dan `cubiertos == 0`, y solo una de las dos es
        completa. Si el reparto no distinguiera "sin fila" de "fila que
        dice vacía", los dos tests no podrían pasar a la vez.

        Y completo quiere decir que el CLI sale con 0: ningún motivo de
        salida para un año de días vacíos. Viene del escenario «A year
        every day of which the fuente declared vacío…», que se fue con la
        Decisión B (2026-10-14); una rama de `_motivos_de_salida` que diera
        motivo por los días vacíos lo pone en rojo."""
        for dia in dias_del_rango(ENERO_1, DICIEMBRE_31):
            conteos.registrar_observacion(
                conn,
                ventana=dia.isoformat(),
                accion=conteos.ACCION_VACIA,
                error="la fuente declara 0 registros",
            )
        conn.commit()

        resultado = _completitud(conn, ENERO_1, DICIEMBRE_31)

        assert resultado["dias_pedidos"] == 365
        assert resultado["vacios"] == 365
        assert resultado["nunca_intentados"] == 0
        assert resultado["cubiertos"] == 0
        assert resultado["completo"] is True
        assert barrido._motivos_de_salida(
            {
                "dias": 365,
                "dias_pedidos": 365,
                "fallos": 0,
                "ventanas_con_fallo": [],
                "completitud": resultado,
            }
        ) == []

    def test_las_cinco_ramas_tienen_poblacion_y_suman_el_denominador(self, conn):
        """Criterio C: las cuatro ramas del encargo más la quinta que el
        cruce con L0 hace aparecer, todas con población real, y la suma
        cuadrando contra el denominador.

            2025-02-01  ingerida en el libro y sostenida por L0  -> cubierto
            2025-02-02  vacia                                    -> vacio
            2025-02-03  fallo                                    -> fallido
            2025-02-04  sin fila ninguna                         -> nunca intentado
            2025-02-05  sin_cambios en el libro, nada en L0      -> sin respaldo
        """
        cubierto = date(2025, 2, 1)
        ingerir(conn, fuente_con([cubierto]), [cubierto], page_size=10)
        _anotar(
            conn,
            cubierto.isoformat(),
            conteos.ACCION_INGERIDA,
            total_elements=5,
        )
        _anotar(
            conn,
            "2025-02-02",
            conteos.ACCION_VACIA,
            error="la fuente declara 0 registros",
        )
        _anotar(conn, "2025-02-03", conteos.ACCION_FALLO, error="la red se cayó")
        # 2025-02-04 no se anota: es el día que nunca se intentó.
        _anotar(
            conn, "2025-02-05", conteos.ACCION_SIN_CAMBIOS, total_elements=5
        )

        resultado = _completitud(conn, cubierto, date(2025, 2, 5))

        assert resultado["dias_pedidos"] == 5
        assert resultado["cubiertos"] == 1
        assert resultado["vacios"] == 1
        assert resultado["fallidos"] == 1
        assert resultado["nunca_intentados"] == 1
        assert resultado["sin_respaldo_en_l0"] == 1
        assert resultado["completo"] is False
        assert resultado["ventanas_fallidas"] == ["2025-02-03"]
        assert resultado["ventanas_sin_respaldo_en_l0"] == ["2025-02-05"]
        assert resultado["tramos_nunca_intentados"] == [("2025-02-04", "2025-02-04")]
        # El reparto es una PARTICIÓN del calendario: nada se cuenta dos
        # veces y nada se queda fuera.
        assert (
            resultado["cubiertos"]
            + resultado["vacios"]
            + resultado["fallidos"]
            + resultado["nunca_intentados"]
            + resultado["sin_respaldo_en_l0"]
        ) == resultado["dias_pedidos"]

    def test_un_dia_que_el_libro_da_por_traido_pero_l0_no_sostiene_no_es_cubierto(
        self, conn
    ):
        """El libro dice `sin_cambios` y L0 no tiene nada de ese día: son
        dos afirmaciones que no pueden ser las dos ciertas, y creerse la
        del libro es publicar cobertura sobre un agujero. Por eso la
        consulta **le pregunta a L0** en vez de fiarse de la acción."""
        _anotar(conn, "2025-04-10", conteos.ACCION_SIN_CAMBIOS, total_elements=5)

        resultado = _completitud(conn, date(2025, 4, 10), date(2025, 4, 10))

        assert resultado["cubiertos"] == 0
        assert resultado["sin_respaldo_en_l0"] == 1
        assert resultado["completo"] is False

    def test_un_dia_ingerido_de_verdad_si_cuenta_como_cubierto(self, conn):
        """Control positivo del test de arriba: la misma acción del libro,
        pero con L0 sosteniéndola de verdad, sí es cobertura. Sin este
        test, una consulta que nunca diera `cubierto` pasaría el anterior."""
        dia = date(2025, 4, 11)
        ingerir(conn, fuente_con([dia]), [dia], page_size=10)
        _anotar(conn, dia.isoformat(), conteos.ACCION_INGERIDA, total_elements=5)

        resultado = _completitud(conn, dia, dia)

        assert resultado["cubiertos"] == 1
        assert resultado["sin_respaldo_en_l0"] == 0
        assert resultado["completo"] is True

    def test_no_mira_los_dias_de_fuera_del_rango(self, conn):
        """Un fallo de octubre no puede ensuciar el parte de marzo, ni un
        día cubierto de octubre puede taparle un agujero."""
        _anotar(conn, "2025-10-01", conteos.ACCION_FALLO, error="la red se cayó")
        _anotar(
            conn,
            "2025-03-01",
            conteos.ACCION_VACIA,
            error="la fuente declara 0 registros",
        )

        resultado = _completitud(conn, date(2025, 3, 1), date(2025, 3, 1))

        assert resultado["dias_pedidos"] == 1
        assert resultado["fallidos"] == 0
        assert resultado["completo"] is True

    def test_los_dias_nunca_intentados_se_agrupan_en_tramos_contiguos(self, conn):
        """A 365 días la lista suelta es ilegible y la truncada es una
        mentira. Los tramos son la lista entera, comprimida: lo que un
        operador vuelve a pasarle al barrido tal cual."""
        for dia in ("2025-01-03", "2025-01-04", "2025-01-08"):
            _anotar(
                conn,
                dia,
                conteos.ACCION_VACIA,
                error="la fuente declara 0 registros",
            )

        resultado = _completitud(conn, ENERO_1, date(2025, 1, 10))

        assert resultado["tramos_nunca_intentados"] == [
            ("2025-01-01", "2025-01-02"),
            ("2025-01-05", "2025-01-07"),
            ("2025-01-09", "2025-01-10"),
        ]
        assert resultado["nunca_intentados"] == 7

    def test_un_rango_invertido_se_rechaza(self, conn):
        """Hereda la guarda de `dias_del_rango`: un calendario vacío daría
        "completo" sobre cero días mirados."""
        with pytest.raises(ValueError):
            barrido.completitud_del_rango(
                conn, desde=DICIEMBRE_31, hasta=ENERO_1
            )


@pytest.mark.db
class TestElResumenDescribeElRango:
    """Criterio B: el resumen de `barrer` tiene que describir el RANGO, no
    la invocación.

    Hasta esta tarea, `dias` se construía sumando uno por vuelta del bucle
    (`resumen["dias"] += 1`): una cifra que no puede delatar que el bucle
    haya recorrido menos días de los que se le pidieron, porque es el
    propio bucle quien la produce."""

    def test_el_resumen_lleva_el_rango_y_su_denominador(self, conn):
        with cliente_con(fuente_con(CUATRO_DIAS).handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10
            )

        assert resumen["desde"] == "2026-01-30"
        assert resumen["hasta"] == "2026-02-02"
        assert resumen["dias_pedidos"] == 4

    def test_el_resumen_lleva_la_completitud_leida_del_libro(self, conn):
        """Y no copiada de los contadores: el día que falló aparece como
        fallido porque su fila del libro lo dice, no porque el bucle lo
        contase."""

        def alterar(peticion, cuerpo):
            if peticion.ventana == "2026-01-31" and peticion.page_size == 1:
                raise httpx.ConnectError("la red se cayó")
            return cuerpo

        fuente = FuenteFalsa(
            {d.isoformat(): registros(d, 5) for d in CUATRO_DIAS}, alterar=alterar
        )
        with cliente_con(fuente.handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10
            )

        completitud = resumen["completitud"]
        assert completitud["dias_pedidos"] == 4
        assert completitud["cubiertos"] == 3
        assert completitud["fallidos"] == 1
        assert completitud["ventanas_fallidas"] == ["2026-01-31"]
        assert completitud["nunca_intentados"] == 0
        assert completitud["completo"] is False

    def test_un_barrido_limpio_declara_el_rango_completo(self, conn):
        """Control positivo: si `completo` fuera siempre falso, el test de
        arriba pasaría sin vigilar nada."""
        with cliente_con(fuente_con(CUATRO_DIAS).handler) as cliente:
            resumen = barrer(
                conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10
            )

        assert resumen["completitud"]["completo"] is True
        assert resumen["completitud"]["cubiertos"] == 4

    def test_barrer_devuelve_la_conexion_sin_transaccion_en_curso(self, conn):
        """La lectura de completitud abre una transacción, y `barrer` exige
        recibir la conexión sin ninguna en curso: dejarla abierta rompería
        el siguiente `barrer` sobre la misma conexión."""
        with cliente_con(fuente_con([ENERO_30]).handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=ENERO_30, page_size=10)

        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


@pytest.mark.db
class TestRegistroDeEventos:
    """El barrido deja una línea `barrido.dia` por día y una `barrido.rango` al
    final (diseño 2026-10-20-registro). Se lee la línea que escribió el
    manejador de verdad, no los argumentos del `log.log`."""

    def test_un_barrido_limpio_deja_un_barrido_dia_por_cada_dia_del_rango(self, conn):
        with capturado() as eventos:
            with cliente_con(fuente_con(CUATRO_DIAS).handler) as cliente:
                barrer(conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10)

        dias = eventos.de("barrido.dia")
        assert [e["ventana"] for e in dias] == [d.isoformat() for d in CUATRO_DIAS]
        assert {e["level"] for e in dias} == {"INFO"}
        assert {e["fuente"] for e in dias} == {"bdns"}
        assert {e["accion"] for e in dias} == {conteos.ACCION_INGERIDA}
        assert all(e["segundos"] >= 0 for e in dias)

        (rango,) = eventos.de("barrido.rango")
        assert rango["level"] == "INFO"
        assert rango["fuente"] == "bdns"
        assert rango["dias_pedidos"] == 4
        assert rango["completitud"]["completo"] is True

    def test_un_dia_que_falla_se_registra_en_warning_y_con_el_rango_incompleto(self, conn):
        def alterar(peticion, cuerpo):
            if peticion.ventana == "2026-01-31" and peticion.page_size == 1:
                raise httpx.ConnectError("la red se cayó")
            return cuerpo

        fuente = FuenteFalsa(
            {d.isoformat(): registros(d, 5) for d in CUATRO_DIAS}, alterar=alterar
        )
        with capturado() as eventos:
            with cliente_con(fuente.handler) as cliente:
                barrer(conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10)

        por_dia = {e["ventana"]: e for e in eventos.de("barrido.dia")}
        assert list(por_dia) == [d.isoformat() for d in CUATRO_DIAS]
        malo = por_dia["2026-01-31"]
        assert malo["level"] == "WARNING"
        assert malo["accion"] == conteos.ACCION_FALLO
        assert "ConnectError" in malo["error"]
        assert [e["level"] for v, e in por_dia.items() if v != "2026-01-31"] == ["INFO"] * 3

        (rango,) = eventos.de("barrido.rango")
        assert rango["level"] == "WARNING"
        assert rango["fallos"] == 1
        assert rango["ventanas_con_fallo"] == ["2026-01-31"]
        assert rango["completitud"]["completo"] is False


class TestMotivosDeSalida:
    """Por qué el CLI no puede salir con 0. Se prueba aparte del `_main`
    entero porque es la decisión, y una decisión con seis ramas necesita
    que las seis tengan población.

    *(Decía "cuatro ramas" desde la tarea 2, cuando eran cuatro.)*

    **Y población en la ENTRADA no es población en la SALIDA, que es la
    instancia 48 del defecto de la casa.** Hasta la ronda A de arreglos,
    `test_un_dia_sin_respaldo_en_l0_da_motivo` buscaba `"2026-02-02"` en la
    salida y esa fecha es **también el `hasta` del resumen de abajo**: con
    la rama `sin_respaldo_en_l0` borrada entera dispara la guarda de
    cierre, que imprime `[desde, hasta]`, y la aserción se satisfacía con
    el extremo del rango. La tanda completa seguía en `1499 passed`.

    Dos instrumentos, y hacen falta los dos:

    1. **`DIA_INTERIOR`**, que no es ni `desde` ni `hasta`, así que ningún
       motivo que sólo imprima los extremos del rango puede nombrarlo;
    2. **la firma del motivo** (`barrido.MOTIVO_SIN_RESPALDO`,
       `"fallaron"`, `"constan fallidos en el libro"`), porque el día
       nombrado dice *cuál* y no *por qué*, y sobre un rango de un día
       todos los motivos nombran el día.

    Hoy `_main` solo mira `resumen["fallos"]`: un rango incompleto sin
    ningún fallo sale con 0, que es el parte de salud sobre un año que
    nadie ha mirado."""

    #: Un día **estrictamente dentro** del rango del resumen de abajo
    #: (`[2026-01-30, 2026-02-02]`): ni `desde` ni `hasta`. Es lo que hace
    #: que "el motivo nombra el día" no se pueda satisfacer imprimiendo un
    #: extremo del rango. Su control está en
    #: `test_la_guarda_de_cierre_no_puede_nombrar_un_dia_interior`.
    DIA_INTERIOR = "2026-02-01"

    @staticmethod
    def _resumen(**cambios) -> dict:
        completitud: dict[str, object] = {
            "desde": "2026-01-30",
            "hasta": "2026-02-02",
            "dias_pedidos": 4,
            "cubiertos": 4,
            "vacios": 0,
            "fallidos": 0,
            "nunca_intentados": 0,
            "sin_respaldo_en_l0": 0,
            "ventanas_fallidas": [],
            "ventanas_sin_respaldo_en_l0": [],
            "tramos_nunca_intentados": [],
            "completo": True,
        }
        base: dict[str, object] = {
            "dias": 4,
            "dias_pedidos": 4,
            "fallos": 0,
            "ventanas_con_fallo": [],
            "completitud": completitud,
        }
        completitud.update(cambios.pop("completitud", {}))
        base.update(cambios)
        return base

    def test_un_barrido_limpio_no_da_ningun_motivo(self):
        """Control positivo. Sin él, un `_motivos_de_salida` que devolviera
        siempre algo pasaría todos los tests de abajo."""
        assert barrido._motivos_de_salida(self._resumen()) == []

    def test_un_dia_fallido_da_motivo(self):
        """**Dos motivos, no uno**, y ahí está la población que distingue
        la primera rama de la cuarta. Un día que falla en esta invocación
        queda anotado en el libro en la misma vuelta, así que sale por las
        dos: `fallos` dice qué rompió ESTA corrida y `completitud`
        ["fallidos"] qué consta roto en el libro.

        Con `any("2026-01-31" in m)` a secas, la cuarta rama satisfacía la
        aserción sola y la primera se podía borrar entera con la tanda en
        `1499 passed`. El par con
        `test_un_fallo_heredado_de_otra_pasada_da_motivo` --que da UNO-- es
        lo que fija que la primera rama dispara exactamente cuando
        `fallos` no es cero."""
        motivos = barrido._motivos_de_salida(
            self._resumen(
                fallos=1,
                ventanas_con_fallo=["2026-01-31"],
                completitud={
                    "cubiertos": 3,
                    "fallidos": 1,
                    "ventanas_fallidas": ["2026-01-31"],
                    "completo": False,
                },
            )
        )

        assert len(motivos) == 2, motivos
        de_la_invocacion = [m for m in motivos if "días fallaron" in m]
        del_libro = [m for m in motivos if "constan fallidos en el libro" in m]
        assert len(de_la_invocacion) == 1, motivos
        assert len(del_libro) == 1, motivos
        assert "2026-01-31" in de_la_invocacion[0]
        assert "2026-01-31" in del_libro[0]

    def test_un_rango_incompleto_sin_ningun_fallo_da_motivo(self):
        """El corazón de la tarea: `fallos` en cero y el rango a medias.
        Es lo que hoy sale con código 0."""
        motivos = barrido._motivos_de_salida(
            self._resumen(
                dias=165,
                dias_pedidos=165,
                completitud={
                    "desde": "2025-01-01",
                    "hasta": "2025-12-31",
                    "dias_pedidos": 365,
                    "cubiertos": 165,
                    "nunca_intentados": 200,
                    "tramos_nunca_intentados": [("2025-01-01", "2025-07-19")],
                    "completo": False,
                },
            )
        )

        assert motivos != []
        assert any("200" in m and "365" in m for m in motivos)

    def test_un_dia_sin_respaldo_en_l0_da_motivo(self):
        """**Instancia 48 del defecto de la casa, cerrada.** El día era
        `"2026-02-02"`, que es el `hasta` del resumen compartido; con la
        rama borrada entera disparaba la guarda de cierre --que imprime
        `[desde, hasta]`-- y `any("2026-02-02" in m)` seguía pasando.

        Qué otra cosa podría satisfacer las aserciones de abajo, dicho en
        voz alta:

        * `DIA_INTERIOR in motivo` la satisfaría cualquier motivo que
          imprimiera la lista de días del rango, o un rango cuyo extremo
          fuera ese día. Lo primero no lo hace ninguna de las seis ramas
          (la guarda de cierre imprime los dos extremos y dos conteos, y
          eso está fijado por
          `test_la_guarda_de_cierre_no_puede_nombrar_un_dia_interior`);
          lo segundo es imposible por construcción, porque el día está
          estrictamente dentro de `[desde, hasta]`.
        * `MOTIVO_SIN_RESPALDO in motivo` la satisfaría otra rama que
          copiase la frase. Ninguna la copia, y por eso la frase vive en
          una constante del módulo en vez de en cinco literales.
        * `len(motivos) == 1` cierra el hueco que queda entre las dos: que
          el día y la frase salieran en motivos distintos.

        Las tres a la vez sólo las satisface la rama que se está
        vigilando."""
        motivos = barrido._motivos_de_salida(
            self._resumen(
                completitud={
                    "cubiertos": 3,
                    "sin_respaldo_en_l0": 1,
                    "ventanas_sin_respaldo_en_l0": [self.DIA_INTERIOR],
                    "completo": False,
                }
            )
        )

        assert len(motivos) == 1, motivos
        (motivo,) = motivos
        assert self.DIA_INTERIOR in motivo, motivo
        assert barrido.MOTIVO_SIN_RESPALDO in motivo, motivo
        # Restricción 5: la cifra con su denominador, no "1" a secas.
        assert "1 de los 4 días" in motivo, motivo

    def test_un_fallo_heredado_de_otra_pasada_da_motivo(self):
        """`fallos` cuenta lo que falló ESTA invocación; el rango incluye
        además los días que dejó fallidos una pasada anterior y ésta no ha
        vuelto a tocar. El rango sigue sin estar completo por su culpa."""
        motivos = barrido._motivos_de_salida(
            self._resumen(
                fallos=0,
                ventanas_con_fallo=[],
                completitud={
                    "cubiertos": 3,
                    "fallidos": 1,
                    "ventanas_fallidas": ["2026-01-15"],
                    "completo": False,
                },
            )
        )

        assert len(motivos) == 1, motivos
        (motivo,) = motivos
        # UNO, y ésa es la mitad que le da dientes a la primera rama: con
        # `fallos == 0` no puede haber motivo de invocación. El par con
        # `test_un_dia_fallido_da_motivo` --que da DOS-- fija que la
        # primera rama dispara exactamente cuando `fallos` no es cero.
        assert "constan fallidos en el libro" in motivo, motivo
        assert "2026-01-15" in motivo, motivo

    def test_un_rango_incompleto_sin_ninguna_rama_conocida_da_motivo(self):
        """La guarda de cierre. Que `completo` sea falso y no haya ni un
        motivo es un código de salida cero sobre un rango que la consulta
        acaba de declarar incompleto -- el defecto entero de vuelta por la
        puerta de atrás. Hoy no se puede provocar con las cinco ramas de
        `completitud_del_rango`; este test le da población para que una
        rama nueva no se cuele en silencio."""
        motivos = barrido._motivos_de_salida(
            self._resumen(completitud={"completo": False})
        )

        assert motivos != []

    def test_la_guarda_de_cierre_no_puede_nombrar_un_dia_interior(self):
        """**El control que le da dientes a
        `test_un_dia_sin_respaldo_en_l0_da_motivo`**, y sin él aquella
        prueba sería otra vez una coincidencia de cadenas: lo único que la
        guarda de cierre nombra son los DOS EXTREMOS del rango y dos
        conteos. Un día interior no puede salir de aquí -- así que si
        aparece en la salida, sólo puede haberlo puesto la rama que lo
        cuenta.

        Es el mismo caso que el test de arriba, mirado por el otro lado:
        aquél mide que la rama nombra el día, éste que el motivo genérico
        no puede. La instancia 48 existía exactamente porque faltaba éste:
        nadie había comprobado qué imprime la guarda de cierre, y resultó
        imprimir una cadena que las dos aserciones aceptaban."""
        motivos = barrido._motivos_de_salida(
            self._resumen(completitud={"completo": False})
        )

        assert len(motivos) == 1, motivos
        (motivo,) = motivos
        assert self.DIA_INTERIOR not in motivo, motivo
        assert barrido.MOTIVO_SIN_RESPALDO not in motivo, motivo
        # Lo que sí nombra, y es todo lo que nombra: los dos extremos.
        assert "2026-01-30" in motivo and "2026-02-02" in motivo, motivo

    def test_recorrer_menos_dias_de_los_pedidos_da_motivo(self):
        """El bucle que no cubre su propio rango. No puede pasar hoy --no
        lo alcanza ninguno de los dos llamantes-- y por eso mismo hace
        falta la guarda: si algún día pasa, tiene que ser ruidosa en vez de
        salir en verde con un denominador más pequeño.

        La aserción era `any("3" in m and "4" in m)`, y dos dígitos sueltos
        los produce cualquier fecha del resumen. Ahora se exige la cifra
        con su denominador en la misma frase, que es lo que la restricción
        5 publica."""
        motivos = barrido._motivos_de_salida(
            self._resumen(dias=3, dias_pedidos=4)
        )

        assert len(motivos) == 1, motivos
        assert "recorrió 3 días de los 4" in motivos[0], motivos


@pytest.mark.db
class TestCLICompletitud:
    """El modo que el backfill de un año necesitaba y no existía: preguntar
    por la completitud de un rango **sin barrerlo**.

    Es lo que cierra el escenario del mapa de costuras: el backfill muere
    en el día 200, se relanza como `2025-07-20 2025-12-31`, el segundo
    proceso sale con 0 -- y hasta ahora no había ningún artefacto que
    dijera que los otros 200 días del año no se han mirado nunca.

    Que el modo no le pide nada a la fuente vive desde la Decisión B
    (2026-10-14) sólo en el escenario «The completitud mode asks the fuente
    for nothing at all» de
    unidad-6-el-rango-sabe-que-dias-no-se-intentaron.feature, que hace
    explotar todo socket y el cliente HTTP en vez de contar las peticiones
    de una fuente falsa."""

    def test_ve_los_dias_que_el_barrido_relanzado_no_tocó(
        self, conn, monkeypatch, capsys
    ):
        """El escenario entero, en pequeño: se barren los dos últimos días
        de un rango de cinco y se pregunta por los cinco."""
        barridos = [date(2025, 3, 4), date(2025, 3, 5)]
        with cliente_con(fuente_con(barridos).handler) as cliente:
            barrer(
                conn, cliente, desde=barridos[0], hasta=barridos[1], page_size=10
            )

        _preparar_cli(
            monkeypatch, conn, FuenteFalsa(), "2025-03-01", "2025-03-05", completitud=True
        )
        monkeypatch.setattr(
            "sys.argv", ["barrido", "--completitud", "2025-03-01", "2025-03-05"]
        )

        with pytest.raises(SystemExit) as excinfo:
            barrido._main()

        assert excinfo.value.code != 0
        salida = capsys.readouterr().out
        assert "2025-03-01" in salida and "2025-03-03" in salida

    def test_sale_con_cero_cuando_el_rango_esta_completo(
        self, conn, monkeypatch
    ):
        """Control positivo: el modo tiene que poder decir que sí."""
        with cliente_con(fuente_con(CUATRO_DIAS).handler) as cliente:
            barrer(conn, cliente, desde=ENERO_30, hasta=FEBRERO_2, page_size=10)

        _preparar_cli(
            monkeypatch, conn, FuenteFalsa(), "2026-01-30", "2026-02-02", completitud=True
        )
        monkeypatch.setattr(
            "sys.argv", ["barrido", "--completitud", "2026-01-30", "2026-02-02"]
        )

        barrido._main()  # no lanza SystemExit: el código de salida es 0


def _migraciones_recortadas(tmp_path, numeros) -> Path:
    """Una copia de `migraciones/` con **sólo** los ficheros cuyos cuatro
    primeros caracteres estén en `numeros`.

    Copia byte a byte, y eso es lo que la hace utilizable: `aplicar`
    guarda el checksum del fichero entero, así que una copia que no
    coincidiera al byte dejaría esa migración "alterada" en cuanto algo
    volviera a mirar el directorio real.

    Comprueba que encontró exactamente los números pedidos. Sin esa
    comprobación, renumerar o renombrar una migración dejaría estos tests
    aplicando menos esquema del que creen y pasando por otro motivo --
    una base a la que le falta `conteos_dia` también hace que el modo de
    completitud se niegue, y lo haría por la razón equivocada."""
    directorio = tmp_path / "migraciones_recortadas"
    directorio.mkdir()
    for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
        if fichero.name[:4] in numeros:
            shutil.copyfile(fichero, directorio / fichero.name)
    encontrados = {f.name[:4] for f in directorio.glob("*.sql")}
    if encontrados != set(numeros):
        raise AssertionError(
            f"se pidieron las migraciones {sorted(set(numeros))} y en "
            f"{DIRECTORIO_POR_DEFECTO} sólo están {sorted(encontrados)}"
        )
    return directorio


#: Los números de migración que la base persistente tiene aplicados hoy
#: (`_estado-bd.md`): 0001..0006. `0007` y `0008` no se han aplicado
#: nunca a ninguna base, y mientras siga así son editables.
HASTA_0006 = ("0001", "0002", "0003", "0004", "0005", "0006")


def _versiones_aplicadas(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT version FROM migracion ORDER BY version")
        return [fila[0] for fila in cur.fetchall()]


def _tablas_de(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        )
        return {fila[0] for fila in cur.fetchall()}


@pytest.mark.db
class TestCompletitudEsDeSoloLectura:
    """`--completitud` contesta **sin escribir nada**, y en particular sin
    aplicar migraciones.

    El defecto que estos tests convierten en rojo (candidato #44): el modo
    se anunciaba como "contesta por el año sin barrer nada y con cero
    peticiones a BDNS" -- las dos cosas ciertas -- mientras `_main`
    llamaba a `aplicar(conn, DIRECTORIO_POR_DEFECTO)` **antes** de mirar
    qué modo era. Sobre la base persistente, que tiene aplicadas 0001..0006
    y nada más, preguntar por la completitud de 2025 habría aplicado `0007`
    y `0008` y congelado sus checksums -- fichero entero, comentarios
    incluidos -- para siempre, que es la acción más irreversible del
    proyecto y justo lo que las decisiones O6-1 y O6-2 reservan al
    propietario. La seguridad anunciada era cierta y tapaba lo otro."""

    def test_no_aplica_las_migraciones_pendientes(
        self, conexion_bd, tmp_path, monkeypatch, capsys
    ):
        """La base en la forma exacta de la persistente: 0001..0006
        aplicadas, 0007 y 0008 pendientes, y **escribible**, como lo es la de
        verdad. Preguntar por la completitud de 2025 tiene que dejarla igual.

        Se quitó con la Decisión B y volvió el mismo día (revisión adversaria,
        2026-10-15): con `_main` llamando a `aplicar` en el modo completitud y
        tragándose `ReadOnlySqlTransaction`, el test de la sesión `READ ONLY`
        de abajo sigue verde -- allí PostgreSQL se niega y el código se lo
        calla -- y la tanda entera también, mientras sobre una base escribible
        el modo migra. Los dos se necesitan: éste ve la migración que de
        verdad ocurre, aquél la escritura que se deshace antes de terminar."""
        aplicar(conexion_bd, _migraciones_recortadas(tmp_path, HASTA_0006))
        antes = _versiones_aplicadas(conexion_bd)
        assert len(antes) == len(HASTA_0006), antes

        _preparar_cli(
            monkeypatch, conexion_bd, FuenteFalsa(), "2025-01-01", "2025-12-31", completitud=True
        )
        monkeypatch.setattr(
            "sys.argv", ["barrido", "--completitud", "2025-01-01", "2025-12-31"]
        )

        with pytest.raises(SystemExit):
            barrido._main()

        conexion_bd.rollback()
        assert _versiones_aplicadas(conexion_bd) == antes
        # Control positivo: el modo llegó a contestar. Sin esto, un modo
        # que abortara antes de leer nada pasaría este test dejando la
        # tabla `migracion` intacta -- verde por no haber hecho nada.
        salida = capsys.readouterr().out
        assert any(
            "NUNCA INTENTADOS" in linea and "365 de 365" in linea
            for linea in salida.splitlines()
        ), salida

    def test_contesta_igual_sobre_una_sesion_que_no_admite_escrituras(
        self, conexion_bd, tmp_path, monkeypatch, capsys
    ):
        """El instrumento que vigila la propiedad entera y no una de sus
        consecuencias: la sesión se pone en `READ ONLY` y es PostgreSQL
        quien se niega. Cualquier escritura -- una migración, un `CREATE
        TABLE`, un `INSERT` -- aborta con error en vez de pasar
        desapercibida, y el modo tiene que contestar igual de bien.

        Con `test_no_aplica_las_migraciones_pendientes`, de arriba, es lo que
        queda de la base a medias desde la Decisión B (2026-10-14): una
        escritura que se deshace antes de terminar deja aquél en verde y éste
        en rojo; una migración que el código aplica tragándose el
        `ReadOnlySqlTransaction`, al revés. De aquel escenario vienen las dos últimas
        aserciones: «365» sale en casi cada línea del parte, así que lo que
        dice que el modo **contestó** sobre la base a medias es la línea de
        los nunca intentados y el `completo: False`, y cada una se vio en
        rojo cambiando sólo esa línea del parte."""
        aplicar(conexion_bd, _migraciones_recortadas(tmp_path, HASTA_0006))
        conexion_bd.rollback()
        conexion_bd.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        conexion_bd.commit()

        _preparar_cli(
            monkeypatch, conexion_bd, FuenteFalsa(), "2025-01-01", "2025-12-31", completitud=True
        )
        monkeypatch.setattr(
            "sys.argv", ["barrido", "--completitud", "2025-01-01", "2025-12-31"]
        )

        codigo = None
        try:
            barrido._main()
        except SystemExit as salida:
            codigo = salida.code
        except Exception as exc:  # el fallo ES el hallazgo
            pytest.fail(
                f"--completitud intentó escribir en una sesión de sólo "
                f"lectura: {exc!r}"
            )

        assert codigo is not None and codigo != 0
        impreso = capsys.readouterr().out
        assert "365" in impreso
        nunca = [linea for linea in impreso.splitlines() if "NUNCA INTENTADOS" in linea]
        assert len(nunca) == 1 and "365 de 365" in nunca[0], impreso
        assert "completo: False" in impreso, impreso

    def test_sin_el_libro_lo_dice_y_no_lo_fabrica(
        self, conexion_bd, monkeypatch
    ):
        """Base virgen: no hay `conteos_dia` que leer. El modo tiene que
        **decirlo y salir distinto de cero**, no crear el esquema para
        poder contestar que no hay nada."""
        _preparar_cli(
            monkeypatch, conexion_bd, FuenteFalsa(), "2025-01-01", "2025-12-31", completitud=True
        )
        monkeypatch.setattr(
            "sys.argv", ["barrido", "--completitud", "2025-01-01", "2025-12-31"]
        )

        with pytest.raises(SystemExit) as excinfo:
            barrido._main()

        assert excinfo.value.code != 0
        assert "conteos_dia" in str(excinfo.value.code)
        conexion_bd.rollback()
        assert _tablas_de(conexion_bd) == set()

    def test_exige_l0_aunque_el_libro_este_vacio(
        self, conexion_bd, tmp_path, monkeypatch
    ):
        """La rama a la que no llega población, con población.

        `completitud_del_rango` sólo le pregunta a L0 por los días que el
        libro da por traídos, así que sobre un libro vacío no toca
        `l0_paginas` ni una vez. Una comprobación que sólo mirase
        `conteos_dia` pasaría aquí y el modo se caería más tarde, sobre
        una base con datos, con un `UndefinedTable` crudo: la comprobación
        tiene que ser de lo que el modo PUEDE necesitar, no de lo que
        necesita en el caso que se dé hoy."""
        aplicar(conexion_bd, _migraciones_recortadas(tmp_path, ("0001", "0006")))

        _preparar_cli(
            monkeypatch, conexion_bd, FuenteFalsa(), "2025-01-01", "2025-12-31", completitud=True
        )
        monkeypatch.setattr(
            "sys.argv", ["barrido", "--completitud", "2025-01-01", "2025-12-31"]
        )

        with pytest.raises(SystemExit) as excinfo:
            barrido._main()

        assert excinfo.value.code != 0
        assert "l0_paginas" in str(excinfo.value.code)
