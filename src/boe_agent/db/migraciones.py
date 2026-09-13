"""Ejecutor de migraciones: aplica los .sql de un directorio no aplicados aún.

Ver docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md, que fija el
orden en que se construye el esquema, y
docs/superpowers/specs/storage/01-model.md.
"""

import hashlib
from collections.abc import Sequence
from pathlib import Path

import psycopg

from boe_agent.errores import ErrorIngesta

#: El directorio `migraciones/` de este repositorio, calculado una sola vez
#: y en un solo sitio: antes se recomponía por separado en taxonomias.py y
#: en dos ficheros de test, tres definiciones de la misma ruta que podían
#: divergir sin que nada lo notase.
#:
#: src/boe_agent/db/migraciones.py -> db -> boe_agent -> src -> raíz del repo.
#: Depende, pues, del layout del repositorio: si algún día el paquete se
#: instalara (site-packages), esta ruta no existiría. Eso no rompe a
#: `aplicar`, que recibe el directorio como argumento precisamente para no
#: depender de esta constante; solo dejaría de servir como valor por
#: defecto y habría que pasarle uno explícito.
DIRECTORIO_POR_DEFECTO = Path(__file__).resolve().parents[3] / "migraciones"


class MigracionAlterada(ErrorIngesta):
    """Una migración ya aplicada no coincide con su fichero, o el fichero falta."""


class EsquemaIncompleto(ErrorIngesta):
    """Falta en la base alguna tabla que quien pregunta necesita LEER.

    Es la contrapartida de `aplicar` para los caminos de sólo lectura: en
    vez de fabricar lo que falta, se dice qué falta y quien pregunta se
    para. Ver `exigir_tablas`."""


def exigir_tablas(conn: psycopg.Connection, tablas: Sequence[str]) -> None:
    """Comprueba que `tablas` existen. **No las crea, ni las repara, ni
    escribe nada.**

    Existe por el candidato #44 de este proyecto: `barrido._main` llamaba a
    `aplicar(conn, DIRECTORIO_POR_DEFECTO)` **antes** de mirar qué modo le
    habían pedido, así que el modo `--completitud` -- que se anuncia, con
    razón, como "contesta por el rango sin barrer nada y con cero
    peticiones a BDNS" -- aplicaba de camino todas las migraciones
    pendientes y congelaba sus checksums para siempre. Las dos seguridades
    anunciadas eran ciertas y tapaban la acción más irreversible del
    proyecto.

    Un modo de sólo lectura que se encuentra la base a medias tiene
    exactamente dos salidas honestas: contestar sobre lo que hay, o decir
    qué le falta y parar. Fabricar el esquema para poder contestar "no hay
    nada" es la tercera, y es la que convierte una pregunta en un cambio
    irreversible.

    **Se comprueban todas las tablas que el camino PUEDE necesitar, no las
    que necesita en el caso que se dé hoy.** Es la cara 4 del defecto de la
    casa -- una rama a la que no llega población lo pasa todo sin
    existir --: `completitud_del_rango` sólo le pregunta a L0 por los días
    que el libro da por traídos, así que sobre un libro vacío no toca
    `l0_paginas` ni una vez, y una comprobación que sólo mirase
    `conteos_dia` pasaría en verde sobre la base vacía para caerse con un
    `UndefinedTable` crudo el día que el libro tenga filas.

    **El grano es la tabla, y eso se dice en vez de insinuarse.** Un
    esquema a medio migrar -- la tabla puesta por `0004` pero sin la
    columna que le añade `0005` -- pasa esta comprobación y falla después,
    en el `SELECT`, con un `UndefinedColumn`. No es un agujero en la
    propiedad que esta función defiende: un `SELECT` que falla no escribe
    nada, y el modo sigue siendo de sólo lectura. Es un mensaje peor, y
    consta aquí en vez de quedar como una promesa de más alcance del que
    tiene.

    `to_regclass` devuelve NULL en vez de lanzar cuando el nombre no
    existe, que es justo lo que hace falta aquí: preguntar por una tabla
    ausente no puede ser un error de SQL, tiene que ser un dato.

    **La transacción es del llamante** (restricción 9): esta función lee y
    no cierra nada, igual que `l0.cobertura`.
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
            f"falta(n) en la base la(s) tabla(s) {', '.join(sorted(faltan))} "
            f"de la(s) {len(pedidas)} que hacen falta para contestar. "
            f"Esto es una consulta de sólo lectura y no las crea: aplica "
            f"las migraciones con un comando que escriba, y vuelve a "
            f"preguntar"
        )


def _checksum(fichero: Path) -> str:
    return hashlib.sha256(fichero.read_bytes()).hexdigest()


def _tabla_migracion_existe(conn: psycopg.Connection) -> bool:
    (existe,) = conn.execute("SELECT to_regclass('migracion') IS NOT NULL").fetchone()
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


def aplicar(conn: psycopg.Connection, directorio: Path | str) -> list[str]:
    """Aplica las migraciones de `directorio` no aplicadas aún en `conn`.

    Devuelve las versiones aplicadas por esta llamada, en el orden en que se
    aplicaron (lista vacía si no había nada nuevo).

    Precondición: `conn.autocommit` debe ser False. La garantía de todo-o-
    nada de cada migración depende de que su DDL y su fila en `migracion`
    compartan una transacción que `aplicar` confirma o deshace explícitamente;
    en autocommit cada `execute` se confirma por su cuenta y esa garantía
    desaparece sin avisar.
    """
    if conn.autocommit:
        raise ValueError(
            "aplicar necesita una conexión con autocommit=False: "
            "el todo-o-nada de cada migración depende de controlar la "
            "transacción explícitamente"
        )
    directorio = Path(directorio)
    if not directorio.is_dir():
        raise FileNotFoundError(f"no existe el directorio de migraciones: {directorio}")
    ficheros = sorted(directorio.glob("*.sql"), key=lambda fichero: fichero.name)
    ficheros_por_version = {fichero.stem: fichero for fichero in ficheros}

    aplicadas = _aplicadas(conn)

    # Antes de aplicar nada, lo ya aplicado debe seguir coincidiendo con el
    # fichero en disco. Un fichero editado tras aplicarse, o desaparecido, es
    # una corrupción: se aborta sin tocar la base de datos. _aplicadas() ya
    # dejó una transacción de solo lectura abierta (autocommit=False abre una
    # implícita en el primer SELECT); si se lanza desde aquí sin rollback, la
    # conexión queda idle-in-transaction en vez de limpia, igual que el bucle
    # de aplicación de abajo necesita su propio rollback ante un fallo.
    try:
        for version, checksum_guardado in aplicadas.items():
            fichero = ficheros_por_version.get(version)
            if fichero is None:
                raise MigracionAlterada(
                    f"la migración {version} está aplicada pero su fichero ha desaparecido"
                )
            if _checksum(fichero) != checksum_guardado:
                raise MigracionAlterada(
                    f"la migración {version} ya se aplicó y su fichero ha cambiado desde entonces"
                )
    except Exception:
        # No solo MigracionAlterada: cualquier fallo aquí dentro (p. ej. un
        # PermissionError de _checksum() leyendo un fichero) deja la misma
        # transacción de solo lectura a medias si no se deshace.
        conn.rollback()
        raise

    aplicadas_ahora = []
    for fichero in ficheros:
        version = fichero.stem
        if version in aplicadas:
            continue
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

    # La transacción de solo lectura que abrió _aplicadas() sigue viva si el
    # bucle de arriba no llegó a confirmar nada -- y ese es justamente el
    # camino normal en producción: en toda re-ejecución no hay nada
    # pendiente. Sin este rollback, cualquier llamador que no cierre la
    # conexión acto seguido (a diferencia de _main) la deja
    # idle-in-transaction indefinidamente, fijando xmin y bloqueando el
    # vacuum. Es inofensivo cuando sí hubo commits: allí no hay nada abierto
    # que deshacer.
    conn.rollback()
    return aplicadas_ahora
