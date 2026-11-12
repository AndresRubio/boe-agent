"""La dimensión de pagador de BDNS: un `GROUP BY` sobre `concesion` vigente
que mantiene `convocante` y `convocante_grafia`.

Capa `db/`. Proyección **derivada y recomputable**, no un libro: su
historia ya está en la de `concesion`, y por eso no está versionada. No
sale a la red y no normaliza aquí -- la clave la da `dominio.convocante`.

Invariantes:
- Un convocante es un triple de niveles normalizado. Nunca se emparejan
  dos convocantes por parecido: la clave es una función de un solo triple.
- Se reconstruye por upsert: nunca `DELETE`, nunca `TRUNCATE`. Lo que deja
  de aparecer conserva su fila, con sus recuentos a cero.
- Un resultado vacío o menguado es un error: no se escribe nada y no hay
  bandera para saltárselo.
- Un `codigo_invente` en conflicto dentro de un convocante no se arbitra:
  el convocante se escribe sin código y se lista en `incoherentes`.
- Transacción: del llamante.

Spec: `docs/superpowers/specs/storage/01-model.md`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.dominio.convocante import AUSENTE, SEPARADOR, clave_convocante
from boe_agent.dominio.errores import ParadaDura

#: Proporción mínima de los recuentos vigentes anteriores que una pasada
#: tiene que conservar; por debajo, se rechaza entera. Política **de esta
#: dimensión**: sobre 421 pagadores la misma proporción es un suelo mucho
#: más bajo en valor absoluto que sobre las decenas de miles de `entidad`.
UMBRAL_MERMA_CONVOCANTES = 0.8

#: La clave del `pg_advisory_xact_lock` que serializa las proyecciones de
#: convocantes entre sí. Literal fijo y nunca un `hash()` del nombre del
#: módulo: `hash()` depende de `PYTHONHASHSEED`, así que dos procesos
#: tomarían candados distintos y se creerían a salvo.
CLAVE_DE_CANDADO = 50_012_0001

_TABLA_CONCESION = "concesion"
_TABLA_CONVOCANTE = "convocante"
_TABLA_GRAFIA = "convocante_grafia"

#: Los nombres de las poblaciones que publica este módulo. Viajan dentro
#: de cada `Cuota` porque una cifra sin denominador ni población no afirma
#: nada comprobable: 66 sobre convocantes y 66 sobre concesiones son dos
#: afirmaciones distintas e indistinguibles al leerlas.
POBLACION_CONCESIONES = (
    "concesiones vigentes de BDNS (concesion WHERE valid_to IS NULL), "
    "no registros recibidos de la API"
)
POBLACION_CONVOCANTES = (
    "convocantes vigentes de esta pasada (triples distintos tras normalizar)"
)
POBLACION_RECUENTOS = (
    "recuentos de concesiones vigentes que la dimensión sostenía antes de "
    "esta pasada (suma de convocante.concesiones_vigentes)"
)


class DimensionVacia(ParadaDura):
    """La proyección produjo cero convocantes y aplicarla vaciaría una
    dimensión que sostiene recuentos. No se escribe nada.

    Por qué: un lote vacío pondría a cero todos los recuentos y devolvería
    un reparto de aspecto normal. Proyectar sobre una base recién migrada
    **no** es este error: ahí no hay nada que destruir, y sin esa
    distinción la primera ejecución de todas no tendría camino de vuelta."""


class DimensionMenguada(ParadaDura):
    """La pasada conservaría menos recuentos vigentes de los que
    `UMBRAL_MERMA_CONVOCANTES` permite. No se escribe nada.

    Cuenta **supervivientes**: por convocante, lo que queda de lo que
    había, `min(antes, después)`. Un convocante nuevo no compensa a uno
    que se hunde.

    Por qué: `DimensionVacia` sólo ve el extremo, y una pasada que trae
    parte de los pagadores no está vacía pero pone el resto a cero."""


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


class ResultadoConvocantes(NamedTuple):
    """El reparto de una pasada, con las cinco cuotas que publica:
    `cuota_cobertura`, `cuota_con_codigo_invente`,
    `cuota_con_varias_grafias`, `cuota_recuentos_conservados` y
    `cuota_incoherentes`, más la lista `incoherentes` de los convocantes que
    cuenta la última, cada uno con sus niveles y sus códigos.

    Un convocante con dos `codigo_invente` se escribe sin código: entra en
    `cuota_incoherentes` y en `incoherentes`, y no en
    `cuota_con_codigo_invente`, que cuenta los códigos escritos.

    `niveles1_distintos` viaja aquí porque `0012` no cierra el conjunto de
    primeros niveles con un CHECK: publicarlo es lo que hace visible un
    quinto valor el día que la fuente lo publique."""

    concesiones_vigentes: int
    convocantes_vigentes: int
    convocantes_nuevos: int
    convocantes_actualizados: int
    convocantes_retenidos_a_cero: int
    grafias_nuevas: int
    grafias_actualizadas: int
    grafias_retenidas_a_cero: int
    niveles1_distintos: int
    cuota_cobertura: Cuota
    cuota_con_codigo_invente: Cuota
    cuota_con_varias_grafias: Cuota
    cuota_recuentos_conservados: Cuota
    cuota_incoherentes: Cuota
    incoherentes: tuple[tuple[str, tuple[str, ...]], ...]


class _Convocante:
    """Un convocante en construcción: lo que se sabe de él antes de
    escribirlo. No es parte de la API pública."""

    __slots__ = ("clave", "niveles", "veces", "ayuda", "codigos", "grafias")

    def __init__(self, clave: str, niveles: tuple[str, str | None, str | None]):
        self.clave = clave
        self.niveles = niveles
        self.veces = 0
        self.ayuda = Decimal(0)
        self.codigos: set[str] = set()
        self.grafias: dict[tuple[str, str | None, str | None], int] = {}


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


def _clave_de_grafia(triple: tuple[str, str | None, str | None]) -> str:
    """La misma cadena que calcula la columna generada `clave_grafia`, para
    poder comparar en Python lo almacenado con lo del lote sin releerlo."""
    nivel1, nivel2, nivel3 = triple
    return SEPARADOR.join(
        (nivel1, nivel2 if nivel2 is not None else AUSENTE,
         nivel3 if nivel3 is not None else AUSENTE)
    )


# --- lectura ------------------------------------------------------------------


def _concesiones_vigentes(conn: psycopg.Connection) -> int:
    """El recuento de `concesion` vigente, con su propia sentencia y
    ajeno al `GROUP BY` de `_agregado_de_l1`. Transacción: del llamante.

    Por qué no reutiliza la suma del agregado: numerador y denominador de
    `cuota_cobertura` tienen que venir de dos preguntas distintas a la
    base -- si comparten fuente, una fila que el agregado pierda por el
    camino desaparece de las dos cifras a la vez y la cuota nunca puede
    bajar del 100 %, por muchas filas huérfanas que haya."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT count(*) FROM {t} WHERE valid_to IS NULL").format(
                t=sql.Identifier(_TABLA_CONCESION)
            )
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        return fila[0]


def _agregado_de_l1(conn: psycopg.Connection) -> list[tuple]:
    """Una fila por triple CRUDO de `concesion` vigente, con su recuento,
    su suma de `ayuda_equivalente` y sus `codigo_invente` distintos. Es la
    entrada entera de la proyección. Transacción: del llamante.
    No sale a la red.

    Por qué una sola sentencia: la conexión está en `READ COMMITTED` y
    cada sentencia toma su propia instantánea, así que repartir las cifras
    entre varias lecturas publicaría un reparto del que no hubo ningún
    instante en que todo fuera cierto a la vez."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT nivel1, nivel2, nivel3, "
                "       count(*) AS veces, "
                "       sum(ayuda_equivalente) AS ayuda, "
                "       array_agg(DISTINCT codigo_invente) "
                "         FILTER (WHERE codigo_invente IS NOT NULL) AS codigos "
                "FROM {t} WHERE valid_to IS NULL "
                "GROUP BY nivel1, nivel2, nivel3"
            ).format(t=sql.Identifier(_TABLA_CONCESION))
        )
        return cur.fetchall()


def _convocantes_almacenados(conn: psycopg.Connection) -> dict[str, tuple[int, int]]:
    """`clave -> (id, concesiones_vigentes)` de lo que ya hay en la
    dimensión. Transacción: del llamante."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT clave, id, concesiones_vigentes FROM {t}").format(
                t=sql.Identifier(_TABLA_CONVOCANTE)
            )
        )
        return {clave: (id_, veces) for clave, id_, veces in cur.fetchall()}


def _grafias_almacenadas(conn: psycopg.Connection) -> dict[str, int]:
    """`clave_grafia -> veces` de lo que ya hay. La clave es única sobre
    toda la tabla (`convocante_grafia_por_triple`), así que no hace falta
    llevar el convocante para identificarla. Transacción: del llamante."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT clave_grafia, veces FROM {t}").format(
                t=sql.Identifier(_TABLA_GRAFIA)
            )
        )
        return dict(cur.fetchall())


# --- el pliegue ---------------------------------------------------------------


def _plegar(agregado: list[tuple]) -> dict[str, _Convocante]:
    """Del agregado de triples crudos a los convocantes, por su clave
    normalizada. No toca la base y no sale a la red.

    Por qué se ordena aquí y no en SQL: `ORDER BY` depende de la colación
    de la base, así que la misma tabla proyectada en dos bases daría dos
    órdenes. El orden de puntos de código de Python es el mismo en todas,
    y sin él la dimensión no sería recomputable."""
    convocantes: dict[str, _Convocante] = {}
    for nivel1, nivel2, nivel3, veces, ayuda, codigos in agregado:
        niveles = clave_convocante(nivel1, nivel2, nivel3)
        clave = _clave_de_grafia(niveles)
        convocante = convocantes.setdefault(clave, _Convocante(clave, niveles))
        convocante.veces += veces
        convocante.ayuda += ayuda
        convocante.codigos.update(codigos or ())
        convocante.grafias[(nivel1, nivel2, nivel3)] = veces
    return dict(sorted(convocantes.items()))


def _es_incoherente(convocante: _Convocante) -> bool:
    """¿Trae `convocante` dos o más códigos INVENTE? No hay entre cuáles
    elegir, y se escribe sin código (diseño T1 §2.11). No toca la base."""
    return len(convocante.codigos) > 1


def _codigo_de(convocante: _Convocante) -> str | None:
    """El `codigo_invente` que se escribe para `convocante`: el único que
    traen sus filas, o ninguno si no traen ninguno o traen varios. No toca la
    base.

    Por qué ninguno con varios: elegir uno publicaría un puente hacia INVENTE
    que nadie ha comprobado, y negarse a escribir congelaba la dimensión entera
    (B12, diseño T1 §2.11). `convocante` no tiene `dominio_politica`, así que
    sin código es lo único que se puede dejar sin mapear."""
    return None if _es_incoherente(convocante) else next(iter(convocante.codigos), None)


# --- las guardas --------------------------------------------------------------


def _verificar_no_vacia(
    vigentes: int, convocantes: dict[str, _Convocante], sostenidos: int
) -> None:
    if convocantes:
        return
    if vigentes > 0:
        raise DimensionVacia(
            f"la proyección salió vacía sobre {vigentes} concesiones "
            f"vigentes: toda fila vigente trae nivel1, así que cero "
            f"convocantes vigentes es un fallo de la proyección, no la "
            f"orden de vaciar la dimensión"
        )
    if sostenidos > 0:
        raise DimensionVacia(
            f"no hay ninguna concesión vigente y la dimensión sostiene "
            f"{sostenidos} recuentos de concesiones repartidos entre sus "
            f"convocantes vigentes: aplicar esto los pondría todos a cero y "
            f"devolvería un reparto de aspecto normal. No se escribe nada"
        )


def _verificar_no_menguada(supervivientes: int, anteriores: int) -> None:
    """Lanza `DimensionMenguada` si los recuentos supervivientes bajan de
    `UMBRAL_MERMA_CONVOCANTES` por los anteriores. No toca la base.

    Por qué superviviente es `min(antes, después)` y no "estar en el
    lote": contando una clave como superviviente por aparecer, dejar viva
    una sola concesión de cada convocante hundía los recuentos sin que la
    guarda dijera nada."""
    if supervivientes >= UMBRAL_MERMA_CONVOCANTES * anteriores:
        return
    raise DimensionMenguada(
        f"la pasada conserva {supervivientes} de los {anteriores} recuentos "
        f"de concesiones vigentes que sostenían los convocantes vigentes de "
        f"la dimensión, por debajo del {UMBRAL_MERMA_CONVOCANTES:.0%} que "
        f"exige UMBRAL_MERMA_CONVOCANTES. No se escribe nada: dejar la "
        f"dimensión desactualizada es preferible a dejarla vaciada. No hay "
        f"ninguna bandera para saltarse esto"
    )


# --- escritura ----------------------------------------------------------------


def _upsert_convocantes(
    conn: psycopg.Connection, convocantes: dict[str, _Convocante]
) -> None:
    """Upsert, nunca `TRUNCATE` ni `DELETE`. Arbitra por `ON CONFLICT
    (clave)`, la única columna sobre la que se puede arbitrar: `clave` es
    generada y por eso ningún INSERT puede escribirla distinta.
    Transacción: del llamante."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (nivel1, nivel2, nivel3, codigo_invente, "
                "  concesiones_vigentes, ayuda_equivalente_vigente, grafias) "
                "VALUES (%(nivel1)s, %(nivel2)s, %(nivel3)s, %(codigo)s, "
                "        %(veces)s, %(ayuda)s, %(grafias)s) "
                "ON CONFLICT (clave) DO UPDATE SET "
                "  codigo_invente = EXCLUDED.codigo_invente, "
                "  concesiones_vigentes = EXCLUDED.concesiones_vigentes, "
                "  ayuda_equivalente_vigente = EXCLUDED.ayuda_equivalente_vigente, "
                "  grafias = EXCLUDED.grafias"
            ).format(t=sql.Identifier(_TABLA_CONVOCANTE)),
            [
                {
                    "nivel1": c.niveles[0],
                    "nivel2": c.niveles[1],
                    "nivel3": c.niveles[2],
                    "codigo": _codigo_de(c),
                    "veces": c.veces,
                    "ayuda": c.ayuda,
                    "grafias": len(c.grafias),
                }
                for c in convocantes.values()
            ],
        )


def _retener_convocantes_a_cero(conn: psycopg.Connection, claves: list[str]) -> None:
    """Un convocante que ya no lleva ninguna fila vigente **conserva su
    fila** y se queda con sus recuentos a cero. `grafias` no se toca: la
    tabla exige `grafias >= 1` y las grafías siguen ahí, retenidas.
    Transacción: del llamante."""
    if not claves:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "UPDATE {t} SET concesiones_vigentes = 0, "
                "  ayuda_equivalente_vigente = 0 WHERE clave = ANY(%s)"
            ).format(t=sql.Identifier(_TABLA_CONVOCANTE)),
            (claves,),
        )


def _ids_por_clave(conn: psycopg.Connection) -> dict[str, int]:
    """`clave -> id` de todo lo que ya hay en `convocante`, para poder
    escribir las grafías de esta pasada contra el `id` de su convocante.
    Transacción: del llamante.

    Por qué se relee después del upsert: los convocantes nuevos de esta
    pasada aún no tenían `id` antes de escribirse."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT clave, id FROM {t}").format(
                t=sql.Identifier(_TABLA_CONVOCANTE)
            )
        )
        return dict(cur.fetchall())


def _upsert_grafias(
    conn: psycopg.Connection,
    convocantes: dict[str, _Convocante],
    ids: dict[str, int],
) -> None:
    """Las grafías crudas de esta pasada, con su recuento.
    Transacción: del llamante."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (convocante_id, nivel1_raw, nivel2_raw, "
                "  nivel3_raw, veces) "
                "VALUES (%(id)s, %(n1)s, %(n2)s, %(n3)s, %(veces)s) "
                "ON CONFLICT (convocante_id, clave_grafia) "
                "DO UPDATE SET veces = EXCLUDED.veces"
            ).format(t=sql.Identifier(_TABLA_GRAFIA)),
            [
                {
                    "id": ids[convocante.clave],
                    "n1": triple[0],
                    "n2": triple[1],
                    "n3": triple[2],
                    "veces": veces,
                }
                for convocante in convocantes.values()
                for triple, veces in convocante.grafias.items()
            ],
        )


def _retener_grafias_a_cero(conn: psycopg.Connection, claves: list[str]) -> None:
    """Una grafía que deja de observarse conserva su fila con `veces = 0`;
    el esquema admite el cero explícitamente para que sea escribible.
    Transacción: del llamante."""
    if not claves:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("UPDATE {t} SET veces = 0 WHERE clave_grafia = ANY(%s)").format(
                t=sql.Identifier(_TABLA_GRAFIA)
            ),
            (claves,),
        )


# --- la proyección ------------------------------------------------------------


def proyectar_convocantes(conn: psycopg.Connection) -> ResultadoConvocantes:
    """Recomputa la dimensión entera desde `concesion` vigente y devuelve
    el reparto con sus cinco cuotas (ver `ResultadoConvocantes`).

    Exige `conn.autocommit is False`. Transacción: del llamante, que
    también suelta el candado; esta función no comitea ni deshace. Las
    dos guardas (dimensión vacía y dimensión menguada) corren antes de
    escribir nada. Lanza `DimensionVacia` o `DimensionMenguada`. Un
    convocante con dos códigos INVENTE no detiene la pasada: se escribe sin
    código y se lista en `incoherentes`. No sale a la red.

    Por qué sobre toda la tabla vigente y no sobre una ventana: los
    recuentos son de toda la población vigente, así que una pasada por día
    tendría que releerla entera igual, y una incremental daría cifras
    correctas sólo si se han proyectado todas las ventanas, en orden y sin
    repetir."""
    _exigir_transaccion(conn, "proyectar_convocantes")
    _tomar_el_candado(conn)

    agregado = _agregado_de_l1(conn)
    concesiones_totales = _concesiones_vigentes(conn)
    almacenados = _convocantes_almacenados(conn)
    grafias_previas = _grafias_almacenadas(conn)

    convocantes = _plegar(agregado)
    vigentes = sum(fila[3] for fila in agregado)

    anteriores = sum(veces for _id, veces in almacenados.values())
    _verificar_no_vacia(vigentes, convocantes, anteriores)
    supervivientes = sum(
        min(veces, convocantes[clave].veces if clave in convocantes else 0)
        for clave, (_id, veces) in almacenados.items()
    )
    _verificar_no_menguada(supervivientes, anteriores)

    ausentes = [
        clave
        for clave, (_id, veces) in almacenados.items()
        if clave not in convocantes and veces > 0
    ]
    del_lote = {
        _clave_de_grafia(triple)
        for convocante in convocantes.values()
        for triple in convocante.grafias
    }
    grafias_a_cero = [
        clave
        for clave, veces in grafias_previas.items()
        if clave not in del_lote and veces > 0
    ]

    _upsert_convocantes(conn, convocantes)
    _retener_convocantes_a_cero(conn, ausentes)
    _upsert_grafias(conn, convocantes, _ids_por_clave(conn))
    _retener_grafias_a_cero(conn, grafias_a_cero)

    con_codigo = sum(1 for c in convocantes.values() if _codigo_de(c) is not None)
    incoherentes = tuple(
        (" / ".join(n or "(ausente)" for n in c.niveles), tuple(sorted(c.codigos)))
        for c in convocantes.values()
        if _es_incoherente(c)
    )
    con_varias = sum(1 for c in convocantes.values() if len(c.grafias) > 1)
    cubiertas = sum(c.veces for c in convocantes.values())
    return ResultadoConvocantes(
        concesiones_vigentes=vigentes,
        convocantes_vigentes=len(convocantes),
        convocantes_nuevos=len(set(convocantes) - set(almacenados)),
        convocantes_actualizados=len(set(convocantes) & set(almacenados)),
        convocantes_retenidos_a_cero=len(ausentes),
        grafias_nuevas=len(del_lote - set(grafias_previas)),
        grafias_actualizadas=len(del_lote & set(grafias_previas)),
        grafias_retenidas_a_cero=len(grafias_a_cero),
        niveles1_distintos=len({c.niveles[0] for c in convocantes.values()}),
        cuota_cobertura=Cuota(cubiertas, concesiones_totales, POBLACION_CONCESIONES),
        cuota_con_codigo_invente=Cuota(
            con_codigo, len(convocantes), POBLACION_CONVOCANTES
        ),
        cuota_con_varias_grafias=Cuota(
            con_varias, len(convocantes), POBLACION_CONVOCANTES
        ),
        cuota_recuentos_conservados=Cuota(
            supervivientes, anteriores, POBLACION_RECUENTOS
        ),
        cuota_incoherentes=Cuota(
            len(incoherentes), len(convocantes), POBLACION_CONVOCANTES
        ),
        incoherentes=incoherentes,
    )
