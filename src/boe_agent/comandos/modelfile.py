"""Imprime el Modelfile que hornea el prompt congelado de la demo en un modelo
de Ollama (diseño de la demo §5.4, DW-19):
`python -m boe_agent.comandos.modelfile <modelo-base> > Modelfile`.

Lee `BOE_DEMO_DSN_CHAT` (la copia, como el rol del chat), lee el esquema como
`comandos.web` y escribe el Modelfile en la salida estándar. En la salida de
errores deja una línea con la orden `ollama create` que lo construye, con el
nombre que lleva la huella (`boe-demo-<base>:<huella>`). Capa `comandos/`.
**No aplica ninguna migración, no escribe en la base y no llama a Ollama**:
`ollama create` es del dueño.

Sale con 2, nombrándolo, si falta la variable, la copia no responde, no tiene
el esquema o algún texto del prompt trae tres comillas seguidas.

Un Modelfile no guarda ninguna caché KV: fija el prompt y las opciones. Al
arrancar, `comandos.web` y `comandos.evaluar_preguntas` comprueban que el
modelo trae el mismo prompt que la app calcula, y si no, no arrancan.
"""

import os
import sys

import psycopg

# Un comando importa aquí a otro, como `evaluar_preguntas` importa a `web`:
# `AGENTS.md` prohíbe que alguien de DEBAJO importe `comandos/`, no esto.
# Reutiliza `web.NUM_CTX`, para que el modelo horneado lleve el contexto con
# el que la demo sirve.
from boe_agent.comandos import web
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.pregunta import esquema, instrucciones
from boe_agent.pregunta.traductor import NUM_PREDICT

USO = "uso: BOE_DEMO_DSN_CHAT=… python -m boe_agent.comandos.modelfile <modelo-base>"


def _salir(mensaje: str) -> None:
    print(mensaje, file=sys.stderr)
    raise SystemExit(2)


def _main(argv: list[str] | None = None) -> None:
    argumentos = sys.argv[1:] if argv is None else argv
    if len(argumentos) != 1:
        _salir(USO)
    base = argumentos[0]
    dsn = os.environ.get("BOE_DEMO_DSN_CHAT")
    if not dsn:
        _salir("falta BOE_DEMO_DSN_CHAT")
    try:
        conn = conectar(dsn)
        try:
            esquema_texto = esquema.texto_del_esquema(conn)
        finally:
            conn.close()
    except psycopg.OperationalError as exc:
        _salir(f"no se puede conectar a la copia de la demo: {exc}")
    except EsquemaIncompleto as exc:
        _salir(f"la copia de la demo no tiene el esquema: {exc}")
    ejemplos = instrucciones.cargar_ejemplos()
    try:
        texto = instrucciones.modelfile(base, esquema_texto, ejemplos, num_ctx=web.NUM_CTX,
                                        num_predict=NUM_PREDICT)
    except ValueError as exc:
        _salir(str(exc))
    nombre = instrucciones.nombre_horneado(base, instrucciones.huella(esquema_texto, ejemplos))
    sys.stdout.write(texto)
    print(f"ollama create {nombre} -f <fichero>   # guarda la salida en <fichero> antes",
          file=sys.stderr)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("modelfile", _main, argumentos=sys.argv[1:])
