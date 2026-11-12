"""Ejecutor de migraciones: aplica los .sql de un directorio no aplicados aún.

Ver docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md, que fija el
orden en que se construye el esquema, y
docs/superpowers/specs/storage/01-model.md.
"""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

import psycopg

from boe_agent.dominio.errores import ErrorIngesta

#: El directorio `migraciones/`, calculado una sola vez y en un solo sitio:
#: antes se recomponía en `taxonomias.py` y en dos ficheros de test, tres
#: definiciones de la misma ruta libres de divergir.
#:
#: `db/migraciones.py` -> db -> boe_agent -> src -> raíz, así que depende del
#: layout del repositorio y no existiría con el paquete instalado. No rompe a
#: `aplicar`, que recibe el directorio como argumento justo para no depender de
#: esta constante; sólo dejaría de servir como valor por defecto.
DIRECTORIO_POR_DEFECTO = Path(__file__).resolve().parents[3] / "migraciones"


class MigracionAlterada(ErrorIngesta):
    """Una migración ya aplicada no coincide con su fichero, o el fichero falta."""


class EsquemaIncompleto(ErrorIngesta):
    """Falta en la base alguna tabla que quien pregunta necesita LEER.

    Es la contrapartida de `aplicar` para los caminos de sólo lectura: en
    vez de fabricar lo que falta, se dice qué falta y quien pregunta se
    para. Ver `exigir_tablas`."""


class EstadoDelEsquema(NamedTuple):
    """Lo que separa una base de un directorio de migraciones, en tres tuplas
    de versiones (el nombre del fichero sin `.sql`) en orden.

    - `pendientes`: ficheros sin fila en `migracion`. `aplicar` los aplicaría.
    - `sobrantes`: filas sin fichero. La base va por delante del código, o
      alguien borró un fichero.
    - `alteradas`: filas cuyo fichero ha cambiado desde que se aplicó.

    Las tres vacías quieren decir que el esquema es el que el código espera."""

    pendientes: tuple[str, ...]
    sobrantes: tuple[str, ...]
    alteradas: tuple[str, ...]


#: De qué migración sale cada relación que un camino de lectura exige y que
#: una base por lo demás al día puede no tener todavía, para que
#: `exigir_tablas` la nombre con ella, como `lectura.MIGRACION_DE_FUNCION`
#: con las funciones (`0029`). Hoy las tres de A5 (`0035`): `metricas` y
#: `/metricas` las exigen, y 5433 no las tiene hasta que el dueño aplique
#: `0035` (O-7); "aplica las migraciones" a secas no diría cuál falta. Hasta
#: A5 estaba aquí `v_periodo` (`0033`), que `metricas` exigía con un periodo;
#: desde que exige las de `0035`, que la leen, ya no la pide aparte. Y la de
#: A6 (`0038`): `retrasos` y `/retrasos` la exigen, y 5433 no la tiene hasta
#: que el dueño aplique `0038` (O-8). Y las de A2b+A3b (`0039`): `metricas`,
#: `ficha` y sus páginas las exigen, y 5433 no las tiene hasta que el dueño
#: aplique `0039` (O-9).
MIGRACION_DE_RELACION = {
    "v_metrica_concentracion_organo_top3": "0035",
    "v_metrica_dependencia_adjudicatario": "0035",
    "v_metrica_pares_organo_adjudicatario": "0035",
    "v_retraso_convocante": "0038",
    "v_cpv_anuncio": "0039",
    "v_adjudicacion_pyme": "0039",
    "v_cobertura_paginas": "0039",
    "v_metrica_cpv": "0039",
    "v_metrica_pyme": "0039",
}


def _nombrar(tabla: str) -> str:
    """`tabla`, o `tabla (migración NNNN)` si `MIGRACION_DE_RELACION` la tiene."""
    migracion = MIGRACION_DE_RELACION.get(tabla)
    return tabla if migracion is None else f"{tabla} (migración {migracion})"


def exigir_tablas(conn: psycopg.Connection, tablas: Sequence[str]) -> None:
    """Comprueba que `tablas` existen. **No las crea, ni las repara, ni
    escribe nada.** Lanza `EsquemaIncompleto` si falta alguna.

    `to_regclass` devuelve NULL en vez de lanzar cuando el nombre no existe,
    así que preguntar por una tabla ausente es un dato, no un error de SQL.
    Transacción: del llamante.

    Por qué: un modo de sólo lectura que encuentra la base a medias sólo
    tiene dos salidas honestas -- contestar sobre lo que hay, o decir qué
    falta y parar -- nunca fabricar el esquema para poder contestar. Se
    comprueban todas las tablas que el camino PUEDE necesitar, no sólo las
    que usa con la base actual: una rama sin población las pasaría sin
    existir. El grano es la tabla, no la columna: un esquema a medio migrar
    falla más tarde en el `SELECT` con `UndefinedColumn`.
    """
    if not tablas:
        raise ValueError(
            "exigir_tablas necesita al menos una tabla: una lista vacía "
            "diría que no falta nada sin haber mirado nada"
        )
    pedidas = list(tablas)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT t FROM unnest(%s::text[]) AS t WHERE to_regclass(t) IS NULL",
            (pedidas,),
        )
        faltan = [fila[0] for fila in cur.fetchall()]

    if faltan:
        raise EsquemaIncompleto(
            f"falta(n) en la base la(s) tabla(s) {', '.join(_nombrar(t) for t in sorted(faltan))} "
            f"de la(s) {len(pedidas)} que hacen falta para contestar. "
            f"Esto es una consulta de sólo lectura y no las crea: aplica "
            f"las migraciones con un comando que escriba, y vuelve a "
            f"preguntar"
        )


def _checksum(fichero: Path) -> str:
    return hashlib.sha256(fichero.read_bytes()).hexdigest()


def _tabla_migracion_existe(conn: psycopg.Connection) -> bool:
    fila = conn.execute("SELECT to_regclass('migracion') IS NOT NULL").fetchone()
    assert fila is not None  # un SELECT sin FROM devuelve siempre una fila
    (existe,) = fila
    return existe


def _aplicadas(conn: psycopg.Connection) -> dict[str, str]:
    """version -> checksum de lo ya aplicado, según la tabla migracion.

    0001_migracion.sql es la migración que crea esa misma tabla, así que en
    una base virgen la tabla no existe todavía: no hay nada aplicado.
    """
    if not _tabla_migracion_existe(conn):
        return {}
    cur = conn.execute("SELECT version, checksum FROM migracion")
    return dict(cur.fetchall())


def _ficheros(directorio: Path | str) -> dict[str, Path]:
    """versión -> fichero de `directorio`, en orden de nombre de fichero.
    Lanza `FileNotFoundError` si el directorio no existe."""
    directorio = Path(directorio)
    if not directorio.is_dir():
        raise FileNotFoundError(f"no existe el directorio de migraciones: {directorio}")
    ficheros = sorted(directorio.glob("*.sql"), key=lambda fichero: fichero.name)
    return {fichero.stem: fichero for fichero in ficheros}


def estado(conn: psycopg.Connection, directorio: Path | str) -> EstadoDelEsquema:
    """Compara `directorio` con la tabla `migracion` de `conn` y devuelve lo
    que los separa (ver `EstadoDelEsquema`). **No aplica nada ni escribe
    nada.** Lanza `FileNotFoundError` si el directorio no existe.

    Transacción: si la conexión estaba ociosa, deshace la lectura que abre y
    la deja ociosa; si el llamante ya tenía una transacción abierta, no la
    toca.

    Por qué existe: hasta T1b sólo `aplicar` sabía si el esquema coincidía con
    el código, y lo sabía aplicando. Quien corre sin nadie mirando necesita
    preguntarlo sin cambiar la base (diseño T1 §2.7). La comparación vive
    aquí una sola vez, y `aplicar` la usa."""
    ficheros = _ficheros(directorio)
    ociosa = conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    try:
        aplicadas = _aplicadas(conn)
    finally:
        # Sin esto la lectura deja la conexión idle-in-transaction, fijando
        # xmin y frenando el vacuum.
        if ociosa:
            conn.rollback()
    pendientes = tuple(version for version in ficheros if version not in aplicadas)
    sobrantes = tuple(sorted(version for version in aplicadas if version not in ficheros))
    alteradas = tuple(
        version
        for version, fichero in ficheros.items()
        if version in aplicadas and _checksum(fichero) != aplicadas[version]
    )
    return EstadoDelEsquema(pendientes, sobrantes, alteradas)


def aplicar(conn: psycopg.Connection, directorio: Path | str) -> list[str]:
    """Aplica las migraciones de `directorio` no aplicadas aún en `conn`.

    Devuelve las versiones aplicadas por esta llamada, en el orden en que se
    aplicaron (lista vacía si no había nada nuevo).

    Precondición: `conn.autocommit` debe ser False. La garantía de todo-o-
    nada de cada migración depende de que su DDL y su fila en `migracion`
    compartan una transacción que `aplicar` confirma o deshace explícitamente;
    en autocommit cada `execute` se confirma por su cuenta y esa garantía
    desaparece sin avisar.

    Compara con `estado` antes de aplicar nada. Si no hay nada pendiente deja
    la transacción como la encontró (`estado` sólo deshace la lectura que abrió
    en una conexión ociosa). Si lo hay, confirma cada fichero pendiente, y con
    él lo que el llamante tuviera abierto.
    """
    if conn.autocommit:
        raise ValueError(
            "aplicar necesita una conexión con autocommit=False: "
            "el todo-o-nada de cada migración depende de controlar la "
            "transacción explícitamente"
        )
    directorio = Path(directorio)
    esquema = estado(conn, directorio)

    # Antes de aplicar nada, lo ya aplicado debe seguir coincidiendo con su
    # fichero: desaparecido o editado es corrupción, y se aborta sin tocar la
    # base. `estado` ya dejó la conexión como estaba.
    if esquema.sobrantes:
        raise MigracionAlterada(
            f"la migración {esquema.sobrantes[0]} está aplicada pero su fichero ha desaparecido"
        )
    if esquema.alteradas:
        raise MigracionAlterada(
            f"la migración {esquema.alteradas[0]} ya se aplicó y su fichero ha cambiado desde entonces"
        )

    aplicadas_ahora = []
    for version in esquema.pendientes:
        fichero = directorio / f"{version}.sql"
        checksum = _checksum(fichero)
        # El DDL de la migración y su fila en `migracion` viven en la misma
        # transacción: o se confirman juntos, o un rollback deshace ambos.
        try:
            with conn.cursor() as cur:
                cur.execute(fichero.read_text(encoding="utf-8"))
                cur.execute(
                    "INSERT INTO migracion (version, checksum) VALUES (%s, %s)",
                    (version, checksum),
                )
        except Exception:
            conn.rollback()
            raise
        conn.commit()
        aplicadas_ahora.append(version)
    return aplicadas_ahora
