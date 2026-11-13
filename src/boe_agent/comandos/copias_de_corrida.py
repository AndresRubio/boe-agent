"""Las copias de una corrida de la tubería: la reparación de la copia local, la
copia de seguridad de 5433 y la publicación del volcado de la demo.

Capa `comandos/`. No es un punto de entrada: lo usa `comandos/tuberia.py`, que
pliega en su estado lo que devuelven `reparar_la_copia`, `copiar_la_base` y
`publicar`. Cada una devuelve un valor congelado y no toca el estado de la
corrida, así que nada privado cruza de un módulo a otro.

Por qué aparte de `tuberia`: la corrida ya planea, llena, proyecta, decide la
puerta y escribe su fila; lo de aquí son los pasos 2b, 3 y 12 del diseño, que
corren `pg_dump` y `pg_restore` y hablan con 5434, y se entienden solos
(diseño T2 §2.5, §2.6 y §11, puntos 27 y 31).

Invariantes:
- `boe_demo.dump` y la copia local sólo cambian cuando pasó todo lo de antes del
  cambio; un fallo deja los dos como estaban y borra `boe_demo.dump.nuevo`.
- 5434 "no contesta" sólo cuando nada acepta la conexión TCP en su host y su
  puerto (`red.sonda.escucha`); con algo escuchando, o sin host TCP en el DSN,
  cualquier fallo al conectar es un fallo de verdad.
- Ningún valor que devuelve lleva un DSN, una clave, el mensaje de una
  excepción ni la salida de error de un programa: un fallo va como su clase.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§2.5, §2.6 pasos 3 y 12, §4 DT2-2, §9 respuesta 5, §11 puntos 23 a 31).
"""

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import psycopg

# Un módulo de `comandos/` importa aquí a un comando hermano, como
# `proyeccion_de_corrida` importa a los suyos: `AGENTS.md` prohíbe que alguien
# de DEBAJO importe `comandos/`. `avisos_de_corrida` aporta las claves.
from boe_agent.comandos import avisos_de_corrida
from boe_agent.db import corridas, migraciones, volcados
from boe_agent.db.conexion import conectar
from boe_agent.red import sonda

#: El directorio de `BOE_TUBERIA_DATOS` con las copias de seguridad de 5433.
DIRECTORIO_DE_COPIAS = "copias"

#: El volcado de la demo que `pulumi up` lleva a AWS, y el que lo sustituye
#: cuando pasa todo lo de antes del cambio.
FICHERO_VOLCADO = "boe_demo.dump"
FICHERO_VOLCADO_NUEVO = "boe_demo.dump.nuevo"

#: Las tablas que el volcado de la demo deja fuera, como `despliegue/LEEME.md`.
EXCLUIDAS_DEL_VOLCADO = ("chunk",)

#: Los roles de la demo, que la copia restaurada corre dentro (diseño T2 §1.8).
#: El Dockerfile copia aquí `despliegue/roles_demo.sql`; las pruebas lo cambian.
ROLES_DEMO = Path("/app/despliegue/roles_demo.sql")

#: La línea del informe cuando 5434 no contesta (diseño T2 §9, respuesta 5).
#: Además lleva el aviso `copia_local_parada`, nuevo una vez por parada (§11,
#: punto 40): el dueño la puede parar a propósito, pero un DSN mal escrito se
#: lee igual.
LINEA_SIN_COPIA_LOCAL = "copia local: 5434 no contesta; se publica sólo el volcado"

#: Los resultados que dejan publicar: la puerta pasó (diseño T2 §2.6, paso 10).
PUBLICAN = frozenset({corridas.AL_DIA, corridas.INCOMPLETA})


@dataclass(frozen=True)
class Reparacion:
    """Lo que dejó la reparación de la copia local: si corrió (5434 contestó o
    el DSN no se pudo leer), si 5434 estaba parada (nada aceptó la conexión),
    las líneas del informe, la clase del fallo (o `None`), sus segundos y
    cuántas cosas deshizo (`None` si falló)."""

    corrio: bool = False
    parada: bool = False
    lineas: tuple[str, ...] = ()
    fallo: str | None = None
    segundos: float = 0.0
    deshechos: int | None = None


@dataclass(frozen=True)
class CopiaDeSeguridad:
    """Lo que dejó la copia de seguridad: el nombre del fichero (o `None` si
    falló), la clase del fallo (o `None`), sus segundos y sus octetos."""

    fichero: str | None
    fallo: str | None
    segundos: float
    octetos: int | None


@dataclass(frozen=True)
class Publicacion:
    """Lo que dejó la publicación: si sustituyó `boe_demo.dump`, si rehízo la
    copia local, la clave del fallo (`publicacion:<destino>:<Clase>`, o
    `None`), las líneas del informe, sus segundos y los octetos del volcado."""

    publicada: bool
    copia_local: bool
    fallo: str | None
    lineas: tuple[str, ...]
    segundos: float
    octetos: int | None


def _copia_parada(dsn_copia: str) -> bool:
    """Si 5434 está parada: nada acepta la conexión TCP en el host y el puerto
    de `dsn_copia` (`db/volcados.direccion_tcp` los saca del DSN y `red/sonda`
    sondea; diseño T2 §9, respuesta 5). Un DSN sin host TCP no se sondea y no cuenta como parada.
    Lanza `psycopg.ProgrammingError` si `dsn_copia` no se puede leer, y lo que
    lance `sonda.escucha` (un host que no se resuelve, por ejemplo)."""
    direccion = volcados.direccion_tcp(dsn_copia)
    return direccion is not None and not sonda.escucha(*direccion)


def _desde(empieza: float) -> float:
    return round(time.monotonic() - empieza, 3)


def reparar_la_copia(dsn_copia: str, *, base: str) -> Reparacion:
    """Deshace en la copia local lo que dejó un cambio parado a medias, si
    5434 contesta (diseño T2 §11, punto 31). Cada cosa deshecha es una línea
    `copia local reparada: <línea>`. Un fallo, también al conectar con algo
    escuchando, vuelve como su clase. Con 5434 parada no hace nada y lo dice
    en `parada`.

    Por qué en cada corrida y no sólo en la que publica: una corrida que no
    pasa la puerta no restaura nada, y la demo no puede quedarse sin base hasta
    la próxima que pase. Sin 5434 no hace nada; el paso 12 lo dice si llega y
    la corrida lo avisa (`avisos_de_corrida.copia_local_parada`).

    Transacción: ninguna en 5433. Sale a la red: a 5434."""
    empieza = time.monotonic()
    try:
        if _copia_parada(dsn_copia):
            return Reparacion(parada=True)
        deshecho = volcados.reparar(dsn_copia, base=base)
    except Exception as exc:
        return Reparacion(corrio=True, fallo=type(exc).__name__, segundos=_desde(empieza))
    return Reparacion(
        corrio=True,
        lineas=tuple(f"copia local reparada: {linea}" for linea in deshecho),
        segundos=_desde(empieza),
        deshechos=len(deshecho),
    )


def _instante(empezada_en: datetime) -> str:
    """`empezada_en` en UTC como `AAAAMMDDTHHMMSSZ`, el de `volcados.PATRON_DE_COPIA`."""
    return empezada_en.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def copiar_la_base(dsn: str, datos: Path, *, empezada_en: datetime,
                   herramientas: volcados.Herramientas) -> CopiaDeSeguridad:
    """Vuelca la base de `dsn` entera y con sus privilegios en
    `datos/copias/boe-5433-<instante>.dump`, ya leída entera, y rota las
    copias (diseño T2 §2.6, paso 3, F10).

    Subprocesos: `pg_dump` y `pg_restore -f /dev/null`. No abre ninguna
    conexión de psycopg."""
    empieza = time.monotonic()
    copias = datos / DIRECTORIO_DE_COPIAS
    destino = copias / f"boe-5433-{_instante(empezada_en)}.dump"
    try:
        copias.mkdir(exist_ok=True)
        volcado = volcados.volcar(dsn, destino, herramientas=herramientas)
        volcados.rotar(copias)
    except Exception as exc:
        return CopiaDeSeguridad(None, type(exc).__name__, _desde(empieza), None)
    return CopiaDeSeguridad(destino.name, None, _desde(empieza), volcado.octetos)


def _rehacer_la_copia(conn: psycopg.Connection, dsn_copia: str, volcado: Path, *,
                      base: str, herramientas: volcados.Herramientas) -> None:
    """Restaura `volcado` al lado de la copia local, la compara con 5433 y la
    pone en su lugar (diseño T2 §2.5). Cierra la conexión a `<base>_nueva`
    antes del cambio. Un fallo se propaga y deja `<base>` sirviendo lo de
    antes (`volcados` lo deshace).

    Subprocesos: `pg_restore`. Transacción: `comprobar_copia` deshace sus
    lecturas en `conn`. Sale a la red: a 5434."""
    volcados.restaurar_al_lado(dsn_copia, volcado, roles=ROLES_DEMO, base=base,
                               herramientas=herramientas)
    with conectar(volcados.dsn_de_la_nueva(dsn_copia, base=base)) as nueva:
        volcados.comprobar_copia(conn, nueva, migraciones.DIRECTORIO_POR_DEFECTO)
    volcados.cambiar(dsn_copia, base=base)


def publicar(conn: psycopg.Connection, *, corrida_id: int, dsn: str, dsn_copia: str,
             datos: Path, base: str, herramientas: volcados.Herramientas) -> Publicacion:
    """Publica la corrida `corrida_id`, cuya puerta ya pasó (diseño T2 §2.6,
    paso 12, y §9, respuesta 5): vuelca la base de `dsn` sin `chunk` y sin
    privilegios en `boe_demo.dump.nuevo`; si 5434 contesta, rehace la copia
    local y escribe su `publicacion`, y si no, lo dice una línea del informe;
    luego renombra el volcado sobre `boe_demo.dump` y escribe la `publicacion`
    del volcado.

    Un fallo deja `boe_demo.dump` y la copia de antes, borra el `.nuevo` y
    vuelve como la clave `publicacion:<destino>:<Clase>` (§11, punto 27). Las
    dos excepciones son los fallos al escribir una fila de `publicacion` tras
    su cambio: el de la fila de la copia local llega con la copia ya cambiada
    (y el volcado sin publicar), y el de la fila del volcado, con el volcado ya
    renombrado; en los dos la clave dice que falta la fila.

    Subprocesos: `pg_dump` y `pg_restore`. Transacción: `registrar_publicacion`
    confirma la suya. Sale a la red: a 5434."""
    empieza = time.monotonic()
    nuevo = datos / FICHERO_VOLCADO_NUEVO
    # `etapa` es el destino que la publicación está haciendo (el volcado, la copia local y
    # otra vez el volcado), no sólo el de la fila que escribe: si algo falla, la clave del
    # fallo nombra la etapa en que estaba, y por eso se reasigna al empezar cada una.
    etapa = corridas.DESTINO_VOLCADO
    octetos: int | None = None
    copia_local = publicada = False
    lineas: list[str] = []
    fallo: str | None = None
    try:
        volcado = volcados.volcar(dsn, nuevo, excluir=EXCLUIDAS_DEL_VOLCADO,
                                  sin_privilegios=True, herramientas=herramientas)
        octetos = volcado.octetos
        etapa = corridas.DESTINO_COPIA_LOCAL  # empieza la copia local
        if not _copia_parada(dsn_copia):
            _rehacer_la_copia(conn, dsn_copia, nuevo, base=base, herramientas=herramientas)
            corridas.registrar_publicacion(conn, corrida_id=corrida_id, destino=etapa,
                                           sha256=volcado.sha256, octetos=volcado.octetos)
            copia_local = True
        else:
            lineas.append(LINEA_SIN_COPIA_LOCAL)
        etapa = corridas.DESTINO_VOLCADO  # empieza el renombrado del volcado
        os.replace(nuevo, datos / FICHERO_VOLCADO)
        publicada = True
        corridas.registrar_publicacion(conn, corrida_id=corrida_id, destino=etapa,
                                       sha256=volcado.sha256, octetos=volcado.octetos)
    except Exception as exc:
        fallo = avisos_de_corrida.publicacion(etapa, type(exc).__name__)
    finally:
        nuevo.unlink(missing_ok=True)
    return Publicacion(publicada, copia_local, fallo, tuple(lineas), _desde(empieza), octetos)
