"""Punto de entrada de sólo lectura que busca un texto en los cinco corpus de P3 y P3b.

Capa `comandos/`: abre la conexión y la cierra. **No aplica ninguna
migración** -- el quinto modo de sólo lectura del proyecto, junto a
`barrido --completitud`, `comandos/conciliacion.py`,
`comandos/cobertura.py` y `comandos/retrasos.py`. Aplicar migraciones
congela sus checksums, comentarios incluidos, para siempre; ese gesto se
reserva al propietario, no a quien sólo quiere buscar un nombre.

Uso: `python -m boe_agent.comandos.buscar <texto>`; las palabras se unen
con espacios, así que las comillas son opcionales.

Invariantes:
- La primera línea es siempre el resumen
  `"<texto>": N entidades · N convocantes · N órganos · N convocatorias · N adjudicatarios`,
  con la cuenta VERDADERA de cada corpus; debajo, como mucho
  `MAXIMO_FILAS` filas por corpus, y un corpus sin filas sale como su
  cabecera con `(ninguna)`.
- Lo que casa lo deciden las cinco funciones `buscar_*` (cuatro de `0018`,
  una de `0024`) y su normalizador; aquí no se normaliza, no se ordena y no
  se filtra nada.
- Ningún porcentaje: se cuentan filas y no se divide nada.
- Sale con 0, **salvo sin texto que buscar o con el esquema a medias (sale
  con 2)**, nombrando lo que falta: una tabla o una de las funciones.

Spec: `docs/superpowers/specs/2026-09-23-unidad-p3-busqueda-design.md` §2.4;
P3b: `docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md` §2.2.
"""

import sys

from boe_agent.db.conexion import conectar
from boe_agent.db.lectura import exigir_funciones, leer_varias
from boe_agent.db.migraciones import EsquemaIncompleto

#: Las tablas que leen las cinco funciones -- el grano es la tabla, por el
#: mismo motivo que `comandos/cobertura.py` da. `contrato` la lee
#: `buscar_adjudicatarios` (`0024`).
TABLAS_EXIGIDAS = (
    "entidad",
    "entidad_nombre",
    "convocante",
    "convocante_grafia",
    "organo",
    "organo_grafia",
    "concesion",
    "contrato",
)

#: Las funciones de `0018` y `0024`, en el orden del informe. `exigir_tablas`
#: sólo mira relaciones (`to_regclass`), y una base migrada hasta `0017`
#: tiene todas las tablas y ninguna función: sin esta comprobación el
#: primer `SELECT` fallaría con `UndefinedFunction` en vez de decir qué
#: falta.
FUNCIONES_EXIGIDAS = (
    "buscar_entidades(text)",
    "buscar_convocantes(text)",
    "buscar_organos(text)",
    "buscar_convocatorias(text)",
    "buscar_adjudicatarios(text)",
)

#: `(cabecera, consulta)` por corpus, en el orden del resumen.
CORPUS = (
    ("entidades", "SELECT * FROM buscar_entidades(%s)"),
    ("convocantes", "SELECT * FROM buscar_convocantes(%s)"),
    ("órganos", "SELECT * FROM buscar_organos(%s)"),
    ("convocatorias", "SELECT * FROM buscar_convocatorias(%s)"),
    ("adjudicatarios", "SELECT * FROM buscar_adjudicatarios(%s)"),
)

MAXIMO_FILAS = 20

USO = 'uso: python -m boe_agent.comandos.buscar <texto>   (p. ej. "cruz roja")'


def _fila_entidad(fila) -> str:
    clave, _nif, nombre_preferido, grafias, veces = fila
    return f"  {clave}  {nombre_preferido}  ({grafias}/{veces})"


def _fila_convocante(fila) -> str:
    id_, nivel1, nivel2, nivel3, grafias = fila
    niveles = " / ".join("-" if n is None else n for n in (nivel1, nivel2, nivel3))
    return f"  {id_}  {niveles}  ({grafias})"


def _fila_organo(fila) -> str:
    nif_organo, grafias = fila
    return f"  {nif_organo}  ({grafias})"


def _fila_convocatoria(fila) -> str:
    id_convocatoria, convocatoria, concesiones = fila
    return f"  {id_convocatoria}  {convocatoria}  ({concesiones})"


def _fila_adjudicatario(fila) -> str:
    """Un NIF completo, como una entidad: clave, nombre y
    `(grafías/adjudicaciones)`. Una fila sin NIF completo es un contrato:
    sin clave (`—`), su NIF tal y como se publicó si lo hay, su anuncio y
    por qué no tiene ficha."""
    clave, nif, nombre, grafias, adjudicaciones, con_ficha, documento_id, lote = fila
    if con_ficha:
        return f"  {clave}  {nombre}  ({grafias}/{adjudicaciones})"
    anuncio = documento_id if lote is None else f"{documento_id} lote {lote}"
    if nif is None:
        return f"  —  {nombre}  {anuncio}  sin ficha: sin NIF"
    return f"  —  {nombre}  {nif}  {anuncio}  sin ficha: NIF enmascarado"


FORMATO = {
    "entidades": _fila_entidad,
    "convocantes": _fila_convocante,
    "órganos": _fila_organo,
    "convocatorias": _fila_convocatoria,
    "adjudicatarios": _fila_adjudicatario,
}


def leer_busqueda(conn, texto: str) -> dict[str, list[tuple]]:
    """Comprueba las tablas y las funciones de `0018` y `0024` y lee los
    cinco corpus para `texto`, en el orden de `CORPUS`, en UNA transacción
    `REPEATABLE READ, READ ONLY` (`leer_varias`, RV-7): una proyección que
    confirme entre dos corpus ya no puede partir el resultado, la regla de
    la ficha y las métricas (pendientes D5). Lanza `EsquemaIncompleto` (sin
    envolverla) si falta algo. No cierra `conn`; la transacción se deshace
    (la de `exigir_funciones` también, así que `leer_varias` encuentra la
    conexión sin transacción abierta)."""
    exigir_funciones(conn, tablas=TABLAS_EXIGIDAS, firmas=list(FUNCIONES_EXIGIDAS))
    return leer_varias(
        conn,
        tablas=TABLAS_EXIGIDAS,
        consultas={corpus: (consulta, (texto,)) for corpus, consulta in CORPUS},
    )


def lineas_busqueda(texto: str, resultados: dict[str, list[tuple]]) -> list[str]:
    """La línea de resumen y, por corpus, su cabecera y como mucho
    `MAXIMO_FILAS` filas. Pura: no toca la base y no sale a la red.

    Por qué: el resumen lleva la cuenta entera aunque las filas se corten,
    para que veinte filas impresas no se lean como veinte coincidencias."""
    cuentas = " · ".join(f"{len(resultados[c])} {c}" for c, _ in CORPUS)
    salida = [f'"{texto}": {cuentas}']
    for corpus, _consulta in CORPUS:
        filas = resultados[corpus]
        if not filas:
            salida.append(f"{corpus}: (ninguna)")
            continue
        salida.append(f"{corpus}:")
        salida.extend(FORMATO[corpus](fila) for fila in filas[:MAXIMO_FILAS])
    return salida


def _informar(texto: str, resultados: dict[str, list[tuple]]) -> None:
    """Imprime `lineas_busqueda(texto, resultados)`. No toca la base."""
    for linea in lineas_busqueda(texto, resultados):
        print(linea)


def _main() -> None:
    """Busca el texto de `sys.argv[1:]` (unido con espacios) en la base
    configurada en `BOE_AGENT_DSN` e imprime el informe. Sin texto, dice el
    uso por stderr y sale con 2 sin conectar. **No aplica ninguna migración
    y no escribe nada**: las tablas las comprueba `db.lectura.leer_varias` y
    las funciones de `0018` y `0024` `db.lectura.exigir_funciones` (una
    consulta a `to_regprocedure`, la misma que usan `ficha` y `metricas`);
    si falta algo lo nombra y sale con 2. Cierra siempre la conexión. No
    sale a la red.

    Transacción: la de `leer_busqueda` (una instantánea para los cinco
    corpus, RV-7), deshecha al salir -- este comando no confirma nada porque
    no cambia nada.

    Por qué: se cuenta en Python sobre la lectura entera, y no con un
    `count(*)` aparte por corpus, porque cada función ya devuelve una fila
    por coincidencia agrupada (entidad, convocante, órgano, convocatoria
    distinta), y ese conjunto lo acota el índice GIN que la sirve: una
    quinta consulta por corpus repetiría la misma búsqueda por el índice y
    la misma agregación para devolver un solo número, el doble de trabajo
    en la base para ahorrar unas filas cortas por la red."""
    texto = " ".join(sys.argv[1:])
    if not texto.strip():
        print(USO, file=sys.stderr)
        raise SystemExit(2)

    conn = conectar()
    try:
        resultados = leer_busqueda(conn, texto)
    except EsquemaIncompleto as exc:
        print(f"no se puede buscar: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    _informar(texto, resultados)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("buscar", _main)
