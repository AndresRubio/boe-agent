"""El conductor de la cola de trabajo: encolar un rango de días, procesarlos
uno a uno por el barrido de su fuente, volver a barrer los ya hechos y ver
cómo está un calendario.

    python -m boe_agent.comandos.cola encolar  bdns 2025-01-01 2025-01-31
    python -m boe_agent.comandos.cola procesar bdns --maximo 31
    python -m boe_agent.comandos.cola estado   bdns 2025-01-01 2025-01-31
    python -m boe_agent.comandos.cola rebarrer bdns 2025-01-01 2025-01-31

Capa `comandos/`. Es el decimosexto punto de entrada y **no añade nada al
día**: cada ventana que reclama la pasa por el barrido público de su fuente
(`barrido.barrer` o `barrido_boe.barrer` con `desde = hasta = ventana`), que
ya sondea, pagina, respeta la pausa del `Cliente` y escribe su libro. Lo que
este módulo añade es lo que el barrido no tenía: que el día fallido vuelva a
intentarse solo, con espera creciente, y que el que agota sus intentos se
quede **a la vista** en `dead_letter`. Todo lo de debajo de `barrer` no sabe
nada de la cola, y la cola no sabe nada de páginas.

Invariantes:
- Un día es `hecho` si y sólo si los motivos de salida del barrido sobre ese
  día (`motivos_de_salida` de su módulo) salen vacíos -- la misma decisión que
  pone en rojo el código de salida del barrido, no una segunda.
- Cada día reclamado acaba en un estado anotado (diseño T1 §2.3): `hecho`,
  `fallido` o `dead_letter` con la causa del libro al principio de
  `ultimo_error`, o de vuelta en `pendiente` sin gastar un intento cuando el
  cliente se paró o subió una `ParadaDura`, que además sigue subiendo.
  `KeyboardInterrupt`, `SystemExit` y un fallo de la base al deshacer, devolver
  o cerrar la fila la dejan `en_curso`, y su arrendamiento caduca.
- Una pasada acaba porque la cola no da más días, porque llegó a `maximo`,
  porque el cliente se paró o, si quien llama pide `parar_tras_fallidos`,
  porque esa cantidad de días seguidos acabó `fallido` o `dead_letter`: la
  `Pasada` dice `cortada` y los demás días no se tocan (diseño T2 §2.4). A mano
  no se pide, y la pasada sigue hasta el final.
- `cerrar_huerfanas` falla, con un intento, cada fila `en_curso` de una fuente:
  sólo lo llama quien tiene el cerrojo de corrida, bajo el que ningún proceso
  vivo es dueño de ellas.
- Se reclama **un día cada vez** y se abre **un `Cliente` por proceso** (DO1-8).
- `estado` es de sólo lectura, y eso incluye **no aplicar migraciones**:
  comprueba las tablas con `exigir_tablas` y sale con 2 si falta alguna.
- `encolar`, `rebarrer` y `reabrir` rechazan un rango que acaba hoy o después
  en Madrid, y `reabrir_temporales` reabre los `dead_letter` cuya causa un
  reintento puede cambiar (diseño T1 §2.3).
- Ninguna cifra sale suelta: todo es un par `n/m [poblacion]`.

Spec: `docs/superpowers/specs/2026-09-23-unidad-o1-cola-design.md` (§2.4, §5).
"""

import logging
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import httpx
import psycopg
from psycopg import sql

# Un comando importa aquí a otros tres, como `barrido_boe` importa a
# `recogida_boe`: `AGENTS.md` prohíbe que alguien de DEBAJO importe
# `comandos/`, no que un conductor reutilice el barrido de otro. `cobertura`
# aporta el formato de una fila de `v_cobertura`, para que haya uno solo.
from boe_agent.comandos import barrido, barrido_boe, cobertura
from boe_agent.db import cola, conteos
from boe_agent.db import observaciones_boe as obs
from boe_agent.db.conexion import conectar
from boe_agent.db.escritura import abrir
from boe_agent.db.migraciones import EsquemaIncompleto, exigir_tablas
from boe_agent.dominio.calendario import describir, dias_del_rango, hoy_en_madrid
from boe_agent.dominio.errores import ParadaDura
from boe_agent.red.cliente import Cliente, Parada, RespuestaInvalida

#: `cola.trabajo` (diseño 2026-10-20-registro): cada día que sale de la cola, con
#: su estado al cerrarse y, si falló, el motivo que va a su fila.
log = logging.getLogger("boe_agent.comandos.cola")  # no `__name__`: bajo `python -m` vale `__main__`

#: Hasta dónde se copia el motivo de un fallo en `cola.trabajo` (la fila lo
#: guarda entero).
LARGO_DEL_ERROR = 400

_NIVEL_DEL_ESTADO = {
    cola.ESTADO_HECHO: logging.INFO,
    cola.ESTADO_FALLIDO: logging.WARNING,
    cola.ESTADO_DEAD_LETTER: logging.ERROR,
}


def _registrar_trabajo(trabajo: cola.Trabajo, estado: str, empieza: float,
                       error: str | None = None) -> None:
    log.log(_NIVEL_DEL_ESTADO.get(estado, logging.WARNING), "cola.trabajo",
            extra={"campos": {"fuente": trabajo.fuente, "ventana": trabajo.ventana,
                              # Lo mismo que imprime `_informar_trabajo`: las veces que se ha
                              # intentado el día, ésta incluida, y para el día devuelto los
                              # fallos que lleva, que no cambian.
                              "estado": estado,
                              "intentos": trabajo.intentos if estado == cola.ESTADO_PENDIENTE
                              else trabajo.intentos + 1,
                              # Con tope, como el de la proyección: el de un sumario ilegible
                              # copia el elemento que no entendió.
                              "error": None if error is None else error[:LARGO_DEL_ERROR],
                              "segundos": round(time.monotonic() - empieza, 3)}})

#: Qué barrido procesa cada `fuente` de la cola. Módulos y no funciones: se
#: leen `barrer` y `motivos_de_salida` en el momento de usarlos, de un mismo
#: sitio, así que no pueden desemparejarse.
_BARRIDOS = {"bdns": barrido, "boe": barrido_boe}

#: El libro de `v_cobertura` donde vive la compañera `dias en dead_letter` de
#: cada fuente (`0021`).
_LIBROS = {"bdns": "concesiones", "boe": "contratos"}

#: El tope de peticiones por fuente de una corrida diaria sin nadie mirando
#: (diseño T1 §2.3, DT1-4; respuesta 2 del dueño, 2026-11-11). Cabe el peor
#: día medido con cada petición enviada tres veces: 663 para BDNS (2025-11-03,
#: 220 páginas y la sonda) y 504 para el BOE (2025-12-19, con su sumario),
#: medidos en 5433 el 2026-11-11. Lo usa T2 al construir su `Cliente`; `cola
#: procesar` a mano no lleva tope.
TOPE_POR_FUENTE = {"bdns": 1000, "boe": 1000}


@dataclass(frozen=True)
class Pasada:
    """Lo que dejó una pasada de `procesar` sobre la cola de una fuente.

    - `cerradas`: cada día reclamado y cerrado, `(ventana, estado)`, en orden.
    - `devueltas`: los días que volvieron a `pendiente` sin gastar un intento
      porque el cliente se paró.
    - `parada`: la `Parada` del cliente, o `None`. Un cliente que ya venía
      parado de antes de la pasada cuenta igual.
    - `sin_cerrar`: las filas de la ventana que no están `hecho`, leídas de la
      base cuando el bucle acabó porque no había nada reclamable. Vacío si
      acabó por `maximo`, porque el cliente se paró o porque se cortó.
    - `cortada`: cierto si el bucle dejó de reclamar porque `parar_tras_fallidos`
      días seguidos acabaron `fallido` o `dead_letter`.
    """

    cerradas: tuple[tuple[str, str], ...]
    devueltas: tuple[str, ...]
    parada: Parada | None
    sin_cerrar: tuple[cola.FilaAbierta, ...]
    cortada: bool = False

    @property
    def limpio(self) -> bool:
        """Cierto si todo día cerrado acabó `hecho`, ninguno volvió, no queda
        nada sin cerrar, el cliente no se paró y la pasada no se cortó: es lo
        único que deja la salida de `procesar` en 0."""
        return (
            all(estado == cola.ESTADO_HECHO for _, estado in self.cerradas)
            and not self.devueltas
            and not self.sin_cerrar
            and self.parada is None
            and not self.cortada
        )

#: Lo que `estado` necesita poder leer: la cola y la vista que la publica.
TABLAS_DE_ESTADO = (cola.TABLA, "v_cobertura")

_FIGURA_DEAD_LETTER = "dias en dead_letter"

_CONSULTA_COMPANERA = (
    "SELECT libro, figura, ventana, numerador, denominador, poblacion "
    "FROM v_cobertura WHERE libro = %s AND figura = %s "
    "ORDER BY ventana NULLS FIRST"
)

_USO = (
    "uso: python -m boe_agent.comandos.cola encolar  bdns|boe AAAA-MM-DD AAAA-MM-DD\n"
    "     python -m boe_agent.comandos.cola procesar bdns|boe [--maximo N]\n"
    "     python -m boe_agent.comandos.cola estado   bdns|boe AAAA-MM-DD AAAA-MM-DD\n"
    "     python -m boe_agent.comandos.cola reabrir  bdns|boe AAAA-MM-DD AAAA-MM-DD\n"
    "     python -m boe_agent.comandos.cola rebarrer bdns|boe AAAA-MM-DD AAAA-MM-DD\n"
    "  (el último día del rango de encolar, reabrir y rebarrer es ayer o antes, "
    "en Madrid; encolar, procesar, reabrir y rebarrer aplican las migraciones "
    "pendientes; estado no, y no sale a la red; exporta BOE_AGENT_DSN: "
    "no hay valor por defecto, y la base de desarrollo escucha en 5433)"
)


def _pares(reparto: dict[str, int], poblacion: str) -> list[str]:
    """Cada grupo de `reparto` como `grupo: n/total [poblacion]`, en el
    orden en que `db.cola.reparto` los da. No toca la base.

    Por qué el total en cada par: "3 fallidos" no es una cifra; "3/31 [dias
    del rango]" sí, y el denominador es el calendario, no las filas."""
    total = sum(reparto.values())
    return [f"{grupo}: {n}/{total} [{poblacion}]" for grupo, n in reparto.items()]


def _exigir_dia_terminado(hasta: date, hoy: date | None) -> None:
    """Lanza `ValueError` si `hasta` no ha terminado en Madrid: es `hoy` o
    posterior. `hoy` lo inyectan las pruebas; sin él, `hoy_en_madrid()`. No
    toca la base.

    Por qué: un día encolado antes de terminar se sondea a medio publicar, y
    al BOE no se le vuelve a preguntar por un día `hecho` (diseño T1 §2.3)."""
    hoy = hoy_en_madrid() if hoy is None else hoy
    if hasta >= hoy:
        raise ValueError(
            f"hasta={hasta.isoformat()} no ha terminado en Madrid, donde hoy es "
            f"{hoy.isoformat()}: el último día que se puede encolar es "
            f"{(hoy - timedelta(days=1)).isoformat()}"
        )


def encolar(
    conn: psycopg.Connection, *, fuente: str, desde: date, hasta: date,
    hoy: date | None = None,
) -> None:
    """Encola cada día de `[desde, hasta]` para `fuente` y lo dice en una
    línea: `n/total nuevas, m ya encoladas`.

    Lanza `ValueError` si el rango va al revés (`dias_del_rango`), o si
    `hasta` es hoy o después en Madrid (`hoy`, inyectable).
    Transacción: confirma la de `db.cola.encolar`, que no lo hace. No sale a
    la red.

    Por qué no reabre: `encolar(..., reabrir=True)` es la única salida de
    `dead_letter` y es una decisión de una persona; este conductor no la
    toma por ella."""
    _exigir_dia_terminado(hasta, hoy)
    ventanas = [dia.isoformat() for dia in dias_del_rango(desde, hasta)]
    cuenta = cola.encolar(conn, fuente=fuente, ventanas=ventanas)
    conn.commit()
    print(
        f"{cuenta['nuevas']}/{len(ventanas)} nuevas, "
        f"{cuenta['ya_encoladas']} ya encoladas"
    )


def reabrir(
    conn: psycopg.Connection, *, fuente: str, desde: date, hasta: date,
    hoy: date | None = None,
) -> None:
    """Reabre los días de `[desde, hasta]` que estén en `dead_letter` para
    `fuente` (vuelven a `pendiente` con `intentos = 0`) y lo dice en una
    línea: `n/total reabiertos [dias del rango]`. Los días que no estaban en
    la cola se encolan también, como `pendiente`.

    Lanza `ValueError` si el rango va al revés (`dias_del_rango`), o si
    `hasta` es hoy o después en Madrid (`hoy`, inyectable).

    Transacción: confirma la de `db.cola.encolar`, que no lo hace. No sale a
    la red.

    Por qué existe como subcomando: `dead_letter` sólo se abandona por una
    decisión de una persona (DO1-9, `db/cola.py`), y esa persona no tiene
    por qué abrir un intérprete de Python para tomarla; el rango escrito en
    la línea de comandos es la decisión."""
    _exigir_dia_terminado(hasta, hoy)
    ventanas = [dia.isoformat() for dia in dias_del_rango(desde, hasta)]
    cuenta = cola.encolar(conn, fuente=fuente, ventanas=ventanas, reabrir=True)
    conn.commit()
    print(f"{cuenta['reabiertas']}/{len(ventanas)} reabiertos [dias del rango]")


def rebarrer(
    conn: psycopg.Connection, *, fuente: str, desde: date, hasta: date,
    hoy: date | None = None,
) -> None:
    """Re-arma los días de `[desde, hasta]` que estén `hecho` para `fuente`
    (vuelven a `pendiente` con `intentos = 0`), encola los que no estaban, y
    lo dice en una línea: `n/total nuevas, m/total rearmadas [dias del rango]`. Un
    `en_curso`, un `fallido` o un `dead_letter` del rango no se toca.

    Lanza `ValueError` si el rango va al revés (`dias_del_rango`), o si
    `hasta` es hoy o después en Madrid (`hoy`, inyectable).

    Transacción: confirma la de `db.cola.encolar`, que no lo hace. No sale a
    la red: sale `procesar`, un día cada vez, por el `barrer` de la fuente,
    que vuelve a sondear el día y sólo re-pagina si su conteo se movió
    (`ingestion/04-sync.md`).

    Por qué existe: un día `hecho` no se vuelve a reclamar nunca, y la fuente
    sigue moviéndose detrás de él -- BDNS ha registrado una concesión 562
    días después de su fecha (`hechos-medidos.md`), y retira otras --. Con
    `encolar` el re-barrido diario sólo barre los días que nunca se habían
    encolado; con éste, el rango entero."""
    _exigir_dia_terminado(hasta, hoy)
    ventanas = [dia.isoformat() for dia in dias_del_rango(desde, hasta)]
    cuenta = cola.encolar(conn, fuente=fuente, ventanas=ventanas, rebarrer=True)
    conn.commit()
    print(
        f"{cuenta['nuevas']}/{len(ventanas)} nuevas, "
        f"{cuenta['rearmadas']}/{len(ventanas)} rearmadas [dias del rango]"
    )


def _con_sus_subclases(clase: type) -> set[type]:
    return {clase}.union(*(_con_sus_subclases(hija) for hija in clase.__subclasses__()))


#: Las causas que un reintento puede cambiar, por nombre de clase (diseño T1
#: §2.3, DT1-5): una respuesta mal formada y cualquier fallo de transporte.
#: Calculadas de las clases al importar, para que una subclase nueva de httpx
#: entre sola. No están `BloqueoWAF` (un bloqueo ya no llega a `fallar`, se
#: devuelve) ni `AusenciaEsperada` (un 404 entre semana espera a una persona),
#: DT1-6. Vive aquí y no en `db/cola.py`, que no sabe nada de HTTP.
CAUSAS_TEMPORALES = frozenset(
    clase.__name__
    for clase in {RespuestaInvalida, *_con_sus_subclases(httpx.TransportError)}
)


#: La causa con que `cerrar_huerfanas` falla un día `en_curso` que un proceso
#: muerto dejó atrás. No está en `CAUSAS_TEMPORALES`: un día que mata el proceso
#: (memoria, Docker) tiene un problema que reintentarlo no arregla, y a la quinta
#: corrida queda en `dead_letter` esperando a una persona.
CAUSA_INTERRUMPIDA = "CorridaInterrumpida"


@dataclass(frozen=True)
class Reapertura:
    """Lo que hizo `reabrir_temporales`: los días reabiertos y los que se
    quedan en `dead_letter`, cada uno `(ventana, ultimo_error)`."""

    reabiertas: tuple[tuple[str, str | None], ...]
    se_quedan: tuple[tuple[str, str | None], ...]


def nombre_de_la_causa(ultimo_error: str | None) -> str:
    """La clase al principio de `ultimo_error` (`describir` la pone antes de
    los dos puntos), o `""`."""
    return "" if ultimo_error is None else ultimo_error.split(":", 1)[0]


def clase_del_error(ultimo_error: str | None) -> str:
    """La clase sola de `ultimo_error`, o `""`: lo que hay antes de los dos
    puntos de `describir` y antes del ` (` con que `texto_del_fallo` añade el
    SQLSTATE de un `psycopg.Error`. No toca la base.

    Por qué aparte de `nombre_de_la_causa`: sus llamadores la usan tal cual
    (`reabrir_temporales`, el motivo de un día sin proyectar), y agrupar los
    fallos por clase pide además quitar el SQLSTATE."""
    return nombre_de_la_causa(ultimo_error).split(" (", 1)[0]


def reabrir_temporales(conn: psycopg.Connection, *, fuente: str) -> Reapertura:
    """Reabre los días `dead_letter` de `fuente` cuyo `ultimo_error` empieza
    por un nombre de `CAUSAS_TEMPORALES` (vuelven a `pendiente` con
    `intentos = 0`, por `encolar(..., reabrir=True)`), y devuelve los
    reabiertos y los que se quedan, con su `ultimo_error`.

    Transacción: la suya, confirmada antes de volver; si lanza, deshecha. No
    sale a la red.

    Por qué sólo esos: un reintento cambia un timeout o una respuesta
    truncada, no una clave que el código no esperaba; esos siguen esperando a
    una persona (`cola reabrir`). Lo llama T2 una vez por semana."""
    try:
        muertas = [
            fila for fila in cola.sin_cerrar(conn, fuente=fuente)
            if fila.estado == cola.ESTADO_DEAD_LETTER
        ]
        reabiertas = [
            fila for fila in muertas
            if nombre_de_la_causa(fila.ultimo_error) in CAUSAS_TEMPORALES
        ]
        if reabiertas:
            cola.encolar(
                conn, fuente=fuente, ventanas=[f.ventana for f in reabiertas],
                reabrir=True,
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    se_quedan = [fila for fila in muertas if fila not in reabiertas]
    return Reapertura(
        tuple((f.ventana, f.ultimo_error) for f in reabiertas),
        tuple((f.ventana, f.ultimo_error) for f in se_quedan),
    )


def cerrar_huerfanas(conn: psycopg.Connection, *, fuente: str) -> tuple[str, ...]:
    """Falla, con un intento y la causa `CAUSA_INTERRUMPIDA`, cada día de
    `fuente` que sigue `en_curso`, y devuelve sus ventanas por orden.

    **Sólo la llama quien tiene el cerrojo de corrida** (diseño T2 §2.4): bajo
    él ningún proceso vivo es dueño de un `en_curso`. Sin el cerrojo, fallaría
    el día que otro proceso está procesando.

    Transacción: lee con `sin_cerrar` y deshace la lectura; cada `fallar`
    confirma la suya. No sale a la red.

    Por qué un intento: un `en_curso` sin dueño se reclamaba otra vez, sin
    gastar ninguno, al caducar sus tres horas, y un día que mata el proceso
    habría sido el primero de cada corrida y la habría tumbado cada vez. Con el
    intento llega a `dead_letter` a la quinta, y `CAUSA_INTERRUMPIDA` queda
    fuera de `CAUSAS_TEMPORALES`, así que la reapertura semanal lo deja para
    una persona (diseño T2 §9, respuesta 4)."""
    try:
        abiertas = cola.sin_cerrar(conn, fuente=fuente)
    finally:
        conn.rollback()
    huerfanas = [fila for fila in abiertas if fila.estado == cola.ESTADO_EN_CURSO]
    error = (
        f"{CAUSA_INTERRUMPIDA}: el dia seguia en_curso cuando una corrida tomo el "
        "cerrojo, asi que el proceso que lo reclamo murio"
    )
    for fila in huerfanas:
        cola.fallar(conn, cola.Trabajo(fuente, fila.ventana, fila.intentos), error=error)
    return tuple(fila.ventana for fila in huerfanas)


def _disponible_en(conn: psycopg.Connection, trabajo: cola.Trabajo) -> datetime:
    """El `disponible_en` que `fallar` acaba de escribir, leído de la fila y
    no recalculado: la hora la puso el reloj de Postgres. Deshace la lectura.
    No sale a la red."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT disponible_en FROM {t} WHERE fuente = %s AND ventana = %s"
                ).format(t=sql.Identifier(cola.TABLA)),
                (trabajo.fuente, trabajo.ventana),
            )
            fila = cur.fetchone()
            # La fila del trabajo existe: se reclamó de la cola, `fallar` la
            # acaba de escribir y la cola nunca borra.
            assert fila is not None
            (disponible,) = fila
    finally:
        conn.rollback()
    return disponible


def _informar_trabajo(
    conn: psycopg.Connection, trabajo: cola.Trabajo, estado: str
) -> None:
    """Una línea por día procesado: `bdns 2025-01-03: hecho (intentos 1)`.

    `intentos` cuenta las veces que se ha intentado el día **incluida ésta**
    (`trabajo.intentos` son los fallos de antes del reclamo): un día hecho a
    la primera dice 1, y un fallido dice lo mismo que su fila. Un día
    devuelto dice cuántos fallos lleva, que no cambian."""
    cabeza = f"{trabajo.fuente} {trabajo.ventana}: {estado}"
    intentos = f"(intentos {trabajo.intentos + 1})"
    if estado == cola.ESTADO_FALLIDO:
        disponible = _disponible_en(conn, trabajo).astimezone(timezone.utc)
        print(f"{cabeza}, disponible {disponible.isoformat()} {intentos}")
    elif estado == cola.ESTADO_PENDIENTE:
        print(f"{cabeza}, devuelto sin gastar un intento (intentos {trabajo.intentos})")
    else:
        print(f"{cabeza} {intentos}")


def _causa(anotados: list[object]) -> str | None:
    """La causa que el libro anotó del día, si falló: `error_accion` o
    `error` del `ResultadoDia` de BDNS, `error` del del BOE. Los dos son
    `describir(exc)`: la clase, dos puntos y el mensaje. `None` si el día no
    falló o si `barrer` no llegó a anotarlo. No toca la base."""
    for resultado in anotados:
        if (isinstance(resultado, barrido.ResultadoDia)
                and resultado.accion == conteos.ACCION_FALLO):
            return resultado.error_accion or resultado.error
        if (isinstance(resultado, barrido_boe.ResultadoDia)
                and resultado.desenlace == obs.DESENLACE_FALLO):
            return resultado.error
    return None


def texto_del_fallo(exc: Exception) -> str:
    """El texto con que un día falla por una excepción que el barrido no
    esperaba: `describir(exc)`, salvo si es un `psycopg.Error`, que va como su
    clase y su SQLSTATE (`CheckViolation (sqlstate 23514)`), sin el mensaje.
    No toca la base.

    Por qué: el mensaje de psycopg puede citar una fila de la base (`DETAIL:
    Failing row contains (...)`) o el DSN, y ningún evento lleva eso
    (`AGENTS.md`; diseño 2026-10-20-registro §2). El mismo texto va a la fila
    y al evento. `describir` no se toca: `dominio/` no toma dependencias."""
    if isinstance(exc, psycopg.Error):
        clase = type(exc).__name__
        return clase if exc.sqlstate is None else f"{clase} (sqlstate {exc.sqlstate})"
    return describir(exc)


def _devolver(conn: psycopg.Connection, trabajo: cola.Trabajo, empieza: float,
              motivo: str) -> None:
    """Devuelve `trabajo` a `pendiente` y lo registra con `motivo`. La fila no
    guarda el motivo (`devolver` no toca `ultimo_error`); el evento sí."""
    cola.devolver(conn, trabajo)
    _registrar_trabajo(trabajo, cola.ESTADO_PENDIENTE, empieza, motivo)


def _procesar_uno(
    conn: psycopg.Connection, cliente: Cliente, trabajo: cola.Trabajo
) -> str:
    """Pasa `trabajo` por el barrido de su fuente y lo cierra de una de
    cuatro maneras (diseño T1 §2.3), en este orden:

    - subió una `ParadaDura`: `devolver`, y la excepción sigue subiendo;
    - el cliente quedó parado, haya devuelto o lanzado lo que sea el barrido:
      `devolver`, y la corrida de esta fuente acaba;
    - los motivos de salida del barrido sobre el día salen vacíos: `completar`;
    - quedaron motivos, o subió cualquier otra `Exception`: `fallar`, con la
      causa que anotó el libro delante de los motivos (`causa; motivos`), o con
      `texto_del_fallo(exc)` (`describir`, sin el mensaje si es de psycopg).

    Devuelve el estado en que queda la fila: `pendiente` si se devolvió.
    `KeyboardInterrupt` y `SystemExit` suben sin tocar la fila, y un fallo de
    la base en `rollback`, `devolver`, `fallar` o `completar` también la deja:
    queda `en_curso` hasta que caduque su arrendamiento.

    Transacción: `barrer` confirma la del día; `completar`, `fallar` y
    `devolver`, la suya. Ante una excepción se deshace lo que el barrido
    dejara a medias **antes** de cerrar la fila, que confirma: si no,
    confirmaría también eso. Sale a la red a través de `barrer`.

    Por qué devolver ante una parada: un bloqueo o un tope no dicen nada del
    día, y una parada dura es un bug nuestro; contar el intento la resolvería
    por agotamiento a la quinta corrida (DT1-2, DT1-3). Por qué fallar ante
    cualquier otra excepción: una fila `en_curso` se reclamaría primero en
    cada corrida, la tumbaría otra vez y no llegaría nunca a `dead_letter`
    (§1.5). Por qué los motivos del barrido y no el contador de fallos: son
    la decisión que ya pone el barrido en rojo, releída del libro y de L0."""
    modulo = _BARRIDOS[trabajo.fuente]
    dia = date.fromisoformat(trabajo.ventana)
    empieza = time.monotonic()
    anotados: list[object] = []
    inesperado: Exception | None = None
    resumen: dict = {}
    try:
        resumen = modulo.barrer(
            conn, cliente, desde=dia, hasta=dia, al_completar=anotados.append
        )
    except ParadaDura as parada_dura:
        conn.rollback()
        _devolver(conn, trabajo, empieza, describir(parada_dura))
        _informar_trabajo(conn, trabajo, cola.ESTADO_PENDIENTE)
        raise
    except Exception as exc:
        conn.rollback()
        inesperado = exc

    if cliente.parada is not None:
        _devolver(conn, trabajo, empieza,
                  f"cliente parado: {cliente.parada.motivo} tras "
                  f"{cliente.parada.peticiones} peticiones")
        return cola.ESTADO_PENDIENTE

    if inesperado is not None:
        error = texto_del_fallo(inesperado)
    else:
        motivos = modulo.motivos_de_salida(resumen)
        if not motivos:
            cola.completar(conn, trabajo)
            _registrar_trabajo(trabajo, cola.ESTADO_HECHO, empieza)
            return cola.ESTADO_HECHO
        causa = _causa(anotados)
        error = "; ".join([causa, *motivos] if causa else motivos)
    estado = cola.fallar(conn, trabajo, error=error)
    _registrar_trabajo(trabajo, estado, empieza, error)
    return estado


def _sin_cerrar_en(conn: psycopg.Connection, fuente: str, desde: str | None,
                   hasta: str | None) -> tuple[cola.FilaAbierta, ...]:
    """Las filas de `fuente` sin cerrar dentro de `[desde, hasta]`, o de toda
    la fuente sin ventana. Deshace la lectura. No sale a la red.

    Por qué filtrar por la ventana: una corrida con ventana sólo pudo tocar
    sus días, y juzgarla por los de fuera sería el parte de salud sobre lo que
    no se miró que el diseño T1 §1.6 corrige."""
    try:
        filas = cola.sin_cerrar(conn, fuente=fuente)
    finally:
        conn.rollback()
    if desde is None or hasta is None:
        return tuple(filas)
    return tuple(f for f in filas if desde <= f.ventana <= hasta)


def _linea_abierta(fila: cola.FilaAbierta) -> str:
    """Una línea por día sin cerrar: el `fallido` con su `disponible_en`, el
    resto con su `ultimo_error` (cortado como en `cola.trabajo`)."""
    if fila.estado == cola.ESTADO_FALLIDO:
        detalle = f"disponible {fila.disponible_en.astimezone(timezone.utc).isoformat()}"
    else:
        detalle = (fila.ultimo_error or "sin error anotado")[:LARGO_DEL_ERROR]
    return f"  {fila.ventana} {fila.estado} (intentos {fila.intentos}): {detalle}"


def _fallidos_al_final(cerradas: tuple[tuple[str, str], ...]) -> int:
    """Cuántos días de `cerradas`, contados desde el último, no acabaron
    `hecho`: la racha que cortó la pasada. No toca la base."""
    racha = 0
    for _, estado in reversed(cerradas):
        if estado == cola.ESTADO_HECHO:
            break
        racha += 1
    return racha


def _informar_pasada(conn: psycopg.Connection, fuente: str, pasada: Pasada) -> None:
    """Las líneas finales de `procesar`: el reparto de las ventanas
    procesadas, la parada del cliente si la hubo, y lo que la base tiene sin
    cerrar. `nada que procesar` sólo cuando no se procesó nada, el cliente no
    se paró y no queda fila sin cerrar. Una pasada cortada dice tras cuántos
    días seguidos fallidos. Lee la base y deshace la lectura."""
    procesadas = list(dict.fromkeys(
        [ventana for ventana, _ in pasada.cerradas] + list(pasada.devueltas)
    ))
    if procesadas:
        try:
            reparto = cola.reparto(conn, fuente=fuente, ventanas=procesadas)
        finally:
            conn.rollback()
        print("; ".join(_pares(reparto, "ventanas procesadas")))
    if pasada.parada is not None:
        print(
            f"cliente parado por {pasada.parada.motivo}; vuelven a pendiente sin "
            f"gastar un intento: {', '.join(pasada.devueltas) or 'ninguno'}"
        )
    if pasada.cortada:
        print(f"pasada cortada tras {_fallidos_al_final(pasada.cerradas)} dias seguidos fallidos")
    if pasada.sin_cerrar:
        cuentas = ", ".join(
            f"{sum(1 for f in pasada.sin_cerrar if f.estado == estado)}"
            f"/{len(pasada.sin_cerrar)} {estado}"
            for estado in (cola.ESTADO_FALLIDO, cola.ESTADO_EN_CURSO, cola.ESTADO_DEAD_LETTER)
        )
        print(f"nada reclamable: {cuentas} [dias sin cerrar de {fuente}]")
        for fila in pasada.sin_cerrar:
            print(_linea_abierta(fila))
    elif not procesadas and pasada.parada is None:
        print("nada que procesar")


def procesar(
    conn: psycopg.Connection,
    cliente: Cliente,
    *,
    fuente: str,
    maximo: int | None,
    desde: date | None = None,
    hasta: date | None = None,
    parar_tras_fallidos: int | None = None,
) -> Pasada:
    """Reclama días de `fuente` de uno en uno, dentro de `[desde, hasta]` si
    se da la ventana, y los procesa hasta que la cola no da ninguno, se llega
    a `maximo`, el cliente se para o, con `parar_tras_fallidos`, esa cantidad
    de días seguidos cierra `fallido` o `dead_letter` (la `Pasada` sale
    `cortada`). Un día `hecho` reinicia la cuenta; uno devuelto a `pendiente`
    ni cuenta ni reinicia. Imprime una línea por día y las de
    `_informar_pasada`, y devuelve la `Pasada`.

    Lanza `ValueError` si `parar_tras_fallidos` se da y es menor que 1, antes
    de reclamar nada. Lanza la `ParadaDura` que `_procesar_uno` relanza, sin
    líneas finales.

    Transacción: `reclamar`, `completar`, `fallar` y `devolver` confirman la
    suya y `barrer` la del día; las lecturas finales se deshacen. Sale a la
    red a través de `barrer`.

    Por qué un día cada vez: el reclamo confirma antes de empezar, y un
    proceso que se llevara diez y muriese en el primero dejaría nueve
    `en_curso` tres horas sin que nadie los hiciera (DO1-8). Por qué la
    ventana: una corrida diaria no puede llevarse por delante de ayer los días
    viejos que devolvió el re-barrido del domingo (diseño T1 §2.3). Por qué
    cortar: una ventana de mantenimiento de BDNS contesta cada petición a los
    60 s y el cliente la reintenta tres veces, así que sin corte una corrida
    sin nadie mirando gastaría un intento de cada día de la ventana y la
    retendría horas; tres días fallidos seguidos bastan para saber que la
    fuente no contesta (diseño T2 §9, respuesta 3). A mano no se pide."""
    if parar_tras_fallidos is not None and parar_tras_fallidos < 1:
        raise ValueError(
            f"parar_tras_fallidos necesita ser >= 1 o None, no {parar_tras_fallidos!r}: "
            "con 0 la pasada se cortaría sin reclamar ningún día"
        )
    desde_iso = None if desde is None else desde.isoformat()
    hasta_iso = None if hasta is None else hasta.isoformat()
    cerradas: list[tuple[str, str]] = []
    devueltas: list[str] = []
    fallidos_seguidos: int = 0
    agotada = False
    cortada = False
    while cliente.parada is None and (
        maximo is None or len(cerradas) + len(devueltas) < maximo
    ):
        reclamados = cola.reclamar(
            conn, fuente=fuente, n=1, desde=desde_iso, hasta=hasta_iso
        )
        if not reclamados:
            agotada = True
            break
        [trabajo] = reclamados
        estado = _procesar_uno(conn, cliente, trabajo)
        _informar_trabajo(conn, trabajo, estado)
        if estado == cola.ESTADO_PENDIENTE:
            devueltas.append(trabajo.ventana)
        else:
            cerradas.append((trabajo.ventana, estado))
            if estado == cola.ESTADO_HECHO:
                fallidos_seguidos = 0
            else:
                fallidos_seguidos += 1
            if parar_tras_fallidos is not None and fallidos_seguidos >= parar_tras_fallidos:
                cortada = True
                break

    sin_cerrar = _sin_cerrar_en(conn, fuente, desde_iso, hasta_iso) if agotada else ()
    pasada = Pasada(tuple(cerradas), tuple(devueltas), cliente.parada, sin_cerrar, cortada)
    _informar_pasada(conn, fuente, pasada)
    return pasada


def estado(conn: psycopg.Connection, *, fuente: str, desde: date, hasta: date) -> None:
    """Imprime el reparto de `[desde, hasta]` en la cola de `fuente`, un par
    por línea sobre `[dias del rango]`, y después la compañera `dias en
    dead_letter` de `v_cobertura` para el libro de esa fuente, con el
    formato de `comandos/cobertura.py`.

    Lanza `EsquemaIncompleto` si falta alguna de `TABLAS_DE_ESTADO`, antes de
    leer nada. **No aplica migraciones ni escribe nada.** Transacción: sólo
    lee y la deshace siempre. No sale a la red.

    Por qué la compañera va detrás: el reparto es sobre un rango; la cifra de
    `v_cobertura` es sobre toda la cola de la fuente, y es la que publican los
    informes. Enseñarlas juntas evita leer una por la otra."""
    ventanas = [dia.isoformat() for dia in dias_del_rango(desde, hasta)]
    try:
        exigir_tablas(conn, TABLAS_DE_ESTADO)
        reparto = cola.reparto(conn, fuente=fuente, ventanas=ventanas)
        with conn.cursor() as cur:
            cur.execute(_CONSULTA_COMPANERA, (_LIBROS[fuente], _FIGURA_DEAD_LETTER))
            companeras = cur.fetchall()
    finally:
        conn.rollback()

    for linea in _pares(reparto, "dias del rango"):
        print(linea)
    cobertura.informar(companeras)


def _argumentos(argv: list[str]) -> tuple[str, str, dict]:
    """`(subcomando, fuente, opciones)` de `argv` (sin el nombre del
    programa), o `SystemExit` con el uso. No toca la base.

    Por qué a mano y entero: sin argparse (casa), y una bandera mal escrita
    (`--max`) tiene que enseñar el uso, no procesar la cola entera."""
    if len(argv) < 2 or argv[1] not in _BARRIDOS:
        raise SystemExit(_USO)
    subcomando, fuente, resto = argv[0], argv[1], argv[2:]
    if subcomando in ("encolar", "estado", "reabrir", "rebarrer") and len(resto) == 2:
        try:
            desde, hasta = (date.fromisoformat(v) for v in resto)
        except ValueError as exc:
            raise SystemExit(f"{exc}\n{_USO}") from exc
        return subcomando, fuente, {"desde": desde, "hasta": hasta}
    if subcomando == "procesar" and not resto:
        return subcomando, fuente, {"maximo": None}
    if subcomando == "procesar" and len(resto) == 2 and resto[0] == "--maximo":
        try:
            maximo = int(resto[1])
        except ValueError:
            maximo = 0
        if maximo < 1:
            raise SystemExit(f"--maximo necesita un entero >= 1, no {resto[1]!r}\n{_USO}")
        return subcomando, fuente, {"maximo": maximo}
    raise SystemExit(_USO)


def _main() -> None:
    """Punto de entrada contra la base configurada en `BOE_AGENT_DSN`.

    `encolar`, `procesar`, `reabrir` y `rebarrer` aplican las migraciones
    pendientes: escriben, y el esquema que necesitan es suyo de crear. Antes
    de aplicar toman el cerrojo de corrida; si otra corrida lo tiene, el
    comando sale con 3 (`registro.correr`). **`estado` no las aplica** ni
    toma el cerrojo:
    aplicarlas congelaría sus checksums -- fichero entero, comentarios
    incluidos -- para contestar una pregunta; si falta una tabla lo dice por
    stderr y sale con 2. `encolar`, `rebarrer` y `reabrir` rechazan un rango
    cuyo último día no ha terminado en Madrid (`ValueError`).

    Salida de `procesar`: 0 si la `Pasada` sale limpia; 1 si algún día
    acabó `fallido` o `dead_letter`, volvió a `pendiente` o quedó sin cerrar.
    Cierra siempre la conexión. `procesar` sale a la red a través de
    `barrer`, con un único `Cliente` (la pausa y el `User-Agent` de casa)."""
    subcomando, fuente, opciones = _argumentos(sys.argv[1:])

    conn = conectar() if subcomando == "estado" else abrir()
    try:
        if subcomando == "estado":
            # Aquí la conexión es de `conectar`, no de `abrir`: ni cerrojo
            # ni migraciones, y ese hueco es el punto.
            try:
                estado(conn, fuente=fuente, **opciones)
            except EsquemaIncompleto as falta:
                print(f"no se puede leer la cola: {falta}", file=sys.stderr)
                raise SystemExit(2) from falta
            return
        if subcomando == "encolar":
            encolar(conn, fuente=fuente, **opciones)
            return
        if subcomando == "reabrir":
            reabrir(conn, fuente=fuente, **opciones)
            return
        if subcomando == "rebarrer":
            rebarrer(conn, fuente=fuente, **opciones)
            return
        with Cliente() as cliente:
            pasada = procesar(conn, cliente, fuente=fuente, **opciones)
    finally:
        conn.close()

    if not pasada.limpio:
        raise SystemExit(1)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("cola", _main, argumentos=sys.argv[1:])
