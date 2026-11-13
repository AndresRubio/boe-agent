"""La corrida programada contra la base de desarrollo: una por arranque, sin
nadie mirando.

    python -m boe_agent.comandos.tuberia

Capa `comandos/`. Es el vigesimotercer punto de entrada, `[live, writes]`, y
no lleva argumentos: lee `BOE_AGENT_DSN`, `BOE_TUBERIA_IMAGEN` (el commit del
que salió la imagen) y `BOE_TUBERIA_DATOS` (un directorio que existe), y una
que falte la rechaza con 2 antes de conectar. Toma el cerrojo de corrida
(otra corrida: salida 3), comprueba el esquema con `migraciones.estado` y
**no aplica ninguna migración**: un esquema que no es el que el código espera
la rechaza con 2, y si la tabla `corrida` existe deja su fila `rechazada`
(F3). Después cobra los días huérfanos, planea la ventana de cada fuente,
corre la fase semanal cuando toca, llena L0 de las dos fuentes bajo el tope de
peticiones de cada cliente, proyecta los días que L0 movió y los que quedaban
por proyectar, recomputa las dimensiones, pasa la puerta que decide si la
corrida puede publicar (T2b publica), escribe la fila de la corrida y una por
fuente, el informe por stdout y `aviso.txt` (DT2-11).

Un paso que falla no tumba la corrida: el plan, los huérfanos, la reapertura,
el re-armado profundo, cada pasada del llenado, cada día de la proyección y
cada recomputo atrapan su excepción, la deshacen y la apuntan como paso
fallido de su fuente (`paso_fallido:<fuente>:<paso>:<Clase>`), y la corrida
queda `fallida` con su fila. Lo que no es un paso (una lectura entre pasos,
`registrar`) acaba la corrida, normalmente sin fila, con la salida 1 de
`registro.correr`, y `_main` deja en `aviso.txt` la clase para que no se
publique el aviso de ayer.

Dos relojes, cada uno para lo suyo: todo instante que se escribe en la base es
el reloj de la base (`empezada_en` es su `now()`, y `acabada_en` lo pone el
`INSERT`), y `hoy` sale del calendario de Madrid, del `ahora` que inyectan las
pruebas o del reloj.

Invariantes:
- No importa `db/escritura` ni `migraciones.aplicar`: quien aplica `0042` y
  las que vengan es el dueño.
- Una fuente parada no frena a la otra: un bloqueo, el tope, tres días
  fallidos seguidos o una `ParadaDura` acaban el llenado de su fuente, y la
  otra sigue.
- Ni la salida, ni los eventos, ni las filas, ni `aviso.txt` llevan el
  mensaje de una excepción: sólo su clase, y un `psycopg.Error` su clase y su
  SQLSTATE (`cola.texto_del_fallo`).
- Una fuente que no proyecta escribe la lista `sin_proyectar` de la fila
  anterior sin tocarla; una que proyecta la escribe entera: lo que no salió
  limpio y lo que no alcanzó (diseño T2 §2.3).

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§1.9, §2.6, §4 DT2-4 a DT2-11 y DT2-16, §9 respuestas 2, 3, 4 y 6, §11).
"""

import logging
import os
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import psycopg
from psycopg import sql

# Un comando importa aquí a otros, como `cola` importa a los barridos:
# `AGENTS.md` prohíbe que alguien de DEBAJO importe `comandos/`, no que un
# conductor reutilice lo que otro ya hace. `cola` aporta el encolado, la
# pasada, el cierre de huérfanos y el texto de un fallo; `taxonomias`, la
# carga de las ocho; `proyeccion` y `proyeccion_boe`, la proyección de un día
# de cada libro; `avisos_de_corrida`, las claves de los avisos y `aviso.txt`.
from boe_agent.comandos import (
    avisos_de_corrida,
    cola,
    proyeccion,
    proyeccion_boe,
    taxonomias,
)
from boe_agent.comandos.avisos_de_corrida import Aviso
from boe_agent.db import (
    cerrojo,
    concesiones_versionadas,
    contratos,
    corridas,
    documentos_integros,
    migraciones,
    paginas_redactadas,
)
from boe_agent.db import cola as db_cola
from boe_agent.db import convocantes as db_convocantes
from boe_agent.db import entidades as db_entidades
from boe_agent.db import organos as db_organos
from boe_agent.db import rutas as db_rutas
from boe_agent.db.conexion import VARIABLE_DSN, conectar
from boe_agent.dominio.calendario import hoy_en_madrid
from boe_agent.dominio.errores import CorridaEnCurso, ParadaDura
from boe_agent.dominio.tipo_entidad import organismos_fuera
from boe_agent.parseo.concesiones import TaxonomiaInstrumentosVacia
from boe_agent.red.cliente import PARADA_POR_BLOQUEO, PARADA_POR_TOPE, Cliente

#: `tuberia.paso` (uno por paso, con sus segundos y sus cuentas) y `tuberia.fin`
#: (el resultado). Ninguno lleva el texto de un aviso.
log = logging.getLogger("boe_agent.comandos.tuberia")  # no `__name__`: bajo `python -m` vale `__main__`

#: El commit del que salió la imagen; va a `corrida.imagen`.
VARIABLE_IMAGEN = "BOE_TUBERIA_IMAGEN"

#: El directorio de la corrida en la máquina: el aviso, y en T2b las copias.
VARIABLE_DATOS = "BOE_TUBERIA_DATOS"

#: El fichero de `VARIABLE_DATOS` que el envoltorio publica como notificación.
FICHERO_AVISO = "aviso.txt"

#: Los días que el re-barrido diario de BDNS vuelve a pedir, ayer incluido
#: (diseño T1 §2.3): BDNS registra concesiones con meses de retraso.
DIAS_DEL_REBARRIDO = 120

#: Los días seguidos `fallido` o `dead_letter` que paran una fuente en la
#: corrida (diseño T2 §9, respuesta 3).
PARAR_TRAS_FALLIDOS = 3

#: Las fuentes, en el orden en que la corrida las planea y las llena.
FUENTES = ("bdns", "boe")

#: Por qué una fuente no corrió (`corrida_fuente.omitida`).
OMITIDA_POR_BLOQUEO = "bloqueo de hoy"
OMITIDA_POR_COLA_VACIA = "cola vacía"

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

#: Los estados de una fila que todavía espera trabajo. `dead_letter` espera a
#: una persona y sale aparte, como aviso.
_ABIERTOS = frozenset({db_cola.ESTADO_PENDIENTE, db_cola.ESTADO_FALLIDO, db_cola.ESTADO_EN_CURSO})

#: La `Parada` del cliente en el vocabulario de `corrida_fuente.parada`.
_PARADA_DE_LA_CORRIDA = {
    PARADA_POR_BLOQUEO: corridas.PARADA_BLOQUEO,
    PARADA_POR_TOPE: corridas.PARADA_TOPE,
}

_USO = (
    "uso: python -m boe_agent.comandos.tuberia\n"
    f"  (sin argumentos; lee {VARIABLE_DSN}, {VARIABLE_IMAGEN} y {VARIABLE_DATOS}, "
    "no aplica migraciones y sale a la red: BDNS y BOE)"
)


@dataclass(frozen=True)
class Configuracion:
    """Lo que la corrida lee del entorno: el commit de la imagen, el directorio
    de datos y la máquina (`mac` en T2; T3 dice cómo la fija AWS)."""

    imagen: str
    datos: Path
    maquina: str = corridas.MAQUINA_MAC


class ConfiguracionIncompleta(Exception):
    """Falta una variable, o está vacía, o `VARIABLE_DATOS` no es un directorio.

    No es un `ErrorIngesta`: es configuración, como `DsnAusente`, y la corrida
    la rechaza con 2 antes de conectar (diseño T2 §11, punto 4)."""


def configuracion(entorno: Mapping[str, str]) -> Configuracion:
    """La `Configuracion` de `entorno`. Lanza `ConfiguracionIncompleta`
    nombrando la variable que falta o viene vacía, o un `VARIABLE_DATOS` que no
    es un directorio. No toca la base ni la red.

    Por qué `BOE_AGENT_DSN` también: sin ella `conectar` lanzaría `DsnAusente`
    con la salida 1 de cualquier excepción, y una variable que falta es la
    negativa de salida 2 como las otras. Su valor no se repite en el texto."""
    for variable in (VARIABLE_DSN, VARIABLE_IMAGEN, VARIABLE_DATOS):
        if not entorno.get(variable, "").strip():
            raise ConfiguracionIncompleta(f"{variable} no está definida o está vacía")
    datos = Path(entorno[VARIABLE_DATOS])
    if not datos.is_dir():
        raise ConfiguracionIncompleta(f"{VARIABLE_DATOS}={datos} no es un directorio que exista")
    return Configuracion(imagen=entorno[VARIABLE_IMAGEN].strip(), datos=datos)


def cliente_de_corrida(fuente: str) -> Cliente:
    """Un `Cliente` nuevo con el tope de peticiones de `fuente`
    (`TOPE_POR_FUENTE`). No sale a la red hasta que se le pide algo."""
    return Cliente(tope=cola.TOPE_POR_FUENTE[fuente])


def domingo_de(hoy: date) -> date:
    """El domingo más reciente, `hoy` incluido. No toca la base."""
    return hoy - timedelta(days=(hoy.weekday() + 1) % 7)


@dataclass(frozen=True)
class Informe:
    """Lo que deja una corrida: su `id` (`None` si no pudo escribir su fila),
    su resultado y sus avisos, ordenados por clave."""

    corrida_id: int | None
    resultado: str
    avisos: tuple[Aviso, ...]

    @property
    def salida(self) -> int:
        """0 para `al_dia`, 2 para `rechazada`, 1 para lo demás."""
        if self.resultado == corridas.AL_DIA:
            return 0
        if self.resultado == corridas.RECHAZADA:
            return 2
        return 1


@dataclass
class _Fuente:
    """Lo que una fuente hizo en la corrida, según pasa: el plan, las pasadas
    sumadas, la parada que acabó su llenado, los pasos que fallaron
    (`(paso, Clase)`), los días que sus pasadas cerraron `fallido` o
    `dead_letter`, y su proyección: el corte, si terminó, los días que deja
    por proyectar con su motivo y las filas vigentes que cerró a propósito. Se
    vuelve la `CorridaFuente` al final."""

    nombre: str
    omitida: str | None = None
    primera: date | None = None
    desde: date | None = None
    hasta: date | None = None
    pasadas: int = 0
    peticiones: int = 0
    parada: str | None = None
    dia_parado: str | None = None
    dias_cerrados: int = 0
    dias_hechos: int = 0
    parada_dura: str | None = None
    pasos_fallidos: list[tuple[str, str]] = field(default_factory=list)
    dias_repaginados: int | None = None
    fallidas: list[str] = field(default_factory=list)
    corte: datetime | None = None
    proyeccion_terminada: bool = False
    sin_proyectar: dict[str, str] = field(default_factory=dict)
    cerradas_a_proposito: int = 0
    incoherentes: frozenset[str] | None = None

    @property
    def llena(self) -> bool:
        """Cierto si la fuente tiene algo que reclamar en la corrida."""
        return self.omitida is None and self.parada is None and self.desde is not None

    @property
    def sin_tropiezos(self) -> bool:
        """Cierto si la fuente corrió y su llenado acabó sin parada, sin parada
        dura y sin paso fallido."""
        return (self.omitida is None and self.parada is None
                and self.parada_dura is None and not self.pasos_fallidos)


@dataclass(frozen=True)
class _Profunda:
    """El rango de la pasada profunda semanal de BDNS y si tenía días abiertos
    al planear (entonces se reanuda sin re-armarlo, DT2-16)."""

    desde: date
    hasta: date
    abierta: bool


def _leer[T](conn: psycopg.Connection, lectura: Callable[[], T]) -> T:
    """Corre `lectura` y deshace la transacción que abre. No sale a la red.

    Por qué: los lectores de `db/` dejan la transacción al llamante, y una
    corrida que la dejara abierta mientras sale a la red fijaría el `xmin`
    durante horas."""
    try:
        return lectura()
    finally:
        conn.rollback()


def _reloj_de_la_base(conn: psycopg.Connection) -> datetime:
    """`now()` de la base, en una transacción suya que deshace."""
    fila = _leer(conn, lambda: conn.execute("SELECT now()").fetchone())
    assert fila is not None  # un SELECT sin FROM devuelve siempre una fila
    return fila[0]


def _sin_cerrar(conn: psycopg.Connection, fuente: str) -> list[db_cola.FilaAbierta]:
    """Las filas de `fuente` que no están `hecho`. Deshace la lectura. No sale
    a la red."""
    return _leer(conn, lambda: db_cola.sin_cerrar(conn, fuente=fuente))


def _abiertas_en(conn: psycopg.Connection, fuente: str, desde: date,
                 hasta: date) -> list[db_cola.FilaAbierta]:
    """Las filas de `fuente` sin cerrar dentro de `[desde, hasta]`. Deshace la
    lectura. No sale a la red."""
    return [f for f in _sin_cerrar(conn, fuente)
            if desde.isoformat() <= f.ventana <= hasta.isoformat()]


def _hay_abiertas(conn: psycopg.Connection, fuente: str, desde: date, hasta: date) -> bool:
    """Si `[desde, hasta]` tiene alguna fila `pendiente`, `fallido` o `en_curso`."""
    return any(f.estado in _ABIERTOS for f in _abiertas_en(conn, fuente, desde, hasta))


def _paso(segundos: dict[str, float], paso: str, fuente: str | None, empieza: float,
          **cuentas: object) -> None:
    """Emite `tuberia.paso` y apunta sus segundos en `segundos`, que va a
    `corrida.cuentas`. `cuentas` son números, días o nombres de clase."""
    transcurrido = round(time.monotonic() - empieza, 3)
    segundos[paso if fuente is None else f"{paso}:{fuente}"] = transcurrido
    campos: dict[str, object] = {"paso": paso}
    if fuente is not None:
        campos["fuente"] = fuente
    campos["segundos"] = transcurrido
    campos.update(cuentas)
    log.info("tuberia.paso", extra={"campos": campos})


def _rechazar(conn: psycopg.Connection, configuracion: Configuracion, empezada_en: datetime,
              hoy: date, esquema: migraciones.EstadoDelEsquema) -> Informe:
    """Dice por stderr qué separa el esquema del código y, si existe la tabla
    `corrida`, escribe su fila `rechazada` sin filas de fuente. Un
    `psycopg.Error` al escribirla se deshace y se nombra por su clase.

    Transacción: la de `registrar`, o ninguna. No sale a la red."""
    print(
        f"la tubería no arranca: el esquema no es el que el código espera "
        f"(pendientes {list(esquema.pendientes)}, sobrantes {list(esquema.sobrantes)}, "
        f"alteradas {list(esquema.alteradas)}); la tubería no aplica migraciones, "
        f"las aplica el dueño",
        file=sys.stderr,
    )
    fila = _leer(conn, lambda: conn.execute("SELECT to_regclass('public.corrida')").fetchone())
    if fila is None or fila[0] is None:
        print("la tabla corrida no existe todavía: esta corrida no deja fila", file=sys.stderr)
        return Informe(None, corridas.RECHAZADA, ())
    corrida = corridas.Corrida(
        maquina=configuracion.maquina,
        imagen=configuracion.imagen,
        empezada_en=empezada_en,
        hoy=hoy,
        semanal=False,
        resultado=corridas.RECHAZADA,
        copia_de_seguridad=None,
        avisos=(),
        cuentas={"esquema": {"pendientes": list(esquema.pendientes),
                             "sobrantes": list(esquema.sobrantes),
                             "alteradas": list(esquema.alteradas)}},
    )
    try:
        corrida_id: int | None = corridas.registrar(conn, corrida, ())
    except psycopg.Error as exc:
        conn.rollback()
        print(f"no se pudo escribir la corrida rechazada: {type(exc).__name__}", file=sys.stderr)
        corrida_id = None
    return Informe(corrida_id, corridas.RECHAZADA, ())


def _fallar(conn: psycopg.Connection, fuente: _Fuente, paso: str, exc: Exception) -> None:
    """Deshace lo que `paso` dejara a medias y lo apunta como paso fallido de
    `fuente`, por la clase de `exc`. No sale a la red."""
    conn.rollback()
    fuente.pasos_fallidos.append((paso, type(exc).__name__))


def _motivo(exc: Exception) -> str:
    """Por qué un día no se proyectó: un `psycopg.Error` como su clase y su
    SQLSTATE (`cola.texto_del_fallo`), cualquier otra excepción como su clase.
    No toca la base.

    Por qué sin mensaje: el de psycopg puede citar una fila, y el de una
    proyección no le dice al dueño nada que no diga su clase; rehacer el día a
    mano con `proyeccion` enseña el resto."""
    if isinstance(exc, psycopg.Error):
        return cola.texto_del_fallo(exc)
    return type(exc).__name__


def _planear(conn: psycopg.Connection, fuente: _Fuente, *, hoy: date, ayer: date,
             bloqueadas: frozenset[str]) -> None:
    """Decide la ventana de `fuente` y encola lo que haga falta (diseño T2
    §2.6, paso 5):

    - una fuente que una corrida de `hoy` paró por un bloqueo, o cuya cola
      está vacía, se omite (DT2-6, DT2-7);
    - los días nuevos, del siguiente al más nuevo encolado hasta `ayer`, se
      encolan;
    - BDNS re-arma `[max(ayer - 119, primera), ayer]` (departure 3);
    - la ventana acaba en `ayer` y empieza en lo más antiguo de: el primer día
      nuevo, el inicio del re-barrido de BDNS y, para el BOE, su día abierto
      más antiguo que no está en `dead_letter`. Un BOE sin ninguno de los tres
      no tiene nada que reclamar: sin ventana y sin omitir.

    Transacción: las lecturas se deshacen; `encolar` y `rebarrer` confirman la
    suya. No sale a la red."""
    nombre = fuente.nombre
    if nombre in bloqueadas:
        fuente.omitida = OMITIDA_POR_BLOQUEO
        return
    extremos = _leer(conn, lambda: db_cola.extremos(conn, fuente=nombre))
    if extremos is None:
        fuente.omitida = OMITIDA_POR_COLA_VACIA
        return
    primera, ultima = (date.fromisoformat(dia) for dia in extremos)
    fuente.primera = primera
    inicios: list[date] = []
    if ultima < ayer:
        cola.encolar(conn, fuente=nombre, desde=ultima + timedelta(days=1), hasta=ayer, hoy=hoy)
        inicios.append(ultima + timedelta(days=1))
    if nombre == "bdns":
        inicio = max(ayer - timedelta(days=DIAS_DEL_REBARRIDO - 1), primera)
        cola.rebarrer(conn, fuente=nombre, desde=inicio, hasta=ayer, hoy=hoy)
        inicios.append(inicio)
    else:
        abiertas = [
            f for f in _sin_cerrar(conn, nombre) if f.estado != db_cola.ESTADO_DEAD_LETTER
        ]
        if abiertas:
            inicios.append(date.fromisoformat(abiertas[0].ventana))
    if inicios:
        fuente.desde, fuente.hasta = min(inicios), ayer


def _rango_profundo(conn: psycopg.Connection, bdns: _Fuente, ayer: date) -> _Profunda | None:
    """El rango de la pasada profunda, `[primera, ayer - 120]`, o `None` si BDNS
    no se planeó o su cola no llega tan atrás. Lee si tiene días abiertos y
    deshace la lectura. No sale a la red.

    Por qué se mira al planear, antes de reabrir y de llenar: tras semanas
    apagado, los días nuevos caen dentro del rango y el llenado diario los
    cierra; mirado después, el rango parecería limpio y se re-armaría entero
    (Review Focus 1). Una reapertura semanal dentro del rango tampoco debe
    frenar el re-armado."""
    if bdns.primera is None:
        return None
    hasta = ayer - timedelta(days=DIAS_DEL_REBARRIDO)
    if bdns.primera > hasta:
        return None
    return _Profunda(bdns.primera, hasta, _hay_abiertas(conn, "bdns", bdns.primera, hasta))


def _cargar_las_taxonomias(
    conn: psycopg.Connection,
    bdns: _Fuente,
    fabrica: Callable[[str], Cliente],
    cargar_taxonomias: Callable[[psycopg.Connection, Cliente], object],
) -> tuple[str | None, int]:
    """Carga las taxonomías con un cliente de BDNS propio. Devuelve la clase de
    la excepción si falló (o `None`) y las peticiones del cliente. Si el cliente
    se paró por un bloqueo, BDNS queda bloqueada para la corrida (departure 6).

    Transacción: `cargar` confirma por tabla; ante una excepción se deshace lo
    que quedara a medias. Sale a la red."""
    cliente = fabrica("bdns")
    try:
        with cliente:
            cargar_taxonomias(conn, cliente)
    except Exception as exc:
        conn.rollback()
        if cliente.parada is not None and cliente.parada.motivo == PARADA_POR_BLOQUEO:
            bdns.parada = corridas.PARADA_BLOQUEO
        return type(exc).__name__, cliente.peticiones
    return None, cliente.peticiones


def _una_pasada(conn: psycopg.Connection, fuente: _Fuente, fabrica: Callable[[str], Cliente],
                desde: date, hasta: date) -> cola.Pasada | None:
    """Una pasada de `procesar` sobre `[desde, hasta]` con un cliente nuevo,
    sumada en `fuente`. Devuelve la `Pasada`, o `None` si acabó la fuente: una
    `ParadaDura` (su clase va a `parada_dura`) o cualquier otra excepción,
    que se deshace y queda como paso fallido `llenado:<Clase>`.

    Transacción: las de `procesar`. Sale a la red."""
    cliente = fabrica(fuente.nombre)
    try:
        with cliente:
            pasada = cola.procesar(
                conn, cliente, fuente=fuente.nombre, maximo=None, desde=desde, hasta=hasta,
                parar_tras_fallidos=PARAR_TRAS_FALLIDOS,
            )
    except ParadaDura as exc:
        conn.rollback()
        fuente.parada_dura = type(exc).__name__
        return None
    except Exception as exc:
        _fallar(conn, fuente, "llenado", exc)
        return None
    finally:
        fuente.pasadas += 1
        fuente.peticiones += cliente.peticiones
    fuente.dias_cerrados += len(pasada.cerradas)
    fuente.dias_hechos += sum(1 for _, estado in pasada.cerradas if estado == db_cola.ESTADO_HECHO)
    fuente.fallidas.extend(
        ventana for ventana, estado in pasada.cerradas
        if estado in (db_cola.ESTADO_FALLIDO, db_cola.ESTADO_DEAD_LETTER)
    )
    if pasada.parada is not None:
        fuente.parada = _PARADA_DE_LA_CORRIDA[pasada.parada.motivo]
        fuente.dia_parado = pasada.devueltas[-1] if pasada.devueltas else None
    elif pasada.cortada:
        fuente.parada, fuente.dia_parado = corridas.PARADA_FALLOS_SEGUIDOS, None
    else:
        fuente.parada, fuente.dia_parado = None, None
    return pasada


def _repetir(conn: psycopg.Connection, fuente: str, pasada: cola.Pasada, desde: date,
             hasta: date) -> bool:
    """Si la pasada se repite (diseño T2 §9, respuesta 2): paró en su tope,
    cerró algún día y la ventana aún tiene un día reclamable. Deshace la
    lectura. No sale a la red.

    Por qué no repetir la que no cerró nada: con un tope que no basta para un
    día, cada pasada nueva gastaría su tope en el mismo día sin acabarlo."""
    if pasada.parada is None or pasada.parada.motivo != PARADA_POR_TOPE:
        return False
    if not pasada.cerradas:
        return False
    return any(f.reclamable for f in _abiertas_en(conn, fuente, desde, hasta))


def _llenar(conn: psycopg.Connection, fuente: _Fuente, fabrica: Callable[[str], Cliente],
            desde: date, hasta: date) -> None:
    """Pasadas sobre `[desde, hasta]` mientras `_repetir` lo diga. La parada de
    la última queda en `fuente`. Sale a la red."""
    while True:
        pasada = _una_pasada(conn, fuente, fabrica, desde, hasta)
        if pasada is None or not _repetir(conn, fuente.nombre, pasada, desde, hasta):
            return


def _proyector(nombre: str) -> Callable[[psycopg.Connection, date, date], dict]:
    """El `proyectar` del libro de `nombre`, leído al llamar (las pruebas lo
    sustituyen en su módulo)."""
    return proyeccion.proyectar if nombre == "bdns" else proyeccion_boe.proyectar


def _sin_proyectar_antes(conn: psycopg.Connection, nombre: str) -> tuple[str, ...]:
    """Los días que la fila anterior de `nombre` dejó por proyectar. Deshace la
    lectura. No sale a la red."""
    return _leer(conn, lambda: corridas.sin_proyectar(conn, fuente=nombre))


def _paradas_antes(conn: psycopg.Connection, nombre: str, n: int) -> list[str | None]:
    """El `dia_parado` de las `n` filas anteriores de `nombre`, la más nueva
    primero. Deshace la lectura. No sale a la red."""
    return _leer(conn, lambda: corridas.paradas_recientes(conn, fuente=nombre, n=n))


def _tocadas(conn: psycopg.Connection, nombre: str, desde: datetime) -> list[str]:
    """Las ventanas de L0 de `nombre` con algo guardado desde `desde`. Deshace
    la lectura. No sale a la red."""
    almacen = paginas_redactadas if nombre == "bdns" else documentos_integros
    return _leer(conn, lambda: almacen.ventanas_tocadas(conn, desde=desde))


def _sumar(cuentas: dict[str, int], resumen: dict | None) -> None:
    """Suma en `cuentas` los recuentos enteros de `resumen` (no sus listas ni
    sus motivos, que pueden llevar el mensaje de una excepción)."""
    for clave, valor in (resumen or {}).items():
        if isinstance(valor, int) and not isinstance(valor, bool):
            cuentas[clave] = cuentas.get(clave, 0) + valor


def _proyectar(conn: psycopg.Connection, fuente: _Fuente, empezada_en: datetime,
               cuentas: dict[str, int]) -> None:
    """Proyecta los días de `fuente` que L0 movió desde el corte de su última
    proyección terminada (si no hubo ninguna, desde el principio de la primera
    corrida, o de ésta si es la primera), junto
    con los que la fila anterior dejó por proyectar, uno por llamada (diseño
    T2 §2.6, paso 8, y DT2-5). Suma los recuentos del resumen en `cuentas`.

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
    nombre = fuente.nombre
    anteriores = _sin_proyectar_antes(conn, nombre)
    fuente.corte = _reloj_de_la_base(conn)
    desde = (
        _leer(conn, lambda: corridas.ultima_proyeccion_terminada(conn, fuente=nombre))
        or _leer(conn, lambda: corridas.primera_empezada_en(conn))
        or empezada_en
    )
    dias = sorted(set(_tocadas(conn, nombre, desde)) | set(anteriores))
    for indice, dia in enumerate(dias):
        un_dia = date.fromisoformat(dia)
        try:
            resumen = _proyector(nombre)(conn, un_dia, un_dia)
        except ParadaDura as exc:
            conn.rollback()
            fuente.parada_dura = type(exc).__name__
            fuente.sin_proyectar.update(
                (resto, f"no alcanzado: {fuente.parada_dura}") for resto in dias[indice:])
            return
        except TaxonomiaInstrumentosVacia as exc:
            _fallar(conn, fuente, "proyeccion", exc)
            fuente.sin_proyectar.update(
                (resto, f"no alcanzado: {type(exc).__name__}") for resto in dias[indice:])
            return
        except proyeccion_boe.DiaEnteroEnCuarentena as exc:
            # El día se confirmó antes de que saltara la guarda: lo que retiró
            # cuenta para la puerta, y el parte parcial viaja con la excepción.
            conn.rollback()
            _sumar(cuentas, exc.resumen)
            fuente.sin_proyectar[dia] = type(exc).__name__
            continue
        except Exception as exc:
            conn.rollback()
            fuente.sin_proyectar[dia] = _motivo(exc)
            continue
        _sumar(cuentas, resumen)
        if dia in resumen["ventanas_con_fallo"]:
            fuente.sin_proyectar[dia] = cola.nombre_de_la_causa(resumen["motivos_de_fallo"][dia])
    fuente.proyeccion_terminada = True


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


def _recomputar(conn: psycopg.Connection, fuente: _Fuente, segundos: dict[str, float],
                cuentas: dict[str, dict[str, int]]) -> None:
    """Recomputa las dimensiones del libro de `fuente`, cada una seguida de su
    `commit` (diseño T2 §2.6, paso 9). Una `ParadaDura` acaba la fuente; otra
    excepción es un paso fallido; las dos se deshacen y paran los recomputos
    que quedan. Apunta los recuentos de cada uno en `cuentas`, y en
    `fuente.incoherentes` las claves de los órganos o convocantes incoherentes
    cuando su recomputo corrió. No sale a la red."""
    for paso, recomputo in _recomputos(fuente.nombre):
        empieza = time.monotonic()
        try:
            resultado = recomputo(conn)
            conn.commit()
        except ParadaDura as exc:
            conn.rollback()
            fuente.parada_dura = type(exc).__name__
            return
        except Exception as exc:
            _fallar(conn, fuente, paso, exc)
            return
        finally:
            _paso(segundos, paso, fuente.nombre, empieza)
        if isinstance(resultado, db_organos.ResultadoOrganos):
            fuente.incoherentes = frozenset(
                avisos_de_corrida.organos_incoherentes(resultado.incoherentes))
        elif isinstance(resultado, db_convocantes.ResultadoConvocantes):
            fuente.incoherentes = frozenset(
                avisos_de_corrida.convocantes_incoherentes(resultado.incoherentes))
        cuentas[paso] = {}
        _sumar(cuentas[paso], resultado._asdict())


def _contar_vigentes(conn: psycopg.Connection, tabla: str) -> int:
    """Las filas vigentes (`valid_to IS NULL`) de `tabla`. Deshace la lectura.
    No sale a la red."""
    consulta = sql.SQL("SELECT count(*) FROM {t} WHERE valid_to IS NULL").format(
        t=sql.Identifier(tabla))
    fila = _leer(conn, lambda: conn.execute(consulta).fetchone())
    assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
    return int(fila[0])


def _vigentes(conn: psycopg.Connection) -> dict[str, int]:
    """Las filas vigentes de cada libro, por fuente. No sale a la red."""
    return {nombre: _contar_vigentes(conn, tabla) for nombre, tabla in _TABLAS_VIGENTES.items()}


def _menguadas(fuentes: dict[str, _Fuente], antes: dict[str, int],
               despues: dict[str, int]) -> list[str]:
    """Los libros con menos filas vigentes que antes del llenado menos las que
    sus proyecciones cerraron a propósito (diseño T2 §2.6, paso 10). No toca
    la base."""
    return [
        LIBROS[nombre] for nombre in FUENTES
        if despues[nombre] < antes[nombre] - fuentes[nombre].cerradas_a_proposito
    ]


def _resultado(conn: psycopg.Connection, fuentes: dict[str, _Fuente], *,
               semanal_debida: bool, semanal: bool, menguadas: list[str]) -> str:
    """La puerta y el resultado (diseño T2 §2.6, paso 10): `parada_dura` con
    alguna parada dura; `fallida` con algún paso fallido o un libro menguado;
    `al_dia` si las dos fuentes corrieron sin parada, sus ventanas no tienen
    nada `pendiente`, `fallido` ni `en_curso`, la semanal acabó si tocaba y
    no queda ningún día por proyectar; `incompleta` si no. Sólo `al_dia` e
    `incompleta` dejan publicar. Lee la cola y deshace. No sale a la red."""
    if any(f.parada_dura for f in fuentes.values()):
        return corridas.PARADA_DURA
    if any(f.pasos_fallidos for f in fuentes.values()) or menguadas:
        return corridas.FALLIDA
    if semanal_debida and not semanal:
        return corridas.INCOMPLETA
    for fuente in fuentes.values():
        if not fuente.sin_tropiezos or fuente.sin_proyectar:
            return corridas.INCOMPLETA
        if (fuente.desde is not None and fuente.hasta is not None
                and _hay_abiertas(conn, fuente.nombre, fuente.desde, fuente.hasta)):
            return corridas.INCOMPLETA
    return corridas.AL_DIA


def _avisos(conn: psycopg.Connection, fuentes: dict[str, _Fuente], *, empezada_en: datetime,
            fallo_de_taxonomias: str | None, menguadas: list[str]) -> tuple[Aviso, ...]:
    """Los avisos de la corrida, ordenados por clave (diseño T2 §2.6, la tabla
    de avisos, y §11, punto 7). Lee la base y deshace cada lectura; las
    claves y cuáles son nuevas las decide `avisos_de_corrida`.

    Una fuente cuyo recomputo de órganos o convocantes no corrió repite los
    incoherentes de la corrida anterior, que no son nuevos: sin eso un aviso
    desaparecería un día y volvería al siguiente como nuevo. No sale a la
    red."""
    anteriores = _leer(conn, lambda: corridas.avisos_anteriores(conn))
    cuarentenas = avisos_de_corrida.cuarentenas_bdns(_leer(
        conn, lambda: concesiones_versionadas.causas_abiertas(conn, desde=empezada_en)))
    cuarentenas.update(avisos_de_corrida.cuarentenas_boe(_leer(
        conn, lambda: contratos.causas_abiertas(conn, desde=empezada_en))))
    otras = avisos_de_corrida.q_sin_clasificar(
        _leer(conn, lambda: db_entidades.organismos_q_sin_clasificar(conn)), organismos_fuera())
    previas = avisos_de_corrida.CORRIDAS_DE_UNA_PARADA_REPETIDA - 1
    for fuente in fuentes.values():
        nombre = fuente.nombre
        if fuente.parada_dura is not None:
            otras.add(avisos_de_corrida.parada_dura(nombre, fuente.parada_dura))
        otras.update(avisos_de_corrida.paso_fallido(nombre, paso, clase)
                     for paso, clase in fuente.pasos_fallidos)
        filas = _sin_cerrar(conn, nombre)
        otras |= avisos_de_corrida.dead_letter(nombre, filas)
        fallidas = set(fuente.fallidas)
        otras |= avisos_de_corrida.fallos_en_serie(
            nombre, [f.ultimo_error for f in filas if f.ventana in fallidas])
        otras |= avisos_de_corrida.parada_repetida(
            nombre, fuente.dia_parado, _paradas_antes(conn, nombre, previas))
        otras |= avisos_de_corrida.sin_proyectar(nombre, fuente.sin_proyectar)
        if fuente.incoherentes is None:
            otras |= avisos_de_corrida.incoherentes_anteriores(nombre, anteriores)
        else:
            otras |= fuente.incoherentes
    if fallo_de_taxonomias is not None:
        otras.add(avisos_de_corrida.taxonomias(fallo_de_taxonomias))
    otras.update(avisos_de_corrida.menguada(libro) for libro in menguadas)
    return avisos_de_corrida.componer(cuarentenas, otras, anteriores)


def _fila_de(fuente: _Fuente) -> corridas.CorridaFuente:
    """La `CorridaFuente` de `fuente`. No toca la base."""
    return corridas.CorridaFuente(
        fuente=fuente.nombre,
        desde=None if fuente.desde is None else fuente.desde.isoformat(),
        hasta=None if fuente.hasta is None else fuente.hasta.isoformat(),
        omitida=fuente.omitida,
        pasadas=fuente.pasadas,
        peticiones=fuente.peticiones,
        parada=fuente.parada,
        dia_parado=fuente.dia_parado,
        dias_cerrados=fuente.dias_cerrados,
        dias_hechos=fuente.dias_hechos,
        dias_repaginados=fuente.dias_repaginados,
        parada_dura=fuente.parada_dura,
        corte_de_proyeccion=fuente.corte,
        proyeccion_terminada=fuente.proyeccion_terminada,
        sin_proyectar=tuple(sorted(fuente.sin_proyectar)),
    )


def _linea_de(fuente: _Fuente) -> str:
    """La línea del informe de una fuente. No toca la base."""
    if fuente.omitida is not None:
        return f"{fuente.nombre}: omitida ({fuente.omitida})"
    if fuente.desde is None or fuente.hasta is None:
        ventana = "sin ventana: nada que reclamar"
    else:
        ventana = f"ventana {fuente.desde.isoformat()}..{fuente.hasta.isoformat()}"
    if fuente.parada_dura is not None:
        final = f"parada dura: {fuente.parada_dura}"
    elif fuente.pasos_fallidos:
        final = "paso fallido: " + ", ".join(f"{paso}:{clase}" for paso, clase in fuente.pasos_fallidos)
    elif fuente.parada is not None:
        final = f"parada: {fuente.parada}" + (
            f" (devuelto {fuente.dia_parado})" if fuente.dia_parado else "")
    else:
        final = "sin parada"
    return (
        f"{fuente.nombre}: {ventana}; {fuente.pasadas} pasadas, {fuente.peticiones} peticiones; "
        f"{fuente.dias_hechos}/{fuente.dias_cerrados} dias cerrados hechos; {final}"
    )


def correr(
    conn: psycopg.Connection,
    *,
    configuracion: Configuracion,
    ahora: datetime | None = None,
    fabrica: Callable[[str], Cliente] = cliente_de_corrida,
    cargar_taxonomias: Callable[[psycopg.Connection, Cliente], object] = taxonomias.cargar_todas,
) -> Informe:
    """Una corrida entera sobre `conn`, que quien llama abrió con el cerrojo de
    corrida tomado y cierra él: comprueba el esquema, cobra los huérfanos,
    planea, corre la fase semanal si toca, llena L0, proyecta, recomputa, pasa
    la puerta, escribe la fila, el informe y `aviso.txt`. Devuelve el
    `Informe`.

    `ahora` sólo da `hoy` (`hoy_en_madrid`); todo instante escrito es el reloj
    de la base. `fabrica` da un cliente nuevo por pasada y por carga de
    taxonomías; `cargar_taxonomias` las carga. Las dos se inyectan en las
    pruebas.

    Transacción: cada paso confirma la suya y las lecturas se deshacen; nada
    queda abierto mientras sale a la red. Sale a la red: BDNS y BOE."""
    empezada_en = _reloj_de_la_base(conn)
    hoy = hoy_en_madrid(ahora)
    ayer = hoy - timedelta(days=1)
    segundos: dict[str, float] = {}

    empieza = time.monotonic()
    esquema = migraciones.estado(conn, migraciones.DIRECTORIO_POR_DEFECTO)
    _paso(segundos, "esquema", None, empieza, pendientes=len(esquema.pendientes),
          sobrantes=len(esquema.sobrantes), alteradas=len(esquema.alteradas))
    if any(esquema):
        informe = _rechazar(conn, configuracion, empezada_en, hoy, esquema)
        _cerrar(informe, configuracion, fuentes=None)
        return informe

    vigentes_antes = _vigentes(conn)
    cuentas: dict[str, object] = {}
    fuentes = {nombre: _Fuente(nombre) for nombre in FUENTES}
    huerfanas: dict[str, list[str]] = {}
    for nombre in FUENTES:
        empieza = time.monotonic()
        try:
            huerfanas[nombre] = list(cola.cerrar_huerfanas(conn, fuente=nombre))
        except Exception as exc:
            _fallar(conn, fuentes[nombre], "huerfanas", exc)
            huerfanas[nombre] = []
        _paso(segundos, "huerfanas", nombre, empieza, dias=len(huerfanas[nombre]))
    cuentas["huerfanas"] = huerfanas

    bloqueadas = _leer(conn, lambda: corridas.bloqueadas_hoy(conn, hoy=hoy))
    for nombre in FUENTES:
        empieza = time.monotonic()
        try:
            _planear(conn, fuentes[nombre], hoy=hoy, ayer=ayer, bloqueadas=bloqueadas)
        except Exception as exc:
            _fallar(conn, fuentes[nombre], "plan", exc)
        _paso(segundos, "plan", nombre, empieza, omitida=fuentes[nombre].omitida)
    bdns = fuentes["bdns"]

    semanal_debida = not _leer(
        conn, lambda: corridas.semanal_hecha_desde(conn, domingo=domingo_de(hoy))
    )
    profunda = _rango_profundo(conn, bdns, ayer) if semanal_debida else None
    reabiertas_todas = True
    taxonomias_cargadas = False
    fallo_de_taxonomias: str | None = None
    if semanal_debida:
        empieza = time.monotonic()
        reapertura: dict[str, dict[str, list[str]]] = {}
        for nombre in FUENTES:
            try:
                hecha = cola.reabrir_temporales(conn, fuente=nombre)
            except Exception as exc:
                _fallar(conn, fuentes[nombre], "reapertura", exc)
                reabiertas_todas = False
                continue
            reapertura[nombre] = {"reabiertas": [v for v, _ in hecha.reabiertas],
                                  "se_quedan": [v for v, _ in hecha.se_quedan]}
        cuentas["reapertura"] = reapertura
        peticiones = 0
        # Una BDNS que hoy ya bloqueó no recibe ni la petición de las
        # taxonomías (DT2-6); la semanal queda para la corrida siguiente.
        if bdns.omitida != OMITIDA_POR_BLOQUEO:
            fallo_de_taxonomias, peticiones = _cargar_las_taxonomias(
                conn, bdns, fabrica, cargar_taxonomias
            )
            taxonomias_cargadas = fallo_de_taxonomias is None
        cuentas["taxonomias"] = {"cargadas": taxonomias_cargadas, "peticiones": peticiones}
        _paso(segundos, "semanal", None, empieza,
              reabiertas=sum(len(r["reabiertas"]) for r in reapertura.values()),
              taxonomias_cargadas=taxonomias_cargadas, fallo=fallo_de_taxonomias)

    for nombre in FUENTES:
        fuente = fuentes[nombre]
        if fuente.llena:
            assert fuente.desde is not None and fuente.hasta is not None
            empieza = time.monotonic()
            _llenar(conn, fuente, fabrica, fuente.desde, fuente.hasta)
            _paso(segundos, "llenado", nombre, empieza, pasadas=fuente.pasadas,
                  peticiones=fuente.peticiones, dias_cerrados=fuente.dias_cerrados,
                  dias_hechos=fuente.dias_hechos, parada=fuente.parada,
                  parada_dura=fuente.parada_dura)

    profunda_corrida = False
    if profunda is not None:
        # Sólo si BDNS llenó sus días recientes sin tropiezo (departure 14) y
        # las taxonomías cargaron: con ellas falladas la semanal vuelve mañana,
        # y un rango re-armado cada día volvería a pedir dos años cada día.
        if taxonomias_cargadas and bdns.sin_tropiezos:
            empieza = time.monotonic()
            if not profunda.abierta:
                try:
                    cola.rebarrer(conn, fuente="bdns", desde=profunda.desde,
                                  hasta=profunda.hasta, hoy=hoy)
                except Exception as exc:
                    _fallar(conn, bdns, "profunda", exc)
            if bdns.sin_tropiezos:
                _llenar(conn, bdns, fabrica, profunda.desde, profunda.hasta)
                profunda_corrida = True
            _paso(segundos, "profunda", "bdns", empieza, pasadas=bdns.pasadas,
                  parada=bdns.parada, parada_dura=bdns.parada_dura)
        cuentas["profunda"] = {"desde": profunda.desde.isoformat(),
                               "hasta": profunda.hasta.isoformat(),
                               "rearmada": profunda_corrida and not profunda.abierta,
                               "corrida": profunda_corrida}

    semanal = (
        reabiertas_todas
        and taxonomias_cargadas
        and (profunda is None or (
            profunda_corrida and not _hay_abiertas(conn, "bdns", profunda.desde, profunda.hasta)
        ))
    )

    if bdns.omitida is None:
        bdns.dias_repaginados = len(_leer(
            conn, lambda: paginas_redactadas.ventanas_tocadas(conn, desde=empezada_en)
        ))

    de_la_proyeccion: dict[str, dict[str, int]] = {}
    for nombre in FUENTES:
        fuente = fuentes[nombre]
        if fuente.omitida is not None or fuente.parada_dura is not None:
            fuente.sin_proyectar = dict.fromkeys(
                _sin_proyectar_antes(conn, nombre), MOTIVO_SIN_PROYECCION)
            continue
        empieza = time.monotonic()
        de_la_proyeccion[nombre] = {}
        _proyectar(conn, fuente, empezada_en, de_la_proyeccion[nombre])
        fuente.cerradas_a_proposito = de_la_proyeccion[nombre].get(_CERRADAS_DEL_RESUMEN[nombre], 0)
        _paso(segundos, "proyeccion", nombre, empieza,
              dias=de_la_proyeccion[nombre].get("ventanas", 0),
              sin_proyectar=len(fuente.sin_proyectar),
              terminada=fuente.proyeccion_terminada, parada_dura=fuente.parada_dura)
    cuentas["proyeccion"] = de_la_proyeccion

    recomputos: dict[str, dict[str, dict[str, int]]] = {}
    for nombre in FUENTES:
        if fuentes[nombre].proyeccion_terminada:
            recomputos[nombre] = {}
            _recomputar(conn, fuentes[nombre], segundos, recomputos[nombre])
    cuentas["recomputo"] = recomputos

    vigentes_despues = _vigentes(conn)
    menguadas = _menguadas(fuentes, vigentes_antes, vigentes_despues)
    cuentas["vigentes"] = {
        "antes": vigentes_antes,
        "despues": vigentes_despues,
        "cerradas_a_proposito": {n: fuentes[n].cerradas_a_proposito for n in FUENTES},
    }
    resultado = _resultado(conn, fuentes, semanal_debida=semanal_debida, semanal=semanal,
                           menguadas=menguadas)
    avisos = _avisos(conn, fuentes, empezada_en=empezada_en,
                     fallo_de_taxonomias=fallo_de_taxonomias, menguadas=menguadas)
    cuentas["segundos"] = segundos
    corrida = corridas.Corrida(
        maquina=configuracion.maquina,
        imagen=configuracion.imagen,
        empezada_en=empezada_en,
        hoy=hoy,
        semanal=semanal,
        resultado=resultado,
        copia_de_seguridad=None,
        avisos=tuple(a.clave for a in avisos),
        cuentas=cuentas,
    )
    corrida_id = corridas.registrar(conn, corrida, [_fila_de(fuentes[n]) for n in FUENTES])
    informe = Informe(corrida_id, resultado, avisos)
    _cerrar(informe, configuracion, fuentes=fuentes)
    return informe


def _cerrar(informe: Informe, configuracion: Configuracion, *,
            fuentes: dict[str, _Fuente] | None) -> None:
    """Imprime el informe por stdout (la cabeza, una línea por fuente, los
    avisos y los días que quedan por proyectar, con su motivo), reescribe
    `aviso.txt` y emite `tuberia.fin`. No toca la base.

    Por qué `aviso.txt` se reescribe siempre, vacío incluido: el envoltorio lo
    publica tal cual, y uno viejo repetiría el aviso de otra corrida."""
    numero = "sin fila" if informe.corrida_id is None else str(informe.corrida_id)
    print(f"corrida {numero}: {informe.resultado}")
    for fuente in (fuentes or {}).values():
        print(_linea_de(fuente))
    nuevos = sum(1 for a in informe.avisos if a.nuevo)
    print(f"avisos ({len(informe.avisos)}, {nuevos} nuevos):")
    for aviso in informe.avisos:
        print(f"  * nuevo: {aviso.clave}" if aviso.nuevo else f"  * {aviso.clave}")
    for fuente in (fuentes or {}).values():
        for dia in sorted(fuente.sin_proyectar):
            print(f"sin proyectar: {fuente.nombre} {dia}: {fuente.sin_proyectar[dia]}")
    _escribir_aviso(configuracion.datos,
                    avisos_de_corrida.texto(informe.corrida_id, informe.resultado, informe.avisos))
    log.info("tuberia.fin", extra={"campos": {
        "resultado": informe.resultado,
        "publicada": False,
        "avisos_nuevos": nuevos,
    }})


def _escribir_aviso(datos: Path, texto: str) -> None:
    """Reescribe `datos / FICHERO_AVISO` con `texto`. No toca la base."""
    (datos / FICHERO_AVISO).write_text(texto, encoding="utf-8")


def _correr_con_cerrojo(leida: Configuracion) -> Informe:
    """Conecta, toma el cerrojo de corrida, corre y cierra siempre la conexión."""
    conn = conectar()
    try:
        cerrojo.tomar(conn)
        return correr(conn, configuracion=leida)
    finally:
        conn.close()


def _main() -> None:
    """Punto de entrada contra la base de `BOE_AGENT_DSN`.

    Un argumento cualquiera enseña el uso y sale con 2; una variable que falta,
    también, antes de conectar. Toma el cerrojo de corrida (otra corrida:
    `CorridaEnCurso`, salida 3 por `registro.correr`), corre y cierra siempre
    la conexión. Sale con `Informe.salida` cuando no es 0.

    Una excepción que acaba la corrida (la conexión, una lectura entre pasos,
    `registrar`, el informe) deja su clase en `aviso.txt` y sigue subiendo
    hasta `registro.correr`, que sale con 1. `CorridaEnCurso` no lo toca: el
    aviso es de la corrida que tiene el cerrojo."""
    if sys.argv[1:]:
        print(_USO, file=sys.stderr)
        raise SystemExit(2)
    try:
        leida = configuracion(os.environ)
    except ConfiguracionIncompleta as falta:
        print(f"la tubería no arranca: {falta}", file=sys.stderr)
        raise SystemExit(2) from falta
    try:
        informe = _correr_con_cerrojo(leida)
    except CorridaEnCurso:
        raise
    except Exception as exc:
        _escribir_aviso(leida.datos, avisos_de_corrida.texto_sin_terminar(_motivo(exc)))
        raise
    if informe.salida != 0:
        raise SystemExit(informe.salida)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("tuberia", _main, argumentos=sys.argv[1:])
