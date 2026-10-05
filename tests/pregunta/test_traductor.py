"""El cliente de Ollama (diseño §5.4), contra un transporte falso: ni red ni modelo."""

import json

import httpx
import pytest

from boe_agent.pregunta.traductor import (
    FORMATO, Mensaje, ModeloNoResponde, SalidaNoValida, TraductorOllama,
)

URL = "http://localhost:11434"
MENSAJES = [Mensaje("system", "s"), Mensaje("user", "¿cuántas?")]


def _traductor(manejador) -> tuple[TraductorOllama, list]:
    pedidas = []

    def registrar(peticion):
        pedidas.append(peticion)
        return manejador(peticion)

    cliente = httpx.Client(transport=httpx.MockTransport(registrar))
    return TraductorOllama(URL, "qwen2.5-coder:7b", cliente=cliente), pedidas


def _respuesta(contenido: str, tokens=1234):
    return lambda _p: httpx.Response(
        200, json={"message": {"role": "assistant", "content": contenido},
                   "prompt_eval_count": tokens, "done": True})


def test_una_respuesta_buena():
    t, pedidas = _traductor(_respuesta(json.dumps({"sql": "SELECT 1", "explicacion": "uno"})))
    r = t.traducir(MENSAJES, timeout=30)
    assert (r.sql, r.explicacion, r.tokens_prompt) == ("SELECT 1", "uno", 1234)
    cuerpo = json.loads(pedidas[0].content)
    assert pedidas[0].url == f"{URL}/api/chat"
    assert cuerpo["model"] == "qwen2.5-coder:7b"
    assert cuerpo["stream"] is False
    assert cuerpo["format"] == FORMATO
    assert cuerpo["keep_alive"] == -1
    assert cuerpo["think"] is False
    assert cuerpo["options"] == {"temperature": 0, "num_ctx": 8192}
    assert cuerpo["messages"] == [{"role": "system", "content": "s"},
                                  {"role": "user", "content": "¿cuántas?"}]


@pytest.mark.parametrize("sql", (None, "", "   "))
def test_sin_sql_es_none(sql):
    t, _ = _traductor(_respuesta(json.dumps({"sql": sql, "explicacion": "no se puede"})))
    assert t.traducir(MENSAJES, timeout=30).sql is None


@pytest.mark.parametrize("contenido", ("no es json", "[]", '{"sql": "SELECT 1"}',
                                       '{"sql": 3, "explicacion": "x"}'))
def test_una_salida_que_no_es_la_pedida(contenido):
    t, _ = _traductor(_respuesta(contenido, tokens=99))
    with pytest.raises(SalidaNoValida) as exc:
        t.traducir(MENSAJES, timeout=30)
    assert (exc.value.crudo, exc.value.tokens_prompt) == (contenido, 99)


def test_sin_conexion():
    def caido(peticion):
        raise httpx.ConnectError("rechazada", request=peticion)

    t, _ = _traductor(caido)
    with pytest.raises(ModeloNoResponde) as exc:
        t.traducir(MENSAJES, timeout=30)
    assert str(exc.value) == f"el modelo no responde en {URL}"


def test_tiempo_agotado():
    def lento(peticion):
        raise httpx.ReadTimeout("lento", request=peticion)

    t, _ = _traductor(lento)
    with pytest.raises(ModeloNoResponde):
        t.traducir(MENSAJES, timeout=1)


def test_un_modelo_que_no_esta_descargado():
    t, _ = _traductor(lambda _p: httpx.Response(404, json={"error": "model not found"}))
    with pytest.raises(ModeloNoResponde) as exc:
        t.traducir(MENSAJES, timeout=30)
    assert "model not found" in exc.value.detalle


@pytest.mark.parametrize("respuesta", (
    httpx.Response(200, text="<html>proxy</html>"),
    httpx.Response(200, json=[1, 2]),
    httpx.Response(200, json={"message": None}),
    httpx.Response(200, json={"message": {"content": None}}),
))
def test_un_200_sin_contenido_es_que_el_modelo_no_responde(respuesta):
    t, _ = _traductor(lambda _p: respuesta)
    with pytest.raises(ModeloNoResponde):
        t.traducir(MENSAJES, timeout=30)
