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
peticiones de cada cliente y escribe la fila de la corrida y una por fuente.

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
- Ni la salida ni los eventos llevan el mensaje de una excepción: sólo su
  clase.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§2.6, §4 DT2-4 a DT2-8 y DT2-16, §9 respuestas 2, 3, 4 y 6, §11).
"""

import logging
import os
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg

# Un comando importa aquí a otros dos, como `cola` importa a los barridos:
# `AGENTS.md` prohíbe que alguien de DEBAJO importe `comandos/`, no que un
# conductor reutilice lo que otro ya hace. `cola` aporta el encolado, la
# pasada y el cierre de huérfanos; `taxonomias`, la carga de las ocho.
from boe_agent.comandos import cola, taxonomias
from boe_agent.db import cerrojo, corridas, migraciones, paginas_redactadas
from boe_agent.db import cola as db_cola
from boe_agent.db.conexion import VARIABLE_DSN, conectar
from boe_agent.dominio.calendario import hoy_en_madrid
from boe_agent.dominio.errores import ParadaDura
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
class Aviso:
    """Un asunto para el dueño, por su clave estable (diseño T2 §2.6), y si es
    nuevo respecto de la corrida anterior."""

    clave: str
    nuevo: bool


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
    sumadas, la parada que acabó su llenado y los pasos que fallaron
    (`"<paso>:<Clase>"`). Se vuelve la `CorridaFuente` al final."""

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
    pasos_fallidos: list[str] = field(default_factory=list)
    dias_repaginados: int | None = None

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


def _planear(conn: psycopg.Connection, nombre: str, *, hoy: date, ayer: date,
             bloqueadas: frozenset[str]) -> _Fuente:
    """Decide la ventana de `nombre` y encola lo que haga falta (diseño T2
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
    fuente = _Fuente(nombre)
    if nombre in bloqueadas:
        fuente.omitida = OMITIDA_POR_BLOQUEO
        return fuente
    extremos = _leer(conn, lambda: db_cola.extremos(conn, fuente=nombre))
    if extremos is None:
        fuente.omitida = OMITIDA_POR_COLA_VACIA
        return fuente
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
    return fuente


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
        conn.rollback()
        fuente.pasos_fallidos.append(f"llenado:{type(exc).__name__}")
        return None
    finally:
        fuente.pasadas += 1
        fuente.peticiones += cliente.peticiones
    fuente.dias_cerrados += len(pasada.cerradas)
    fuente.dias_hechos += sum(1 for _, estado in pasada.cerradas if estado == db_cola.ESTADO_HECHO)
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


def _resultado(conn: psycopg.Connection, fuentes: dict[str, _Fuente], *,
               semanal_debida: bool, semanal: bool) -> str:
    """`parada_dura` con alguna parada dura, `fallida` con algún paso fallido,
    `al_dia` si las dos fuentes corrieron sin parada, sus ventanas no tienen
    nada `pendiente`, `fallido` ni `en_curso` y la semanal acabó si tocaba;
    `incompleta` si no. Lee la cola y deshace. No sale a la red.

    Provisional: la proyección y la puerta (diseño T2 §2.6, pasos 8 a 10) lo
    sustituyen."""
    if any(f.parada_dura for f in fuentes.values()):
        return corridas.PARADA_DURA
    if any(f.pasos_fallidos for f in fuentes.values()):
        return corridas.FALLIDA
    if semanal_debida and not semanal:
        return corridas.INCOMPLETA
    for fuente in fuentes.values():
        if not fuente.sin_tropiezos:
            return corridas.INCOMPLETA
        if (fuente.desde is not None and fuente.hasta is not None
                and _hay_abiertas(conn, fuente.nombre, fuente.desde, fuente.hasta)):
            return corridas.INCOMPLETA
    return corridas.AL_DIA


def _avisos(conn: psycopg.Connection, fuentes: dict[str, _Fuente],
            fallo_de_taxonomias: str | None) -> tuple[Aviso, ...]:
    """Los avisos de la corrida, ordenados por clave: `parada_dura`,
    `paso_fallido`, `taxonomias` y `dead_letter` (diseño T2 §2.6 y §11, punto
    7). Uno es nuevo si no estaba en los de la corrida anterior no rechazada.
    Lee la base y deshace. No sale a la red."""
    claves: set[str] = set()
    for fuente in fuentes.values():
        if fuente.parada_dura is not None:
            claves.add(f"parada_dura:{fuente.nombre}:{fuente.parada_dura}")
        claves.update(f"paso_fallido:{fuente.nombre}:{paso}" for paso in fuente.pasos_fallidos)
        claves.update(
            f"dead_letter:{fuente.nombre}:{fila.ventana}"
            for fila in _sin_cerrar(conn, fuente.nombre)
            if fila.estado == db_cola.ESTADO_DEAD_LETTER
        )
    if fallo_de_taxonomias is not None:
        claves.add(f"taxonomias:{fallo_de_taxonomias}")
    anteriores = _leer(conn, lambda: corridas.avisos_anteriores(conn))
    return tuple(Aviso(clave, clave not in anteriores) for clave in sorted(claves))


def _fila_de(conn: psycopg.Connection, fuente: _Fuente) -> corridas.CorridaFuente:
    """La `CorridaFuente` de `fuente`. Todavía no proyecta: lleva los días por
    proyectar de la fila anterior sin tocarlos. Deshace la lectura."""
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
        corte_de_proyeccion=None,
        proyeccion_terminada=False,
        sin_proyectar=_leer(conn, lambda: corridas.sin_proyectar(conn, fuente=fuente.nombre)),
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
        final = f"paso fallido: {', '.join(fuente.pasos_fallidos)}"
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
    planea, corre la fase semanal si toca, llena L0, escribe la fila y el
    informe. Devuelve el `Informe`.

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
        _cerrar(informe, fuentes=None)
        return informe

    cuentas: dict[str, object] = {}
    huerfanas: dict[str, list[str]] = {}
    for nombre in FUENTES:
        empieza = time.monotonic()
        huerfanas[nombre] = list(cola.cerrar_huerfanas(conn, fuente=nombre))
        _paso(segundos, "huerfanas", nombre, empieza, dias=len(huerfanas[nombre]))
    cuentas["huerfanas"] = huerfanas

    bloqueadas = _leer(conn, lambda: corridas.bloqueadas_hoy(conn, hoy=hoy))
    fuentes: dict[str, _Fuente] = {}
    for nombre in FUENTES:
        empieza = time.monotonic()
        fuentes[nombre] = _planear(conn, nombre, hoy=hoy, ayer=ayer, bloqueadas=bloqueadas)
        _paso(segundos, "plan", nombre, empieza, omitida=fuentes[nombre].omitida)
    bdns = fuentes["bdns"]

    semanal_debida = not _leer(
        conn, lambda: corridas.semanal_hecha_desde(conn, domingo=domingo_de(hoy))
    )
    profunda = _rango_profundo(conn, bdns, ayer) if semanal_debida else None
    taxonomias_cargadas = False
    fallo_de_taxonomias: str | None = None
    if semanal_debida:
        empieza = time.monotonic()
        reapertura: dict[str, dict[str, list[str]]] = {}
        for nombre in FUENTES:
            hecha = cola.reabrir_temporales(conn, fuente=nombre)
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
                cola.rebarrer(conn, fuente="bdns", desde=profunda.desde, hasta=profunda.hasta,
                              hoy=hoy)
            _llenar(conn, bdns, fabrica, profunda.desde, profunda.hasta)
            profunda_corrida = True
            _paso(segundos, "profunda", "bdns", empieza, pasadas=bdns.pasadas,
                  parada=bdns.parada, parada_dura=bdns.parada_dura)
        cuentas["profunda"] = {"desde": profunda.desde.isoformat(),
                               "hasta": profunda.hasta.isoformat(),
                               "rearmada": profunda_corrida and not profunda.abierta,
                               "corrida": profunda_corrida}

    semanal = (
        taxonomias_cargadas
        and (profunda is None or (
            profunda_corrida and not _hay_abiertas(conn, "bdns", profunda.desde, profunda.hasta)
        ))
    )

    if bdns.omitida is None:
        bdns.dias_repaginados = len(_leer(
            conn, lambda: paginas_redactadas.ventanas_tocadas(conn, desde=empezada_en)
        ))

    resultado = _resultado(conn, fuentes, semanal_debida=semanal_debida, semanal=semanal)
    avisos = _avisos(conn, fuentes, fallo_de_taxonomias)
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
    corrida_id = corridas.registrar(conn, corrida, [_fila_de(conn, fuentes[n]) for n in FUENTES])
    informe = Informe(corrida_id, resultado, avisos)
    _cerrar(informe, fuentes=fuentes)
    return informe


def _cerrar(informe: Informe, *, fuentes: dict[str, _Fuente] | None) -> None:
    """Imprime la cabeza del informe por stdout y emite `tuberia.fin`. No toca
    la base."""
    numero = "sin fila" if informe.corrida_id is None else str(informe.corrida_id)
    print(f"corrida {numero}: {informe.resultado}")
    for fuente in (fuentes or {}).values():
        print(_linea_de(fuente))
    log.info("tuberia.fin", extra={"campos": {
        "resultado": informe.resultado,
        "publicada": False,
        "avisos_nuevos": sum(1 for a in informe.avisos if a.nuevo),
    }})


def _main() -> None:
    """Punto de entrada contra la base de `BOE_AGENT_DSN`.

    Un argumento cualquiera enseña el uso y sale con 2; una variable que falta,
    también, antes de conectar. Toma el cerrojo de corrida (otra corrida:
    `CorridaEnCurso`, salida 3 por `registro.correr`), corre y cierra siempre
    la conexión. Sale con `Informe.salida` cuando no es 0."""
    if sys.argv[1:]:
        print(_USO, file=sys.stderr)
        raise SystemExit(2)
    try:
        leida = configuracion(os.environ)
    except ConfiguracionIncompleta as falta:
        print(f"la tubería no arranca: {falta}", file=sys.stderr)
        raise SystemExit(2) from falta
    conn = conectar()
    try:
        cerrojo.tomar(conn)
        informe = correr(conn, configuracion=leida)
    finally:
        conn.close()
    if informe.salida != 0:
        raise SystemExit(informe.salida)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("tuberia", _main, argumentos=sys.argv[1:])
