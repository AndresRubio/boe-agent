"""El conductor de la cola (`comandos/cola.py`, unidad O1, diseño
`2026-09-23-unidad-o1-cola-design.md` §2.4 y §5).

Cubre O1-C5 (un día limpio acaba `hecho` y su fila de `conteos_dia` la
escribió `barrer`; un día cuyo transporte se corta acaba `fallido` con el
motivo en `ultimo_error`), el mismo camino por el BOE, O1-C9 (`estado` sobre
una base sin `0021` sale con 2, nombra la tabla y no la crea), O1-C10 (salida
1 / 0 / `nada que procesar`), que `procesar` respeta `--maximo` y, de la
revisión del 2026-10-15, B1 (`rebarrer` vuelve a barrer un día `hecho`) y
B7 (`PersonaFisicaEnL0` se anota en `ultimo_error` sin la persona).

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

import re
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from tests.apoyo.registro import capturado
from tests.comandos.test_barrido import (
    ENERO_30,
    ENERO_31,
    FEBRERO_1,
    ConexionQueNoSeCierra,
    FuenteFalsa,
    fuente_con,
    observaciones,
    registros,
)
from tests.comandos.test_barrido_boe import EL_2, BoeFalso

from boe_agent.comandos import barrido, cola
from boe_agent.db import cola as db_cola
from boe_agent.db import paginas_redactadas
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes import bdns
from boe_agent.red.cliente import Cliente

pytestmark = pytest.mark.db


def _cortar(ventana: str):
    """Un `alterar` para `FuenteFalsa` que corta el transporte en `ventana`:
    `ConnectError` no es `ErrorIngesta`, y con `reintentos=1` el `Cliente`
    lo relanza crudo a la primera."""

    def alterar(peticion, cuerpo):
        if peticion.ventana == ventana:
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

        monkeypatch.setattr(cola, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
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


# ----------------------------------------------------------- procesar (O1-C5)


class TestProcesarBdns:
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

        # La línea final: el reparto de las ventanas procesadas, en pares.
        assert lineas[-1] == (
            "pendiente: 0/2 [ventanas procesadas]; "
            "en_curso: 0/2 [ventanas procesadas]; "
            "hecho: 1/2 [ventanas procesadas]; "
            "fallido: 1/2 [ventanas procesadas]; "
            "dead_letter: 0/2 [ventanas procesadas]; "
            "sin_encolar: 0/2 [ventanas procesadas]"
        )

    def test_el_fallido_no_se_vuelve_a_reclamar_antes_de_su_espera(
        self, correr, conexion_bd
    ):
        fuente = fuente_con((ENERO_30,))
        fuente.alterar = _cortar(ENERO_30.isoformat())
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")
        correr(fuente, "procesar", "bdns")
        sondas = len(fuente.sondas)

        codigo, out, _, _ = correr(fuente, "procesar", "bdns")

        assert codigo == 0
        assert out.strip() == "nada que procesar"
        assert len(fuente.sondas) == sondas, "no se pidió nada a la fuente"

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

    def test_un_bug_del_barrido_se_anota_y_sube(self, correr, conexion_bd, monkeypatch):
        """`BUGS_QUE_NO_SE_ANOTAN`: el día queda `fallido` con el texto del
        bug y la excepción sale, cruda, del proceso."""
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        def explota(conn, cliente, *, desde, hasta):
            raise paginas_redactadas.ContenidoAlterado("bytes que no se hashearon")

        monkeypatch.setattr(barrido, "barrer", explota)
        with pytest.raises(paginas_redactadas.ContenidoAlterado):
            correr(FuenteFalsa(), "procesar", "bdns")

        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert fila["estado"] == "fallido"
        assert fila["ultimo_error"] == "ContenidoAlterado: bytes que no se hashearon"

    def test_una_persona_en_l0_se_anota_sin_la_persona(
        self, correr, conexion_bd, monkeypatch
    ):
        """B7 de la revisión del 2026-10-15: `PersonaFisicaEnL0` es un bug
        que se anota con `fallar`, y lo anotado va a `ultimo_error`, una
        columna sin guarda de máscara. Con el filtro de alcance
        desconectado -- la forma verosímil del fallo -- la guarda de verdad
        salta sobre una persona inventada en la posición 2 de la página 0, y
        ni su NIF enmascarado ni su nombre llegan a la fila ni a la
        excepción que sube."""
        monkeypatch.setattr(
            bdns, "filtrar_personas_fisicas", lambda registros_: (registros_, 0)
        )
        con_persona = registros(ENERO_30, 4)
        con_persona[2] = {**con_persona[2], "beneficiario": "****1234* NOMBRE INVENTADO"}
        fuente = FuenteFalsa({ENERO_30.isoformat(): con_persona})
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        with pytest.raises(paginas_redactadas.PersonaFisicaEnL0) as info:
            correr(fuente, "procesar", "bdns")

        fila = _fila(conexion_bd, "bdns", "2026-01-30")
        assert fila["estado"] == "fallido"
        assert fila["ultimo_error"].startswith("PersonaFisicaEnL0: ")
        assert "página 0" in fila["ultimo_error"]
        assert "posición 2" in fila["ultimo_error"]
        for texto in (fila["ultimo_error"], str(info.value)):
            assert "****1234*" not in texto
            assert "NOMBRE INVENTADO" not in texto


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

    def test_un_bug_del_barrido_se_registra_fallido_con_su_texto_antes_de_subir(
        self, correr, conexion_bd, monkeypatch
    ):
        correr(None, "encolar", "bdns", "2026-01-30", "2026-01-30")

        def explota(conn, cliente, *, desde, hasta):
            raise paginas_redactadas.ContenidoAlterado("bytes que no se hashearon")

        monkeypatch.setattr(barrido, "barrer", explota)
        with capturado() as eventos:
            with pytest.raises(paginas_redactadas.ContenidoAlterado):
                correr(FuenteFalsa(), "procesar", "bdns")

        [trabajo] = eventos.de("cola.trabajo")
        assert (trabajo["level"], trabajo["estado"]) == ("WARNING", "fallido")
        assert trabajo["ventana"] == "2026-01-30"
        assert trabajo["error"] == "ContenidoAlterado: bytes que no se hashearon"

    def test_un_dia_del_boe_lleva_su_fuente(self, correr, conexion_bd):
        fuente = BoeFalso()
        fuente.publica(EL_2, 2)
        correr(None, "encolar", "boe", "2025-01-02", "2025-01-02")

        with capturado() as eventos:
            correr(fuente, "procesar", "boe")

        [trabajo] = eventos.de("cola.trabajo")
        assert (trabajo["fuente"], trabajo["ventana"]) == ("boe", "2025-01-02")
        assert (trabajo["level"], trabajo["estado"]) == ("INFO", "hecho")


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
    def test_no_aplica_migraciones(self, correr, conexion_bd, monkeypatch):

        def _rota(*args, **kwargs):
            raise AssertionError("cola estado no debe aplicar migraciones")

        monkeypatch.setattr(cola, "aplicar", _rota)
        codigo, _, _, _ = correr(None, "estado", "bdns", "2025-01-01", "2025-01-02")
        assert codigo == 0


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
