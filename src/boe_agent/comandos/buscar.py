"""Punto de entrada de sólo lectura que busca un texto en los cuatro corpus de P3.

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
  `"<texto>": N entidades · N convocantes · N órganos · N convocatorias`,
  con la cuenta VERDADERA de cada corpus; debajo, como mucho
  `MAXIMO_FILAS` filas por corpus, y un corpus sin filas sale como su
  cabecera con `(ninguna)`.
- Lo que casa lo deciden las cuatro funciones `buscar_*` de `0018` y su
  normalizador; aquí no se normaliza, no se ordena y no se filtra nada.
- Ningún porcentaje: se cuentan filas y no se divide nada.
- Sale con 0, **salvo sin texto que buscar o con el esquema a medias (sale
  con 2)**, nombrando lo que falta: una tabla o una de las funciones.

Spec: `docs/superpowers/specs/2026-09-23-unidad-p3-busqueda-design.md` §2.4.
"""

import sys

from boe_agent.db.conexion import conectar
from boe_agent.db.lectura import leer
from boe_agent.db.migraciones import EsquemaIncompleto

#: Las tablas que leen las cuatro funciones -- el grano es la tabla, por el
#: mismo motivo que `comandos/cobertura.py` da. `contrato` no está: sólo lo
#: indexa `0018`, ninguna `buscar_*` lo lee.
TABLAS_EXIGIDAS = (
    "entidad",
    "entidad_nombre",
    "convocante",
    "convocante_grafia",
    "organo",
    "organo_grafia",
    "concesion",
)

#: Las funciones de `0018`, en el orden del informe. `exigir_tablas` sólo
#: mira relaciones (`to_regclass`), y una base migrada hasta `0017` tiene
#: todas las tablas y ninguna función: sin esta comprobación el primer
#: `SELECT` fallaría con `UndefinedFunction` en vez de decir qué falta.
FUNCIONES_EXIGIDAS = (
    "buscar_entidades(text)",
    "buscar_convocantes(text)",
    "buscar_organos(text)",
    "buscar_convocatorias(text)",
)

CONSULTA_FUNCIONES_AUSENTES = (
    "SELECT f FROM unnest(%s::text[]) WITH ORDINALITY AS u(f, orden)"
    " WHERE to_regprocedure(f) IS NULL ORDER BY orden"
)

#: `(cabecera, consulta)` por corpus, en el orden del resumen.
CORPUS = (
    ("entidades", "SELECT * FROM buscar_entidades(%s)"),
    ("convocantes", "SELECT * FROM buscar_convocantes(%s)"),
    ("órganos", "SELECT * FROM buscar_organos(%s)"),
    ("convocatorias", "SELECT * FROM buscar_convocatorias(%s)"),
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


FORMATO = {
    "entidades": _fila_entidad,
    "convocantes": _fila_convocante,
    "órganos": _fila_organo,
    "convocatorias": _fila_convocatoria,
}


def _informar(texto: str, resultados: dict[str, list[tuple]]) -> None:
    """Imprime la línea de resumen y, por corpus, su cabecera y como mucho
    `MAXIMO_FILAS` filas. No devuelve nada, no toca la base y no sale a la
    red.

    Por qué: el resumen lleva la cuenta entera aunque las filas se corten,
    para que veinte filas impresas no se lean como veinte coincidencias."""
    cuentas = " · ".join(f"{len(resultados[c])} {c}" for c, _ in CORPUS)
    print(f'"{texto}": {cuentas}')
    for corpus, _consulta in CORPUS:
        filas = resultados[corpus]
        if not filas:
            print(f"{corpus}: (ninguna)")
            continue
        print(f"{corpus}:")
        for fila in filas[:MAXIMO_FILAS]:
            print(FORMATO[corpus](fila))


def _main() -> None:
    """Busca el texto de `sys.argv[1:]` (unido con espacios) en la base
    configurada en `BOE_AGENT_DSN` e imprime el informe. Sin texto, dice el
    uso por stderr y sale con 2 sin conectar. **No aplica ninguna migración
    y no escribe nada**: las tablas las comprueba `db.lectura.leer` y las
    funciones de `0018` una consulta a `to_regprocedure`; si falta algo lo
    nombra y sale con 2. Cierra siempre la conexión. No sale a la red.

    Transacción: la deshace `leer` con `rollback()` tras cada lectura --
    este comando no confirma nada porque no cambia nada.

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
        ausentes = leer(
            conn,
            tablas=TABLAS_EXIGIDAS,
            consulta=CONSULTA_FUNCIONES_AUSENTES,
            parametros=(list(FUNCIONES_EXIGIDAS),),
        )
        if ausentes:
            nombres = ", ".join(fila[0] for fila in ausentes)
            raise EsquemaIncompleto(
                f"faltan las funciones de búsqueda: {nombres} (migración 0018)"
            )
        resultados = {
            corpus: leer(conn, tablas=TABLAS_EXIGIDAS, consulta=consulta, parametros=(texto,))
            for corpus, consulta in CORPUS
        }
    except EsquemaIncompleto as exc:
        print(f"no se puede buscar: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    _informar(texto, resultados)


if __name__ == "__main__":
    _main()
