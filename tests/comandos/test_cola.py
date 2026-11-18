"""El conductor de la cola (`comandos/cola.py`, unidad O1, diseño
`2026-09-23-unidad-o1-cola-design.md` §2.4 y §5). De la unidad T1a (diseño
`2026-11-11-unidad-t1-endurecimiento-design.md` §2.3): un cliente parado y una
parada dura devuelven el día sin gastar un intento, cualquier otra excepción
falla el día y la corrida sigue, `ultimo_error` empieza por la causa del
libro, y `procesar` devuelve una `Pasada` y dice qué queda sin cerrar.

Cubre O1-C5 (un día limpio acaba `hecho` y su fila de `conteos_dia` la
escribió `barrer`; un día cuyo transporte se corta acaba `fallido` con el
motivo en `ultimo_error`), el mismo camino por el BOE, O1-C9 (`estado` sobre
una base sin `0021` sale con 2, nombra la tabla y no la crea), O1-C10 (salida
1 / 0 / `nada que procesar`), que `procesar` respeta `--maximo` y, de la
revisión del 2026-10-15, B1 (`rebarrer` vuelve a barrer un día `hecho`) y
B7 (`PersonaFisicaEnL0` no lleva la persona a ningún texto).

**No sale ni un socket**: la BDNS de mentira es la `FuenteFalsa` de
`tests/comandos/test_barrido.py` (que monta el sobre con
`tests/apoyo/servidor_concesiones.py`) y el BOE, el `BoeFalso` de
`tests/comandos/test_barrido_boe.py`, los dos detrás de `httpx.MockTransport`.
Se importan en vez de copiarse: dos copias del mismo servidor de mentira
pueden divergir sin que nada lo note.

Todo se comprueba contra efectos observables -- la fila de la cola leída de
la base, la fila del libro, las peticiones que llegaron a la fuente falsa, la
salida impresa -- y nunca contra lo que el conductor cree haber hecho.
"""

from __future__ import annotations

import functools
import re
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import psycopg
import pytest

from tests.apoyo.conexiones import ConexionQueNoSeCierra, abrir_sin_cerrojo, no_abre
from tests.apoyo.registro import capturado
from tests.comandos.test_barrido import (
    ENERO_30,
    ENERO_31,
    FEBRERO_1,
    FEBRERO_2,
    FuenteFalsa,
    desplazar_la_pagina_1,
    fuente_con,
    observaciones,
    registros,
)
from tests.comandos.test_barrido_boe import EL_2, EL_3, BoeFalso

from boe_agent.comandos import barrido, cola
from boe_agent.db import cola as db_cola
from boe_agent.db import paginas_redactadas
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.calendario import hoy_en_madrid
from boe_agent.fuentes import bdns
from boe_agent.red.cliente import PARADA_POR_BLOQUEO, Cliente

pytestmark = pytest.mark.db

FEBRERO_3 = date(2026, 2, 3)


def _cortar(*ventanas: str):
    """Un `alterar` para `FuenteFalsa` que corta el transporte en cada una de
    `ventanas`: `ConnectError` no es `ErrorIngesta`, y con `reintentos=1` el
    `Cliente` lo relanza crudo a la primera."""

    def alterar(peticion, cuerpo):
        if peticion.ventana in ventanas:
            raise httpx.ConnectError("")
        return cuerpo

    return alterar


@pytest.fixture
def correr(conexion_bd, monkeypatch, capsys):
    """Ejecuta `cola._main` contra una base **virgen** y la fuente falsa que
    se le pase.

    Virgen a propósito: `encolar` y `procesar` tienen que aplicar las
    migraciones ellos mismos. El `Cliente` se sustituye por uno con el
    transporte falso y `reintentos=1`; si el conductor construyera más de
    uno por proceso, el contador lo delata."""
    construidos: list[Cliente] = []

    def _correr(fuente, *argv: str):
        def fabrica(*args, **kwargs):
            transporte = (
                httpx.MockTransport(fuente.handler) if fuente is not None
                else TransporteQueNoDebeUsarse()
            )
            cliente = Cliente(transport=transporte, reintentos=1)
            construidos.append(cliente)
            return cliente

        # `estado` abre con `conectar` y los demás con `abrir`; la otra forma
        # de abrir lanza, para que un subcomando que abriera con la
        # equivocada se vea.
        if argv[:1] == ("estado",):
            monkeypatch.setattr(cola, "abrir", no_abre("cola estado abre con conectar"))
            monkeypatch.setattr(cola, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        else:
            monkeypatch.setattr(cola, "abrir", abrir_sin_cerrojo(conexion_bd))
            monkeypatch.setattr(
                cola, "conectar", no_abre("un subcomando que escribe abre con abrir")
            )
        monkeypatch.setattr(cola, "Cliente", fabrica)
        monkeypatch.setattr(sys, "argv", ["cola", *argv])
        construidos.clear()
        codigo: int | str | None = 0
        try:
            cola._main()
        except SystemExit as salida:
            codigo = salida.code
        capturado = capsys.readouterr()
        return codigo, capturado.out, capturado.err, len(construidos)

    return _correr


class TransporteQueNoDebeUsarse(httpx.BaseTransport):
    """Levanta si alguien lo usa: `encolar` y `estado` no salen a la red."""

    def handle_request(self, request):
        raise AssertionError(f"la cola pidió {request.url} sin tener que")


def _fila(conn, fuente: str, ventana: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT estado, intentos, ultimo_error, disponible_en, reclamada_en "
            "FROM cola_de_trabajo WHERE fuente = %s AND ventana = %s",
            (fuente, ventana),
        )
        fila = cur.fetchone()
        columnas = [d.name for d in cur.description]
    conn.rollback()
    return None if fila is None else dict(zip(columnas, fila, strict=True))


def _cliente_de(fuente) -> Cliente:
    """El cliente de prueba de `correr`, para llamar a `procesar` directamente
    y leer la `Pasada` que devuelve."""
    return Cliente(transport=httpx.MockTransport(fuente.handler), reintentos=1)


# ------------------------------------------------------------------ encolar


class TestEncolar:
    def test_aplica_las_migraciones_y_cuenta_nuevas_sobre_el_rango(self, correr, conexion_bd):
        codigo, out, _, clientes = correr(None, "encolar", "bdns", "2026-01-30", "2026-02-01")

        assert codigo == 0
        assert "3/3 nuevas, 0 ya encoladas" in out
        assert clientes == 0, "encolar no necesita cliente HTTP"
        for ventana in ("2026-01-30", "2026-01-31", "2026-02-01"):
            assert _fila(conexion_bd, "bdns", ventana)["estado"] == "pendiente"

    def test_un_rango_solapado_no_duplica_ni_resetea(self, correr, conexion_bd):
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-31")
        codigo, out, _, _ = correr(None, "encolar", "bdns", "2026-01-31", "2026-02-02")

        assert codigo == 0
        assert "2/3 nuevas, 1 ya encoladas" in out
        with conexion_bd.cursor() as cur:
            cur.execute("SELECT count(*) FROM cola_de_trabajo WHERE fuente = 'bdns'")
            assert cur.fetchone()[0] == 4
        conexion_bd.rollback()


class TestReabrir:
    def test_reabre_solo_los_dead_letter_del_rango_y_lo_dice_en_un_par(
        self, correr, conexion_bd
    ):
        correr(None, "encolar", "bdns", "2026-01-30", "2026-02-01")
        with conexion_bd.cursor() as cur:
            cur.execute(
                "UPDATE cola_de_trabajo SET estado = 'dead_letter', intentos = 5,"
                " ultimo_error = 'x' WHERE fuente = 'bdns' AND ventana = '2026-01-30'"
            )
            cur.execute(
                "UPDATE cola_de_trabajo SET estado = 'hecho'"
                " WHERE fuente = 'bdns' AND ventana = '2026-01-31'"
            )
        conexion_bd.commit()

        codigo, out, _, clientes = correr(None, "reabrir", "bdns", "2026-01-30", "2026-02-02")

        assert codigo == 0
        assert "1/4 reabiertos [dias del rango]" in out
        assert clientes == 0, "reabrir no necesita cliente HTTP"
        assert _fila(conexion_bd, "bdns", "2026-01-30")["estado"] == "pendiente"
        assert _fila(conexion_bd, "bdns", "2026-01-30")["intentos"] == 0
        assert _fila(conexion_bd, "bdns", "2026-01-31")["estado"] == "hecho"
        assert _fila(conexion_bd, "bdns", "2026-02-01")["estado"] == "pendiente"
        # El día que no estaba se encola como cualquier otro.
        assert _fila(conexion_bd, "bdns", "2026-02-02")["estado"] == "pendiente"


class TestRebarrer:
    """B1 de la revisión del 2026-10-15 (diseño
    `2026-10-15-revision-correcciones-design.md` §1)."""

    def test_sobre_una_base_virgen_aplica_las_migraciones_y_encola_el_rango(
        self, correr, conexion_bd
    ):
        codigo, out, _, clientes = correr(None, "rebarrer", "bdns", "2026-01-30", "2026-02-01")

        assert codigo == 0
        assert out.splitlines() == ["3/3 nuevas, 0/3 rearmadas [dias del rango]"]
        assert clientes == 0, "rebarrer no necesita cliente HTTP"
        for ventana in ("2026-01-30", "2026-01-31", "2026-02-01"):
            assert _fila(conexion_bd, "bdns", ventana)["estado"] == "pendiente"

    def test_rearma_solo_los_hechos_del_rango_y_lo_dice_en_una_linea(
        self, correr, conexion_bd
    ):
        correr(None, "encolar", "bdns", "2026-01-30", "2026-02-01")
        with conexion_bd.cursor() as cur:
            cur.execute(
                "UPDATE cola_de_trabajo SET estado = 'hecho', intentos = 2"
                " WHERE fuente = 'bdns' AND ventana = '2026-01-30'"
            )
            cur.execute(
                "UPDATE cola_de_trabajo SET estado = 'dead_letter', intentos = 5,"
                " ultimo_error = 'x' WHERE fuente = 'bdns' AND ventana = '2026-01-31'"
            )
        conexion_bd.commit()

        codigo, out, _, clientes = correr(None, "rebarrer", "bdns", "2026-01-30", "2026-02-02")

        assert codigo == 0
        assert out.splitlines() == ["1/4 nuevas, 1/4 rearmadas [dias del rango]"]
        assert clientes == 0, "rebarrer no necesita cliente HTTP"
        rearmada = _fila(conexion_bd, "bdns", "2026-01-30")
        assert rearmada["estado"] == "pendiente"
        assert rearmada["intentos"] == 0
        # `dead_letter` es de una persona (`reabrir`), no del re-barrido.
        muerta = _fila(conexion_bd, "bdns", "2026-01-31")
        assert muerta["estado"] == "dead_letter"
        assert muerta["intentos"] == 5
        assert _fila(conexion_bd, "bdns", "2026-02-01")["estado"] == "pendiente"
        assert _fila(conexion_bd, "bdns", "2026-02-02")["estado"] == "pendiente"

    def test_un_dia_hecho_vuelve_a_barrerse_y_con_encolar_no(self, correr, conexion_bd):
        """La receta diaria de `PROGRESS.md` §29, de punta a punta. Con
        `encolar` un día ya `hecho` no se vuelve a pedir nunca -- el fallo B1
        --; con `rebarrer` el siguiente `procesar` lo sondea otra vez."""
        fuente = fuente_con((ENERO_30,))
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")
        correr(fuente, "procesar", "bdns")
        assert fuente.sondas == ["2026-01-30"]

        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")
        _, out, _, _ = correr(fuente, "procesar", "bdns")
        assert out.strip() == "nada que procesar"
        assert fuente.sondas == ["2026-01-30"]

        correr(None, "rebarrer", "bdns", "2026-01-30", "2026-01-30")
        codigo, out, _, _ = correr(fuente, "procesar", "bdns")

        assert codigo == 0, out
        assert out.splitlines()[0] == "bdns 2026-01-30: hecho (intentos 1)"
        assert fuente.sondas == ["2026-01-30", "2026-01-30"]
        assert _fila(conexion_bd, "bdns", "2026-01-30")["estado"] == "hecho"
        # La segunda pasada se anota en el libro, que sólo crece.
        libro = [o for o in observaciones(conexion_bd) if o["ventana"] == "2026-01-30"]
        assert len(libro) == 2


class TestElDiaDeMadrid:
    """Diseño T1 §2.3 y §2.6: un día encolado antes de terminar se sondea a
    medio publicar, y al BOE no se le vuelve a preguntar por un día `hecho`.
    `encolar`, `reabrir` y `rebarrer` rechazan un rango que acaba hoy o
    después en Madrid."""

    @pytest.mark.usefixtures("conexion_migrada")
    @pytest.mark.parametrize(
        "subcomando", [cola.encolar, cola.reabrir, cola.rebarrer],
        ids=["encolar", "reabrir", "rebarrer"],
    )
    def test_hasta_igual_a_hoy_se_rechaza_y_hasta_ayer_se_encola(self, conexion_bd, subcomando):
        hoy = date(2026, 11, 11)

        with pytest.raises(ValueError, match="no ha terminado en Madrid"):
            subcomando(conexion_bd, fuente="bdns", desde=date(2026, 11, 9), hasta=hoy, hoy=hoy)
        conexion_bd.rollback()
        assert _fila(conexion_bd, "bdns", "2026-11-09") is None

        subcomando(conexion_bd, fuente="bdns", desde=date(2026, 11, 9), hasta=date(2026, 11, 10), hoy=hoy)
        assert _fila(conexion_bd, "bdns", "2026-11-10")["estado"] == "pendiente"

    @pytest.mark.usefixtures("conexion_migrada")
    @pytest.mark.parametrize(
        "subcomando", [cola.encolar, cola.reabrir, cola.rebarrer],
        ids=["encolar", "reabrir", "rebarrer"],
    )
    def test_hasta_mañana_tambien_se_rechaza(self, conexion_bd, subcomando):
        hoy = date(2026, 11, 11)

        with pytest.raises(ValueError, match="no ha terminado en Madrid"):
            subcomando(
                conexion_bd, fuente="bdns", desde=date(2026, 11, 9),
                hasta=hoy + timedelta(days=1), hoy=hoy,
            )
        conexion_bd.rollback()
        assert _fila(conexion_bd, "bdns", "2026-11-09") is None

    @pytest.mark.usefixtures("conexion_migrada")
    def test_sin_hoy_lee_el_reloj_de_madrid(self, conexion_bd):
        hoy = hoy_en_madrid()
        with pytest.raises(ValueError, match="no ha terminado en Madrid"):
            cola.encolar(conexion_bd, fuente="bdns", desde=hoy, hasta=hoy)


class TestReabrirTemporales:
    """Diseño T1 §2.3, DT1-5 y DT1-6: sólo vuelve el `dead_letter` cuya causa
    puede cambiar un reintento, leída del principio de `ultimo_error`."""

    @pytest.mark.usefixtures("conexion_migrada")
    def test_reabre_un_timeout_y_deja_un_keyerror(self, conexion_bd):
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30", "2026-01-31", "2026-02-01"])
        temporal = "ReadTimeout: lectura agotada; 1 de 1 días fallaron: 2026-01-30"
        with conexion_bd.cursor() as cur:
            for ventana, error in (("2026-01-30", temporal), ("2026-01-31", "KeyError: 'x'")):
                cur.execute(
                    "UPDATE cola_de_trabajo SET estado = 'dead_letter', intentos = 5,"
                    " ultimo_error = %s WHERE fuente = 'bdns' AND ventana = %s",
                    (error, ventana),
                )
        conexion_bd.commit()

        reapertura = cola.reabrir_temporales(conexion_bd, fuente="bdns")

        assert reapertura.reabiertas == (("2026-01-30", temporal),)
        assert reapertura.se_quedan == (("2026-01-31", "KeyError: 'x'"),)
        reabierta = _fila(conexion_bd, "bdns", "2026-01-30")
        assert (reabierta["estado"], reabierta["intentos"], reabierta["ultimo_error"]) == ("pendiente", 0, None)
        assert _fila(conexion_bd, "bdns", "2026-01-31")["estado"] == "dead_letter"
        assert _fila(conexion_bd, "bdns", "2026-02-01")["estado"] == "pendiente"

    @pytest.mark.usefixtures("conexion_migrada")
    def test_un_fallido_con_causa_de_transporte_no_se_toca(self, conexion_bd):
        """Sólo el `dead_letter` vuelve: un `fallido` ya se reclama solo cuando
        vence su espera, y reabrirlo ahora se saltaría esa espera."""
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30"])
        error = "ReadTimeout: lectura agotada; 1 de 1 días fallaron: 2026-01-30"
        with conexion_bd.cursor() as cur:
            cur.execute(
                "UPDATE cola_de_trabajo SET estado = 'fallido', intentos = 2,"
                " ultimo_error = %s WHERE fuente = 'bdns' AND ventana = '2026-01-30'",
                (error,),
            )
        conexion_bd.commit()

        reapertura = cola.reabrir_temporales(conexion_bd, fuente="bdns")

        assert reapertura.reabiertas == ()
        assert reapertura.se_quedan == ()
        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert (fila["estado"], fila["intentos"], fila["ultimo_error"]) == ("fallido", 2, error)

    @pytest.mark.usefixtures("conexion_migrada")
    def test_reabre_una_respuesta_invalida(self, conexion_bd):
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30"])
        error = "RespuestaInvalida: cuerpo truncado; 1 de 1 días fallaron: 2026-01-30"
        with conexion_bd.cursor() as cur:
            cur.execute(
                "UPDATE cola_de_trabajo SET estado = 'dead_letter', intentos = 5,"
                " ultimo_error = %s WHERE fuente = 'bdns' AND ventana = '2026-01-30'",
                (error,),
            )
        conexion_bd.commit()

        reapertura = cola.reabrir_temporales(conexion_bd, fuente="bdns")

        assert reapertura.reabiertas == (("2026-01-30", error),)
        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert (fila["estado"], fila["intentos"]) == ("pendiente", 0)

    def test_las_causas_temporales_son_la_forma_y_el_transporte(self):
        assert {"RespuestaInvalida", "TransportError", "ConnectError", "ReadTimeout"} <= cola.CAUSAS_TEMPORALES
        assert cola.CAUSAS_TEMPORALES.isdisjoint(
            {"BloqueoWAF", "AusenciaEsperada", "ClienteParado", "SumarioIlegible", "KeyError"}
        )


# ----------------------------------------------------------- procesar (O1-C5)


class TestProcesarBdns:
    def test_un_dia_que_se_desplaza_a_mitad_de_pasada_queda_fallido_y_no_hecho(
        self, correr, conexion_bd, monkeypatch
    ):
        """ING-1 de la revisión local del 2026-11-13: antes de la guarda, ese
        día cerraba el barrido como `ingerida` y la cola lo daba por `hecho`.
        Ahora lleva su motivo en `ultimo_error` y se reintenta."""
        monkeypatch.setattr(
            barrido, "barrer", functools.partial(barrido.barrer, page_size=2)
        )
        fuente = fuente_con((ENERO_31,))
        fuente.alterar = desplazar_la_pagina_1(ENERO_31.isoformat())
        correr(None, "encolar", "bdns", "2026-01-31", "2026-01-31")

        codigo, out, _, _ = correr(fuente, "procesar", "bdns")

        assert out.splitlines()[0].startswith("bdns 2026-01-31: fallido")
        assert codigo == 1
        fila = _fila(conexion_bd, "bdns", "2026-01-31")
        assert fila["estado"] == "fallido"
        assert "mismo registro" in fila["ultimo_error"]
        libro = [o for o in observaciones(conexion_bd) if o["ventana"] == "2026-01-31"]
        assert [o["accion"] for o in libro] == ["fallo"]

    def test_un_dia_limpio_hecho_y_uno_cortado_fallido_con_su_motivo(
        self, correr, conexion_bd
    ):
        """O1-C5 y la mitad roja de O1-C10."""
        fuente = fuente_con((ENERO_30, ENERO_31))
        fuente.alterar = _cortar(ENERO_31.isoformat())
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-31")

        codigo, out, _, clientes = correr(fuente, "procesar", "bdns")

        lineas = out.splitlines()
        assert lineas[0] == "bdns 2026-01-30: hecho (intentos 1)"
        m = re.fullmatch(
            r"bdns 2026-01-31: fallido, disponible (\S+) \(intentos 1\)", lineas[1]
        )
        assert m is not None, lineas[1]
        assert codigo == 1, "un día fallido deja la salida en 1"
        assert clientes == 1, "un Cliente por proceso, no uno por día"

        # El día limpio: `hecho` en la cola **y** su fila en el libro, que
        # sólo puede haber escrito `barrer` -- la cola no conoce `conteos_dia`
        # --, y la sonda llegó de verdad a la fuente.
        hecho = _fila(conexion_bd, "bdns", "2026-01-30")
        assert hecho["estado"] == "hecho"
        assert hecho["ultimo_error"] is None
        assert hecho["reclamada_en"] is None
        libro = [o for o in observaciones(conexion_bd) if o["ventana"] == "2026-01-30"]
        assert [o["accion"] for o in libro] == ["ingerida"]
        assert libro[0]["total_elements"] == 5
        assert "2026-01-30" in fuente.sondas

        # El día cortado: `fallido`, un intento, el motivo de salida del
        # barrido en `ultimo_error` y la hora impresa es la de la fila.
        fallido = _fila(conexion_bd, "bdns", "2026-01-31")
        assert fallido["estado"] == "fallido"
        assert fallido["intentos"] == 1
        assert "fallaron: 2026-01-31" in fallido["ultimo_error"]
        assert "constan fallidos en el libro: 2026-01-31" in fallido["ultimo_error"]
        assert datetime.fromisoformat(m.group(1)) == fallido["disponible_en"]
        # El libro tiene su `fallo` con el diagnóstico del transporte.
        libro = [o for o in observaciones(conexion_bd) if o["ventana"] == "2026-01-31"]
        assert [o["accion"] for o in libro] == ["fallo"]
        assert "ConnectError" in libro[0]["error"]

        # El reparto de las ventanas procesadas, en pares, y después lo que la
        # cola tiene sin cerrar: el día cortado, en espera.
        assert lineas[2] == (
            "pendiente: 0/2 [ventanas procesadas]; "
            "en_curso: 0/2 [ventanas procesadas]; "
            "hecho: 1/2 [ventanas procesadas]; "
            "fallido: 1/2 [ventanas procesadas]; "
            "dead_letter: 0/2 [ventanas procesadas]; "
            "sin_encolar: 0/2 [ventanas procesadas]"
        )
        assert lineas[3] == "nada reclamable: 1/1 fallido, 0/1 en_curso, 0/1 dead_letter [dias sin cerrar de bdns]"
        assert lineas[4].startswith("  2026-01-31 fallido (intentos 1): disponible ")

    def test_un_fallido_en_espera_no_se_reclama_y_la_salida_lo_nombra(
        self, correr, conexion_bd
    ):
        """Diseño T1 §1.6 y §2.3. Antes salía 0 con `nada que procesar` sobre
        una cola con un día atascado. Ahora no se pide nada a la fuente, la
        última línea dice lo que la base tiene sin cerrar y la salida es 1."""
        fuente = fuente_con((ENERO_30,))
        fuente.alterar = _cortar(ENERO_30.isoformat())
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")
        correr(fuente, "procesar", "bdns")
        sondas = len(fuente.sondas)

        codigo, out, _, _ = correr(fuente, "procesar", "bdns")

        assert codigo == 1
        lineas = out.splitlines()
        assert lineas[0] == "nada reclamable: 1/1 fallido, 0/1 en_curso, 0/1 dead_letter [dias sin cerrar de bdns]"
        assert lineas[1].startswith("  2026-01-30 fallido (intentos 1): disponible ")
        assert len(fuente.sondas) == sondas, "no se pidió nada a la fuente"

        with _cliente_de(fuente) as cliente:
            pasada = cola.procesar(conexion_bd, cliente, fuente="bdns", maximo=None)
        assert pasada.limpio is False
        assert pasada.cerradas == ()
        assert [(f.ventana, f.estado, f.reclamable) for f in pasada.sin_cerrar] == [
            ("2026-01-30", "fallido", False)
        ]

    def test_todo_hecho_sale_0(self, correr, conexion_bd):
        """O1-C10, la mitad verde."""
        fuente = fuente_con((ENERO_30, ENERO_31))
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-31")

        codigo, out, _, _ = correr(fuente, "procesar", "bdns")

        assert codigo == 0, out
        assert "bdns 2026-01-30: hecho (intentos 1)" in out
        assert "bdns 2026-01-31: hecho (intentos 1)" in out
        assert "hecho: 2/2 [ventanas procesadas]" in out

    def test_una_cola_vacia_sale_0_con_nada_que_procesar(self, correr, conexion_bd):
        """O1-C10, la tercera: sobre una base virgen `procesar` aplica las
        migraciones, no encuentra nada y no llega a pedir nada."""
        codigo, out, _, _ = correr(FuenteFalsa(), "procesar", "bdns")

        assert codigo == 0
        assert out.strip() == "nada que procesar"

    @pytest.mark.usefixtures("conexion_migrada")
    def test_el_quinto_fallo_es_dead_letter_y_sale_1(self, correr, conexion_bd):
        """O1-C10 con `dead_letter`: cuatro fallos anotados a mano, en el
        pasado, para que el quinto lo produzca `procesar`."""
        antes = datetime(2025, 1, 1, tzinfo=timezone.utc)
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30"], ahora=antes)
        conexion_bd.commit()
        for n in range(db_cola.MAXIMO_INTENTOS - 1):
            instante = antes + timedelta(days=n)
            [trabajo] = db_cola.reclamar(conexion_bd, fuente="bdns", ahora=instante)
            db_cola.fallar(conexion_bd, trabajo, error="caída previa", ahora=instante)

        fuente = fuente_con((ENERO_30,))
        fuente.alterar = _cortar(ENERO_30.isoformat())
        codigo, out, _, _ = correr(fuente, "procesar", "bdns")

        assert codigo == 1
        assert out.splitlines()[0] == "bdns 2026-01-30: dead_letter (intentos 5)"
        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert fila["estado"] == "dead_letter"
        assert fila["intentos"] == db_cola.MAXIMO_INTENTOS

    def test_una_parada_dura_devuelve_el_dia_sin_gastar_intento_y_sube(
        self, correr, conexion_bd, monkeypatch
    ):
        """Diseño T1 §2.4, DT1-3 (cambia la nota (c) del diseño O1). Contar el
        intento resolvería la parada por agotamiento a la quinta corrida; el
        día vuelve a `pendiente` y la excepción sale, cruda, del proceso."""
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        def explota(conn, cliente, *, desde, hasta, **resto):
            raise paginas_redactadas.ContenidoAlterado("bytes que no se hashearon")

        monkeypatch.setattr(barrido, "barrer", explota)
        with pytest.raises(paginas_redactadas.ContenidoAlterado):
            correr(FuenteFalsa(), "procesar", "bdns")

        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert fila["estado"] == "pendiente"
        assert fila["intentos"] == 0
        assert fila["ultimo_error"] is None
        assert fila["reclamada_en"] is None

    def test_una_persona_en_l0_devuelve_el_dia_y_no_lleva_la_persona_a_ningun_texto(
        self, correr, conexion_bd, monkeypatch, capsys
    ):
        """B7 de la revisión del 2026-10-15, con la parada dura del diseño T1
        §2.4. Con el filtro de alcance desconectado, la guarda de verdad salta
        sobre una persona inventada en la posición 2 de la página 0. El día
        vuelve a `pendiente` sin gastar un intento y sin escribir
        `ultimo_error`, la excepción sube, y ni el NIF enmascarado ni el
        nombre llegan a la fila, a la excepción ni a la salida."""
        monkeypatch.setattr(
            bdns, "filtrar_personas_fisicas", lambda registros_: (registros_, 0)
        )
        con_persona = registros(ENERO_30, 4)
        con_persona[2] = {**con_persona[2], "beneficiario": "****1234* NOMBRE INVENTADO"}
        fuente = FuenteFalsa({ENERO_30.isoformat(): con_persona})
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        with pytest.raises(paginas_redactadas.PersonaFisicaEnL0) as info:
            correr(fuente, "procesar", "bdns")
        salida = capsys.readouterr().out

        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert (fila["estado"], fila["intentos"], fila["ultimo_error"]) == ("pendiente", 0, None)
        assert "página 0" in str(info.value)
        assert "posición 2" in str(info.value)
        assert "bdns 2026-01-30: pendiente, devuelto sin gastar un intento" in salida
        for texto in (str(info.value), salida):
            assert "****1234*" not in texto
            assert "NOMBRE INVENTADO" not in texto

    def test_un_error_que_el_barrido_no_espera_falla_el_dia_y_sigue_con_el_siguiente(
        self, correr, conexion_bd, monkeypatch
    ):
        """El día envenenado (diseño T1 §1.5, §2.3): antes la fila se quedaba
        `en_curso` tres horas, el día se reclamaba primero en cada corrida y la
        tumbaba otra vez sin llegar nunca a `dead_letter`. Ahora se deshace lo
        del día, se anota el intento con `describir(exc)` y se reclama el
        siguiente."""
        original = barrido.barrer

        def envenenado(conn, cliente, *, desde, hasta, **resto):
            if desde == ENERO_30:
                raise KeyError("una clave que el barrido no esperaba")
            return original(conn, cliente, desde=desde, hasta=hasta, **resto)

        monkeypatch.setattr(barrido, "barrer", envenenado)
        fuente = fuente_con((ENERO_30, ENERO_31))
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-31")

        codigo, out, _, _ = correr(fuente, "procesar", "bdns")

        assert codigo == 1
        envenenada = _fila(conexion_bd, "bdns", "2026-01-30")
        assert envenenada["estado"] == "fallido"
        assert envenenada["intentos"] == 1
        assert envenenada["ultimo_error"] == "KeyError: 'una clave que el barrido no esperaba'"
        assert _fila(conexion_bd, "bdns", "2026-01-31")["estado"] == "hecho"
        assert "bdns 2026-01-31: hecho (intentos 1)" in out

    def test_un_corte_de_la_sonda_pone_su_causa_al_principio_de_ultimo_error(
        self, correr, conexion_bd
    ):
        """Diseño T1 §2.3, DT1-5: la causa que el libro anotó va delante de los
        motivos, para que `reabrir_temporales` sepa si un reintento la cambia."""
        fuente = fuente_con((ENERO_30,))
        fuente.alterar = _cortar(ENERO_30.isoformat())
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        correr(fuente, "procesar", "bdns")

        error = _fila(conexion_bd, "bdns", "2026-01-30")["ultimo_error"]
        assert error.startswith("ConnectError: ; ")
        assert "fallaron: 2026-01-30" in error

    @pytest.mark.usefixtures("conexion_migrada")
    def test_un_bloqueo_en_el_dia_2_de_3_devuelve_el_dia_y_para_la_pasada(
        self, conexion_bd, capsys
    ):
        """Diseño T1 §2.1 y §2.3, DT1-2. El día 1 queda `hecho`; el 2, donde el
        WAF bloqueó la sonda, vuelve a `pendiente` sin gastar un intento y con
        su fila `fallo` en el libro; el 3 no se pide; la pasada dice por qué
        se paró y no sale limpia."""
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30", "2026-01-31", "2026-02-01"])
        conexion_bd.commit()

        def alterar(peticion, cuerpo):
            if peticion.ventana == "2026-01-31":
                return httpx.Response(200, content=b"<html>Rechazada</html>")
            return cuerpo

        fuente = fuente_con((ENERO_30, ENERO_31, FEBRERO_1))
        fuente.alterar = alterar
        with _cliente_de(fuente) as cliente:
            pasada = cola.procesar(conexion_bd, cliente, fuente="bdns", maximo=None)

        assert pasada.parada is not None
        assert pasada.parada.motivo == PARADA_POR_BLOQUEO
        assert pasada.cerradas == (("2026-01-30", "hecho"),)
        assert pasada.devueltas == ("2026-01-31",)
        assert pasada.limpio is False
        assert fuente.sondas == ["2026-01-30", "2026-01-31"]
        assert _fila(conexion_bd, "bdns", "2026-01-30")["estado"] == "hecho"
        devuelta = _fila(conexion_bd, "bdns", "2026-01-31")
        assert (devuelta["estado"], devuelta["intentos"]) == ("pendiente", 0)
        assert _fila(conexion_bd, "bdns", "2026-02-01")["estado"] == "pendiente"
        libro = [o for o in observaciones(conexion_bd) if o["ventana"] == "2026-01-31"]
        assert [o["accion"] for o in libro] == ["fallo"]
        assert "cliente parado por bloqueo; " in capsys.readouterr().out

    @pytest.mark.usefixtures("conexion_migrada")
    def test_un_cliente_que_ya_venia_parado_no_deja_la_pasada_limpia(self, conexion_bd):
        """Una pasada sobre una cola vacía con un cliente parado de antes no
        cierra ni devuelve nada, y aun así no es limpia: el cliente no puede
        pedir, y la salida de `procesar` no puede ser 0."""
        with _cliente_de(fuente_con(())) as cliente:
            cliente._parar(PARADA_POR_BLOQUEO, "https://ejemplo.test/ruta")
            pasada = cola.procesar(conexion_bd, cliente, fuente="bdns", maximo=None)

        assert pasada.parada is not None
        assert (pasada.cerradas, pasada.devueltas, pasada.sin_cerrar) == ((), (), ())
        assert pasada.limpio is False

    @pytest.mark.usefixtures("conexion_migrada")
    def test_un_barrido_que_para_el_cliente_y_luego_lanza_devuelve_el_dia(
        self, conexion_bd, monkeypatch
    ):
        """El cliente parado manda sobre la excepción: un `barrer` que lo para
        y después lanza una `Exception` corriente devuelve el día sin gastar
        un intento, no lo falla."""
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30"])
        conexion_bd.commit()

        def para_y_explota(conn, cliente, *, desde, hasta, **resto):
            cliente._parar(PARADA_POR_BLOQUEO, "https://ejemplo.test/ruta")
            raise RuntimeError("tras el bloqueo")

        monkeypatch.setattr(barrido, "barrer", para_y_explota)
        with _cliente_de(fuente_con(())) as cliente:
            pasada = cola.procesar(conexion_bd, cliente, fuente="bdns", maximo=None)

        assert pasada.devueltas == ("2026-01-30",)
        assert pasada.cerradas == ()
        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert (fila["estado"], fila["intentos"], fila["ultimo_error"]) == ("pendiente", 0, None)

    @pytest.mark.usefixtures("conexion_migrada")
    def test_un_dia_devuelto_registra_los_intentos_que_ya_llevaba(self, conexion_bd):
        """El evento dice lo que dice la línea del comando: para un día devuelto,
        los fallos que lleva, no uno más."""
        antes = datetime(2025, 1, 1, tzinfo=timezone.utc)
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30"], ahora=antes)
        conexion_bd.commit()
        for n in range(2):
            instante = antes + timedelta(days=n)
            [trabajo] = db_cola.reclamar(conexion_bd, fuente="bdns", ahora=instante)
            db_cola.fallar(conexion_bd, trabajo, error="caída previa", ahora=instante)
        fuente = fuente_con((ENERO_30,))
        fuente.alterar = lambda peticion, cuerpo: httpx.Response(200, content=b"<html>Rechazada</html>")

        with capturado() as eventos, _cliente_de(fuente) as cliente:
            cola.procesar(conexion_bd, cliente, fuente="bdns", maximo=None)

        [trabajo] = eventos.de("cola.trabajo")
        assert trabajo["estado"] == "pendiente"
        assert trabajo["intentos"] == 2
        assert _fila(conexion_bd, "bdns", "2026-01-30")["intentos"] == 2

    @pytest.mark.usefixtures("conexion_migrada")
    def test_con_ventana_procesa_solo_sus_dias_y_no_juzga_los_de_fuera(self, conexion_bd):
        """Diseño T1 §2.3 y §9, respuesta 2: una corrida con ventana reclama
        sólo dentro, y lo que queda sin cerrar fuera de ella no la pone en
        rojo."""
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30", "2026-01-31"])
        conexion_bd.commit()
        fuente = fuente_con((ENERO_30, ENERO_31))

        with _cliente_de(fuente) as cliente:
            pasada = cola.procesar(
                conexion_bd, cliente, fuente="bdns", maximo=None,
                desde=ENERO_31, hasta=ENERO_31,
            )

        assert pasada.cerradas == (("2026-01-31", "hecho"),)
        assert fuente.sondas == ["2026-01-31"]
        assert _fila(conexion_bd, "bdns", "2026-01-30")["estado"] == "pendiente"
        assert pasada.sin_cerrar == ()
        assert pasada.limpio is True


class TestMaximo:
    def test_procesa_como_mucho_n_y_deja_el_resto_pendiente(self, correr, conexion_bd):
        fuente = fuente_con((ENERO_30, ENERO_31, FEBRERO_1))
        correr(None, "encolar", "bdns", "2026-01-30", "2026-02-01")

        codigo, out, _, _ = correr(fuente, "procesar", "bdns", "--maximo", "2")

        assert codigo == 0
        lineas = [linea for linea in out.splitlines() if linea.startswith("bdns ")]
        assert lineas == [
            "bdns 2026-01-30: hecho (intentos 1)",
            "bdns 2026-01-31: hecho (intentos 1)",
        ]
        assert "2026-02-01" not in fuente.sondas
        assert _fila(conexion_bd, "bdns", "2026-02-01")["estado"] == "pendiente"

    @pytest.mark.parametrize("valor", ["0", "-1", "dos"])
    def test_un_maximo_que_no_es_positivo_no_reclama_nada(
        self, correr, conexion_bd, valor
    ):
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        codigo, _, _, _ = correr(None, "procesar", "bdns", "--maximo", valor)

        assert codigo not in (0, None)
        assert _fila(conexion_bd, "bdns", "2026-01-30")["estado"] == "pendiente"


# ------------------------------------------- procesar sin parar (T2a, §9.3)

CINCO_DIAS = (ENERO_30, ENERO_31, FEBRERO_1, FEBRERO_2, FEBRERO_3)


def _encolar_cinco_dias(conn) -> None:
    db_cola.encolar(conn, fuente="bdns", ventanas=[d.isoformat() for d in CINCO_DIAS])
    conn.commit()


@pytest.mark.usefixtures("conexion_migrada")
class TestPararTrasFallidos:
    """Diseño T2 §2.4 y §9, respuesta 3: tres días seguidos cerrados `fallido`
    o `dead_letter` cortan la pasada, para que una caída de la fuente no gaste
    un intento de cada día de la ventana."""

    def test_tras_tres_dias_fallidos_seguidos_la_pasada_se_corta(self, conexion_bd, capsys):
        _encolar_cinco_dias(conexion_bd)
        fuente = fuente_con(CINCO_DIAS)
        fuente.alterar = _cortar(*(d.isoformat() for d in CINCO_DIAS))

        with _cliente_de(fuente) as cliente:
            pasada = cola.procesar(
                conexion_bd, cliente, fuente="bdns", maximo=None, parar_tras_fallidos=3
            )

        for dia in CINCO_DIAS[:3]:
            fila = _fila(conexion_bd, "bdns", dia.isoformat())
            assert (fila["estado"], fila["intentos"]) == ("fallido", 1), dia
        for dia in CINCO_DIAS[3:]:
            fila = _fila(conexion_bd, "bdns", dia.isoformat())
            assert (fila["estado"], fila["intentos"]) == ("pendiente", 0), dia
        assert {p.ventana for p in fuente.peticiones} == {
            "2026-01-30", "2026-01-31", "2026-02-01"
        }
        assert pasada.cortada is True
        assert pasada.limpio is False
        assert pasada.sin_cerrar == (), "una pasada cortada no lee lo que queda"
        assert "pasada cortada tras 3 dias seguidos fallidos" in capsys.readouterr().out

    def test_un_dia_hecho_reinicia_la_cuenta(self, conexion_bd):
        _encolar_cinco_dias(conexion_bd)
        fuente = fuente_con(CINCO_DIAS)
        fuente.alterar = _cortar(
            *(d.isoformat() for d in (ENERO_30, ENERO_31, FEBRERO_2, FEBRERO_3))
        )

        with _cliente_de(fuente) as cliente:
            pasada = cola.procesar(
                conexion_bd, cliente, fuente="bdns", maximo=None, parar_tras_fallidos=3
            )

        assert [estado for _, estado in pasada.cerradas] == [
            "fallido", "fallido", "hecho", "fallido", "fallido"
        ]
        assert pasada.cortada is False

    def test_un_dia_devuelto_no_cuenta_en_la_racha(self, conexion_bd):
        """Dos días cortados y un bloqueo en el tercero: el tercero vuelve a
        `pendiente` y no completa la racha de tres. Que tampoco la reinicie no
        se ve desde fuera: un día sólo se devuelve con el cliente parado o con
        una parada dura subiendo, y las dos acaban la pasada."""
        _encolar_cinco_dias(conexion_bd)
        cortar = _cortar(ENERO_30.isoformat(), ENERO_31.isoformat())

        def alterar(peticion, cuerpo):
            if peticion.ventana == FEBRERO_1.isoformat():
                return httpx.Response(200, content=b"<html>Rechazada</html>")
            return cortar(peticion, cuerpo)

        fuente = fuente_con(CINCO_DIAS)
        fuente.alterar = alterar
        with _cliente_de(fuente) as cliente:
            pasada = cola.procesar(
                conexion_bd, cliente, fuente="bdns", maximo=None, parar_tras_fallidos=3
            )

        assert pasada.cerradas == (("2026-01-30", "fallido"), ("2026-01-31", "fallido"))
        assert pasada.devueltas == ("2026-02-01",)
        assert pasada.parada is not None
        assert pasada.parada.motivo == PARADA_POR_BLOQUEO
        assert pasada.cortada is False

    def test_sin_parar_tras_fallidos_nada_cambia(self, conexion_bd):
        _encolar_cinco_dias(conexion_bd)
        fuente = fuente_con(CINCO_DIAS)
        fuente.alterar = _cortar(*(d.isoformat() for d in CINCO_DIAS))

        with _cliente_de(fuente) as cliente:
            pasada = cola.procesar(conexion_bd, cliente, fuente="bdns", maximo=None)

        assert [estado for _, estado in pasada.cerradas] == ["fallido"] * 5
        assert pasada.cortada is False

    @pytest.mark.parametrize("valor", [0, -1])
    def test_parar_tras_fallidos_menor_que_uno_se_rechaza(self, conexion_bd, valor):
        _encolar_cinco_dias(conexion_bd)
        fuente = fuente_con(CINCO_DIAS)

        with _cliente_de(fuente) as cliente, pytest.raises(ValueError, match="parar_tras_fallidos"):
            cola.procesar(
                conexion_bd, cliente, fuente="bdns", maximo=None, parar_tras_fallidos=valor
            )

        assert fuente.peticiones == []
        assert _fila(conexion_bd, "bdns", "2026-01-30")["estado"] == "pendiente"


def _dejar_en_curso(conn, fuente: str, ventana: str, *, fallos_previos: int = 0) -> None:
    """Deja `ventana` `en_curso` con `fallos_previos` fallos anotados, como la
    dejaría un proceso que la reclamó y murió."""
    antes = datetime(2025, 1, 1, tzinfo=timezone.utc)
    db_cola.encolar(conn, fuente=fuente, ventanas=[ventana], ahora=antes)
    conn.commit()
    for n in range(fallos_previos):
        instante = antes + timedelta(days=n)
        [trabajo] = db_cola.reclamar(conn, fuente=fuente, ahora=instante)
        db_cola.fallar(conn, trabajo, error="caída previa", ahora=instante)
    [trabajo] = db_cola.reclamar(conn, fuente=fuente)
    assert trabajo.ventana == ventana


@pytest.mark.usefixtures("conexion_migrada")
class TestCerrarHuerfanas:
    """Diseño T2 §2.4 y §9, respuesta 4: bajo el cerrojo de corrida ningún
    proceso vivo es dueño de un `en_curso`, así que cada uno cuesta un intento."""

    def test_cerrar_huerfanas_falla_el_dia_en_curso_con_un_intento(self, conexion_bd):
        _dejar_en_curso(conexion_bd, "bdns", "2026-01-30")
        _dejar_en_curso(conexion_bd, "boe", "2026-01-30")

        cerradas = cola.cerrar_huerfanas(conexion_bd, fuente="bdns")

        assert cerradas == ("2026-01-30",)
        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert (fila["estado"], fila["intentos"]) == ("fallido", 1)
        assert fila["ultimo_error"].startswith(f"{cola.CAUSA_INTERRUMPIDA}: ")
        assert fila["reclamada_en"] is None
        ajena = _fila(conexion_bd, "boe", "2026-01-30")
        assert (ajena["estado"], ajena["intentos"], ajena["ultimo_error"]) == ("en_curso", 0, None)

    def test_sin_filas_en_curso_no_hace_nada(self, conexion_bd):
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30", "2026-01-31"])
        conexion_bd.commit()

        assert cola.cerrar_huerfanas(conexion_bd, fuente="bdns") == ()
        assert _fila(conexion_bd, "bdns", "2026-01-30")["estado"] == "pendiente"

    def test_devuelve_los_dias_en_orden(self, conexion_bd):
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30", "2026-01-31"])
        conexion_bd.commit()
        db_cola.reclamar(conexion_bd, fuente="bdns", n=2)

        assert cola.cerrar_huerfanas(conexion_bd, fuente="bdns") == ("2026-01-30", "2026-01-31")

    def test_el_quinto_huerfano_queda_en_dead_letter_y_la_reapertura_semanal_no_lo_toca(
        self, conexion_bd
    ):
        _dejar_en_curso(conexion_bd, "bdns", "2026-01-30", fallos_previos=4)

        assert cola.cerrar_huerfanas(conexion_bd, fuente="bdns") == ("2026-01-30",)
        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert (fila["estado"], fila["intentos"]) == ("dead_letter", db_cola.MAXIMO_INTENTOS)

        reapertura = cola.reabrir_temporales(conexion_bd, fuente="bdns")

        assert reapertura.reabiertas == ()
        assert [ventana for ventana, _ in reapertura.se_quedan] == ["2026-01-30"]
        assert _fila(conexion_bd, "bdns", "2026-01-30")["estado"] == "dead_letter"
        assert cola.CAUSA_INTERRUMPIDA not in cola.CAUSAS_TEMPORALES
        assert cola.nombre_de_la_causa(fila["ultimo_error"]) == cola.CAUSA_INTERRUMPIDA


class TestProcesarBoe:
    def test_un_dia_completo_acaba_hecho_con_su_observacion(self, correr, conexion_bd):
        fuente = BoeFalso()
        fuente.publica(EL_2, 2)
        correr(None, "encolar", "boe", "2025-01-02", "2025-01-02")

        codigo, out, _, _ = correr(fuente, "procesar", "boe")

        assert codigo == 0, out
        assert out.splitlines()[0] == "boe 2025-01-02: hecho (intentos 1)"
        assert _fila(conexion_bd, "boe", "2025-01-02")["estado"] == "hecho"
        with conexion_bd.cursor() as cur:
            cur.execute("SELECT ventana, desenlace FROM observaciones_boe")
            assert cur.fetchall() == [("2025-01-02", "completo")]
        conexion_bd.rollback()
        assert fuente.sumarios_pedidos == ["2025-01-02"]

    def test_un_dia_cortado_acaba_fallido(self, correr, conexion_bd):
        fuente = BoeFalso()
        fuente.corte_de_red(EL_2)
        correr(None, "encolar", "boe", "2025-01-02", "2025-01-02")

        codigo, out, _, _ = correr(fuente, "procesar", "boe")

        assert codigo == 1
        assert out.splitlines()[0].startswith("boe 2025-01-02: fallido, disponible ")
        fila = _fila(conexion_bd, "boe", "2025-01-02")
        assert fila["estado"] == "fallido"
        assert "constan fallidos en el libro: 2025-01-02" in fila["ultimo_error"]


    def test_un_sumario_que_no_es_json_falla_el_dia_con_respuesta_invalida_y_sigue(
        self, correr, conexion_bd
    ):
        """RV-1, las dos mitades (diseño T1 §2.3 y §2.5): el día no tumba el
        proceso, queda `fallido` con la causa al principio de `ultimo_error`,
        y el día siguiente se procesa."""
        fuente = BoeFalso()
        fuente.no_es_json(EL_2)
        fuente.publica(EL_3, 1)
        correr(None, "encolar", "boe", "2025-01-02", "2025-01-03")

        codigo, _, _, _ = correr(fuente, "procesar", "boe")

        assert codigo == 1
        fila = _fila(conexion_bd, "boe", "2025-01-02")
        assert fila["estado"] == "fallido"
        assert fila["ultimo_error"].startswith(
            "RespuestaInvalida: el sumario del BOE de 2025-01-02 no es JSON"
        )
        assert _fila(conexion_bd, "boe", "2025-01-03")["estado"] == "hecho"
        assert fuente.sumarios_pedidos == ["2025-01-02", "2025-01-03"]

    def test_un_sumario_ilegible_falla_el_dia_bajo_la_cola_y_sigue(self, correr, conexion_bd):
        """Diseño T1 §2.3: `SumarioIlegible` aborta un `barrido_boe` a mano
        (D9-5), y bajo la cola es un intento fallido más."""
        fuente = BoeFalso()
        fuente.ilegible(EL_2)
        fuente.publica(EL_3, 1)
        correr(None, "encolar", "boe", "2025-01-02", "2025-01-03")

        codigo, _, _, _ = correr(fuente, "procesar", "boe")

        assert codigo == 1
        assert _fila(conexion_bd, "boe", "2025-01-02")["ultimo_error"].startswith("SumarioIlegible: ")
        assert _fila(conexion_bd, "boe", "2025-01-03")["estado"] == "hecho"


class TestRegistroDeEventos:
    """Cada día que sale de la cola deja un `cola.trabajo` con su estado al
    cerrarse y, si falló, el motivo que va a su fila (diseño
    2026-10-20-registro)."""

    def test_un_dia_hecho_es_info_y_uno_fallido_es_warning_con_el_motivo_de_su_fila(
        self, correr, conexion_bd
    ):
        fuente = fuente_con((ENERO_30, ENERO_31))
        fuente.alterar = _cortar(ENERO_31.isoformat())
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-31")

        with capturado() as eventos:
            correr(fuente, "procesar", "bdns")

        trabajos = eventos.de("cola.trabajo")
        assert [t["ventana"] for t in trabajos] == ["2026-01-30", "2026-01-31"]
        assert {t["fuente"] for t in trabajos} == {"bdns"}

        hecho, fallido = trabajos
        assert (hecho["level"], hecho["estado"]) == ("INFO", "hecho")
        assert hecho["intentos"] == 1
        assert hecho["error"] is None
        assert hecho["segundos"] >= 0

        assert (fallido["level"], fallido["estado"]) == ("WARNING", "fallido")
        assert fallido["intentos"] == 1
        fila = _fila(conexion_bd, "bdns", "2026-01-31")
        # El motivo del evento es el de la fila, motivos unidos con "; ".
        assert fallido["error"] == fila["ultimo_error"]
        assert "fallaron: 2026-01-31" in fallido["error"]
        assert "; " in fallido["error"]

    @pytest.mark.usefixtures("conexion_migrada")
    def test_el_quinto_fallo_se_registra_como_dead_letter_en_error(self, correr, conexion_bd):
        antes = datetime(2025, 1, 1, tzinfo=timezone.utc)
        db_cola.encolar(conexion_bd, fuente="bdns", ventanas=["2026-01-30"], ahora=antes)
        conexion_bd.commit()
        for n in range(db_cola.MAXIMO_INTENTOS - 1):
            instante = antes + timedelta(days=n)
            [trabajo] = db_cola.reclamar(conexion_bd, fuente="bdns", ahora=instante)
            db_cola.fallar(conexion_bd, trabajo, error="caída previa", ahora=instante)
        fuente = fuente_con((ENERO_30,))
        fuente.alterar = _cortar(ENERO_30.isoformat())

        with capturado() as eventos:
            correr(fuente, "procesar", "bdns")

        [trabajo] = eventos.de("cola.trabajo")
        assert trabajo["level"] == "ERROR"
        assert trabajo["estado"] == "dead_letter"
        assert trabajo["intentos"] == db_cola.MAXIMO_INTENTOS
        assert "constan fallidos en el libro: 2026-01-30" in trabajo["error"]

    def test_una_parada_dura_se_registra_pendiente_con_su_texto_antes_de_subir(
        self, correr, conexion_bd, monkeypatch
    ):
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        def explota(conn, cliente, *, desde, hasta, **resto):
            raise paginas_redactadas.ContenidoAlterado("bytes que no se hashearon")

        monkeypatch.setattr(barrido, "barrer", explota)
        with capturado() as eventos:
            with pytest.raises(paginas_redactadas.ContenidoAlterado):
                correr(FuenteFalsa(), "procesar", "bdns")

        [trabajo] = eventos.de("cola.trabajo")
        assert (trabajo["level"], trabajo["estado"]) == ("WARNING", "pendiente")
        assert trabajo["ventana"] == "2026-01-30"
        assert trabajo["error"] == "ContenidoAlterado: bytes que no se hashearon"

    def test_un_error_de_psycopg_no_lleva_su_mensaje_ni_al_evento_ni_a_la_fila(
        self, correr, conexion_bd, monkeypatch
    ):
        """AGENTS.md y el diseño del registro §2: ningún evento lleva un mensaje
        de psycopg, que puede citar una fila (`DETAIL: Failing row contains`) o
        el DSN. El día falla con la clase y el SQLSTATE, el mismo texto en la
        fila y en el evento."""
        marca = "Failing row contains (ESTO-NO-DEBE-SALIR)"
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        def explota(conn, cliente, *, desde, hasta, **resto):
            raise psycopg.errors.CheckViolation(marca)

        monkeypatch.setattr(barrido, "barrer", explota)
        with capturado() as eventos:
            correr(FuenteFalsa(), "procesar", "bdns")

        [trabajo] = eventos.de("cola.trabajo")
        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert trabajo["error"] == "CheckViolation (sqlstate 23514)"
        assert fila["ultimo_error"] == trabajo["error"]
        assert "ESTO-NO-DEBE-SALIR" not in eventos.texto
        assert "ESTO-NO-DEBE-SALIR" not in fila["ultimo_error"]

    def test_un_error_de_psycopg_sin_sqlstate_lleva_solo_la_clase(self):
        assert cola.texto_del_fallo(psycopg.OperationalError("host=db password=x")) == "OperationalError"

    @pytest.mark.parametrize(("ultimo_error", "clase"), [
        ("CheckViolation (sqlstate 23514)", "CheckViolation"),
        ("KeyError: 'nombre (x)'", "KeyError"),
        ("OperationalError", "OperationalError"),
        (None, ""),
    ])
    def test_la_clase_del_error_quita_el_mensaje_y_el_sqlstate(self, ultimo_error, clase):
        """Revisión final de T2a, 7: la clase sola, tanto de `describir` como
        de `texto_del_fallo`."""
        assert cola.clase_del_error(ultimo_error) == clase

    def test_un_dia_del_boe_lleva_su_fuente(self, correr, conexion_bd):
        fuente = BoeFalso()
        fuente.publica(EL_2, 2)
        correr(None, "encolar", "boe", "2025-01-02", "2025-01-02")

        with capturado() as eventos:
            correr(fuente, "procesar", "boe")

        [trabajo] = eventos.de("cola.trabajo")
        assert (trabajo["fuente"], trabajo["ventana"]) == ("boe", "2025-01-02")
        assert (trabajo["level"], trabajo["estado"]) == ("INFO", "hecho")


class TestTopePorFuente:
    def test_cabe_el_peor_dia_medido_con_cada_peticion_enviada_tres_veces(self):
        """Diseño T1 §1.2 y §2.3, medido en 5433 el 2026-11-11: el día BDNS
        más grande es 2025-11-03 con 220 páginas y la sonda, el del BOE
        2025-12-19 con 168 documentos, su sumario incluido. Tres veces cada
        uno (`reintentos=3`) tiene que caber."""
        assert set(cola.TOPE_POR_FUENTE) == {"bdns", "boe"}
        assert 3 * 221 < cola.TOPE_POR_FUENTE["bdns"]
        assert 3 * 168 < cola.TOPE_POR_FUENTE["boe"]


# ----------------------------------------------------------- estado (O1-C9)


class TestEstado:
    def test_sobre_una_base_sin_0021_sale_con_2_nombra_la_tabla_y_no_la_crea(
        self, correr, conexion_bd, tmp_path
    ):
        hasta_0020 = tmp_path / "migraciones"
        hasta_0020.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name < "0021":
                shutil.copy(fichero, hasta_0020 / fichero.name)
        aplicar(conexion_bd, hasta_0020)

        codigo, _, err, clientes = correr(None, "estado", "bdns", "2025-01-01", "2025-01-31")

        assert codigo == 2
        assert "cola_de_trabajo" in err
        assert clientes == 0
        with conexion_bd.cursor() as cur:
            cur.execute("SELECT to_regclass('cola_de_trabajo') IS NULL")
            assert cur.fetchone()[0] is True
        conexion_bd.rollback()

    def test_imprime_los_seis_grupos_sobre_el_rango_y_la_companera(
        self, correr, conexion_bd
    ):
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-31")
        correr(fuente_con((ENERO_30, ENERO_31)), "procesar", "bdns", "--maximo", "1")

        codigo, out, _, clientes = correr(None, "estado", "bdns", "2026-01-29", "2026-01-31")

        assert codigo == 0
        assert clientes == 0
        assert out.splitlines() == [
            "pendiente: 1/3 [dias del rango]",
            "en_curso: 0/3 [dias del rango]",
            "hecho: 1/3 [dias del rango]",
            "fallido: 0/3 [dias del rango]",
            "dead_letter: 0/3 [dias del rango]",
            "sin_encolar: 1/3 [dias del rango]",
            "concesiones/dias en dead_letter: 0/2 = 0.000%  [dias encolados de BDNS]",
        ]

    def test_el_boe_lee_la_companera_de_contratos(self, correr, conexion_bd):
        correr(None, "encolar", "boe", "2025-01-02", "2025-01-02")

        codigo, out, _, _ = correr(None, "estado", "boe", "2025-01-02", "2025-01-02")

        assert codigo == 0
        assert out.splitlines()[-1] == (
            "contratos/dias en dead_letter: 0/1 = 0.000%  [dias encolados del BOE]"
        )

    @pytest.mark.usefixtures("conexion_migrada")
    def test_no_aplica_migraciones(self, conexion_bd, monkeypatch):
        """`estado` nunca abre con `abrir`: ni cerrojo ni migraciones. Conduce
        `_main` sin la fixture `correr`, que parchea `abrir` con el doble y
        taparía este `_rota`."""

        def _rota(*args, **kwargs):
            raise AssertionError("cola estado no debe abrir con abrir")

        monkeypatch.setattr(cola, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        monkeypatch.setattr(cola, "abrir", _rota)
        monkeypatch.setattr(sys, "argv", ["cola", "estado", "bdns", "2025-01-01", "2025-01-02"])
        cola._main()  # no lanza SystemExit: `estado` sale con 0


# --------------------------------------------------------------- el uso


class TestUso:
    @pytest.mark.parametrize(
        "argv",
        [
            [],
            ["encolar"],
            ["encolar", "bdns_convocatorias", "2025-01-01", "2025-01-02"],
            ["encolar", "bdns", "2025-01-01"],
            ["procesar"],
            ["procesar", "bdns", "--maximo"],
            ["procesar", "bdns", "--max", "3"],
            ["estado", "boe"],
            ["borrar", "bdns", "2025-01-01", "2025-01-02"],
            ["reabrir", "bdns", "2025-01-01"],
            ["rebarrer", "bdns", "2025-01-01"],
            ["rebarrer", "bdns", "2025-01-01", "2025-02-30"],
            ["rebarrer", "bdns_convocatorias", "2025-01-01", "2025-01-02"],
            ["rebarrer", "bdns", "--maximo", "3"],
        ],
    )
    def test_un_uso_mal_escrito_no_abre_la_base(self, monkeypatch, argv):
        def _no(*args, **kwargs):
            raise AssertionError("un uso mal escrito no puede abrir la base")

        monkeypatch.setattr(cola, "conectar", _no)
        monkeypatch.setattr(cola, "abrir", _no)
        monkeypatch.setattr(sys, "argv", ["cola", *argv])
        with pytest.raises(SystemExit) as info:
            cola._main()
        assert "uso:" in str(info.value.code)

    def test_el_uso_nombra_rebarrer_entre_los_que_aplican_migraciones(self, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["cola"])
        with pytest.raises(SystemExit) as info:
            cola._main()
        uso = str(info.value.code)
        assert "python -m boe_agent.comandos.cola rebarrer bdns|boe AAAA-MM-DD AAAA-MM-DD" in uso
        assert "reabrir y rebarrer aplican las migraciones pendientes" in uso
