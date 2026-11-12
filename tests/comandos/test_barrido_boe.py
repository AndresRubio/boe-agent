"""Tests del barrido del BOE (unidad 9): un rango de días, una fila de libro
por día, y un código de salida que describe el RANGO y no el bucle.

Todo se comprueba contra **efectos observables** -- filas de
`observaciones_boe` leídas de la base, peticiones contadas una a una en el
transporte falso, la salida que lee el operador -- y nunca contra el resumen
que devuelve la propia función bajo prueba: un criterio que lee el valor que
está comprobando es el defecto de este proyecto en forma de criterio.

**No sale ni un socket**: todo va por `httpx.MockTransport`, como
`tests/comandos/test_recogida_boe.py`.

El calendario es el de **enero de 2025**, que es el mes medido (31
peticiones en vivo el 2026-09-17): el día 1 es el miércoles que publicó
edición sin sección 5A, el 4 es sábado --y los sábados publican, derivado
del contador de ediciones-- y el 5 es el primero de los cuatro domingos.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date

import httpx
import pytest

from tests.apoyo.conexiones import ConexionQueNoSeCierra, abrir_sin_cerrojo, no_abre
from tests.apoyo.registro import capturado

from boe_agent.comandos import barrido, barrido_boe, recogida_boe
from boe_agent.db import observaciones_boe as obs
from boe_agent.fuentes import boe
from boe_agent.red.cliente import PARADA_POR_BLOQUEO, Cliente

pytestmark = pytest.mark.db

ANUNCIO = '<?xml version="1.0"?><documento><metadatos/></documento>'

#: El miércoles medido que publica edición y no trae 5A.
EL_1 = date(2025, 1, 1)
EL_2 = date(2025, 1, 2)
EL_3 = date(2025, 1, 3)
#: Sábado. Los sábados publican: diez de ellos caben en la ventana hasta el
#: 2025-03-12 y su sumario declara la edición 61, no la 51.
EL_4 = date(2025, 1, 4)
#: Domingo, el primero de los cuatro de enero de 2025.
EL_5 = date(2025, 1, 5)


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0011)."""
    return conexion_migrada


def _ids(dia: date, cuantos: int) -> list[str]:
    """Identificadores de anuncio distintos por día.

    El año va dentro del identificador porque
    `l0_documentos_anio_concuerda_con_ventana` lo exige: un anuncio traído a
    la ventana equivocada tiene que rebotar en la base, no colarse."""
    return [f"BOE-B-2025-{dia.strftime('%m%d')}{i}" for i in range(1, cuantos + 1)]


def _sumario_id(dia: date) -> str:
    """`BOE-S-2025-N`, con N el día del año menos los domingos transcurridos.

    Es la hipótesis del contador de ediciones, que reproduce tres de los
    cuatro anclajes que este proyecto tiene y falla en el cuarto por +1
    (2025-08-15). Aquí sólo hace falta que sea estable y bien formado: la
    secuencia **no** se comprueba (D9-2, sin construir)."""
    dia_del_anio = dia.timetuple().tm_yday
    domingos = sum(
        1 for n in range(dia_del_anio)
        if (date(dia.year, 1, 1).toordinal() + n) % 7 == 6
    )
    return f"BOE-S-{dia.year}-{dia_del_anio - domingos}"


class BoeFalso:
    """El BOE de mentira que ve el barrido: varios días a la vez.

    `tests/comandos/test_recogida_boe.py` sirve un día y no distingue uno de
    otro, así que no vale para un rango: no podría delatar que se pidió el
    día equivocado ni contar lo que costó el segundo pase. Éste elige la
    respuesta según la fecha que de verdad viajó en la URL y **apunta cada
    petición**, que es como se cuenta la factura que este proyecto le pasa a
    un servicio público sin preguntarle al código bajo prueba cuántas cree
    que hizo.

    Un día no configurado contesta 404, que entre semana es una anomalía y en
    domingo es la ausencia esperada. Es deliberado: el calendario tiene que
    poder equivocarse en el test igual que se equivocaría en vivo.
    """

    def __init__(self) -> None:
        self._dias: dict[str, dict] = {}
        #: Cada petición, en orden: `sumario:AAAA-MM-DD` o el identificador
        #: del anuncio. Identificadores y no URLs, para que el aserto diga
        #: **qué** se pidió y no cuántas veces se pidió algo.
        self.peticiones: list[str] = []

    def publica(self, dia: date, cuantos: int, *, fallan: tuple[str, ...] = ()) -> None:
        self._dias[dia.isoformat()] = {
            "tipo": "5a", "ids": _ids(dia, cuantos), "fallan": set(fallan)
        }

    def sin_5a(self, dia: date) -> None:
        self._dias[dia.isoformat()] = {"tipo": "sin_5a"}

    def sin_edicion(self, dia: date) -> None:
        self._dias[dia.isoformat()] = {"tipo": "404"}

    def ilegible(self, dia: date) -> None:
        """Una 5A que existe y no rinde ni un identificador: una forma que no
        conocemos, no un día tranquilo."""
        self._dias[dia.isoformat()] = {"tipo": "ilegible"}

    def corte_de_red(self, dia: date) -> None:
        self._dias[dia.isoformat()] = {"tipo": "transporte"}

    def bloqueado(self, dia: date) -> None:
        """El WAF contesta el sumario de `dia` con su página de bloqueo: HTML
        con status 200 (diseño T1 §2.1)."""
        self._dias[dia.isoformat()] = {"tipo": "bloqueo"}

    def no_es_json(self, dia: date) -> None:
        """El sumario de `dia` llega con 200 y un cuerpo que no es JSON ni
        HTML (RV-1, diseño T1 §2.5)."""
        self._dias[dia.isoformat()] = {"tipo": "no_es_json"}

    def ids_de(self, dia: date) -> list[str]:
        return list(self._dias[dia.isoformat()]["ids"])

    @property
    def sumarios_pedidos(self) -> list[str]:
        return [p.split(":", 1)[1] for p in self.peticiones if p.startswith("sumario:")]

    @property
    def anuncios_pedidos(self) -> list[str]:
        return [p for p in self.peticiones if not p.startswith("sumario:")]

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/sumario/" in url:
            compacta = url.rsplit("/", 1)[-1]
            ventana = f"{compacta[:4]}-{compacta[4:6]}-{compacta[6:8]}"
            self.peticiones.append(f"sumario:{ventana}")
            dia = self._dias.get(ventana, {"tipo": "404"})
            if dia["tipo"] == "404":
                return httpx.Response(404, content=b"<response/>")
            if dia["tipo"] == "transporte":
                # Un corte de red: no es `ErrorIngesta`, y `Cliente` lo
                # relanza crudo cuando se le acaban los reintentos.
                raise httpx.ConnectError("")
            if dia["tipo"] == "bloqueo":
                return httpx.Response(200, content=b"<html>Pagina Rechazada</html>")
            if dia["tipo"] == "no_es_json":
                return httpx.Response(200, content=b"<<<")
            if dia["tipo"] == "sin_5a":
                return httpx.Response(200, content=_sumario_sin_5a(ventana).encode())
            if dia["tipo"] == "ilegible":
                return httpx.Response(200, content=_sumario_con_5a_vacia(ventana).encode())
            return httpx.Response(
                200, content=_sumario_json(ventana, dia["ids"]).encode()
            )
        identificador = url.rsplit("id=", 1)[-1]
        self.peticiones.append(identificador)
        for dia in self._dias.values():
            if identificador in dia.get("fallan", ()):
                return httpx.Response(404, content=b"<response/>")
        return httpx.Response(200, content=ANUNCIO.encode())


def _sumario_json(ventana: str, ids) -> str:
    dia = date.fromisoformat(ventana)
    return json.dumps({"data": {"sumario": {"metadatos": {}, "diario": [{
        "sumario_diario": {"identificador": _sumario_id(dia)},
        "seccion": [{"codigo": "5A", "departamento": [
            {"item": [{"identificador": i, "titulo": "t"} for i in ids]}]}],
    }]}}})


def _sumario_sin_5a(ventana: str) -> str:
    """El 2025-01-01 tal y como se midió: secciones `1`, `2A`, `2B` y `3`."""
    dia = date.fromisoformat(ventana)
    return json.dumps({"data": {"sumario": {"metadatos": {}, "diario": [{
        "sumario_diario": {"identificador": _sumario_id(dia)},
        "seccion": [
            {"codigo": c, "departamento": [{"item": {"identificador": f"BOE-A-2025-{n}"}}]}
            for n, c in enumerate(("1", "2A", "2B", "3"), start=1)
        ],
    }]}}})


def _sumario_con_5a_vacia(ventana: str) -> str:
    dia = date.fromisoformat(ventana)
    return json.dumps({"data": {"sumario": {"metadatos": {}, "diario": [{
        "sumario_diario": {"identificador": _sumario_id(dia)},
        "seccion": [{"codigo": "5A", "departamento": []}],
    }]}}})


def _cliente(handler) -> Cliente:
    """Un Cliente sin pausa, con el transporte simulado que se le pase.

    `Cliente(pausa=0.0)` sin transporte levanta: un cliente que va a la
    fuente real no puede bajarse el ritmo."""
    return Cliente(transport=httpx.MockTransport(handler), reintentos=1)


def _filas(conn) -> list[tuple]:
    """Todas las observaciones del libro, en orden de escritura."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ventana, desenlace, sumario_id, declarados, almacenados,"
            " error FROM observaciones_boe ORDER BY id"
        )
        return cur.fetchall()


def _desenlaces(conn) -> dict[str, str]:
    return {f[0]: f[1] for f in _filas(conn)}


def _barrer(conn, fuente: BoeFalso, desde: date, hasta: date, **kw) -> dict:
    with _cliente(fuente.handler) as cliente:
        return barrido_boe.barrer(conn, cliente, desde=desde, hasta=hasta, **kw)


def _mes(fuente: BoeFalso) -> BoeFalso:
    """Los cinco primeros días de enero de 2025, cada uno de un tipo.

    El 1 publicó sin 5A (medido), el 2 y el 3 publicaron con anuncios, el 4
    es sábado y publica, el 5 es domingo y no."""
    fuente.sin_5a(EL_1)
    fuente.publica(EL_2, 2)
    fuente.publica(EL_3, 1)
    fuente.publica(EL_4, 1)
    fuente.sin_edicion(EL_5)
    return fuente


# ---------------------------------------------------------------- requisito 1


class TestElRangoLoDecideLaAritmeticaDeFechas:
    """`dias_del_rango` se **reutiliza**, no se reinventa."""

    def test_es_literalmente_la_funcion_del_barrido_de_bdns(self):
        """Dos guardas del mismo error divergen; ésta es una sola.

        La comprobación es de identidad y no de comportamiento a propósito:
        una copia con el mismo comportamiento pasaría cualquier test de
        comportamiento el día que se escribiera, y el problema de una copia
        no es el día que se escribe."""
        assert barrido_boe.dias_del_rango is barrido.dias_del_rango

    def test_un_rango_invertido_se_rechaza_sin_pedir_nada(self, conn):
        """Un barrido de cero días informaría "0 días, 0 fallos": un parte de
        salud sobre un rango que nadie ha mirado."""
        fuente = BoeFalso()
        with pytest.raises(ValueError, match="al revés"):
            _barrer(conn, fuente, EL_3, EL_2)
        assert fuente.peticiones == []
        assert _filas(conn) == []

    def test_el_rango_cruza_el_fin_de_un_mes_de_31_dias(self, conn):
        """Aritmética de `date`, nunca de cadenas: el 31 de enero y el 1 de
        febrero son contiguos y sus dos cadenas no se parecen en nada."""
        fuente = BoeFalso()
        for dia in (date(2025, 1, 30), date(2025, 1, 31), date(2025, 2, 1)):
            fuente.publica(dia, 1)
        _barrer(conn, fuente, date(2025, 1, 30), date(2025, 2, 1))
        assert fuente.sumarios_pedidos == ["2025-01-30", "2025-01-31", "2025-02-01"]


# ---------------------------------------------------------------- requisito 2


class TestUnDiaQueFallaNoAbortaElBarrido:
    """Y el conjunto de lo que se puede tragar es **estrecho y nombrado**."""

    def test_un_corte_de_red_deja_un_fallo_y_el_mes_sigue(self, conn):
        """Dos segundos de red caída no pueden costar 30 días sin barrer.

        `httpx.TransportError` no es `ErrorIngesta`: `Cliente` lo reintenta y
        lo relanza crudo, así que sin nombrarlo aquí subiría entero."""
        fuente = _mes(BoeFalso())
        fuente.corte_de_red(EL_3)

        resumen = _barrer(conn, fuente, EL_1, EL_5)

        desenlaces = _desenlaces(conn)
        assert desenlaces["2025-01-03"] == obs.DESENLACE_FALLO
        # Los días de después del fallo se barrieron igual: es lo que
        # distingue "se anota y se sigue" de "se cae".
        assert desenlaces["2025-01-04"] == obs.DESENLACE_COMPLETO
        assert desenlaces["2025-01-05"] == obs.DESENLACE_SIN_EDICION
        assert resumen["dias"] == 5 and resumen["fallos"] == 1

    def test_el_diagnostico_lleva_el_tipo_ademas_del_mensaje(self, conn):
        """`ConnectError('')` existe: una fila que sólo dijera `''` no sirve
        para decidir nada -- y `observaciones_boe_error_no_vacio` ni siquiera
        la aceptaría."""
        fuente = _mes(BoeFalso())
        fuente.corte_de_red(EL_3)
        _barrer(conn, fuente, EL_1, EL_5)

        error = {f[0]: f[5] for f in _filas(conn)}["2025-01-03"]
        assert error.startswith("ConnectError")

    def test_un_keyerror_sube_crudo_y_para_el_barrido(self, conn, monkeypatch):
        """Un bug tragado por el `except` de un orquestador es un día saltado
        con parte de salud."""
        fuente = _mes(BoeFalso())
        de_verdad = recogida_boe.recoger_dia

        def explota(conn_, cliente, dia, **kw):
            if dia == EL_2:
                raise KeyError("una clave que nadie previó")
            return de_verdad(conn_, cliente, dia, **kw)

        monkeypatch.setattr(recogida_boe, "recoger_dia", explota)
        with pytest.raises(KeyError):
            _barrer(conn, fuente, EL_1, EL_5)

        # Lo anotado antes del bug sigue anotado: cada día confirma lo suyo.
        assert list(_desenlaces(conn)) == ["2025-01-01"]

    def test_un_sumario_ilegible_aborta_el_rango_y_no_se_anota(self, conn):
        """D9-5. Un mes que lo encuentra veinte días ha encontrado un cambio
        de esquema, no veinte días malos -- y los 31 sumarios de enero de 2025
        en vivo no produjeron ni uno, así que no es un suceso rutinario del
        que haya que poder informar sin parar."""
        fuente = _mes(BoeFalso())
        fuente.ilegible(EL_3)

        with pytest.raises(boe.SumarioIlegible):
            _barrer(conn, fuente, EL_1, EL_5)

        # Ni fila del día que lo encontró, ni días posteriores barridos.
        assert list(_desenlaces(conn)) == ["2025-01-01", "2025-01-02"]
        assert fuente.sumarios_pedidos == ["2025-01-01", "2025-01-02", "2025-01-03"]

class TestUnClienteParadoParaElBarrido:
    """Diseño T1 §2.1: tras anotar el día en que el cliente se paró, el
    barrido sale del bucle, y `motivos_de_salida` dice hasta dónde llegó."""

    def test_un_bloqueo_en_el_dia_2_de_3_deja_dos_filas_y_no_pide_el_3(self, conn):
        fuente = BoeFalso()
        fuente.publica(EL_2, 1)
        fuente.bloqueado(EL_3)
        fuente.publica(EL_4, 1)

        with _cliente(fuente.handler) as cliente:
            resumen = barrido_boe.barrer(conn, cliente, desde=EL_2, hasta=EL_4)
            assert cliente.parada is not None
            assert cliente.parada.motivo == PARADA_POR_BLOQUEO

        assert [f[0] for f in _filas(conn)] == ["2025-01-02", "2025-01-03"]
        assert _desenlaces(conn)["2025-01-03"] == obs.DESENLACE_FALLO
        assert fuente.sumarios_pedidos == ["2025-01-02", "2025-01-03"]
        assert (
            "el barrido recorrió 2 días de los 3 del rango pedido"
            in barrido_boe.motivos_de_salida(resumen)
        )


# ---------------------------------------------------------------- requisito 3


class TestUnaFilaPorDiaYPorPasada:
    def test_cada_dia_del_rango_deja_exactamente_una_fila(self, conn):
        _barrer(conn, _mes(BoeFalso()), EL_1, EL_5)
        ventanas = [f[0] for f in _filas(conn)]
        assert ventanas == [
            "2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04", "2025-01-05"
        ]

    def test_una_segunda_pasada_identica_no_escribe_ni_una_fila(self, conn):
        """Sin la idempotencia de `registrar_observacion`, un mes re-barrido
        cinco veces tendría 155 filas describiendo 31 hechos."""
        fuente = _mes(BoeFalso())
        _barrer(conn, fuente, EL_1, EL_5)
        antes = _filas(conn)

        estados = []
        _barrer(
            conn, _mes(BoeFalso()), EL_1, EL_5,
            al_completar=lambda r: estados.append(r.estado),
        )

        assert _filas(conn) == antes
        assert estados == ["sin_cambios"] * 5

    def test_un_dia_que_cambia_de_desenlace_si_anade_una_fila(self, conn):
        """El contrapeso: sin él, un libro que no escribiera nunca pasaría el
        test de arriba. Un día incompleto que se completa dice algo nuevo, y
        la fila vieja se conserva -- el día que estuvo incompleto lo estuvo."""
        roto = BoeFalso()
        roto.publica(EL_2, 2, fallan=(_ids(EL_2, 2)[1],))
        _barrer(conn, roto, EL_2, EL_2)
        assert [f[1] for f in _filas(conn)] == [obs.DESENLACE_INCOMPLETO]

        entero = BoeFalso()
        entero.publica(EL_2, 2)
        _barrer(conn, entero, EL_2, EL_2)
        assert [f[1] for f in _filas(conn)] == [
            obs.DESENLACE_INCOMPLETO, obs.DESENLACE_COMPLETO
        ]


# ---------------------------------------------------------------- requisito 7


class TestElMapeoDeDesenlacesEsTotalYExplicito:
    def test_cada_desenlace_del_libro_tiene_su_contador(self):
        """Un desenlace nuevo tiene que romper aquí en vez de dejar de
        contarse en silencio."""
        assert set(barrido_boe._CONTADOR) == set(obs.DESENLACES)

    def test_los_cuatro_desenlaces_de_un_dia_recogido_los_acepta_la_base(self, conn):
        """La coherencia la decide `observaciones_boe_desenlace_coherente`, no
        una copia en Python: estas cuatro filas se escriben de verdad en una
        Postgres de verdad, y si el mapeo dejara de cuadrar con la CHECK,
        `registrar_observacion` lo rechazaría aquí."""
        fuente = _mes(BoeFalso())
        # Un quinto día incompleto, para que las cuatro ramas del mapeo
        # tengan población en la misma pasada.
        fuente.publica(EL_3, 2, fallan=(_ids(EL_3, 2)[1],))
        _barrer(conn, fuente, EL_1, EL_5)

        filas = {f[0]: f for f in _filas(conn)}
        assert filas["2025-01-01"][1:] == (
            obs.DESENLACE_SIN_5A, _sumario_id(EL_1), 0, 0, None
        )
        assert filas["2025-01-02"][1:] == (
            obs.DESENLACE_COMPLETO, _sumario_id(EL_2), 2, 2, None
        )
        assert filas["2025-01-03"][1:] == (
            obs.DESENLACE_INCOMPLETO, _sumario_id(EL_3), 2, 1, None
        )
        assert filas["2025-01-05"][1:] == (
            obs.DESENLACE_SIN_EDICION, None, None, None, None
        )

    def test_un_dia_que_declara_cero_sin_ser_sin_5a_es_una_contradiccion(self):
        """No es un `completo` de cero: el cero declarado ya tiene una
        representación (`sin_5a`) y dos representaciones del mismo hecho son
        dos respuestas a una sola pregunta. `completo` exige `declarados > 0`,
        y lo exige también la base."""
        imposible = recogida_boe.Resultado(
            0, 0, [], sin_edicion=False, sin_5a=False, sumario_id="BOE-S-2025-1"
        )
        with pytest.raises(ValueError, match="contradicción"):
            barrido_boe._observacion_del_resultado("2025-01-02", imposible)

    def test_un_dia_sin_edicion_y_sin_5a_a_la_vez_levanta(self):
        """Las dos banderas ciertas a la vez no son un desenlace: son los dos
        hechos distintos fundidos otra vez en uno."""
        imposible = recogida_boe.Resultado(
            0, 0, [], sin_edicion=True, sin_5a=True
        )
        with pytest.raises(ValueError, match="dos hechos distintos"):
            barrido_boe._observacion_del_resultado("2025-01-05", imposible)

    def test_completo_exige_que_no_falte_ninguno(self):
        con_falta = recogida_boe.Resultado(
            2, 1, ["BOE-B-2025-2"], sin_edicion=False, sin_5a=False,
            sumario_id="BOE-S-2025-1",
        )
        assert barrido_boe._observacion_del_resultado(
            "2025-01-02", con_falta
        ).desenlace == obs.DESENLACE_INCOMPLETO

    def test_almacenados_cuenta_los_declarados_que_estan_no_todo_lo_que_hay(
        self, conn
    ):
        """El día cuyo sumario **encogió**, que es donde las dos poblaciones
        divergen.

        `Resultado.almacenados` cuenta los anuncios que L0 tiene de la
        ventana; la columna de `0011` cuenta *cuántos de los declarados*
        tiene. L0 no borra nada, así que un día que ayer declaró 3 y hoy
        declara 2 tiene 3 en disco y 2 declarados: con la primera cifra la
        fila viola a la vez las ramas `completo` e `incompleto` de la CHECK y
        el día no es anotable. Con la diferencia de conjuntos es `completo`,
        que es la verdad: todo lo declarado está."""
        encogido = recogida_boe.Resultado(
            2, 3, [], sin_edicion=False, sin_5a=False,
            sumario_id=_sumario_id(EL_2),
        )
        observacion = barrido_boe._observacion_del_resultado("2025-01-02", encogido)
        assert (observacion.desenlace, observacion.declarados,
                observacion.almacenados) == (obs.DESENLACE_COMPLETO, 2, 2)
        # Y la base la acepta, que es quien decide.
        assert obs.registrar_observacion(
            conn, ventana="2025-01-02", desenlace=observacion.desenlace,
            sumario_id=observacion.sumario_id, declarados=observacion.declarados,
            almacenados=observacion.almacenados,
        ) == "nueva"


# ------------------------------------------------------- requisitos 4, 5 y 6


class TestCompletitudDelRango:
    def test_un_mes_que_nadie_ha_barrido_no_esta_completo(self, conn):
        c = barrido_boe.completitud_del_rango(
            conn, desde=date(2025, 1, 1), hasta=date(2025, 1, 31)
        )
        assert (c["dias_pedidos"], c["nunca_intentados"]) == (31, 31)
        assert c["completo"] is False

    def test_las_siete_ramas_tienen_poblacion_y_suman_el_denominador(self, conn):
        """Si las ramas dejaran de sumar el calendario, la cifra publicada
        tendría un agujero silencioso del tamaño de la diferencia."""
        fuente = _mes(BoeFalso())
        fuente.publica(EL_3, 2, fallan=(_ids(EL_3, 2)[1],))   # incompleto
        fuente.corte_de_red(EL_4)                             # fallo
        _barrer(conn, fuente, EL_1, EL_4)   # el día 5 no se barre: nunca intentado

        # Y un día que el libro da por completo al que se le quita el respaldo
        # en L0, que es la rama que ninguna pasada normal produce.
        obs.registrar_observacion(
            conn, ventana="2025-01-06", desenlace=obs.DESENLACE_COMPLETO,
            sumario_id=_sumario_id(date(2025, 1, 6)), declarados=4, almacenados=4,
        )

        c = barrido_boe.completitud_del_rango(
            conn, desde=EL_1, hasta=date(2025, 1, 6)
        )
        assert (c["completos"], c["sin_5a"], c["sin_edicion"], c["incompletos"],
                c["fallidos"], c["nunca_intentados"], c["sin_respaldo_en_l0"]) == (
            1, 1, 0, 1, 1, 1, 1
        )
        assert c["dias_pedidos"] == 6
        assert c["completo"] is False

    def test_un_rango_cuyo_unico_defecto_es_un_dia_incompleto_no_esta_completo(
        self, conn
    ):
        """**El hueco que encontró la mutación, con su test.**

        `test_las_siete_ramas_tienen_poblacion_y_suman_el_denominador` afirma
        `completo is False`, pero su rango tiene además días fallidos, nunca
        intentados y sin respaldo: quitar `incompletos` de la fórmula de
        `completo` lo dejaba en verde, y con él un rango al que le faltan
        anuncios que su propio sumario declaró se publicaría como completo.
        Medido: la mutación no ponía ni un test rojo.

        Hace falta un rango cuyo ÚNICO defecto sea el día incompleto, que es
        la población que ninguna de las otras ramas puede producir."""
        fuente = BoeFalso()
        fuente.publica(EL_2, 2, fallan=(_ids(EL_2, 2)[1],))
        _barrer(conn, fuente, EL_2, EL_2)

        c = barrido_boe.completitud_del_rango(conn, desde=EL_2, hasta=EL_2)
        assert (c["incompletos"], c["fallidos"], c["nunca_intentados"],
                c["sin_respaldo_en_l0"]) == (1, 0, 0, 0)
        assert c["completo"] is False

    def test_un_dia_recogido_de_verdad_si_cuenta_como_completo(self, conn):
        """Control positivo de la rama de respaldo: sin él, un `_l0_respalda`
        que devolviera siempre `False` pasaría el test de arriba."""
        fuente = BoeFalso()
        fuente.publica(EL_2, 2)
        _barrer(conn, fuente, EL_2, EL_2)

        c = barrido_boe.completitud_del_rango(conn, desde=EL_2, hasta=EL_2)
        assert (c["completos"], c["sin_respaldo_en_l0"]) == (1, 0)
        assert c["completo"] is True

    def test_un_dia_sin_5a_necesita_su_sumario_en_l0(self, conn):
        """El día publicado sin contratación deja **una** prueba: su sumario.
        Sin ella, la fila del libro afirma una edición que nada sostiene."""
        obs.registrar_observacion(
            conn, ventana="2025-01-01", desenlace=obs.DESENLACE_SIN_5A,
            sumario_id=_sumario_id(EL_1), declarados=0, almacenados=0,
        )
        c = barrido_boe.completitud_del_rango(conn, desde=EL_1, hasta=EL_1)
        assert (c["sin_5a"], c["sin_respaldo_en_l0"]) == (0, 1)

    def test_al_domingo_no_se_le_pide_respaldo_a_l0(self, conn):
        """La asimetría deliberada: un 404 no deja bytes, así que preguntarle
        a L0 por el domingo sería pedirle que confirme una ausencia -- y
        haría `completo` inalcanzable para cualquier rango de más de seis
        días."""
        _barrer(conn, _mes(BoeFalso()), EL_5, EL_5)
        c = barrido_boe.completitud_del_rango(conn, desde=EL_5, hasta=EL_5)
        assert (c["sin_edicion"], c["sin_respaldo_en_l0"]) == (1, 0)
        assert c["completo"] is True

    def test_los_dias_nunca_intentados_salen_como_tramos_contiguos(self, conn):
        """Una lista suelta de 200 fechas es ilegible y una truncada es una
        mentira sobre lo que falta. Los tramos son la lista entera, comprimida
        a lo que el operador vuelve a pasarle al comando tal cual."""
        fuente = BoeFalso()
        fuente.publica(EL_3, 1)
        _barrer(conn, fuente, EL_3, EL_3)

        c = barrido_boe.completitud_del_rango(conn, desde=EL_1, hasta=EL_5)
        assert c["tramos_nunca_intentados"] == [
            ("2025-01-01", "2025-01-02"), ("2025-01-04", "2025-01-05")
        ]

    def test_no_mira_los_dias_de_fuera_del_rango(self, conn):
        _barrer(conn, _mes(BoeFalso()), EL_1, EL_5)
        c = barrido_boe.completitud_del_rango(conn, desde=EL_2, hasta=EL_3)
        assert c["dias_pedidos"] == 2 and c["nunca_intentados"] == 0

    def test_un_rango_invertido_se_rechaza(self, conn):
        with pytest.raises(ValueError, match="al revés"):
            barrido_boe.completitud_del_rango(conn, desde=EL_3, hasta=EL_2)

    def test_si_las_dos_preguntas_del_libro_no_coinciden_se_para(
        self, conn, monkeypatch
    ):
        """La rama a la que no llega ningún llamante, con población.

        `dias_nunca_intentados` está escrita sobre `cobertura_del_rango`, así
        que hoy no pueden discrepar y **quitar el contraste no pone nada rojo**
        -- medido. Eso no lo hace ocioso: lo hace una guarda sin población, y
        una rama a la que no llega población lo pasa todo sin existir. Aquí la
        población se fabrica haciendo mentir a una de las dos, que es lo que
        pasaría el día que alguien le escriba su propia consulta."""
        monkeypatch.setattr(
            obs, "dias_nunca_intentados", lambda conn, *, ventanas: []
        )
        with pytest.raises(ValueError, match="dos cosas distintas"):
            barrido_boe.completitud_del_rango(conn, desde=EL_1, hasta=EL_5)

    def test_la_poblacion_viaja_con_la_cifra(self, conn):
        """Invariante 6, en el propio resultado y no sólo en el `print`: quien
        consuma esta función no puede quedarse con el número sin el nombre de
        lo que cuenta."""
        c = barrido_boe.completitud_del_rango(conn, desde=EL_1, hasta=EL_5)
        assert c["poblacion"] == "completo contra el sumario que la fuente sirvió"


class TestElResumenDescribeElRango:
    def test_el_resumen_lleva_el_rango_y_su_denominador(self, conn):
        resumen = _barrer(conn, _mes(BoeFalso()), EL_1, EL_5)
        assert (resumen["desde"], resumen["hasta"]) == ("2025-01-01", "2025-01-05")
        assert resumen["dias_pedidos"] == 5

    def test_la_completitud_se_relee_del_libro_y_no_de_los_contadores(self, conn):
        """Una cifra que se comprueba a sí misma no comprueba nada: los
        contadores los produce el bucle, y la completitud sale de una consulta
        posterior sobre el calendario entero."""
        fuente = _mes(BoeFalso())
        _barrer(conn, fuente, EL_2, EL_3)   # sólo dos días de los cinco

        resumen = _barrer(conn, fuente, EL_2, EL_3)
        c = resumen["completitud"]
        assert (c["dias_pedidos"], c["completos"]) == (2, 2)
        # Y preguntando por el mes entero, los otros tres días constan sin
        # intentar aunque este bucle no los haya visto nunca.
        ancho = barrido_boe.completitud_del_rango(conn, desde=EL_1, hasta=EL_5)
        assert ancho["nunca_intentados"] == 3

    def test_los_anuncios_omitidos_se_cuentan(self, conn):
        """La factura que esta pasada NO le pasó al BOE. Sin la cifra, una
        re-ejecución que no pide ni escribe nada es indistinguible de un día
        del que no se supo nada -- el cuarto invariante del proyecto."""
        fuente = _mes(BoeFalso())
        _barrer(conn, fuente, EL_1, EL_5)
        segunda = _barrer(conn, _mes(BoeFalso()), EL_1, EL_5)
        assert segunda["omitidos"] == 4   # 2 + 1 + 1 anuncios ya en disco


class TestRegistroDeEventos:
    """El barrido deja una línea `barrido.dia` por día y una `barrido.rango` al
    final, con `fuente` boe (diseño 2026-10-20-registro). Se lee la línea que
    escribió el manejador de verdad."""

    def test_un_mes_limpio_deja_un_barrido_dia_por_dia_en_info(self, conn):
        with capturado() as eventos:
            _barrer(conn, _mes(BoeFalso()), EL_1, EL_5)

        dias = eventos.de("barrido.dia")
        assert [(e["ventana"], e["desenlace"]) for e in dias] == [
            ("2025-01-01", obs.DESENLACE_SIN_5A),
            ("2025-01-02", obs.DESENLACE_COMPLETO),
            ("2025-01-03", obs.DESENLACE_COMPLETO),
            ("2025-01-04", obs.DESENLACE_COMPLETO),
            ("2025-01-05", obs.DESENLACE_SIN_EDICION),
        ]
        assert {e["level"] for e in dias} == {"INFO"}
        assert {e["fuente"] for e in dias} == {"boe"}
        assert all(e["segundos"] >= 0 for e in dias)

        (rango,) = eventos.de("barrido.rango")
        assert rango["level"] == "INFO"
        assert rango["fuente"] == "boe"
        assert rango["dias_pedidos"] == 5
        assert rango["completitud"]["completo"] is True

    def test_un_dia_fallido_sube_a_warning_y_el_rango_tambien(self, conn):
        fuente = _mes(BoeFalso())
        fuente.corte_de_red(EL_3)
        with capturado() as eventos:
            _barrer(conn, fuente, EL_1, EL_5)

        por_dia = {e["ventana"]: e for e in eventos.de("barrido.dia")}
        assert len(por_dia) == 5
        malo = por_dia["2025-01-03"]
        assert malo["level"] == "WARNING"
        assert malo["desenlace"] == obs.DESENLACE_FALLO
        assert malo["error"].startswith("ConnectError")
        assert [e["level"] for v, e in por_dia.items() if v != "2025-01-03"] == ["INFO"] * 4

        (rango,) = eventos.de("barrido.rango")
        assert rango["level"] == "WARNING"
        assert rango["fallos"] == 1
        assert rango["completitud"]["completo"] is False

    def test_un_dia_incompleto_tambien_es_warning(self, conn):
        fuente = _mes(BoeFalso())
        fuente.publica(EL_3, 2, fallan=(_ids(EL_3, 2)[1],))
        with capturado() as eventos:
            _barrer(conn, fuente, EL_1, EL_5)

        por_dia = {e["ventana"]: e for e in eventos.de("barrido.dia")}
        assert por_dia["2025-01-03"]["desenlace"] == obs.DESENLACE_INCOMPLETO
        assert por_dia["2025-01-03"]["level"] == "WARNING"
        assert por_dia["2025-01-02"]["level"] == "INFO"
        (rango,) = eventos.de("barrido.rango")
        assert rango["level"] == "WARNING"


class TestMotivosDeSalida:
    """El código de salida es una función del RANGO, no del bucle.

    Se prueba aparte del `_main` entero porque es la decisión, y una decisión
    de siete ramas necesita que las siete tengan población.

    **Y población en la ENTRADA no es población en la SALIDA.** Por eso el
    día que los motivos tienen que nombrar es `DIA_INTERIOR`, que no es ni
    `desde` ni `hasta`: un motivo que sólo imprimiera los extremos del rango
    no puede nombrarlo, y sobre un rango de un solo día todos los motivos
    nombran el día. La otra mitad es la **firma** de cada motivo, porque
    nombrar el día dice *cuál* y no *por qué*."""

    #: Estrictamente dentro de [2025-01-01, 2025-01-05].
    DIA_INTERIOR = "2025-01-03"

    @staticmethod
    def _resumen(**cambios) -> dict:
        completitud: dict[str, object] = {
            "desde": "2025-01-01",
            "hasta": "2025-01-05",
            "dias_pedidos": 5,
            "poblacion": barrido_boe.COBERTURA,
            "completos": 3,
            "sin_5a": 1,
            "sin_edicion": 1,
            "incompletos": 0,
            "fallidos": 0,
            "nunca_intentados": 0,
            "sin_respaldo_en_l0": 0,
            "ventanas_incompletas": [],
            "ventanas_fallidas": [],
            "ventanas_sin_respaldo_en_l0": [],
            "tramos_nunca_intentados": [],
            "completo": True,
        }
        base: dict[str, object] = {
            "dias": 5,
            "dias_pedidos": 5,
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
        assert barrido_boe._motivos_de_salida(self._resumen()) == []

    def test_un_dia_fallido_da_dos_motivos_y_dicen_cosas_distintas(self):
        """`fallos` dice qué rompió ESTA corrida; `fallidos` qué consta roto
        en el libro, incluido lo que dejó fallido una pasada anterior. El par
        con el test de abajo --que da UNO-- es lo que fija que la primera rama
        dispara exactamente cuando `fallos` no es cero."""
        motivos = barrido_boe._motivos_de_salida(self._resumen(
            fallos=1,
            ventanas_con_fallo=[self.DIA_INTERIOR],
            completitud={
                "completos": 2, "fallidos": 1,
                "ventanas_fallidas": [self.DIA_INTERIOR], "completo": False,
            },
        ))
        de_la_invocacion = [m for m in motivos if "días recorridos fallaron" in m]
        del_libro = [m for m in motivos if "constan fallidos en el libro" in m]
        assert len(motivos) == 2, motivos
        assert len(de_la_invocacion) == 1 and len(del_libro) == 1, motivos
        assert self.DIA_INTERIOR in de_la_invocacion[0]
        assert "1 de los 5 días" in del_libro[0]

    def test_un_fallo_heredado_de_otra_pasada_da_un_solo_motivo(self):
        motivos = barrido_boe._motivos_de_salida(self._resumen(
            completitud={
                "completos": 2, "fallidos": 1,
                "ventanas_fallidas": [self.DIA_INTERIOR], "completo": False,
            },
        ))
        assert len(motivos) == 1, motivos
        assert "constan fallidos en el libro" in motivos[0]

    def test_un_rango_a_medias_sin_ningun_fallo_da_motivo(self):
        """El caso que más importa a 31 días: **el rango que quedó a medias
        sin que fallara ningún día**. Un barrido que recogió 20 de 31 no puede
        salir con 0, y esos 11 no los cuenta `fallos` porque el bucle nunca
        llegó a ellos."""
        motivos = barrido_boe._motivos_de_salida(self._resumen(
            dias=2, dias_pedidos=2,
            completitud={
                "dias_pedidos": 31, "hasta": "2025-01-31",
                "completos": 20, "sin_5a": 0, "sin_edicion": 0,
                "nunca_intentados": 11,
                "tramos_nunca_intentados": [("2025-01-21", "2025-01-31")],
                "completo": False,
            },
        ))
        assert len(motivos) == 1, motivos
        # La cifra con su denominador y su población, y el tramo entero para
        # poder pasárselo otra vez al comando.
        assert "11 de los 31 días" in motivos[0]
        assert "no se han intentado nunca" in motivos[0]
        assert "2025-01-21..2025-01-31" in motivos[0]

    def test_un_dia_incompleto_del_libro_da_motivo(self):
        """Un día cuyo sumario declaró anuncios que no están no es un día
        completo, se haya barrido en esta pasada o en otra."""
        motivos = barrido_boe._motivos_de_salida(self._resumen(
            completitud={
                "completos": 2, "incompletos": 1,
                "ventanas_incompletas": [self.DIA_INTERIOR], "completo": False,
            },
        ))
        assert len(motivos) == 1, motivos
        assert "constan incompletos en el libro" in motivos[0]
        assert self.DIA_INTERIOR in motivos[0] and "1 de los 5 días" in motivos[0]

    def test_un_dia_sin_respaldo_en_l0_da_motivo(self):
        """El motivo tiene que decir POR QUÉ, no sólo cuál: sobre un rango de
        un día todos los motivos nombran el día, así que la firma es la frase
        y el día interior es el control de que no se está imprimiendo un
        extremo del rango."""
        motivos = barrido_boe._motivos_de_salida(self._resumen(
            completitud={
                "completos": 2, "sin_respaldo_en_l0": 1,
                "ventanas_sin_respaldo_en_l0": [self.DIA_INTERIOR],
                "completo": False,
            },
        ))
        assert len(motivos) == 1, motivos
        # La frase, **literal**: con `barrido_boe.MOTIVO_SIN_RESPALDO` aquí,
        # cambiar la constante por «no están completos» --que dice algo
        # distinto y más flojo-- dejaba este test en verde. Medido.
        assert ("constan recogidos en el libro y l0_documentos no los sostiene"
                in motivos[0])
        assert self.DIA_INTERIOR in motivos[0]
        assert "1 de los 5 días" in motivos[0]

    def test_recorrer_menos_dias_de_los_pedidos_da_motivo(self):
        """La rama a la que no llega ningún llamante, con la población del
        test unitario: no puede pasar hoy, y si algún día pasa tiene que ser
        ruidosa en vez de salir en verde con un denominador más pequeño."""
        motivos = barrido_boe._motivos_de_salida(self._resumen(dias=3))
        assert any("recorrió 3 días de los 5" in m for m in motivos)

    def test_la_guarda_de_cierre_nombra_la_poblacion_entera(self):
        """`completo` falso y ni un motivo sería salida cero sobre un rango
        que la consulta acaba de declarar incompleto: el defecto entero por la
        puerta de atrás."""
        motivos = barrido_boe._motivos_de_salida(self._resumen(
            completitud={"completo": False},
        ))
        assert len(motivos) == 1, motivos
        assert "completo contra el sumario que la fuente sirvió" in motivos[0]


# ---------------------------------------------------------------- requisito 8


class TestElBarridoEsReanudable:
    """Interrumpir a mitad de mes y relanzar sobre el mes entero cuesta un
    sumario por día hecho, y exactamente lo que falta por el día a medias.

    Se cuentan **peticiones**, no sentencias: `guardar_documento` no escribe
    nada cuando el documento no cambió, así que un mes entero re-descargado
    deja cero SQL y ni un rastro del gasto. La factura que este proyecto le
    pasa a un servicio público está en el cable."""

    def test_los_dias_hechos_cuestan_un_sumario_y_el_dia_a_medias_pide_lo_suyo(
        self, conn
    ):
        falta = _ids(EL_3, 2)[1]
        primera = BoeFalso()
        primera.sin_5a(EL_1)
        primera.publica(EL_2, 2)
        primera.publica(EL_3, 2, fallan=(falta,))
        _barrer(conn, primera, EL_1, EL_3)   # el mes muere aquí
        assert _desenlaces(conn)["2025-01-03"] == obs.DESENLACE_INCOMPLETO

        segunda = _mes(BoeFalso())
        segunda.publica(EL_3, 2)
        _barrer(conn, segunda, EL_1, EL_5)

        # Los sumarios se piden siempre --de ellos sale el conjunto
        # declarado-- y son uno por día del calendario, domingo incluido.
        assert segunda.sumarios_pedidos == [
            "2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04", "2025-01-05"
        ]
        # Y de anuncios, sólo el que faltaba y los del día nuevo: nada de lo
        # que ya estaba en disco se volvió a pedir.
        assert segunda.anuncios_pedidos == [falta, *_ids(EL_4, 1)]
        assert _desenlaces(conn)["2025-01-03"] == obs.DESENLACE_COMPLETO


# ------------------------------------------------------------ el CLI (y el 9)


class TransporteQueNoDebeUsarse(httpx.BaseTransport):
    """Un transporte que levanta si alguien lo usa.

    Es el instrumento del requisito 9: contar peticiones en una lista y
    exigir que quede vacía prueba lo mismo sólo si algo llega a mirarla. Esto
    no se puede pasar por no haber ejecutado nada."""

    def handle_request(self, request):  # pragma: no cover - debe no llamarse
        raise AssertionError(f"--completitud pidió {request.url}")


@pytest.fixture
def correr(conexion_bd, monkeypatch, capsys):
    """Ejecuta `_main` contra una base **virgen** y un BOE de mentira.

    Virgen a propósito: sobre una base ya migrada, un `_main` que no migrara
    dejaría estos tests en verde y la propiedad incumplida. El modo sale de
    `argv`: `--completitud` abre con `conectar` y el modo que barre con
    `abrir`, y la otra forma de abrir lanza."""

    def _correr(fuente, *argv: str):
        transporte = (
            TransporteQueNoDebeUsarse() if fuente is None
            else httpx.MockTransport(fuente.handler)
        )
        if argv[:1] == ("--completitud",):
            monkeypatch.setattr(
                barrido_boe, "abrir", no_abre("--completitud abre con conectar")
            )
            monkeypatch.setattr(
                barrido_boe, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
            )
        else:
            monkeypatch.setattr(barrido_boe, "abrir", abrir_sin_cerrojo(conexion_bd))
            monkeypatch.setattr(
                barrido_boe, "conectar",
                no_abre("el modo que barre abre con abrir, no con conectar"),
            )
        monkeypatch.setattr(
            barrido_boe, "Cliente",
            lambda: Cliente(transport=transporte, reintentos=1),
        )
        monkeypatch.setattr(sys, "argv", ["barrido_boe", *argv])
        codigo: int | str | None = 0
        try:
            barrido_boe._main()
        except SystemExit as salida:
            codigo = salida.code
        return codigo, capsys.readouterr()

    return _correr


class TestCLI:
    def test_un_mes_entero_y_limpio_sale_0(self, correr):
        codigo, salida = correr(_mes(BoeFalso()), "2025-01-01", "2025-01-05")
        assert codigo == 0, salida.out
        # Y cada día se dice con su frase, sin que ninguna se lea como otra.
        assert "sin edición (404 observado, no supuesto)" in salida.out
        assert "sin sección 5A" in salida.out

    def test_un_dia_incompleto_deja_el_rango_en_rojo(self, correr):
        fuente = _mes(BoeFalso())
        fuente.publica(EL_3, 2, fallan=(_ids(EL_3, 2)[1],))
        codigo, salida = correr(fuente, "2025-01-01", "2025-01-05")
        assert codigo != 0
        assert "constan incompletos en el libro" in str(codigo)

    def test_los_dias_no_barridos_del_mes_salen_en_el_parte(self, correr):
        """El escenario entero, en pequeño: se barren dos días de cinco y se
        pregunta por los cinco. Hasta que existió el libro no había ningún
        artefacto que dijera que los otros tres no se han mirado nunca."""
        correr(_mes(BoeFalso()), "2025-01-02", "2025-01-03")
        codigo, salida = correr(None, "--completitud", "2025-01-01", "2025-01-05")

        assert codigo != 0
        assert "sin intentar: 2025-01-04 .. 2025-01-05" in salida.out
        assert "3 de los 5 días" in str(codigo)

    def test_el_parte_nombra_la_poblacion_entera_y_nunca_completo_a_secas(
        self, correr
    ):
        """§3.3: no hay segundo testigo del sumario. Si el BOE declarase de
        menos, nuestro almacén coincidiría con la declaración corta y esto
        informaría del 100%, así que la cifra no puede llamarse `completo`.

        La frase se escribe **literal** aquí y no se importa de
        `barrido_boe.COBERTURA`: una aserción que importa la constante que
        vigila sobrevive a cambiarla por otra que significa lo contrario, que
        es la lección medida de la unidad 6."""
        _, salida = correr(_mes(BoeFalso()), "2025-01-01", "2025-01-05")
        assert "completo contra el sumario que la fuente sirvió: True" in salida.out
        assert "días cuyo desenlace es «completo contra el sumario que la " \
               "fuente sirvió»" in salida.out
        # Y **ninguna línea del parte del rango** dice "completo" a secas.
        # El reparto empieza en la cabecera de completitud: lo de antes son
        # las líneas por día, donde `completo` es el desenlace de UN día --
        # una diferencia de conjuntos exacta contra su sumario, que es la
        # cobertura de nivel 1-- y no una afirmación sobre el calendario.
        parte = salida.out.split("completitud de [", 1)[1]
        for linea in parte.splitlines():
            # `\b` para que «incompletos» no cuente: es otra palabra y otro
            # estado, y no afirma cobertura de nada.
            if re.search(r"\bcompletos?\b", linea):
                assert "contra el sumario que la fuente sirvió" in linea, linea

    def test_el_modo_completitud_no_le_pide_nada_al_boe(self, conn, correr):
        """Requisito 9, con un transporte que levanta si lo tocan: una lista
        de peticiones vacía también la deja vacía un modo que no existe.

        La aserción sobre la salida es el control positivo: sin ella, el
        `SystemExit` del mensaje de uso pasaría este test."""
        codigo, salida = correr(None, "--completitud", "2025-01-01", "2025-01-31")
        assert codigo != 0
        assert "31 días" in salida.out
        assert "31 de 31  NUNCA INTENTADOS" in salida.out

    def test_la_bandera_re_observar_llega_desde_la_linea_de_ordenes(self, correr):
        """La puerta explícita de D9-4, de la línea de órdenes a `recoger_dia`
        pasando por `barrer`, que la reenvía y no la re-decide: «el BOE no
        reescribe» es una premisa sobre la fuente, y las premisas sobre las
        fuentes de este proyecto se han caído antes."""
        correr(_mes(BoeFalso()), "2025-01-01", "2025-01-05")
        forzada = _mes(BoeFalso())
        codigo, _ = correr(forzada, "--re-observar", "2025-01-01", "2025-01-05")
        assert codigo == 0
        assert forzada.anuncios_pedidos == [
            *_ids(EL_2, 2), *_ids(EL_3, 1), *_ids(EL_4, 1)
        ]

    def test_una_bandera_mal_escrita_ensena_el_uso(self, correr):
        """`date.fromisoformat` sobre `--reobservar` levantaría un `ValueError`
        crudo, y sobre todo una bandera mal escrita no puede caer en silencio
        en el camino que gasta menos."""
        codigo, _ = correr(None, "--reobservar", "2025-01-01", "2025-01-05")
        assert "--re-observar" in str(codigo)

    def test_sin_los_dos_argumentos_no_barre_nada(self, correr):
        codigo, _ = correr(None, "2025-01-01")
        assert "uso:" in str(codigo)


class TestCompletitudEsDeSoloLectura:
    """`--completitud` contesta **sin escribir nada**, y en particular sin
    aplicar migraciones.

    Es el candidato #44 heredado de `barrido`: un modo que se anuncia como
    "cuesta cero peticiones y no barre nada" --las dos cosas ciertas--
    aplicando de camino todas las migraciones pendientes y congelando sus
    checksums para siempre, que es la acción más irreversible del proyecto.
    Aquí pesa más que allí: `0011` es nueva, y con ella se congelan cinco
    desenlaces y ocho restricciones calibradas sobre un solo mes."""

    def test_sin_el_libro_lo_dice_y_no_lo_fabrica(self, correr, conexion_bd):
        codigo, _ = correr(None, "--completitud", "2025-01-01", "2025-01-31")
        assert "observaciones_boe" in str(codigo)
        conexion_bd.rollback()
        with conexion_bd.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM information_schema.tables"
                " WHERE table_schema = 'public'"
            )
            assert cur.fetchone()[0] == 0

    def test_contesta_igual_sobre_una_sesion_que_no_admite_escrituras(
        self, conn, correr, conexion_bd
    ):
        """El instrumento que vigila la propiedad entera y no una de sus
        consecuencias: es PostgreSQL quien se niega. Cualquier escritura --una
        migración, un INSERT-- aborta con error en vez de pasar
        desapercibida."""
        conexion_bd.rollback()
        conexion_bd.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        conexion_bd.commit()

        codigo, salida = correr(None, "--completitud", "2025-01-01", "2025-01-31")
        assert codigo != 0
        assert "31 días" in salida.out
