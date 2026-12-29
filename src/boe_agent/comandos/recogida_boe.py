"""Recoge un día del BOE: sumario -> identificadores 5A -> un XML por anuncio
-> L0.

    python -m boe_agent.comandos.recogida_boe 2025-03-12
    python -m boe_agent.comandos.recogida_boe --re-observar 2025-03-12

Aplica las migraciones pendientes, recoge un día y sale 0 si está completo (un
día sin edición y un día sin 5A lo están) o 1 si falta algún anuncio declarado.
Hay que exportar `BOE_AGENT_DSN`: no hay valor por defecto, y la base de
desarrollo escucha en el 5433.

Invariantes:
- Sin edición (404 en domingo) y sin 5A (publicó y no tenía nada que contratar)
  son dos hechos distintos, nunca ciertos a la vez: quien busque días sin
  edición no puede encontrarse dentro un miércoles que sí publicó. Los dos
  salen 0; sólo el día con anuncios declarados que faltan sale 1.
- La ausencia se observa, no se supone: el sumario se pide siempre, también en
  domingo, para no perderse una edición extraordinaria.
- El sumario se guarda antes de recorrerlo. Recorrer primero tiraría un sumario
  válido cada vez que el día no trae 5A, justo la prueba de que ese día no tuvo
  nada que contratar, y dejaría el día sin describirse a sí mismo.
- Lo ya almacenado no se vuelve a pedir, y el salto es por documento, no por
  día: por ventana congelaría el día cortado a mitad. El sumario no se salta
  nunca: de él sale el conjunto declarado, y sin volver a pedirlo la cobertura
  sería una creencia en vez de una diferencia de conjuntos.
- Saltar vale porque un documento del BOE es el registro legal de lo publicado y
  las correcciones salen como documentos nuevos; `--re-observar` es la puerta
  explícita por si esa premisa sobre la fuente se cae.
- En el borde del BOE se guardan los bytes exactos que mandó la fuente y no corre
  ningún filtro de personas físicas: en un boletín oficial el adjudicatario es
  parte del acto publicado.

Spec: `docs/superpowers/specs/2026-09-16-unidad-7-boe-design.md`.
Otro diseño que cita un comentario:
`docs/superpowers/specs/2026-11-11-unidad-t1-endurecimiento-design.md`.
"""

import json
import sys
from datetime import date
from typing import NamedTuple

from boe_agent.comandos.argumentos import leer_dia
from boe_agent.db import documentos_integros as docs
from boe_agent.db.escritura import abrir
from boe_agent.fuentes import boe
from boe_agent.red.cliente import AusenciaEsperada, Cliente, RespuestaInvalida


class Resultado(NamedTuple):
    """Lo que se sabe del día después de recogerlo.

    `sin_edicion` y `sin_5a` son dos hechos distintos y nunca son ciertos a la
    vez: el primero dice que el BOE no publicó, el segundo que publicó y no había
    contratación.

    `omitidos` son los anuncios declarados que ya estaban en disco y no se
    volvieron a pedir. Está en el tipo y no sólo en la frase impresa porque es la
    única diferencia observable entre «el día ya estaba entero» y «el día se ha
    recogido entero»: sin él, una re-ejecución no pide nada, no escribe nada y se
    parece demasiado a un día del que no se supo nada.

    `sumario_id` es el identificador que el sumario declara de sí mismo
    (`BOE-S-AAAA-N`). El barrido lo necesita para escribir la fila del día: la
    base exige `sumario_id IS NOT NULL` en los tres desenlaces que afirman que
    hubo edición, y un día sin 5A es uno de ellos. Se devuelve en vez de releerse
    de `l0_documentos` porque aquí se conoce sin consulta. Es `None` sólo cuando
    no hubo edición que lo declarase.

    No sirve para comprobar la secuencia de ediciones: un hueco en `BOE-S-AAAA-N`
    sería evidencia gratis de un día que nunca vimos, pero la regularidad no es un
    invariante (se cumple dentro de un mes y falla entre meses).
    """

    declarados: int
    almacenados: int
    faltan: list[str]
    sin_edicion: bool
    sin_5a: bool
    omitidos: int = 0
    sumario_id: str | None = None


def recoger_dia(
    conn, cliente: Cliente, dia: date, *, re_observar: bool = False
) -> Resultado:
    """Recoge un día. Con `re_observar`, vuelve a pedir todos los anuncios
    declarados aunque ya estén almacenados.

    Devuelve un `Resultado`; lanza `RespuestaInvalida` si el sumario no es JSON
    y `boe.SumarioIlegible` si es JSON con una forma que no conocemos. Sale a la
    red: una petición por el sumario y una por cada anuncio pendiente.

    Transacción: un commit por documento guardado, y ninguna abierta mientras
    se descarga.
    """
    ventana = dia.isoformat()

    # La petición del sumario se hace siempre: cerrar el día por calendario
    # cumpliría "los domingos no dan error" sin preguntar, y no vería jamás una
    # edición extraordinaria de domingo.
    try:
        texto, url = cliente.get_texto_con_url(boe.url_sumario(dia))
    except AusenciaEsperada:
        if boe.es_ausencia_de_edicion(dia):
            return Resultado(0, 0, [], sin_edicion=True, sin_5a=False)
        # Entre semana un 404 es una anomalía: una caída del BOE o una URL
        # mal montada. Ensanchar la ausencia esperada a cualquier 404
        # convertiría eso en un día vacío en silencio.
        raise

    try:
        sumario = json.loads(texto)
    except ValueError as exc:
        # Un sumario que no es JSON es una respuesta mal formada (diseño
        # 2026-11-11-unidad-t1-endurecimiento §2.5), igual que un cuerpo que no
        # es UTF-8 en la puerta de texto. Sin esto, el `JSONDecodeError` (o el
        # `ValueError` de un entero de más de 4.300 cifras) cruzaría
        # `_observar_dia` sin anotarse y tumbaría el proceso.
        raise RespuestaInvalida(
            f"el sumario del BOE de {ventana} no es JSON: {exc}"
        ) from exc

    # Sin identificador no hay clave bajo la que archivar el sumario, así que
    # `SumarioIlegible` aquí es fatal y correcto.
    identificador_sumario = boe.identificador_del_sumario(sumario)

    # Antes de recorrerlo y antes que los anuncios: una caída a mitad deja un día
    # que se describe a sí mismo (el universo declarado está en disco y la
    # diferencia de conjuntos dice qué falta) y un día sin 5A conserva la prueba
    # de que no tuvo nada que contratar.
    docs.guardar_documento(
        conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_SUMARIO,
        ventana=ventana, documento_id=identificador_sumario,
        contenido=texto, source_url=url,
    )

    # `SinSeccion5A` es un día completo con cero anuncios; `SumarioIlegible` es una
    # forma que no conocemos y no se captura: son hermanas y ninguna hereda de la
    # otra, para que este `except` no se lleve la otra por delante.
    try:
        declarados = boe.identificadores_5a(sumario)
    except boe.SinSeccion5A:
        return Resultado(
            0, 0, [], sin_edicion=False, sin_5a=True,
            sumario_id=identificador_sumario,
        )

    # La diferencia de conjuntos se toma antes de descargar: tomarla después deja
    # el día ya recogido costando N+1 peticiones a un servicio público. Y el gasto
    # no se ve en la base (el almacén no escribe cuando el documento no cambió),
    # así que «cero INSERT» no lo habría delatado.
    ya_en_disco = docs.documentos_de(conn, ventana)
    conn.rollback()  # la lectura se cierra antes de descargar nada
    pendientes = (
        list(declarados) if re_observar
        else [i for i in declarados if i not in ya_en_disco]
    )
    omitidos = len(declarados) - len(pendientes)

    # Un commit por documento: una caída deja un día parcial que se completa al
    # repetir, sin sostener una transacción a lo largo de cincuenta peticiones.
    for identificador in pendientes:
        try:
            cuerpo, url_doc = cliente.get_texto_con_url(boe.url_anuncio(identificador))
        except AusenciaEsperada:
            # Un anuncio que el sumario declara y no está es un documento
            # que falta, nunca una ausencia esperada. Se anota y el día sale
            # incompleto; no se traga.
            continue
        boe.exigir_documento(cuerpo, identificador)
        docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana=ventana, documento_id=identificador,
            contenido=cuerpo, source_url=url_doc,
        )

    # La cobertura se sigue leyendo de la tabla y no de lo que esta pasada
    # creyó hacer: un anuncio omitido cuenta como almacenado porque está
    # almacenado, y quien lo dice es el `SELECT`, no la lista de pendientes.
    almacenados = docs.documentos_de(conn, ventana)
    faltan = [i for i in declarados if i not in almacenados]
    return Resultado(
        len(declarados), len(almacenados), faltan,
        sin_edicion=False, sin_5a=False, omitidos=omitidos,
        sumario_id=identificador_sumario,
    )


USO = (
    "uso: python -m boe_agent.comandos.recogida_boe AAAA-MM-DD\n"
    "     python -m boe_agent.comandos.recogida_boe --re-observar"
    " AAAA-MM-DD\n"
    "  (--re-observar vuelve a pedirle al BOE los anuncios que ya"
    " están en disco;"
    " exporta BOE_AGENT_DSN: no hay valor por defecto, y la"
    " base de desarrollo escucha en 5433)"
)


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y recoge un día del BOE
    contra la base configurada en `BOE_AGENT_DSN`. Antes de aplicar toma el
    cerrojo de corrida; si otra corrida lo tiene, sale con 3 (`registro.correr`).

    El día se pasa en ISO como último argumento y se valida antes de conectar.

    La única bandera, `--re-observar`, se compara entera y no por prefijo:
    `--reobservar` mal escrita tiene que enseñar el uso y no puede caer en
    silencio en el camino que salta, que es el que gasta menos y miente más si
    nadie lo pidió.
    """
    re_observar = len(sys.argv) == 3 and sys.argv[1] == "--re-observar"
    if not re_observar and len(sys.argv) != 2:
        raise SystemExit(USO)
    dia = leer_dia(sys.argv[-1], USO)

    conn = abrir()
    try:
        with Cliente() as cliente:
            r = recoger_dia(conn, cliente, dia, re_observar=re_observar)
    finally:
        conn.close()

    if r.sin_edicion:
        # El BOE no publicó: no se nombra la 5A, porque no hay sección que echar
        # en falta en una edición que no existe.
        print(f"{dia}: sin edición (404 observado, no supuesto)")
        raise SystemExit(0)

    if r.sin_5a:
        # Publicó, y no había nada que contratar. El sumario queda en disco:
        # es la prueba del cero, y sin él el día no se describe a sí mismo.
        print(
            f"{dia}: edición publicada sin sección 5A: 0 anuncios de "
            f"contratación declarados (el sumario queda almacenado)"
        )
        raise SystemExit(0)

    # El denominador va siempre, y si se omitió algo se dice cuántos: sin esa
    # coletilla, una re-ejecución que no pide ni escribe nada es indistinguible
    # de una recogida entera para quien mira la salida.
    parte = f"{dia}: {r.almacenados} de {r.declarados} anuncios declarados almacenados"
    if r.omitidos:
        parte += (
            f" ({r.omitidos} ya estaban en disco y no se volvieron a pedir;"
            f" {r.declarados - r.omitidos} pedidos al BOE)"
        )
    print(parte)
    if r.faltan:
        # La cifra va con su denominador y con los nombres. Un recuento solo
        # deja al operador sin saber qué volver a pedir.
        print(
            f"faltan {len(r.faltan)} de {r.declarados}: {', '.join(r.faltan)}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("recogida_boe", _main, uso=USO, argumentos=sys.argv[1:])
