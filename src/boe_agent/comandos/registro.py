"""El registro de eventos: una línea JSON por evento, por stderr, para vigilar
las corridas y montar paneles encima (diseño 2026-10-20-registro).

Sólo los puntos de entrada configuran el registro. Los módulos de abajo (`red/`,
`web/`, `pregunta/`, los comandos mismos) piden su `logging.getLogger(__name__)` y
emiten sin importar nada de aquí. El mensaje es el nombre del evento y `campos`
sus datos:

    log.info("http.respuesta", extra={"campos": {"estado": 200, "ms": 812}})

Un módulo de `comandos/` da su nombre entero, literal: corre como `python -m`, y
entonces su `__name__` es `__main__`, fuera de `boe_agent`, y sus eventos no
llegarían a ningún manejador. Sin configurar (las pruebas, quien importe el
paquete), el `NullHandler` de `boe_agent/__init__.py` se los traga. No es un
punto de entrada: el bloque `__main__` de cada comando llama a `correr`.

Invariantes:
- La salida de siempre de cada comando (stdout, y sus mensajes por stderr) no
  cambia: el registro va aparte, por stderr, y cada línea empieza por `{`.
- Ningún evento lleva lo que alguien tecleó sin tapar ni una fila de la base:
  cuentas, estados, tiempos y nombres de clase. El chat tapa el suyo antes de
  emitirlo (`web/app.py`).

Diseño: `docs/superpowers/specs/2026-10-20-registro-design.md`.
Cerrojo de corrida: `docs/superpowers/specs/2026-11-11-unidad-t1-endurecimiento-design.md`.
"""

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import json
import logging
import os
import signal
import sys
import time
import uuid

from boe_agent.dominio.calendario import describir
from boe_agent.dominio.errores import CorridaEnCurso

#: El logger raíz del proyecto: todos los `getLogger(__name__)` cuelgan de él.
RAIZ = "boe_agent"

#: Pone el nivel desde fuera (`DEBUG`, `INFO`, `WARNING`, `ERROR`); sin ella, INFO.
VARIABLE_NIVEL = "BOE_AGENT_NIVEL_REGISTRO"

#: La salida de un comando que encuentra el cerrojo de corrida tomado (diseño
#: 2026-11-11-unidad-t1-endurecimiento §2.8): otra corrida escribe en la misma
#: base. Distinta de 1 para que quien la lance desde un programa sepa que no hubo
#: fallo, sólo turno.
SALIDA_CORRIDA_EN_CURSO = 3

log = logging.getLogger("boe_agent.comandos.registro")  # no `__name__`: bajo `python -m` vale `__main__`


class FormatoJSON(logging.Formatter):
    """Una línea JSON por registro: `ts`, `level`, `logger`, `evento`, el
    componente y la ejecución, y después los `campos` del evento.

    `ts`, `level` y `logger` van en inglés porque son las claves que las
    herramientas de registros (Loki, CloudWatch, `jq` a mano) ya esperan."""

    def __init__(self, *, componente: str, ejecucion: str) -> None:
        super().__init__()
        self._componente = componente
        self._ejecucion = ejecucion

    def format(self, record: logging.LogRecord) -> str:
        linea: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "evento": record.getMessage(),
            "componente": self._componente,
            "ejecucion": self._ejecucion,
        }
        campos = getattr(record, "campos", None)
        if isinstance(campos, dict):
            # Los del sobre ganan: un campo que se llame `ts` no reescribe la hora.
            linea.update({k: v for k, v in campos.items() if k not in linea})
        if record.exc_info and record.exc_info[0] is not None:
            # Sólo la clase: el mensaje de una excepción de psycopg puede llevar
            # el DSN, y la traza ya la imprime Python por stderr.
            linea["excepcion"] = record.exc_info[0].__name__
        # `default=str`: una fecha o un Decimal en `campos` no tumba la línea.
        return json.dumps(linea, ensure_ascii=False, default=str)


def _nivel(entorno: Mapping[str, str]) -> int:
    crudo = (entorno.get(VARIABLE_NIVEL) or "INFO").strip().upper()
    nivel = logging.getLevelName(crudo)
    if not isinstance(nivel, int):
        raise SystemExit(f"{VARIABLE_NIVEL} ha de ser DEBUG, INFO, WARNING o ERROR, no {crudo!r}")
    return nivel


def configurar(componente: str, *, flujo=None, entorno: Mapping[str, str] | None = None) -> str:
    """Pone un único manejador JSON en `RAIZ`, hacia `flujo` (stderr si no se
    da), y devuelve el identificador de esta ejecución. Llamarla otra vez
    sustituye el manejador: nunca salen dos líneas por evento."""
    ejecucion = uuid.uuid4().hex[:12]
    manejador = logging.StreamHandler(sys.stderr if flujo is None else flujo)
    manejador.setFormatter(FormatoJSON(componente=componente, ejecucion=ejecucion))
    raiz = logging.getLogger(RAIZ)
    for viejo in [h for h in raiz.handlers if isinstance(h, logging.StreamHandler)]:
        raiz.removeHandler(viejo)
    raiz.addHandler(manejador)
    raiz.setLevel(_nivel(os.environ if entorno is None else entorno))
    # Sin propagar: el raíz de `logging` no repite la línea en otro formato.
    raiz.propagate = False
    return ejecucion


def _terminar(senal: int, _marco) -> None:
    raise SystemExit(128 + senal)


def correr(componente: str, principal: Callable[[], None], *,
           uso: str | None, sin_argumentos: bool = False,
           argumentos: list[str] | None = None,
           reloj: Callable[[], float] = time.monotonic) -> None:
    """Configura el registro, emite `comando.inicio`, corre `principal` y
    emite `comando.fin` con su código de salida y sus segundos; relanza lo que
    `principal` lance, también `SystemExit`. Un `CorridaEnCurso` que suba de
    `principal` sale con `SALIDA_CORRIDA_EN_CURSO` y su texto por stderr.

    Con `-h` o `--help` como único argumento imprime `uso` y vuelve sin correr
    ni registrar nada; `uso=None` es del comando que ya da su ayuda (`web`, con
    argparse). Con `sin_argumentos`, cualquier argumento sale con 1 y `uso`
    sin correr `principal`: quien escribe `entidades 2025-01` no pidió
    recalcular la tabla entera.

    `argumentos` sólo lo dan los comandos cuyos argumentos son fechas, nombres
    de fuente y opciones (`barrido`, `cola`...): `buscar` o `ficha` reciben lo
    que alguien tecleó, y eso no se registra."""
    if uso is not None and sys.argv[1:] in (["-h"], ["--help"]):
        print(uso)
        return
    configurar(componente)
    # SIGTERM (`docker stop`, un `kill`) como `SystemExit(143)`: sin esto el proceso
    # muere sin pasar por el `finally` y un panel cuenta cada parada como una caída.
    # Lo que la transacción abierta tenga se deshace igual que con un Ctrl-C. uvicorn
    # pone el suyo mientras sirve y, al acabar, devuelve éste y relanza la señal.
    signal.signal(signal.SIGTERM, _terminar)
    campos: dict[str, object] = {"pid": os.getpid()}
    if argumentos is not None:
        campos["argumentos"] = argumentos
    log.info("comando.inicio", extra={"campos": campos})
    inicio = reloj()
    salida: int | str = 0
    try:
        if sin_argumentos and sys.argv[1:]:
            raise SystemExit(uso)
        principal()
    except CorridaEnCurso as otra:
        salida = SALIDA_CORRIDA_EN_CURSO
        print(describir(otra), file=sys.stderr)
        raise SystemExit(SALIDA_CORRIDA_EN_CURSO) from otra
    except SystemExit as exc:
        # `SystemExit("texto")` sale con 1 y el texto por stderr: aquí, 1.
        salida = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        raise
    except KeyboardInterrupt:
        salida = "interrumpido"
        raise
    except BaseException:
        salida = 1
        log.error("comando.excepcion", exc_info=True)
        raise
    finally:
        segundos = round(reloj() - inicio, 3)
        # Una parada pedida (SIGTERM, Ctrl-C) o un turno ocupado no es una caída: WARNING, no ERROR.
        nivel = (logging.INFO if salida == 0
                 else logging.WARNING
                 if salida in (128 + signal.SIGTERM, "interrumpido", SALIDA_CORRIDA_EN_CURSO)
                 else logging.ERROR)
        log.log(nivel, "comando.fin", extra={"campos": {"salida": salida, "segundos": segundos}})
