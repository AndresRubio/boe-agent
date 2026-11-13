"""La proyección y los recomputos de una corrida de la tubería, por fuente, y
las filas vigentes que cuenta su puerta.

Capa `comandos/`. No es un punto de entrada: lo usa `comandos/tuberia.py`, que
pliega en su estado lo que devuelven `proyectar_fuente` y `recomputar_fuente`.
Cada una devuelve un valor congelado y no toca el estado de la corrida, así
que nada privado cruza de un módulo a otro.

Por qué aparte de `tuberia`: la corrida ya planea, llena, decide la semanal,
escribe su fila y su aviso; la proyección y los recomputos son el paso 8 y el
9 del diseño y se entienden solos (diseño T2 §2.6, DT2-5 y DT2-10).

Invariantes:
- Una fuente que proyecta deja por proyectar lo que no salió limpio y lo que
  no alcanzó, cada día con su motivo; lo que no saca de la lista lo arrastra
  (diseño T2 §2.3).
- Ningún motivo, recuento ni evento lleva el mensaje de una excepción: un
  `psycopg.Error` va como su clase y su SQLSTATE (`cola.texto_del_fallo`) y
  cualquier otra como su clase.
- No importa `db/escritura` ni `migraciones.aplicar`.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§1.9, §2.6 pasos 8 a 10, §4 DT2-5 y DT2-10).
"""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol

import psycopg
from psycopg import sql

# Un módulo de `comandos/` importa aquí a tres comandos hermanos, como `cola`
# importa a los barridos: `AGENTS.md` prohíbe que alguien de DEBAJO importe
# `comandos/`. `proyeccion` y `proyeccion_boe` proyectan un día de cada libro;
# `cola` aporta el texto de un fallo y la clase al principio de un motivo;
# `avisos_de_corrida`, las claves de los incoherentes.
from boe_agent.comandos import avisos_de_corrida, cola, proyeccion, proyeccion_boe
from boe_agent.db import (
    concesiones_versionadas,
    contratos,
    corridas,
    documentos_integros,
    paginas_redactadas,
)
from boe_agent.db import convocantes as db_convocantes
from boe_agent.db import entidades as db_entidades
from boe_agent.db import organos as db_organos
from boe_agent.db import rutas as db_rutas
from boe_agent.dominio.errores import ParadaDura
from boe_agent.parseo.concesiones import TaxonomiaInstrumentosVacia

#: El libro de cada fuente, como lo nombra el aviso `menguada:<libro>`.
LIBROS = {"bdns": "concesiones", "boe": "contratos"}

#: La tabla versionada de cada libro, cuyas filas vigentes cuenta la puerta.
_TABLAS_VIGENTES = {"bdns": concesiones_versionadas.TABLA, "boe": contratos.TABLA}

#: El campo del resumen de cada proyección con las filas vigentes que cerró a
#: propósito: lápidas de BDNS y contratos retirados del BOE. La puerta las
#: descuenta (diseño T2 §2.6, paso 10).
_CERRADAS_DEL_RESUMEN = {"bdns": "lapidas", "boe": "retirados"}

#: Por qué sigue un día en `sin_proyectar` cuando su fuente no proyectó.
MOTIVO_SIN_PROYECCION = "la fuente no proyectó en esta corrida"


def leer[T](conn: psycopg.Connection, lectura: Callable[[], T]) -> T:
    """Corre `lectura` y deshace la transacción que abre. No sale a la red.

    Por qué: los lectores de `db/` dejan la transacción al llamante, y una
    corrida que la dejara abierta mientras sale a la red fijaría el `xmin`
    durante horas."""
    try:
        return lectura()
    finally:
        conn.rollback()


def reloj_de_la_base(conn: psycopg.Connection) -> datetime:
    """`now()` de la base, en una transacción suya que deshace."""
    fila = leer(conn, lambda: conn.execute("SELECT now()").fetchone())
    assert fila is not None  # un SELECT sin FROM devuelve siempre una fila
    return fila[0]


def motivo(exc: Exception) -> str:
    """Por qué un día o una corrida no acabó bien: un `psycopg.Error` como su
    clase y su SQLSTATE (`cola.texto_del_fallo`), cualquier otra excepción
    como su clase. No toca la base.

    Por qué sin mensaje: el de psycopg puede citar una fila, y el de una
    proyección no le dice al dueño nada que no diga su clase; rehacer el día a
    mano con `proyeccion` enseña el resto."""
    if isinstance(exc, psycopg.Error):
        return cola.texto_del_fallo(exc)
    return type(exc).__name__


def sin_proyectar_antes(conn: psycopg.Connection, nombre: str) -> tuple[str, ...]:
    """Los días que la fila anterior de `nombre` dejó por proyectar. Deshace la
    lectura. No sale a la red."""
    return leer(conn, lambda: corridas.sin_proyectar(conn, fuente=nombre))


@dataclass(frozen=True)
class Proyeccion:
    """Lo que dejó la proyección de una fuente: el corte que leyó, si llegó a
    su último día, los días que deja por proyectar con su motivo, las filas
    vigentes que cerró a propósito, la parada dura o el paso fallido
    (`(paso, Clase)`) que la acabó, y los recuentos sumados de sus resúmenes."""

    corte: datetime
    terminada: bool
    sin_proyectar: Mapping[str, str]
    cerradas: int
    parada_dura: str | None
    paso_fallido: tuple[str, str] | None
    cuentas: Mapping[str, int]


@dataclass(frozen=True)
class Recomputo:
    """Lo que dejaron los recomputos de una fuente: la parada dura o el paso
    fallido que los paró, los recuentos y los segundos de cada uno, y las
    claves de sus incoherentes (convocantes de BDNS, órganos del BOE), o
    `None` si ese recomputo no corrió."""

    parada_dura: str | None
    paso_fallido: tuple[str, str] | None
    cuentas: Mapping[str, Mapping[str, int]]
    segundos: Mapping[str, float]
    incoherentes: frozenset[str] | None


def _proyector(nombre: str) -> Callable[[psycopg.Connection, date, date], dict]:
    """El `proyectar` del libro de `nombre`, leído al llamar (las pruebas lo
    sustituyen en su módulo)."""
    return proyeccion.proyectar if nombre == "bdns" else proyeccion_boe.proyectar


def _tocadas(conn: psycopg.Connection, nombre: str, desde: datetime) -> list[str]:
    """Las ventanas de L0 de `nombre` con algo guardado desde `desde`. Deshace
    la lectura. No sale a la red."""
    almacen = paginas_redactadas if nombre == "bdns" else documentos_integros
    return leer(conn, lambda: almacen.ventanas_tocadas(conn, desde=desde))


def _sumar(cuentas: dict[str, int], resumen: Mapping[str, Any] | None) -> None:
    """Suma en `cuentas` los recuentos enteros de `resumen` (no sus listas ni
    sus motivos, que pueden llevar el mensaje de una excepción)."""
    for clave, valor in (resumen or {}).items():
        if isinstance(valor, int) and not isinstance(valor, bool):
            cuentas[clave] = cuentas.get(clave, 0) + valor


def proyectar_fuente(conn: psycopg.Connection, nombre: str, *,
                     empezada_en: datetime) -> Proyeccion:
    """Proyecta los días de `nombre` que L0 movió desde el corte de su última
    proyección terminada (si no hubo ninguna, desde el principio de la primera
    corrida, o de ésta si es la primera), junto con los que la fila anterior
    dejó por proyectar, uno por llamada (diseño T2 §2.6, paso 8, y DT2-5).

    - un día limpio sale de la lista;
    - un día en `ventanas_con_fallo`, un `DiaEnteroEnCuarentena` del BOE o
      cualquier otra excepción (deshecha) se queda, con la clase por motivo;
    - una `ParadaDura` acaba la fuente (`parada_dura`) y una
      `TaxonomiaInstrumentosVacia` acaba la proyección como paso fallido; los
      días que no alcanzó se quedan.

    Por qué el corte se lee antes que los días: bajo el cerrojo nadie más
    escribe L0, así que dos cortes seguidos reparten sus escrituras sin
    solaparse y cada día cambiado se proyecta una vez.

    Transacción: cada día confirma la suya; las lecturas se deshacen. No sale
    a la red."""
    anteriores = sin_proyectar_antes(conn, nombre)
    corte = reloj_de_la_base(conn)
    desde = (
        leer(conn, lambda: corridas.ultima_proyeccion_terminada(conn, fuente=nombre))
        or leer(conn, lambda: corridas.primera_empezada_en(conn))
        or empezada_en
    )
    dias = sorted(set(_tocadas(conn, nombre, desde)) | set(anteriores))
    sin_proyectar: dict[str, str] = {}
    cuentas: dict[str, int] = {}

    def acabada(*, parada_dura: str | None = None,
                paso_fallido: tuple[str, str] | None = None) -> Proyeccion:
        return Proyeccion(
            corte=corte,
            terminada=parada_dura is None and paso_fallido is None,
            sin_proyectar=sin_proyectar,
            cerradas=cuentas.get(_CERRADAS_DEL_RESUMEN[nombre], 0),
            parada_dura=parada_dura,
            paso_fallido=paso_fallido,
            cuentas=cuentas,
        )

    for indice, dia in enumerate(dias):
        un_dia = date.fromisoformat(dia)
        try:
            resumen = _proyector(nombre)(conn, un_dia, un_dia)
        except ParadaDura as exc:
            conn.rollback()
            sin_proyectar.update(
                (resto, f"no alcanzado: {type(exc).__name__}") for resto in dias[indice:])
            return acabada(parada_dura=type(exc).__name__)
        except TaxonomiaInstrumentosVacia as exc:
            conn.rollback()
            sin_proyectar.update(
                (resto, f"no alcanzado: {type(exc).__name__}") for resto in dias[indice:])
            return acabada(paso_fallido=("proyeccion", type(exc).__name__))
        except proyeccion_boe.DiaEnteroEnCuarentena as exc:
            # El día se confirmó antes de que saltara la guarda: lo que retiró
            # cuenta para la puerta, y el parte parcial viaja con la excepción.
            conn.rollback()
            _sumar(cuentas, exc.resumen)
            sin_proyectar[dia] = type(exc).__name__
            continue
        except Exception as exc:
            conn.rollback()
            sin_proyectar[dia] = motivo(exc)
            continue
        _sumar(cuentas, resumen)
        if dia in resumen["ventanas_con_fallo"]:
            sin_proyectar[dia] = cola.nombre_de_la_causa(resumen["motivos_de_fallo"][dia])
    return acabada()


class _Reparto(Protocol):
    """Lo que devuelve un recomputo: un `NamedTuple` con sus recuentos."""

    def _asdict(self) -> dict[str, Any]: ...


def _recomputos(nombre: str) -> tuple[tuple[str, Callable[[psycopg.Connection], _Reparto]], ...]:
    """Los recomputos de las dimensiones del libro de `nombre`, en orden, cada
    uno con el nombre de su paso. Se leen al llamar (las pruebas los
    sustituyen en su módulo)."""
    if nombre == "bdns":
        return (("entidades", db_entidades.proyectar_entidades),
                ("convocantes", db_convocantes.proyectar_convocantes),
                ("rutas", db_rutas.clasificar_rutas))
    return (("organos", db_organos.proyectar_organos),)


def recomputar_fuente(conn: psycopg.Connection, nombre: str) -> Recomputo:
    """Recomputa las dimensiones del libro de `nombre`, cada una seguida de su
    `commit` (diseño T2 §2.6, paso 9). Una `ParadaDura` acaba la fuente; otra
    excepción es un paso fallido; las dos se deshacen y paran los recomputos
    que quedan. Devuelve los recuentos y los segundos de cada uno, y las
    claves de los órganos o convocantes incoherentes cuando su recomputo
    corrió. No sale a la red."""
    cuentas: dict[str, dict[str, int]] = {}
    segundos: dict[str, float] = {}
    incoherentes: frozenset[str] | None = None
    parada_dura: str | None = None
    paso_fallido: tuple[str, str] | None = None
    for paso, recomputo in _recomputos(nombre):
        empieza = time.monotonic()
        try:
            resultado = recomputo(conn)
            conn.commit()
        except ParadaDura as exc:
            conn.rollback()
            parada_dura = type(exc).__name__
            break
        except Exception as exc:
            conn.rollback()
            paso_fallido = (paso, type(exc).__name__)
            break
        finally:
            segundos[paso] = round(time.monotonic() - empieza, 3)
        if isinstance(resultado, db_organos.ResultadoOrganos):
            incoherentes = frozenset(avisos_de_corrida.organos_incoherentes(resultado.incoherentes))
        elif isinstance(resultado, db_convocantes.ResultadoConvocantes):
            incoherentes = frozenset(
                avisos_de_corrida.convocantes_incoherentes(resultado.incoherentes))
        cuentas[paso] = {}
        _sumar(cuentas[paso], resultado._asdict())
    return Recomputo(parada_dura, paso_fallido, cuentas, segundos, incoherentes)


def _contar_vigentes(conn: psycopg.Connection, tabla: str) -> int:
    """Las filas vigentes (`valid_to IS NULL`) de `tabla`. Deshace la lectura.
    No sale a la red."""
    consulta = sql.SQL("SELECT count(*) FROM {t} WHERE valid_to IS NULL").format(
        t=sql.Identifier(tabla))
    fila = leer(conn, lambda: conn.execute(consulta).fetchone())
    assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
    return int(fila[0])


def vigentes(conn: psycopg.Connection) -> dict[str, int]:
    """Las filas vigentes de cada libro, por fuente. No sale a la red."""
    return {nombre: _contar_vigentes(conn, tabla) for nombre, tabla in _TABLAS_VIGENTES.items()}


def menguadas(cerradas: Mapping[str, int], antes: Mapping[str, int],
              despues: Mapping[str, int]) -> list[str]:
    """Los libros con menos filas vigentes que antes del llenado menos las que
    sus proyecciones cerraron a propósito (`cerradas`, por fuente; diseño T2
    §2.6, paso 10). No toca la base."""
    return [
        libro for nombre, libro in LIBROS.items()
        if despues[nombre] < antes[nombre] - cerradas.get(nombre, 0)
    ]
