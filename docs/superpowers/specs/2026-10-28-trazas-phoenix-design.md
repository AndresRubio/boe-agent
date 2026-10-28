# Phoenix traces for the model calls. Design, 2026-10-28

The owner decided (2026-10-28): the model calls get OpenTelemetry traces viewable in a
local [Arize Phoenix](https://arize.com/docs/phoenix), in development and evaluation runs
only, with full content. The demo box keeps the masked `chat.pregunta` line
([`2026-10-20-registro-design.md`](2026-10-20-registro-design.md)) as its only
observability: a trace carries the question, the prompt and the SQL unmasked, which §2 of
the log design forbids persisting where visitors type.

This unit changes no prompt, no flow invariant and no migration. The huella stays.

## 1. What a trace gives that the log does not

`evaluar_preguntas` scores a model over the demo questions and prints aggregates; when a
question fails, finding what the model actually wrote means digging through output text.
With traces, each call to the model is one span in Phoenix (localhost:6006): the messages
sent, the raw answer (`crudo`), prompt and completion token counts, latency, and the
exception class when it failed. The warm-up call (`calentar`) appears too, with the full
fixed prompt. The same works for a demo run on the developer's own machine.

## 2. Architecture

Every model call already goes through one seam, `Traductor.traducir`
(`pregunta/traductor.py`, a `Protocol`). Tracing is a wrapper at that seam; `pregunta/`
gains no dependency and no change except §3's one field.

A new module, `comandos/trazas.py`, holds `instrumentar(traductor, *, servicio, entorno)
-> Traductor`. With `BOE_TRAZAS_ENDPOINT` unset or empty it returns `traductor` untouched
and imports nothing from OpenTelemetry. Set, it imports the SDK inside the function,
builds a `TracerProvider` (resource `service.name = servicio`) with a `BatchSpanProcessor`
and the OTLP HTTP exporter pointed at the endpoint, registers `provider.shutdown` with
`atexit` (the batch processor flushes on shutdown; a batch run like `evaluar_preguntas`
would otherwise lose its tail), and returns `TraductorTrazado(traductor, tracer)`. If the
variable is set and the `trazas` extra is not installed, the command stops with a message
naming the extra, the same policy as a bad `BOE_AGENT_NIVEL_REGISTRO`: a switch the
operator set must never half-work in silence.

`TraductorTrazado`, in the same module, implements the `Traductor` protocol (`nombre`
delegates). It opens one span per `traducir` call, delegates, writes the attributes of §3,
and re-raises whatever the inner traductor raises. The exporter runs in the batch
processor's thread: an unreachable Phoenix drops spans and never delays or breaks a call.

The call sites are `comandos/web.py` (after building `TraductorOllama`, today line 182)
and `comandos/evaluar_preguntas.py` (`_traductor`, today line 65), which wrap through
`instrumentar` with `servicio` `"boe-web"` and `"boe-evaluar"`. The import follows the
sibling-helper rule and names itself at the import site. `web/` and `pregunta/` never
import it.

Phoenix itself is never a Python dependency. It runs as a container the developer starts
by hand: `docker run --rm -d --name phoenix -p 127.0.0.1:6006:6006
arizephoenix/phoenix:latest`, endpoint `http://127.0.0.1:6006/v1/traces`. Traces live
inside the container and die with it, which is the right lifetime for a debugging lens.

Spans are flat in this unit: one span per model call, so one question shows as one or two
spans (its attempts) plus nothing else. A parent span per question, with the pre-check,
the EXPLAIN and the execution as children, would need OpenTelemetry imports inside
`flujo.py` and is left out until the flat version proves too little (§8).

## 3. What a span carries

OpenInference attribute names (`openinference-semantic-conventions`), so Phoenix renders
prompts and answers in its LLM view:

- `openinference.span.kind` = `LLM`; span name `ollama.chat`.
- `llm.model_name` = `traductor.nombre`.
- `llm.input_messages.{i}.message.role` / `.content`: the messages the wrapper received.
  With a baked prompt (`omitir`, DW-19) the inner traductor cuts the prefix off the wire;
  the span keeps the full list, which is what the model effectively sees.
- `output.value` = `crudo`, also on `SalidaNoValida` (the exception carries it): the point
  of a trace is seeing what the model wrote when it was not the JSON asked for.
- `llm.token_count.prompt` = `tokens_prompt`; `llm.token_count.completion` =
  `tokens_respuesta` (new, §3.1). Absent when Ollama did not send them.
- `llm.invocation_parameters`: JSON with `num_ctx` (the traductor's attribute) and
  `num_predict` (`traductor.NUM_PREDICT`, the module constant). `temperature` and `think`
  are literals inside `TraductorOllama.traducir`; repeating them here would drift, so they
  stay out.
- On exception: `record_exception`, status `ERROR`. `ModeloNoResponde` spans carry no
  output.

### 3.1 `tokens_respuesta` in `Traduccion`

`Traduccion` gains `tokens_respuesta: int | None`, read from Ollama's `eval_count` exactly
as `tokens_prompt` reads `prompt_eval_count`. It is the one touch inside `pregunta/`: the
completion count is the half of the cost picture `coste.py` and the eval report do not
need, and the span does.

## 4. The privacy boundary

`BOE_TRAZAS_ENDPOINT` must never be set where visitors type. Concretely: neither
`despliegue/docker-compose.demo.yml` nor `despliegue/compose.aws.yml` passes the variable,
and `despliegue/LEEME.md` states the rule and why (the log design §2: no visitor typed
text, no generated SQL, persists unmasked). There is no code guard: the variable is set by
the person running the command, the composes are the deployment, and a guard would need
the code to know whether it is "in production", which is the config system YAGNI forbids.

## 5. Dependencies

A new extra in `pyproject.toml`, used by no runtime path unless the operator sets the
variable:

```toml
trazas = [
    "opentelemetry-sdk>=1.27",
    "opentelemetry-exporter-otlp-proto-http>=1.27",
    "openinference-semantic-conventions>=0.1.12",
]
```

`dev` adds `boe-agent[trazas]` so the suite and mypy always see the packages. The OTLP
HTTP exporter pulls `protobuf` transitively; that weight stays out of the default and
`web` installs. AGENTS.md's dependency line gains the extra with its scope (development
and evaluation only). The owner approved the addition with this design.

## 6. Testing (offline, no Phoenix, no network)

- `instrumentar` without the variable returns the very same object (identity).
- `instrumentar` with the variable and the extra present returns a wrapper; with the
  import made to fail, the command-stopping error names the extra.
- `TraductorTrazado` tested directly with a fake `Traductor` and a `TracerProvider` on an
  `InMemorySpanExporter` (no network): attributes of §3 on success; on `SalidaNoValida`
  the span has status `ERROR` and `output.value` = `crudo`; on `ModeloNoResponde` the
  exception is recorded and re-raised; the inner result comes back unchanged.
- `tokens_respuesta`: `traductor` tests extend the existing response fixtures with
  `eval_count`, present and absent.
- A mutation check (`tests.apoyo.mutar`) on the attribute-writing lines before closing.

## 7. Alternatives rejected

- Auto-instrumentation (`openinference-instrumentation-ollama`, or the OpenAI one) hooks
  the `ollama`/`openai` SDKs, which this project deliberately does not use; adopting an
  SDK to get tracing would also re-open the tuned request body (`think: false`, `num_ctx`,
  structured `format`). ([Arize's Ollama guide](https://arize.com/docs/ax/llm-tracing/tracing-integrations-auto/llama))
- `opentelemetry-instrumentation-httpx` gives HTTP semantics: no prompts, no token counts.
- Masked traces on the demo box would respect the log rule by carrying what the
  `chat.pregunta` line already carries, so they duplicate the log with an extra container
  on an 8 GiB box. The log design's monitoring recipes (§3 of that doc) stay the box's
  tooling.
- Phoenix datasets and experiments: `evaluacion.py` is the project's scorer, with its own
  anti-leak rules (what is scored was never shown to the scored model). Phoenix stays a
  lens on traces.

## 8. Left out until needed

- A parent span per question (`flujo.preguntar`) with pre-check, EXPLAIN and execution as
  children.
- Trace persistence (a volume for the Phoenix container).
- Any sampling: dev and eval volumes are hundreds of calls, not millions.
