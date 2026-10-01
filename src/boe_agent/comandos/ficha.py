"""El punto de entrada de sólo lectura de F1:
`python -m boe_agent.comandos.ficha <NIF | texto>`.

Imprime la ficha de UNA entidad: cabecera y grafías, el bloque de
concesiones, el bloque de contratos (su dinero es el propio; los lotes que
comparte con otros adjudicatarios van aparte, en `compartidos`, con el
importe del lote entero y sin sumarlo, S9c), las filas de `v_cobertura` de
los dos libros con los periodos barridos, y el aviso. **No aplica ninguna migración,
no escribe nada y no sale a la red.** Los dos bloques no se suman en
ninguna línea. Un texto se busca por su nombre en los dos libros (P3b):
concesiones y contratos del BOE; lo enmascarado o sin NIF nunca tiene
ficha, sólo se cuenta y se dice en una línea, `linea_sin_ficha`.

Salidas: 0 ficha impresa; 1 ninguna coincidencia, varias, o una clave (por
NIF o por nombre) sin filas en ningún libro; 2 sin argumento, entrada con
`*`, o esquema incompleto. Las dos primeras de 2 salen sin conectar.

Spec: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.4.
Spec: `docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md` §2.4.
"""

import sys

from boe_agent.comandos import cobertura
from boe_agent.db import ficha
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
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


def linea_sin_ficha(texto: str, n: int) -> str:
    """La línea que dice cuántos contratos casaron sin NIF completo: no
    tienen ficha, y sin esta línea una ficha abierta por nombre se leería
    como si el nombre sólo hubiera casado con ella."""
    return (
        f"además casan {n} adjudicaciones del BOE con NIF enmascarado o ausente;"
        f' sin ficha (python -m boe_agent.comandos.buscar "{texto}")'
    )


MAXIMO_FILAS = 20

#: Un título de convocatoria llega a cientos de caracteres; en una fila se
#: corta aquí con `…`, y la fila sigue diciendo su id.
ANCHO_TEXTO = 100

#: Las de la ficha más las de `v_cobertura`: sin las segundas, un esquema a
#: medias fallaría dentro de la vista con otro error.
TABLAS_EXIGIDAS = tuple(dict.fromkeys(ficha.TABLAS_EXIGIDAS + cobertura.TABLAS_EXIGIDAS))


def _valor(v) -> str:
    if v is None:
        return "-"
    texto = str(v)
    return texto if len(texto) <= ANCHO_TEXTO else texto[: ANCHO_TEXTO - 1] + "…"


def _agrupacion(titulo: str, columnas: tuple[str, ...], filas: tuple[tuple, ...]) -> None:
    print(f"   {titulo} ({len(filas)} filas)")
    print("   " + " · ".join(columnas))
    for fila in filas[:MAXIMO_FILAS]:
        print("   " + " · ".join(_valor(v) for v in fila))
    if len(filas) > MAXIMO_FILAS:
        print(f"   … y {len(filas) - MAXIMO_FILAS} filas más")


def _grafias(etiqueta: str, grafias: tuple[tuple[str, int], ...]) -> None:
    if grafias:
        partes = " · ".join(f"{nombre} ×{veces}" for nombre, veces in grafias)
        print(f"{etiqueta} ({len(grafias)}): {partes}")


def _cobertura(f: ficha.Ficha) -> None:
    """Los periodos y todas las compañeras, con el formateador de
    `comandos/cobertura.py`: una sola forma de imprimir una fila de
    `v_cobertura` en toda la casa."""
    print("## cobertura")
    print("periodo barrido [concesiones]:")
    barridos = [fila for fila in f.periodo if fila[0] == "concesiones"]
    if barridos:
        cobertura.informar(barridos)
    else:
        print("   ninguno")
    observadas = [fila for fila in f.periodo if fila[0] == "contratos"]
    if observadas:
        print(
            f"periodo observado [contratos]: {len(observadas)} ventanas con sumario,"
            f" {observadas[0][2]}..{observadas[-1][2]}"
        )
    else:
        print("periodo observado [contratos]: ninguna ventana con sumario")
    print("compañeras:")
    cobertura.informar(f.companeras)


def informar(f: ficha.Ficha, *, aviso_sin_ficha: str | None = None) -> None:
    """Imprime la ficha en el orden fijo del diseño §2.4. No devuelve nada,
    no toca la base y no sale a la red.

    Si llega `aviso_sin_ficha`, va justo después de la cabecera (P3b §2.4).

    Por qué no hay línea de total: los dos libros no se suman, y una línea
    que los juntara sería la única forma de que la ficha lo hiciera."""
    cab = f.cabecera
    if cab.nombre_preferido is None:
        print(f"# {cab.clave}  (sin fila en entidad)")
    else:
        print(f"# {cab.clave}  {cab.nombre_preferido}  · tipo {cab.tipo_entidad}")
    if aviso_sin_ficha is not None:
        print(aviso_sin_ficha)
    _grafias("grafías de concesiones", f.grafias_concesiones)
    _grafias("grafías del BOE", f.grafias_boe)

    c = f.concesiones
    if c.n == 0:
        print("## concesiones: 0 vigentes")
        print("   (sin filas)")
    else:
        print(f"## concesiones: {c.n} vigentes · {c.ayuda_equivalente} ayuda_equivalente"
              f" · {c.desde}..{c.hasta}")
        _agrupacion("por convocante",
                    ("nivel1", "nivel2", "nivel3", "concesiones", "ayuda_equivalente"),
                    c.por_convocante)
        _agrupacion("por convocatoria",
                    ("id_convocatoria", "convocatoria", "concesiones", "ayuda_equivalente"),
                    c.por_convocatoria)

    k = f.contratos
    if isinstance(k, ficha.NoAplica):
        print("## contratos")
        print(f"   no aplica: {k.motivo}")
    elif k.n == 0:
        print(f"## contratos: nif_adjudicatario = {k.nif} · 0 vigentes")
        print("   (sin filas)")
    else:
        print(f"## contratos: nif_adjudicatario = {k.nif} · {k.n} vigentes"
              f" · {k.importe_propio} importe_propio · {k.anuncios} anuncios")
        _agrupacion("por órgano",
                    ("nif_organo", "organo", "contratos", "importe_propio"), k.por_organo)
        _agrupacion("por anuncio",
                    ("documento_id", "lote", "importe_propio"), k.por_anuncio)
        if k.compartidos:
            _agrupacion("compartidos",
                        ("documento_id", "lote", "adjudicatarios", "importe_lote"),
                        k.compartidos)
            print("   importe_lote es el del lote entero, no suyo; no se suma a importe_propio")

    _cobertura(f)
    print(AVISO)


def _candidata(fila: tuple) -> str:
    clave, nombre, grafias_c, veces_c, grafias_k, adjudicaciones = fila
    partes = [clave, _valor(nombre)]
    if veces_c is not None:
        partes.append(f"concesiones {grafias_c} grafías, {veces_c} veces")
    if adjudicaciones is not None:
        partes.append(f"contratos {grafias_k} grafías, {adjudicaciones} adjudicaciones")
    return "   " + " · ".join(partes)


def _candidatas(texto: str, r: ficha.Candidatas) -> None:
    print(f'"{texto}": {r.total} claves coinciden; la ficha necesita una.')
    for fila in r.filas:
        print(_candidata(fila))
    if r.total > len(r.filas):
        print(f"   … y {r.total - len(r.filas)} más")
    print("repite con el NIF: python -m boe_agent.comandos.ficha <NIF>")


def _main() -> None:
    """Lee `sys.argv[1:]` unido con espacios, lo clasifica y, si hay algo
    que leer, conecta a `BOE_AGENT_DSN`, resuelve y lee la ficha en una
    sola instantánea. Sale como dice el docstring del módulo. **No aplica
    ninguna migración y no escribe nada.** Cierra siempre la conexión. No
    sale a la red.

    Transacción: las de `db.ficha`, deshechas siempre.

    Por qué lo enmascarado sale antes de conectar: rechazarlo después de
    leer ya habría consultado la base por un valor que no identifica a
    nadie."""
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

    buscado = texto.strip()
    sin_ficha = None
    if resolucion.sin_ficha:
        sin_ficha = linea_sin_ficha(buscado, resolucion.sin_ficha)

    if isinstance(resolucion, ficha.Ninguna):
        print(f'"{buscado}": ninguna entidad ni adjudicatario coincide')
        if sin_ficha:
            print(sin_ficha)
        raise SystemExit(1)
    if isinstance(resolucion, ficha.Candidatas):
        _candidatas(buscado, resolucion)
        if sin_ficha:
            print(sin_ficha)
        raise SystemExit(1)
    if leida.vacia:
        print(f"ningún libro tiene filas para {leida.cabecera.clave}")
        if sin_ficha:
            print(sin_ficha)
        _cobertura(leida)
        raise SystemExit(1)
    informar(leida, aviso_sin_ficha=sin_ficha)


if __name__ == "__main__":
    _main()
