"""La dimensión de entidades: un `GROUP BY` sobre `concesion` vigente que
mantiene `entidad` y `entidad_nombre`.

Capa `db/`. Es una proyección **derivada y recomputable**, no un libro: su
historia ya está en la de `concesion`, y por eso no está versionada. No sale
a la red, no vuelve a extraer NIF y no calcula columnas generadas.

Invariantes:
- Una entidad es un NIF; sin NIF, su `idPersona`. Las grafías no se emparejan
  nunca por parecido ni normalizando: la clave es exacta.
- Se reconstruye por upsert: nunca `DELETE`, nunca `TRUNCATE`. Lo que deja de
  aparecer conserva su fila, con sus recuentos a cero.
- Un resultado vacío o menguado es un error: no se escribe nada y no hay
  bandera para saltárselo.
- Todo desempate se rompe por orden de puntos de código en Python, nunca por
  `ORDER BY`: sin determinismo la dimensión no es recomputable.
- Transacción: del llamante, también cuando se lanza.

Spec: `docs/superpowers/specs/storage/03-entidades.md`.
"""

from __future__ import annotations

import warnings
from contextlib import contextmanager
from decimal import Decimal
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.dominio.errores import ErrorIngesta, ParadaDura
from boe_agent.dominio.tipo_entidad import SIN_CLASIFICAR, tipo_de

#: El libro del que salen las grafías que proyecta este módulo. `entidad` no
#: lleva fuente a propósito (una entidad puede verse en los dos libros y es lo
#: único que los une); una GRAFÍA sí. La proyección del otro libro escribe sus
#: grafías sin tocar éstas, porque el grano de `entidad_nombre` incluye fuente.
FUENTE = "bdns"

#: Proporción mínima de los recuentos vigentes anteriores que una proyección
#: tiene que conservar; por debajo, se rechaza entera. Proporción y no suelo
#: fijo: no hay que revisarla según crece la dimensión. Coincide hoy con los
#: umbrales de otros módulos por casualidad: son políticas independientes.
UMBRAL_MERMA = 0.8

#: Por debajo de este tamaño en bytes una grafía cabe **siempre** en
#: `entidad_nombre_grano`. No es el techo y no decide nada: dice a quién hay
#: que preguntar. Quien decide es la base, porque comprime antes de medir la
#: tupla del índice: `'A' * 4000` cabe y 4.000 caracteres de ruido no.
LIMITE_SEGURO_GRAFIA_BYTES = 2650

#: La clave del `pg_advisory_xact_lock` que serializa las proyecciones entre
#: sí. Literal fijo y nunca un `hash()` del nombre del módulo: `hash()`
#: depende de `PYTHONHASHSEED`, así que dos procesos tomarían candados
#: distintos y se creerían a salvo. Cambiarla deja de serializar nada.
CLAVE_DE_CANDADO = 50_008_0001

_TABLA_CONCESION = "concesion"
_TABLA_ENTIDAD = "entidad"
_TABLA_ENTIDAD_NOMBRE = "entidad_nombre"

#: La restricción diferida del esquema: `entidad.nombre_preferido` tiene que
#: ser una grafía observada de esa misma entidad. Se adelanta a propósito
#: dentro de `proyectar_entidades` -- ver `_forzar_la_restriccion_diferida`.
_RESTRICCION_DIFERIDA = "entidad_nombre_preferido_observado"

#: Los nombres de las poblaciones que este módulo publica. Viajan dentro de
#: cada `Cuota` porque una cifra sin denominador ni población no afirma nada
#: comprobable: el mismo recuento sobre el día entero y sobre las
#: organizaciones da dos porcentajes distintos e indistinguibles al leerlos.
POBLACION_CONCESIONES = (
    "concesiones vigentes de BDNS (concesion WHERE valid_to IS NULL), "
    "no registros recibidos de la API"
)
POBLACION_DINERO = (
    "ayuda_equivalente de las concesiones vigentes de BDNS "
    "(concesion WHERE valid_to IS NULL); ayuda_equivalente y no importe, "
    "que para instrumentos de GARANTÍA sobrestima hasta 16,7x"
)
POBLACION_ENTIDADES = "filas de la dimensión entidad (todas las procedencias)"
POBLACION_ENTIDADES_CON_NIF = (
    "entidades de la dimensión con NIF (entidad WHERE nif IS NOT NULL)"
)
POBLACION_DINERO_CON_ENTIDAD = "euros de ayuda_equivalente vigentes con fila en entidad"
POBLACION_RECUENTOS = (
    "recuentos vigentes que la dimensión sostenía antes de esta pasada "
    "(suma de entidad_nombre.veces > 0 de este libro)"
)



class DimensionVacia(ParadaDura):
    """La proyección produjo cero entidades y aplicarla vaciaría una dimensión
    que sostiene recuentos. No se escribe nada.

    Dos maneras de llegar, que el mensaje distingue porque el arreglo es
    distinto: L1 tiene filas vigentes y no salió ninguna entidad (bug de este
    módulo: toda fila vigente trae beneficiario e `id_persona`), o L1 está
    vacío y la dimensión sí sostiene recuentos (algo enterró la tabla).

    Por qué: un lote vacío pondría `veces = 0` en todas las grafías y
    devolvería un reparto de aspecto normal. Proyectar sobre una base recién
    migrada **no** es este error: ahí no hay nada que destruir, y sin esa
    distinción la primera ejecución de todas no tendría camino de vuelta.
    """


class DimensionMenguada(ParadaDura):
    """La proyección conservaría menos grafías con recuento de las que
    `UMBRAL_MERMA` permite. No se escribe nada.

    **Cuenta supervivientes, no llegadas**: superviviente es una grafía que
    tenía `veces > 0` y sigue teniéndolo, mirando su clave **después** de las
    promociones, para que una entidad que adquiere un NIF --y por tanto cambia
    de clave-- no cuente como pérdida.

    Por qué: `DimensionVacia` sólo ve el extremo, y una proyección que trae
    tres de las grafías de una entidad no está vacía pero pone el resto a cero.
    Si la desaparición fuera real hay que comprobarla contra la fuente y
    aplicarla como cambio deliberado, nunca bajando `UMBRAL_MERMA`.
    """


class IdPersonaNoPositivo(ErrorIngesta):
    """`concesion` vigente sostiene un `id_persona` que no es positivo. No se
    escribe nada, y la transacción del llamante sigue viva: se lanza antes de
    tocar la base y el mensaje dice qué `id` mirar.

    Por qué: por el camino normal ese valor ya no llega a L1 (lo rechazan la
    CHECK del esquema y su espejo en el parseo, que manda la fila a
    cuarentena); esto cubre las filas escritas antes de aquella guarda. Sin
    esto una sola de ellas mataba toda pasada posterior con un error crudo,
    fuera de `ErrorIngesta` y sin nombrar la fila."""


class DimensionIncoherente(ParadaDura):
    """Una restricción de `entidad` o `entidad_nombre` rechazó una fila que
    esta proyección intentó escribir.

    **Lo que NO arregla**: la transacción del llamante queda rota igual
    (`InFailedSqlTransaction`), porque el error llega de la base después de
    haber escrito. El llamante tiene que hacer `rollback()`.

    Por qué: describe un bug nuestro y aun así se reetiqueta, porque el
    contrato del proyecto es que un fallo de ingesta llega como `ErrorIngesta`
    -- así el llamante puede reconocerlo en su manejador en vez de ver subir
    una excepción cruda que su contrato no nombra. Diagnóstico: el nombre de
    la restricción."""


class EntidadSinGrafiaRetenible(ErrorIngesta):
    """Una entidad se queda sin ninguna grafía que el índice pueda guardar.
    No se escribe nada.

    Se lanza antes de escribir nada en la dimensión, así que la transacción
    del llamante sigue viva. El matiz: la criba puede haber creado antes un
    `CREATE TEMP TABLE ... ON COMMIT DROP`, DDL transaccional invisible fuera
    de la sesión, pero escritura al fin.

    Por qué: es el extremo de `GrafiaInretenible` -- mientras quede una grafía
    escribible la larga se aparta y la proyección sigue. Sin ninguna no hay
    `nombre_preferido` que escribir, la entidad no es escribible y sus
    concesiones se quedarían sin fila en `entidad`."""


class GrafiaInretenible(UserWarning):
    """Una grafía observada no cabe en `entidad_nombre_grano` y no se
    guarda. Se cuenta, se publica y se avisa; no aborta.

    `beneficiario_raw` es `text` sin tope y el índice del grano es un btree,
    que no admite una tupla de más de ~2.704 bytes. La columna no lleva límite
    de longitud a propósito: inventar un número que la fuente no da sería
    fabricar un dato. Quien decide si cabe es la base, no una constante.

    Por qué avisa en vez de abortar: el error crudo de la base dejaba **toda**
    la dimensión sin poder construirse mientras esa fila siguiera vigente en
    L1, porque esta proyección es de toda la tabla y no tiene ventana ni
    cuarentena. Un beneficiario con nombre largo bloqueaba el proyecto."""


class EntidadHundida(UserWarning):
    """Una entidad pierde más de `1 - UMBRAL_MERMA` de sus recuentos
    vigentes en una sola pasada. Se cuenta, se publica y se avisa; no
    rechaza.

    Se publica con su denominador en `ResultadoEntidades.peor_hundimiento` y
    `entidades_hundidas`.

    Por qué no rechaza: `DimensionMenguada` mira la tabla entera y una
    catástrofe concentrada en una entidad es pequeña vista desde arriba, pero
    un rechazo por entidad al mismo umbral es inusable -- 2.068 de las 2.238
    entidades de un día real (92,4 %) tienen una sola concesión, así que
    retirar un registro de cualquiera es perder el 100 % de esa entidad."""


class DerivaNifIdPersona(UserWarning):
    """El 1:1 entre NIF e `idPersona` dejó de cumplirse en los datos. Avisa;
    no aborta ni deja de escribir.

    Qué hace la proyección cuando salta:

    - **Un `idPersona` con varios NIF**: cada NIF sigue siendo su propia
      entidad (el NIF es la clave donde lo hay). El `idPersona` se guarda en
      **una sola**, la del NIF menor en orden de puntos de código, porque
      `entidad_id_persona_unico` no admite dos. Las demás quedan con
      `id_persona` NULL: se pierde un puntero de vuelta, no un dato -- las
      filas de `concesion` conservan el suyo.
    - **Un NIF con varios `idPersona`**: la entidad es una sola, la del NIF, y
      guarda el `idPersona` menor.

    Por qué: `idPersona` es un id interno de BDNS sin contrato público, y
    abortar dejaría que tumbase una ventana entera. Las dos resoluciones son
    deterministas porque la dimensión tiene que ser recomputable, y un
    desempate por orden de llegada la rompería.
    """


class Cuota(NamedTuple):
    """Una cifra publicada, con su denominador y el nombre de su población
    **pegados al valor**.

    Existe para que no se pueda publicar un porcentaje suelto. `numerador` y
    `denominador` son `int` para recuentos y `Decimal` para dinero -- nunca
    `float`, que para importes perdería exactitud."""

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


class ResultadoEntidades(NamedTuple):
    """El reparto de una proyección, con las ocho cuotas que publica:
    `peor_hundimiento`, `cuota_recuentos_conservados`, `cuota_no_atribuidos`,
    `cuota_dinero_no_atribuido`, `cuota_nif_sin_forma_juridica`,
    `cuota_utes`, `cuota_sin_clasificar` y `cuota_dinero_sin_clasificar`.

    `concesiones_vigentes` es el denominador de todo lo demás y por eso viaja
    aquí: un reparto sin él no permite comprobar que la suma cuadra."""

    concesiones_vigentes: int
    entidades_nuevas: int
    entidades_actualizadas: int
    entidades_promovidas: int
    entidades_liberadas: int
    entidades_retenidas: int
    entidades_hundidas: int
    grafias_nuevas: int
    grafias_actualizadas: int
    grafias_retenidas_a_cero: int
    grafias_inretenibles: int
    peor_hundimiento: Cuota
    cuota_recuentos_conservados: Cuota
    cuota_no_atribuidos: Cuota
    cuota_dinero_no_atribuido: Cuota
    cuota_nif_sin_forma_juridica: Cuota
    cuota_utes: Cuota
    cuota_sin_clasificar: Cuota
    cuota_dinero_sin_clasificar: Cuota


class _Entidad:
    """Una entidad en construcción: lo que se sabe de ella antes de
    escribirla. No es parte de la API pública."""

    __slots__ = ("clave", "nif", "id_persona", "grafias")

    def __init__(self, clave: str, nif: str | None) -> None:
        self.clave = clave
        self.nif = nif
        self.id_persona: int | None = None
        self.grafias: dict[str, int] = {}

    @property
    def nombre_preferido(self) -> str:
        """La grafía más frecuente por frecuencia sobre cadenas **exactas**;
        el empate se rompe por orden de puntos de código.

        Por qué: jamás por parecido, ni normalizando acentos ni mayúsculas --
        emparejar nombres rompería una entidad en decenas o fundiría dos, y
        los dos errores son invisibles. Y el desempate en Python y no con
        `ORDER BY`: la colación de PostgreSQL depende de la base, así que la
        misma tabla proyectada en dos bases daría dos nombres distintos."""
        return min(self.grafias.items(), key=lambda par: (-par[1], par[0]))[0]


def _exigir_transaccion(conn: psycopg.Connection, funcion: str) -> None:
    """Lanza `ValueError` si `conn.autocommit` es `True`. Precondición de todo
    lo que escribe aquí.

    Por qué: sin `autocommit=False` no hay transacción que el llamante
    controle, y la atomicidad "una proyección, un commit" dejaría de existir
    sin que nada fallara."""
    if conn.autocommit:
        raise ValueError(
            f"{funcion} exige conn.autocommit is False: la transacción es "
            f"del llamante, y sin ella una proyección a medias quedaría "
            f"escrita"
        )


# --- lectura ------------------------------------------------------------------


def _concesiones_vigentes(conn: psycopg.Connection) -> int:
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
    """Una fila por (NIF, `id_persona`, grafía) con su recuento de filas
    **vigentes** y su suma de `ayuda_equivalente`. El `GROUP BY` lo hace la
    base: es lo que la tabla sabe hacer mejor, y devuelve órdenes de
    magnitud menos filas que `concesion`. Transacción: del llamante.

    Por qué trae también el dinero: la conexión está en `READ COMMITTED` y
    cada sentencia toma su propia instantánea, así que repartir las cifras
    entre varias lecturas publicaría un reparto del que no hubo ningún
    instante en que todo fuera cierto a la vez. Una sentencia, una
    instantánea: `concesiones_vigentes` y las dos cuotas sobre `concesion`
    salen de estas filas y no de consultas aparte."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT nif_beneficiario, id_persona, beneficiario_raw, count(*), "
                "       sum(ayuda_equivalente) "
                "FROM {t} WHERE valid_to IS NULL "
                "GROUP BY nif_beneficiario, id_persona, beneficiario_raw"
            ).format(t=sql.Identifier(_TABLA_CONCESION))
        )
        return cur.fetchall()


def _entidades_almacenadas(conn: psycopg.Connection) -> dict[str, tuple]:
    """`clave -> (nif, id_persona)` de lo que ya hay en la dimensión."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT clave, nif, id_persona FROM {t}").format(
                t=sql.Identifier(_TABLA_ENTIDAD)
            )
        )
        return {clave: (nif, idp) for clave, nif, idp in cur.fetchall()}


def _grafias_almacenadas(conn: psycopg.Connection) -> list[tuple]:
    """`(id, entidad_clave, nombre_raw, fuente, veces)` de las grafías **de
    este libro**.

    Se leen todas las de `FUENTE`, no sólo las de recuento positivo: una
    grafía retenida a cero que vuelve a observarse es una actualización, no un
    alta, y contarla como alta fabricaría una primera aparición que no ocurrió.

    Por qué el filtro por `fuente`: sin él esta proyección leería también las
    grafías del otro libro, que nunca pueden estar en su lote, las pondría a
    cero y, pasado el umbral, `DimensionMenguada` la bloquearía a sí misma
    para siempre."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT id, entidad_clave, nombre_raw, fuente, veces FROM {t} "
                "WHERE fuente = %s"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD_NOMBRE)),
            (FUENTE,),
        )
        return cur.fetchall()


# --- resolución de claves -----------------------------------------------------


def _resolver(
    agregado: list[tuple], almacenadas: dict[str, tuple]
) -> tuple[dict[str, _Entidad], dict[str, str]]:
    """Del agregado de L1 a las entidades, con sus claves ya decididas.

    Devuelve `(entidades_por_clave, promociones)`, donde `promociones` va
    de la clave `idp:N` que ya existe a la clave `nif:X` que le
    corresponde ahora."""
    _verificar_id_persona_positivo(agregado)

    nifs_por_id_persona: dict[int, set[str]] = {}
    for nif, id_persona, _nombre, _veces, _dinero in agregado:
        if nif is not None:
            nifs_por_id_persona.setdefault(id_persona, set()).add(nif)

    # "Una clave publicada no se desaprende": si la dimensión ya tiene un NIF
    # para este `id_persona` y esta pasada no lo trae, es más probable que sea
    # un hueco de la fuente que una corrección. El esquema permite el
    # retroceso; la decisión de no hacerlo es de aquí.
    nif_almacenado_por_id_persona = {
        idp: nif for nif, idp in almacenadas.values() if nif is not None and idp
    }

    def _nif_del_cubo(id_persona: int) -> str | None:
        """El NIF al que pertenece una fila SIN NIF propio, si su
        `id_persona` tiene uno por algún otro lado."""
        del_lote = nifs_por_id_persona.get(id_persona)
        if del_lote:
            return min(del_lote)
        return nif_almacenado_por_id_persona.get(id_persona)

    entidades: dict[str, _Entidad] = {}
    id_personas_por_clave: dict[str, set[int]] = {}
    for nif, id_persona, nombre, veces, _dinero in agregado:
        efectivo = nif if nif is not None else _nif_del_cubo(id_persona)
        clave = f"nif:{efectivo}" if efectivo is not None else f"idp:{id_persona}"
        entidad = entidades.get(clave)
        if entidad is None:
            entidad = entidades[clave] = _Entidad(clave, efectivo)
        entidad.grafias[nombre] = entidad.grafias.get(nombre, 0) + veces
        id_personas_por_clave.setdefault(clave, set()).add(id_persona)

    _asignar_id_persona(entidades, id_personas_por_clave)

    promociones = _promociones_seguras(entidades, almacenadas)
    _un_solo_dueno_por_id_persona(entidades)
    # Una promoción cuyo destino acaba de perder el `id_persona` sobre el
    # que se calculó ya no es la misma promoción: se retira.
    promociones = {
        vieja: nueva
        for vieja, nueva in promociones.items()
        if entidades[nueva].id_persona == int(vieja.removeprefix("idp:"))
    }
    return entidades, promociones


def _verificar_id_persona_positivo(agregado: list[tuple]) -> None:
    """Lanza `IdPersonaNoPositivo` si el agregado trae algún `id_persona` que
    no es positivo. No toca la base. Ver esa clase para por qué existe además
    de la CHECK del esquema y de su espejo en el parseo."""
    malos = sorted({fila[1] for fila in agregado if fila[1] is not None and fila[1] <= 0})
    if not malos:
        return
    raise IdPersonaNoPositivo(
        f"concesion vigente sostiene {len(malos)} id_persona no positivo(s) "
        f"{malos[:5]}: `entidad` construye su clave primaria generada sobre "
        f"ese valor ('idp:' || id_persona) y `entidad_id_persona_positivo` "
        f"lo rechaza. No se escribe nada. Esas filas son anteriores a "
        f"`concesion_id_persona_positivo`; hay que reprocesarlas desde L0, "
        f"donde el parser las mandará ahora a cuarentena"
    )


def _un_solo_dueno_por_id_persona(entidades: dict[str, _Entidad]) -> None:
    """La invariante, en un solo sitio: **ningún `id_persona` se reclama
    dos veces en un lote**. Deja a `None` el `id_persona` del perdedor y
    avisa con `DerivaNifIdPersona`. No toca la base.

    **Gana el empate la clave menor en orden de puntos de código.** Corre
    siempre, no sólo en el camino que puede romperla.

    Por qué basta esa regla: una entidad `idp:N` no puede ceder su
    `id_persona` --es parte de su clave generada y quitárselo la dejaría
    inescribible--, y no hace falta excepción para ella porque `'idp:' <
    'nif:'` y son los dos únicos prefijos que el esquema produce. Sin esto, el
    upsert chocaba contra `entidad_id_persona_unico` después de escribir."""
    duenyo: dict[int, str] = {}
    for clave, entidad in sorted(entidades.items()):
        id_persona = entidad.id_persona
        if id_persona is None:
            continue
        anterior = duenyo.get(id_persona)
        if anterior is None:
            duenyo[id_persona] = clave
            continue
        ganador, perdedor = sorted((anterior, clave))
        duenyo[id_persona] = ganador
        entidades[perdedor].id_persona = None
        warnings.warn(
            f"deriva NIF<->idPersona: el idPersona {id_persona} lo reclaman "
            f"{anterior} y {clave} en el mismo lote; se guarda en {ganador} y "
            f"{perdedor} queda sin id_persona. Las filas de concesion "
            f"conservan el suyo, así que no se pierde ningún dato -- sólo un "
            f"puntero de vuelta",
            DerivaNifIdPersona,
            stacklevel=4,
        )


def _promociones_seguras(
    entidades: dict[str, _Entidad], almacenadas: dict[str, tuple]
) -> dict[str, str]:
    """Las promociones `idp:N` -> `nif:X` que **se pueden hacer**. No toca la
    base; avisa con `DerivaNifIdPersona` por cada una que descarta.

    Cuando la clave de destino ya está ocupada **no promueve**: deja las dos
    filas donde están y le devuelve a la entidad del lote el `id_persona` que
    su fila ya tenía almacenado --que puede ser otro, o ninguno-- para que el
    upsert no intente robarle el suyo al fantasma. No se pierde nada: las
    grafías del fantasma siguen colgando de él y el fantasma aparece en
    `entidades_retenidas`.

    Por qué: `_promover` cambia la PRIMARY KEY (`clave` es generada), así que
    promover contra una clave existente rompe `entidad_pkey` con un error
    crudo después de escribir, y el estado que lo dispara es persistente: la
    dimensión dejaría de ser recomputable."""
    promociones: dict[str, str] = {}
    for clave, entidad in sorted(entidades.items()):
        if entidad.nif is None or entidad.id_persona is None:
            continue
        vieja = f"idp:{entidad.id_persona}"
        if vieja not in almacenadas:
            continue
        if clave not in almacenadas:
            promociones[vieja] = clave
            continue
        warnings.warn(
            f"deriva NIF<->idPersona: {clave} ya existe y el idPersona "
            f"{entidad.id_persona} sigue ocupado por {vieja}, así que no se "
            f"promueve: las dos filas se quedan donde están y {clave} "
            f"conserva el id_persona que ya tenía. Ninguna grafía se pierde",
            DerivaNifIdPersona,
            stacklevel=3,
        )
        entidad.id_persona = almacenadas[clave][1]
    return promociones


def _asignar_id_persona(
    entidades: dict[str, _Entidad], id_personas_por_clave: dict[str, set[int]]
) -> None:
    """Reparte los `id_persona` entre las entidades, con la restricción de
    que cada uno cabe en **una sola** fila (`entidad_id_persona_unico`). No
    toca la base; avisa con `DerivaNifIdPersona` cuando el reparto no es
    trivial.

    Por qué: el 1:1 entre NIF e `idPersona` se cumple en los datos, así que
    cualquier otra cosa es deriva y sale por el aviso, nunca en silencio."""
    duenyo: dict[int, str] = {}
    for clave, id_personas in sorted(id_personas_por_clave.items()):
        for id_persona in id_personas:
            anterior = duenyo.get(id_persona)
            if anterior is None:
                duenyo[id_persona] = clave
            elif anterior != clave:
                ganador, perdedor = sorted((anterior, clave))
                duenyo[id_persona] = ganador
                warnings.warn(
                    f"deriva NIF<->idPersona: el idPersona {id_persona} "
                    f"aparece bajo {anterior} y {clave}; se guarda en "
                    f"{ganador} y {perdedor} queda sin id_persona. Las "
                    f"filas de concesion conservan el suyo",
                    DerivaNifIdPersona,
                    stacklevel=3,
                )

    suyos: dict[str, set[int]] = {}
    for id_persona, clave in duenyo.items():
        suyos.setdefault(clave, set()).add(id_persona)

    for clave, entidad in entidades.items():
        candidatos = suyos.get(clave, set())
        if len(candidatos) > 1:
            warnings.warn(
                f"deriva NIF<->idPersona: {clave} aparece con varios "
                f"idPersona ({sorted(candidatos)}); la fila guarda el menor. "
                f"Medido 1:1 sobre 23.922 NIF, en los dos sentidos, con cero "
                f"violaciones",
                DerivaNifIdPersona,
                stacklevel=3,
            )
        entidad.id_persona = min(candidatos) if candidatos else None


class _Cabe(Exception):
    """Señal interna: la grafía de prueba entró en el índice. Se usa para
    salir del `with conn.transaction()` deshaciendo el SAVEPOINT -- no se
    quiere dejar escrita la fila de prueba, sólo saber si cabía."""


def _cribar_grafias_inretenibles(
    conn: psycopg.Connection, entidades: dict[str, _Entidad]
) -> int:
    """Aparta las grafías que `entidad_nombre_grano` no puede guardar y
    devuelve cuántas. Avisa con `GrafiaInretenible` por cada una y lanza
    `EntidadSinGrafiaRetenible` si alguna entidad se queda sin ninguna.
    Transacción: del llamante; puede crear una tabla temporal
    `ON COMMIT DROP`. Corre antes de las guardas y antes de escribir nada.

    Por qué así: quien decide si cabe es la base, no una constante --comprime
    antes de medir la tupla del índice--, y `LIMITE_SEGURO_GRAFIA_BYTES` sólo
    dice a quién preguntar, para que una población normal no pague consultas
    de más. Se pregunta contra una tabla temporal dentro de un SAVEPOINT, y no
    contra `entidad_nombre`, cuya FOREIGN KEY es inmediata y la entidad puede
    no existir todavía."""
    candidatas = [
        (entidad, nombre)
        for entidad in entidades.values()
        for nombre in list(entidad.grafias)
        if len(nombre.encode("utf-8")) > LIMITE_SEGURO_GRAFIA_BYTES
    ]
    if not candidatas:
        return 0

    apartadas = 0
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE IF NOT EXISTS _entidad_nombre_cabe ("
            "  entidad_clave text, nombre_raw text, fuente text,"
            "  UNIQUE (entidad_clave, nombre_raw, fuente)"
            ") ON COMMIT DROP"
        )
        for entidad, nombre in candidatas:
            try:
                with conn.transaction():
                    cur.execute(
                        "INSERT INTO _entidad_nombre_cabe VALUES (%s, %s, %s)",
                        (entidad.clave, nombre, FUENTE),
                    )
                    raise _Cabe
            except _Cabe:
                continue
            except psycopg.errors.ProgramLimitExceeded:
                del entidad.grafias[nombre]
                apartadas += 1
                warnings.warn(
                    f"grafía inretenible en {entidad.clave}: "
                    f"{len(nombre.encode('utf-8'))} bytes no caben en "
                    f"entidad_nombre_grano. No se guarda esa grafía; la "
                    f"entidad y el resto de las suyas sí. El registro crudo "
                    f"sigue entero en concesion y en L0",
                    GrafiaInretenible,
                    stacklevel=3,
                )

    sin_nada = sorted(c for c, e in entidades.items() if not e.grafias)
    if sin_nada:
        raise EntidadSinGrafiaRetenible(
            f"{len(sin_nada)} entidad(es) se quedan sin ninguna grafía que "
            f"el índice pueda guardar: {sin_nada[:5]}. No se escribe nada -- "
            f"sin grafía no hay nombre_preferido, y sin entidad sus "
            f"concesiones se quedarían sin fila en entidad"
        )
    return apartadas


# --- guardas ------------------------------------------------------------------


def _verificar_no_vacia(
    vigentes: int,
    entidades: dict[str, _Entidad],
    grafias_con_recuento: int,
    recuentos_sostenidos: int = 0,
) -> None:
    if entidades:
        return
    if vigentes > 0:
        raise DimensionVacia(
            f"la proyección salió vacía sobre {vigentes} concesiones "
            f"vigentes: cada fila vigente trae beneficiario e id_persona, "
            f"así que cero entidades es un fallo de la proyección, no la "
            f"orden de vaciar la dimensión. Las dos cifras salen del MISMO "
            f"agregado (una sentencia, una instantánea), así que esto no "
            f"puede venir de una escritura concurrente"
        )
    if grafias_con_recuento > 0:
        # Las DOS magnitudes y en este orden: lo que se destruiría son
        # RECUENTOS, y las grafías son sólo las filas donde viven. Quien lee
        # el número de grafías no puede saber el tamaño de lo que se estaba a
        # punto de poner a cero.
        raise DimensionVacia(
            f"no hay ninguna concesión vigente y la dimensión sostiene "
            f"{recuentos_sostenidos} recuentos vigentes repartidos en "
            f"{grafias_con_recuento} grafías con recuento: aplicar esto los "
            f"pondría todos a cero y devolvería un reparto de aspecto "
            f"normal. No se escribe nada"
        )


def _verificar_no_menguada(
    supervivientes: int, anteriores: int, peor: Cuota | None
) -> None:
    """Lanza `DimensionMenguada` si los recuentos supervivientes bajan de
    `UMBRAL_MERMA` por los anteriores. La guarda global, **sobre los
    recuentos** y no sobre el número de cadenas distintas. No toca la base.

    Por qué: superviviente es `min(veces_antes, veces_después)`, lo que queda
    de lo que había. Contando una grafía como superviviente por estar en el
    lote, dejar viva una sola fila por grafía hundía los recuentos sin que la
    guarda dijera nada; el crecimiento no es supervivencia."""
    if supervivientes >= UMBRAL_MERMA * anteriores:
        return
    detalle = (
        ""
        if peor is None
        else (
            f" El hundimiento mayor es {peor.poblacion}: "
            f"{peor.numerador}/{peor.denominador}."
        )
    )
    raise DimensionMenguada(
        f"la proyección conserva {supervivientes} de los {anteriores} "
        f"recuentos vigentes que sostenía la dimensión, por debajo del "
        f"{UMBRAL_MERMA:.0%} que exige UMBRAL_MERMA.{detalle} No se escribe "
        f"nada: dejar la dimensión desactualizada es preferible a dejarla "
        f"vaciada. No hay ninguna bandera para saltarse esto"
    )


# --- escritura ----------------------------------------------------------------


def _promover(conn: psycopg.Connection, promociones: dict[str, str]) -> int:
    """Una entidad del cubo sin NIF que adquiere uno cambia de clave, y sus
    grafías la siguen por `ON UPDATE CASCADE` (`0008`, apartado (4)).

    Se hace **antes** del upsert porque el upsert no ve este caso: la clave
    nueva no choca con la vieja, así que la PRIMARY KEY no dice nada de ella.
    Las que llegan aquí son sólo las **seguras**, filtradas por
    `_promociones_seguras`."""
    if not promociones:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL("UPDATE {t} SET nif = %(nif)s WHERE clave = %(vieja)s").format(
                t=sql.Identifier(_TABLA_ENTIDAD)
            ),
            [
                {"vieja": vieja, "nif": nueva.removeprefix("nif:")}
                for vieja, nueva in promociones.items()
            ],
        )
    return len(promociones)


def _liberar_id_persona(
    conn: psycopg.Connection,
    entidades: dict[str, _Entidad],
    almacenadas: dict[str, tuple],
    promociones: dict[str, str],
) -> int:
    """Suelta un `id_persona` de la fila que lo tiene cuando esta pasada se
    lo asigna a otra. Devuelve cuántas filas soltó.

    Sólo puede ocurrir con la deriva que describe `DerivaNifIdPersona`, y
    sin esto el upsert chocaría contra `entidad_id_persona_unico` y
    abortaría la proyección entera por un campo sin contrato público. Se
    libera **únicamente** de filas que tienen NIF: en una fila `idp:N` el
    `id_persona` es parte de la clave generada, así que ponerlo a NULL
    haría NULL la clave y la rechazaría su NOT NULL."""
    duenyo_nuevo = {
        entidad.id_persona: clave
        for clave, entidad in entidades.items()
        if entidad.id_persona is not None
    }
    a_liberar = [
        clave
        for clave, (nif, id_persona) in almacenadas.items()
        if nif is not None
        and id_persona is not None
        and clave not in promociones
        and duenyo_nuevo.get(id_persona, clave) != clave
    ]
    if not a_liberar:
        return 0
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("UPDATE {t} SET id_persona = NULL WHERE clave = ANY(%s)").format(
                t=sql.Identifier(_TABLA_ENTIDAD)
            ),
            (a_liberar,),
        )
    return len(a_liberar)


def _upsert_entidades(conn: psycopg.Connection, entidades: dict[str, _Entidad]) -> None:
    """Upsert, nunca `TRUNCATE` ni `DELETE`. Arbitra por `ON CONFLICT
    (clave)` y no por `ON CONFLICT (nif)`: `nif` no tiene índice único
    propio a propósito (`0008`, apartado (2)) y esa forma falla con *"there
    is no unique or exclusion constraint matching the ON CONFLICT
    specification"*.

    `clave`, `forma_juridica` y `es_ute` no se nombran: son generadas, y no
    hay ningún valor que quien inserta pueda escribir mal.
    `tipo_entidad` sí se escribe, aquí y en el `DO UPDATE`: depende de dos
    CSV publicados que una columna generada no ve (`0016`, apartado (a)), y
    se mueve en cada pasada para que cambiar el mapeo sea re-proyectar."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} "
                "  (nif, id_persona, nombre_preferido, nombre_preferido_fuente, "
                "   tipo_entidad) "
                "VALUES (%(nif)s, %(id_persona)s, %(nombre)s, %(fuente)s, %(tipo)s) "
                "ON CONFLICT (clave) DO UPDATE SET "
                "  id_persona = EXCLUDED.id_persona, "
                "  nombre_preferido = EXCLUDED.nombre_preferido, "
                "  nombre_preferido_fuente = EXCLUDED.nombre_preferido_fuente, "
                "  tipo_entidad = EXCLUDED.tipo_entidad, "
                # La marca de frescura se mueve también cuando los valores
                # no cambian: la pregunta que contesta es "¿de cuándo es
                # este resumen?", no "¿cuándo cambió". Ver `0008`.
                "  proyectada_en = now()"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD)),
            [
                {
                    "nif": e.nif,
                    "id_persona": e.id_persona,
                    "nombre": e.nombre_preferido,
                    "fuente": FUENTE,
                    "tipo": tipo_de(e.nif),
                }
                for e in entidades.values()
            ],
        )


def _upsert_grafias(conn: psycopg.Connection, entidades: dict[str, _Entidad]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (entidad_clave, nombre_raw, fuente, veces) "
                "VALUES (%(clave)s, %(nombre)s, %(fuente)s, %(veces)s) "
                "ON CONFLICT (entidad_clave, nombre_raw, fuente) "
                "DO UPDATE SET veces = EXCLUDED.veces"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD_NOMBRE)),
            [
                {
                    "clave": entidad.clave,
                    "nombre": nombre,
                    "fuente": FUENTE,
                    "veces": veces,
                }
                for entidad in entidades.values()
                for nombre, veces in entidad.grafias.items()
            ],
        )


def _retener_a_cero(conn: psycopg.Connection, ids: list[int]) -> None:
    """Una grafía que ya no lleva ninguna fila vigente **conserva su fila**
    y se queda con `veces = 0`. Es literalmente para lo que existe
    `entidad_nombre`, y el esquema admite el cero explícitamente
    (`veces >= 0`) para que esta fila sea escribible."""
    if not ids:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("UPDATE {t} SET veces = 0 WHERE id = ANY(%s)").format(
                t=sql.Identifier(_TABLA_ENTIDAD_NOMBRE)
            ),
            (ids,),
        )


def _forzar_la_restriccion_diferida(conn: psycopg.Connection) -> None:
    """Adelanta la comprobación de `_RESTRICCION_DIFERIDA` al punto en que se
    causaría el fallo y vuelve a diferirla. Transacción: del llamante.

    La restricción es `DEFERRABLE INITIALLY DEFERRED` porque la dependencia
    entre las dos tablas es circular, y su precio es que el fallo llegaría en
    el `COMMIT`, lejos de quien lo causó: así sale de `proyectar_entidades` --
    que es lo que pasaría si alguien normalizara la cadena elegida.

    Se vuelve a diferir **incondicionalmente**: PostgreSQL no expone el estado
    de diferimiento dentro de la transacción en curso, así que la deja en
    `DEFERRED`, su valor por defecto. A un llamante que la hubiera puesto
    `IMMEDIATE` a propósito se la cambiaría sin decírselo."""
    with conn.cursor() as cur:
        cur.execute(f"SET CONSTRAINTS {_RESTRICCION_DIFERIDA} IMMEDIATE")
        cur.execute(f"SET CONSTRAINTS {_RESTRICCION_DIFERIDA} DEFERRED")


# --- las cuotas ---------------------------------------------------------------


def cuota_de_no_atribuidos(conn: psycopg.Connection) -> Cuota:
    """Las concesiones vigentes cuyo beneficiario no trae NIF español
    extraíble, sobre todas las concesiones vigentes.

    Transacción: del llamante; no escribe nada. No sale a la red.

    Por qué: el cubo de no atribuidos no es un defecto -- son, casi
    enteramente, gasto español fuera de España. Se lee de `concesion` y no de
    la dimensión a propósito: es la cuota de la población que llega a L1, y la
    dimensión agrupa.

    Spec: `docs/superpowers/specs/ingestion/05-scope-rules.md`."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER (WHERE nif_beneficiario IS NULL), count(*) "
                "FROM {t} WHERE valid_to IS NULL"
            ).format(t=sql.Identifier(_TABLA_CONCESION))
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        numerador, denominador = fila
    return Cuota(numerador, denominador, POBLACION_CONCESIONES)


def cuota_de_dinero_no_atribuido(conn: psycopg.Connection) -> Cuota:
    """La parte del dinero vigente cuya entidad no tiene NIF.

    Transacción: del llamante; no escribe nada. Sobre `ayuda_equivalente` y
    **nunca** sobre `importe`: para instrumentos de GARANTÍA, `importe`
    sobrestima hasta 16,7x.

    Por qué existe además de la cuota de registros: la cuota se publica junto
    a los rankings, y lo que un ranking ordena es dinero. Las dos pueden
    diferir en un orden de magnitud si los no atribuidos son pocos y grandes,
    que es justo la forma de esta población."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT coalesce(sum(ayuda_equivalente) FILTER "
                "         (WHERE nif_beneficiario IS NULL), 0), "
                "       coalesce(sum(ayuda_equivalente), 0) "
                "FROM {t} WHERE valid_to IS NULL"
            ).format(t=sql.Identifier(_TABLA_CONCESION))
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        numerador, denominador = fila
    return Cuota(numerador, denominador, POBLACION_DINERO)


def cuota_de_nif_sin_forma_juridica(conn: psycopg.Connection) -> Cuota:
    """Las entidades que **tienen NIF y no es de una persona jurídica**,
    sobre todas las entidades de la dimensión.

    Se escribe como `nif IS NOT NULL AND forma_juridica IS NULL` **contra la
    columna generada**, sin pasar por ningún predicado de Python.
    Transacción: del llamante; no escribe nada. **No aborta**: es una cifra
    contada, no una guarda.

    Por qué contra la columna y no contra `dominio.nif`: así la población no
    depende de qué reconozca Python. Y no aborta porque BDNS publica personas
    físicas extranjeras con nombre y apellidos y sin máscara, y esconder esa
    cifra perdería el rastro del dinero -- lo que sigue siendo absoluto,
    nunca desenmascarar ni guardar lo que la fuente ocultó, lo imponen las
    CHECK de máscara del esquema."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER "
                "         (WHERE nif IS NOT NULL AND forma_juridica IS NULL), "
                "       count(*) FROM {t}"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD))
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        numerador, denominador = fila
    return Cuota(numerador, denominador, POBLACION_ENTIDADES)


def cuota_de_utes(conn: psycopg.Connection) -> Cuota:
    """Las entidades marcadas como UTE, sobre las entidades **con NIF**.

    El denominador son las entidades **con NIF** y no todas: sin NIF no hay
    forma jurídica que mirar y `es_ute` es NULL, así que meterlas abajo
    mezclaría "se sabe que no lo es" con "no hay dato". Transacción: del
    llamante; no escribe nada.

    Por qué se publica como cuota y no como booleano: el esquema no establece
    que un valor **sea** un CIF español, sólo que tenga su forma, así que un
    identificador extranjero con forma `U` + 7 dígitos + `[0-9A-J]` sale con
    `es_ute = true` sin serlo, y no hay guarda posible. Se cuenta con su
    denominador, que es lo que un booleano no puede llevar."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER (WHERE es_ute), count(*) "
                "FROM {t} WHERE nif IS NOT NULL"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD))
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        numerador, denominador = fila
    return Cuota(numerador, denominador, POBLACION_ENTIDADES_CON_NIF)


def cuota_de_sin_clasificar(conn: psycopg.Connection) -> Cuota:
    """Las entidades con `tipo_entidad = SIN_CLASIFICAR`, sobre las entidades
    **con NIF**.

    Transacción: del llamante; no escribe nada. No sale a la red.

    Por qué sobre las que tienen NIF: una entidad de procedencia `id_persona`
    no tiene prefijo que mirar, y meterla abajo diluiría la cifra con filas
    que ningún mapeo podría clasificar nunca (diseño P1, §3.3)."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER (WHERE tipo_entidad = %s), count(*) "
                "FROM {t} WHERE nif IS NOT NULL"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD)),
            (SIN_CLASIFICAR,),
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        numerador, denominador = fila
    return Cuota(numerador, denominador, POBLACION_ENTIDADES_CON_NIF)


def cuota_de_dinero_sin_clasificar(conn: psycopg.Connection) -> Cuota:
    """El `ayuda_equivalente` vigente cuya entidad es `SIN_CLASIFICAR`, sobre
    el de las concesiones vigentes **con fila en `entidad`** (`INNER JOIN`
    por `nif`). `Decimal`, nunca `float`.

    Transacción: del llamante; no escribe nada. No sale a la red. Es la misma
    consulta que la fila `dinero de beneficiario sin tipo` de `v_cobertura`
    en `0016`, escrita dos veces porque una vista no puede llamar a Python;
    `tests/db/test_vistas.py` y los tests de este módulo tienen que dar el
    mismo par sobre la misma población sembrada.

    Por qué `INNER`: el dinero cuyo NIF la dimensión aún no conoce no está
    "sin clasificar" sino "no mirado"; lo cuenta su compañera en la vista."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT coalesce(sum(c.ayuda_equivalente) FILTER "
                "         (WHERE e.tipo_entidad = %s), 0), "
                "       coalesce(sum(c.ayuda_equivalente), 0) "
                "FROM {c} c JOIN {e} e ON e.nif = c.nif_beneficiario "
                "WHERE c.valid_to IS NULL"
            ).format(
                c=sql.Identifier(_TABLA_CONCESION), e=sql.Identifier(_TABLA_ENTIDAD)
            ),
            (SIN_CLASIFICAR,),
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        numerador, denominador = fila
    return Cuota(numerador, denominador, POBLACION_DINERO_CON_ENTIDAD)


#: El listón de la lista de organismos `Q` sin tipar del paso 8 de
#: `carga-de-meses.md`: un millón de euros de `ayuda_equivalente` vigente.
MINIMO_AYUDA_Q = Decimal("1000000")


class OrganismoSinTipo(NamedTuple):
    """Un NIF `Q` (organismo público) sin `tipo_entidad`, con el nombre que
    observó la fuente (sin el NIF delante), el primer mes en que se le
    concedió algo (`AAAA-MM`, el que cita la `nota` del CSV) y su
    `ayuda_equivalente` vigente."""

    nif: str
    nombre_observado: str
    desde: str
    ayuda_equivalente: Decimal


def organismos_q_sin_clasificar(
    conn: psycopg.Connection, *, minimo: Decimal = MINIMO_AYUDA_Q
) -> list[OrganismoSinTipo]:
    """Los NIF `Q` que siguen `sin_clasificar` y suman al menos `minimo` de
    `ayuda_equivalente` vigente, de más a menos dinero y por NIF en el empate.
    Transacción: del llamante. No escribe ni sale a la red.

    Es la consulta del paso 8 de `carga-de-meses.md`, que ahora cita esta
    función. Los organismos siguen `sin_clasificar`: tipar uno sigue siendo una
    persona editando el CSV (diseño T1 §2.12, R3). Por qué se ordena en Python:
    `ORDER BY` depende de la colación de la base."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT e.nif, "
                "       regexp_replace(e.nombre_preferido, '^' || e.nif || ' ', ''), "
                "       to_char(min(c.fecha_concesion), 'YYYY-MM'), "
                "       sum(c.ayuda_equivalente) "
                "FROM {c} c JOIN {e} e ON e.nif = c.nif_beneficiario "
                "WHERE c.valid_to IS NULL AND e.tipo_entidad = %s AND e.forma_juridica = 'Q' "
                "GROUP BY e.nif, e.nombre_preferido "
                "HAVING sum(c.ayuda_equivalente) >= %s"
            ).format(c=sql.Identifier(_TABLA_CONCESION), e=sql.Identifier(_TABLA_ENTIDAD)),
            (SIN_CLASIFICAR, minimo),
        )
        filas = [OrganismoSinTipo(*fila) for fila in cur.fetchall()]
    return sorted(filas, key=lambda o: (-o.ayuda_equivalente, o.nif))


# --- la proyección ------------------------------------------------------------


class _Merma(NamedTuple):
    """Los recuentos vigentes que sostenía la dimensión antes de la pasada y
    lo que sobrevive de ellos, en total y por entidad. Es lo que juzgan
    `_verificar_no_menguada` (el total) y `_entidades_hundidas` (por
    entidad), y lo que se publica como `cuota_recuentos_conservados`."""

    anteriores: int
    supervivientes: int
    antes_por_entidad: dict[str, int]
    despues_por_entidad: dict[str, int]


def _clave_efectiva(promociones: dict[str, str], clave: str) -> str:
    """La clave de algo almacenado, vista DESPUÉS de las promociones: una
    entidad que adquiere un NIF cambia de clave, y contarla como pérdida
    dispararía la guarda de merma sobre una mejora -- y como alta, en el
    reparto, una entidad que ya existía."""
    return promociones.get(clave, clave)


def _cifras_de_concesion(agregado: list[tuple]) -> tuple[int, int, Decimal, Decimal]:
    """`(vigentes, sin_nif_registros, dinero_total, dinero_sin_nif)`. No toca
    la base: las cuatro cifras salen del MISMO agregado, que es una sola
    sentencia y por tanto una sola instantánea."""
    vigentes = sum(fila[3] for fila in agregado)
    sin_nif_registros = sum(fila[3] for fila in agregado if fila[0] is None)
    dinero_total = sum((fila[4] for fila in agregado), Decimal(0))
    dinero_sin_nif = sum(
        (fila[4] for fila in agregado if fila[0] is None), Decimal(0)
    )
    return vigentes, sin_nif_registros, dinero_total, dinero_sin_nif


def _grafias_del_lote(entidades: dict[str, _Entidad]) -> dict[tuple[str, str, str], int]:
    """`(clave, nombre, fuente) -> veces` de todo lo que esta pasada trae."""
    return {
        (entidad.clave, nombre, FUENTE): veces
        for entidad in entidades.values()
        for nombre, veces in entidad.grafias.items()
    }


def _recuentos_conservados(
    con_recuento: list[tuple],
    del_lote: dict[tuple[str, str, str], int],
    promociones: dict[str, str],
) -> _Merma:
    """La merma, sobre RECUENTOS y **por entidad**, no por cadena:
    superviviente de una entidad es `min(veces_antes, veces_después)` sumando
    todas sus grafías, lo que queda de lo que había, así que el crecimiento
    de una entidad no puede tapar la pérdida de otra. No toca la base.

    Por qué por entidad y no por grafía: la fuente reescribe nombres
    (`CP CARRER LOPE DE VEGA, 9-11` -> `CP LOPE DE VEGA 9`, mismo NIF), y
    medido por cadena cada reescritura de una entidad de una sola concesión
    era una pérdida del 100 % -- el 2026-09-23, 33 de 35 `EntidadHundida`
    eran eso, y las 2 reales eran las lápidas del día. Lo que se retiene a
    cero sigue siendo por cadena (`_grafias_a_cero`): la grafía vieja se
    apaga, la entidad no.

    Por qué también por entidad y no sólo en total: una catástrofe
    concentrada en una sola entidad es pequeña vista desde la tabla -- ver
    `EntidadHundida` para por qué ésa se publica en vez de rechazar."""
    antes_por_entidad: dict[str, int] = {}
    for _id, clave, _nombre, _fuente, veces in con_recuento:
        efectiva = _clave_efectiva(promociones, clave)
        antes_por_entidad[efectiva] = antes_por_entidad.get(efectiva, 0) + veces
    del_lote_por_entidad: dict[str, int] = {}
    for (clave, _nombre, _fuente), veces in del_lote.items():
        del_lote_por_entidad[clave] = del_lote_por_entidad.get(clave, 0) + veces
    despues_por_entidad = {
        clave: min(veces, del_lote_por_entidad.get(clave, 0))
        for clave, veces in antes_por_entidad.items()
    }
    anteriores = sum(antes_por_entidad.values())
    supervivientes = sum(despues_por_entidad.values())
    return _Merma(anteriores, supervivientes, antes_por_entidad, despues_por_entidad)


def _entidades_hundidas(antes: dict[str, int], despues: dict[str, int]) -> list[str]:
    """Las entidades que pierden más de `1 - UMBRAL_MERMA` de sus recuentos
    vigentes en esta pasada, por clave y en orden estable."""
    return sorted(
        clave
        for clave, anteriores in antes.items()
        if despues[clave] < UMBRAL_MERMA * anteriores
    )


def _avisar_de_hundidas(hundidas: list[str], peor: Cuota, merma: _Merma) -> None:
    """Avisa con `EntidadHundida` cuando hay entidades hundidas; no rechaza
    nada y no toca la base.

    `stacklevel=3` para que el aviso señale a quien llamó a
    `proyectar_entidades` y no a esta función."""
    if not hundidas:
        return
    warnings.warn(
        f"{len(hundidas)} entidad(es) pierden más del "
        f"{1 - UMBRAL_MERMA:.0%} de sus recuentos vigentes en esta "
        f"pasada; la mayor caída es {peor.poblacion}: "
        f"{peor.numerador}/{peor.denominador}. La guarda global no "
        f"rechaza porque la pérdida es pequeña vista desde la tabla "
        f"entera: {merma.supervivientes}/{merma.anteriores}",
        EntidadHundida,
        stacklevel=3,
    )


def _grafias_a_cero(
    con_recuento: list[tuple],
    del_lote: dict[tuple[str, str, str], int],
    promociones: dict[str, str],
) -> list[int]:
    """Los ids de `entidad_nombre` con recuento que esta pasada no trae: se
    retienen con `veces = 0`, nunca se borran (ver la cabecera)."""
    return [
        id_
        for id_, clave, nombre, fuente, _veces in con_recuento
        if (_clave_efectiva(promociones, clave), nombre, fuente) not in del_lote
    ]


def _escribir(
    conn: psycopg.Connection,
    entidades: dict[str, _Entidad],
    almacenadas: dict[str, tuple],
    promociones: dict[str, str],
    a_cero: list[int],
) -> tuple[int, int]:
    """Los cuatro caminos de escritura -- promoción, liberación, alta y
    retención a cero -- en este orden, y la restricción diferida forzada al
    final. Devuelve `(promovidas, liberadas)`. Transacción: del llamante.
    Cualquier error de la base sube aquí como `DimensionIncoherente`; ver esa
    clase para qué arregla y qué no."""
    with _errores_de_la_dimension():
        promovidas = _promover(conn, promociones)
        liberadas = _liberar_id_persona(conn, entidades, almacenadas, promociones)
        _upsert_entidades(conn, entidades)
        _upsert_grafias(conn, entidades)
        _retener_a_cero(conn, a_cero)
        _forzar_la_restriccion_diferida(conn)
    return promovidas, liberadas


def _claves_previas(
    almacenadas: dict[str, tuple],
    grafias_previas: list[tuple],
    promociones: dict[str, str],
) -> tuple[set[str], set[str], set[tuple[str, str, str]]]:
    """`(previas, previas_de_este_libro, trios_previos)`, las tres vistas
    después de las promociones. `previas` para altas/actualizaciones son
    TODAS las filas de `entidad` (una entidad que escribió el otro libro ya
    existe, así que verla aquí no es un alta). Para retenidas, sólo las que
    este libro conocía: si no, cada proyección contaría como «retenida» toda
    entidad que sólo existe en el otro libro."""
    previas = {_clave_efectiva(promociones, c) for c in almacenadas}
    previas_de_este_libro = {
        _clave_efectiva(promociones, clave) for _id, clave, _n, _f, _v in grafias_previas
    }
    trios_previos = {
        (_clave_efectiva(promociones, clave), nombre, fuente)
        for _id, clave, nombre, fuente, _veces in grafias_previas
    }
    return previas, previas_de_este_libro, trios_previos


def proyectar_entidades(conn: psycopg.Connection) -> ResultadoEntidades:
    """Recomputa la dimensión entera desde `concesion` vigente y devuelve el
    reparto con las ocho cuotas (ver `ResultadoEntidades`).

    Exige `conn.autocommit is False`. Transacción: del llamante, que también
    suelta el candado; esta función no comitea ni deshace. Las dos guardas de
    lote corren antes de escribir nada. Lanza `DimensionVacia`,
    `DimensionMenguada`, `IdPersonaNoPositivo`, `EntidadSinGrafiaRetenible` o
    `DimensionIncoherente`. No sale a la red.

    Por qué sobre toda la tabla vigente y no sobre una ventana: `veces` cuenta
    filas vigentes de toda la tabla, así que una versión por día tendría que
    releerla entera igual, y una proyección incremental daría recuentos
    correctos sólo si se han proyectado todas las ventanas, en orden y sin
    repetir -- ésta no depende de eso, que es lo que hace comparable la cifra
    publicada."""
    _exigir_transaccion(conn, "proyectar_entidades")
    _tomar_el_candado(conn)

    agregado = _agregado_de_l1(conn)
    almacenadas = _entidades_almacenadas(conn)
    grafias_previas = _grafias_almacenadas(conn)
    entidades, promociones = _resolver(agregado, almacenadas)
    vigentes, sin_nif_registros, dinero_total, dinero_sin_nif = _cifras_de_concesion(
        agregado
    )

    # La criba va antes que las guardas y antes de escribir: una grafía
    # apartada no puede ser `nombre_preferido`, y una entidad que se quede
    # sin ninguna tiene que abortar con la dimensión intacta.
    inretenibles = _cribar_grafias_inretenibles(conn, entidades)

    con_recuento = [g for g in grafias_previas if g[4] > 0]
    _verificar_no_vacia(
        vigentes,
        entidades,
        len(con_recuento),
        sum(g[4] for g in con_recuento),
    )

    del_lote = _grafias_del_lote(entidades)
    merma = _recuentos_conservados(con_recuento, del_lote, promociones)
    hundidas = _entidades_hundidas(merma.antes_por_entidad, merma.despues_por_entidad)
    peor = _peor_hundimiento(merma.antes_por_entidad, merma.despues_por_entidad)
    _verificar_no_menguada(
        merma.supervivientes, merma.anteriores, peor if hundidas else None
    )
    _avisar_de_hundidas(hundidas, peor, merma)
    a_cero = _grafias_a_cero(con_recuento, del_lote, promociones)

    promovidas, liberadas = _escribir(conn, entidades, almacenadas, promociones, a_cero)

    previas, previas_de_este_libro, trios_previos = _claves_previas(
        almacenadas, grafias_previas, promociones
    )
    return ResultadoEntidades(
        concesiones_vigentes=vigentes,
        entidades_nuevas=len(set(entidades) - previas),
        entidades_actualizadas=len(set(entidades) & previas),
        entidades_promovidas=promovidas,
        entidades_liberadas=liberadas,
        entidades_retenidas=len(previas_de_este_libro - set(entidades)),
        entidades_hundidas=len(hundidas),
        grafias_nuevas=len(set(del_lote) - trios_previos),
        grafias_actualizadas=len(set(del_lote) & trios_previos),
        grafias_retenidas_a_cero=len(a_cero),
        grafias_inretenibles=inretenibles,
        peor_hundimiento=peor,
        cuota_recuentos_conservados=Cuota(
            merma.supervivientes, merma.anteriores, POBLACION_RECUENTOS
        ),
        cuota_no_atribuidos=Cuota(sin_nif_registros, vigentes, POBLACION_CONCESIONES),
        cuota_dinero_no_atribuido=Cuota(dinero_sin_nif, dinero_total, POBLACION_DINERO),
        cuota_nif_sin_forma_juridica=cuota_de_nif_sin_forma_juridica(conn),
        cuota_utes=cuota_de_utes(conn),
        cuota_sin_clasificar=cuota_de_sin_clasificar(conn),
        cuota_dinero_sin_clasificar=cuota_de_dinero_sin_clasificar(conn),
    )


def _tomar_el_candado(conn: psycopg.Connection) -> None:
    """Toma `pg_advisory_xact_lock(CLAVE_DE_CANDADO)`, que serializa las
    proyecciones entre sí. Candado **de transacción**: se suelta solo en el
    `COMMIT` o el `ROLLBACK` del llamante, incluido el camino en el que la
    proyección lanza. Se toma lo primero de todo, antes de leer nada.

    Por qué: sin él dos proyecciones concurrentes escriben las dos sin error
    y sin bloqueo --bajo `READ COMMITTED` no hay fallo de serialización-- y
    gana la última con una lectura anterior a la escritura de la otra, sin
    que nadie pueda saberlo. Tomarlo lo primero evita además el interbloqueo
    entre dos pasadas que promuevan en distinto orden, y garantiza que hay
    transacción abierta cuando la criba abre su SAVEPOINT."""
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (CLAVE_DE_CANDADO,))


@contextmanager
def _errores_de_la_dimension():
    """Reetiqueta cualquier error de la base del tramo de escritura como
    `DimensionIncoherente`. Ver esa clase para qué arregla y qué no."""
    try:
        yield
    except psycopg.Error as exc:
        restriccion = getattr(exc.diag, "constraint_name", None) or "(sin nombre)"
        raise DimensionIncoherente(
            f"la dimensión rechazó una fila que esta proyección intentó "
            f"escribir: {restriccion}. La transacción del llamante queda "
            f"rota y hay que deshacerla; el diagnóstico es el nombre de la "
            f"restricción, y el original viaja como causa"
        ) from exc


def _peor_hundimiento(
    antes: dict[str, int], despues: dict[str, int]
) -> Cuota:
    """La entidad que peor lo lleva, con su denominador y su nombre. El
    empate se rompe por clave. No toca la base.

    Por qué se publica **siempre** y no sólo cuando hay hundimiento: en una
    pasada sana es la entidad con la menor proporción conservada, y saber
    cuál se mueve más es lo que hace falta para leer la cifra global. El
    desempate es por clave para que dos pasadas iguales publiquen la misma."""
    if not antes:
        return Cuota(0, 0, "ninguna entidad tenía recuentos antes de esta pasada")
    clave = min(antes, key=lambda c: (despues[c] / antes[c], c))
    return Cuota(
        despues[clave], antes[clave], f"recuentos vigentes de la entidad {clave}"
    )
