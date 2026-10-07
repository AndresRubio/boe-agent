"""Descargar el modelo de Ollama entre candidatos, sin Ollama ni base (enmienda A10)."""

import json

import httpx

from boe_agent.comandos.evaluar_preguntas import _descargar

URL = "http://ollama.test:11434"


def _cliente(listas, *, error=None):
    """Un cliente cuyo `/api/ps` contesta, en orden, cada lista de `listas`
    (la última se repite); apunta lo que le llega en `visto`."""
    visto = []
    pendientes = list(listas)

    def atender(peticion: httpx.Request) -> httpx.Response:
        if error is not None:
            raise error
        cuerpo = json.loads(peticion.content) if peticion.content else None
        visto.append((peticion.method, peticion.url.path, cuerpo))
        if peticion.url.path == "/api/ps":
            nombres = pendientes.pop(0) if len(pendientes) > 1 else pendientes[0]
            return httpx.Response(200, json={"models": [{"name": n} for n in nombres]})
        return httpx.Response(200, json={"done": True})

    return httpx.Client(transport=httpx.MockTransport(atender)), visto


def test_pide_keep_alive_cero_y_ve_ps_vacio():
    cliente, visto = _cliente([[]])
    dormidas = []
    assert _descargar(URL, "gemma4:latest", cliente=cliente, dormir=dormidas.append) == ()
    assert visto == [("POST", "/api/generate", {"model": "gemma4:latest", "keep_alive": 0}),
                     ("GET", "/api/ps", None)]
    assert dormidas == []


def test_espera_a_que_ps_se_vacie():
    cliente, visto = _cliente([["gemma4:latest"], ["gemma4:latest"], []])
    dormidas = []
    assert _descargar(URL, "gemma4:latest", cliente=cliente, pausa=0.5,
                      dormir=dormidas.append) == ()
    assert [v[1] for v in visto].count("/api/ps") == 3
    assert dormidas == [0.5, 0.5]


def test_si_nunca_se_vacia_devuelve_los_nombres():
    cliente, visto = _cliente([["gemma4:latest", "otro:1b"]])
    dormidas = []
    assert _descargar(URL, "gemma4:latest", cliente=cliente, esperas=5,
                      dormir=dormidas.append) == ("gemma4:latest", "otro:1b")
    assert [v[1] for v in visto].count("/api/ps") == 5
    assert len(dormidas) == 4  # no duerme tras la última consulta


def test_un_error_de_conexion_no_lanza():
    cliente, _ = _cliente([[]], error=httpx.ConnectError("caído"))
    assert _descargar(URL, "gemma4:latest", cliente=cliente, dormir=lambda s: None) == ("?",)
