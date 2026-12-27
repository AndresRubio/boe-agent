"""El punto de entrada de sólo lectura de la ficha:
`python -m boe_agent.comandos.ficha <NIF | texto>`.

Imprime la ficha de una entidad: cabecera y grafías, el bloque de
concesiones, el bloque de contratos (su dinero es el propio; los lotes que
comparte con otros adjudicatarios van aparte, en `compartidos`, con el
importe del lote entero y sin sumarlo; después, qué se compró por código CPV
del anuncio y cuántas adjudicaciones marca el BOE como PYME), las filas de
`v_cobertura` de los dos libros con los periodos barridos y las dos de
`v_cobertura_paginas`, y el aviso. No aplica migraciones, no escribe nada y no
sale a la red. Los dos bloques no se suman en ninguna línea. Un texto se busca
por su nombre en los dos libros (concesiones y contratos del BOE); lo
enmascarado o sin NIF nunca tiene ficha, sólo se cuenta y se dice en una
línea, `linea_sin_ficha`.

Una ficha leída (con filas o vacía) acaba con `ETIQUETA_COMPROMISOS`: sus
cifras son compromisos, no pagos. La imprime `_main` y no `lineas_salida`,
porque la página `/ficha` la lleva de `base.html`.

Salidas: 0 ficha impresa; 1 ninguna coincidencia, varias, o una clave (por
NIF o por nombre) sin filas en ningún libro; 2 sin argumento, entrada con
`*`, o esquema incompleto. Las dos primeras de 2 salen sin conectar.

Los constructores de líneas que la página `/ficha` reutiliza (`linea_sin_ficha`,
`lineas_cobertura`, `lineas_ficha`, `lineas_candidatas` y `lineas_salida`) son
puros: no tocan la base ni la red.

Spec: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.4.
Spec: `docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md` §2.4.
Spec: `docs/superpowers/specs/2026-10-19-unidad-a2b-a3b-paginas-design.md` DAb-4.
Spec: `docs/superpowers/specs/2026-10-01-unidad-s9c-varios-adjudicatarios-design.md`
"""

import sys
from collections.abc import Callable

from boe_agent.comandos import cobertura
from boe_agent.db import ficha
from boe_agent.db.conexion import conectar
from boe_agent.db.entidades import Cuota
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS
from boe_agent.dominio.entrada_ficha import Enmascarado, clasificar

USO = 'uso: python -m boe_agent.comandos.ficha <NIF | texto>   (p. ej. Q2866001G o "cruz roja")'

MENSAJE_ENMASCARADO = (
    "la entrada contiene '*': un NIF enmascarado no identifica a una persona"
    " y la búsqueda no usa comodines; no se hace ficha"
)

AVISO = (
    "AVISO: concesiones y contratos son dos libros y aquí no se suman nunca.\n"
    "Las cifras cubren sólo los periodos de arriba: fuera de ellos no hay\n"
    '"cero", hay "no mirado".'
)


def linea_sin_ficha(texto: str, n: int, *, en_la_web: bool = False) -> str:
    """La línea que dice cuántos contratos casaron sin NIF completo: no tienen
    ficha, y sin esta línea una ficha abierta por nombre se leería como si el
    nombre sólo hubiera casado con ella.

    Con `en_la_web`, el siguiente paso es la búsqueda de la propia demo: la
    página pinta estas líneas tal cual y no puede dar una orden de terminal."""
    como = (
        "la búsqueda de la página los lista con el mismo texto"
        if en_la_web
        else f'python -m boe_agent.comandos.buscar "{texto}"'
    )
    return (
        f"además casan {n} adjudicaciones del BOE con NIF enmascarado o ausente;"
        f" sin ficha ({como})"
    )


#: La nota bajo la agrupación por CPV.
NOTA_CPV = "un anuncio con varios códigos cuenta en cada código; estas filas no se suman"

#: Lo que dice una adjudicación sin la marca PYME: el BOE imprime la frase
#: cuando lo es y nada cuando no, así que la falta no es un "no".
NOTA_SIN_MARCA = "sin marca: el anuncio no dice si el adjudicatario es PYME; el BOE no publica un «no»"

MAXIMO_FILAS = 20

#: Un título de convocatoria llega a cientos de caracteres; en una fila se
#: corta aquí con `…`, y la fila sigue diciendo su id.
ANCHO_TEXTO = 100

#: Las de la ficha más las de `v_cobertura`: sin las segundas, un esquema a
#: medias fallaría dentro de la vista con otro error.
TABLAS_EXIGIDAS = tuple(dict.fromkeys(ficha.TABLAS_EXIGIDAS + cobertura.TABLAS_EXIGIDAS))


#: Lo que se le hace a un texto antes de cortarlo. Tapar va antes: un corte en
#: medio de un NIF deja cifras que ya no lo parecen, y nadie las tapa después.
Tapar = Callable[[str], str]


def _valor(v, tapar: Tapar = str) -> str:
    if v is None:
        return "-"
    texto = tapar(str(v))
    return texto if len(texto) <= ANCHO_TEXTO else texto[: ANCHO_TEXTO - 1] + "…"


def _lineas_agrupacion(
    titulo: str, columnas: tuple[str, ...], filas: tuple[tuple, ...], tapar: Tapar
) -> list[str]:
    salida = [f"   {titulo} ({len(filas)} filas)", "   " + " · ".join(columnas)]
    salida.extend("   " + " · ".join(_valor(v, tapar) for v in fila) for fila in filas[:MAXIMO_FILAS])
    if len(filas) > MAXIMO_FILAS:
        salida.append(f"   … y {len(filas) - MAXIMO_FILAS} filas más")
    return salida


def _lineas_grafias(etiqueta: str, grafias: tuple[tuple[str, int], ...]) -> list[str]:
    if not grafias:
        return []
    partes = " · ".join(f"{nombre} ×{veces}" for nombre, veces in grafias)
    return [f"{etiqueta} ({len(grafias)}): {partes}"]


def lineas_cobertura(f: ficha.Ficha) -> list[str]:
    """Los periodos y todas las compañeras, con los formateadores de
    `comandos/cobertura.py` (`lineas_periodo` y `lineas`): una sola forma de
    escribir una fila de `v_cobertura` en toda la casa.

    Devuelve líneas porque la página `/ficha` de la demo pinta exactamente lo
    que el comando imprime."""
    salida = ["## cobertura", *cobertura.lineas_periodo(f.periodo)]
    salida.append("compañeras:")
    salida.extend(cobertura.lineas(f.companeras))
    salida.extend(cobertura.lineas(f.companeras_paginas))
    return salida


def _cobertura(f: ficha.Ficha) -> None:
    for linea in lineas_cobertura(f):
        print(linea)


def lineas_ficha(
    f: ficha.Ficha, *, aviso_sin_ficha: str | None = None, tapar: Tapar = str
) -> list[str]:
    """La ficha en el orden fijo del diseño 2026-09-23-unidad-f1-ficha §2.4. Si
    llega `aviso_sin_ficha`, va justo después de la cabecera (diseño
    2026-09-24-unidad-p3b-adjudicatarios §2.4).

    No hay línea de total: los dos libros no se suman, y una línea que los
    juntara sería la única forma de que la ficha lo hiciera."""
    salida = []
    cab = f.cabecera
    if cab.nombre_preferido is None:
        salida.append(f"# {cab.clave}  (sin fila en entidad)")
    else:
        salida.append(f"# {cab.clave}  {cab.nombre_preferido}  · tipo {cab.tipo_entidad}")
    if aviso_sin_ficha is not None:
        salida.append(aviso_sin_ficha)
    salida.extend(_lineas_grafias("grafías de concesiones", f.grafias_concesiones))
    salida.extend(_lineas_grafias("grafías del BOE", f.grafias_boe))

    c = f.concesiones
    if c.n == 0:
        salida.extend(["## concesiones: 0 vigentes", "   (sin filas)"])
    else:
        salida.append(f"## concesiones: {c.n} vigentes · {c.ayuda_equivalente} ayuda_equivalente"
                      f" · {c.desde}..{c.hasta}")
        salida.extend(_lineas_agrupacion(
            "por convocante",
            ("nivel1", "nivel2", "nivel3", "concesiones", "ayuda_equivalente"),
            c.por_convocante, tapar))
        salida.extend(_lineas_agrupacion(
            "por convocatoria",
            ("id_convocatoria", "convocatoria", "concesiones", "ayuda_equivalente"),
            c.por_convocatoria, tapar))

    k = f.contratos
    if isinstance(k, ficha.NoAplica):
        salida.extend(["## contratos", f"   no aplica: {k.motivo}"])
    elif k.n == 0:
        salida.extend([f"## contratos: nif_adjudicatario = {k.nif} · 0 vigentes",
                       "   (sin filas)"])
    else:
        salida.append(f"## contratos: nif_adjudicatario = {k.nif} · {k.n} vigentes"
                      f" · {k.importe_propio} importe_propio · {k.anuncios} anuncios")
        salida.extend(_lineas_agrupacion(
            "por órgano", ("nif_organo", "organo", "contratos", "importe_propio"),
            k.por_organo, tapar))
        salida.extend(_lineas_agrupacion(
            "por anuncio", ("documento_id", "lote", "importe_propio"), k.por_anuncio, tapar))
        if k.compartidos:
            salida.extend(_lineas_agrupacion(
                "compartidos", ("documento_id", "lote", "adjudicatarios", "importe_lote"),
                k.compartidos, tapar))
            salida.append(
                "   importe_lote es el del lote entero, no suyo; no se suma a importe_propio")
        salida.extend(_lineas_cpv_y_pyme(k, tapar))

    salida.extend(lineas_cobertura(f))
    salida.append(AVISO)
    return salida


def _lineas_cpv_y_pyme(k: ficha.BloqueContratos, tapar: Tapar) -> list[str]:
    """Las líneas del bloque de contratos sobre qué se compró, por código CPV
    del anuncio, y la marca PYME de las adjudicaciones. Con los valores por
    defecto de `BloqueContratos`, ninguna.

    La lista por adjudicación sale sólo con marcas mezcladas: si todas
    coinciden, el par ya dice lo que lleva cada una."""
    salida = []
    if k.por_cpv:
        salida.extend(_lineas_agrupacion(
            "qué se compró, por código CPV del anuncio",
            ("cpv_codigo", "cpv_etiquetas", "anuncios", "lotes"), k.por_cpv, tapar))
        salida.append(f"   {NOTA_CPV}")
    if k.con_marca_pyme is not None:
        cuota = Cuota(k.con_marca_pyme, k.n, "sus contratos vigentes")
        porcentaje = (
            "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        )
        salida.append(f"   adjudicaciones con marca PYME: {cuota.numerador}/{cuota.denominador}"
                      f" = {porcentaje}  [{cuota.poblacion}]")
        if k.con_marca_pyme < k.n:
            salida.append(f"   {NOTA_SIN_MARCA}")
        if 0 < k.con_marca_pyme < k.n:
            salida.extend(_lineas_agrupacion(
                "marca PYME por adjudicación", ("documento_id", "lote", "marca_pyme"),
                tuple((documento_id, lote, "sí" if es_pyme else "sin marca")
                      for documento_id, lote, es_pyme in k.marca_por_adjudicacion), tapar))
    return salida


def informar(f: ficha.Ficha, *, aviso_sin_ficha: str | None = None) -> None:
    """Imprime `lineas_ficha(f, aviso_sin_ficha=...)`."""
    for linea in lineas_ficha(f, aviso_sin_ficha=aviso_sin_ficha):
        print(linea)


def _candidata(fila: tuple, tapar: Tapar) -> str:
    clave, nombre, grafias_c, veces_c, grafias_k, adjudicaciones = fila
    partes = [clave, _valor(nombre, tapar)]
    if veces_c is not None:
        partes.append(f"concesiones {grafias_c} grafías, {veces_c} veces")
    if adjudicaciones is not None:
        partes.append(f"contratos {grafias_k} grafías, {adjudicaciones} adjudicaciones")
    return "   " + " · ".join(partes)


def lineas_candidatas(
    texto: str, r: ficha.Candidatas, *, en_la_web: bool = False, tapar: Tapar = str
) -> list[str]:
    """Las claves que casan, con su cuenta total, y cómo repetir con una sola.
    Con `en_la_web`, el paso es pulsar un NIF, no teclear un comando: en la
    página los de la lista ya salen enlazados a su ficha."""
    salida = [f'"{texto}": {r.total} claves coinciden; la ficha necesita una.']
    salida.extend(_candidata(fila, tapar) for fila in r.filas)
    if r.total > len(r.filas):
        salida.append(f"   … y {r.total - len(r.filas)} más")
    salida.append(
        "repite con el NIF: cada clave de la lista enlaza a su ficha"
        if en_la_web
        else "repite con el NIF: python -m boe_agent.comandos.ficha <NIF>"
    )
    return salida


def _candidatas(texto: str, r: ficha.Candidatas) -> None:
    for linea in lineas_candidatas(texto, r):
        print(linea)


def lineas_salida(
    buscado: str, resolucion, leida, *, en_la_web: bool = False, tapar: Tapar = str
) -> tuple[list[str], int]:
    """Lo que `_main` imprime por stdout tras leer, y su código de salida: 0
    con una ficha con filas, 1 con ninguna coincidencia, con candidatas o
    con una ficha vacía. `leida` es `None` salvo con `Unica`.

    La página `/ficha` de la demo pinta exactamente esto: con la rama de cada
    caso escrita una sola vez, la página no puede olvidar la línea de los
    contratos sin ficha ni la cobertura de una ficha vacía. `en_la_web` sólo
    cambia el siguiente paso de las dos líneas que en el terminal es un
    comando, y `tapar` se aplica a cada valor antes de cortarlo."""
    sin_ficha = (
        linea_sin_ficha(buscado, resolucion.sin_ficha, en_la_web=en_la_web)
        if resolucion.sin_ficha
        else None
    )
    extra = [sin_ficha] if sin_ficha else []
    if isinstance(resolucion, ficha.Ninguna):
        return [f'"{buscado}": ninguna entidad ni adjudicatario coincide', *extra], 1
    if isinstance(resolucion, ficha.Candidatas):
        return [*lineas_candidatas(buscado, resolucion, en_la_web=en_la_web, tapar=tapar),
                *extra], 1
    if leida.vacia:
        return [f"ningún libro tiene filas para {leida.cabecera.clave}", *extra,
                *lineas_cobertura(leida)], 1
    return lineas_ficha(leida, aviso_sin_ficha=sin_ficha, tapar=tapar), 0


def _main() -> None:
    """Lee `sys.argv[1:]` unido con espacios, lo clasifica y, si hay algo
    que leer, conecta a `BOE_AGENT_DSN`, resuelve y lee la ficha en una
    sola instantánea. Sale como dice el docstring del módulo.

    Transacción: las de `db.ficha`, deshechas siempre.

    Lo enmascarado sale antes de conectar: rechazarlo después de leer ya
    habría consultado la base por un valor que no identifica a nadie."""
    texto = " ".join(sys.argv[1:])
    if not texto.strip():
        print(USO, file=sys.stderr)
        raise SystemExit(2)
    entrada = clasificar(texto)
    if isinstance(entrada, Enmascarado):
        print(MENSAJE_ENMASCARADO, file=sys.stderr)
        raise SystemExit(2)

    conn = conectar()
    try:
        resolucion = ficha.resolver(conn, entrada)
        leida = None
        if isinstance(resolucion, ficha.Unica):
            leida = ficha.leer_ficha(conn, resolucion.clave, tablas=TABLAS_EXIGIDAS)
    except EsquemaIncompleto as exc:
        print(f"no se puede hacer la ficha: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    lineas, codigo = lineas_salida(texto.strip(), resolucion, leida)
    for linea in lineas:
        print(linea)
    if leida is not None:
        # Sólo tras una ficha: las candidatas y "ninguna coincide" no imprimen
        # dinero.
        print(ETIQUETA_COMPROMISOS)
    if codigo:
        raise SystemExit(codigo)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("ficha", _main)
