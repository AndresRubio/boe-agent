"""El cliente de Ollama (diseño §5.4), contra un transporte falso: ni red ni modelo."""

import json

import httpx
import pytest

from boe_agent.pregunta.traductor import (
    FORMATO, NUM_PREDICT, Mensaje, ModeloNoResponde, SalidaNoValida, TraductorOllama,
    prompt_del_modelo,
)

URL = "http://localhost:11434"
MENSAJES = [Mensaje("system", "s"), Mensaje("user", "¿cuántas?")]


def _traductor(manejador, **opciones) -> tuple[TraductorOllama, list]:
    pedidas = []

    def registrar(peticion):
        pedidas.append(peticion)
        return manejador(peticion)

    cliente = httpx.Client(transport=httpx.MockTransport(registrar))
    return TraductorOllama(URL, "qwen2.5-coder:7b", cliente=cliente, **opciones), pedidas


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
    assert cuerpo["options"] == {"temperature": 0, "num_ctx": 8192, "num_predict": 512}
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


# --- A17: el tope de la salida ------------------------------------------------------------


def test_el_tope_de_la_salida_es_512_y_va_en_la_peticion():
    assert NUM_PREDICT == 512
    t, pedidas = _traductor(_respuesta(json.dumps({"sql": "SELECT 1", "explicacion": "uno"})))
    t.traducir(MENSAJES, timeout=30)
    assert json.loads(pedidas[0].content)["options"]["num_predict"] == 512


# --- DW-19: el prompt horneado en el modelo -------------------------------------------------

LARGOS = [Mensaje("system", "s"), Mensaje("user", "e1"), Mensaje("assistant", "r1"),
          Mensaje("user", "e2"), Mensaje("assistant", "r2"), Mensaje("user", "¿cuántas?")]


def test_omitir_envia_la_lista_sin_su_principio():
    t, pedidas = _traductor(_respuesta(json.dumps({"sql": "SELECT 1", "explicacion": "uno"})),
                            omitir=5)
    t.traducir(LARGOS, timeout=30)
    assert json.loads(pedidas[0].content)["messages"] == [
        {"role": "user", "content": "¿cuántas?"}]
    assert len(LARGOS) == 6  # la lista de quien llama no se toca


def test_sin_omitir_envia_todo():
    t, pedidas = _traductor(_respuesta(json.dumps({"sql": "SELECT 1", "explicacion": "uno"})))
    t.traducir(LARGOS, timeout=30)
    assert len(json.loads(pedidas[0].content)["messages"]) == 6


def test_omitir_tambien_con_el_reintento():
    # El flujo construye la lista entera con el reintento al final; sólo se corta el principio.
    t, pedidas = _traductor(_respuesta(json.dumps({"sql": "SELECT 1", "explicacion": "uno"})),
                            omitir=3)
    t.traducir(LARGOS + [Mensaje("assistant", "mal"), Mensaje("user", "corrige")], timeout=30)
    enviados = json.loads(pedidas[0].content)["messages"]
    assert [m["content"] for m in enviados] == ["e2", "r2", "¿cuántas?", "mal", "corrige"]


def _show(json_cuerpo):
    pedidas = []

    def manejador(peticion):
        pedidas.append(peticion)
        return httpx.Response(200, json=json_cuerpo)

    return httpx.Client(transport=httpx.MockTransport(manejador)), pedidas


def test_prompt_del_modelo_lee_system_y_messages():
    cliente, pedidas = _show({
        "system": "SIS", "messages": [{"role": "user", "content": "p"},
                                      {"role": "assistant", "content": "r"}],
        "modelfile": "...", "details": {}})
    assert prompt_del_modelo(URL + "/", "boe-demo-x:1", cliente=cliente) == (
        "SIS", (Mensaje("user", "p"), Mensaje("assistant", "r")))
    assert pedidas[0].method == "POST" and str(pedidas[0].url) == f"{URL}/api/show"
    assert json.loads(pedidas[0].content) == {"model": "boe-demo-x:1"}


def test_prompt_del_modelo_sin_messages_ni_system():
    cliente, _ = _show({"details": {}})
    assert prompt_del_modelo(URL, "m", cliente=cliente) == ("", ())
    cliente, _ = _show({"system": "S"})
    assert prompt_del_modelo(URL, "m", cliente=cliente) == ("S", ())


@pytest.mark.parametrize("cuerpo", (
    [1, 2], {"system": 3}, {"messages": "x"}, {"messages": [1]},
    {"messages": [{"role": "user"}]}, {"messages": [{"role": "user", "content": 5}]},
))
def test_prompt_del_modelo_con_un_cuerpo_mal_formado(cuerpo):
    cliente, _ = _show(cuerpo)
    with pytest.raises(ModeloNoResponde):
        prompt_del_modelo(URL, "m", cliente=cliente)


def test_prompt_del_modelo_con_un_cuerpo_que_no_es_json():
    cliente = httpx.Client(transport=httpx.MockTransport(
        lambda _p: httpx.Response(200, text="<html>")))
    with pytest.raises(ModeloNoResponde):
        prompt_del_modelo(URL, "m", cliente=cliente)


def test_prompt_del_modelo_con_404_o_sin_conexion():
    cliente = httpx.Client(transport=httpx.MockTransport(
        lambda _p: httpx.Response(404, json={"error": "model not found"})))
    with pytest.raises(ModeloNoResponde) as exc:
        prompt_del_modelo(URL, "m", cliente=cliente)
    assert "model not found" in exc.value.detalle

    def caido(peticion):
        raise httpx.ConnectError("rechazada", request=peticion)

    cliente = httpx.Client(transport=httpx.MockTransport(caido))
    with pytest.raises(ModeloNoResponde) as exc:
        prompt_del_modelo(URL, "m", cliente=cliente)
    assert str(exc.value) == f"el modelo no responde en {URL}"
