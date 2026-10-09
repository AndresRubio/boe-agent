"""Las reglas, los ejemplos y el orden de los mensajes del prompt (diseño de
la demo §5.1, 2 y §5.3).

Capa `pregunta/`, sin base ni red. Las reglas salen de AGENTS.md y de las
vistas; los ejemplos, de `datos/ejemplos_prompt.csv`, que no comparte ni
texto ni plantilla de SQL con las preguntas de evaluación (§6). `huella`
identifica el prompt congelado con el que se puntúa un modelo.
"""

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from boe_agent.pregunta.traductor import Mensaje

REGLAS = (
    'Responde sólo con un objeto JSON {"sql": ..., "explicacion": ...}.',
    "sql es UNA consulta de PostgreSQL 16 que empieza por SELECT o WITH, o null si los datos"
    " no pueden responder la pregunta.",
    "explicacion dice qué hace la consulta, en el idioma de la pregunta; nunca da cifras,"
    " porque la escribes antes de que existan las filas.",
    "Las filas vigentes son las de valid_to IS NULL; las vistas ya lo aplican.",
    "El dinero de una concesión es ayuda_equivalente, nunca importe.",
    "El dinero de contratos de un adjudicatario es sum(importe_propio); el de un conjunto de"
    " lotes (por órgano, procedimiento, tipo o fecha) es sum(importe_lote) FILTER (WHERE"
    " representa_al_lote), porque importe_lote se repite en cada adjudicatario del lote;"
    " nunca sumes importe_adjudicacion.",
    "Un nombre nunca se compara con = ni con LIKE: las fuentes lo escriben en mayúsculas,"
    " minúsculas o abreviado. Convocante: v_concesion_rollup r JOIN buscar_convocantes('texto')"
    " b ON b.id = r.convocante_id. Beneficiario: JOIN buscar_entidades('texto') e ON e.nif ="
    " nif_beneficiario. Convocatoria: buscar_convocatorias('texto'), que da id_convocatoria."
    " Órgano: buscar_organos('texto'), que da nif_organo. Adjudicatario: adjudicatario_raw"
    " ILIKE '%texto%'.",
    "Los demás valores de texto (procedimientos_raw, tipo_contrato_raw, descripcion…) se"
    " comparan con ILIKE, porque su mayúscula varía.",
    "Usa sólo las columnas que el esquema da a cada relación. concesion no tiene"
    " convocante_id (v_concesion_rollup sí); las v_metrica_* no traen nombres: un"
    " convocante_id se nombra uniéndolo a convocante.id, una clave a entidad.clave.",
    "Al agrupar o clasificar por una clave (NIF, id), quita la clave nula con WHERE … IS NOT"
    " NULL y ordena con DESC NULLS LAST.",
    "Cuántos de un total tienen un defecto se lee de v_cobertura (numerador, denominador),"
    " con libro, figura y ventana IS NULL para el total; no lo recalcules. Figuras de"
    " contratos: adjudicatario sin clave; completitud del sumario; comprador sin dominio"
    " mapeado; comprador sin fila en organo; contrato sin comprador; cuarentena; cuarentena"
    " con contrato vigente; dias en dead_letter; dinero en lotes compartidos; dinero retirado;"
    " dinero sin clave; lote adjudicado en 0,00 euros; lote con varios adjudicatarios; lote"
    " sin procedimiento; registros retirados; ventanas cuya última observación es fallo."
    " De concesiones: bandera blanda; beneficiario sin fila en entidad; beneficiario sin tipo"
    " de entidad; convocatoria sin ruta clasificada; cuarentena; descartes de L0; dias en"
    " dead_letter; dinero de beneficiario sin tipo; dinero de convocatoria sin ruta; dinero no"
    " atribuido; dinero retirado; no atribuidos; registros retirados; retraso negativo; sin"
    " convocante en la dimension; ventanas del mes barridas.",
    "La fecha de un contrato es l0_documentos.ventana::date, unida por documento_id a través de"
    " (SELECT DISTINCT documento_id, ventana FROM l0_documentos); las fechas de una concesión"
    " son sus columnas fecha_*.",
    "Concesiones y contratos son dos libros: nunca sumes una cifra de uno con una del otro.",
    "Las vistas v_metrica_* ya aplican sus reglas: úsalas cuando respondan a la pregunta.",
    "Limita las listas a lo que se pide, con LIMIT.",
)

_PAQUETE_DATOS = "boe_agent.datos"
_NOMBRE_EJEMPLOS = "ejemplos_prompt.csv"


@dataclass(frozen=True)
class Ejemplo:
    pregunta: str
    sql: str | None
    explicacion: str


def cargar_ejemplos(*, ruta: Path | None = None) -> tuple[Ejemplo, ...]:
    """Las filas de `ejemplos_prompt.csv` (`pregunta,sql,explicacion`); un
    `sql` vacío es `None`. Lanza `ValueError` si falta una columna."""
    texto = (ruta.read_text(encoding="utf-8") if ruta is not None else
             resources.files(_PAQUETE_DATOS).joinpath(_NOMBRE_EJEMPLOS).read_text(
                 encoding="utf-8"))
    lector = csv.DictReader(io.StringIO(texto))
    if lector.fieldnames != ["pregunta", "sql", "explicacion"]:
        raise ValueError(f"{_NOMBRE_EJEMPLOS}: columnas {lector.fieldnames}")
    ejemplos = []
    for f in lector:
        if None in f or None in f.values():
            raise ValueError(f"{_NOMBRE_EJEMPLOS}, línea {lector.line_num}: "
                             "faltan o sobran campos")
        ejemplos.append(Ejemplo(f["pregunta"].strip(), f["sql"].strip() or None,
                                f["explicacion"].strip()))
    return tuple(ejemplos)


def _sistema(esquema_texto: str) -> str:
    reglas = "\n".join(f"- {regla}" for regla in REGLAS)
    return (
        "Traduces preguntas sobre gasto público español a SQL de PostgreSQL. Hay dos libros:"
        " concesiones (subvenciones, BDNS) y contratos (BOE, sección 5A), de enero y febrero"
        f" de 2025.\n\nReglas:\n{reglas}\n\nEsquema (relación — qué es una fila; columnas):\n"
        f"{esquema_texto}"
    )


def mensajes(esquema_texto: str, ejemplos, pregunta: str) -> list[Mensaje]:
    """El sistema, cada ejemplo como pregunta y respuesta, y la pregunta."""
    salida = [Mensaje("system", _sistema(esquema_texto))]
    for e in ejemplos:
        salida.append(Mensaje("user", e.pregunta))
        salida.append(Mensaje("assistant", json.dumps(
            {"sql": e.sql, "explicacion": e.explicacion}, ensure_ascii=False)))
    salida.append(Mensaje("user", pregunta))
    return salida


#: Lo más largo que un error vuelve al modelo (G1 §2.2). Por qué: un error de
#: Postgres puede repetir la consulta entera con su pista, y el modelo sólo
#: necesita el principio para corregir; lo que ve el modelo es su propia salida
#: y este texto, nunca una fila.
LARGO_MAXIMO_ERROR = 400


def reintento(crudo: str, error: str) -> list[Mensaje]:
    """Los dos mensajes que se añaden para el único reintento; `error` se corta
    a `LARGO_MAXIMO_ERROR` caracteres con `…`."""
    if len(error) > LARGO_MAXIMO_ERROR:
        error = error[:LARGO_MAXIMO_ERROR] + "…"
    return [
        Mensaje("assistant", crudo),
        Mensaje("user", f"Esa respuesta falló: {error}. Corrígela y responde con el mismo JSON."),
    ]


def huella(esquema_texto: str, ejemplos) -> str:
    """Doce cifras hexadecimales del sha256 de lo que el modelo lee siempre."""
    h = hashlib.sha256(_sistema(esquema_texto).encode("utf-8"))
    for e in ejemplos:
        h.update(json.dumps([e.pregunta, e.sql, e.explicacion],
                            ensure_ascii=False).encode())
    return h.hexdigest()[:12]


class PromptDistinto(ValueError):
    """El modelo trae horneado un prompt que no es el que la app enviaría."""


def prefijo_horneado(system: str, mensajes_del_modelo, esquema_texto: str, ejemplos) -> int:
    """Cuántos mensajes del principio de `mensajes(...)` trae ya el modelo.

    - Sin `mensajes_del_modelo`: 0. El `system` por defecto del modelo base
      da igual, porque el mensaje de sistema que envía la app lo sustituye.
    - `system` y mensajes iguales al sistema y los pares de ejemplos que la
      app enviaría: `1 + 2 × ejemplos`.
    - Cualquier otra cosa: `PromptDistinto`, con la huella esperada. La del
      modelo no se calcula: no se puede reconstruir de lo que `/api/show` da.
    """
    traidos = list(mensajes_del_modelo)
    if not traidos:
        return 0
    esperado = mensajes(esquema_texto, ejemplos, "")[:-1]
    if [Mensaje("system", system), *traidos] != esperado:
        raise PromptDistinto(
            f"el modelo trae otro prompt que el de la app (huella {huella(esquema_texto, ejemplos)}):"
            " hay que hornearlo de nuevo con `python -m boe_agent.comandos.modelfile`")
    return len(esperado)


def _literal(texto: str) -> str:
    """Un literal de varias líneas de un Modelfile; tres comillas seguidas lo cerrarían."""
    if '"""' in texto:
        raise ValueError("el texto contiene tres comillas seguidas: no cabe en un literal"
                         " de Modelfile")
    return f'"""{texto}"""'


def modelfile(base: str, esquema_texto: str, ejemplos, *, num_ctx: int, num_predict: int) -> str:
    """El Modelfile que hornea el prompt congelado en un modelo derivado de
    `base`: el sistema como `SYSTEM`, cada ejemplo como un `MESSAGE`, y las
    opciones como `PARAMETER`. Lanza `ValueError` si un texto trae tres comillas
    dobles seguidas.

    No guarda ninguna caché KV: el prefill se paga una vez por carga (§5.4)."""
    prefijo = mensajes(esquema_texto, ejemplos, "")[:-1]
    lineas = [
        f"# Prompt congelado de la demo, huella {huella(esquema_texto, ejemplos)}; generado por"
        " boe_agent.comandos.modelfile.",
        "# Un Modelfile no guarda ninguna caché KV: fija el prompt y las opciones, nada más.",
        f"FROM {base}",
        f"PARAMETER num_ctx {num_ctx}",
        "PARAMETER temperature 0",
        f"PARAMETER num_predict {num_predict}",
        f"SYSTEM {_literal(prefijo[0].contenido)}",
    ]
    lineas += [f"MESSAGE {m.rol} {_literal(m.contenido)}" for m in prefijo[1:]]
    return "\n".join(lineas) + "\n"


def nombre_horneado(base: str, huella: str) -> str:
    """`boe-demo-<base en minúsculas, sin :latest ni signos>:<huella>`."""
    limpio = re.sub(r"[^a-z0-9]", "", base.lower().removesuffix(":latest"))
    return f"boe-demo-{limpio}:{huella}"
