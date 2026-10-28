# Phoenix traces for the model calls: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** one OpenTelemetry span per model call, viewable in a local Arize Phoenix, switched on by `BOE_TRAZAS_ENDPOINT` and off (and import-free) without it.

**Architecture:** a `TraductorTrazado` wrapper around the `Traductor` protocol, built by `instrumentar` in a new sibling helper `comandos/trazas.py`; the two call sites are `comandos/web.py` and `comandos/evaluar_preguntas.py`. Spec: [`2026-10-28-trazas-phoenix-design.md`](../specs/2026-10-28-trazas-phoenix-design.md).

**Tech Stack:** opentelemetry-sdk, opentelemetry-exporter-otlp-proto-http, openinference-semantic-conventions, in a new `trazas` extra that `dev` includes. Phoenix runs as a Docker container, never as a Python dependency.

## Global constraints

- Work in a git worktree off `main` (superpowers:using-git-worktrees), never on `main` itself.
- Python 3.12, `uv` only, never pip. `uv run ruff check` and `uv run mypy` must pass (the pre-commit hook runs both).
- `comandos/trazas.py` gets **no** `if __name__ == "__main__"` block: `tests/apoyo/test_puntos_de_entrada.py` pins the entry-point count at 22.
- Domain names in Spanish; `span`, `service.name` and the OpenInference attribute strings are external vocabulary and stay as the convention writes them.
- `BOE_TRAZAS_ENDPOINT` is never added to `despliegue/docker-compose.demo.yml` nor `despliegue/compose.aws.yml` (spec §4).
- No migration, no database access anywhere in this unit.
- Commit messages in Spanish, each ending with the trailer line `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`.
- Prose written into the repo follows the humanizer rules of AGENTS.md.

---

### Task 1: the `trazas` extra

**Files:**
- Modify: `pyproject.toml` (the `[project.optional-dependencies]` table, ~line 20)

**Interfaces:**
- Produces: importable `opentelemetry.sdk`, `opentelemetry.exporter.otlp.proto.http`, `openinference.semconv` in the dev environment. Every later task assumes them.

- [ ] Step 1: add the extra and put it inside `dev`

In `pyproject.toml`, inside `[project.optional-dependencies]`, add after the `web` list:

```toml
# Trazas de las llamadas al modelo (diseño 2026-10-28-trazas-phoenix): sólo
# las usa `comandos/trazas.py`, y sólo con `BOE_TRAZAS_ENDPOINT` puesto.
trazas = [
    "opentelemetry-sdk>=1.27",
    "opentelemetry-exporter-otlp-proto-http>=1.27",
    "openinference-semantic-conventions>=0.1.12",
]
```

and add `"boe-agent[trazas]",` to the `dev` list, right after `"boe-agent[web]",`.

- [ ] Step 2: sync and verify the environment resolves

Run: `uv sync --extra dev`
Expected: resolves and installs without error.

- [ ] Step 3: verify the OpenInference constant names

Run:

```bash
uv run python -c "from openinference.semconv.trace import MessageAttributes, OpenInferenceSpanKindValues, SpanAttributes; print(SpanAttributes.OPENINFERENCE_SPAN_KIND, SpanAttributes.LLM_MODEL_NAME, SpanAttributes.LLM_INPUT_MESSAGES, SpanAttributes.OUTPUT_VALUE, SpanAttributes.LLM_TOKEN_COUNT_PROMPT, SpanAttributes.LLM_TOKEN_COUNT_COMPLETION, SpanAttributes.LLM_INVOCATION_PARAMETERS, MessageAttributes.MESSAGE_ROLE, MessageAttributes.MESSAGE_CONTENT, OpenInferenceSpanKindValues.LLM.value)"
```

Expected output, space-separated: `openinference.span.kind llm.model_name llm.input_messages output.value llm.token_count.prompt llm.token_count.completion llm.invocation_parameters message.role message.content LLM`.

If any printed value differs, the printed value wins: use it in Task 3's constants (the cross-check test there compares against the package, so a mismatch would fail loudly anyway).

- [ ] Step 4: run the suite to confirm nothing moved

Run: `uv run pytest -n auto`
Expected: same pass count as before the change (4,633 at the time of writing; read the real number from the run).

- [ ] Step 5: commit

```bash
git add pyproject.toml uv.lock
git commit -m "El extra trazas: OpenTelemetry y los nombres OpenInference, dentro de dev

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 2: `tokens_respuesta` in `Traduccion`

**Files:**
- Modify: `src/boe_agent/pregunta/traductor.py` (dataclass `Traduccion` ~line 46, `traducir` ~line 123)
- Test: `tests/pregunta/test_traductor.py` (fixture `_respuesta` ~line 28)

**Interfaces:**
- Produces: `Traduccion.tokens_respuesta: int | None = None`, read from Ollama's `eval_count`. Task 3's wrapper reads it.

- [ ] Step 1: extend the response fixture and write the failing tests

In `tests/pregunta/test_traductor.py`, replace the `_respuesta` helper:

```python
def _respuesta(contenido: str, tokens=1234, fichas_respuesta=None):
    cuerpo = {"message": {"role": "assistant", "content": contenido},
              "prompt_eval_count": tokens, "done": True}
    if fichas_respuesta is not None:
        cuerpo["eval_count"] = fichas_respuesta
    return lambda _p: httpx.Response(200, json=cuerpo)
```

and add, after `test_una_respuesta_buena`:

```python
def test_las_fichas_de_la_respuesta():
    t, _ = _traductor(_respuesta(json.dumps({"sql": "SELECT 1", "explicacion": "uno"}),
                                 fichas_respuesta=55))
    assert t.traducir(MENSAJES, timeout=30).tokens_respuesta == 55


def test_sin_eval_count_las_fichas_de_la_respuesta_son_none():
    t, _ = _traductor(_respuesta(json.dumps({"sql": "SELECT 1", "explicacion": "uno"})))
    assert t.traducir(MENSAJES, timeout=30).tokens_respuesta is None
```

- [ ] Step 2: run them to verify they fail

Run: `uv run pytest tests/pregunta/test_traductor.py -q`
Expected: the two new tests FAIL with `AttributeError: ... 'tokens_respuesta'`; the rest pass.

- [ ] Step 3: implement

In `src/boe_agent/pregunta/traductor.py`:

1. `Traduccion` gains one field with a default, so the fakes other tests build keep working. The docstring line about tokens grows one clause:

```python
@dataclass(frozen=True)
class Traduccion:
    """Lo que el modelo contestó. `sql` es `None` si dice que los datos no
    pueden responder. `tokens_prompt` es el `prompt_eval_count` de Ollama y
    `tokens_respuesta` su `eval_count`."""

    sql: str | None
    explicacion: str
    crudo: str
    tokens_prompt: int | None
    tokens_respuesta: int | None = None
```

2. In `traducir`, the line `tokens = datos.get("prompt_eval_count")` gains a sibling and the return passes it:

```python
        tokens = datos.get("prompt_eval_count")
        fichas_respuesta = datos.get("eval_count")
```

```python
        return Traduccion(sql if sql and sql.strip() else None, objeto["explicacion"],
                          crudo, tokens, fichas_respuesta)
```

- [ ] Step 4: confirm no other `Traduccion(` call site needs touching

Run: `grep -rn "Traduccion(" src tests`
Expected: constructor calls elsewhere (test fakes) still type-check because the new field has a default. If any call passes five positional arguments already, stop and look: it would now mean something else.

- [ ] Step 5: run the tests

Run: `uv run pytest tests/pregunta/test_traductor.py -q && uv run mypy`
Expected: all pass, mypy clean.

- [ ] Step 6: commit

```bash
git add src/boe_agent/pregunta/traductor.py tests/pregunta/test_traductor.py
git commit -m "Traduccion lleva tokens_respuesta: el eval_count de Ollama, para las trazas

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 3: `TraductorTrazado`

**Files:**
- Create: `src/boe_agent/comandos/trazas.py`
- Create: `tests/comandos/test_trazas.py`

**Interfaces:**
- Consumes: `Traduccion` with `tokens_respuesta` (Task 2); `Mensaje`, `SalidaNoValida`, `Traductor`, `NUM_PREDICT` from `boe_agent.pregunta.traductor`.
- Produces: `TraductorTrazado(traductor: Traductor, tracer)`, satisfying the `Traductor` protocol; module constants `VARIABLE`, `CLASE_DE_TRAMO`, `MODELO`, `MENSAJES_DE_ENTRADA`, `SALIDA`, `FICHAS_PROMPT`, `FICHAS_RESPUESTA`, `PARAMETROS`. Task 4 adds `instrumentar` to the same module; Task 5 imports the module.

- [ ] Step 1: write the failing tests

Create `tests/comandos/test_trazas.py`:

```python
"""El envoltorio de trazas: un tramo OpenInference por llamada al modelo,
contra un exportador en memoria (diseño 2026-10-28-trazas-phoenix §3, §6)."""

import json

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from boe_agent.comandos import trazas
from boe_agent.pregunta.traductor import (
    Mensaje, ModeloNoResponde, SalidaNoValida, Traduccion,
)

MENSAJES = [Mensaje("system", "s"), Mensaje("user", "¿cuántas?")]


def _tracer():
    exportador = InMemorySpanExporter()
    proveedor = TracerProvider()
    proveedor.add_span_processor(SimpleSpanProcessor(exportador))
    return proveedor.get_tracer("tests"), exportador


class _Fijo:
    """Un `Traductor` falso que devuelve o lanza siempre lo mismo."""

    def __init__(self, resultado=None, error=None):
        self.nombre = "modelo-x"
        self.num_ctx = 8192
        self._resultado = resultado
        self._error = error

    def traducir(self, mensajes, *, timeout):
        if self._error is not None:
            raise self._error
        return self._resultado


def test_una_llamada_buena_deja_un_tramo_con_todo():
    tracer, exportador = _tracer()
    r = Traduccion("SELECT 1", "uno", '{"sql": "SELECT 1"}', 1234, 55)
    envuelto = trazas.TraductorTrazado(_Fijo(resultado=r), tracer)
    assert envuelto.traducir(MENSAJES, timeout=30) is r
    (span,) = exportador.get_finished_spans()
    assert span.name == "ollama.chat"
    a = dict(span.attributes)
    assert a[trazas.CLASE_DE_TRAMO] == "LLM"
    assert a[trazas.MODELO] == "modelo-x"
    assert a[f"{trazas.MENSAJES_DE_ENTRADA}.0.message.role"] == "system"
    assert a[f"{trazas.MENSAJES_DE_ENTRADA}.0.message.content"] == "s"
    assert a[f"{trazas.MENSAJES_DE_ENTRADA}.1.message.content"] == "¿cuántas?"
    assert a[trazas.SALIDA] == '{"sql": "SELECT 1"}'
    assert (a[trazas.FICHAS_PROMPT], a[trazas.FICHAS_RESPUESTA]) == (1234, 55)
    assert json.loads(a[trazas.PARAMETROS]) == {"num_ctx": 8192, "num_predict": 512}


def test_sin_fichas_no_hay_atributos_de_fichas():
    tracer, exportador = _tracer()
    r = Traduccion(None, "no se puede", "{}", None)
    trazas.TraductorTrazado(_Fijo(resultado=r), tracer).traducir(MENSAJES, timeout=30)
    (span,) = exportador.get_finished_spans()
    assert trazas.FICHAS_PROMPT not in span.attributes
    assert trazas.FICHAS_RESPUESTA not in span.attributes


def test_la_salida_no_valida_queda_en_el_tramo_y_sigue_su_curso():
    tracer, exportador = _tracer()
    error = SalidaNoValida("no es json", 99)
    with pytest.raises(SalidaNoValida):
        trazas.TraductorTrazado(_Fijo(error=error), tracer).traducir(MENSAJES, timeout=30)
    (span,) = exportador.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes[trazas.SALIDA] == "no es json"
    assert span.events[0].name == "exception"


def test_el_modelo_que_no_responde_queda_sin_salida():
    tracer, exportador = _tracer()
    error = ModeloNoResponde("http://localhost:11434", "ReadTimeout: lento")
    with pytest.raises(ModeloNoResponde):
        trazas.TraductorTrazado(_Fijo(error=error), tracer).traducir(MENSAJES, timeout=30)
    (span,) = exportador.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.events[0].name == "exception"
    assert trazas.SALIDA not in span.attributes


def test_el_nombre_es_el_del_envuelto():
    tracer, _ = _tracer()
    assert trazas.TraductorTrazado(_Fijo(), tracer).nombre == "modelo-x"


def test_los_nombres_son_los_de_openinference():
    from openinference.semconv.trace import (
        MessageAttributes, OpenInferenceSpanKindValues, SpanAttributes,
    )
    assert trazas.CLASE_DE_TRAMO == SpanAttributes.OPENINFERENCE_SPAN_KIND
    assert trazas.MODELO == SpanAttributes.LLM_MODEL_NAME
    assert trazas.MENSAJES_DE_ENTRADA == SpanAttributes.LLM_INPUT_MESSAGES
    assert trazas.SALIDA == SpanAttributes.OUTPUT_VALUE
    assert trazas.FICHAS_PROMPT == SpanAttributes.LLM_TOKEN_COUNT_PROMPT
    assert trazas.FICHAS_RESPUESTA == SpanAttributes.LLM_TOKEN_COUNT_COMPLETION
    assert trazas.PARAMETROS == SpanAttributes.LLM_INVOCATION_PARAMETERS
    assert OpenInferenceSpanKindValues.LLM.value == "LLM"
    assert MessageAttributes.MESSAGE_ROLE == "message.role"
    assert MessageAttributes.MESSAGE_CONTENT == "message.content"
```

(If Task 1's Step 3 printed different names, put the printed names both in the module constants of Step 3 below and leave this test as the package-equality check it is.)

- [ ] Step 2: run them to verify they fail

Run: `uv run pytest tests/comandos/test_trazas.py -q`
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'boe_agent.comandos.trazas'`.

- [ ] Step 3: implement the module

Create `src/boe_agent/comandos/trazas.py`:

```python
"""Una traza por llamada al modelo, para mirarlas en un Phoenix local
(diseño 2026-10-28-trazas-phoenix).

Capa `comandos/`: el ayudante hermano que `comandos/web.py` y
`comandos/evaluar_preguntas.py` importan. Sin `BOE_TRAZAS_ENDPOINT` no se
importa nada de OpenTelemetry y el traductor vuelve tal cual. La variable
nunca se pone donde escriben visitantes: una traza lleva la pregunta, el
prompt y el SQL íntegros, que el registro no guarda sin tapar (diseño §4;
2026-10-20-registro-design §2).
"""

import json
from typing import TYPE_CHECKING

from boe_agent.pregunta.traductor import (
    NUM_PREDICT, Mensaje, SalidaNoValida, Traduccion, Traductor,
)

if TYPE_CHECKING:
    from opentelemetry.trace import Tracer

VARIABLE = "BOE_TRAZAS_ENDPOINT"

# Nombres de atributos de OpenInference, escritos como literales para que el
# módulo no importe el paquete sin la variable puesta;
# `test_los_nombres_son_los_de_openinference` los contrasta con el paquete.
CLASE_DE_TRAMO = "openinference.span.kind"
MODELO = "llm.model_name"
MENSAJES_DE_ENTRADA = "llm.input_messages"
SALIDA = "output.value"
FICHAS_PROMPT = "llm.token_count.prompt"
FICHAS_RESPUESTA = "llm.token_count.completion"
PARAMETROS = "llm.invocation_parameters"


class TraductorTrazado:
    """Un `Traductor` que delega en otro y deja un tramo por llamada; una
    excepción del envuelto se anota en el tramo y sigue su curso."""

    def __init__(self, traductor: Traductor, tracer: "Tracer") -> None:
        self._traductor = traductor
        self._tracer = tracer
        self.nombre = traductor.nombre
        self._fijos = {
            CLASE_DE_TRAMO: "LLM",
            MODELO: traductor.nombre,
            # `temperature` y `think` son literales dentro de `TraductorOllama`
            # y no se repiten aquí (diseño §3).
            PARAMETROS: json.dumps({"num_ctx": getattr(traductor, "num_ctx", None),
                                    "num_predict": NUM_PREDICT}),
        }

    def traducir(self, mensajes: list[Mensaje], *, timeout: float) -> Traduccion:
        with self._tracer.start_as_current_span("ollama.chat") as span:
            span.set_attributes(self._fijos)
            for i, m in enumerate(mensajes):
                span.set_attribute(f"{MENSAJES_DE_ENTRADA}.{i}.message.role", m.rol)
                span.set_attribute(f"{MENSAJES_DE_ENTRADA}.{i}.message.content",
                                   m.contenido)
            try:
                r = self._traductor.traducir(mensajes, timeout=timeout)
            except SalidaNoValida as exc:
                # El sentido de la traza: ver qué escribió el modelo cuando
                # no fue el JSON pedido.
                span.set_attribute(SALIDA, exc.crudo)
                raise
            span.set_attribute(SALIDA, r.crudo)
            if r.tokens_prompt is not None:
                span.set_attribute(FICHAS_PROMPT, r.tokens_prompt)
            if r.tokens_respuesta is not None:
                span.set_attribute(FICHAS_RESPUESTA, r.tokens_respuesta)
            return r
```

Notes for the implementer:

- `start_as_current_span` records the exception and sets status ERROR by itself (its defaults `record_exception=True`, `set_status_on_exception=True`); the `except SalidaNoValida` only adds the output attribute before re-raising.
- `self.nombre = traductor.nombre` is an instance attribute on purpose: the `Traductor` protocol declares `nombre: str`, and a read-only property would not satisfy it for mypy.

- [ ] Step 4: run the tests

Run: `uv run pytest tests/comandos/test_trazas.py -q`
Expected: all pass. If `span.status.status_code` fails, print the span and look: the assertion contract is OpenTelemetry's `ReadableSpan`.

- [ ] Step 5: lint, type-check, commit

Run: `uv run ruff check && uv run mypy`
Expected: clean (mind the unused-import note in Step 3).

```bash
git add src/boe_agent/comandos/trazas.py tests/comandos/test_trazas.py
git commit -m "TraductorTrazado: un tramo OpenInference por llamada al modelo

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 4: `instrumentar`

**Files:**
- Modify: `src/boe_agent/comandos/trazas.py`
- Modify: `tests/comandos/test_trazas.py`

**Interfaces:**
- Produces: `instrumentar(traductor: Traductor, *, servicio: str, entorno: Mapping[str, str]) -> Traductor`, raising `ValueError` when `BOE_TRAZAS_ENDPOINT` is set and the extra is missing. Task 5 calls it.

- [ ] Step 1: write the failing tests

Append to `tests/comandos/test_trazas.py`:

```python
def test_sin_variable_vuelve_el_mismo_traductor():
    fijo = _Fijo()
    assert trazas.instrumentar(fijo, servicio="boe-evaluar", entorno={}) is fijo
    assert trazas.instrumentar(fijo, servicio="boe-evaluar",
                               entorno={trazas.VARIABLE: "   "}) is fijo


def test_con_variable_vuelve_envuelto():
    # El BatchSpanProcessor queda registrado en atexit; sin tramos creados,
    # su shutdown al salir no exporta nada y no toca la red.
    envuelto = trazas.instrumentar(
        _Fijo(), servicio="boe-evaluar",
        entorno={trazas.VARIABLE: "http://127.0.0.1:6006/v1/traces"})
    assert isinstance(envuelto, trazas.TraductorTrazado)
    assert envuelto.nombre == "modelo-x"


def test_sin_el_extra_el_error_nombra_el_extra(monkeypatch):
    def roto():
        raise ImportError("no está opentelemetry")

    monkeypatch.setattr(trazas, "_sdk", roto)
    with pytest.raises(ValueError, match="trazas"):
        trazas.instrumentar(
            _Fijo(), servicio="boe-web",
            entorno={trazas.VARIABLE: "http://127.0.0.1:6006/v1/traces"})
```

- [ ] Step 2: run them to verify they fail

Run: `uv run pytest tests/comandos/test_trazas.py -q`
Expected: the three new tests FAIL with `AttributeError: ... 'instrumentar'`; the rest pass.

- [ ] Step 3: implement

In `src/boe_agent/comandos/trazas.py`, extend the imports: add `import atexit` above `import json`, `from collections.abc import Mapping` below it, and turn the `typing` line into `from typing import TYPE_CHECKING, Any`. Then append:

```python
def _sdk() -> tuple[Any, Any, Any, Any]:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    return OTLPSpanExporter, Resource, TracerProvider, BatchSpanProcessor


def instrumentar(traductor: Traductor, *, servicio: str,
                 entorno: Mapping[str, str]) -> Traductor:
    """El `traductor` envuelto en trazas si `BOE_TRAZAS_ENDPOINT` está puesto;
    tal cual si no. Con la variable puesta y el extra `trazas` sin instalar
    lanza `ValueError`: un interruptor puesto nunca funciona a medias."""
    destino = (entorno.get(VARIABLE) or "").strip()
    if not destino:
        return traductor
    try:
        Exportador, Recurso, Proveedor, Procesador = _sdk()
    except ImportError as exc:
        raise ValueError(f"{VARIABLE} está puesto pero el extra `trazas` no está"
                         " instalado (`uv sync --extra dev` lo trae)") from exc
    proveedor = Proveedor(resource=Recurso.create({"service.name": servicio}))
    proveedor.add_span_processor(Procesador(Exportador(endpoint=destino)))
    # El procesador exporta por lotes en su hilo: un Phoenix caído pierde
    # tramos y nunca retrasa una llamada. El shutdown vacía la cola al salir,
    # que en una tanda de evaluación es donde está la cola.
    atexit.register(proveedor.shutdown)
    return TraductorTrazado(traductor, proveedor.get_tracer("boe_agent.comandos.trazas"))
```

- [ ] Step 4: run the tests, lint, type-check

Run: `uv run pytest tests/comandos/test_trazas.py -q && uv run ruff check && uv run mypy`
Expected: all pass, both clean.

- [ ] Step 5: confirm the entry-point count still holds

Run: `uv run pytest tests/apoyo/test_puntos_de_entrada.py -q`
Expected: PASS (the module has no `__main__` block).

- [ ] Step 6: commit

```bash
git add src/boe_agent/comandos/trazas.py tests/comandos/test_trazas.py
git commit -m "instrumentar: el interruptor BOE_TRAZAS_ENDPOINT, sin variable ni importa ni envuelve

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 5: wire the two call sites

**Files:**
- Modify: `src/boe_agent/comandos/web.py` (imports ~line 43; the traductor construction, ~line 182)
- Modify: `src/boe_agent/comandos/evaluar_preguntas.py` (imports ~line 51; after `traductor = _traductor(url, modelo, omitir)`, ~line 146)

**Interfaces:**
- Consumes: `trazas.instrumentar` (Task 4).

- [ ] Step 1: wire `comandos/web.py`

Add the import next to the other `boe_agent` imports:

```python
# `comandos/web.py` importa a su hermano `comandos/trazas` (AGENTS.md: un
# comando puede importar el ayudante puro de otro).
from boe_agent.comandos import trazas
```

Right after `traductor = TraductorOllama(url, modelo, num_ctx=NUM_CTX, omitir=omitir)` and before `calentar` (the warm-up call must appear in the traces, spec §1):

```python
    try:
        traductor = trazas.instrumentar(traductor, servicio="boe-web",
                                        entorno=os.environ)
    except ValueError as exc:
        _salir(str(exc))
```

- [ ] Step 2: wire `comandos/evaluar_preguntas.py`

Add next to the other `boe_agent` imports:

```python
# `comandos/evaluar_preguntas.py` importa a su hermano `comandos/trazas`
# (AGENTS.md: un comando puede importar el ayudante puro de otro).
from boe_agent.comandos import trazas
```

Right after `traductor = _traductor(url, modelo, omitir)`:

```python
    try:
        traductor = trazas.instrumentar(traductor, servicio="boe-evaluar",
                                        entorno=os.environ)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
```

- [ ] Step 3: run the two commands' suites and the checks

Run: `uv run pytest tests/comandos/test_web.py tests/comandos/test_evaluar_preguntas.py tests/web -q && uv run ruff check && uv run mypy`
Expected: all pass (no test sets `BOE_TRAZAS_ENDPOINT`, so every existing path takes the identity branch), both clean. If an existing test fails, it means it reaches the new code with the variable set in its environment; fix the test's environment, never the wiring.

- [ ] Step 4: commit

```bash
git add src/boe_agent/comandos/web.py src/boe_agent/comandos/evaluar_preguntas.py
git commit -m "La web y evaluar_preguntas envuelven el traductor con instrumentar

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 6: the documentation that the change moves

**Files:**
- Modify: `AGENTS.md` (the dependency line under *Conventions*)
- Modify: `despliegue/LEEME.md` (after the optional-variables bullet list, ~line 66)
- Modify: `docs/superpowers/specs/estado-actual.md` (the *Now* bullets)
- Modify: `PROGRESS.md` (new section above the current newest, §84 at ~line 2177; the suite-count line ~line 32)

- [ ] Step 1: AGENTS.md

In the *Conventions* bullet that starts `Runtime dependencies are`, change

```
plus the `web` extra (`fastapi`, `uvicorn`, `jinja2`, `markupsafe`) used only by the demo; ask before adding
```

to

```
plus the `web` extra (`fastapi`, `uvicorn`, `jinja2`, `markupsafe`) used only by the demo and the `trazas` extra (OpenTelemetry and the OpenInference names) that only `comandos/trazas.py` uses, under `BOE_TRAZAS_ENDPOINT`, in development and evaluation; ask before adding
```

- [ ] Step 2: LEEME.md

After the optional-variables bullet list (the one ending with the `BOE_DEMO_CABECERA_IP` bullet), add a paragraph:

```markdown
`BOE_TRAZAS_ENDPOINT` (vacía) va aparte: puesta, cada llamada al modelo deja una traza
OpenTelemetry con la pregunta, el prompt y el SQL íntegros en el Phoenix local que la
variable nombra (`docker run --rm -d --name phoenix -p 127.0.0.1:6006:6006
arizephoenix/phoenix:latest`; el endpoint es `http://127.0.0.1:6006/v1/traces` y hace
falta el extra `trazas`, que `uv sync --extra dev` trae). Sólo en desarrollo y
evaluación: ningún compose la pasa y **nunca se pone donde escriben visitantes**, porque
el registro no guarda texto tecleado sin tapar
(`docs/superpowers/specs/2026-10-28-trazas-phoenix-design.md` §4).
```

- [ ] Step 3: estado-actual.md

In the *Now* section, after the `Built:` bullet, add:

```markdown
- Model-call traces (unit trazas-phoenix, §85): with `BOE_TRAZAS_ENDPOINT` set,
  `comandos/trazas.py` wraps the traductor and sends one OpenInference span per call
  (prompt, raw answer, token counts) to a local Phoenix; `web` and `evaluar_preguntas`
  wire it. Development and evaluation only, never where visitors type
  ([the design's §4](2026-10-28-trazas-phoenix-design.md)). New `trazas` extra, inside `dev`.
```

(If PROGRESS gets a number other than §85, use that number here.)

- [ ] Step 4: PROGRESS.md

Above the current newest section (`## 84.` at the time of writing), add a section numbered one higher, with the real date, branch and suite count:

```markdown
## 85. Unit trazas-phoenix: one trace per model call, viewable in a local Phoenix. Built YYYY-MM-DD, branch `BRANCH`

The design ([`2026-10-28-trazas-phoenix-design.md`](docs/superpowers/specs/2026-10-28-trazas-phoenix-design.md))
fixed the scope: full-content traces in development and evaluation only; the demo box
keeps the masked `chat.pregunta` line as its only observability.

What was built: `comandos/trazas.py` (the `TraductorTrazado` wrapper and `instrumentar`,
switched by `BOE_TRAZAS_ENDPOINT`; without it, identity and no OpenTelemetry import),
`tokens_respuesta` on `Traduccion` (Ollama's `eval_count`), the wiring in `comandos/web.py`
and `comandos/evaluar_preguntas.py`, and the `trazas` extra inside `dev`. The OpenInference
attribute names are literals in the module; a test holds them equal to the
`openinference-semantic-conventions` package. One span per call, flat: a parent span per
question stays out until the flat version proves too little (design §8).

Suite: N passed, 7 deselected; ruff and mypy clean. Mutation checks on the span name and
on the completion-tokens attribute both went red.
```

Replace `YYYY-MM-DD`, `BRANCH` and `N` with the real values. Then update the suite-count
line near the top of the file (the paragraph starting `Test suite:`) to the new count,
keeping that paragraph's style of naming the previous counts.

- [ ] Step 5: commit

```bash
git add AGENTS.md despliegue/LEEME.md docs/superpowers/specs/estado-actual.md PROGRESS.md
git commit -m "Docs de la unidad trazas-phoenix: AGENTS, LEEME, estado-actual y PROGRESS

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 7: final verification

**Files:** none new.

- [ ] Step 1: the whole offline suite

Run: `uv run pytest -n auto`
Expected: all pass (count goes into Task 6's PROGRESS section if not yet written; otherwise confirm the written count is the real one).

- [ ] Step 2: lint and types

Run: `uv run ruff check && uv run mypy`
Expected: both clean, no new `noqa` or `type: ignore` anywhere in the diff.

- [ ] Step 3: mutation checks on the span logic

```bash
uv run python -m tests.apoyo.mutar src/boe_agent/comandos/trazas.py 'ollama.chat' 'otra.cosa' -- tests/comandos/test_trazas.py -q
```

Expected: exit 0 (a test went red).

```bash
uv run python -m tests.apoyo.mutar src/boe_agent/comandos/trazas.py 'FICHAS_RESPUESTA, r.tokens_respuesta' 'FICHAS_RESPUESTA, 0' -- tests/comandos/test_trazas.py -q
```

Expected: exit 0. Re-run any claim before recording it; exit 1 means the suite missed the mutation and needs a test, exit 2 means the mutation proved nothing and needs a different one.

- [ ] Step 4: the module imports without touching OpenTelemetry

Run: `uv run python -c "import sys; from boe_agent.comandos import trazas; print([m for m in sys.modules if m.startswith('opentelemetry')])"`
Expected: prints `[]`. Importing the module must load nothing from OpenTelemetry; only `instrumentar` with the variable set does.

- [ ] Step 5 (optional, owner's machine, live Ollama): see a real trace

With the local Ollama and the demo copy up (despliegue/LEEME.md), start Phoenix
(`docker run --rm -d --name phoenix -p 127.0.0.1:6006:6006 arizephoenix/phoenix:latest`), then run
`BOE_TRAZAS_ENDPOINT=http://127.0.0.1:6006/v1/traces BOE_DEMO_DSN_CHAT=… uv run python -m boe_agent.comandos.evaluar_preguntas gemma4:latest desarrollo`
and open `http://127.0.0.1:6006`: one span per question (two where there was a retry), with
prompt, answer and token counts. This step is not part of CI and needs nothing committed.
