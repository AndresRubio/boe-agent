"""Las corridas de la tubería programada: `corrida`, `corrida_fuente` y
`publicacion` de `0042`.

Capa `db/`. `registrar` escribe una corrida con una fila por fuente que tocó,
`registrar_publicacion` una fila por destino al que se publicó el volcado de la
demo, y los lectores devuelven lo que la corrida siguiente necesita: el bloqueo de hoy,
el corte de la última proyección terminada, los días por proyectar, los avisos
de la vez anterior, los días en que paró cada fuente y si la fase semanal ya
corrió. `sello` y `ultima_corrida` los lee también la web de la demo
(DT2c-1, DT2c-6), con el rol de las páginas.

Por qué: las tres tablas son de sólo inserciones. Cada corrida lleva hacia
delante lo que no cerró (`sin_proyectar`), así que la fila más nueva de una
fuente ya es la lista entera y ningún lector necesita sumar filas ni corregir
una vieja. Lo que hay aquí sólo inserta y lee; una guarda
(`tests/guardas/test_corridas_solo_insertan.py`) lo vigila. "Más nueva" quiere
decir el `corrida_id` mayor: el reloj de la corrida no ordena, porque el de las
pruebas no se mueve.

Invariantes:
- `registrar` confirma una sola transacción con la corrida y todas sus
  fuentes, o no deja ninguna fila.
- Los conjuntos cerrados de abajo son los `CHECK` de `0042`; una prueba los
  ata a `pg_constraint`.
- Transacción: `registrar` y `registrar_publicacion` confirman la suya (y con
  ella lo que el llamante tuviera pendiente en la conexión) y la deshacen si
  lanzan; los lectores son del llamante y no escriben nada.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§2.1, §2.3, §11 y, para los lectores de la web, §12).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

#: La máquina que corre la tubería en T2; T3 dice cómo la fija una corrida en AWS.
MAQUINA_MAC = "mac"

#: El conjunto cerrado de `corrida.resultado`, en el orden de `0042`.
AL_DIA = "al_dia"
INCOMPLETA = "incompleta"
FALLIDA = "fallida"
PARADA_DURA = "parada_dura"
RECHAZADA = "rechazada"

RESULTADOS = (AL_DIA, INCOMPLETA, FALLIDA, PARADA_DURA, RECHAZADA)

#: El conjunto cerrado de `corrida_fuente.parada`.
PARADA_BLOQUEO = "bloqueo"
PARADA_TOPE = "tope"
PARADA_FALLOS_SEGUIDOS = "fallos_seguidos"

#: El conjunto cerrado de `publicacion.destino`: `boe_demo.dump` y la copia local
#: de 5434 (diseño de T2 §2.6, paso 12).
DESTINO_VOLCADO = "volcado"
DESTINO_COPIA_LOCAL = "copia_local"

DESTINOS = (DESTINO_VOLCADO, DESTINO_COPIA_LOCAL)

#: Las columnas de `corrida` que lee la web, y las únicas que `roles_demo.sql` concede
#: al rol de las páginas (diseño T2 §12.2).
COLUMNAS_DE_LA_WEB = ("id", "hoy", "acabada_en", "resultado")

#: Por qué un lector no devuelve la corrida (`SinCorridas.motivo`).
SIN_TABLA = "sin_tabla"  # la copia no tiene 0042
SIN_PERMISO = "sin_permiso"  # el rol no puede leer COLUMNAS_DE_LA_WEB
VACIA = "vacia"  # la tabla existe y no tiene filas


@dataclass(frozen=True)
class Corrida:
    """Una fila de `corrida`. `empezada_en` es el reloj de la base al empezar y
    `hoy` el día en Madrid; `acabada_en` lo pone la base al insertar."""

    maquina: str
    imagen: str
    empezada_en: datetime
    hoy: date
    semanal: bool
    resultado: str
    copia_de_seguridad: str | None
    avisos: tuple[str, ...]
    cuentas: dict[str, object]


@dataclass(frozen=True)
class Sello:
    """Lo que cambia cuando la copia que sirve la web se sustituye o crece:
    el arranque del clúster, el oid de la base y la última corrida. `corrida`
    es `None` sin tabla, sin permiso o sin filas."""

    arranque: datetime
    base: int
    corrida: int | None


@dataclass(frozen=True)
class UltimaCorrida:
    """La corrida más nueva, como la enseña la web. `al_dia_hasta` es el último
    día que cubrió la corrida `al_dia` más nueva, o `None` si no hubo ninguna.
    `leida_en` es el `now()` de la base al leerla: la edad de los datos se juzga
    con el mismo reloj que escribió `acabada_en`, no con el de la máquina de la web."""

    acabada_en: datetime
    resultado: str
    al_dia_hasta: date | None
    leida_en: datetime


@dataclass(frozen=True)
class SinCorridas:
    """No hay corrida que enseñar; `motivo` es `SIN_TABLA`, `SIN_PERMISO` o `VACIA`."""

    motivo: str


@dataclass(frozen=True)
class CorridaFuente:
    """Una fila de `corrida_fuente`: lo que una fuente hizo en la corrida y lo
    que deja para la siguiente (`sin_proyectar`, `corte_de_proyeccion`)."""

    fuente: str
    desde: str | None
    hasta: str | None
    omitida: str | None
    pasadas: int
    peticiones: int
    parada: str | None
    dia_parado: str | None
    dias_cerrados: int
    dias_hechos: int
    dias_repaginados: int | None
    parada_dura: str | None
    corte_de_proyeccion: datetime | None
    proyeccion_terminada: bool
    sin_proyectar: tuple[str, ...]


def registrar(
    conn: psycopg.Connection, corrida: Corrida, fuentes: Sequence[CorridaFuente]
) -> int:
    """Escribe una corrida y una fila por fuente en una transacción, la
    confirma y devuelve el `id` nuevo.

    `ValueError` si `conn.autocommit` es True. Cualquier excepción deshace la
    transacción entera y se relanza: o entra la corrida con todas sus fuentes o
    no entra nada. El `except BaseException` es deliberado, como el de
    `db/cola.py`: un Ctrl-C a mitad también tiene que deshacer.

    Por qué: la corrida siguiente lee la fila más nueva de cada fuente, y una
    corrida a medias le haría creer que una fuente no corrió."""
    if conn.autocommit:
        raise ValueError(
            "registrar necesita una conexión con autocommit=False: la corrida y "
            "sus fuentes tienen que entrar juntas, y con autocommit=True cada "
            "INSERT se confirmaría solo"
        )
    try:
        fila = conn.execute(
            "INSERT INTO corrida (maquina, imagen, empezada_en, hoy, semanal, resultado,"
            " copia_de_seguridad, avisos, cuentas)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                corrida.maquina,
                corrida.imagen,
                corrida.empezada_en,
                corrida.hoy,
                corrida.semanal,
                corrida.resultado,
                corrida.copia_de_seguridad,
                list(corrida.avisos),
                Jsonb(corrida.cuentas),
            ),
        ).fetchone()
        assert fila is not None
        corrida_id: int = fila[0]
        for fuente in fuentes:
            conn.execute(
                "INSERT INTO corrida_fuente (corrida_id, fuente, desde, hasta, omitida,"
                " pasadas, peticiones, parada, dia_parado, dias_cerrados, dias_hechos,"
                " dias_repaginados, parada_dura, corte_de_proyeccion, proyeccion_terminada,"
                " sin_proyectar)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    corrida_id,
                    fuente.fuente,
                    fuente.desde,
                    fuente.hasta,
                    fuente.omitida,
                    fuente.pasadas,
                    fuente.peticiones,
                    fuente.parada,
                    fuente.dia_parado,
                    fuente.dias_cerrados,
                    fuente.dias_hechos,
                    fuente.dias_repaginados,
                    fuente.parada_dura,
                    fuente.corte_de_proyeccion,
                    fuente.proyeccion_terminada,
                    list(fuente.sin_proyectar),
                ),
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return corrida_id


def registrar_publicacion(
    conn: psycopg.Connection, *, corrida_id: int, destino: str, sha256: str, octetos: int
) -> None:
    """Escribe la fila de `publicacion` de `destino` para la corrida `corrida_id`
    con la suma y los octetos del volcado publicado, y la confirma.

    Cualquier excepción la deshace y se relanza, como en `registrar`. Por qué
    una fila aparte y después de la corrida: el volcado lleva la fila de la
    corrida que lo produjo, así que ésta se escribe antes de publicar (DT2-2).
    `octetos` va a la columna `bytes`, nombre que en Python taparía al tipo."""
    try:
        conn.execute(
            "INSERT INTO publicacion (corrida_id, destino, sha256, bytes) VALUES (%s, %s, %s, %s)",
            (corrida_id, destino, sha256, octetos),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def bloqueadas_hoy(conn: psycopg.Connection, *, hoy: date) -> frozenset[str]:
    """Las fuentes en las que alguna corrida de `hoy` paró por un bloqueo."""
    filas = conn.execute(
        "SELECT DISTINCT f.fuente FROM corrida_fuente f"
        " JOIN corrida c ON c.id = f.corrida_id"
        " WHERE c.hoy = %s AND f.parada = %s",
        (hoy, PARADA_BLOQUEO),
    ).fetchall()
    return frozenset(fila[0] for fila in filas)


def ultima_proyeccion_terminada(conn: psycopg.Connection, *, fuente: str) -> datetime | None:
    """`corte_de_proyeccion` de la corrida más nueva cuya proyección de esa
    fuente terminó, o `None` si ninguna."""
    fila = conn.execute(
        "SELECT corte_de_proyeccion FROM corrida_fuente"
        " WHERE fuente = %s AND proyeccion_terminada AND corte_de_proyeccion IS NOT NULL"
        " ORDER BY corrida_id DESC LIMIT 1",
        (fuente,),
    ).fetchone()
    return fila[0] if fila else None


def primera_empezada_en(conn: psycopg.Connection) -> datetime | None:
    """`empezada_en` de la corrida más vieja, sea cual sea su resultado, o
    `None` si no hay ninguna.

    Por qué: mientras ninguna proyección de una fuente terminó, lo que las
    primeras corridas trajeron a L0 sólo se encuentra leyendo desde la primera
    de ellas; leer desde la corrida de hoy perdería los días que una corrida
    anterior trajo y no llegó a proyectar."""
    fila = conn.execute("SELECT min(empezada_en) FROM corrida").fetchone()
    assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
    return fila[0]


def sin_proyectar(conn: psycopg.Connection, *, fuente: str) -> tuple[str, ...]:
    """Los días por proyectar de la fila más nueva de la fuente; `()` si no hay
    ninguna. Cada fila lleva la lista entera hacia delante, así que la más
    nueva basta."""
    fila = conn.execute(
        "SELECT sin_proyectar FROM corrida_fuente"
        " WHERE fuente = %s ORDER BY corrida_id DESC LIMIT 1",
        (fuente,),
    ).fetchone()
    return tuple(fila[0]) if fila else ()


def avisos_anteriores(conn: psycopg.Connection) -> frozenset[str]:
    """Los `avisos` de la corrida más nueva que miró las fuentes: no fue
    rechazada y tiene alguna fila en `corrida_fuente`. Vacío si no hay ninguna.

    Por qué: una corrida rechazada, o una cuya copia de seguridad falló, acabó
    antes de mirar nada, así que sus avisos (ninguno, o sólo el de la copia) no
    deben borrar los de la anterior; si los borraran, la siguiente daría por
    nuevo cada aviso que seguía abierto."""
    fila = conn.execute(
        "SELECT c.avisos FROM corrida c WHERE c.resultado <> %s"
        " AND EXISTS (SELECT 1 FROM corrida_fuente f WHERE f.corrida_id = c.id)"
        " ORDER BY c.id DESC LIMIT 1",
        (RECHAZADA,),
    ).fetchone()
    return frozenset(fila[0]) if fila else frozenset()


def paradas_recientes(conn: psycopg.Connection, *, fuente: str, n: int) -> list[str | None]:
    """El `dia_parado` de las últimas `n` filas de la fuente, de la más nueva a
    la más vieja."""
    filas = conn.execute(
        "SELECT dia_parado FROM corrida_fuente"
        " WHERE fuente = %s ORDER BY corrida_id DESC LIMIT %s",
        (fuente, n),
    ).fetchall()
    return [fila[0] for fila in filas]


def semanal_hecha_desde(conn: psycopg.Connection, *, domingo: date) -> bool:
    """Si alguna corrida con `semanal` verdadero tiene `hoy >= domingo`.

    Por qué compara con `hoy` y no con `acabada_en`: `hoy` sale del `ahora` que
    inyectan las pruebas, y `acabada_en` es el reloj de la base, que no se
    puede mover (diseño de T2 §11, punto 2)."""
    fila = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM corrida WHERE semanal AND hoy >= %s)",
        (domingo,),
    ).fetchone()
    assert fila is not None
    return bool(fila[0])


def _motivo_de_no_leer(conn: psycopg.Connection) -> str | None:
    """`SIN_TABLA` o `SIN_PERMISO` si la web no puede leer `COLUMNAS_DE_LA_WEB`
    de `corrida`, `None` si puede.

    Por qué antes de seleccionar: un `SELECT` sin permiso lanza
    `InsufficientPrivilege` y haría de `/` un 500; una copia restaurada por una
    imagen anterior a T2c tiene la tabla y no la concesión."""
    fila = conn.execute(
        "SELECT bool_and(has_column_privilege(to_regclass('public.corrida'), c, 'SELECT'))"
        " FROM unnest(%s::text[]) AS c",
        (list(COLUMNAS_DE_LA_WEB),),
    ).fetchone()
    assert fila is not None
    if fila[0] is None:
        return SIN_TABLA
    return None if fila[0] else SIN_PERMISO


def sello(conn: psycopg.Connection) -> Sello:
    """El `Sello` de la copia a la que apunta `conn`: arranque del clúster, oid de
    la base y `id` de la corrida más nueva (`None` si no se puede leer o no hay).

    Por qué: la web compara dos sellos para saber si la copia cambió (una
    restauración cambia el oid, una corrida nueva el `id`). La transacción es del
    llamante."""
    fila = conn.execute(
        "SELECT pg_postmaster_start_time(),"
        " (SELECT oid::bigint FROM pg_database WHERE datname = current_database())"
    ).fetchone()
    assert fila is not None
    corrida = None
    if _motivo_de_no_leer(conn) is None:
        maximo = conn.execute("SELECT max(id) FROM corrida").fetchone()
        assert maximo is not None
        corrida = maximo[0]
    return Sello(arranque=fila[0], base=fila[1], corrida=corrida)


def ultima_corrida(conn: psycopg.Connection) -> UltimaCorrida | SinCorridas:
    """La corrida de `id` mayor, con el último día que cubrió la `al_dia` más
    nueva, y el `now()` de la base en esa transacción (`leida_en`), o
    `SinCorridas` con su motivo. Nunca lanza por falta de tabla o de permiso. La
    transacción es del llamante.

    Por qué `hoy - 1`: las ventanas de una corrida terminan en su `ayer`
    (`comandos/tuberia.py`, `_planear`), así que una corrida al día de `hoy`
    cubre hasta el día anterior."""
    motivo = _motivo_de_no_leer(conn)
    if motivo is not None:
        return SinCorridas(motivo)
    ultima = conn.execute(
        "SELECT acabada_en, resultado FROM corrida ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if ultima is None:
        return SinCorridas(VACIA)
    al_dia = conn.execute(
        "SELECT hoy FROM corrida WHERE resultado = %s ORDER BY id DESC LIMIT 1", (AL_DIA,)
    ).fetchone()
    ahora = conn.execute("SELECT now()").fetchone()
    assert ahora is not None      # un SELECT sin FROM siempre da una fila
    return UltimaCorrida(
        acabada_en=ultima[0],
        resultado=ultima[1],
        al_dia_hasta=al_dia[0] - timedelta(days=1) if al_dia else None,
        leida_en=ahora[0],
    )
