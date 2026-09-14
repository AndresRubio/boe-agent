"""Conciliación de los totales por entidad contra `grandesbeneficiarios`.

Criterio 1 de la unidad 6: *los totales por entidad concilian contra
`grandesbeneficiarios` sumando `ayudaEquivalente`, y la conciliación
publica su cobertura con denominador.*

**La columna está nombrada en el criterio a propósito.** Medido el
2026-09-13 sobre 19 celdas (entidad, año) de cuatro entidades
(`_medido.md` §5): `ayudaETotal` casa **al céntimo** con la suma de
`ayudaEquivalente` en 19 de 19, y con la de `importe` sólo en 17 de 19.
Las dos que discrepan lo hacen por poco -- 1.415 € sobre 154 M y
264.464,91 € sobre 762 M -- y sin patrón visible, que es exactamente la
forma en que una conciliación equivocada sobrevive meses leyéndose como
«redondeos de la fuente». Aquí se suma `ayuda_equivalente` y no hay una
rama que sume `importe`.

**Qué es una fila de `grandesbeneficiarios`.** Un agregado por (entidad,
ejercicio) con cuatro campos -- `ayudaETotal`, `beneficiario`,
`ejercicio`, `idPersona` -- y **sin campo de NIF**: el NIF es el primer
token de `beneficiario`, igual que en `concesiones/busqueda`. Para el
ejercicio 2025 son 32.934 filas y 32.934 `idPersona` distintos, así que
una fila es una entidad.

**Las tres cosas que este módulo se niega a hacer.**

1. **Publicar un recuento sin su denominador.** `ResultadoConciliacion`
   no almacena ningún recuento: guarda una celda por fila de la población
   y deriva todas sus cifras de ahí, contra `len(celdas)`.
2. **Confundir «no se pudo comparar» con «comparado y da cero».** Una
   entidad que L1 no tiene queda *sin contrapartida*, con `l1 is None`, y
   no cuenta como discrepancia de su importe completo ni como casación.
   Con L1 sin cargar están ahí **todas**, y eso es lo que separa el
   cero-por-vacío del cero-por-roto.
3. **Emparejar por nombre.** Nunca, ni siquiera para las filas que no
   cruzan por ninguna clave (restricción 2, decisión O2 del propietario).
   Las claves son el NIF extraído y el `idPersona`, y no hay una tercera.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

import psycopg

from boe_agent.db.entidades import Cuota
from boe_agent.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.nif import extraer_nif

#: Los cuatro estados en que puede quedar una fila del agregado. Son una
#: partición: toda fila cae en exactamente uno, y el estado se **deriva**
#: del contenido de la celda en vez de almacenarse junto a él.
CASA = "casa"
DISCREPA = "discrepa"
SIN_CONTRAPARTIDA = "sin contrapartida en L1"
SIN_CLAVE = "sin clave cruzable"

#: Las dos claves de cruce que la restricción 2 admite, y no hay una
#: tercera. El nombre de la entidad **no** es una clave.
CLAVE_NIF = "nif"
CLAVE_ID_PERSONA = "id_persona"


class PoblacionVacia(ErrorIngesta):
    """El agregado no trajo ni una fila del ejercicio pedido.

    **No es una conciliación con cobertura cero, es una conciliación que
    no se ha hecho.** La diferencia importa porque con denominador cero
    todas las cuotas dicen `None` y un informe de `None` es indistinguible
    de una fuente caída. Es el gemelo de `bdns.VentanaVacia` y de
    `taxonomias.LoteVacio` al grano de esta tarea: el reparto medido del
    agregado son 2022–2026, así que un ejercicio de ese rango sin ni una
    fila es un modo de fallo de la fuente, no un dato."""


class CeldaIncoherente(ErrorIngesta):
    """Una celda dice a la vez que no tuvo clave con la que cruzar y que
    encontró contrapartida en L1. Una de las dos cosas es falsa."""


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
    """Los totales de un ejercicio, por las **dos** claves que la
    restricción 2 admite. Nunca por nombre."""

    ejercicio: int
    por_nif: dict[str, TotalL1]
    por_id_persona: dict[int, TotalL1]


class _CeldaBase(NamedTuple):
    """Los campos de `Celda`. Existe aparte sólo porque
    `typing.NamedTuple` prohíbe redefinir `__new__` en el cuerpo de la
    clase, y la comprobación de `Celda` tiene que estar en `__new__` para
    que no haya forma de construir una celda incoherente."""

    nif: str | None
    id_persona: int | None
    ejercicio: int
    fuente: Decimal
    l1: Decimal | None
    clave: str | None
    id_persona_en_l1: bool | None


class Celda(_CeldaBase):
    """Una fila del agregado ya resuelta contra L1.

    `l1 is None` significa **no había contrapartida**, y es distinto de
    `Decimal(0)`, que significa que L1 sostiene cero euros para esa
    entidad. Esa distinción es la que separa el cero-por-vacío del
    cero-por-roto, así que la lleva el tipo encima en vez de dejarla a una
    convención que el siguiente lector puede no conocer."""

    __slots__ = ()

    def __new__(cls, nif, id_persona, ejercicio, fuente, l1, clave, id_persona_en_l1):
        celda = super().__new__(
            cls, nif, id_persona, ejercicio, fuente, l1, clave, id_persona_en_l1
        )
        if clave is None and l1 is not None:
            raise CeldaIncoherente(
                f"una celda del ejercicio {ejercicio} dice no tener clave con "
                f"la que cruzar y a la vez traer un total de L1 ({l1}): una de "
                f"las dos cosas es falsa"
            )
        return celda

    @classmethod
    def _make(cls, iterable):
        # `_make` y `_replace` de NamedTuple pasan por `tuple.__new__` y se
        # saltarían la comprobación de arriba. Enrutarlos por `__new__` es
        # lo que la hace inevitable en vez de sólo habitual.
        return cls(*iterable)

    @property
    def estado(self) -> str:
        """Derivado, nunca almacenado: una celda no puede estar etiquetada
        de una manera y contener otra."""
        if self.clave is None:
            return SIN_CLAVE
        if self.l1 is None:
            return SIN_CONTRAPARTIDA
        return CASA if self.l1 == self.fuente else DISCREPA

    @property
    def diferencia(self) -> Decimal | None:
        """`fuente - l1`, o `None` si no hubo contrapartida. **No cero, y
        no la cifra de la fuente**: restar contra una ausencia daría el
        importe completo disfrazado de diferencia, y una lista de
        discrepancias ordenada por tamaño pondría arriba justo las
        entidades sobre las que no se ha comparado nada."""
        return None if self.l1 is None else self.fuente - self.l1


class ResultadoConciliacion(NamedTuple):
    """El resultado de una conciliación, **con su cobertura pegada**.

    Guarda **una celda por fila de la población** y deriva de ahí todas
    las cifras que publica. No hay ningún recuento almacenado, así que no
    hay forma de entregar un numerador sin su denominador: el denominador
    de cada `Cuota` es `len(self.celdas)`, la población entera, y no el
    subconjunto que se consiguió cruzar.

    **Eso es lo que esta clase existe para hacer imposible.** El defecto
    de la casa en esta unidad, dicho antes de empezar, era *«una
    conciliación que informa casan todas sobre las entidades que consiguió
    cruzar»*. Escrita así, la frase no se puede formular.

    Tampoco hay campo booleano de «concilia». Con L1 sin cargar el
    resultado tiene **cero discrepancias** -- que es el aspecto exacto de
    «todo cuadra» -- y a la vez cobertura 0 de 32.934. Por eso
    `informe()` imprime los cuatro estados siempre, y el de sin
    contrapartida antes que el de discrepancias."""

    poblacion: str
    ejercicio: int
    celdas: tuple[Celda, ...]

    # ------------------------------------------------ los cuatro estados

    def _con_estado(self, estado: str) -> tuple[Celda, ...]:
        return tuple(c for c in self.celdas if c.estado == estado)

    @property
    def filas(self) -> int:
        """El denominador de todo lo que se publica aquí."""
        return len(self.celdas)

    @property
    def casan(self) -> tuple[Celda, ...]:
        return self._con_estado(CASA)

    @property
    def discrepancias(self) -> tuple[Celda, ...]:
        return self._con_estado(DISCREPA)

    @property
    def sin_contrapartida(self) -> tuple[Celda, ...]:
        """Las filas cuya entidad no tiene ni una concesión vigente en L1
        para ese ejercicio. **Con L1 sin cargar son todas**, y ésa es la
        cifra que distingue el cero-por-vacío del cero-por-roto."""
        return self._con_estado(SIN_CONTRAPARTIDA)

    @property
    def sin_clave(self) -> tuple[Celda, ...]:
        return self._con_estado(SIN_CLAVE)

    # -------------------------------------------------------- las cuotas

    @property
    def dinero_de_la_fuente(self) -> Decimal:
        """El `ayudaETotal` de la población entera: el denominador de
        todas las cuotas de dinero."""
        return sum((c.fuente for c in self.celdas), Decimal(0))

    @property
    def cuota_con_nif_extraible(self) -> Cuota:
        """Filas cuyo `beneficiario` da NIF español extraíble. Medido
        sobre el ejercicio 2025 entero: **32.665 de 32.934 = 99,183 %**."""
        return Cuota(
            sum(1 for c in self.celdas if c.nif is not None), self.filas, self.poblacion
        )

    @property
    def cuota_dinero_con_nif_extraible(self) -> Cuota:
        """La misma cuota en euros, que es la que decide si la
        conciliación significa algo: las 269 filas de 2025 sin NIF
        extraíble se llevan **387.541.216,28 €**, y esa cifra se publica
        en vez de redondearse a «casan todas»."""
        return Cuota(
            sum((c.fuente for c in self.celdas if c.nif is not None), Decimal(0)),
            self.dinero_de_la_fuente,
            self.poblacion,
        )

    @property
    def cuota_cruzada_por_id_persona(self) -> Cuota:
        """Las filas rescatadas por `idPersona` porque no daban NIF. Va
        aparte de las cruzadas por NIF y no se suma a ellas en ninguna
        cifra: son dos claves distintas, el NIF es la buena, y la cuota de
        arriba dejaría de ser comparable con lo medido si se mezclaran."""
        return Cuota(
            sum(1 for c in self.celdas if c.clave == CLAVE_ID_PERSONA),
            self.filas,
            self.poblacion,
        )

    @property
    def cuota_cubierta(self) -> Cuota:
        """**La cobertura.** Filas que se pudieron comparar contra algo de
        L1, sobre la población entera."""
        return Cuota(
            sum(1 for c in self.celdas if c.l1 is not None), self.filas, self.poblacion
        )

    @property
    def cuota_dinero_cubierto(self) -> Cuota:
        return Cuota(
            sum((c.fuente for c in self.celdas if c.l1 is not None), Decimal(0)),
            self.dinero_de_la_fuente,
            self.poblacion,
        )

    @property
    def cuota_conciliada(self) -> Cuota:
        """Filas que casan al céntimo, **sobre la población entera** --
        nunca sobre las que se consiguió cruzar."""
        return Cuota(len(self.casan), self.filas, self.poblacion)

    @property
    def cuota_dinero_conciliado(self) -> Cuota:
        return Cuota(
            sum((c.fuente for c in self.casan), Decimal(0)),
            self.dinero_de_la_fuente,
            self.poblacion,
        )

    @property
    def cuota_coherencia_id_persona(self) -> Cuota:
        """De las filas cruzadas **por NIF** y con contrapartida, cuántas
        traen un `idPersona` que L1 también asocia a ese NIF.

        Existe porque rescatar por `idPersona` supone que el `idPersona`
        de `grandesbeneficiarios` y el de `concesiones/busqueda` son el
        mismo identificador, y **eso no está medido**: la restricción 2
        autoriza la clave, ninguna medición la ha comprobado entre estos
        dos endpoints. Esta cuota mide la premisa en cada corrida, sobre
        las filas donde las dos claves están disponibles a la vez. Alta,
        el rescate está justificado; baja, está cruzando espacios de
        nombres distintos y fabricando casaciones. Con denominador cero no
        dice nada, que es lo correcto."""
        candidatas = [c for c in self.celdas if c.id_persona_en_l1 is not None]
        return Cuota(
            sum(1 for c in candidatas if c.id_persona_en_l1),
            len(candidatas),
            f"filas de {self.poblacion} cruzadas por NIF y con contrapartida",
        )

    def informe(self) -> str:
        """El parte, con los cuatro estados **siempre** y la cobertura
        antes que las discrepancias.

        El orden no es estético. Una lista de discrepancias vacía sobre
        cobertura cero es el aspecto exacto de «todo cuadra», y es el
        estado en que está este proyecto hasta que el propietario lance la
        corrida del año (decisión O6-2)."""
        return "\n".join(
            [
                f"Conciliación del ejercicio {self.ejercicio} contra "
                f"grandesbeneficiarios, sumando ayuda_equivalente.",
                f"Población: {self.poblacion} -- {self.filas} filas, "
                f"{self.dinero_de_la_fuente} € declarados por la fuente.",
                f"  con NIF extraíble:        {_cuota(self.cuota_con_nif_extraible)}",
                f"  del dinero, con NIF:      "
                f"{_cuota(self.cuota_dinero_con_nif_extraible)}",
                f"  rescatadas por idPersona: "
                f"{_cuota(self.cuota_cruzada_por_id_persona)}",
                f"  SIN CONTRAPARTIDA EN L1:  {len(self.sin_contrapartida)} "
                f"de {self.filas}",
                f"  sin clave cruzable:       {len(self.sin_clave)} de {self.filas}",
                f"  COBERTURA (comparadas):   {_cuota(self.cuota_cubierta)}",
                f"  cobertura del dinero:     {_cuota(self.cuota_dinero_cubierto)}",
                f"  CASAN al céntimo:         {_cuota(self.cuota_conciliada)}",
                f"  del dinero, casa:         {_cuota(self.cuota_dinero_conciliado)}",
                f"  discrepan:                {len(self.discrepancias)} "
                f"de {self.filas}",
                f"  coherencia de idPersona:  "
                f"{_cuota(self.cuota_coherencia_id_persona)}",
            ]
        )


def _cuota(cuota: Cuota) -> str:
    """Una cuota en una línea, **siempre con su denominador**. Con
    denominador cero dice «sin denominador», no «0 %»: una cuota sobre una
    población vacía no es cero por ciento."""
    porcentaje = cuota.porcentaje
    visto = "sin denominador" if porcentaje is None else f"{porcentaje:.3f} %"
    return f"{cuota.numerador} de {cuota.denominador} ({visto})"


def nombre_de_la_poblacion(ejercicio: int) -> str:
    return f"filas de grandesbeneficiarios con ejercicio={ejercicio}"


def conciliar(
    filas: list[dict],
    *,
    ejercicio: int,
    totales: TotalesL1,
) -> ResultadoConciliacion:
    """Cruza `filas` del agregado contra `totales` de L1.

    Función pura: ni red, ni base de datos, ni reloj. `filas` es el
    agregado tal cual lo devuelve la fuente, **de todos los ejercicios**:
    el parámetro `ejercicio` de la API se descarta en silencio y devuelve
    la tabla entera (`_medido.md` §4.1, y
    `tests/test_filtros_diferenciales.py` lo comprueba en vivo), así que
    la separación por ejercicio se hace aquí y no allí. Si alguna vez
    empieza a filtrar, esa prueba diferencial se pone roja y esto se puede
    simplificar; hasta entonces, no."""
    if totales.ejercicio != ejercicio:
        raise ValueError(
            f"los totales de L1 son del ejercicio {totales.ejercicio} y se "
            f"pidió conciliar el {ejercicio}"
        )
    del_ejercicio = [f for f in filas if f.get("ejercicio") == ejercicio]
    if not del_ejercicio:
        raise PoblacionVacia(
            f"el agregado no trae ni una fila con ejercicio={ejercicio}: una "
            f"conciliación sin población no es una conciliación con cobertura "
            f"cero, es una conciliación que no se ha hecho"
        )
    return ResultadoConciliacion(
        poblacion=nombre_de_la_poblacion(ejercicio),
        ejercicio=ejercicio,
        celdas=tuple(_resolver(f, totales) for f in del_ejercicio),
    )


def _resolver(fila: dict, totales: TotalesL1) -> Celda:
    """Una fila del agregado contra los totales de L1.

    **El NIF manda y el `idPersona` sólo rescata.** Una fila con NIF
    extraíble se cruza por NIF aunque L1 no tenga nada para ese NIF: queda
    *sin contrapartida*, que es una afirmación sobre L1, y **no** se
    reintenta por `idPersona`. Reintentar convertiría «L1 no tiene a esta
    entidad» en «L1 la tiene bajo otra clave» sin haberlo comprobado, y
    las dos claves no están medidas como el mismo identificador entre
    estos dos endpoints.

    **Nunca se empareja por nombre**, ni siquiera para las filas que no
    cruzan por ninguna de las dos claves."""
    beneficiario = fila.get("beneficiario")
    nif = extraer_nif(beneficiario) if isinstance(beneficiario, str) else None
    id_persona = fila.get("idPersona")
    if not isinstance(id_persona, int) or isinstance(id_persona, bool):
        id_persona = None
    fuente = _euros(fila.get("ayudaETotal"))

    if nif is not None:
        total = totales.por_nif.get(nif)
        return Celda(
            nif=nif,
            id_persona=id_persona,
            ejercicio=totales.ejercicio,
            fuente=fuente,
            l1=None if total is None else total.ayuda_equivalente,
            clave=CLAVE_NIF,
            id_persona_en_l1=(
                None
                if total is None or id_persona is None
                else id_persona in total.ids_persona
            ),
        )
    if id_persona is not None:
        total = totales.por_id_persona.get(id_persona)
        return Celda(
            nif=None,
            id_persona=id_persona,
            ejercicio=totales.ejercicio,
            fuente=fuente,
            l1=None if total is None else total.ayuda_equivalente,
            clave=CLAVE_ID_PERSONA,
            id_persona_en_l1=None,
        )
    return Celda(
        nif=None,
        id_persona=None,
        ejercicio=totales.ejercicio,
        fuente=fuente,
        l1=None,
        clave=None,
        id_persona_en_l1=None,
    )


def _euros(valor: object) -> Decimal:
    """`ayudaETotal` a `Decimal` **por su representación decimal**, nunca
    `Decimal(float)`.

    `Decimal(761946962.65)` arrastra el error binario del float y deja de
    casar al céntimo con un `numeric` de PostgreSQL; `Decimal("761946962.65")`
    es exacto. La conciliación entera se juega en el céntimo -- las dos
    celdas que fallaron en la medición lo hicieron por 1.415 € sobre
    154 M -- así que la conversión no puede ser aproximada en ningún
    punto."""
    if valor is None:
        raise ValueError(
            "una fila de grandesbeneficiarios sin 'ayudaETotal': sin importe "
            "no hay nada que conciliar, y un 0 por defecto haría casar a "
            "cualquier entidad que L1 tampoco tenga"
        )
    return Decimal(str(valor))


# ------------------------------------------------------------ lado de L1

#: La tabla que la conciliación lee. Derivada de quien es su dueño, no
#: escrita a mano: dos copias de un nombre de tabla divergen el día que
#: una de ellas cambia.
TABLA = "concesion"


def _exigir_transaccion(conn: psycopg.Connection, funcion: str) -> None:
    """La transacción es del llamante (restricción 9)."""
    if conn.autocommit:
        raise RuntimeError(
            f"{funcion} exige una conexión con autocommit=False: la "
            f"transacción la abre y la cierra quien llama"
        )


def totales_de_l1(conn: psycopg.Connection, *, ejercicio: int) -> TotalesL1:
    """Los totales vigentes de L1 para `ejercicio`, por NIF y por
    `idPersona`.

    **Suma `ayuda_equivalente`, y no hay una rama que sume `importe`.**
    `migraciones/0007_l1_concesiones.sql` ya marca las dos columnas
    (*AUTORITATIVO* / *SOLO DETALLE*), y la medición de `_medido.md` §5 lo
    confirma desde fuera con una segunda fuente de la propia
    administración: 19 de 19 celdas con `ayudaEquivalente`, 17 de 19 con
    `importe`.

    **Sólo el estado vigente** (`valid_to IS NULL`): `concesion` es
    append-only y versionada, así que sumar las versiones cerradas
    contaría el mismo euro otra vez por cada corrección que BDNS haya
    publicado.

    **El ejercicio se filtra por rango medio abierto sobre
    `fecha_concesion`**, no con `EXTRACT(YEAR FROM ...)`. Las dos dan el
    mismo resultado; sólo una puede usar el índice de `fecha_concesion`
    que la decisión O6-1 metió dentro de `0007`, y esta consulta va a
    correr sobre una tabla que el backfill lleva a ~1 M de filas. Que
    `ejercicio` **sea** el año de `fechaConcesion` está medido: 19 de 19
    celdas (entidad, año), no es el año de convocatoria ni el de pago.

    Devuelve los dos diccionarios porque el cruce usa las dos claves y
    ninguna más. **El nombre no es una clave** y no se lee aquí."""
    _exigir_transaccion(conn, "totales_de_l1")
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
    """Un NIF puede aparecer bajo varios `idPersona` -- la unidad 5 lo
    midió y `entidades.py` tiene una resolución escrita para ello -- así
    que el agregado por NIF suma los grupos en vez de quedarse con el
    último."""
    previo = destino.get(clave)
    if previo is None:
        destino[clave] = TotalL1(suma, cuantas, (id_persona,))
        return
    destino[clave] = TotalL1(
        previo.ayuda_equivalente + suma,
        previo.concesiones + cuantas,
        previo.ids_persona + (id_persona,),
    )


# --------------------------------------------- la conciliación completa

#: Lo que el paginado del agregado usa contra la fuente real. 10.000 es lo
#: medido: 15 páginas a ~1 s cada una para las 148.916 filas.
PAGE_SIZE = 10000

#: El ritmo contra la fuente **no está aquí**. Hasta la revisión de
#: costuras de la unidad 6 este módulo tenía un `PAUSA = 1.0` que enhebraba
#: hasta `recorrer_grandes_beneficiarios`, y era el único ritmo de un
#: camino feliz de todo `src/`: 15 peticiones por corrida, el 0,6 % del
#: tráfico del año. Ahora lo impone `http.Cliente` para todas las
#: peticiones del proyecto (`http.PAUSA_POR_DEFECTO`), y aquí no queda
#: ninguna copia que pueda quedarse desincronizada de aquélla.


def conciliar_ejercicio(
    conn: psycopg.Connection,
    cliente,
    *,
    ejercicio: int,
    page_size: int = PAGE_SIZE,
) -> ResultadoConciliacion:
    """Trae el agregado entero y lo cruza contra L1.

    **El agregado se pagina entero, no filtrado por ejercicio**, porque
    `?ejercicio=` se descarta en silencio: pedir `ejercicio=2025` devuelve
    las 148.916 filas de los cinco ejercicios, no las 32.934 de 2025. Un
    llamante que creyera lo contrario conciliaría 2025 contra la población
    equivocada y obtendría un desajuste enorme sin saber de dónde sale.
    La separación la hace `conciliar`.

    La transacción es del llamante, como en todo lo que lee o escribe."""
    filas: list[dict] = []
    bdns.recorrer_grandes_beneficiarios(
        cliente, page_size=page_size, al_recibir=filas.extend
    )
    return conciliar(
        filas, ejercicio=ejercicio, totales=totales_de_l1(conn, ejercicio=ejercicio)
    )


def _main() -> None:
    """Punto de entrada: concilia un ejercicio contra la base configurada
    en `BOE_AGENT_DSN` e imprime el parte.

    ```
    uv run python -m boe_agent.conciliacion 2025
    ```

    **Este modo no escribe nada en la base, y eso incluye no aplicar
    migraciones.** Es el segundo modo de sólo lectura del proyecto, y
    copia al primero (`barrido --completitud`, candidato C-44): lo que
    necesita de la base lo **comprueba** con `exigir_tablas` en vez de
    fabricarlo con `aplicar`. `migraciones/0007` y `0008` no se han
    aplicado nunca a ninguna base, y aplicarlas congela sus checksums
    -- fichero entero, comentarios incluidos -- para siempre; las
    decisiones O6-1 y O6-2 del propietario reservan ese gesto a él. Una
    conciliación es una lectura y un informe: si se encuentra la base a
    medias, dice qué le falta y sale distinto de cero.

    **Sí toca la red**: son 15 peticiones al agregado, con el ritmo que
    `http.Cliente` impone a todas las peticiones del proyecto. No es un
    modo gratis para la fuente, a diferencia de `--completitud`, y por eso
    se dice aquí en vez de dejarlo deducir.

    **Sale distinto de cero si la cobertura no es completa.** Un
    resultado con cobertura cero es un resultado legítimo y se imprime
    entero -- es el estado del proyecto hasta que el propietario lance la
    corrida del año --, pero no es un éxito, y salir con 0 lo convertiría
    en uno a ojos de cualquier automatismo. Es la misma lección que la
    tarea 2: *un rango incompleto no sale con 0*."""
    import os
    import sys

    from boe_agent.db.conexion import conectar
    from boe_agent.db.migraciones import EsquemaIncompleto, exigir_tablas
    from boe_agent.http import Cliente

    if len(sys.argv) != 2:
        raise SystemExit("uso: python -m boe_agent.conciliacion <ejercicio>")
    ejercicio = int(sys.argv[1])

    dsn = os.environ.get("BOE_AGENT_DSN", "postgresql://boe:boe@localhost:5432/boe")
    with conectar(dsn) as conn:
        try:
            exigir_tablas(conn, (TABLA,))
        except EsquemaIncompleto as exc:
            print(f"no se puede conciliar: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        with Cliente(reintentos=3, timeout=60.0) as cliente:
            resultado = conciliar_ejercicio(conn, cliente, ejercicio=ejercicio)
        conn.rollback()

    print(resultado.informe())
    for celda in sorted(
        resultado.discrepancias, key=lambda c: abs(c.diferencia), reverse=True
    )[:20]:
        print(
            f"    discrepa {celda.nif or celda.id_persona}: fuente "
            f"{celda.fuente} - L1 {celda.l1} = {celda.diferencia}"
        )
    if resultado.cuota_cubierta.numerador != resultado.filas:
        raise SystemExit(1)
    if resultado.discrepancias:
        raise SystemExit(1)


if __name__ == "__main__":
    _main()
