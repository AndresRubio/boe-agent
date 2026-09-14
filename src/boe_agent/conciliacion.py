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

**Las cuatro cosas que este módulo se niega a hacer.**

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
4. **Publicar una discrepancia sin decir qué parte de ella es cuarentena
   nuestra.** Añadido en la ronda de arreglos B de la unidad 6; ver
   `RetencionCuarentena`.

**La cuarentena y la conciliación.** Hasta esa ronda, este fichero no
nombraba `cuarentena` ni una vez: `totales_de_l1` sumaba sólo `concesion`
y `_main` ni siquiera exigía que la tabla de cuarentena existiera. Daba
igual mientras esa rama no tuviera población. La prueba de carga de la
unidad le encontró **150 filas con NIF válido en el mayor día de 2025**
-- 3,264 % de sus organizaciones, 195.964,71 € de 115.056.660,20 € --
rechazadas por `CHECK (beneficiario_raw NOT LIKE '%*%')` (D6-9). Sus
entidades saldrían `DISCREPA` en el parte del año sin una sola línea que
dijera que la causa es nuestra tabla y no BDNS: el operador se pondría a
buscar en la fuente lo que está en su propia base. Es la cara 5 del
defecto de la casa girada 180º -- aquí el cero no se lee como limpio,
**el no-cero se lee como culpa de la fuente**.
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


class CeldaRetenida(NamedTuple):
    """Una fila de **nuestra** `cuarentena`, pendiente, resuelta contra el
    registro crudo de L0 al que apunta.

    `cuarentena` no guarda ni el NIF ni el dinero: guarda la **referencia**
    a la observación de L0 -- las seis coordenadas del grano más la
    posición dentro de la página -- y esa decisión está argumentada en
    `0007` (L0 ya es la copia; una copia en cuarentena sería persistencia
    adicional de un registro que quizá no debería estar en ningún sitio).
    Así que los euros retenidos por entidad no son una columna: son una
    consulta, y esta celda es su resultado.

    **Los tres valores pueden faltar, y faltar significa algo distinto de
    cero.** Una fila de cuarentena es por definición un registro que no se
    pudo normalizar: puede no traer importe legible, o no dar NIF. Por eso
    son `| None` y por eso `RetencionCuarentena` publica dos cuotas sobre
    cuántas filas se pudieron leer y cuántas atribuir.

    **El nombre no está aquí.** `beneficiario` se lee en la consulta para
    sacarle el primer token y ahí acaba: no viaja en la celda, no se
    imprime y no se escribe. Las filas de D6-9 llevan un asterisco no
    inicial en el nombre, y la restricción 1 no se negocia por comodidad de
    diagnóstico."""

    ventana: str
    invariante: str
    nif: str | None
    id_persona: int | None
    ayuda_equivalente: Decimal | None


def nombre_de_la_poblacion_retenida(ejercicio: int) -> str:
    return f"filas de cuarentena pendientes con ventana en {ejercicio}"


class RetencionCuarentena(NamedTuple):
    """Lo que **nosotros** retenemos del ejercicio, con su cobertura
    pegada.

    Mismo diseño que `ResultadoConciliacion` un nivel más abajo, y por la
    misma razón: guarda **una celda por fila de cuarentena pendiente** y no
    almacena ningún recuento, así que tampoco aquí se puede entregar un
    numerador sin su denominador. Los euros retenidos de un ejercicio no
    son un `Decimal` suelto que alguien calcule y pase: son una propiedad
    derivada de un censo que viaja entero.

    **La trampa que esto evita, dicha antes de escribirlo:** una cuota de
    cuarentena normalizada sobre lo que la conciliación consiguió cruzar
    -- «la cuarentena explica el 100 % de las discrepancias» sobre la única
    que cruzó -- es exactamente el error que `ResultadoConciliacion` existe
    para impedir. Cada cuota de aquí lleva su denominador y el nombre de su
    población, y son dos poblaciones distintas que no se mezclan: las filas
    de cuarentena (aquí) y las filas del agregado (allí)."""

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
        """Los días del ejercicio que tienen alguna fila retenida. Un
        recuento de euros reparte mal la sospecha; saber que están
        concentrados en pocos días la reparte bien -- D6-9 midió 150 de
        4.596 en un día y **0 de 2.739** en otro."""
        return tuple(sorted({c.ventana for c in self.celdas}))

    @property
    def dinero(self) -> Decimal:
        """Los euros retenidos que se pudieron leer. **No es «los euros
        retenidos»**: lo que no se pudo leer no es cero, y de eso informa
        `cuota_con_importe_legible`."""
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
        las que dan clave **y** importe. Es la cuota que califica toda la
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

        **El NIF manda y el `idPersona` sólo rescata**, igual que en
        `_resolver` y por la misma razón: las dos claves no están medidas
        como el mismo identificador entre los dos endpoints, así que una
        entidad que cruzó por NIF no se reintenta por `idPersona`.

        Devuelve `Decimal(0)` cuando no hay nada retenido de esa entidad, y
        ese cero **está medido**: el censo entero viaja en `self.celdas` y
        `cuota_atribuible` dice qué parte de él se pudo imputar."""
        if nif is not None:
            return self.por_nif.get(nif, Decimal(0))
        if id_persona is not None:
            return self.por_id_persona.get(id_persona, Decimal(0))
        return Decimal(0)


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
    retenido: Decimal | None


class Celda(_CeldaBase):
    """Una fila del agregado ya resuelta contra L1.

    `l1 is None` significa **no había contrapartida**, y es distinto de
    `Decimal(0)`, que significa que L1 sostiene cero euros para esa
    entidad. Esa distinción es la que separa el cero-por-vacío del
    cero-por-roto, así que la lleva el tipo encima en vez de dejarla a una
    convención que el siguiente lector puede no conocer.

    `retenido` lleva la misma distinción: `None` significa **no hay clave
    con la que atribuir nada** -- y entonces tampoco hay `l1` --, mientras
    que `Decimal(0)` significa que se miró el censo de cuarentena del
    ejercicio y esa entidad no tiene nada retenido. Que sea obligatorio,
    sin valor por defecto, es lo que hace imposible publicar una
    discrepancia sin haber mirado."""

    __slots__ = ()

    def __new__(
        cls, nif, id_persona, ejercicio, fuente, l1, clave, id_persona_en_l1, retenido
    ):
        celda = super().__new__(
            cls,
            nif,
            id_persona,
            ejercicio,
            fuente,
            l1,
            clave,
            id_persona_en_l1,
            retenido,
        )
        if clave is None and l1 is not None:
            raise CeldaIncoherente(
                f"una celda del ejercicio {ejercicio} dice no tener clave con "
                f"la que cruzar y a la vez traer un total de L1 ({l1}): una de "
                f"las dos cosas es falsa"
            )
        if (clave is None) != (retenido is None):
            raise CeldaIncoherente(
                f"una celda del ejercicio {ejercicio} tiene clave={clave!r} y "
                f"retenido={retenido!r}: con clave, la retención de nuestra "
                f"cuarentena está medida y vale al menos cero; sin clave no se "
                f"le puede atribuir ninguna, y dejarla opcional devolvería la "
                f"conciliación al estado en que publicaba discrepancias sin "
                f"haber mirado su causa"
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

    @property
    def diferencia_no_retenida(self) -> Decimal | None:
        """La parte de la diferencia que **no** explica nuestra propia
        cuarentena. `None` cuando no hubo contrapartida, por el mismo
        motivo que `diferencia`.

        Puede salir negativa, y se publica tal cual: significa que
        retenemos más euros de esa entidad que los que faltan, lo que a su
        vez significa que L1 sostiene concesiones suyas que el agregado no
        cuenta. Redondearla a cero taparía justo esa señal."""
        diferencia = self.diferencia
        if diferencia is None:
            return None
        return diferencia - self.retenido

    def linea(self) -> str:
        """La línea con la que esta celda se publica en el parte.

        Existe para que **no haya un sitio donde una discrepancia se pueda
        imprimir sin su retención al lado**. El detalle de discrepancias
        vivía en `_main`, que las sacaba con la diferencia a secas; ahora
        el tipo es el dueño de la línea y la retención no es opcional en
        ella."""
        cabeza = f"    {self.nif or self.id_persona}: fuente {self.fuente}"
        if self.l1 is None:
            return (
                f"{cabeza} - L1 no tiene nada suyo; "
                f"retenido en nuestra cuarentena {self.retenido}"
            )
        return (
            f"{cabeza} - L1 {self.l1} = {self.diferencia}; "
            f"retenido en nuestra cuarentena {self.retenido}, "
            f"sin explicar {self.diferencia_no_retenida}"
        )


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
    contrapartida antes que el de discrepancias.

    **Y guarda la retención de nuestra propia cuarentena, obligatoria.**
    `retencion` no tiene valor por defecto: no hay forma de construir un
    resultado -- ni de llamar a `conciliar` -- sin haber mirado qué parte
    del hueco es nuestra. Es el mismo mecanismo que el denominador: no una
    comprobación que alguien pueda olvidar ejecutar, sino un dato sin el
    cual el objeto no existe."""

    poblacion: str
    ejercicio: int
    celdas: tuple[Celda, ...]
    retencion: RetencionCuarentena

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

    # ------------------------------------- lo que retenemos nosotros

    @property
    def con_retencion(self) -> tuple[Celda, ...]:
        """Las celdas a las que nuestra propia cuarentena les está
        quitando euros. Incluye las *sin contrapartida*: si todas las filas
        de una entidad se cuarentenaron, L1 no tiene nada suyo y el parte
        la enseñaba como «el backfill nunca la trajo»."""
        return tuple(c for c in self.celdas if c.retenido)

    @property
    def cuota_discrepancias_con_retencion(self) -> Cuota:
        """De la población entera, cuántas filas discrepan **y** tienen
        cuarentena nuestra detrás.

        **El denominador es `self.filas`, no `len(self.discrepancias)`**, y
        no por simetría estética. Las discrepancias son justamente el
        subconjunto que se consiguió cruzar: normalizar ahí publicaría
        «la cuarentena explica el 100 % de las discrepancias» sobre la
        única que cruzó, que es el error que esta clase existe para hacer
        inexpresable."""
        return Cuota(
            sum(1 for c in self.discrepancias if c.retenido),
            self.filas,
            self.poblacion,
        )

    @property
    def cuota_dinero_retenido(self) -> Cuota:
        """Euros del ejercicio que están en **nuestra** cuarentena y no en
        L1, sobre el dinero que declara la fuente. Es la cifra que el
        propietario necesita para decidir D6-9: sin ella, «dejarlo como
        está» es indistinguible de no haber decidido."""
        return Cuota(
            sum((c.retenido for c in self.celdas if c.retenido), Decimal(0)),
            self.dinero_de_la_fuente,
            self.poblacion,
        )

    def informe(self) -> str:
        """El parte, con los cuatro estados **siempre** y la cobertura
        antes que las discrepancias.

        El orden no es estético. Una lista de discrepancias vacía sobre
        cobertura cero es el aspecto exacto de «todo cuadra», y es el
        estado en que está este proyecto hasta que el propietario lance la
        corrida del año (decisión O6-2).

        **El detalle de las celdas lo publica este método y no `_main`.**
        Vivía allí, con la diferencia a secas y sin la retención al lado;
        moverlo aquí es lo que hace que no quede un sitio donde publicar
        una discrepancia sin decir qué parte de ella es nuestra. Se
        imprimen las 20 mayores por diferencia absoluta y, **antes**, las
        que nuestra cuarentena explica aunque no discrepen -- las *sin
        contrapartida* con retención, que es el caso que el parte ocultaba
        peor."""
        retenidas_sin_comparar = tuple(
            c for c in self.con_retencion if c.l1 is None
        )
        mayores = sorted(
            self.discrepancias, key=lambda c: abs(c.diferencia), reverse=True
        )[:20]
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
                f"NUESTRA CUARENTENA del ejercicio {self.ejercicio} -- lo que "
                f"falta en L1 por causa nuestra, no de BDNS.",
                f"Población: {self.retencion.poblacion} -- "
                f"{self.retencion.filas} filas en "
                f"{len(self.retencion.ventanas)} días, "
                f"{self.retencion.dinero} € legibles.",
                f"  con importe legible:      "
                f"{_cuota(self.retencion.cuota_con_importe_legible)}",
                f"  atribuibles a entidad:    "
                f"{_cuota(self.retencion.cuota_atribuible)}",
                f"  del dinero, retenido:     "
                f"{_cuota(self.cuota_dinero_retenido)}",
                # "discrepa" y no "discrepan": el parte tiene ya una línea
                # que empieza por "discrepan:" y un lector -- humano o
                # test -- que busque esa palabra tiene que encontrar una
                # sola línea, la del recuento.
                f"  discrepa Y retenemos:     "
                f"{_cuota(self.cuota_discrepancias_con_retencion)}",
                f"  retenidas sin comparar:   {len(retenidas_sin_comparar)} "
                f"de {self.filas}",
                *[c.linea() for c in retenidas_sin_comparar[:20]],
                *[c.linea() for c in mayores],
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
    retencion: RetencionCuarentena,
) -> ResultadoConciliacion:
    """Cruza `filas` del agregado contra `totales` de L1, **descontando lo
    que retiene nuestra propia cuarentena**.

    Función pura: ni red, ni base de datos, ni reloj. `filas` es el
    agregado tal cual lo devuelve la fuente, **de todos los ejercicios**:
    el parámetro `ejercicio` de la API se descarta en silencio y devuelve
    la tabla entera (`_medido.md` §4.1, y
    `tests/test_filtros_diferenciales.py` lo comprueba en vivo), así que
    la separación por ejercicio se hace aquí y no allí. Si alguna vez
    empieza a filtrar, esa prueba diferencial se pone roja y esto se puede
    simplificar; hasta entonces, no.

    `retencion` no lleva valor por defecto **a propósito**: es lo que hace
    imposible producir un resultado sin haber mirado la cuarentena. Una
    retención vacía es una respuesta legítima -- «de este ejercicio no
    retenemos nada» -- y se publica con su denominador; omitirla, no lo
    es."""
    if totales.ejercicio != ejercicio:
        raise ValueError(
            f"los totales de L1 son del ejercicio {totales.ejercicio} y se "
            f"pidió conciliar el {ejercicio}"
        )
    if retencion.ejercicio != ejercicio:
        raise ValueError(
            f"la retención de cuarentena es del ejercicio {retencion.ejercicio} "
            f"y se pidió conciliar el {ejercicio}: descontar la cuarentena de "
            f"un año del hueco de otro fabricaría explicaciones"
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
        celdas=tuple(_resolver(f, totales, retencion) for f in del_ejercicio),
        retencion=retencion,
    )


def _resolver(
    fila: dict, totales: TotalesL1, retencion: RetencionCuarentena
) -> Celda:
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
            retenido=retencion.retenido_de(nif=nif, id_persona=None),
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
            retenido=retencion.retenido_de(nif=None, id_persona=id_persona),
        )
    return Celda(
        nif=None,
        id_persona=None,
        ejercicio=totales.ejercicio,
        fuente=fuente,
        l1=None,
        clave=None,
        id_persona_en_l1=None,
        retenido=None,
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

#: Las otras dos. `cuarentena` guarda la referencia y `l0_paginas` el
#: registro al que apunta: hacen falta las dos para saber cuántos euros de
#: un ejercicio están retenidos por causa nuestra.
CUARENTENA = "cuarentena"
TABLA_L0 = "l0_paginas"

#: Lo que el modo de sólo lectura **comprueba** antes de leer -- no lo que
#: fabrica: este modo no aplica migraciones (O6-1, O6-2). Hasta la ronda de
#: arreglos B exigía sólo `concesion`, así que la conciliación podía correr
#: sobre una base sin `cuarentena` y publicar discrepancias sin haber
#: podido mirar nunca su causa.
TABLAS_EXIGIDAS = (TABLA, CUARENTENA, TABLA_L0)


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
    mismo resultado, y **ninguna de las dos usa el índice de
    `fecha_concesion` que la decisión O6-1 metió dentro de `0007`.**
    Este docstring afirmaba que sólo la forma de rango podía usarlo; es
    falso, y lo es por medición, no por opinión -- revisión de costuras
    §5.1, sobre una `concesion` real de 654.906 filas, 256 MB, tras
    `VACUUM ANALYZE`:

    | forma | plan | tiempo |
    |---|---|---|
    | rango medio abierto (ésta) | **Seq Scan** | 836 / 694 ms |
    | `EXTRACT(YEAR …) = 2025` | Parallel Seq Scan | 634 ms |
    | rango con `enable_seqscan=off` | Index Scan | **759 ms** -- *peor* |

    El motivo no es la forma de la consulta: es la selectividad. El rango
    pedido es el **100 %** de la tabla que el backfill de 2025 produce, y
    un índice no puede ayudar a una consulta que quiere todas las fechas.
    Esto **no** dice que O6-1 esté mal: el índice sirve al paso de lápidas,
    que va por día (0,487 ms con Index Scan sobre un día mediano), que es
    justo lo que la migración dice que hace.

    Lo que sí queda en pie del rango medio abierto es que será la forma
    correcta el día que `concesion` sostenga más de un ejercicio. Hoy no
    compra rendimiento, y decirlo así es gratis: la alternativa era dejar
    escrita una ventaja que no existe, y que la próxima persona que quiera
    tocar esta consulta creyera que no puede.

    Que `ejercicio` **sea** el año de `fechaConcesion` está medido: 19 de
    19 celdas (entidad, año), no es el año de convocatoria ni el de pago.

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


def retencion_de_cuarentena(
    conn: psycopg.Connection, *, ejercicio: int
) -> RetencionCuarentena:
    """Lo que nuestra propia `cuarentena` retiene de `ejercicio`, resuelto
    contra L0.

    **Por qué hace falta una consulta y no una columna.** `cuarentena` no
    guarda ni el NIF ni el importe: guarda la referencia a la observación
    de L0 -- las seis coordenadas del grano de `l0_paginas` más la
    `posicion` del registro dentro de su `contenido` -- y nunca una copia
    del registro. Está argumentado en `0007`: L0 ya es la copia, y una
    segunda podría divergir de la primera. La contrapartida es ésta: para
    saber de quién y de cuánto son los euros retenidos hay que volver a L0
    por donde la fila de cuarentena dice.

    **Por qué el ejercicio se filtra por `ventana` y no por la
    `fechaConcesion` del registro.** Porque `ventana` **es** la
    `fecha_concesion`: `l1.guardar_concesiones` rechaza el lote entero si
    alguna concesión trae otra fecha (`VentanaAjena`), así que la etiqueta
    y el campo no pueden divergir. Y porque `ventana` siempre está y
    siempre es ISO (`cuarentena_ventana_es_iso`), mientras que una fila de
    cuarentena es por definición un registro que no se pudo normalizar y
    puede que su `fechaConcesion` no sea legible. Filtrar por lo que puede
    faltar dejaría fuera justo las filas más rotas.

    **Sólo las pendientes** (`resuelta_en IS NULL`). Una fila resuelta se
    reprocesó y ya está en L1: contarla otra vez restaría dos veces el
    mismo euro del mismo hueco.

    **Qué sale de aquí y qué no.** Salen el NIF, el `idPersona` y el
    importe. **El nombre no sale**: se lee para extraer el primer token y
    ahí acaba. Las filas de D6-9 llevan un asterisco no inicial en el
    `beneficiario`, y la restricción 1 no se relaja por comodidad de
    diagnóstico -- ni se persiste, ni se imprime, ni viaja en la celda.

    **Lo que esta función no puede resolver, y lo publica en vez de
    disimularlo.** Un registro sin importe legible, o sin NIF ni
    `idPersona`, entra en el censo y no en la atribución:
    `cuota_con_importe_legible` y `cuota_atribuible` lo dicen con su
    denominador. Una `posicion` que caiga fuera del array de su página
    -- que no debería ocurrir, porque `fetched_at` fija la observación
    exacta -- da los tres valores a `None` y cae en el mismo sitio.

    **Coste.** Una fila de `cuarentena` pendiente por vuelta, con el
    `contenido` de su página convertido a `jsonb` una sola vez por fila
    (de ahí el `LATERAL`). No está medida a escala de año contra una base
    real, porque el proyecto no tiene ninguna con el año cargado: `0007`
    y `0008` no se han aplicado nunca a ninguna base persistente. Lo que
    sí está medido es la población que la hace necesaria: 150 filas en el
    mayor día de 2025.

    La transacción es del llamante, como en todo lo que lee o escribe."""
    _exigir_transaccion(conn, "retencion_de_cuarentena")
    desde = f"{ejercicio:04d}-01-01"
    hasta = f"{ejercicio + 1:04d}-01-01"
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT c.ventana,
                   c.invariante,
                   r.registro ->> 'beneficiario',
                   r.registro ->> 'idPersona',
                   r.registro ->> 'ayudaEquivalente'
              FROM {CUARENTENA} c
              JOIN {TABLA_L0} l
                ON  l.fuente     = c.fuente
                AND l.endpoint   = c.endpoint
                AND l.ventana    = c.ventana
                AND l.page_size  = c.page_size
                AND l.pagina     = c.pagina
                AND l.fetched_at = c.fetched_at
             CROSS JOIN LATERAL (
                   SELECT (l.contenido::jsonb -> c.posicion) AS registro
             ) r
             WHERE c.resuelta_en IS NULL
               AND c.ventana >= %s
               AND c.ventana <  %s
             ORDER BY c.id
            """,
            (desde, hasta),
        )
        filas = cur.fetchall()

    return RetencionCuarentena(
        ejercicio=ejercicio,
        celdas=tuple(
            CeldaRetenida(
                ventana=ventana,
                invariante=invariante,
                nif=extraer_nif(beneficiario) if isinstance(beneficiario, str) else None,
                id_persona=_entero(id_persona),
                ayuda_equivalente=_euros_o_nada(ayuda),
            )
            for ventana, invariante, beneficiario, id_persona, ayuda in filas
        ),
    )


def _entero(valor: object) -> int | None:
    try:
        return int(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _euros_o_nada(valor: object) -> Decimal | None:
    """Como `_euros`, pero un importe ausente o ilegible **no es un error
    aquí**: es lo normal en una tabla de registros que no se pudieron
    normalizar, y se cuenta en `cuota_con_importe_legible` en vez de
    abortar el parte entero. Donde sí es un error es en el agregado, y
    allí `_euros` lo sigue siendo."""
    if valor is None:
        return None
    try:
        return Decimal(str(valor))
    except ArithmeticError:
        return None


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
        filas,
        ejercicio=ejercicio,
        totales=totales_de_l1(conn, ejercicio=ejercicio),
        retencion=retencion_de_cuarentena(conn, ejercicio=ejercicio),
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
            exigir_tablas(conn, TABLAS_EXIGIDAS)
        except EsquemaIncompleto as exc:
            print(f"no se puede conciliar: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        with Cliente(reintentos=3, timeout=60.0) as cliente:
            resultado = conciliar_ejercicio(conn, cliente, ejercicio=ejercicio)
        conn.rollback()

    # El detalle por celda lo publica `informe()`, no este bucle. Vivía
    # aquí, imprimiendo la diferencia a secas, y era el único sitio del
    # proyecto capaz de publicar una discrepancia sin decir qué parte de
    # ella es nuestra cuarentena.
    print(resultado.informe())
    if resultado.cuota_cubierta.numerador != resultado.filas:
        raise SystemExit(1)
    if resultado.discrepancias:
        raise SystemExit(1)


if __name__ == "__main__":
    _main()
