"""Volcar una base con `pg_dump`, comprobar el volcado leyéndolo entero y rotar las copias;
restaurar un volcado al lado de la base servida, compararlo con su origen y cambiar de base.

Diseño `2026-11-12-unidad-t2-tuberia-mac-design.md` §2.5, §1.4, §1.5 y §11 punto 31. Los dos programas
son los de la versión 16 y corren como procesos hijos.

La clave nunca llega a una línea de órdenes, donde la vería `ps`: la conexión viaja en
`PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD` y `PGDATABASE` del entorno del hijo. Ese entorno
es el del proceso con esas cinco variables cambiadas (`entorno`), así que el hijo hereda
también el resto, `BOE_AGENT_DSN` y `BOE_TUBERIA_DSN_COPIA` incluidos.

`pg_dump` escribe en su salida y Python guarda el fichero mientras calcula su suma;
`pg_restore` lee el fichero por su entrada. Va por tuberías y no por rutas porque las
pruebas corren los programas dentro de un contenedor (`Herramientas.prefijo`) sin sistema
de ficheros compartido con él.

Un volcado se escribe en `<destino>.parcial`, se lee entero con `pg_restore -f /dev/null`
y sólo entonces ocupa su nombre con un `os.replace`: un fichero con el nombre final
siempre pasó la lectura. Se lee entero y no con `pg_restore --list` porque la lista sólo
lee el índice y deja pasar un volcado cortado (diseño §1.4).

La copia de la demo se rehace al lado: `restaurar_al_lado` deja el volcado en
`<base>_nueva`, `comprobar_copia` la compara con su origen y `cambiar` la pone en el
lugar de `<base>` con dos renombres bajo el cerrojo de corrida. `<base>` sigue sirviendo
mientras tanto. Un cambio que falla se deshace en el acto, y uno que se mató a medias lo
deshace `reparar`, que corre antes de cada restauración: en cualquier caso `<base>` vuelve
a contestar con las filas que debe, y `<base>_vieja` sólo se borra cuando `<base>`
contesta.

Cada orden que no necesita otra base corre desde la base `postgres` del servidor, en una
conexión en autocommit. `CREATE DATABASE` y `DROP DATABASE` no corren dentro de una
transacción; los `ALTER DATABASE` de este módulo sí podrían (sólo `SET TABLESPACE` no), y
van en autocommit por compartir la conexión.

No importa nada de `comandos/`.
"""

import contextlib
import hashlib
import os
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, LiteralString

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from boe_agent.db import cerrojo, migraciones
from boe_agent.db.conexion import conectar

#: Las copias que escribe la corrida: `boe-5433-AAAAMMDDTHHMMSSZ.dump`.
#: La forma y no `boe-5433-*.dump` porque `rotar` sólo borra copias con el nombre
#: que esta corrida escribe, y una con nombre a mano (`boe-5433-antes-de-x.dump`) no lo tiene.
PATRON_DE_COPIA = "boe-5433-????????T??????Z.dump"

#: El nombre de la base que sirve la copia local de la demo (5434), la que usan por
#: omisión las funciones de este módulo.
#: Las pruebas pasan otro, único en el clúster compartido.
BASE_SERVIDA = "boe"

#: El sufijo del fichero a medio escribir.
SUFIJO_PARCIAL = ".parcial"

_TROZO = 1 << 20

#: Lo que se deja correr a cada `pg_dump` y a cada `pg_restore`, en segundos: media hora.
#: El respaldo de 5433 más lento medido tardó 88,7 s y la publicación entera más lenta
#: 279,2 s (`PROGRESS.md` §101): 1.800 s son unas veinte veces lo primero y seis lo segundo
#: (diseño §13.1). Hay plazo porque una herramienta colgada deja la corrida sin fila
#: hasta que el envoltorio la para.
PLAZO_DE_UNA_HERRAMIENTA = 1800

#: Qué variable del entorno del hijo lleva cada parte del DSN.
_VARIABLES = {
    "host": "PGHOST",
    "port": "PGPORT",
    "user": "PGUSER",
    "password": "PGPASSWORD",
    "dbname": "PGDATABASE",
}


def _tal_cual(dsn: str) -> str:
    return dsn


@dataclass(frozen=True)
class Herramientas:
    """Cómo se llega a `pg_dump` y a `pg_restore`: una costura para las pruebas.

    `prefijo` va delante de cada orden (vacío en la imagen; `docker exec -i ...` en las
    pruebas) y `traducir_dsn` lleva el DSN del código al que ven las herramientas (el
    mismo en la imagen; el del propio contenedor en las pruebas). `plazo` son los
    segundos que corre cada herramienta antes de que se la mate."""

    prefijo: tuple[str, ...] = ()
    traducir_dsn: Callable[[str], str] = field(default=_tal_cual)
    plazo: float = PLAZO_DE_UNA_HERRAMIENTA


#: Las herramientas de la imagen: se corren tal cual, con el DSN que se recibe.
EN_LA_IMAGEN = Herramientas()


@dataclass(frozen=True)
class Volcado:
    """Un volcado ya comprobado: dónde está, cuántos octetos tiene y su suma SHA-256."""

    ruta: Path
    octetos: int
    sha256: str


class VolcadoIlegible(Exception):
    """Un volcado que la lectura entera rechaza, o una herramienta que falló, no llegó a correr o
    pasó su plazo.

    El mensaje nombra el programa y su código de salida, y a lo sumo la última línea de
    su salida de error si en ella no están ni el DSN ni la clave. Si el programa no llegó
    a correr (falta la herramienta, o no se pudo abrir el volcado), nombra el programa y
    la clase y el `errno` del error, sin el camino. Si pasó `Herramientas.plazo` y se lo
    mató, nombra el programa y el plazo, y nada más.

    El mensaje es para quien lee a mano un traceback, y nunca debe llegar a un evento, a
    una fila, a la salida estándar ni a `aviso.txt`: la última línea de la salida de error
    de `pg_restore -d` puede citar una fila. La corrida guarda sólo la clase."""


class CopiaDistinta(Exception):
    """La copia restaurada no es la de su origen: nombra la primera cuenta o la parte del
    esquema que difiere, con las dos cifras o las versiones, nunca el valor de una fila."""


def entorno(dsn: str, herramientas: Herramientas = EN_LA_IMAGEN) -> dict[str, str]:
    """El entorno de un hijo: el del proceso con las cinco variables `PG*` de `dsn` traducido.

    Quita las que `dsn` no trae: una `PGPASSWORD` heredada no debe llegar a un servidor
    al que no se le dio."""
    partes = conninfo_to_dict(herramientas.traducir_dsn(dsn))
    hijo = dict(os.environ)
    for clave, variable in _VARIABLES.items():
        if clave in partes:
            hijo[variable] = str(partes[clave])
        else:
            hijo.pop(variable, None)
    return hijo


def _secretos(dsn: str) -> tuple[str, ...]:
    """Lo que no puede salir en un mensaje: el DSN y la clave que lleva."""
    clave = conninfo_to_dict(dsn).get("password")
    return (dsn, str(clave)) if clave else (dsn,)


def _fallo(programa: str, codigo: int, error: IO[bytes], secretos: Sequence[str]) -> VolcadoIlegible:
    """El `VolcadoIlegible` de un `programa` que salió con `codigo`; `error` es su salida de error.

    Añade la última línea de esa salida sólo si en ella no está ninguno de los `secretos`.
    Esa línea puede citar datos de una fila, así que el mensaje no sale de un traceback
    (véase `VolcadoIlegible`)."""
    error.seek(0)
    mensaje = f"{programa} terminó con el código {codigo}"
    lineas = error.read().decode(errors="replace").strip().splitlines()
    if lineas:
        ultima = lineas[-1].strip()
        if not any(secreto in ultima for secreto in secretos):
            mensaje += f": {ultima}"
    return VolcadoIlegible(mensaje)


def _sin_arrancar(programa: str, fallo: OSError) -> VolcadoIlegible:
    """El `VolcadoIlegible` de un `programa` que no llegó a correr por `fallo`.

    Sin el texto del error: el de un `OSError` lleva el camino del fichero."""
    return VolcadoIlegible(
        f"{programa} no llegó a correr: {type(fallo).__name__}, errno {fallo.errno}"
    )


def volcar(
    dsn: str,
    destino: Path,
    *,
    excluir: Sequence[str] = (),
    sin_privilegios: bool = False,
    herramientas: Herramientas = EN_LA_IMAGEN,
) -> Volcado:
    """Vuelca la base de `dsn` con `pg_dump -Fc` en `destino`, ya leída entera.

    Escribe en `<destino>.parcial` mientras calcula la suma, lo comprueba con
    `comprobar` y lo renombra sobre `destino`. `excluir` son tablas que quedan fuera
    (`--exclude-table`) y `sin_privilegios` añade `--no-privileges`: un volcado con
    permisos no se restaura donde falta su rol (diseño §1.5). Un `.parcial` que dejó una
    corrida muerta se sobrescribe sólo si el destino repite el nombre (el
    `boe_demo.dump.nuevo.parcial` de la publicación); el de una copia de seguridad lleva
    el instante en su nombre y lo borra `borrar_parciales` antes de la copia siguiente.

    Cualquier fallo borra el `.parcial` y lanza `VolcadoIlegible`; el fichero que hubiera
    en `destino` queda como estaba."""
    parcial = destino.with_name(destino.name + SUFIJO_PARCIAL)
    orden = [*herramientas.prefijo, "pg_dump", "-Fc"]
    orden += [f"--exclude-table={tabla}" for tabla in excluir]
    if sin_privilegios:
        orden.append("--no-privileges")
    try:
        octetos, suma = _volcar_en(
            orden, entorno(dsn, herramientas), parcial, _secretos(dsn), herramientas.plazo
        )
        comprobar(parcial, herramientas=herramientas)
        os.replace(parcial, destino)
    except OSError as fallo:
        parcial.unlink(missing_ok=True)
        raise VolcadoIlegible(
            f"no se pudo escribir el volcado: {type(fallo).__name__}, errno {fallo.errno}"
        ) from None
    except BaseException:
        parcial.unlink(missing_ok=True)
        raise
    return Volcado(ruta=destino, octetos=octetos, sha256=suma)


def _volcar_en(
    orden: list[str],
    entorno_hijo: dict[str, str],
    parcial: Path,
    secretos: Sequence[str],
    plazo: float,
) -> tuple[int, str]:
    """Corre `orden` y guarda su salida en `parcial`; devuelve los octetos y la suma SHA-256.

    Si el programa sigue vivo pasados `plazo` segundos, un temporizador lo mata y se lanza
    `VolcadoIlegible` con el plazo. Aquí hay un temporizador y en `_pg_restore` un
    `subprocess.run(timeout=)`, porque la salida de `pg_dump` se lee como una corriente y
    esa lectura está bloqueada mientras el programa calla; matarlo cierra la tubería y la
    libera. La de `pg_restore` no se lee, y `run` ya lleva su plazo. Al salir no queda hilo
    vivo."""
    suma = hashlib.sha256()
    octetos = 0
    with tempfile.TemporaryFile() as error, parcial.open("wb") as fichero:
        try:
            hijo = subprocess.Popen(
                orden, env=entorno_hijo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=error
            )
        except OSError as fallo:
            raise _sin_arrancar("pg_dump", fallo) from None
        vencido = threading.Event()

        def pasar_el_plazo() -> None:
            # Se mira antes de avisar: un volcado que acaba justo ahora no pasó su plazo.
            if hijo.poll() is None:
                vencido.set()
                hijo.kill()

        temporizador = threading.Timer(plazo, pasar_el_plazo)
        temporizador.daemon = True
        try:
            # Dentro del `try`: si el hilo no arranca, el `finally` mata y recoge al hijo.
            temporizador.start()
            assert hijo.stdout is not None
            while trozo := hijo.stdout.read(_TROZO):
                fichero.write(trozo)
                suma.update(trozo)
                octetos += len(trozo)
            codigo = hijo.wait()
        finally:
            temporizador.cancel()
            # `cancel` sólo avisa: sin `join` el hilo sigue vivo un instante tras volver. Uno
            # cancelado despierta en el acto; uno que ya disparó sólo mata al hijo.
            if temporizador.is_alive():
                temporizador.join()
            if hijo.poll() is None:
                hijo.kill()
                hijo.wait()
            if hijo.stdout is not None:
                hijo.stdout.close()
        if codigo != 0:
            if vencido.is_set():
                raise VolcadoIlegible(f"pg_dump superó su plazo de {plazo:g} s")
            raise _fallo("pg_dump", codigo, error, secretos)
    return octetos, suma.hexdigest()


def comprobar(fichero: Path, *, herramientas: Herramientas = EN_LA_IMAGEN) -> None:
    """Lee `fichero` entero con `pg_restore -f /dev/null`; lanza `VolcadoIlegible` si falla.

    Entero porque la lista del índice deja pasar un volcado cortado, y `-f /dev/null`
    recorre cada bloque de datos (diseño §1.4)."""
    _pg_restore(["-f", os.devnull], fichero, dict(os.environ), (), herramientas)


def _pg_restore(
    argumentos: Sequence[str],
    fichero: Path,
    entorno_hijo: dict[str, str],
    secretos: Sequence[str],
    herramientas: Herramientas,
) -> None:
    """Corre `pg_restore` con `argumentos` y `fichero` por su entrada.

    Lanza `VolcadoIlegible` si sale con un código distinto de cero, y también si no llega
    a correr (falta la herramienta, o `fichero` no se puede abrir) o si pasa
    `herramientas.plazo`, en cuyo caso `subprocess.run` ya lo mató."""
    orden = [*herramientas.prefijo, "pg_restore", *argumentos]
    try:
        with tempfile.TemporaryFile() as error, fichero.open("rb") as entrada:
            hecho = subprocess.run(
                orden,
                stdin=entrada,
                stdout=subprocess.DEVNULL,
                stderr=error,
                env=entorno_hijo,
                timeout=herramientas.plazo,
            )
            if hecho.returncode != 0:
                raise _fallo("pg_restore", hecho.returncode, error, secretos)
    except subprocess.TimeoutExpired:
        # Sin el texto de la excepción: lleva la línea de órdenes entera.
        raise VolcadoIlegible(f"pg_restore superó su plazo de {herramientas.plazo:g} s") from None
    except OSError as fallo:
        raise _sin_arrancar("pg_restore", fallo) from None


def rotar(
    directorio: Path, *, conservar: int = 7, nueva: Path | None = None
) -> tuple[Path, ...]:
    """Borra las copias más viejas de `directorio` por encima de `conservar` y las devuelve.

    Sólo toca los nombres de `PATRON_DE_COPIA`, ordenados por nombre, que lleva el
    instante; un `.parcial` o un fichero con otro nombre ni cuenta ni se borra.

    `nueva` es la copia que esta corrida acaba de escribir: no se borra nunca y cuenta
    entre las `conservar`. Su nombre lleva el `now()` de 5433, el reloj de la máquina
    virtual de Docker, y si va atrasado respecto a los nombres de siete copias anteriores,
    la recién escrita y comprobada ordenaría la primera y se borraría."""
    if conservar < 1:
        raise ValueError(f"conservar debe ser al menos 1, no {conservar}")
    copias = sorted(ruta for ruta in directorio.glob(PATRON_DE_COPIA) if ruta.is_file())
    otras = [ruta for ruta in copias if nueva is None or ruta.name != nueva.name]
    hueco = conservar - (len(copias) - len(otras))
    sobran = otras[: max(len(otras) - hueco, 0)]
    for ruta in sobran:
        ruta.unlink()
    return tuple(sobran)


def borrar_parciales(directorio: Path) -> tuple[Path, ...]:
    """Borra de `directorio` los `.parcial` de las copias de seguridad y los devuelve.

    Sólo los nombres de `PATRON_DE_COPIA` más `SUFIJO_PARCIAL`, los que escribe la corrida:
    una copia a mano o un fichero ajeno se queda. Hace falta porque un `.parcial` lleva el
    instante de la corrida que lo escribió, así que la siguiente no lo sobrescribe, y una
    corrida muerta a medias dejaría su resto en el disco para siempre. Quien llama tiene el
    cerrojo de corrida: ninguna otra corrida está escribiendo una copia."""
    parciales = sorted(
        ruta for ruta in directorio.glob(PATRON_DE_COPIA + SUFIJO_PARCIAL) if ruta.is_file()
    )
    for ruta in parciales:
        ruta.unlink()
    return tuple(parciales)


# ---------------------------------------------------------------------------
# Restaurar al lado, comparar la copia y cambiar de base (diseño §2.5 y §11 punto 31).

#: Lo que la copia debe contar igual que su origen, en el orden del diseño §2.5. El
#: esquema lo mira antes `migraciones.estado`.
CUENTAS_DE_LA_COPIA: tuple[tuple[str, LiteralString], ...] = (
    ("concesiones vigentes", "SELECT count(*) FROM concesion WHERE valid_to IS NULL"),
    ("contratos vigentes", "SELECT count(*) FROM contrato WHERE valid_to IS NULL"),
    ("entidad", "SELECT count(*) FROM entidad"),
    ("organo", "SELECT count(*) FROM organo"),
    ("convocante", "SELECT count(*) FROM convocante"),
    ("cola_de_trabajo", "SELECT count(*) FROM cola_de_trabajo"),
    ("corrida", "SELECT count(*) FROM corrida"),
    ("migracion", "SELECT count(*) FROM migracion"),
)


#: El puerto de un DSN que no lo dice, el de libpq.
PUERTO_POR_DEFECTO = 5432


def direccion_tcp(dsn: str) -> tuple[str, int] | None:
    """El host y el puerto TCP de `dsn` (el puerto, 5432 si no lo dice), o `None` si no trae
    host o lo trae como la ruta de un socket. Lanza `psycopg.ProgrammingError` si `dsn` no
    se puede leer. No abre nada.

    Quien llama sondea esa dirección (`red.sonda.escucha`) para saber si el servidor está
    parado, porque psycopg da `OperationalError` sin SQLSTATE tanto a un servidor parado
    como a una clave equivocada o a una base que falta. Sin dirección TCP no hay sonda, y
    cualquier fallo al conectar es un fallo de verdad."""
    partes = conninfo_to_dict(dsn)
    host = partes.get("host")
    if not host or str(host).startswith("/"):
        return None
    return str(host), int(partes.get("port") or PUERTO_POR_DEFECTO)


def _nueva(base: str) -> str:
    return f"{base}_nueva"


def _vieja(base: str) -> str:
    return f"{base}_vieja"


def _en(dsn_admin: str, base: str) -> str:
    """`dsn_admin` apuntando a la base `base` del mismo servidor."""
    return make_conninfo(dsn_admin, dbname=base)


@contextlib.contextmanager
def _desde_postgres(dsn_admin: str) -> Iterator[psycopg.Connection]:
    """Una conexión en autocommit a la base `postgres` del servidor de `dsn_admin`."""
    admin = conectar(_en(dsn_admin, "postgres"))
    try:
        admin.autocommit = True
        yield admin
    finally:
        admin.close()


def _ejecutar(admin: psycopg.Connection, orden: sql.Composed) -> None:
    """Corre `orden` en `admin`. Es la costura por la que las pruebas hacen fallar un paso.

    En el servidor real un paso falla por algo que una prueba no provoca a voluntad, como
    una sesión de otro que sostiene la base mientras se renombra."""
    admin.execute(orden)


def _contestar(dsn: str) -> None:
    """Abre una conexión nueva a `dsn` y corre `SELECT 1`; lanza el error de psycopg si no contesta.

    Es la costura por la que las pruebas simulan una `<base>` nueva que rechaza las
    conexiones tras el cambio, que `cambiar` comprueba antes de darlo por bueno."""
    with conectar(dsn) as conn:
        conn.execute("SELECT 1")


def _permitir_conexiones(base: str, permitir: bool) -> sql.Composed:
    plantilla: LiteralString = (
        "ALTER DATABASE {} ALLOW_CONNECTIONS true"
        if permitir
        else "ALTER DATABASE {} ALLOW_CONNECTIONS false"
    )
    return sql.SQL(plantilla).format(sql.Identifier(base))


def _renombrar(de: str, a: str) -> sql.Composed:
    return sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(de), sql.Identifier(a))


def _borrar(base: str) -> sql.Composed:
    return sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(base))


def _terminar_sesiones(*bases: str) -> sql.Composed:
    """Termina cada sesión de `bases` salvo la propia (que está en `postgres`)."""
    return sql.SQL(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
        " WHERE datname IN ({}) AND pid <> pg_backend_pid()"
    ).format(sql.SQL(", ").join(sql.Literal(base) for base in bases))


def _bases(admin: psycopg.Connection, base: str) -> dict[str, bool]:
    """Cuáles de `<base>` y `<base>_vieja` existen, cada una con su `datallowconn`."""
    filas = admin.execute(
        "SELECT datname, datallowconn FROM pg_database WHERE datname IN (%s, %s)",
        (base, _vieja(base)),
    ).fetchall()
    return {nombre: acepta for nombre, acepta in filas}


def _volver_a_la_vieja(admin: psycopg.Connection, base: str) -> None:
    """Vuelve a servir `<base>_vieja` como `<base>`; la que servía queda como `<base>_nueva`.

    Cierra `<base>` a conexiones nuevas, termina las suyas, la renombra a `<base>_nueva`,
    renombra `<base>_vieja` a `<base>` y la abre. `<base>_nueva` queda para que la borre
    la próxima restauración."""
    _ejecutar(admin, _permitir_conexiones(base, False))
    _ejecutar(admin, _terminar_sesiones(base))
    _ejecutar(admin, _renombrar(base, _nueva(base)))
    _ejecutar(admin, _renombrar(_vieja(base), base))
    _ejecutar(admin, _permitir_conexiones(base, True))


def reparar(dsn_admin: str, *, base: str = BASE_SERVIDA) -> tuple[str, ...]:
    """Deshace lo que dejó un cambio parado a medias y devuelve una línea por cada cosa deshecha.

    Lee `pg_database` desde la base `postgres` y, en este orden:

    - `<base>` y `<base>_vieja` existen (se paró tras el segundo renombre): si `<base>`
      contesta, borra `<base>_vieja`; si no, vuelve a la vieja (`_volver_a_la_vieja`).
    - Sólo existe `<base>_vieja` (se paró entre los renombres): la renombra a `<base>`.
    - Al final, si `<base>` no acepta conexiones (se paró antes del primer renombre, o la
      dejó así una rama de arriba), la abre.

    Sin nada que deshacer devuelve `()`. Pregunta si `<base>` contesta antes de borrar
    `<base>_vieja` porque borrarla es irreversible, y si la nueva no sirve es la única
    copia que sirve."""
    vieja = _vieja(base)
    hecho: list[str] = []
    with _desde_postgres(dsn_admin) as admin:
        bases = _bases(admin, base)
        if base in bases and vieja in bases:
            try:
                _contestar(_en(dsn_admin, base))
            except psycopg.Error:
                _volver_a_la_vieja(admin, base)
                hecho.append(
                    f"{base} no contestaba: {vieja} vuelve a servirse como {base}"
                    f" y la otra queda como {_nueva(base)}"
                )
            else:
                _ejecutar(admin, _borrar(vieja))
                hecho.append(f"{base} contesta: {vieja} borrada")
        elif vieja in bases:
            _ejecutar(admin, _renombrar(vieja, base))
            hecho.append(f"{vieja} vuelve a llamarse {base}")
        if _bases(admin, base).get(base) is False:
            _ejecutar(admin, _permitir_conexiones(base, True))
            hecho.append(f"{base} vuelve a aceptar conexiones")
    return tuple(hecho)


def restaurar_al_lado(
    dsn_admin: str,
    volcado: Path,
    *,
    roles: Path,
    base: str = BASE_SERVIDA,
    herramientas: Herramientas = EN_LA_IMAGEN,
) -> None:
    """Restaura `volcado` en `<base>_nueva`, al lado de `<base>`, que sigue sirviendo.

    Primero `reparar`. Luego, desde `postgres`, borra una `<base>_nueva` que sobrara y la
    crea; `pg_restore --exit-on-error` con el volcado por la entrada; dentro de ella
    `VACUUM (ANALYZE)` (`_vaciar`), y el texto de `roles` (la copia de `roles_demo.sql` de
    la imagen), y confirma.
    Los roles van dentro porque su texto cambia la base en la que corre, y una base nueva
    no hereda nada de la anterior (diseño §1.8).

    Un fallo borra `<base>_nueva` si puede y se relanza; `<base>` no se toca. Una
    herramienta que falla lanza `VolcadoIlegible`."""
    nueva = _nueva(base)
    dsn_nueva = _en(dsn_admin, nueva)
    reparar(dsn_admin, base=base)
    with _desde_postgres(dsn_admin) as admin:
        _ejecutar(admin, _borrar(nueva))
        _ejecutar(admin, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nueva)))
        try:
            _pg_restore(
                ["--exit-on-error", "-d", nueva],
                volcado,
                entorno(dsn_nueva, herramientas),
                _secretos(dsn_nueva),
                herramientas,
            )
            _vaciar(dsn_nueva)
            with conectar(dsn_nueva) as conn:  # el `with` confirma al salir sin error
                conn.execute(roles.read_text(encoding="utf-8"))
        except BaseException:
            # Se calla un fallo al borrar: el que se relanza es el que importa, y una
            # `<base>_nueva` que quede la borra la próxima restauración.
            with contextlib.suppress(psycopg.Error):
                _ejecutar(admin, _borrar(nueva))
            raise


def _vaciar(dsn: str) -> None:
    """`VACUUM (ANALYZE)` en la base de `dsn`, en autocommit: no corre en una transacción.

    Deja también el mapa de visibilidad, que `ANALYZE` no deja (PROGRESS §127). Sin
    trabajadores paralelos, que no caben en los 64 MB de `/dev/shm` de un contenedor."""
    with contextlib.closing(conectar(dsn)) as conn:
        conn.autocommit = True
        conn.execute("SET max_parallel_maintenance_workers = 0")
        conn.execute("VACUUM (ANALYZE)")


def _leer(conn: psycopg.Connection, consulta: LiteralString) -> list[tuple[Any, ...]]:
    """Las filas de `consulta` en `conn`; si `conn` estaba ociosa, la deja ociosa."""
    ociosa = conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    try:
        return conn.execute(consulta).fetchall()
    finally:
        if ociosa:
            conn.rollback()


def _contar(conn: psycopg.Connection, consulta: LiteralString) -> int:
    """El `count(*)` de `consulta` en `conn`; si `conn` estaba ociosa, la deja ociosa."""
    ((cuenta,),) = _leer(conn, consulta)
    return int(cuenta)


def dsn_de_la_nueva(dsn_admin: str, *, base: str = BASE_SERVIDA) -> str:
    """`dsn_admin` apuntando a `<base>_nueva`, la copia que deja `restaurar_al_lado`. El
    nombre de la nueva es cosa de este módulo."""
    return _en(dsn_admin, _nueva(base))


def comprobar_copia(
    conn_origen: psycopg.Connection, conn_nueva: psycopg.Connection, directorio_migraciones: Path
) -> None:
    """Comprueba que la copia de `conn_nueva` es la de `conn_origen`; no escribe en ninguna.

    El esquema de la copia es el de `directorio_migraciones` (`migraciones.estado` da tres
    tuplas vacías), ninguna vista materializada de la copia está sin llenar y cada cuenta de
    `CUENTAS_DE_LA_COPIA` da lo mismo en las dos. Lanza `CopiaDistinta` con la primera
    diferencia."""
    estado = migraciones.estado(conn_nueva, directorio_migraciones)
    for parte, versiones in estado._asdict().items():
        if versiones:
            raise CopiaDistinta(f"la copia tiene migraciones {parte}: {', '.join(versiones)}")
    # Un volcado de vistas sin llenar se restaura sin error, y la web daría 503.
    sin_llenar = _leer(
        conn_nueva,
        "SELECT matviewname FROM pg_matviews WHERE schemaname = 'public' AND NOT ispopulated",
    )
    if sin_llenar:
        nombres = ", ".join(sorted(nombre for (nombre,) in sin_llenar))
        raise CopiaDistinta(f"vistas materializadas sin llenar en la copia: {nombres}")
    for nombre, consulta in CUENTAS_DE_LA_COPIA:
        en_el_origen = _contar(conn_origen, consulta)
        en_la_copia = _contar(conn_nueva, consulta)
        if en_el_origen != en_la_copia:
            raise CopiaDistinta(f"{nombre}: {en_el_origen} en el origen y {en_la_copia} en la copia")


def _deshacer_antes_de_los_renombres(admin: psycopg.Connection, base: str) -> None:
    """Deshace un cambio que falló antes de sus renombres: abre `<base>` y borra `<base>_nueva`.

    Calla sus fallos: quien llama relanza el fallo que importa, y lo que quede lo deshace
    `reparar` y la próxima restauración."""
    with contextlib.suppress(psycopg.Error):
        _ejecutar(admin, _permitir_conexiones(base, True))
    with contextlib.suppress(psycopg.Error):
        _ejecutar(admin, _borrar(_nueva(base)))


def cambiar(dsn_admin: str, *, base: str = BASE_SERVIDA) -> bool:
    """Pone `<base>_nueva` en el lugar de `<base>` y borra la que servía (diseño §2.5).

    Toma el cerrojo de corrida en `<base>` sin esperar (`CorridaEnCurso` se propaga sin
    tocar nada), cierra `<base>` a conexiones nuevas, suelta el cerrojo cerrando su
    conexión, termina las sesiones de `<base>` y de `<base>_nueva`, renombra `<base>` a
    `<base>_vieja` y `<base>_nueva` a `<base>`, abre la nueva `<base>`, comprueba que
    contesta y borra `<base>_vieja`. Las sesiones de `<base>_nueva` también, porque una
    abierta allí hace fallar el segundo renombre cuando el primero ya se llevó `<base>`.

    Un fallo se deshace en el acto y se relanza:

    - antes de los renombres: `<base>` vuelve a aceptar conexiones y `<base>_nueva` se borra;
    - entre los dos: `<base>_vieja` vuelve a llamarse `<base>` y se abre; `<base>_nueva` queda;
    - tras los dos y antes de borrar: se vuelve a la vieja (`_volver_a_la_vieja`).

    Si deshacer también falla, se relanza el primer fallo y lo que quede lo deshace `reparar`.

    El cambio ya está hecho cuando se borra `<base>_vieja`, así que ese paso no lo anula. Si
    ese `DROP DATABASE` falla con un error de psycopg, se calla y `reparar` la borra la
    próxima vez. Devuelve `True` si `<base>_vieja` se borró y `False` si quedó. Cualquier otra
    excepción, `SystemExit` incluida, se propaga."""
    vieja, nueva = _vieja(base), _nueva(base)
    with _desde_postgres(dsn_admin) as admin:
        with conectar(_en(dsn_admin, base)) as sesion_del_cerrojo:
            cerrojo.tomar(sesion_del_cerrojo)
            try:
                _ejecutar(admin, _permitir_conexiones(base, False))
            except BaseException:
                _deshacer_antes_de_los_renombres(admin, base)
                raise
        # Al salir del `with` se cierra la conexión y con ella el cerrojo: `<base>` ya no
        # admite sesiones nuevas, y el primer renombre no puede tener ninguna dentro.

        try:
            _ejecutar(admin, _terminar_sesiones(base, nueva))
            _ejecutar(admin, _renombrar(base, vieja))
        except BaseException:
            _deshacer_antes_de_los_renombres(admin, base)
            raise

        try:
            _ejecutar(admin, _renombrar(nueva, base))
        except BaseException:
            with contextlib.suppress(psycopg.Error):
                _ejecutar(admin, _renombrar(vieja, base))
                _ejecutar(admin, _permitir_conexiones(base, True))
            raise

        try:
            _ejecutar(admin, _permitir_conexiones(base, True))
            _contestar(_en(dsn_admin, base))
        except BaseException:
            with contextlib.suppress(psycopg.Error):
                _volver_a_la_vieja(admin, base)
            raise

        # El cambio ya está hecho: un fallo al borrar la vieja no lo anula, y `reparar` la
        # borra la próxima vez.
        with contextlib.suppress(psycopg.Error):
            _ejecutar(admin, _borrar(vieja))
            return True
        return False
