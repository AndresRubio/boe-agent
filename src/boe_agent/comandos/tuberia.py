"""La corrida programada contra la base de desarrollo: una por arranque, sin
nadie mirando.

    python -m boe_agent.comandos.tuberia

Capa `comandos/`. Es el vigesimotercer punto de entrada, `[live, writes]`, y
no lleva argumentos: lee `BOE_AGENT_DSN`, `BOE_TUBERIA_IMAGEN` (el commit del
que salió la imagen), `BOE_TUBERIA_DATOS` (un directorio que existe) y
`BOE_TUBERIA_DSN_COPIA` (el administrador de la copia local, 5434, en su base
`postgres`), y una que falte la rechaza con 2 antes de conectar. Toma el
cerrojo de corrida (otra corrida: salida 3), comprueba el esquema con
`migraciones.estado` y **no aplica ninguna migración**: un esquema que no es el
que el código espera la rechaza con 2, y si la tabla `corrida` existe deja su
fila `rechazada` (F3). Después repara la copia local si un cambio la dejó a
medias, hace la copia de seguridad de 5433 (si falla, la corrida acaba
`fallida` con su fila y nada más corre), cobra los días huérfanos, planea la
ventana de cada fuente, corre la fase semanal cuando toca, llena L0 de las dos
fuentes bajo el tope de peticiones de cada cliente, proyecta los días que L0
movió y los que quedaban por proyectar, recomputa las dimensiones, pasa la
puerta que decide si la corrida puede publicar, escribe la fila de la corrida y
una por fuente, publica `boe_demo.dump` y rehace la copia local si la puerta lo
dejó, y escribe el informe por stdout y `aviso.txt` (DT2-11).

Un paso que falla no tumba la corrida: el plan, los huérfanos, la reapertura,
el re-armado profundo, cada pasada del llenado y cada recomputo atrapan su
excepción, la deshacen y la apuntan como paso fallido de su fuente
(`paso_fallido:<fuente>:<paso>:<Clase>`), y la corrida queda `fallida` con su
fila. Un día de la proyección que lanza se deshace y se queda en
`sin_proyectar` con su clase, que deja la corrida `incompleta` si nada más
falló (diseño T2 §2.3); una `TaxonomiaInstrumentosVacia` acaba la
proyección como paso fallido, y una `ParadaDura` acaba la fuente como
`parada_dura`. Lo que no es un paso (una lectura entre pasos,
`registrar`) acaba la corrida, normalmente sin fila, con la salida 1 de
`registro.correr`, y `_main` deja en `aviso.txt` la clase para que no se
publique el aviso de ayer. Un fallo de la reparación o de la publicación
tampoco tumba la corrida: es un aviso nuevo (`reparacion:<Clase>`,
`publicacion:<destino>:<Clase>`) y la salida 1 aunque la corrida quede
`al_dia`; una publicación que falla deja el volcado y la copia de antes.

Dos relojes, cada uno para lo suyo: todo instante que se escribe en la base es
el reloj de la base (`empezada_en` es su `now()`, y `acabada_en` lo pone el
`INSERT`), y `hoy` sale del calendario de Madrid, del `ahora` que inyectan las
pruebas o del reloj.

Invariantes:
- No llama a `db/escritura` ni a `migraciones.aplicar`, ni importa sus
  nombres: quien aplica `0042` y las que vengan es el dueño. Importarla sí
  carga `escritura`, a través de `cola`, `taxonomias` y las proyecciones.
- Una fuente parada no frena a la otra: un bloqueo, el tope, tres días
  fallidos seguidos o una `ParadaDura` acaban el llenado de su fuente, y la
  otra sigue.
- Ni las líneas del informe, ni los eventos, ni las filas, ni `aviso.txt`
  llevan el mensaje de una excepción: sólo su clase, y un `psycopg.Error` su
  clase y su SQLSTATE (`cola.texto_del_fallo`). Las líneas que `cola.procesar`
  imprime en cada pasada son las de T1: una pasada sin nada reclamable enseña
  el `ultimo_error` de sus días sin cerrar.
- Una fuente que no proyecta escribe la lista `sin_proyectar` de la fila
  anterior sin tocarla; una que proyecta la escribe entera: lo que no salió
  limpio y lo que no alcanzó (diseño T2 §2.3).

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§1.9, §2.6, §4 DT2-2, DT2-4 a DT2-11 y DT2-16, §9 respuestas 2 a 6, §11).
"""

import logging
import os
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg

# Un comando importa aquí a otros, como `cola` importa a los barridos:
# `AGENTS.md` prohíbe que alguien de DEBAJO importe `comandos/`, no que un
# conductor reutilice lo que otro ya hace. `cola` aporta el encolado, la
# pasada y el cierre de huérfanos; `taxonomias`, la carga de las ocho;
# `avisos_de_corrida`, las claves de los avisos y `aviso.txt`;
# `proyeccion_de_corrida`, la proyección, los recomputos y las filas vigentes
# que cuenta la puerta; `fuentes_de_corrida`, las fuentes y lo que sabe de
# cada una; `lecturas_de_corrida`, las lecturas que comparte con la proyección.
from boe_agent.comandos import avisos_de_corrida, cola, proyeccion_de_corrida, taxonomias
from boe_agent.comandos.avisos_de_corrida import Aviso
from boe_agent.comandos.fuentes_de_corrida import BDNS, FUENTES, POR_NOMBRE
from boe_agent.comandos.lecturas_de_corrida import (
    leer,
    motivo,
    reloj_de_la_base,
    sin_proyectar_antes,
    tocadas,
)
from boe_agent.db import (
    cerrojo,
    concesiones_versionadas,
    contratos,
    corridas,
    migraciones,
    volcados,
)
from boe_agent.db import cola as db_cola
from boe_agent.db import entidades as db_entidades
from boe_agent.db.conexion import VARIABLE_DSN, conectar
from boe_agent.dominio.calendario import hoy_en_madrid
from boe_agent.dominio.errores import CorridaEnCurso, ParadaDura
from boe_agent.dominio.tipo_entidad import organismos_fuera
from boe_agent.red.cliente import PARADA_POR_BLOQUEO, PARADA_POR_TOPE, Cliente

#: `tuberia.paso` (uno por paso, con sus segundos y sus cuentas) y `tuberia.fin`
#: (el resultado). Ninguno lleva el texto de un aviso.
log = logging.getLogger("boe_agent.comandos.tuberia")  # no `__name__`: bajo `python -m` vale `__main__`

#: El commit del que salió la imagen; va a `corrida.imagen`.
VARIABLE_IMAGEN = "BOE_TUBERIA_IMAGEN"

#: El directorio de la corrida en la máquina: el aviso, las copias y el volcado.
VARIABLE_DATOS = "BOE_TUBERIA_DATOS"

#: El administrador de la copia local de la demo (5434), en su base `postgres`.
VARIABLE_COPIA = "BOE_TUBERIA_DSN_COPIA"

#: El fichero de `VARIABLE_DATOS` que el envoltorio publica como notificación.
FICHERO_AVISO = "aviso.txt"

#: El directorio de `VARIABLE_DATOS` con las copias de seguridad de 5433.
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

#: La línea del informe cuando 5434 no contesta (diseño T2 §9, respuesta 5):
#: el dueño la para a propósito, y por eso no es un aviso.
LINEA_SIN_COPIA_LOCAL = "copia local: 5434 no contesta; se publica sólo el volcado"

#: Los resultados que dejan publicar: la puerta pasó (diseño T2 §2.6, paso 10).
_PUBLICAN = frozenset({corridas.AL_DIA, corridas.INCOMPLETA})

#: Los días que el re-barrido diario de BDNS vuelve a pedir, ayer incluido
#: (diseño T1 §2.3): BDNS registra concesiones con meses de retraso.
DIAS_DEL_REBARRIDO = 120

#: Los días seguidos `fallido` o `dead_letter` que paran una fuente en la
#: corrida (diseño T2 §9, respuesta 3).
PARAR_TRAS_FALLIDOS = 3

#: Por qué una fuente no corrió (`corrida_fuente.omitida`).
OMITIDA_POR_BLOQUEO = "bloqueo de hoy"
OMITIDA_POR_COLA_VACIA = "cola vacía"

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
    f"  (sin argumentos; lee {VARIABLE_DSN}, {VARIABLE_IMAGEN}, {VARIABLE_DATOS} y "
    f"{VARIABLE_COPIA}, no aplica migraciones y sale a la red: BDNS y BOE)"
)


@dataclass(frozen=True)
class Configuracion:
    """Lo que la corrida lee del entorno: el commit de la imagen, el directorio
    de datos, el DSN de 5433, el de la copia local y la máquina (`mac` en T2;
    T3 dice cómo la fija AWS). Los dos DSN no salen en su `repr`: llevan la
    clave."""

    imagen: str
    datos: Path
    dsn: str = field(repr=False)
    dsn_copia: str = field(repr=False)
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
    negativa de salida 2 como las otras. El valor de un DSN no se repite en el
    texto."""
    for variable in (VARIABLE_DSN, VARIABLE_IMAGEN, VARIABLE_DATOS, VARIABLE_COPIA):
        if not entorno.get(variable, "").strip():
            raise ConfiguracionIncompleta(f"{variable} no está definida o está vacía")
    datos = Path(entorno[VARIABLE_DATOS])
    if not datos.is_dir():
        raise ConfiguracionIncompleta(f"{VARIABLE_DATOS}={datos} no es un directorio que exista")
    return Configuracion(
        imagen=entorno[VARIABLE_IMAGEN].strip(),
        datos=datos,
        dsn=entorno[VARIABLE_DSN].strip(),
        dsn_copia=entorno[VARIABLE_COPIA].strip(),
    )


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
    su resultado, sus avisos ordenados por clave, si sustituyó `boe_demo.dump`
    y si falló la reparación de la copia local o la publicación."""

    corrida_id: int | None
    resultado: str
    avisos: tuple[Aviso, ...]
    publicada: bool = False
    fallo_en_la_demo: bool = False

    @property
    def salida(self) -> int:
        """0 para `al_dia` sin fallo en la demo, 2 para `rechazada`, 1 para lo
        demás: un fallo en la demo deja 1 aunque la corrida quede `al_dia`."""
        if self.resultado == corridas.RECHAZADA:
            return 2
        if self.resultado == corridas.AL_DIA and not self.fallo_en_la_demo:
            return 0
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

    def fila(self) -> corridas.CorridaFuente:
        """La `CorridaFuente` de lo que la fuente hizo hasta ahora. No toca la
        base.

        Por qué un método: la copia campo a campo está en un solo sitio, junto
        a los campos que copia, y `_Fuente` sigue mudable durante la corrida."""
        return corridas.CorridaFuente(
            fuente=self.nombre,
            desde=None if self.desde is None else self.desde.isoformat(),
            hasta=None if self.hasta is None else self.hasta.isoformat(),
            omitida=self.omitida,
            pasadas=self.pasadas,
            peticiones=self.peticiones,
            parada=self.parada,
            dia_parado=self.dia_parado,
            dias_cerrados=self.dias_cerrados,
            dias_hechos=self.dias_hechos,
            dias_repaginados=self.dias_repaginados,
            parada_dura=self.parada_dura,
            corte_de_proyeccion=self.corte,
            proyeccion_terminada=self.proyeccion_terminada,
            sin_proyectar=tuple(sorted(self.sin_proyectar)),
        )


@dataclass(frozen=True)
class _Profunda:
    """El rango de la pasada profunda semanal de BDNS y si tenía días abiertos
    al planear (entonces se reanuda sin re-armarlo, DT2-16)."""

    desde: date
    hasta: date
    abierta: bool


@dataclass(frozen=True)
class _Semanal:
    """Lo que dejó la fase semanal: si tocaba, el rango de la pasada profunda
    (`None` si no toca o BDNS no llega tan atrás), si se reabrieron los
    temporales de las dos fuentes, si cargaron las taxonomías y, si no, la
    clase de su fallo."""

    debida: bool
    profunda: _Profunda | None = None
    reabiertas_todas: bool = True
    taxonomias_cargadas: bool = False
    fallo_de_taxonomias: str | None = None


@dataclass
class _Corrida:
    """Lo que la corrida lleva de una fase a la siguiente: su principio en el
    reloj de la base, `hoy` en Madrid, el estado de cada fuente, los segundos
    de cada paso, las cuentas que van a `corrida.cuentas`, el fichero de la
    copia de seguridad, la clase del fallo de la reparación y las líneas del
    informe que no son de una fuente ni un aviso."""

    empezada_en: datetime
    hoy: date
    fuentes: dict[str, _Fuente] = field(
        default_factory=lambda: {nombre: _Fuente(nombre) for nombre in FUENTES})
    segundos: dict[str, float] = field(default_factory=dict)
    cuentas: dict[str, object] = field(default_factory=dict)
    copia_de_seguridad: str | None = None
    fallo_de_reparacion: str | None = None
    lineas: list[str] = field(default_factory=list)

    @property
    def ayer(self) -> date:
        """El último día que la corrida encola y reclama."""
        return self.hoy - timedelta(days=1)

    @property
    def bdns(self) -> _Fuente:
        """El estado de BDNS, la fuente con fase semanal y pasada profunda."""
        return self.fuentes[BDNS.nombre]


def _sin_cerrar(conn: psycopg.Connection, fuente: str) -> list[db_cola.FilaAbierta]:
    """Las filas de `fuente` que no están `hecho`. Deshace la lectura. No sale
    a la red."""
    return leer(conn, lambda: db_cola.sin_cerrar(conn, fuente=fuente))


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
    """Emite `tuberia.paso` con los segundos desde `empieza` y los apunta en
    `segundos`, que va a `corrida.cuentas`. `cuentas` son números, días o
    nombres de clase."""
    _apuntar_paso(segundos, paso, fuente, round(time.monotonic() - empieza, 3), **cuentas)


def _apuntar_paso(segundos: dict[str, float], paso: str, fuente: str | None,
                  transcurrido: float, **cuentas: object) -> None:
    """Emite `tuberia.paso` con `transcurrido` segundos y los apunta en
    `segundos`."""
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
    fila = leer(conn, lambda: conn.execute("SELECT to_regclass('public.corrida')").fetchone())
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


def _planear(conn: psycopg.Connection, fuente: _Fuente, *, hoy: date, ayer: date,
             bloqueadas: frozenset[str]) -> None:
    """Decide la ventana de `fuente` y encola lo que haga falta (diseño T2
    §2.6, paso 5):

    - una fuente que una corrida de `hoy` paró por un bloqueo, o cuya cola
      está vacía, se omite (DT2-6, DT2-7);
    - los días nuevos, del siguiente al más nuevo encolado hasta `ayer`, se
      encolan;
    - una fuente con re-barrido diario (BDNS) re-arma
      `[max(ayer - 119, primera), ayer]` (diseño T2 §11, punto 3);
    - la ventana acaba en `ayer` y empieza en lo más antiguo de: el primer día
      nuevo, el inicio del re-barrido y, para una fuente sin él (el BOE), su
      día abierto más antiguo que no está en `dead_letter`. Un BOE sin ninguno
      de los tres no tiene nada que reclamar: sin ventana y sin omitir.

    Transacción: las lecturas se deshacen; `encolar` y `rebarrer` confirman la
    suya. No sale a la red."""
    nombre = fuente.nombre
    if nombre in bloqueadas:
        fuente.omitida = OMITIDA_POR_BLOQUEO
        return
    extremos = leer(conn, lambda: db_cola.extremos(conn, fuente=nombre))
    if extremos is None:
        fuente.omitida = OMITIDA_POR_COLA_VACIA
        return
    primera, ultima = (date.fromisoformat(dia) for dia in extremos)
    fuente.primera = primera
    inicios: list[date] = []
    if ultima < ayer:
        cola.encolar(conn, fuente=nombre, desde=ultima + timedelta(days=1), hasta=ayer, hoy=hoy)
        inicios.append(ultima + timedelta(days=1))
    if POR_NOMBRE[nombre].rebarrido_diario:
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
    (diseño T2 §4, DT2-16). Una reapertura semanal dentro del rango tampoco debe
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
    se paró por un bloqueo, BDNS queda bloqueada para la corrida (diseño T2
    §11, punto 6).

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


def _paradas_antes(conn: psycopg.Connection, nombre: str, n: int) -> list[str | None]:
    """El `dia_parado` de las `n` filas anteriores de `nombre`, la más nueva
    primero. Deshace la lectura. No sale a la red."""
    return leer(conn, lambda: corridas.paradas_recientes(conn, fuente=nombre, n=n))


def _plegar_proyeccion(fuente: _Fuente, hecha: proyeccion_de_corrida.Proyeccion) -> None:
    """Pliega en `fuente` lo que dejó su proyección. No toca la base."""
    fuente.corte = hecha.corte
    fuente.proyeccion_terminada = hecha.terminada
    fuente.sin_proyectar = dict(hecha.sin_proyectar)
    fuente.cerradas_a_proposito = hecha.cerradas
    if hecha.parada_dura is not None:
        fuente.parada_dura = hecha.parada_dura
    if hecha.paso_fallido is not None:
        fuente.pasos_fallidos.append(hecha.paso_fallido)


def _plegar_recomputo(fuente: _Fuente, recomputo: proyeccion_de_corrida.Recomputo) -> None:
    """Pliega en `fuente` lo que dejaron sus recomputos. No toca la base."""
    fuente.incoherentes = recomputo.incoherentes
    if recomputo.parada_dura is not None:
        fuente.parada_dura = recomputo.parada_dura
    if recomputo.paso_fallido is not None:
        fuente.pasos_fallidos.append(recomputo.paso_fallido)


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
            fallo_de_taxonomias: str | None, fallo_de_reparacion: str | None,
            menguadas: list[str]) -> tuple[Aviso, ...]:
    """Los avisos de la corrida, ordenados por clave (diseño T2 §2.6, la tabla
    de avisos, y §11, puntos 7 y 31). Lee la base y deshace cada lectura; las
    claves y cuáles son nuevas las decide `avisos_de_corrida`. Un fallo de la
    reparación es siempre nuevo (`avisos_de_corrida.con_nuevos`).

    Una fuente cuyo recomputo de órganos o convocantes no corrió repite los
    incoherentes de la corrida anterior, que no son nuevos: sin eso un aviso
    desaparecería un día y volvería al siguiente como nuevo. No sale a la
    red."""
    anteriores = leer(conn, lambda: corridas.avisos_anteriores(conn))
    cuarentenas = avisos_de_corrida.cuarentenas_bdns(leer(
        conn, lambda: concesiones_versionadas.causas_abiertas(conn, desde=empezada_en)))
    cuarentenas.update(avisos_de_corrida.cuarentenas_boe(leer(
        conn, lambda: contratos.causas_abiertas(conn, desde=empezada_en))))
    otras = avisos_de_corrida.q_sin_clasificar(
        leer(conn, lambda: db_entidades.organismos_q_sin_clasificar(conn)), organismos_fuera())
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
    return _con_la_reparacion(avisos_de_corrida.componer(cuarentenas, otras, anteriores),
                              fallo_de_reparacion)


def _con_la_reparacion(avisos: tuple[Aviso, ...],
                       fallo_de_reparacion: str | None) -> tuple[Aviso, ...]:
    """`avisos` con `reparacion:<Clase>` como nuevo si la reparación falló. No
    toca la base."""
    if fallo_de_reparacion is None:
        return avisos
    return avisos_de_corrida.con_nuevos(avisos, [avisos_de_corrida.reparacion(fallo_de_reparacion)])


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


def _comprobar_esquema(conn: psycopg.Connection,
                       corrida: _Corrida) -> migraciones.EstadoDelEsquema:
    """Compara las migraciones de la base con las del código (diseño T2 §2.6,
    paso 2) y apunta el paso `esquema` con lo que las separa. Devuelve el
    estado; tres tuplas vacías dejan seguir.

    Transacción: la de `migraciones.estado`, que no escribe. No sale a la red."""
    empieza = time.monotonic()
    esquema = migraciones.estado(conn, migraciones.DIRECTORIO_POR_DEFECTO)
    _paso(corrida.segundos, "esquema", None, empieza, pendientes=len(esquema.pendientes),
          sobrantes=len(esquema.sobrantes), alteradas=len(esquema.alteradas))
    return esquema


def _copia_contesta(dsn_copia: str) -> bool:
    """Si se abre una conexión a `dsn_copia`: la abre y la cierra. Un
    `OperationalError` quiere decir que 5434 no contesta.

    Por qué sólo esa clase: es la de un servidor parado o inalcanzable; otra
    (un DSN mal escrito) es un fallo de quien llama, no una copia apagada."""
    try:
        with conectar(dsn_copia):
            pass
    except psycopg.OperationalError:
        return False
    return True


def _reparar_la_copia(corrida: _Corrida, dsn_copia: str, *, base: str) -> None:
    """Deshace en la copia local lo que dejó un cambio parado a medias, si 5434
    contesta (diseño T2 §11, punto 31). Cada cosa deshecha es una línea del
    informe; un fallo deja su clase en `corrida.fallo_de_reparacion` y la
    corrida sigue: el trabajo de 5433 no depende de la copia.

    Por qué en cada corrida y no sólo en la que publica: una corrida que no
    pasa la puerta no restaura nada, y la demo no puede quedarse sin base hasta
    la próxima que pase. Sin 5434 no hace nada; el paso 12 lo dice si llega.

    Transacción: ninguna en la conexión de la corrida. Sale a la red: a 5434."""
    empieza = time.monotonic()
    try:
        if not _copia_contesta(dsn_copia):
            return
        deshecho = volcados.reparar(dsn_copia, base=base)
    except Exception as exc:
        corrida.fallo_de_reparacion = type(exc).__name__
        _paso(corrida.segundos, "reparacion", None, empieza, deshechos=None)
        return
    corrida.lineas.extend(f"copia local reparada: {linea}" for linea in deshecho)
    _paso(corrida.segundos, "reparacion", None, empieza, deshechos=len(deshecho))


def _instante(empezada_en: datetime) -> str:
    """`empezada_en` en UTC como `AAAAMMDDTHHMMSSZ`, el de `volcados.PATRON_DE_COPIA`."""
    return empezada_en.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _copiar_la_base(corrida: _Corrida, configuracion: Configuracion,
                    herramientas: volcados.Herramientas) -> str | None:
    """Vuelca 5433 entera y con sus privilegios en
    `copias/boe-5433-<instante>.dump`, ya leída entera, y rota las copias
    (diseño T2 §2.6, paso 3, F10). Deja el nombre del fichero en
    `corrida.copia_de_seguridad` y devuelve `None`, o la clase del fallo.

    Por qué antes de cobrar los huérfanos: una corrida cuya copia falló no
    escribe nada salvo su fila, así que no cobra un intento a nadie.

    Subprocesos: `pg_dump` y `pg_restore -f /dev/null`. No toca la conexión de
    la corrida ni sale a otra red."""
    empieza = time.monotonic()
    copias = configuracion.datos / DIRECTORIO_DE_COPIAS
    destino = copias / f"boe-5433-{_instante(corrida.empezada_en)}.dump"
    try:
        copias.mkdir(exist_ok=True)
        volcado = volcados.volcar(configuracion.dsn, destino, herramientas=herramientas)
        volcados.rotar(copias)
    except Exception as exc:
        _paso(corrida.segundos, "copia", None, empieza, octetos=None)
        return type(exc).__name__
    corrida.copia_de_seguridad = destino.name
    _paso(corrida.segundos, "copia", None, empieza, octetos=volcado.octetos)
    return None


def _registrar_sin_copia(conn: psycopg.Connection, corrida: _Corrida,
                         configuracion: Configuracion, clase: str) -> Informe:
    """Escribe la fila `fallida` de una corrida cuya copia de seguridad falló:
    sin filas de fuente, sin `copia_de_seguridad` y con el aviso
    `copia:<Clase>` (más el de la reparación si también falló).

    Transacción: la lectura de los avisos anteriores se deshace; `registrar`
    confirma la suya. No sale a la red."""
    anteriores = leer(conn, lambda: corridas.avisos_anteriores(conn))
    avisos = avisos_de_corrida.componer({}, {avisos_de_corrida.copia(clase)}, anteriores)
    return _registrar(conn, corrida, configuracion, semanal=False, resultado=corridas.FALLIDA,
                      avisos=_con_la_reparacion(avisos, corrida.fallo_de_reparacion), fuentes=())


def _cobrar_huerfanas(conn: psycopg.Connection, corrida: _Corrida) -> None:
    """Cobra un intento a cada día que un proceso muerto dejó `en_curso`, en
    las dos fuentes (diseño T2 §2.6, paso 4). Un fallo es paso fallido
    `huerfanas` de su fuente.

    Transacción: `cerrar_huerfanas` confirma la suya por fuente; un fallo se
    deshace. No sale a la red."""
    huerfanas: dict[str, list[str]] = {}
    for nombre in FUENTES:
        empieza = time.monotonic()
        try:
            huerfanas[nombre] = list(cola.cerrar_huerfanas(conn, fuente=nombre))
        except Exception as exc:
            _fallar(conn, corrida.fuentes[nombre], "huerfanas", exc)
            huerfanas[nombre] = []
        _paso(corrida.segundos, "huerfanas", nombre, empieza, dias=len(huerfanas[nombre]))
    corrida.cuentas["huerfanas"] = huerfanas


def _planear_fuentes(conn: psycopg.Connection, corrida: _Corrida) -> None:
    """Planea la ventana de cada fuente con `_planear` (diseño T2 §2.6, paso
    5), sabiendo cuáles bloqueó hoy otra corrida. Un fallo es paso fallido
    `plan` de su fuente.

    Transacción: las lecturas se deshacen; `encolar` y `rebarrer` confirman la
    suya, y un fallo se deshace. No sale a la red."""
    bloqueadas = leer(conn, lambda: corridas.bloqueadas_hoy(conn, hoy=corrida.hoy))
    for nombre in FUENTES:
        empieza = time.monotonic()
        try:
            _planear(conn, corrida.fuentes[nombre], hoy=corrida.hoy, ayer=corrida.ayer,
                     bloqueadas=bloqueadas)
        except Exception as exc:
            _fallar(conn, corrida.fuentes[nombre], "plan", exc)
        _paso(corrida.segundos, "plan", nombre, empieza, omitida=corrida.fuentes[nombre].omitida)


def _fase_semanal(
    conn: psycopg.Connection,
    corrida: _Corrida,
    fabrica: Callable[[str], Cliente],
    cargar_taxonomias: Callable[[psycopg.Connection, Cliente], object],
) -> _Semanal:
    """Corre la fase semanal cuando ninguna corrida la acabó desde el domingo
    más reciente (diseño T2 §2.6, paso 6): mira antes el rango de la pasada
    profunda, reabre los temporales de las dos fuentes y carga las
    taxonomías, salvo con una BDNS que hoy ya bloqueó. Una reapertura que
    falla es paso fallido `reapertura` de su fuente.

    Transacción: las lecturas se deshacen; `reabrir_temporales` y `cargar`
    confirman la suya, y un fallo se deshace. Sale a la red: BDNS, para las
    taxonomías."""
    debida = not leer(
        conn, lambda: corridas.semanal_hecha_desde(conn, domingo=domingo_de(corrida.hoy))
    )
    if not debida:
        return _Semanal(debida=False)
    bdns = corrida.bdns
    profunda = _rango_profundo(conn, bdns, corrida.ayer)
    empieza = time.monotonic()
    reabiertas_todas = True
    reapertura: dict[str, dict[str, list[str]]] = {}
    for nombre in FUENTES:
        try:
            hecha = cola.reabrir_temporales(conn, fuente=nombre)
        except Exception as exc:
            _fallar(conn, corrida.fuentes[nombre], "reapertura", exc)
            reabiertas_todas = False
            continue
        reapertura[nombre] = {"reabiertas": [v for v, _ in hecha.reabiertas],
                              "se_quedan": [v for v, _ in hecha.se_quedan]}
    corrida.cuentas["reapertura"] = reapertura
    peticiones = 0
    fallo_de_taxonomias: str | None = None
    taxonomias_cargadas = False
    # Una BDNS que hoy ya bloqueó no recibe ni la petición de las
    # taxonomías (DT2-6); la semanal queda para la corrida siguiente.
    if bdns.omitida != OMITIDA_POR_BLOQUEO:
        fallo_de_taxonomias, peticiones = _cargar_las_taxonomias(
            conn, bdns, fabrica, cargar_taxonomias
        )
        taxonomias_cargadas = fallo_de_taxonomias is None
    corrida.cuentas["taxonomias"] = {"cargadas": taxonomias_cargadas, "peticiones": peticiones}
    _paso(corrida.segundos, "semanal", None, empieza,
          reabiertas=sum(len(r["reabiertas"]) for r in reapertura.values()),
          taxonomias_cargadas=taxonomias_cargadas, fallo=fallo_de_taxonomias)
    return _Semanal(True, profunda, reabiertas_todas, taxonomias_cargadas, fallo_de_taxonomias)


def _llenar_fuentes(conn: psycopg.Connection, corrida: _Corrida,
                    fabrica: Callable[[str], Cliente]) -> None:
    """Llena L0 de cada fuente con algo que reclamar, sobre su ventana, BDNS y
    luego el BOE (diseño T2 §2.6, paso 7). Una fuente parada no frena a la
    otra.

    Transacción: las de `procesar`. Sale a la red: BDNS y BOE."""
    for nombre in FUENTES:
        fuente = corrida.fuentes[nombre]
        if fuente.llena:
            assert fuente.desde is not None and fuente.hasta is not None
            empieza = time.monotonic()
            _llenar(conn, fuente, fabrica, fuente.desde, fuente.hasta)
            _paso(corrida.segundos, "llenado", nombre, empieza, pasadas=fuente.pasadas,
                  peticiones=fuente.peticiones, dias_cerrados=fuente.dias_cerrados,
                  dias_hechos=fuente.dias_hechos, parada=fuente.parada,
                  parada_dura=fuente.parada_dura)


def _pasada_profunda(conn: psycopg.Connection, corrida: _Corrida, semanal: _Semanal,
                     fabrica: Callable[[str], Cliente]) -> bool:
    """La pasada profunda semanal de BDNS sobre su rango (diseño T2 §2.6, paso
    7, y DT2-16): re-arma el rango si al planear no tenía días abiertos y lo
    llena. Devuelve si llegó a llenarlo. Un re-armado que falla es paso
    fallido `profunda` de BDNS.

    Transacción: `rebarrer` y `procesar` confirman la suya; un fallo se
    deshace. Sale a la red: BDNS."""
    profunda = semanal.profunda
    if profunda is None:
        return False
    bdns = corrida.bdns
    llenada = False
    # Sólo si BDNS llenó sus días recientes sin tropiezo (diseño T2 §11,
    # punto 14) y las taxonomías cargaron (punto 16): con ellas falladas
    # la semanal vuelve mañana, y un rango re-armado cada día volvería a
    # pedir dos años cada día.
    if semanal.taxonomias_cargadas and bdns.sin_tropiezos:
        empieza = time.monotonic()
        if not profunda.abierta:
            try:
                cola.rebarrer(conn, fuente=bdns.nombre, desde=profunda.desde,
                              hasta=profunda.hasta, hoy=corrida.hoy)
            except Exception as exc:
                _fallar(conn, bdns, "profunda", exc)
        if bdns.sin_tropiezos:
            _llenar(conn, bdns, fabrica, profunda.desde, profunda.hasta)
            llenada = True
        _paso(corrida.segundos, "profunda", bdns.nombre, empieza, pasadas=bdns.pasadas,
              parada=bdns.parada, parada_dura=bdns.parada_dura)
    corrida.cuentas["profunda"] = {"desde": profunda.desde.isoformat(),
                                   "hasta": profunda.hasta.isoformat(),
                                   "rearmada": llenada and not profunda.abierta,
                                   "corrida": llenada}
    return llenada


def _semanal_hecha(conn: psycopg.Connection, bdns: _Fuente, semanal: _Semanal,
                   profunda_corrida: bool) -> bool:
    """Si la corrida acabó la semanal (`corrida.semanal`): el plan de BDNS no
    falló, se reabrió todo, cargaron las taxonomías y la pasada profunda, si
    tocaba, corrió y no deja días abiertos en su rango.

    Por qué un plan de BDNS fallido la deja sin hacer: puede dejar `primera`
    sin leer (si falló `extremos`) y la pasada profunda sin rango; si falló
    después, en `encolar` o `rebarrer`, tampoco se da por hecha. La semanal se
    repite al día siguiente, que cuesta menos que saltarse la de la semana.

    Transacción: la lectura de la cola se deshace. No sale a la red."""
    profunda = semanal.profunda
    return (
        not any(paso == "plan" for paso, _ in bdns.pasos_fallidos)
        and semanal.reabiertas_todas
        and semanal.taxonomias_cargadas
        and (profunda is None or (
            profunda_corrida and not _hay_abiertas(conn, bdns.nombre, profunda.desde,
                                                   profunda.hasta)
        ))
    )


def _contar_repaginados(conn: psycopg.Connection, corrida: _Corrida) -> None:
    """Apunta en BDNS, si corrió, cuántas ventanas de su L0 guardaron algo en
    esta corrida (`corrida_fuente.dias_repaginados`).

    Transacción: la lectura se deshace. No sale a la red."""
    bdns = corrida.bdns
    if bdns.omitida is None:
        bdns.dias_repaginados = len(tocadas(conn, BDNS, corrida.empezada_en))


def _proyectar_fuentes(conn: psycopg.Connection, corrida: _Corrida) -> None:
    """Proyecta cada fuente que corrió sin parada dura y pliega en ella lo que
    dejó (diseño T2 §2.6, paso 8). Una que no proyecta arrastra los días que
    la fila anterior dejó por proyectar.

    Transacción: cada día confirma la suya; las lecturas se deshacen. No sale
    a la red."""
    de_la_proyeccion: dict[str, dict[str, int]] = {}
    for nombre in FUENTES:
        fuente = corrida.fuentes[nombre]
        if fuente.omitida is not None or fuente.parada_dura is not None:
            fuente.sin_proyectar = dict.fromkeys(
                sin_proyectar_antes(conn, nombre),
                proyeccion_de_corrida.MOTIVO_SIN_PROYECCION)
            continue
        empieza = time.monotonic()
        proyectada = proyeccion_de_corrida.proyectar_fuente(
            conn, nombre, empezada_en=corrida.empezada_en)
        _plegar_proyeccion(fuente, proyectada)
        de_la_proyeccion[nombre] = dict(proyectada.cuentas)
        _paso(corrida.segundos, "proyeccion", nombre, empieza,
              dias=proyectada.cuentas.get("ventanas", 0),
              sin_proyectar=len(proyectada.sin_proyectar),
              terminada=proyectada.terminada, parada_dura=proyectada.parada_dura)
    corrida.cuentas["proyeccion"] = de_la_proyeccion


def _recomputar_fuentes(conn: psycopg.Connection, corrida: _Corrida) -> None:
    """Recomputa las dimensiones de cada fuente cuya proyección llegó a su
    último día y pliega en ella lo que dejaron (diseño T2 §2.6, paso 9).

    Transacción: cada recomputo confirma la suya; un fallo se deshace. No
    sale a la red."""
    recomputos: dict[str, dict[str, dict[str, int]]] = {}
    for nombre in FUENTES:
        if corrida.fuentes[nombre].proyeccion_terminada:
            recomputo = proyeccion_de_corrida.recomputar_fuente(conn, nombre)
            _plegar_recomputo(corrida.fuentes[nombre], recomputo)
            recomputos[nombre] = {paso: dict(c) for paso, c in recomputo.cuentas.items()}
            for paso, transcurrido in recomputo.segundos.items():
                _apuntar_paso(corrida.segundos, paso, nombre, transcurrido)
    corrida.cuentas["recomputo"] = recomputos


def _pasar_la_puerta(conn: psycopg.Connection, corrida: _Corrida,
                     vigentes_antes: dict[str, int], *, semanal_debida: bool,
                     semanal: bool) -> tuple[str, list[str]]:
    """Cuenta las filas vigentes de cada libro, compara con `vigentes_antes`
    menos lo que las proyecciones cerraron a propósito y decide el resultado
    con `_resultado` (diseño T2 §2.6, paso 10). Devuelve el resultado y los
    libros menguados.

    Transacción: las lecturas se deshacen. No sale a la red."""
    vigentes_despues = proyeccion_de_corrida.vigentes(conn)
    cerradas = {n: corrida.fuentes[n].cerradas_a_proposito for n in FUENTES}
    menguadas = proyeccion_de_corrida.menguadas(cerradas, vigentes_antes, vigentes_despues)
    corrida.cuentas["vigentes"] = {
        "antes": vigentes_antes,
        "despues": vigentes_despues,
        "cerradas_a_proposito": cerradas,
    }
    resultado = _resultado(conn, corrida.fuentes, semanal_debida=semanal_debida,
                           semanal=semanal, menguadas=menguadas)
    return resultado, menguadas


def _registrar(conn: psycopg.Connection, corrida: _Corrida, configuracion: Configuracion, *,
               semanal: bool, resultado: str, avisos: tuple[Aviso, ...],
               fuentes: Iterable[_Fuente]) -> Informe:
    """Escribe la fila de la corrida y una por cada una de `fuentes` con
    `corridas.registrar` (diseño T2 §2.6, paso 11) y devuelve el `Informe`.

    Transacción: la de `registrar`, que confirma. No sale a la red."""
    corrida.cuentas["segundos"] = corrida.segundos
    fila = corridas.Corrida(
        maquina=configuracion.maquina,
        imagen=configuracion.imagen,
        empezada_en=corrida.empezada_en,
        hoy=corrida.hoy,
        semanal=semanal,
        resultado=resultado,
        copia_de_seguridad=corrida.copia_de_seguridad,
        avisos=tuple(a.clave for a in avisos),
        cuentas=corrida.cuentas,
    )
    corrida_id = corridas.registrar(conn, fila, [fuente.fila() for fuente in fuentes])
    return Informe(corrida_id, resultado, avisos,
                   fallo_en_la_demo=corrida.fallo_de_reparacion is not None)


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


def _publicar(conn: psycopg.Connection, corrida: _Corrida, configuracion: Configuracion,
              informe: Informe, *, herramientas: volcados.Herramientas, base: str) -> Informe:
    """Publica la corrida cuando la puerta pasó (diseño T2 §2.6, paso 12, y
    §9, respuesta 5): vuelca 5433 sin `chunk` y sin privilegios en
    `boe_demo.dump.nuevo`; si 5434 contesta, rehace la copia local y escribe su
    `publicacion`, y si no, lo dice una línea del informe; luego renombra el
    volcado sobre `boe_demo.dump` y escribe la `publicacion` del volcado.
    Devuelve el `Informe` con `publicada`.

    Un fallo deja `boe_demo.dump` y la copia de antes, borra el `.nuevo` y es
    el aviso nuevo `publicacion:<destino>:<Clase>` con la salida 1 (§11, punto
    27): no va a `corrida.avisos`, que ya está escrita. Las dos excepciones
    son los fallos al escribir una fila de `publicacion` tras su cambio: el de
    la fila de la copia local llega con la copia ya cambiada (y el volcado sin
    publicar), y el de la fila del volcado, con el volcado ya renombrado; en
    los dos el aviso dice que falta la fila.

    Subprocesos: `pg_dump` y `pg_restore`. Transacción: `registrar_publicacion`
    confirma la suya. Sale a la red: a 5434."""
    if informe.resultado not in _PUBLICAN:
        return informe
    assert informe.corrida_id is not None  # `registrar` devuelve siempre su id
    empieza = time.monotonic()
    nuevo = configuracion.datos / FICHERO_VOLCADO_NUEVO
    destino = corridas.DESTINO_VOLCADO
    octetos: int | None = None
    copia_local = publicada = False
    fallo: str | None = None
    try:
        volcado = volcados.volcar(configuracion.dsn, nuevo, excluir=EXCLUIDAS_DEL_VOLCADO,
                                  sin_privilegios=True, herramientas=herramientas)
        octetos = volcado.octetos
        destino = corridas.DESTINO_COPIA_LOCAL
        if _copia_contesta(configuracion.dsn_copia):
            _rehacer_la_copia(conn, configuracion.dsn_copia, nuevo, base=base,
                              herramientas=herramientas)
            corridas.registrar_publicacion(conn, corrida_id=informe.corrida_id, destino=destino,
                                           sha256=volcado.sha256, octetos=volcado.octetos)
            copia_local = True
        else:
            corrida.lineas.append(LINEA_SIN_COPIA_LOCAL)
        destino = corridas.DESTINO_VOLCADO
        os.replace(nuevo, configuracion.datos / FICHERO_VOLCADO)
        publicada = True
        corridas.registrar_publicacion(conn, corrida_id=informe.corrida_id, destino=destino,
                                       sha256=volcado.sha256, octetos=volcado.octetos)
    except Exception as exc:
        fallo = avisos_de_corrida.publicacion(destino, type(exc).__name__)
    finally:
        nuevo.unlink(missing_ok=True)
    _paso(corrida.segundos, "publicacion", None, empieza, octetos=octetos,
          copia_local=copia_local)
    if fallo is None:
        return replace(informe, publicada=True)
    return replace(informe, avisos=avisos_de_corrida.con_nuevos(informe.avisos, [fallo]),
                   publicada=publicada, fallo_en_la_demo=True)


def correr(
    conn: psycopg.Connection,
    *,
    configuracion: Configuracion,
    ahora: datetime | None = None,
    fabrica: Callable[[str], Cliente] = cliente_de_corrida,
    cargar_taxonomias: Callable[[psycopg.Connection, Cliente], object] = taxonomias.cargar_todas,
    herramientas: volcados.Herramientas = volcados.EN_LA_IMAGEN,
    base_copia: str = "boe",
) -> Informe:
    """Una corrida entera sobre `conn`, que quien llama abrió con el cerrojo de
    corrida tomado y cierra él: comprueba el esquema, repara la copia local,
    hace la copia de seguridad, cobra los huérfanos, planea, corre la fase
    semanal si toca, llena L0, proyecta, recomputa, pasa la puerta, escribe la
    fila, publica, y escribe el informe y `aviso.txt`. Devuelve el `Informe`.
    Cada fase es una función con su transacción y su red.

    `ahora` sólo da `hoy` (`hoy_en_madrid`); todo instante escrito es el reloj
    de la base. `fabrica` da un cliente nuevo por pasada y por carga de
    taxonomías; `cargar_taxonomias` las carga. `herramientas` dice cómo se
    llega a `pg_dump` y `pg_restore`, y `base_copia` es el nombre de la base
    de la copia local. Las cuatro se inyectan en las pruebas.

    Transacción: cada paso confirma la suya y las lecturas se deshacen; nada
    queda abierto mientras sale a la red. Sale a la red: BDNS, BOE y 5434."""
    corrida = _Corrida(empezada_en=reloj_de_la_base(conn), hoy=hoy_en_madrid(ahora))
    esquema = _comprobar_esquema(conn, corrida)
    if any(esquema):
        informe = _rechazar(conn, configuracion, corrida.empezada_en, corrida.hoy, esquema)
        _cerrar(informe, configuracion, corrida)
        return informe
    _reparar_la_copia(corrida, configuracion.dsn_copia, base=base_copia)
    fallo_de_copia = _copiar_la_base(corrida, configuracion, herramientas)
    if fallo_de_copia is not None:
        informe = _registrar_sin_copia(conn, corrida, configuracion, fallo_de_copia)
        _cerrar(informe, configuracion, corrida)
        return informe
    vigentes_antes = proyeccion_de_corrida.vigentes(conn)
    _cobrar_huerfanas(conn, corrida)
    _planear_fuentes(conn, corrida)
    semanal = _fase_semanal(conn, corrida, fabrica, cargar_taxonomias)
    _llenar_fuentes(conn, corrida, fabrica)
    profunda_corrida = _pasada_profunda(conn, corrida, semanal, fabrica)
    semanal_hecha = _semanal_hecha(conn, corrida.bdns, semanal, profunda_corrida)
    _contar_repaginados(conn, corrida)
    _proyectar_fuentes(conn, corrida)
    _recomputar_fuentes(conn, corrida)
    resultado, menguadas = _pasar_la_puerta(conn, corrida, vigentes_antes,
                                            semanal_debida=semanal.debida, semanal=semanal_hecha)
    avisos = _avisos(conn, corrida.fuentes, empezada_en=corrida.empezada_en,
                     fallo_de_taxonomias=semanal.fallo_de_taxonomias,
                     fallo_de_reparacion=corrida.fallo_de_reparacion, menguadas=menguadas)
    informe = _registrar(conn, corrida, configuracion, semanal=semanal_hecha,
                         resultado=resultado, avisos=avisos, fuentes=corrida.fuentes.values())
    informe = _publicar(conn, corrida, configuracion, informe, herramientas=herramientas,
                        base=base_copia)
    _cerrar(informe, configuracion, corrida, fuentes=corrida.fuentes)
    return informe


def _cerrar(informe: Informe, configuracion: Configuracion, corrida: _Corrida, *,
            fuentes: dict[str, _Fuente] | None = None) -> None:
    """Imprime el informe por stdout (la cabeza, una línea por fuente, las de
    la copia local, los avisos y los días que quedan por proyectar, con su
    motivo), reescribe `aviso.txt` y emite `tuberia.fin`. No toca la base.

    Por qué `aviso.txt` se reescribe siempre, vacío incluido: el envoltorio lo
    publica tal cual, y uno viejo repetiría el aviso de otra corrida."""
    numero = "sin fila" if informe.corrida_id is None else str(informe.corrida_id)
    print(f"corrida {numero}: {informe.resultado}")
    for fuente in (fuentes or {}).values():
        print(_linea_de(fuente))
    for linea in corrida.lineas:
        print(linea)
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
        "publicada": informe.publicada,
        "avisos_nuevos": nuevos,
    }})


def _escribir_aviso(datos: Path, texto: str) -> None:
    """Reescribe `datos / FICHERO_AVISO` con `texto`. No toca la base."""
    (datos / FICHERO_AVISO).write_text(texto, encoding="utf-8")


def _correr_con_cerrojo(leida: Configuracion) -> Informe:
    """Conecta, toma el cerrojo de corrida, corre y cierra siempre la conexión."""
    conn = conectar(leida.dsn)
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
        _escribir_aviso(leida.datos, avisos_de_corrida.texto_sin_terminar(motivo(exc)))
        raise
    if informe.salida != 0:
        raise SystemExit(informe.salida)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("tuberia", _main, argumentos=sys.argv[1:])
