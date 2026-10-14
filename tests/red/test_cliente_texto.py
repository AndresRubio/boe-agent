"""La puerta de texto comparte la escalera con la de JSON, no una copia."""

import httpx
import pytest

from boe_agent.red.cliente import (
    AusenciaEsperada,
    BloqueoWAF,
    Cliente,
    RespuestaInvalida,
)

XML = b'<?xml version="1.0" encoding="UTF-8"?>\n<documento><metadatos/></documento>'


def _cliente(handler) -> Cliente:
    """Un Cliente sin pausa, con el transporte simulado que se le pase.

    Construye con `transport=` directamente en vez de crear el Cliente y
    reasignar `_http` después: `Cliente(pausa=0.0)` sin `transport` levanta
    `ValueError` en `_ritmo` (un cliente que "va a la fuente real" no puede
    bajar `pausa` por debajo de `PAUSA_POR_DEFECTO`), y esa comprobación
    corre en `__init__`, antes de que hubiera ocasión de sustituir `_http`.
    Pasando `transport` en la construcción, `va_a_la_fuente` es `False` y el
    cliente nace con `pausa=0.0` sin necesidad de pedirlo explícitamente.
    """
    return Cliente(transport=httpx.MockTransport(handler))


class TestLaPuertaDeTextoDevuelveElCuerpo:
    def test_devuelve_el_texto_decodificado(self):
        with _cliente(lambda _: httpx.Response(200, content=XML)) as cliente:
            assert cliente.get_texto("https://example.test/a") == XML.decode("utf-8")

    def test_devuelve_tambien_la_url_efectiva(self):
        with _cliente(lambda _: httpx.Response(200, content=XML)) as cliente:
            texto, url = cliente.get_texto_con_url(
                "https://example.test/a", params={"id": "BOE-B-2025-8957"}
            )
            assert texto == XML.decode("utf-8")
            # La procedencia es lo que de verdad salió, con sus parámetros.
            assert "id=BOE-B-2025-8957" in url


class TestLaEscaleraSigueSiendoLaMisma:
    @pytest.mark.parametrize("status", [200, 404])
    def test_forma_antes_que_estado_un_html_es_bloqueo_y_nunca_ausencia(self, status):
        """El criterio 8 de la unidad 7, que hasta la decisión B (2026-10-14)
        era un Scenario Outline de `unidad-7-el-conjunto-declarado-...`.

        Con 404 el peldaño del WAF tiene que ganarle al de la ausencia
        esperada **en esta puerta**: una puerta de texto con su propia copia
        de la escalera, y el 404 delante, sólo se ve aquí (el escenario del
        404 con la página del WAF de forma-antes-que-estado.feature entra por
        `get_json`). Y nunca como ausencia esperada: si `BloqueoWAF` heredara
        de `AusenciaEsperada`, el `except` del domingo de `recoger_dia` daría
        por día sin edición un bloqueo."""
        with _cliente(lambda _: httpx.Response(status, content=b"<html>Pagina Rechazada")) as cliente:
            with pytest.raises(BloqueoWAF) as excinfo:
                cliente.get_texto("https://example.test/a")
        assert not isinstance(excinfo.value, AusenciaEsperada)

    def test_un_404_es_ausencia_esperada(self):
        with _cliente(lambda _: httpx.Response(404, content=b"<response/>")) as cliente:
            with pytest.raises(AusenciaEsperada):
                cliente.get_texto("https://example.test/a")

    def test_un_cuerpo_vacio_con_200_no_es_un_dato(self):
        with _cliente(lambda _: httpx.Response(200, content=b"   ")) as cliente:
            with pytest.raises(RespuestaInvalida):
                cliente.get_texto("https://example.test/a")

    def test_un_500_es_respuesta_invalida(self):
        with _cliente(lambda _: httpx.Response(500, content=b"boom")) as cliente:
            with pytest.raises(RespuestaInvalida):
                cliente.get_texto("https://example.test/a")


class TestElTextoNoSeDecodificaALaBrava:
    def test_un_cuerpo_que_no_es_utf8_es_respuesta_invalida(self):
        # Los cuerpos de éxito son UTF-8. Caer a latin-1 aquí fabricaría
        # texto plausible a partir de bytes rotos, y el hash se calcularía
        # sobre esa fabricación.
        with _cliente(lambda _: httpx.Response(200, content=b"\xff\xfe no es utf-8")) as cliente:
            with pytest.raises(RespuestaInvalida):
                cliente.get_texto("https://example.test/a")


class TestUnSoloReloj:
    def test_la_puerta_de_texto_espera_su_turno_como_la_de_json(self):
        # El ritmo vive en la función que sale a la red. Si `get_texto` lo
        # esquivara, dos poblaciones de peticiones pacearían por separado y
        # el ritmo real contra el servicio público sería el doble.
        llamadas = []
        cliente = Cliente(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=XML))
        )
        original = cliente._esperar_turno
        cliente._esperar_turno = lambda: (llamadas.append(1), original())[1]
        with cliente:
            cliente.get_texto("https://example.test/a")
        assert llamadas == [1]
