"""La dimensión de comprador del BOE: un `GROUP BY` sobre `contrato`
vigente que mantiene `organo` y `organo_grafia`.

Capa `db/`. Proyección **derivada y recomputable**, no un libro: su
historia ya está en la de `contrato`, y por eso no está versionada. No sale
a la red y no normaliza nada -- la clave es el `nif_organo` publicado.

Invariantes:
- Un órgano es un NIF tal y como la fuente lo escribe. `organo_raw` y
  `nuts_organo` no son columnas suyas: bajan a `organo_grafia`, una fila
  por combinación observada.
- Se reconstruye por upsert: nunca `DELETE`, nunca `TRUNCATE`. Lo que deja
  de aparecer conserva su fila, con sus recuentos a cero.
- Un contrato sin comprador se cuenta, nunca se descarta; es la segunda
  cuota de cobertura la que lo hace visible.
- Un resultado vacío o menguado es un error: no se escribe nada y no hay
  bandera para saltárselo.
- Varios `departamento_codigo` dentro de un órgano se rechazan si llevan a
  dominios distintos; no se arbitra. Si llevan al mismo, el órgano se
  escribe con el departamento vacío, ese dominio, y su NIF en la salida.
- Transacción: del llamante.

Spec: `docs/superpowers/specs/2026-09-22-unidad-s7-organo-design.md`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.dominio.convocante import AUSENTE, SEPARADOR
from boe_agent.dominio.dominio_politica import DOMINIO_SIN_MAPEAR, dominio_de
from boe_agent.dominio.errores import ErrorIngesta, ParadaDura
from boe_agent.dominio.nif import CIF

#: Proporción mínima de los recuentos vigentes anteriores que una pasada
#: tiene que conservar; por debajo, se rechaza entera. Política **de esta
#: dimensión**: el mismo suelo que el de convocantes sobre una población
#: de decenas de compradores, no de decenas de miles de entidades.
UMBRAL_MERMA_ORGANOS = 0.8

#: La clave del `pg_advisory_xact_lock` que serializa las proyecciones de
#: órganos entre sí. Literal fijo y nunca un `hash()` del nombre del
#: módulo: `hash()` depende de `PYTHONHASHSEED`, así que dos procesos
#: tomarían candados distintos y se creerían a salvo.
CLAVE_DE_CANDADO = 50_013_0001

_TABLA_CONTRATO = "contrato"
_TABLA_ORGANO = "organo"
_TABLA_GRAFIA = "organo_grafia"

#: Los nombres de las poblaciones que publica este módulo. Viajan dentro
#: de cada `Cuota` porque una cifra sin denominador ni población no afirma
#: nada comprobable: 18 sobre órganos y 18 sobre contratos son dos
#: afirmaciones distintas e indistinguibles al leerlas.
POBLACION_CONTRATOS_CON_ORGANO = (
    "contratos vigentes con órgano (contrato WHERE valid_to IS NULL AND "
    "nif_organo IS NOT NULL)"
)
POBLACION_CONTRATOS = (
    "contratos vigentes (contrato WHERE valid_to IS NULL), lleven comprador o no"
)
POBLACION_ORGANOS = "órganos vigentes de esta pasada (nif_organo distintos)"

#: La población de `cuota_retenidos_a_cero`: el numerador cuenta órganos que
#: **no** están en `POBLACION_ORGANOS` -- los retenidos a cero de esta
#: pasada --, así que compartir el denominador con las demás cuotas
#: publicaría una cifra que puede superar el 100 %. Nombre distinto a
#: propósito: no es un sinónimo de `POBLACION_ORGANOS`, es la unión de lo
#: visto y lo retenido.
POBLACION_ORGANOS_CONOCIDOS = (
    "órganos conocidos (vigentes y retenidos de nif_organo distintos)"
)


class DimensionVacia(ParadaDura):
    """La proyección produjo cero órganos y aplicarla vaciaría una
    dimensión que sostiene recuentos. No se escribe nada.

    Por qué: un lote vacío pondría a cero todos los recuentos y devolvería
    un reparto de aspecto normal. Proyectar sobre una base recién migrada
    **no** es este error: ahí no hay nada que destruir, y sin esa
    distinción la primera ejecución de todas no tendría camino de vuelta."""


class DimensionMenguada(ParadaDura):
    """La pasada conservaría menos recuentos vigentes de los que
    `UMBRAL_MERMA_ORGANOS` permite. No se escribe nada.

    Cuenta **supervivientes**: por órgano, lo que queda de lo que había,
    `min(antes, después)`. Un órgano nuevo no compensa a uno que se hunde.

    Por qué: `DimensionVacia` sólo ve el extremo, y una pasada que trae
    parte de los compradores no está vacía pero pone el resto a cero."""


class OrganoIncoherente(ErrorIngesta):
    """Las filas vigentes de un mismo `nif_organo` traen varios
    `departamento_codigo` que llevan a `dominio_politica` distintos. No se
    escribe nada, y la transacción del llamante sigue viva: se lanza antes
    de tocar la base.

    Por qué no se arbitra: elegir un código en silencio publicaría una
    atribución de dinero a un área de política pública que nadie ha
    comprobado. Por qué sólo cuando los dominios difieren: el departamento
    del órgano no se publica en ninguna vista, sólo su dominio, así que dos
    códigos del mismo dominio no mueven un euro de área. El primer caso
    real (`S2800568D`, `9589` y `9595`, ambos sin fila en el CSV) apareció
    al cargar marzo-junio de 2025; hasta entonces el conflicto era 0 de 26
    y 0 de 18."""


class Cuota(NamedTuple):
    """Una cifra publicada, con su denominador y el nombre de su población
    **pegados al valor**.

    Existe para que no se pueda publicar un porcentaje suelto.
    `numerador` y `denominador` son `int` para recuentos y `Decimal` para
    dinero -- nunca `float`, que para importes perdería exactitud."""

    numerador: int | Decimal
    denominador: int | Decimal
    poblacion: str

    @property
    def porcentaje(self) -> float | None:
        """`None` cuando el denominador es cero, **no** `0.0`.

        Por qué: una cuota sobre una población vacía no es "0 %", es una
        cuota sin denominador. Devolver cero publicaría una cifra
        tranquilizadora donde no hay nada medido."""
        if not self.denominador:
            return None
        return float(self.numerador) * 100 / float(self.denominador)


class ResultadoOrganos(NamedTuple):
    """El reparto de una pasada, con las ocho cuotas que publica:
    `cuota_cobertura`, `cuota_contratos_con_organo`, `cuota_nif_valido`,
    `cuota_con_dominio`, `cuota_con_varias_grafias`,
    `cuota_retenidos_a_cero`, `cuota_dominios_distintos` y
    `cuota_varios_departamentos`, más la lista de los órganos que cuenta
    la última, cada uno con sus códigos y su dominio.

    Las dos primeras son dos y no una a propósito: `nif_organo` es
    nullable, y fundirlas publicaría el 100 % sobre una tabla donde una
    décima parte de las filas no trae comprador."""

    contratos_vigentes: int
    contratos_con_organo: int
    organos_vigentes: int
    organos_nuevos: int
    organos_actualizados: int
    organos_retenidos_a_cero: int
    grafias_nuevas: int
    grafias_actualizadas: int
    grafias_retenidas_a_cero: int
    cuota_cobertura: Cuota
    cuota_contratos_con_organo: Cuota
    cuota_nif_valido: Cuota
    cuota_con_dominio: Cuota
    cuota_con_varias_grafias: Cuota
    cuota_retenidos_a_cero: Cuota
    cuota_dominios_distintos: Cuota
    cuota_varios_departamentos: Cuota
    organos_con_varios_departamentos: tuple[tuple[str, tuple[str, ...], int], ...]


_Grafia = tuple[str, str | None, str | None, str | None]


class _Organo:
    """Un órgano en construcción: lo que se sabe de él antes de
    escribirlo. No es parte de la API pública."""

    __slots__ = ("nif", "veces", "importe", "codigos", "grafias")

    def __init__(self, nif: str):
        self.nif = nif
        self.veces = 0
        self.importe = Decimal(0)
        self.codigos: set[str] = set()
        self.grafias: dict[_Grafia, int] = {}


def _exigir_transaccion(conn: psycopg.Connection, funcion: str) -> None:
    """Lanza `ValueError` si `conn.autocommit` es `True`. Precondición de
    todo lo que escribe aquí.

    Por qué: sin `autocommit=False` no hay transacción que el llamante
    controle, y la atomicidad "una proyección, un commit" dejaría de
    existir sin que nada fallara."""
    if conn.autocommit:
        raise ValueError(
            f"{funcion} exige conn.autocommit is False: la transacción es "
            f"del llamante, y sin ella una proyección a medias quedaría "
            f"escrita"
        )


def _tomar_el_candado(conn: psycopg.Connection) -> None:
    """Toma `pg_advisory_xact_lock(CLAVE_DE_CANDADO)`, que serializa las
    proyecciones entre sí. Candado **de transacción**: lo suelta el
    `COMMIT` o el `ROLLBACK` del llamante, también cuando esto lanza.

    Por qué: sin él dos pasadas concurrentes escriben las dos sin error y
    sin bloqueo -- bajo `READ COMMITTED` no hay fallo de serialización --
    y gana la última, con una lectura anterior a la escritura de la otra,
    sin que nadie pueda saberlo."""
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (CLAVE_DE_CANDADO,))


def _clave_de_grafia(grafia: _Grafia) -> str:
    """La misma cadena que calcula la columna generada `clave_grafia`, para
    poder comparar en Python lo almacenado con lo del lote sin releerlo."""
    return SEPARADOR.join(
        campo if campo is not None else AUSENTE for campo in grafia
    )


# --- lectura ------------------------------------------------------------------


def _contratos_vigentes(conn: psycopg.Connection) -> tuple[int, int]:
    """`(todos, los que traen comprador)` de `contrato` vigente, con su
    propia sentencia y ajenos al `GROUP BY` de `_agregado_de_l1`.
    Transacción: del llamante.

    Por qué no reutiliza la suma del agregado: numerador y denominador de
    `cuota_cobertura` tienen que venir de dos preguntas distintas a la
    base -- si comparten fuente, una fila que el agregado pierda por el
    camino desaparece de las dos cifras a la vez y la cuota nunca puede
    bajar del 100 %, por muchas filas huérfanas que haya."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*), count(nif_organo) FROM {t} "
                "WHERE valid_to IS NULL"
            ).format(t=sql.Identifier(_TABLA_CONTRATO))
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        todos, con_organo = fila
        return todos, con_organo


def _agregado_de_l1(conn: psycopg.Connection) -> list[tuple]:
    """Una fila por cuádruple CRUDO de comprador de `contrato` vigente, con
    su NIF, su recuento de adjudicaciones (una por adjudicatario) y su
    dinero **una vez por lote**. Es la entrada entera de la proyección.
    Transacción: del llamante. No sale a la red.

    Por qué una sola sentencia: la conexión está en `READ COMMITTED` y
    cada sentencia toma su propia instantánea, así que repartir las cifras
    entre varias lecturas publicaría un reparto del que no hubo ningún
    instante en que todo fuera cierto a la vez.

    Por qué `sum(importe_lote) FILTER (WHERE representa_al_lote)` y no la
    suma de `importe_adjudicacion` (S9c, DS9c-2): un lote con varios
    adjudicatarios repite su importe en cada fila, y sumar las filas lo
    contaría tantas veces como ganadores. `representa_al_lote` es cierta en
    una sola fila por lote y el cuádruple de comprador es del anuncio, o
    sea constante dentro del lote, así que cada lote cae entero en un
    cuádruple."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT nif_organo, organo_raw, nuts_organo, "
            "       departamento_codigo, departamento_raw, "
            "       count(*) AS veces, "
            "       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0) "
            "         AS importe "
            "FROM v_adjudicacion WHERE nif_organo IS NOT NULL "
            "GROUP BY nif_organo, organo_raw, nuts_organo, "
            "         departamento_codigo, departamento_raw"
        )
        return cur.fetchall()


def _organos_almacenados(conn: psycopg.Connection) -> dict[str, int]:
    """`nif_organo -> contratos_vigentes` de lo que ya hay en la dimensión.
    Transacción: del llamante."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT nif_organo, contratos_vigentes FROM {t}").format(
                t=sql.Identifier(_TABLA_ORGANO)
            )
        )
        return dict(cur.fetchall())


def _grafias_almacenadas(conn: psycopg.Connection) -> dict[tuple[str, str], int]:
    """`(nif_organo, clave_grafia) -> veces` de lo que ya hay. El par es el
    grano de la tabla (`organo_grafia_grano`), así que la clave sola no
    identificaría una fila. Transacción: del llamante."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT nif_organo, clave_grafia, veces FROM {t}").format(
                t=sql.Identifier(_TABLA_GRAFIA)
            )
        )
        return {(nif, clave): veces for nif, clave, veces in cur.fetchall()}


# --- el pliegue ---------------------------------------------------------------


def _plegar(agregado: list[tuple]) -> dict[str, _Organo]:
    """Del agregado de cuádruples crudos a los órganos, por su NIF
    publicado. Lanza `OrganoIncoherente` si dentro de uno hay códigos de
    departamento que llevan a dominios distintos. No toca la base y no sale
    a la red.

    Por qué se ordena aquí y no en SQL: `ORDER BY` depende de la colación
    de la base, así que la misma tabla proyectada en dos bases daría dos
    órdenes. El orden de puntos de código de Python es el mismo en todas,
    y sin él la dimensión no sería recomputable."""
    organos: dict[str, _Organo] = {}
    for nif, nombre, nuts, dep_codigo, dep_raw, veces, importe in agregado:
        organo = organos.setdefault(nif, _Organo(nif))
        organo.veces += veces
        organo.importe += importe
        if dep_codigo is not None:
            organo.codigos.add(dep_codigo)
        organo.grafias[(nombre, nuts, dep_codigo, dep_raw)] = veces
    for organo in organos.values():
        _exigir_un_solo_dominio(organo)
    return dict(sorted(organos.items()))


def _exigir_un_solo_dominio(organo: _Organo) -> None:
    """Lanza `OrganoIncoherente` si los `departamento_codigo` de `organo`
    llevan a más de un `dominio_politica`. No toca la base.

    Por qué el dominio y no el código: es el dominio lo que atribuye dinero
    a un área de política pública. Dos códigos que dan el mismo no tienen
    nada que arbitrar; dos que dan dominios distintos no tienen un valor
    correcto que elegir."""
    dominios = {dominio_de(codigo) for codigo in organo.codigos}
    if len(dominios) <= 1:
        return
    encontrados = ", ".join(
        f"{codigo} (dominio {dominio_de(codigo)})" for codigo in sorted(organo.codigos)
    )
    raise OrganoIncoherente(
        f"el órgano {organo.nif} sostiene {len(organo.codigos)} valores "
        f"distintos de departamento_codigo en sus filas vigentes, de "
        f"{len(dominios)} dominios distintos: {encontrados}. No se escribe "
        f"nada y no se arbitra: elegir uno publicaría una atribución de "
        f"dinero a un área de política pública que nadie ha comprobado"
    )


# --- las guardas --------------------------------------------------------------


def _verificar_no_vacia(
    con_organo: int, organos: dict[str, _Organo], sostenidos: int
) -> None:
    if organos:
        return
    if con_organo > 0:
        raise DimensionVacia(
            f"la proyección salió vacía sobre {con_organo} contratos "
            f"vigentes con comprador: cada uno de ellos trae un "
            f"nif_organo, así que cero órganos vigentes es un fallo de la "
            f"proyección, no la orden de vaciar la dimensión"
        )
    if sostenidos > 0:
        raise DimensionVacia(
            f"ningún contrato vigente trae comprador y la dimensión "
            f"sostiene {sostenidos} recuentos de contratos repartidos "
            f"entre sus órganos vigentes: aplicar esto los pondría todos a "
            f"cero y devolvería un reparto de aspecto normal. No se "
            f"escribe nada"
        )


def _verificar_no_menguada(supervivientes: int, anteriores: int) -> None:
    """Lanza `DimensionMenguada` si los recuentos supervivientes bajan de
    `UMBRAL_MERMA_ORGANOS` por los anteriores. No toca la base.

    Por qué superviviente es `min(antes, después)` y no "estar en el
    lote": contando un NIF como superviviente por aparecer, dejar vivo un
    solo contrato de cada órgano hundía los recuentos sin que la guarda
    dijera nada."""
    if supervivientes >= UMBRAL_MERMA_ORGANOS * anteriores:
        return
    raise DimensionMenguada(
        f"la pasada conserva {supervivientes} de los {anteriores} recuentos "
        f"de contratos vigentes que sostenían los órganos vigentes de la "
        f"dimensión, por debajo del {UMBRAL_MERMA_ORGANOS:.0%} que exige "
        f"UMBRAL_MERMA_ORGANOS. No se escribe nada: dejar la dimensión "
        f"desactualizada es preferible a dejarla vaciada. No hay ninguna "
        f"bandera para saltarse esto"
    )


# --- escritura ----------------------------------------------------------------


def _upsert_organos(conn: psycopg.Connection, organos: dict[str, _Organo]) -> None:
    """Upsert, nunca `TRUNCATE` ni `DELETE`. Arbitra por `ON CONFLICT
    (nif_organo)`, que es la clave primaria y la única columna que la
    fuente publica. Transacción: del llamante.

    #: `organo.grafias` es el recuento de grafías **vigentes de esta
    #: pasada**, no de las filas que sostiene `organo_grafia`: una grafía
    #: que deja de aparecer se retiene allí a cero y no se resta aquí."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (nif_organo, departamento_codigo, "
                "  dominio_politica, contratos_vigentes, "
                "  importe_adjudicacion_vigente, grafias) "
                "VALUES (%(nif)s, %(departamento)s, %(dominio)s, %(veces)s, "
                "        %(importe)s, %(grafias)s) "
                "ON CONFLICT (nif_organo) DO UPDATE SET "
                "  departamento_codigo = EXCLUDED.departamento_codigo, "
                "  dominio_politica = EXCLUDED.dominio_politica, "
                "  contratos_vigentes = EXCLUDED.contratos_vigentes, "
                "  importe_adjudicacion_vigente = "
                "    EXCLUDED.importe_adjudicacion_vigente, "
                "  grafias = EXCLUDED.grafias"
            ).format(t=sql.Identifier(_TABLA_ORGANO)),
            [
                {
                    "nif": organo.nif,
                    "departamento": _departamento_de(organo),
                    "dominio": _dominio_del_organo(organo),
                    "veces": organo.veces,
                    "importe": organo.importe,
                    "grafias": len(organo.grafias),
                }
                for organo in organos.values()
            ],
        )


def _departamento_de(organo: _Organo) -> str | None:
    """El único `departamento_codigo` del órgano, o `None` si ninguna de
    sus filas lo publicó o si publicaron varios. No toca la base.

    Por qué `None` con varios: `_exigir_un_solo_dominio` ya ha corrido, así
    que todos llevan al mismo dominio, pero quedarse con uno sería elegir
    un ministerio. Los códigos siguen en `organo_grafia`."""
    if len(organo.codigos) != 1:
        return None
    return next(iter(organo.codigos))


def _dominio_del_organo(organo: _Organo) -> int:
    """El `dominio_politica` del órgano: el de sus códigos, que tras
    `_exigir_un_solo_dominio` es uno solo, o el de ningún código si no
    publicó ninguno. No toca la base.

    Por qué no `dominio_de(_departamento_de(organo))`: con varios códigos el
    departamento es `None`, y `dominio_de(None)` daría el centinela de sin
    mapear aunque los códigos sí mapeen."""
    if not organo.codigos:
        return dominio_de(None)
    return dominio_de(min(organo.codigos))


def _retener_organos_a_cero(conn: psycopg.Connection, nifs: list[str]) -> None:
    """Un órgano que ya no lleva ninguna fila vigente **conserva su fila** y
    se queda con sus recuentos a cero. `grafias` no se toca: la tabla exige
    `grafias >= 1` y las grafías siguen ahí, retenidas.
    Transacción: del llamante."""
    if not nifs:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "UPDATE {t} SET contratos_vigentes = 0, "
                "  importe_adjudicacion_vigente = 0 WHERE nif_organo = ANY(%s)"
            ).format(t=sql.Identifier(_TABLA_ORGANO)),
            (nifs,),
        )


def _upsert_grafias(conn: psycopg.Connection, organos: dict[str, _Organo]) -> None:
    """Las grafías crudas de esta pasada, con su recuento. Se escriben
    después de `organo` porque la FK apunta allí.
    Transacción: del llamante."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (nif_organo, organo_raw, nuts_raw, "
                "  departamento_codigo_raw, departamento_raw, veces) "
                "VALUES (%(nif)s, %(nombre)s, %(nuts)s, %(dep_codigo)s, "
                "        %(dep_raw)s, %(veces)s) "
                "ON CONFLICT (nif_organo, clave_grafia) "
                "DO UPDATE SET veces = EXCLUDED.veces"
            ).format(t=sql.Identifier(_TABLA_GRAFIA)),
            [
                {
                    "nif": organo.nif,
                    "nombre": grafia[0],
                    "nuts": grafia[1],
                    "dep_codigo": grafia[2],
                    "dep_raw": grafia[3],
                    "veces": veces,
                }
                for organo in organos.values()
                for grafia, veces in organo.grafias.items()
            ],
        )


def _retener_grafias_a_cero(
    conn: psycopg.Connection, claves: list[tuple[str, str]]
) -> None:
    """Una grafía que deja de observarse conserva su fila con `veces = 0`;
    el esquema admite el cero explícitamente para que sea escribible.
    Transacción: del llamante."""
    if not claves:
        return
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "UPDATE {t} SET veces = 0 "
                "WHERE nif_organo = %s AND clave_grafia = %s"
            ).format(t=sql.Identifier(_TABLA_GRAFIA)),
            claves,
        )


# --- la proyección ------------------------------------------------------------


def proyectar_organos(conn: psycopg.Connection) -> ResultadoOrganos:
    """Recomputa la dimensión entera desde `contrato` vigente y devuelve el
    reparto con sus ocho cuotas (ver `ResultadoOrganos`).

    Exige `conn.autocommit is False`. Transacción: del llamante, que
    también suelta el candado; esta función no comitea ni deshace. Las
    tres guardas -- departamentos de dominios distintos, dimensión vacía
    y dimensión menguada -- corren antes de escribir nada. Lanza `OrganoIncoherente`,
    `DimensionVacia` o `DimensionMenguada`. No sale a la red.

    Por qué sobre toda la tabla vigente y no sobre una ventana: los
    recuentos son de toda la población vigente, así que una pasada por día
    tendría que releerla entera igual, y una incremental daría cifras
    correctas sólo si se han proyectado todas las ventanas, en orden y sin
    repetir."""
    _exigir_transaccion(conn, "proyectar_organos")
    _tomar_el_candado(conn)

    agregado = _agregado_de_l1(conn)
    contratos_totales, contratos_con_organo = _contratos_vigentes(conn)
    almacenados = _organos_almacenados(conn)
    grafias_previas = _grafias_almacenadas(conn)

    organos = _plegar(agregado)

    anteriores = sum(almacenados.values())
    _verificar_no_vacia(contratos_con_organo, organos, anteriores)
    supervivientes = sum(
        min(veces, organos[nif].veces if nif in organos else 0)
        for nif, veces in almacenados.items()
    )
    _verificar_no_menguada(supervivientes, anteriores)

    ausentes = [
        nif
        for nif, veces in almacenados.items()
        if nif not in organos and veces > 0
    ]
    del_lote = {
        (organo.nif, _clave_de_grafia(grafia))
        for organo in organos.values()
        for grafia in organo.grafias
    }
    grafias_a_cero = [
        clave
        for clave, veces in grafias_previas.items()
        if clave not in del_lote and veces > 0
    ]

    _upsert_organos(conn, organos)
    _retener_organos_a_cero(conn, ausentes)
    _upsert_grafias(conn, organos)
    _retener_grafias_a_cero(conn, grafias_a_cero)

    dominios = {_dominio_del_organo(o) for o in organos.values()}
    con_dominio = sum(1 for o in organos.values()
                      if _dominio_del_organo(o) != DOMINIO_SIN_MAPEAR)
    varios = tuple(
        (o.nif, tuple(sorted(o.codigos)), _dominio_del_organo(o))
        for o in organos.values()
        if len(o.codigos) > 1
    )
    con_nif_valido = sum(1 for nif in organos if CIF.match(nif))
    con_varias = sum(1 for o in organos.values() if len(o.grafias) > 1)
    cubiertos = sum(o.veces for o in organos.values())
    return ResultadoOrganos(
        contratos_vigentes=contratos_totales,
        contratos_con_organo=contratos_con_organo,
        organos_vigentes=len(organos),
        organos_nuevos=len(set(organos) - set(almacenados)),
        organos_actualizados=len(set(organos) & set(almacenados)),
        organos_retenidos_a_cero=len(ausentes),
        grafias_nuevas=len(del_lote - set(grafias_previas)),
        grafias_actualizadas=len(del_lote & set(grafias_previas)),
        grafias_retenidas_a_cero=len(grafias_a_cero),
        cuota_cobertura=Cuota(
            cubiertos, contratos_con_organo, POBLACION_CONTRATOS_CON_ORGANO
        ),
        cuota_contratos_con_organo=Cuota(
            contratos_con_organo, contratos_totales, POBLACION_CONTRATOS
        ),
        cuota_nif_valido=Cuota(con_nif_valido, len(organos), POBLACION_ORGANOS),
        cuota_con_dominio=Cuota(con_dominio, len(organos), POBLACION_ORGANOS),
        cuota_con_varias_grafias=Cuota(con_varias, len(organos), POBLACION_ORGANOS),
        cuota_retenidos_a_cero=Cuota(
            len(ausentes), len(organos) + len(ausentes), POBLACION_ORGANOS_CONOCIDOS
        ),
        cuota_dominios_distintos=Cuota(
            len(dominios), len(organos), POBLACION_ORGANOS
        ),
        cuota_varios_departamentos=Cuota(len(varios), len(organos), POBLACION_ORGANOS),
        organos_con_varios_departamentos=varios,
    )
