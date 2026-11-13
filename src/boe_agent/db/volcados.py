"""Volcar una base con `pg_dump`, comprobar el volcado leyéndolo entero y rotar las copias.

Diseño `2026-11-12-unidad-t2-tuberia-mac-design.md` §2.5, §1.4 y §1.5. Los dos programas
son los de la versión 16 y corren como procesos hijos que no cargan con la clave: la
conexión viaja en `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD` y `PGDATABASE` del entorno
del hijo, nunca en su línea de órdenes, donde la vería `ps`.

`pg_dump` escribe en su salida y Python guarda el fichero mientras calcula su suma;
`pg_restore` lee el fichero por su entrada. Por qué por las tuberías y no por rutas:
las pruebas corren los programas dentro de un contenedor (`Herramientas.prefijo`) y así
no necesitan un sistema de ficheros compartido con él.

Un volcado se escribe en `<destino>.parcial`, se lee entero con `pg_restore -f /dev/null`
y sólo entonces ocupa su nombre con un `os.replace`: un fichero con el nombre final
siempre pasó la lectura. Por qué entero y no `pg_restore --list`: la lista sólo lee el
índice y deja pasar un volcado cortado (diseño §1.4).

No importa nada de `comandos/`.
"""

import hashlib
import os
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from psycopg.conninfo import conninfo_to_dict

#: Las copias que escribe la corrida: `boe-5433-AAAAMMDDTHHMMSSZ.dump`.
#: Por qué la forma y no `boe-5433-*.dump`: `rotar` sólo borra lo que esta corrida
#: escribió, y una copia con nombre a mano (`boe-5433-antes-de-x.dump`) no la tiene.
PATRON_DE_COPIA = "boe-5433-????????T??????Z.dump"

#: El sufijo del fichero a medio escribir.
SUFIJO_PARCIAL = ".parcial"

_TROZO = 1 << 20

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
    pruebas) y `traducir_dsn` lleva el DSN que usa el código al que ven las herramientas
    (el mismo en la imagen; el del propio contenedor en las pruebas)."""

    prefijo: tuple[str, ...] = ()
    traducir_dsn: Callable[[str], str] = field(default=_tal_cual)


#: Las herramientas de la imagen: se corren tal cual, con el DSN que se recibe.
EN_LA_IMAGEN = Herramientas()


@dataclass(frozen=True)
class Volcado:
    """Un volcado ya comprobado: dónde está, cuántos octetos tiene y su suma SHA-256."""

    ruta: Path
    octetos: int
    sha256: str


class VolcadoIlegible(Exception):
    """Un volcado que la lectura entera rechaza, o una herramienta que falló.

    El mensaje nombra el programa y su código de salida, y a lo sumo la última línea de
    lo que escribió por su salida de error si en ella no están ni el DSN ni la clave."""


def entorno(dsn: str, herramientas: Herramientas = EN_LA_IMAGEN) -> dict[str, str]:
    """El entorno de un hijo: el del proceso con las cinco variables `PG*` de `dsn` traducido.

    Por qué quitar las que `dsn` no trae: una `PGPASSWORD` heredada no debe llegar a un
    servidor al que no se le dio."""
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

    Añade la última línea de esa salida sólo si en ella no está ninguno de los `secretos`."""
    error.seek(0)
    mensaje = f"{programa} terminó con el código {codigo}"
    lineas = error.read().decode(errors="replace").strip().splitlines()
    if lineas:
        ultima = lineas[-1].strip()
        if not any(secreto in ultima for secreto in secretos):
            mensaje += f": {ultima}"
    return VolcadoIlegible(mensaje)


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
    corrida muerta se sobrescribe.

    Cualquier fallo borra el `.parcial` y lanza `VolcadoIlegible`; el fichero que hubiera
    en `destino` queda como estaba."""
    parcial = destino.with_name(destino.name + SUFIJO_PARCIAL)
    orden = [*herramientas.prefijo, "pg_dump", "-Fc"]
    orden += [f"--exclude-table={tabla}" for tabla in excluir]
    if sin_privilegios:
        orden.append("--no-privileges")
    try:
        octetos, suma = _volcar_en(orden, entorno(dsn, herramientas), parcial, _secretos(dsn))
        comprobar(parcial, herramientas=herramientas)
        os.replace(parcial, destino)
    except OSError as fallo:
        parcial.unlink(missing_ok=True)
        raise VolcadoIlegible(
            f"no se pudo escribir o lanzar el volcado: {type(fallo).__name__}, errno {fallo.errno}"
        ) from None
    except BaseException:
        parcial.unlink(missing_ok=True)
        raise
    return Volcado(ruta=destino, octetos=octetos, sha256=suma)


def _volcar_en(
    orden: list[str], entorno_hijo: dict[str, str], parcial: Path, secretos: Sequence[str]
) -> tuple[int, str]:
    """Corre `orden` y guarda su salida en `parcial`; devuelve los octetos y la suma SHA-256."""
    suma = hashlib.sha256()
    octetos = 0
    with tempfile.TemporaryFile() as error, parcial.open("wb") as fichero:
        hijo = subprocess.Popen(
            orden, env=entorno_hijo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=error
        )
        try:
            assert hijo.stdout is not None
            while trozo := hijo.stdout.read(_TROZO):
                fichero.write(trozo)
                suma.update(trozo)
                octetos += len(trozo)
            codigo = hijo.wait()
        finally:
            if hijo.poll() is None:
                hijo.kill()
                hijo.wait()
            if hijo.stdout is not None:
                hijo.stdout.close()
        if codigo != 0:
            raise _fallo("pg_dump", codigo, error, secretos)
    return octetos, suma.hexdigest()


def comprobar(fichero: Path, *, herramientas: Herramientas = EN_LA_IMAGEN) -> None:
    """Lee `fichero` entero con `pg_restore -f /dev/null`; lanza `VolcadoIlegible` si falla.

    Por qué entero: la lista del índice deja pasar un volcado cortado, y `-f /dev/null`
    recorre cada bloque de datos (diseño §1.4)."""
    orden = [*herramientas.prefijo, "pg_restore", "-f", os.devnull]
    with tempfile.TemporaryFile() as error, fichero.open("rb") as entrada:
        hecho = subprocess.run(
            orden, stdin=entrada, stdout=subprocess.DEVNULL, stderr=error, env=dict(os.environ)
        )
        if hecho.returncode != 0:
            raise _fallo("pg_restore", hecho.returncode, error, ())


def rotar(directorio: Path, *, conservar: int = 7) -> tuple[Path, ...]:
    """Borra las copias más viejas de `directorio` por encima de `conservar` y las devuelve.

    Sólo toca los nombres de `PATRON_DE_COPIA`, ordenados por nombre, que lleva el
    instante; un `.parcial` o un fichero con otro nombre ni cuenta ni se borra."""
    if conservar < 1:
        raise ValueError(f"conservar debe ser al menos 1, no {conservar}")
    copias = sorted(ruta for ruta in directorio.glob(PATRON_DE_COPIA) if ruta.is_file())
    sobran = copias[: max(len(copias) - conservar, 0)]
    for ruta in sobran:
        ruta.unlink()
    return tuple(sobran)
