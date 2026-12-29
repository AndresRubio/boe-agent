"""Los totales de un ejercicio en L1 y lo que la cuarentena retiene de él: lo
que la conciliación compara con el agregado anual de BDNS.

Invariantes:
- Suma `ayuda_equivalente`, nunca `importe`, y cruza por NIF o `idPersona`,
  nunca por nombre.
- Sólo lee. Transacción: del llamante.

Spec: `docs/superpowers/specs/storage/05-versionado.md`.
"""

import json
from datetime import date
from decimal import Decimal
from typing import NamedTuple

import psycopg

from boe_agent.db.concesiones_versionadas import TABLA
from boe_agent.db.cuarentena import CUARENTENA
from boe_agent.db.paginas_redactadas import TABLA as TABLA_L0
from boe_agent.dominio.cuota import Cuota
from boe_agent.dominio.nif import extraer_nif


class TotalL1(NamedTuple):
    """Lo que L1 sostiene para una clave y un ejercicio.

    `ids_persona` viaja con el total porque es lo único que permite
    comprobar, sin una medición aparte, que el `idPersona` de
    `grandesbeneficiarios` y el de `concesiones/busqueda` son el mismo
    identificador. Ver `ResultadoConciliacion.cuota_coherencia_id_persona`."""

    ayuda_equivalente: Decimal
    concesiones: int
    ids_persona: tuple[int, ...]


class TotalesL1(NamedTuple):
    """Los totales de un ejercicio, por las dos claves que la restricción 2
    admite. Nunca por nombre."""

    ejercicio: int
    por_nif: dict[str, TotalL1]
    por_id_persona: dict[int, TotalL1]


class CeldaRetenida(NamedTuple):
    """Una fila de nuestra `cuarentena` pendiente (la más reciente de su
    registro), resuelta contra el registro crudo de L0 al que apunta.

    `cuarentena` no guarda ni el NIF ni el dinero: guarda la referencia a la
    observación de L0, las seis coordenadas del grano más la posición dentro de
    la página (`0007`: L0 ya es la copia, y una copia en cuarentena sería
    persistencia adicional de un registro que quizá no debería estar en ningún
    sitio). Los euros retenidos por entidad no son una columna sino una
    consulta, y esta celda es su resultado.

    Los tres valores pueden faltar, y faltar no significa cero: una fila de
    cuarentena es por definición un registro que no se pudo normalizar, y puede
    no traer importe legible ni dar NIF. Por eso son `| None`, y por eso
    `RetencionCuarentena` publica dos cuotas sobre cuántas filas se pudieron
    leer y cuántas atribuir.

    El nombre no está aquí: `beneficiario` se lee en la consulta para sacarle el
    primer token y ahí acaba. La restricción 1 no se negocia por comodidad de
    diagnóstico."""

    ventana: str
    invariante: str
    nif: str | None
    id_persona: int | None
    ayuda_equivalente: Decimal | None


def nombre_de_la_poblacion_retenida(ejercicio: int) -> str:
    """Una fila por registro: la más reciente, y ninguna de un registro que ya
    está en L1 en su misma celda (`retencion_de_cuarentena`)."""
    return (
        f"filas de cuarentena pendientes con ventana en {ejercicio} (la mas "
        f"reciente de cada registro, sin los que tienen concesion vigente en su "
        f"misma celda)"
    )


class RetencionCuarentena(NamedTuple):
    """Lo que nosotros retenemos del ejercicio, con su cobertura pegada.

    Mismo diseño que `ResultadoConciliacion`: guarda una celda por registro
    retenido (su fila de cuarentena pendiente más reciente) y no almacena ningún
    recuento, así que no se puede entregar un numerador sin denominador. Los
    euros retenidos de un ejercicio son una propiedad derivada de un censo que
    viaja entero, no un `Decimal` suelto.

    La trampa que evita: normalizar la cuarentena sobre lo que la conciliación
    consiguió cruzar, como «explica el 100 % de las discrepancias» sobre la
    única que cruzó. Cada cuota lleva su denominador y el nombre de su
    población; las filas de cuarentena (aquí) y las del agregado (allí) son dos
    poblaciones que no se mezclan."""

    ejercicio: int
    celdas: tuple[CeldaRetenida, ...]

    @property
    def poblacion(self) -> str:
        return nombre_de_la_poblacion_retenida(self.ejercicio)

    @property
    def filas(self) -> int:
        """El denominador de todo lo que se publica aquí."""
        return len(self.celdas)

    @property
    def ventanas(self) -> tuple[str, ...]:
        """Los días del ejercicio que tienen alguna fila retenida. Un recuento
        de euros reparte mal la sospecha; saber que están concentrados en pocos
        días la reparte bien: se midieron 150 de 4.596 en un día y 0 de 2.739 en
        otro."""
        return tuple(sorted({c.ventana for c in self.celdas}))

    @property
    def dinero(self) -> Decimal:
        """Los euros retenidos que se pudieron leer. Lo que no se pudo leer no es
        cero, y de eso informa `cuota_con_importe_legible`."""
        return sum(
            (c.ayuda_equivalente for c in self.celdas if c.ayuda_equivalente is not None),
            Decimal(0),
        )

    @property
    def cuota_con_importe_legible(self) -> Cuota:
        return Cuota(
            sum(1 for c in self.celdas if c.ayuda_equivalente is not None),
            self.filas,
            self.poblacion,
        )

    @property
    def cuota_atribuible(self) -> Cuota:
        """Filas que se pueden imputar a una entidad concreta del agregado:
        las que dan clave y importe. Es la cuota que califica toda la
        atribución por entidad: por debajo del 100 %, hay dinero retenido
        que ninguna celda del parte se lleva, y el parte lo dice."""
        return Cuota(
            sum(
                1
                for c in self.celdas
                if c.ayuda_equivalente is not None
                and (c.nif is not None or c.id_persona is not None)
            ),
            self.filas,
            self.poblacion,
        )

    @property
    def por_nif(self) -> dict[str, Decimal]:
        return self._indice(lambda c: c.nif)

    @property
    def por_id_persona(self) -> dict[int, Decimal]:
        return self._indice(lambda c: c.id_persona)

    def _indice(self, clave_de) -> dict:
        indice: dict = {}
        for celda in self.celdas:
            clave = clave_de(celda)
            if clave is None or celda.ayuda_equivalente is None:
                continue
            indice[clave] = indice.get(clave, Decimal(0)) + celda.ayuda_equivalente
        return indice

    def retenido_de(self, *, nif: str | None, id_persona: int | None) -> Decimal:
        """Los euros retenidos imputables a una entidad.

        El NIF manda y el `idPersona` sólo rescata, igual que en `_resolver` y
        por la misma razón: las dos claves no están medidas como el mismo
        identificador entre los dos endpoints, así que una entidad que cruzó por
        NIF no se reintenta por `idPersona`.

        Devuelve `Decimal(0)` cuando no hay nada retenido de esa entidad, y ese
        cero está medido: el censo entero viaja en `self.celdas` y
        `cuota_atribuible` dice qué parte de él se pudo imputar."""
        if nif is not None:
            return self.por_nif.get(nif, Decimal(0))
        if id_persona is not None:
            return self.por_id_persona.get(id_persona, Decimal(0))
        return Decimal(0)


def _exigir_transaccion_de_agregado(conn: psycopg.Connection, funcion: str) -> None:
    """La transacción es del llamante (restricción 9).

    Gemelo de `exigir_transaccion` y no el mismo: lanza `RuntimeError`, que es
    el que fijan los tests de las dos lecturas del agregado. Unificarlo en el
    `ValueError` de la escritura es una decisión que se toma sobre el test que
    lo pincha, no de paso."""
    if conn.autocommit:
        raise RuntimeError(
            f"{funcion} exige una conexión con autocommit=False: la "
            f"transacción la abre y la cierra quien llama"
        )


def totales_de_l1(conn: psycopg.Connection, *, ejercicio: int) -> TotalesL1:
    """Los totales vigentes de L1 para `ejercicio`, por NIF y por `idPersona`:
    suma `ayuda_equivalente`, nunca `importe`, y sólo las versiones vigentes.
    El ejercicio es el año de `fecha_concesion`. El nombre no se lee.

    `RuntimeError` si `conn.autocommit` es True.

    Transacción: del llamante.

    Por qué esa columna, por qué sólo lo vigente y por qué un rango de fechas:
    spec, «Totals of L1 for one year»."""
    _exigir_transaccion_de_agregado(conn, "totales_de_l1")
    desde = date(ejercicio, 1, 1)
    hasta = date(ejercicio + 1, 1, 1)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT nif_beneficiario,
                   id_persona,
                   sum(ayuda_equivalente),
                   count(*)
              FROM {TABLA}
             WHERE valid_to IS NULL
               AND fecha_concesion >= %s
               AND fecha_concesion < %s
             GROUP BY nif_beneficiario, id_persona
            """,
            (desde, hasta),
        )
        filas = cur.fetchall()

    por_nif: dict[str, TotalL1] = {}
    por_id_persona: dict[int, TotalL1] = {}
    for nif, id_persona, suma, cuantas in filas:
        if nif is not None:
            _acumular(por_nif, nif, suma, cuantas, id_persona)
        _acumular(por_id_persona, id_persona, suma, cuantas, id_persona)
    return TotalesL1(
        ejercicio=ejercicio, por_nif=por_nif, por_id_persona=por_id_persona
    )


def _acumular(destino: dict, clave, suma: Decimal, cuantas: int, id_persona: int):
    """Un NIF puede aparecer bajo varios `idPersona` (`entidades.py` tiene
    una resolución escrita para ello), así que el agregado por NIF suma
    los grupos en vez de quedarse con el último."""
    previo = destino.get(clave)
    if previo is None:
        destino[clave] = TotalL1(suma, cuantas, (id_persona,))
        return
    destino[clave] = TotalL1(
        previo.ayuda_equivalente + suma,
        previo.concesiones + cuantas,
        previo.ids_persona + (id_persona,),
    )


#: Quién es un registro en `cuarentena` (alias `q`): su `id_origen` y, cuando
#: no se pudo leer, sus coordenadas de L0. Junto con la `ventana`, es la clave
#: con la que `v_cobertura` (`0032`) cuenta cada registro una vez; un test ata
#: las dos copias (`tests/db/test_cobertura_texto.py`).
_CLAVE_DE_REGISTRO_EN_CUARENTENA = (
    "coalesce('id:' || q.id_origen, 'l0:' || q.page_size || '/' || q.pagina"
    " || '/' || q.fetched_at || '/' || q.posicion)"
)


def retencion_de_cuarentena(
    conn: psycopg.Connection, *, ejercicio: int
) -> RetencionCuarentena:
    """Lo que nuestra propia `cuarentena` retiene de `ejercicio`, resuelto
    contra L0.

    Cuenta una celda por registro, la de su fila pendiente más reciente, de las
    filas cuya `ventana` cae en el ejercicio, y deja fuera el registro cuya
    versión vigente está en su misma celda de la conciliación. Un registro sin
    importe legible o sin clave entra en el censo y no en la atribución. Salen
    el NIF, el `idPersona` y el importe; el nombre no. Cada regla y su razón:
    spec, «What `retencion_de_cuarentena` counts».

    `RuntimeError` si `conn.autocommit` es True.

    Transacción: del llamante."""
    _exigir_transaccion_de_agregado(conn, "retencion_de_cuarentena")
    desde = f"{ejercicio:04d}-01-01"
    hasta = f"{ejercicio + 1:04d}-01-01"
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT c.ventana,
                   c.invariante,
                   l.id,
                   c.posicion,
                   vig.nif_beneficiario,
                   vig.id_persona
              FROM (SELECT DISTINCT ON (q.ventana, {_CLAVE_DE_REGISTRO_EN_CUARENTENA}) q.*
                      FROM {CUARENTENA} q
                     WHERE q.resuelta_en IS NULL
                       AND q.ventana >= %s
                       AND q.ventana <  %s
                     ORDER BY q.ventana, {_CLAVE_DE_REGISTRO_EN_CUARENTENA},
                              q.fetched_at DESC, q.id DESC) c
              JOIN {TABLA_L0} l
                ON  l.fuente     = c.fuente
                AND l.endpoint   = c.endpoint
                AND l.ventana    = c.ventana
                AND l.page_size  = c.page_size
                AND l.pagina     = c.pagina
                AND l.fetched_at = c.fetched_at
              LEFT JOIN LATERAL (
                   SELECT v.nif_beneficiario, v.id_persona
                     FROM {TABLA} v
                    WHERE v.id = c.id_origen
                      AND v.valid_to IS NULL
                      AND v.fecha_concesion >= %s
                      AND v.fecha_concesion <  %s
                    LIMIT 1
             ) vig ON true
             ORDER BY c.id
            """,
            (desde, hasta, date.fromisoformat(desde), date.fromisoformat(hasta)),
        )
        filas = cur.fetchall()
        posiciones: dict[int, set[int]] = {}
        for _, _, id_l0, posicion, _, _ in filas:
            posiciones.setdefault(id_l0, set()).add(posicion)
        registros = _registros_de_l0(cur, posiciones)

    celdas = []
    for ventana, invariante, id_l0, posicion, nif_vig, idp_vig in filas:
        registro = registros.get((id_l0, posicion), {})
        beneficiario = registro.get("beneficiario")
        celda = CeldaRetenida(
            ventana=ventana,
            invariante=invariante,
            nif=extraer_nif(beneficiario) if isinstance(beneficiario, str) else None,
            id_persona=_entero(registro.get("idPersona")),
            ayuda_equivalente=_euros_o_nada(registro.get("ayudaEquivalente")),
        )
        if not _en_la_celda_de_su_vigente(celda, nif_vig, idp_vig):
            celdas.append(celda)
    return RetencionCuarentena(ejercicio=ejercicio, celdas=tuple(celdas))


def _registros_de_l0(
    cur: psycopg.Cursor, posiciones: dict[int, set[int]]
) -> dict[tuple[int, int], dict]:
    """El registro crudo de cada `(id de l0_paginas, posición)` pedido, con sus
    números como el texto que guarda L0. Una posición fuera de su página no
    aparece.

    Abre cada página una vez y en Python: `contenido` es `text`, y un `::jsonb`
    rechaza páginas que L0 guarda (un NUL, un `NaN`, medio par UTF-16).

    Transacción: del llamante."""
    registros = {}
    for id_l0, pedidas in posiciones.items():
        cur.execute(f"SELECT contenido FROM {TABLA_L0} WHERE id = %s", (id_l0,))
        fila = cur.fetchone()
        assert fila is not None  # `id_l0` sale de un JOIN con esta tabla, y nada se borra
        pagina = json.loads(fila[0], parse_float=str, parse_int=str)
        for posicion in pedidas:
            if posicion < len(pagina):
                registros[id_l0, posicion] = pagina[posicion]
    return registros


def _en_la_celda_de_su_vigente(
    celda: CeldaRetenida, nif_vigente: str | None, id_persona_vigente: int | None
) -> bool:
    """Si la versión vigente del registro (del mismo ejercicio; `None, None` si
    no la hay) cae en la misma celda de la conciliación que `celda`: la del NIF
    si `celda` lo tiene, y si no la del `idPersona`, como
    `RetencionCuarentena.retenido_de`. Sin clave ninguna no hay celda que
    compartir."""
    if celda.nif is not None:
        return nif_vigente == celda.nif
    if celda.id_persona is not None:
        return id_persona_vigente == celda.id_persona
    return False


def _entero(valor: object) -> int | None:
    """El entero que `valor` escribe como texto, o `None`."""
    try:
        return int(valor) if isinstance(valor, str) else None
    except ValueError:
        return None


def _euros_o_nada(valor: object) -> Decimal | None:
    """Como `_euros`, pero un importe ausente o ilegible no es un error aquí:
    es lo normal en una tabla de registros que no se pudieron normalizar, y se
    cuenta en `cuota_con_importe_legible` en vez de abortar el parte entero.
    Donde sí es un error es en el agregado, y allí `_euros` lo sigue siendo."""
    if not isinstance(valor, str):
        return None
    try:
        euros = Decimal(valor)
    except ArithmeticError:
        return None
    # Un `NaN` sumado dejaría en `NaN` los euros de todo el ejercicio.
    return euros if euros.is_finite() else None
