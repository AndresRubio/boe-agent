# The event log, for monitoring and dashboards. Design, 2026-10-20

Until this change the project had no log. Each command printed its human report to stdout,
the chat printed one masked JSON line per question, and everything else left no trace: an
HTTP retry that ended well, a WAF block that cleared on the second try, the reason a
projection window failed, a 429 from the chat's quota. The database ledgers
(`conteos_dia`, `observaciones_boe`, `cola_de_trabajo`, `v_cobertura`) record what each day
ended as. They stay the source of truth for completeness. They say nothing about timing,
retries or the demo's traffic.

This change adds one structured event stream. It changes no migration, no prompt (the
huella stays `27f0f04ff1fd`), no figure and no command's stdout.

## 1. Shape

Each event is one JSON object on one line of stderr, and every line starts with `{`. A
command's usual output (stdout, and its own stderr messages) is unchanged, so a person
reading the terminal and a test reading stdout see what they saw before.

Every line opens with the same envelope: `ts` (UTC, milliseconds, `Z`), `level`, `logger`
(the module), `evento`, `componente` (the command: `barrido`, `cola`, `web`…) and
`ejecucion` (12 hex characters, one per process, so every line of one run groups together).
`ts`, `level` and `logger` keep the names log tools already look for; the rest is Spanish,
like the project. The event's own fields follow, and none of them can overwrite the
envelope.

Only the `__main__` block of each of the 22 entry points configures the log, through
`comandos/registro.py` (`correr`). Modules below emit with `logging.getLogger(__name__)` and
`extra={"campos": {...}}` and import nothing new, so the layer rules hold. A module in
`comandos/` names its logger literally (`"boe_agent.comandos.barrido"`): run with `python -m`,
its `__name__` is `__main__`, which hangs outside `boe_agent`, and its events reached no
handler until the review caught it (a test now loads every command under another name and
checks the logger). Without
configuration (tests, an import from elsewhere) the package's `NullHandler` swallows every
event; a subprocess test checks that outside pytest.

`BOE_AGENT_NIVEL_REGISTRO` sets the level (`DEBUG`, `INFO`, `WARNING`, `ERROR`); unset, it is
INFO, and an unknown value stops the command with a message. The code uses only the
standard library's `logging` and `json`.

## 2. What never goes into a line

No row from the database, no awardee name, no query string, no visitor address, no
exception message from psycopg (it can carry the DSN). The web logs the route
**template** (`/ficha/{nif}`), never the requested path, so a NIF typed into a URL does not
reach the log. The chat's line keeps G1's rule: the question and the SQL are masked before
the line is written and the whole line is masked again (`web/app.py`,
`linea_de_registro_tapada`); `chat.pregunta` re-reads those fields from that masked line.
*(2026-11-03, `PROGRESS.md` §88: the line is now read back and every text value in it masked,
never the written text, whose JSON escapes a label could break. The log's mask is wider than the
screen's: besides a natural person's NIF it replaces an email with `[correo]`, a Spanish phone
number with `[teléfono]` and an IBAN with `[IBAN]` (`web/enlaces.py`,
`enmascarar_para_el_registro`). A name typed into a question still reaches the line as typed: no
pattern tells a person's name from an organisation's.)*
Commands whose arguments are typed text (`buscar`, `ficha`) do not log their arguments;
the ones that take dates, source names and flags do.

## 3. Event catalogue

| Evento | Level | Emitted by | Fields |
|---|---|---|---|
| `comando.inicio` | INFO | every entry point *(2026-12-29, §138: a run that only prints its help with `--help` emits no event, except `web`)* | `pid`, `argumentos` (dated commands only) |
| `comando.fin` | INFO on 0; WARNING on 143 (SIGTERM), 3 (another run holds the lock, unit T1b) or `interrumpido` (Ctrl-C); ERROR otherwise | every entry point | `salida` (exit code, or `interrumpido`), `segundos` |
| `comando.excepcion` | ERROR | every entry point | `excepcion` (class only) |
| `http.respuesta` | INFO | `red/cliente.py`, every request that got an answer *(2026-12-27, §133: except one whose body cannot be decompressed, whose status `httpx` does not give; it shows as `http.reintento` or `http.agotado`)* | `host`, `ruta` (path, no query), `estado`, `bytes`, `ms`, `espera_ritmo_ms` |
| `http.reintento` | WARNING | `red/cliente.py` | `motivo` (`RespuestaInvalida`, `ConnectError`…; a `BloqueoWAF` is no longer retried since unit T1a), `intento`, `reintentos`, `espera_s` |
| `http.agotado` | ERROR | `red/cliente.py` *(2026-12-29, §138: also at the first attempt, when the source refuses the request or asks for a wait of more than 60 s)* | `motivo`, `intento`, `reintentos` |
| `http.parada` | ERROR on `bloqueo`; WARNING on `tope` | `red/cliente.py`, once per client, when it stops | `motivo` (`bloqueo`: a WAF block page; `tope`: the request cap the caller set), `host`, `ruta` (path, no query), `peticiones` (requests sent, retries included). Every later request of that client raises `ClienteParado` and sends nothing (unit T1a) |
| `barrido.dia` | INFO; WARNING on `fallo` (BOE: also `incompleto`) | `barrido`, `barrido_boe`, `cola procesar` | `fuente`, `ventana`, the ledger row (`accion` or `desenlace`, counts, `error`), `segundos` |
| `barrido.rango` | INFO; WARNING if not complete | same | `fuente`, the summary and its `completitud` re-read from the ledger and L0 |
| `cola.trabajo` | INFO `hecho`, WARNING `fallido` and `pendiente` (a day given back without an attempt: the client stopped or a hard stop rose, unit T1a), ERROR `dead_letter` | `cola procesar` | `fuente`, `ventana`, `estado`, `intentos` (attempts including this one, as the command's own line prints it; the queue row counts failures, so a `hecho` day reads one more here than in `cola estado`), `error` (cut at 400), `segundos` |
| `tuberia.paso` | INFO | `tuberia`, one per step | `paso` (`esquema`, `huerfanas`, `plan`, `semanal`, `llenado`, `profunda`, `proyeccion`, `reparacion`, `copia`, `publicacion`, and the recompute steps `entidades`, `convocantes`, `rutas` for BDNS and `organos` for BOE), `fuente` (absent on `esquema` and `semanal`, which belong to no source), `segundos`, plus the step's counts: `esquema` has `pendientes`, `sobrantes`, `alteradas`; `huerfanas` has `dias`; `plan` has `omitida`; `semanal` has `reabiertas`, `taxonomias_cargadas`, `fallo` (a class name); `llenado` has `pasadas`, `peticiones`, `dias_cerrados`, `dias_hechos`, `parada`, `parada_dura`; `profunda` has `pasadas`, `parada`, `parada_dura`; `proyeccion` has `dias`, `sin_proyectar` (a count), `terminada`, `parada_dura`; `reparacion` (the repair of the local copy; emitted whenever the repair ran, that is, unless nothing listened on 5434, and also when it failed) has `deshechos` (how many leftovers of a stopped switch it undid; null when it failed); `copia` (the backup of 5433) has `octetos` (null when it failed); `publicacion` has `octetos` of the dump (null when the dump itself failed) and `copia_local` (true when the copy on 5434 was rebuilt); the recompute steps carry `segundos` only. Carries no item's text, no DSN and no message of a failed program |
| `tuberia.fin` | INFO | `tuberia`, once per run that ends through its report | `resultado` (`al_dia`, `incompleta`, `fallida`, `parada_dura`, `rechazada`), `publicada` (true when `boe_demo.dump` was replaced by this run; false when the gate did not hold, when the publication failed before the replacement, and on a run that stopped before its row), `avisos_nuevos`. Carries no item's text |
| `proyeccion.ventana` | INFO | `proyeccion`, `proyeccion_boe` (range and single day) | `fuente` and the window result (`leidos`, `nuevas`, `desplazadas` since unit B6, `cuarentenados`, `reabiertas`… for BDNS; `documentos`, `formalizaciones`, `contratos`, `cuarentenados`… for BOE) |
| `proyeccion.ventana_fallida` | ERROR | same, and `proyeccion --reprocesar-cuarentena` | `fuente`, `ventana`, `motivo` (class), `reprocesando` (only from the reprocess) *(2026-11-14, T2d: `error`, the exception's message cut at 400, left the event. The class is in `motivo`; the message stays in the summary's `motivos_de_fallo`, which the command prints and `proyeccion_de_corrida` reads.)* |
| `proyeccion.vacia` | INFO | `proyeccion_boe` (range and single day) | `ventana`, `desenlace` (`sin_edicion`, `sin_5a`) |
| `proyeccion.parada` | ERROR | same | `fuente`, `motivo`, `ventana`, the partial summary *(2026-11-14, T2d: without `motivos_de_fallo`, which carries exception messages; the exception's `resumen` keeps it.)* |
| `proyeccion.rango` | INFO; WARNING if `fallos` | same | `fuente`, `desde`, `hasta`, the summary *(2026-11-14, T2d: without `motivos_de_fallo`; `ventanas_con_fallo` stays, and the returned summary keeps both.)* |
| `web.listo` | INFO | `comandos/web.py` | `modelo`, `huella`, `fichas`, `num_ctx`, `prompt_en_el_modelo`, `periodo_lineas` (how many lines the period block has; §91 took the lines out, since they are formatted from `v_cobertura`), `listas_s` (the seconds in `esquema.listas_cerradas`), `arranque_s` (from the start of `_main` to this event), the chat limits |
| `web.peticion` | INFO; ERROR on 5xx | `web/app.py`, middleware | `metodo`, `ruta` (template or `sin_ruta`), `estado`, `ms` |
| `web.error` | ERROR | `web/app.py`, the exception handlers (four since 2026-12-27, §133) | `ruta`, `excepcion` |
| `web.recarga` | INFO | `web/recarga.py`, when the copy's `sello` changed (T2c, T2 design §12) | `cambio` (the parts of the `sello` that changed: `arranque`, `base`, `corrida`), `periodo_lineas`, `listas_s`, `segundos` |
| `web.recarga_fallida` | WARNING | `web/recarga.py` | `paso` (`sello`, `lectura`, `hilo`), `excepcion` (the class only), `espera_s` (the wait before the next check, doubled after each failure in a row) |
| `chat.pregunta` | INFO on `filas` that found something, WARNING otherwise (a `vacia` answer too, since §77) | `web/app.py` | `pregunta` and `sql` masked, `resultado`, `filas`, `vacia` (no row, or only zeros and NULLs; §77), `segundos`, `modelo`, `intento`, `revisiones`, `advertencias` (§77), `libros` |
| `chat.rechazo` | WARNING | `web/app.py` | `motivo` (`pregunta_larga`, `sin_modelo`, `ocupado`, `cupo_minuto`, `cupo_dia`), `estado` |

The `ejecucion` of a `cola procesar` run is shared by its `cola.trabajo`, `barrido.dia` and
`http.*` lines, so a dashboard can drill from a failed day to the requests behind it.

## 4. Dashboards this supports

Three boards, each answerable from the lines alone.

1. **Source health** (BDNS and BOE). Requests per minute by `host`; `estado` mix; p50 and
   p95 of `ms` by `ruta`; `http.reintento` per hour split by `motivo` (a rise in
   `RespuestaInvalida` is usually maintenance or truncation; the WAF shows as `http.parada`);
   `http.agotado` count; `http.parada` by `motivo`. Alert: any `http.agotado`, or any
   `http.parada` with `motivo` `bloqueo`.
2. **Ingest progress.** `barrido.dia` by `ventana` coloured by `accion`/`desenlace`;
   failed days; `barrido.rango.completitud` (`nunca_intentados`, `fallidos`); `cola.trabajo`
   by `estado`, with `dead_letter` as an alert; `proyeccion.ventana` quarantine rate
   (`cuarentenados / leidos` for BDNS, `/ formalizaciones` for BOE) per window,
   `reabiertas > 0` as an alert (something fixed broke again); `proyeccion.ventana_fallida`
   by `motivo`; `proyeccion.parada` as an alert; `comando.fin` duration per `componente`
   and any non-zero `salida`.
3. **Demo and chat.** `web.peticion` by `ruta` and `estado`, p95 `ms` per `ruta`, 5xx rate;
   `chat.pregunta` by `resultado` (`filas`, `error`, `tiempo`, `rechazada`…), p50 and p95
   `segundos`, share with `intento > 1`, `revisiones`, the most-read `libros`;
   `chat.rechazo` by `motivo` (sustained `ocupado` means one model slot is too few;
   `cupo_dia` means the daily cap is reached); `web.error` by `excepcion`; `web.listo` as an
   annotation that marks which model and huella served each period and how long the boot took.

The database still answers "is the range complete": `barrido --completitud`,
`cola estado` and `v_cobertura`. The log answers "what happened, when, and how long it
took".

## 5. Example queries

Local demo, with `jq`:

```bash
docker compose -f despliegue/docker-compose.demo.yml logs --no-log-prefix web 2>&1 | grep '^{' | jq -c 'select(.evento=="chat.pregunta") | {ts, resultado, segundos, intento}'
uv run python -m boe_agent.comandos.cola procesar bdns --maximo 31 2>registro.jsonl   # [live]: only the owner launches it
jq -s 'map(select(.evento=="http.respuesta")) | group_by(.ruta) | map({ruta: .[0].ruta, n: length, p95: (map(.ms) | sort | .[(length*0.95|floor)])})' registro.jsonl
```

CloudWatch Logs Insights, if the AWS demo ships its container log there:

```
fields @timestamp, resultado, segundos
| filter evento = "chat.pregunta"
| stats count(*) as preguntas, pct(segundos, 95) as p95 by resultado, bin(1h)
```

Loki (LogQL):

```
sum by (motivo) (count_over_time({app="boe-demo"} | json | evento="chat.rechazo" [5m]))
```

## 6. Decisions

- **stderr, not a file.** Containers and CI already collect stderr; a file would need a
  path, rotation and a config system (YAGNI). Reversible.
- **One `async def`.** `web.peticion` needs the response status, which only a middleware
  sees, and Starlette only calls middleware as a coroutine. `Cronometro` is a plain ASGI
  wrapper that watches the response start and nothing else; every endpoint stays `def`.
  Reversible: dropping it loses the per-request line and nothing else.
- **The chat's line moved from stdout to the event stream.** It used to be the only line
  the web printed on stdout. It now goes to stderr as `chat.pregunta`, with the same keys
  plus `revisiones` and `libros`. `docker compose logs` merges both streams, so a reader of
  the container log sees it in the same place. The tests that checked the masking now read
  the event stream, so they still fail if a DNI reaches the log.
- **SIGTERM becomes `SystemExit(143)`.** `docker stop` sends it, and without a handler the
  process died before `comando.fin`, so every demo stop looked like a crash. `correr`
  installs the handler; uvicorn swaps in its own while serving and hands the signal back on
  shutdown (checked with a real server: exit 143 and a `comando.fin` line). An open
  transaction rolls back as it does on Ctrl-C.
- **The chat line now has a level.** `chat.pregunta` is INFO when the answer has rows and
  WARNING otherwise; with `BOE_AGENT_NIVEL_REGISTRO=ERROR` it is not written. Before, it was
  printed every time.
- **The "modelo … listo" print stays.** `despliegue/LEEME.md` tells the reader to wait for
  it; `web.listo` carries the same facts as fields.

## 7. Not done, for the owner

- Where the lines go once deployed: the local compose keeps Docker's default `json-file`
  driver, which does not rotate by default. A long-running demo should set
  `logging: {driver: json-file, options: {max-size: "10m", max-file: "5"}}` or ship to
  CloudWatch (`awslogs`) on the AWS branch. Not changed here, to keep this branch apart from
  `aws-demo`. *(2026-10-29: designed for the AWS demo in
  [`2026-10-29-registro-cloudwatch-design.md`](2026-10-29-registro-cloudwatch-design.md): the
  web's log to CloudWatch behind a switch the owner flips from `demo.sh`, and `json-file`
  rotation for the rest. Built 2026-10-30 on branch `cloudwatch`, merged into `main` on
  2026-11-02, `PROGRESS.md` §87.)*
- Metrics (Prometheus counters) and traces are not built. The lines above are enough to
  derive counters in Loki or CloudWatch; a `/metrics` endpoint would be a new dependency.
- The chat's `segundos` is the whole question; splitting model time from SQL time would
  need `flujo.Respuesta` to carry both.
