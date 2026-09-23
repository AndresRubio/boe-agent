"""La proyección de entidades: `concesion` vigente -> `entidad` /
`entidad_nombre`.

Escrito **antes** que `src/boe_agent/db/entidades.py` y a partir del brief
de la tarea, no de leer el módulo terminado. La diferencia no es de
ceremonia: la revisión de la tarea 2 midió que cuatro de sus siete Mayores
estaban en tests escritos después del esquema, y que esos tests
*describían* en vez de *restringir*.

## De dónde sale cada población, y por qué no vale la fixture vieja

`_constraints.md` 6 y el PLAN obligan a decirlo: dos de los tres criterios
de esta unidad **no tienen ni una sola instancia natural** en
`tests/fixtures/concesiones_2026-09-03.json` (cero registros sin NIF, cero
NIF con prefijo `U`, sobre 291 organizaciones). Un test que afirmara «la
cuota de no atribuidos es 0 %» sobre esa población pasaría para siempre y
no vigilaría nada.

| fixtura | lo que ejercita aquí | cifra que la hace falsificable |
|---|---|---|
| `concesiones_nif_Q2866001G.json` | un NIF bajo muchas grafías -> **una** entidad | 1.925 registros, 1 `idPersona` |
| `concesiones_nif_U02560001.json` | la bandera de UTE con prefijo real | 180 registros, `forma_juridica = 'U'` |
| `organizaciones_2025-11-20.json` | la cuota de no atribuidos **distinta de cero** | 144 de 2.739 = 5,257 % |

**Ningún test de este fichero afirma un número de grafías.** 42 era una
propiedad de una ventana móvil y el histórico completo da 133; el criterio
es *una entidad, sean las grafías que sean*. Donde hay que hablar de
grafías se afirma una **relación** -- que el conjunto de grafías retenidas
es exactamente el conjunto de `beneficiario_raw` distintos de `concesion`
--, que es más fuerte que cualquier número y no caduca cuando la fuente se
mueva.

## Por qué se siembra `concesion` con un INSERT directo

La proyección lee `concesion`, no L0 ni la red. Sembrar a través de
`concesiones_versionadas.guardar_concesiones` obligaría a trocear cada fixtura en ventanas de un
día (`VentanaAjena` rechaza un lote con dos fechas) -- 1.925 registros de
`Q2866001G` reparten sus fechas entre 2022-01-01 y 2026-09-10 --, y eso
mediría la conducción de la unidad 4, no la proyección de la 5. Lo que sí
se conserva es el parser real: cada fila viene de
`parseo.concesiones.parsear` sobre el registro verbatim de la fixtura, así
que `nif_beneficiario` es el que extrae el código de producción y no uno
escrito a mano en el test.
"""

import copy
import json
import random
import socket
import re
import string
import warnings
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from tests.apoyo.escaner_red import nombres_de_red_importados

from boe_agent.db import entidades
from boe_agent.comandos import entidades as comando_entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio import tipo_entidad as dominio_tipo_entidad
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    indice_de_instrumentos,
    parsear,
)

pytestmark = pytest.mark.db

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: Los tres ficheros de la tarea 3, por su nombre, para que una fixtura
#: renombrada rompa aquí y no desaparezca en silencio.
F_CRUZ_ROJA = "concesiones_nif_Q2866001G.json"
F_UTE = "concesiones_nif_U02560001.json"
F_DIA_SIN_NIF = "organizaciones_2025-11-20.json"

SOURCE_URL = "https://fixture/entidades"


def _cargar(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


def _indice_instrumentos() -> dict[str, int]:
    return indice_de_instrumentos(
        [(t["id"], t["descripcion"]) for t in _cargar("instrumentos.json")]
    )


INSTRUMENTOS = _indice_instrumentos()


def _concesiones(nombre: str) -> list[Concesion]:
    """Las `Concesion` de una fixtura, por el parser real.

    Se afirma que **todas** parsean: si alguna cayera en cuarentena, la
    población del test sería más pequeña que la declarada en la cabecera
    del fichero y las cifras de aceptación dejarían de cuadrar sin que
    nada lo dijera."""
    registros = copy.deepcopy(_cargar(nombre)["registros"])
    concesiones = []
    for registro in registros:
        resultado = parsear(registro, instrumentos=INSTRUMENTOS)
        assert isinstance(resultado, Concesion), resultado
        concesiones.append(resultado)
    return concesiones


_COLUMNAS = list(Concesion._fields) + ["source_url", "parser_version"]


def _sembrar(conn, concesiones: list[Concesion]) -> None:
    """Escribe versiones vigentes de `concesion` directamente. Ver la
    cabecera del módulo para por qué no pasa por `concesiones_versionadas.guardar_concesiones`."""
    marcadores = ", ".join(f"%({c})s" for c in _COLUMNAS)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(_COLUMNAS)}) VALUES ({marcadores})",
            [
                {
                    **c._asdict(),
                    "source_url": SOURCE_URL,
                    "parser_version": PARSER_VERSION,
                }
                for c in concesiones
            ],
        )


def _enterrar(conn, ids) -> int:
    """Pone lápida a las versiones vigentes de esos `id`. Es lo que hace el
    paso de lápidas de `concesiones_versionadas` cuando la fuente deja de
    publicar un registro,
    y lo que hizo de más en el incidente de la unidad 4 (289 de 291)."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE concesion SET valid_to = now() "
            "WHERE valid_to IS NULL AND id = ANY(%s)",
            (list(ids),),
        )
        return cur.rowcount


def _lastre(conn, cuantas: int = 6) -> None:
    """Unas cuantas grafías de otra entidad, para que perder una sola no
    dispare la guarda de merma.

    Hace falta donde lo que se prueba es **otra** cosa -- la retención de
    una clave, por ejemplo -- y la población natural es demasiado pequeña:
    perder 1 de 2 grafías es perder el 50 %, y entonces lo que salta es la
    guarda y no el comportamiento bajo prueba. Es lastre declarado, no una
    población: ningún test afirma ninguna cifra sobre él."""
    base = _concesiones(F_UTE)[0]
    _sembrar(
        conn,
        [
            base._replace(
                id=base.id + 90_000_000 + i,
                cod_concesion=f"{base.cod_concesion}-L{i}",
                nif_beneficiario="B12345678",
                beneficiario_raw=f"B12345678 LASTRE {i}",
                id_persona=base.id_persona + 90_000_000,
            )
            for i in range(cuantas)
        ],
    )


def _pasada_que_recorre_los_cuatro_caminos(conn):
    """Siembra el estado que hace que **una sola** `proyectar_entidades`
    recorra los cuatro caminos de escritura: promoción, liberación de un
    `id_persona`, alta y retención a cero.

    Existe por M-4 de la revisión: el espía de append-only corría sobre una
    primera pasada en una base recién migrada, donde tres de los cuatro
    salen por su `return` temprano, así que un `DELETE` metido en cualquiera
    de esos tres dejaba la tanda entera en verde."""
    base = _concesiones(F_UTE)[0]
    p1 = base.id_persona + 41_000_000
    p2 = base.id_persona + 42_000_000
    p3 = base.id_persona + 43_000_000
    _lastre(conn)
    con_nif = _fila(
        base, 41, nif_beneficiario="B00000002",
        beneficiario_raw="B00000002 LA QUE CEDE SU ID_PERSONA", id_persona=p1,
    )
    sin_nif = _fila(
        base, 42, nif_beneficiario=None,
        beneficiario_raw="000001045470 LA QUE SERA PROMOVIDA", id_persona=p2,
    )
    efimera = _fila(
        base, 43, nif_beneficiario="B00000003",
        beneficiario_raw="B00000003 LA QUE DESAPARECE", id_persona=p3,
    )
    _sembrar(conn, [con_nif, sin_nif, efimera])
    entidades.proyectar_entidades(conn)

    _sembrar(
        conn,
        [
            # Un NIF menor reclama el mismo id_persona -> hay que soltárselo
            # a la fila que lo tenía.
            _fila(
                base, 44, nif_beneficiario="B00000001",
                beneficiario_raw="B00000001 LA QUE SE LO QUEDA", id_persona=p1,
            ),
            # El cubo sin NIF adquiere uno -> promoción.
            _fila(
                base, 45, nif_beneficiario="B00000004",
                beneficiario_raw="B00000004 LA QUE SERA PROMOVIDA", id_persona=p2,
            ),
        ],
    )
    # Y una grafía que se queda sin filas vigentes -> retención a cero.
    assert _enterrar(conn, [efimera.id]) == 1

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return entidades.proyectar_entidades(conn)


def _entidades(conn) -> dict[str, dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT clave, nif, id_persona, forma_juridica, es_ute, "
            "       nombre_preferido, nombre_preferido_fuente FROM entidad"
        )
        columnas = [d.name for d in cur.description]
        return {f[0]: dict(zip(columnas, f, strict=True)) for f in cur.fetchall()}


def _grafias(conn) -> dict[tuple[str, str, str], int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT entidad_clave, nombre_raw, fuente, veces FROM entidad_nombre"
        )
        return {(c, n, f): v for c, n, f, v in cur.fetchall()}


def _beneficiarios_vigentes(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT beneficiario_raw FROM concesion WHERE valid_to IS NULL"
        )
        return {f[0] for f in cur.fetchall()}


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0008)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@pytest.fixture
def cruz_roja(conn):
    _sembrar(conn, _concesiones(F_CRUZ_ROJA))
    return conn


@pytest.fixture
def dia_sin_nif(conn):
    _sembrar(conn, _concesiones(F_DIA_SIN_NIF))
    return conn


# --- el criterio de aceptación -----------------------------------------------


class TestUnaSolaEntidadBajoTodasSusGrafias:
    """El criterio de la unidad: `Q2866001G` resuelve a **exactamente una**
    entidad a través de todas sus grafías observadas, sean las que sean.

    Población: `concesiones_nif_Q2866001G.json`, 1.925 registros verbatim
    de las 5.867 concesiones del histórico, capturadas con `nifCif` (filtro
    probado diferencialmente antes de capturar). Sobre la fixtura vieja
    este criterio tenía 4 registros y 1 grafía: no podía fallar.
    """

    def test_todas_las_grafias_caen_en_una_sola_entidad(self, cruz_roja):
        entidades.proyectar_entidades(cruz_roja)
        filas = _entidades(cruz_roja)
        assert len(filas) == 1, (
            f"el criterio de la unidad es UNA entidad; hay {len(filas)}: "
            f"{sorted(filas)[:5]}"
        )
        (entidad,) = filas.values()
        assert entidad["nif"] == "Q2866001G"
        assert entidad["forma_juridica"] == "Q"
        assert entidad["es_ute"] is False

    def test_ninguna_grafia_observada_se_pierde(self, cruz_roja):
        """La relación, no el número: el conjunto de grafías retenidas es
        exactamente el de `beneficiario_raw` distintos de `concesion`
        vigente. Afirmar «133» ataría el test a una ventana de la fuente
        (42 en 2026-YTD, 100 en 2025, 133 en el histórico); afirmar la
        relación no caduca nunca."""
        entidades.proyectar_entidades(cruz_roja)
        observadas = _beneficiarios_vigentes(cruz_roja)
        retenidas = {nombre for _, nombre, _ in _grafias(cruz_roja)}
        assert retenidas == observadas
        # Control positivo: la población tiene que traer MUCHAS grafías, o
        # este test pasaría sobre una fixtura de una sola y no vigilaría
        # nada. No se afirma cuántas, sólo que no es trivial.
        assert len(observadas) > 1

    def test_las_veces_suman_las_concesiones_vigentes(self, cruz_roja):
        """`veces` cuenta filas vigentes, así que la suma sobre las grafías
        de una entidad es el número de concesiones vigentes que la
        nombran. Sin esto, `veces` podría ser cualquier cosa monótona y el
        resto de la clase seguiría en verde."""
        entidades.proyectar_entidades(cruz_roja)
        with cruz_roja.cursor() as cur:
            cur.execute("SELECT count(*) FROM concesion WHERE valid_to IS NULL")
            (vigentes,) = cur.fetchone()
        assert sum(_grafias(cruz_roja).values()) == vigentes

    def test_la_entidad_lleva_el_id_persona_de_la_fuente(self, cruz_roja):
        """La otra mitad de la comprobación cruzada: la fuente agrupa esas
        mismas grafías bajo un solo `idPersona`, y la fila lo guarda al
        lado del NIF."""
        entidades.proyectar_entidades(cruz_roja)
        (entidad,) = _entidades(cruz_roja).values()
        with cruz_roja.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT id_persona FROM concesion WHERE valid_to IS NULL"
            )
            observados = {f[0] for f in cur.fetchall()}
        assert observados == {entidad["id_persona"]}


class TestBanderaDeUte:
    """`U02560001`: una UTE real con 180 concesiones. La fixtura vieja trae
    cero NIF con prefijo `U` sobre 291 organizaciones, y una UTE declarada
    a mano fabricaría exactamente el prefijo que la bandera lee."""

    def test_una_ute_real_sale_marcada(self, conn):
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        (entidad,) = _entidades(conn).values()
        assert entidad["nif"] == "U02560001"
        assert entidad["forma_juridica"] == "U"
        assert entidad["es_ute"] is True

    def test_una_entidad_que_no_es_ute_no_sale_marcada(self, cruz_roja):
        """El control negativo que convierte al anterior en una prueba:
        sin él, `es_ute` cableado a `True` pasaría."""
        entidades.proyectar_entidades(cruz_roja)
        (entidad,) = _entidades(cruz_roja).values()
        assert entidad["es_ute"] is False


# --- la cuota de no atribuidos ------------------------------------------------


class TestCuotaDeNoAtribuidos:
    """Computable, con su denominador y el nombre de su población, sobre
    una población donde puede ser distinta de cero.

    `organizaciones_2025-11-20.json`: 144 de 2.739 organizaciones del día
    sin NIF español extraíble = 5,257 %. La fixtura vieja da 0/291 y lo
    seguirá dando: un test sobre ella pasaría con la cuota cableada a cero.
    """

    def test_la_cuota_es_la_medida_en_la_fixtura(self, dia_sin_nif):
        declarada = _cargar(F_DIA_SIN_NIF)["cuota_no_atribuidos"]
        cuota = entidades.cuota_de_no_atribuidos(dia_sin_nif)
        assert cuota.numerador == declarada["numerador"]
        assert cuota.denominador == declarada["denominador"]
        assert round(cuota.porcentaje, 3) == declarada["porcentaje"]

    def test_la_cuota_no_es_cero_en_esta_poblacion(self, dia_sin_nif):
        """El control positivo que exige `_constraints.md`: sobre esta
        población el numerador **no** es cero, así que un cero cableado se
        vería. Sobre la fixtura vieja este mismo test pasaría con cualquier
        implementación."""
        cuota = entidades.cuota_de_no_atribuidos(dia_sin_nif)
        assert cuota.numerador > 0
        assert 0 < cuota.porcentaje < 100

    def test_la_cuota_nombra_su_poblacion(self, dia_sin_nif):
        """Una cifra sin el nombre de su población no afirma nada
        comprobable: 505/600 sobre el día entero son 199/291 sobre las
        organizaciones, y confundirlas ya costó una decisión."""
        cuota = entidades.cuota_de_no_atribuidos(dia_sin_nif)
        assert isinstance(cuota.poblacion, str) and cuota.poblacion.strip()

    def test_los_no_atribuidos_no_se_funden_en_un_solo_cubo(self, dia_sin_nif):
        """La decisión O2 del propietario: una entidad por `idPersona`, no
        una entidad sintética por fuente. Sobre este día eso son 31
        entidades distintas que la propia BDNS separa 1:1; fundirlas
        enterraría, entre otras, las 114 concesiones de una sola aerolínea."""
        entidades.proyectar_entidades(dia_sin_nif)
        with dia_sin_nif.cursor() as cur:
            cur.execute(
                "SELECT count(DISTINCT id_persona) FROM concesion "
                "WHERE valid_to IS NULL AND nif_beneficiario IS NULL"
            )
            (esperadas,) = cur.fetchone()
        sin_nif = [e for e in _entidades(dia_sin_nif).values() if e["nif"] is None]
        assert len(sin_nif) == esperadas > 1

    def test_ninguna_entidad_sin_nif_lleva_un_nif_fabricado(self, dia_sin_nif):
        entidades.proyectar_entidades(dia_sin_nif)
        sin_nif = [e for e in _entidades(dia_sin_nif).values() if e["nif"] is None]
        assert sin_nif
        for entidad in sin_nif:
            assert entidad["clave"].startswith("idp:")
            assert entidad["forma_juridica"] is None
            assert entidad["es_ute"] is None

    def test_el_dinero_no_atribuido_tambien_es_computable(self, dia_sin_nif):
        """`05-scope-rules.md` publica la cuota **junto a los rankings de
        entidades**, y lo que un ranking ordena es dinero. El numerador se
        comprueba contra la suma que la propia tabla sostiene, no contra un
        número escrito aquí."""
        cuota = entidades.cuota_de_dinero_no_atribuido(dia_sin_nif)
        # **m-4 de la revisión.** La versión anterior copiaba el `SELECT ...
        # FILTER` literal del módulo y comparaba las dos copias: eso detecta
        # que el módulo se aparte de la copia, no que la copia sea correcta.
        # Ahora el oráculo es independiente -- se suma en Python sobre las
        # `Concesion` que salieron del parser, sin pasar por SQL.
        concesiones = _concesiones(F_DIA_SIN_NIF)
        numerador = sum(
            (c.ayuda_equivalente for c in concesiones if c.nif_beneficiario is None),
            Decimal(0),
        )
        denominador = sum((c.ayuda_equivalente for c in concesiones), Decimal(0))
        assert (cuota.numerador, cuota.denominador) == (numerador, denominador)
        assert cuota.numerador > 0

    def test_el_numerador_del_dinero_lee_ayuda_equivalente_y_no_importe(self, conn):
        """**Hallazgo de la mutación R14 de esta ronda, y era mío.**
        Cambiar el numerador de la cuota de dinero a `importe` dejaba los 93
        tests en verde.

        El motivo es de población, no de aserción: sobre
        `organizaciones_2025-11-20.json` hay **72 de 2.739 filas** en las
        que `importe != ayuda_equivalente`, pero **0 de ellas está en el
        cubo sin NIF** -- así que el numerador, que es justo la cifra
        entregable, sale idéntico con las dos columnas y no puede
        falsificar la elección. Es la forma exacta del defecto de esta casa:
        la cifra publicada correcta por casualidad de la población.

        La fila de abajo es **sintética y declarada**: una concesión sin NIF
        en la que las dos columnas divergen, que es lo que AGENTS.md
        describe para los instrumentos de GARANTÍA (`importe` sobrestima
        hasta 16,7x). Sin ella no he encontrado ninguna en las tres
        fixturas."""
        concesiones = _concesiones(F_UTE)
        base = concesiones[0]
        divergente = _fila(
            base,
            60,
            nif_beneficiario=None,
            beneficiario_raw="000001045470 SIN NIF CON GARANTIA",
            id_persona=base.id_persona + 60_000_000,
            importe=Decimal("1670.00"),
            ayuda_equivalente=Decimal("100.00"),
            ayuda_supera_importe=False,
        )
        _sembrar(conn, [*concesiones, divergente])
        cuota = entidades.cuota_de_dinero_no_atribuido(conn)
        assert cuota.numerador == divergente.ayuda_equivalente
        assert cuota.numerador != divergente.importe
        assert cuota.denominador == sum(
            (c.ayuda_equivalente for c in concesiones), divergente.ayuda_equivalente
        )

    def test_la_proyeccion_publica_las_cuotas(self, dia_sin_nif):
        resultado = entidades.proyectar_entidades(dia_sin_nif)
        assert resultado.cuota_no_atribuidos == entidades.cuota_de_no_atribuidos(
            dia_sin_nif
        )
        assert (
            resultado.cuota_dinero_no_atribuido
            == entidades.cuota_de_dinero_no_atribuido(dia_sin_nif)
        )


class TestCuotaConDenominadorCero:
    """Una cuota sobre una población vacía no es «0 %»: es una cuota sin
    denominador. Devolver 0.0 publicaría un cero tranquilizador donde no
    hay nada medido, que es la forma exacta del defecto de la casa."""

    def test_sin_concesiones_vigentes_no_hay_porcentaje(self, conn):
        cuota = entidades.cuota_de_no_atribuidos(conn)
        assert cuota.denominador == 0
        assert cuota.porcentaje is None


class TestLaPoblacionDeO1_3:
    """La decisión O1.3 del propietario, con la enmienda de la integración:
    `nif IS NOT NULL AND forma_juridica IS NULL` -- «tiene NIF y no es de
    una persona jurídica». Se cuenta y se publica; no aborta.

    **Población declarada sintética, y hay que decirlo**: 0 DNI, 0 NIE y 0
    `K`/`L`/`M` sobre las 29.215 organizaciones con NIF medidas -- *no he
    encontrado ninguno*, que no es *no existe ninguno*. Sin un registro
    fabricado el numerador sería cero por construcción y el test pasaría
    para siempre sin vigilar nada. El NIF `K2866001G` es el mismo que ya
    usa `test_entidades_esquema.py`, y el nombre es inequívocamente
    inventado: no se persiste ninguna persona física real.
    """

    def _con_un_nif_de_persona_fisica(self, conn):
        concesiones = _concesiones(F_UTE)
        plantilla = concesiones[0]
        sintetica = plantilla._replace(
            id=plantilla.id + 10_000_000,
            cod_concesion=f"{plantilla.cod_concesion}-SINTETICA",
            nif_beneficiario="K2866001G",
            beneficiario_raw="K2866001G PERSONA FISICA DE PRUEBA (REGISTRO SINTETICO)",
            id_persona=plantilla.id_persona + 10_000_000,
        )
        _sembrar(conn, [*concesiones, sintetica])
        return conn

    def test_se_cuenta_y_no_aborta(self, conn):
        conn = self._con_un_nif_de_persona_fisica(conn)
        resultado = entidades.proyectar_entidades(conn)
        cuota = resultado.cuota_nif_sin_forma_juridica
        assert cuota.numerador == 1
        assert cuota.denominador == len(_entidades(conn))
        assert cuota.poblacion.strip()

    def test_sin_ella_el_numerador_es_cero(self, conn):
        """El control negativo: sobre la población real de la fixtura la
        cuota es cero, así que el test de arriba mide la fila sintética y
        no una constante."""
        _sembrar(conn, _concesiones(F_UTE))
        resultado = entidades.proyectar_entidades(conn)
        assert resultado.cuota_nif_sin_forma_juridica.numerador == 0

    def test_la_fila_se_conserva_con_su_nombre(self, conn):
        """O1: se conserva tal cual, con el nombre. Lo que sigue siendo
        absoluto es no desenmascarar lo que la fuente ocultó, y eso lo
        imponen las dos CHECK de máscara del esquema."""
        conn = self._con_un_nif_de_persona_fisica(conn)
        entidades.proyectar_entidades(conn)
        filas = _entidades(conn)
        assert "nif:K2866001G" in filas
        assert filas["nif:K2866001G"]["forma_juridica"] is None


# --- la referencia que sustituye a la FOREIGN KEY -----------------------------


class TestLaReferenciaQueSustituyeALaFK:
    """`01-model.md:13` dibuja `nif_beneficiario text -> entidad`. La FK no
    se crea -- invierte el orden de escritura, y medido por la tarea 2: 111
    fallos, y con la clave elegida ni siquiera es declarable. La referencia
    se vigila con este test."""

    def test_todo_nif_vigente_tiene_su_entidad(self, dia_sin_nif):
        entidades.proyectar_entidades(dia_sin_nif)
        with dia_sin_nif.cursor() as cur:
            cur.execute(
                "SELECT c.nif_beneficiario FROM concesion c "
                "LEFT JOIN entidad e ON e.nif = c.nif_beneficiario "
                "WHERE c.valid_to IS NULL AND c.nif_beneficiario IS NOT NULL "
                "  AND e.nif IS NULL"
            )
            huerfanos = cur.fetchall()
        assert huerfanos == []

    def test_hay_nifs_que_comprobar(self, dia_sin_nif):
        """Control positivo. Sin él, el test de arriba pasaría con cero
        filas a la izquierda del `LEFT JOIN` -- que es exactamente la clase
        de defecto que esta unidad ha encontrado cinco veces: una rama que
        pasa porque la lista que la alimenta está vacía."""
        entidades.proyectar_entidades(dia_sin_nif)
        with dia_sin_nif.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM concesion "
                "WHERE valid_to IS NULL AND nif_beneficiario IS NOT NULL"
            )
            (cuantos,) = cur.fetchone()
        assert cuantos > 0


# --- `nombre_preferido` -------------------------------------------------------


class TestNombrePreferido:
    """Por frecuencia sobre **cadenas exactas**, jamás por parecido. Y con
    el empate roto de forma determinista: dos ejecuciones sobre los mismos
    datos tienen que dar el mismo `nombre_preferido`, o la dimensión no es
    recomputable -- que es su única justificación."""

    def test_gana_la_grafia_mas_frecuente(self, cruz_roja):
        entidades.proyectar_entidades(cruz_roja)
        (entidad,) = _entidades(cruz_roja).values()
        grafias = _grafias(cruz_roja)
        veces_preferida = grafias[
            (entidad["clave"], entidad["nombre_preferido"], entidad["nombre_preferido_fuente"])
        ]
        assert veces_preferida == max(grafias.values())
        # Control positivo: la ganadora tiene que ganar de verdad, no
        # empatar -- si no, este test no distinguiría «la más frecuente»
        # de «cualquiera».
        segundas = sorted(grafias.values(), reverse=True)
        assert segundas[0] > segundas[1]

    def test_la_grafia_preferida_es_una_observada(self, cruz_roja):
        entidades.proyectar_entidades(cruz_roja)
        (entidad,) = _entidades(cruz_roja).values()
        assert entidad["nombre_preferido"] in _beneficiarios_vigentes(cruz_roja)

    def test_dos_ejecuciones_dan_el_mismo_nombre(self, cruz_roja):
        entidades.proyectar_entidades(cruz_roja)
        primera = _entidades(cruz_roja)
        entidades.proyectar_entidades(cruz_roja)
        assert _entidades(cruz_roja) == primera

    def test_el_empate_se_rompe_igual_en_las_dos_bases(self, conn):
        """Un empate real, fabricado a propósito: dos grafías con el mismo
        número de filas vigentes. El desempate tiene que ser una propiedad
        de las cadenas -- no del orden en que la base las devuelve -- y por
        eso se comprueba contra la regla documentada, no contra «alguna de
        las dos»."""
        base = _concesiones(F_UTE)[0]
        empatadas = []
        for i, nombre in enumerate(
            ["U02560001 ZZZ NOMBRE TARDIO", "U02560001 AAA NOMBRE TEMPRANO"]
        ):
            empatadas.append(
                base._replace(
                    id=base.id + 20_000_000 + i,
                    cod_concesion=f"{base.cod_concesion}-E{i}",
                    beneficiario_raw=nombre,
                )
            )
        _sembrar(conn, empatadas)
        entidades.proyectar_entidades(conn)
        (entidad,) = _entidades(conn).values()
        grafias = _grafias(conn)
        assert sorted(grafias.values()) == [1, 1]
        assert entidad["nombre_preferido"] == "U02560001 AAA NOMBRE TEMPRANO"

    def test_el_desempate_no_depende_del_orden_de_llegada(self):
        """**Este test existe porque el de arriba no bastaba, y se midió.**

        La mutación que borra el desempate (`key=(-veces, "")`, que deja
        ganar a la primera grafía que llegue) dejó la tanda entera en
        verde: `test_el_empate_se_rompe_igual_en_las_dos_bases` pasaba
        porque el `GROUP BY` devolvió por casualidad las filas en el orden
        que daba la respuesta correcta. Un test que acierta por el orden en
        que la base devuelve las filas es exactamente el defecto de esta
        casa -- la guarda satisfecha mientras la propiedad se incumple.

        Aquí la regla se prueba donde vive, con los dos órdenes de llegada
        posibles y la misma respuesta exigida a los dos. Un extremo a
        extremo no puede hacerlo: nadie controla el orden del `GROUP BY`."""
        primero = entidades._Entidad("nif:U02560001", "U02560001")
        primero.grafias = {"U02560001 ZZZ": 3, "U02560001 AAA": 3}
        segundo = entidades._Entidad("nif:U02560001", "U02560001")
        segundo.grafias = {"U02560001 AAA": 3, "U02560001 ZZZ": 3}
        assert primero.nombre_preferido == segundo.nombre_preferido == "U02560001 AAA"

    def test_la_frecuencia_manda_sobre_el_desempate(self):
        """El orden de las dos claves de ordenación, también fijado: una
        grafía alfabéticamente anterior **no** gana a una más frecuente."""
        entidad = entidades._Entidad("nif:U02560001", "U02560001")
        entidad.grafias = {"U02560001 AAA": 1, "U02560001 ZZZ": 9}
        assert entidad.nombre_preferido == "U02560001 ZZZ"

    def test_dos_grafias_parecidas_no_se_funden(self, conn):
        """La decisión 2, donde es más fácil violarla por comodidad: dos
        cadenas que sólo se diferencian en acentos y mayúsculas son **dos
        grafías**, no una. Normalizar aquí borraría exactamente la
        evidencia que `entidad_nombre` existe para conservar."""
        base = _concesiones(F_UTE)[0]
        variantes = [
            "U02560001 CONSTRUCCION SA",
            "U02560001 CONSTRUCCIÓN SA",
            "U02560001 Construccion SA",
        ]
        _sembrar(
            conn,
            [
                base._replace(
                    id=base.id + 30_000_000 + i,
                    cod_concesion=f"{base.cod_concesion}-V{i}",
                    beneficiario_raw=nombre,
                )
                for i, nombre in enumerate(variantes)
            ],
        )
        entidades.proyectar_entidades(conn)
        assert {n for _, n, _ in _grafias(conn)} == set(variantes)


# --- nada se borra ------------------------------------------------------------


class TestNadaSeBorraNunca:
    """La tensión que D1 obliga a resolver y no esquivar: una dimensión
    recomputable parece pedir `TRUNCATE`, y no lo pide. Reconstrucción por
    upsert; una entidad que deja de aparecer conserva su fila; una grafía
    ya observada no se pierde nunca, y si ninguna fila vigente la lleva su
    `veces` es 0 y sigue estando."""

    def test_una_grafia_sin_filas_vigentes_se_queda_con_veces_cero(self, conn):
        # La población es la de Cruz Roja y no la de la UTE a propósito:
        # con dos grafías, enterrar una es perder el 50 % y lo que saltaría
        # sería la guarda de merma, que es otro test. Aquí se prueba la
        # retención, así que la pérdida tiene que ser pequeña.
        concesiones = _concesiones(F_CRUZ_ROJA)
        _sembrar(conn, concesiones)
        entidades.proyectar_entidades(conn)
        antes = _grafias(conn)
        # Se entierra una grafía entera: todas las concesiones vigentes que
        # la llevan. Es lo que ocurre cuando la fuente corrige el nombre de
        # un beneficiario en todos sus registros.
        por_nombre: dict[str, list[int]] = {}
        for c in concesiones:
            por_nombre.setdefault(c.beneficiario_raw, []).append(c.id)
        nombre_a_enterrar = min(por_nombre, key=lambda n: len(por_nombre[n]))
        enterrados = _enterrar(conn, por_nombre[nombre_a_enterrar])
        assert enterrados > 0

        entidades.proyectar_entidades(conn)
        despues = _grafias(conn)
        assert set(despues) == set(antes), "una grafía observada desapareció"
        clave = next(c for c, n, _ in despues if n == nombre_a_enterrar)
        assert despues[(clave, nombre_a_enterrar, entidades.FUENTE)] == 0

    def test_la_entidad_conserva_su_fila_aunque_deje_de_aparecer(self, conn):
        """Una versión histórica de `concesion` todavía la referencia, así
        que borrarla dejaría un puntero colgante en la historia.

        La UTE se entierra **entera** y la otra entidad se queda entera, de
        modo que la guarda de merma no tiene nada que decir: lo que se
        prueba aquí es la retención, no la guarda."""
        ute = _concesiones(F_UTE)
        _sembrar(conn, ute)
        _sembrar(conn, _concesiones(F_CRUZ_ROJA))
        entidades.proyectar_entidades(conn)
        antes = _entidades(conn)
        clave_ute = "nif:U02560001"
        assert clave_ute in antes

        assert _enterrar(conn, [c.id for c in ute]) == len(ute)
        resultado = entidades.proyectar_entidades(conn)

        assert clave_ute in _entidades(conn), "la entidad desapareció"
        assert resultado.entidades_retenidas == 1
        de_la_ute = {
            trio: veces for trio, veces in _grafias(conn).items() if trio[0] == clave_ute
        }
        assert de_la_ute and set(de_la_ute.values()) == {0}

    def test_la_proyeccion_no_ejecuta_ningun_delete_ni_truncate(
        self, conn, monkeypatch
    ):
        """**M-4 de la revisión.** El espía miraba la capa correcta
        (`psycopg.Cursor.execute`/`executemany`) y el **escenario
        equivocado**: una sola pasada sobre una base recién migrada, donde
        `_promover`, `_liberar_id_persona` y `_retener_a_cero` salen por su
        `return` temprano. Un `DELETE` metido en cualquiera de los tres
        dejaba la tanda entera en verde; sólo el del camino de alta caía.

        Ahora el escenario recorre **los cuatro**, y cada uno lleva su
        control positivo: si el contador correspondiente vuelve a cero, el
        camino no se ha recorrido y la aserción de arriba no vigila nada.
        El canario del informe (el `DELETE` en `_upsert_entidades`) sigue
        cayendo igual."""
        sentencias: list[str] = []
        original = psycopg.Cursor.execute
        original_muchos = psycopg.Cursor.executemany

        def _texto(cur, query) -> str:
            return query if isinstance(query, str) else query.as_string(cur)

        def espiar(cur, query, params=None, **kwargs):
            sentencias.append(_texto(cur, query))
            return original(cur, query, params, **kwargs)

        def espiar_muchos(cur, query, params_seq, **kwargs):
            sentencias.append(_texto(cur, query))
            return original_muchos(cur, query, params_seq, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", espiar)
        monkeypatch.setattr(psycopg.Cursor, "executemany", espiar_muchos)

        resultado = _pasada_que_recorre_los_cuatro_caminos(conn)

        prohibidas = [s for s in sentencias if _borra(s)]
        assert prohibidas == []
        # Controles positivos, uno por camino: sin ellos la aserción de
        # arriba se cumple sobre los caminos que nadie recorrió.
        assert any(_VERBO_INSERT.search(_sin_comentarios(s)) for s in sentencias)
        assert resultado.entidades_promovidas > 0, "no se recorrió _promover"
        assert resultado.entidades_liberadas > 0, "no se recorrió _liberar_id_persona"
        assert resultado.grafias_retenidas_a_cero > 0, "no se recorrió _retener_a_cero"


class TestVecesCuentaFilasVigentes:
    """`veces` cuenta filas **vigentes** (`valid_to IS NULL`), para que sea
    consistente con cualquier total de dinero calculado sobre el mismo
    criterio. Si contara todas las versiones, una concesión corregida tres
    veces pesaría tres veces aquí y una sola en el importe."""

    def test_una_version_enterrada_no_cuenta(self, conn):
        concesiones = _concesiones(F_UTE)
        _sembrar(conn, concesiones)
        entidades.proyectar_entidades(conn)
        antes = sum(_grafias(conn).values())
        enterrados = _enterrar(conn, [c.id for c in concesiones[:10]])
        assert enterrados == 10
        entidades.proyectar_entidades(conn)
        assert sum(_grafias(conn).values()) == antes - 10


# --- las guardas de lote ------------------------------------------------------


class TestDimensionVacia:
    """«Un lote vacío no se cree nunca.» Si la proyección produce cero
    entidades mientras la dimensión sostiene recuentos, eso es un error, no
    la orden de vaciarla. No es teórico: en la unidad 4 una reconciliación
    devolvió `True` mientras 289 de los 291 registros vivos del día se
    enterraban con lápidas."""

    def test_sobre_una_base_recien_migrada_no_lanza(self, conn):
        """Lo que **no** es un error: no hay nada que destruir y el reparto
        vuelve a cero. Sin este control, la guarda podría estar escrita
        como «si el lote está vacío, lanza» y dejar la primera ejecución
        sin camino de vuelta."""
        resultado = entidades.proyectar_entidades(conn)
        assert resultado.concesiones_vigentes == 0
        assert resultado.entidades_nuevas == 0
        assert _entidades(conn) == {}

    def test_enterrarlo_todo_no_vacia_la_dimension(self, conn):
        concesiones = _concesiones(F_UTE)
        _sembrar(conn, concesiones)
        entidades.proyectar_entidades(conn)
        antes = _grafias(conn)
        assert any(v > 0 for v in antes.values())

        _enterrar(conn, [c.id for c in concesiones])
        with pytest.raises(entidades.DimensionVacia) as excinfo:
            entidades.proyectar_entidades(conn)
        # El mensaje dice **cuántos** recuentos se habrían puesto a cero:
        # un rechazo sin esa cifra no le dice a un operador qué se salvó.
        assert str(len(antes)) in str(excinfo.value)
        # Sin `rollback()`: la guarda corre **antes** de escribir nada, así
        # que la transacción sigue viva y la dimensión intacta. Deshacer
        # aquí ocultaría que la guarda escribe y luego se arrepiente.
        assert _grafias(conn) == antes

    def test_una_proyeccion_vacia_sobre_un_l1_con_filas_es_un_bug(self):
        """La otra mitad de la guarda, probada como unidad porque ningún
        dato puede alcanzarla: cada fila vigente de `concesion` trae
        `beneficiario_raw` e `id_persona` NOT NULL, así que siempre produce
        una entidad. La rama existe para el día en que un cambio en la
        consulta la haga alcanzable, y una rama que ningún test toca es
        indistinguible de una rama que no funciona -- que es justo el
        defecto que esta unidad ha encontrado cinco veces."""
        with pytest.raises(entidades.DimensionVacia) as excinfo:
            entidades._verificar_no_vacia(5, {}, 0)
        assert "5 concesiones vigentes" in str(excinfo.value)

    def test_es_un_error_de_ingesta(self):
        assert issubclass(entidades.DimensionVacia, ErrorIngesta)


class TestDimensionMenguada:
    """El caso intermedio, que `DimensionVacia` no vigila porque el lote no
    está vacío. Cuenta **supervivientes**, no llegadas: es la lección de
    `taxonomias.LoteMenguado` -- un lote de tamaño normal cuyas claves no
    son las vigentes tumba la dimensión entera mientras el contador de
    filas dice que todo va bien."""

    def test_perder_casi_todas_las_grafias_se_rechaza(self, cruz_roja):
        entidades.proyectar_entidades(cruz_roja)
        antes = _grafias(cruz_roja)
        with cruz_roja.cursor() as cur:
            cur.execute(
                "SELECT id, beneficiario_raw FROM concesion WHERE valid_to IS NULL"
            )
            filas = cur.fetchall()
        # Se conserva una sola grafía viva: el lote NO estará vacío, así
        # que sólo esta guarda puede pararlo.
        superviviente = filas[0][1]
        a_enterrar = [i for i, nombre in filas if nombre != superviviente]
        assert _enterrar(cruz_roja, a_enterrar) > 0

        with pytest.raises(entidades.DimensionMenguada) as excinfo:
            entidades.proyectar_entidades(cruz_roja)
        mensaje = str(excinfo.value)
        # El mensaje nombra la magnitud protegida -- recuentos vigentes --
        # y no un número de cadenas distintas (C-1 de la revisión).
        assert "recuentos vigentes" in mensaje.lower()
        # Sin `rollback()`, por el mismo motivo que en `DimensionVacia`: la
        # guarda corre antes de escribir, así que "no se escribe nada" se
        # comprueba mirando la tabla, no deshaciendo la transacción.
        assert _grafias(cruz_roja) == antes

    def test_una_perdida_pequena_no_se_rechaza(self, cruz_roja):
        """Control positivo: la guarda tiene que dejar pasar la pérdida
        normal. Una guarda que rechaza todo protege lo mismo que una que no
        existe, y además rompe el camino de vuelta."""
        entidades.proyectar_entidades(cruz_roja)
        grafias = sorted({n for _, n, _ in _grafias(cruz_roja)})
        with cruz_roja.cursor() as cur:
            cur.execute(
                "SELECT id FROM concesion "
                "WHERE valid_to IS NULL AND beneficiario_raw = %s",
                (grafias[0],),
            )
            ids = [f[0] for f in cur.fetchall()]
        assert _enterrar(cruz_roja, ids) > 0
        resultado = entidades.proyectar_entidades(cruz_roja)
        assert resultado.grafias_retenidas_a_cero == 1

    def test_un_lote_grande_de_claves_nuevas_no_salva_a_las_viejas(self, cruz_roja):
        """Supervivientes, **no llegadas**. Sin este test la distinción
        sería prosa: aquí llegan tantas grafías como había, todas de otra
        entidad, así que un recuento de llegadas diría que el lote está
        perfectamente sano mientras pone a cero todas las anteriores. Es
        literalmente el caso que `taxonomias.LoteMenguado` describe -- 21
        registros con ids 101..121 frente a 21 vigentes con ids 1..21."""
        entidades.proyectar_entidades(cruz_roja)
        antes = _grafias(cruz_roja)
        with cruz_roja.cursor() as cur:
            cur.execute("SELECT id FROM concesion WHERE valid_to IS NULL")
            ids = [f[0] for f in cur.fetchall()]
        assert _enterrar(cruz_roja, ids) == len(ids)

        base = _concesiones(F_UTE)[0]
        _sembrar(
            cruz_roja,
            [
                base._replace(
                    id=base.id + 70_000_000 + i,
                    cod_concesion=f"{base.cod_concesion}-N{i}",
                    nif_beneficiario="B87654321",
                    beneficiario_raw=f"B87654321 ENTIDAD NUEVA {i}",
                    id_persona=base.id_persona + 70_000_000,
                )
                for i in range(len(antes))
            ],
        )
        with pytest.raises(entidades.DimensionMenguada) as excinfo:
            entidades.proyectar_entidades(cruz_roja)
        assert "conserva 0 de los" in str(excinfo.value)
        assert _grafias(cruz_roja) == antes

    def test_el_umbral_es_el_mismo_que_el_de_sus_hermanas(self):
        assert entidades.UMBRAL_MERMA == 0.8

    def test_es_un_error_de_ingesta(self):
        assert issubclass(entidades.DimensionMenguada, ErrorIngesta)


# --- claves: promoción, no duplicación ----------------------------------------


class TestUnaEntidadQueAdquiereUnNif:
    """El apartado (4) de la migración, que existe entero por este caso:
    una entidad del cubo sin NIF **puede adquirir un NIF** -- porque BDNS
    empiece a publicarlo, o porque nuestra propia extracción mejore. La
    clave cambia de `idp:N` a `nif:X` y las grafías la siguen por
    `ON UPDATE CASCADE`; lo que no puede pasar es que se duplique la
    entidad ni que se pierdan sus grafías."""

    def _sin_nif_luego_con_nif(self, conn):
        base = _concesiones(F_UTE)[0]
        sin_nif = base._replace(
            id=base.id + 40_000_000,
            cod_concesion=f"{base.cod_concesion}-SN",
            nif_beneficiario=None,
            beneficiario_raw="000001045470 ORGANIZACION EXTRANJERA DE PRUEBA",
            id_persona=base.id_persona + 40_000_000,
        )
        return base, sin_nif

    def test_la_entidad_se_promueve_y_conserva_sus_grafias(self, conn):
        base, sin_nif = self._sin_nif_luego_con_nif(conn)
        _sembrar(conn, [sin_nif])
        entidades.proyectar_entidades(conn)
        assert set(_entidades(conn)) == {f"idp:{sin_nif.id_persona}"}
        grafias_antes = {n for _, n, _ in _grafias(conn)}

        con_nif = sin_nif._replace(
            id=sin_nif.id + 1,
            cod_concesion=f"{sin_nif.cod_concesion}-CN",
            nif_beneficiario="U02560001",
            beneficiario_raw="U02560001 ORGANIZACION EXTRANJERA DE PRUEBA",
        )
        _sembrar(conn, [con_nif])
        resultado = entidades.proyectar_entidades(conn)

        assert set(_entidades(conn)) == {"nif:U02560001"}
        assert resultado.entidades_promovidas == 1
        grafias_despues = {n for _, n, _ in _grafias(conn)}
        assert grafias_antes < grafias_despues, "la promoción perdió una grafía"

    def test_un_nif_publicado_no_se_desaprende(self, conn):
        """Lo que el esquema permite mecánicamente y la proyección decide:
        si la fuente deja de traer el NIF de una entidad que ya lo tenía,
        es más probable que sea un hueco de la fuente que una corrección.
        La entidad no vuelve al cubo sin NIF."""
        _lastre(conn)
        base, sin_nif = self._sin_nif_luego_con_nif(conn)
        con_nif = sin_nif._replace(
            nif_beneficiario="U02560001",
            beneficiario_raw="U02560001 ORGANIZACION EXTRANJERA DE PRUEBA",
        )
        _sembrar(conn, [con_nif])
        entidades.proyectar_entidades(conn)
        idp = f"idp:{sin_nif.id_persona}"
        assert "nif:U02560001" in _entidades(conn)
        assert idp not in _entidades(conn)

        _enterrar(conn, [con_nif.id])
        _sembrar(conn, [sin_nif._replace(id=sin_nif.id + 2)])
        entidades.proyectar_entidades(conn)
        claves = _entidades(conn)
        assert "nif:U02560001" in claves
        assert idp not in claves, "la entidad volvió al cubo sin NIF"
        # Y la grafía nueva, la que llega sin NIF, cuelga de la entidad que
        # ya tenía el NIF: no se abre una segunda entidad para la misma.
        de_la_entidad = {
            n for c, n, _ in _grafias(conn) if c == "nif:U02560001"
        }
        assert sin_nif.beneficiario_raw in de_la_entidad


class TestElRepartoCuentaAltasYActualizaciones:
    """`entidades_actualizadas`, `grafias_nuevas` y `grafias_actualizadas`
    no las leía ningún test: la proyección las calculaba y las publicaba, y
    cualquiera de las tres podía dejar de cuadrar con la tabla sin que nada
    se pusiera rojo. Se atan aquí por RELACIÓN con lo que hay en la base
    (cuántas entidades y grafías hay), no por un número, y se ata además lo
    único delicado del cálculo: `previas` mira las claves **después** de las
    promociones, así que una entidad que adquiere un NIF es una
    actualización, no un alta -- la misma razón por la que la merma no la
    cuenta como pérdida.

    **Mutación obligatoria**: quitar `_clave_efectiva` de `previas` (o de
    `trios_previos`) -> el tercer test en rojo."""

    def test_la_primera_pasada_es_toda_altas(self, conn):
        _sembrar(conn, _concesiones(F_UTE))
        resultado = entidades.proyectar_entidades(conn)

        assert resultado.entidades_nuevas == len(_entidades(conn)) > 0
        assert resultado.entidades_actualizadas == 0
        assert resultado.grafias_nuevas == len(_grafias(conn)) > 0
        assert resultado.grafias_actualizadas == 0

    def test_la_segunda_pasada_es_toda_actualizaciones(self, conn):
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        resultado = entidades.proyectar_entidades(conn)

        assert resultado.entidades_nuevas == 0
        assert resultado.entidades_actualizadas == len(_entidades(conn)) > 0
        assert resultado.grafias_nuevas == 0
        assert resultado.grafias_actualizadas == len(_grafias(conn)) > 0

    def test_una_promocion_es_una_actualizacion_y_no_un_alta(self, conn):
        base = _concesiones(F_UTE)[0]
        sin_nif = base._replace(
            id=base.id + 40_000_000,
            cod_concesion=f"{base.cod_concesion}-SN",
            nif_beneficiario=None,
            beneficiario_raw="000001045470 ORGANIZACION EXTRANJERA DE PRUEBA",
            id_persona=base.id_persona + 40_000_000,
        )
        _sembrar(conn, [sin_nif])
        entidades.proyectar_entidades(conn)

        con_nif = sin_nif._replace(
            id=sin_nif.id + 1,
            cod_concesion=f"{sin_nif.cod_concesion}-CN",
            nif_beneficiario="U02560001",
            beneficiario_raw="U02560001 ORGANIZACION EXTRANJERA DE PRUEBA",
        )
        _sembrar(conn, [con_nif])
        resultado = entidades.proyectar_entidades(conn)

        assert resultado.entidades_promovidas == 1
        assert (resultado.entidades_nuevas, resultado.entidades_actualizadas) == (0, 1)
        assert resultado.entidades_retenidas == 0
        # La grafía vieja siguió a la entidad por la promoción y se
        # actualiza; la que trae el NIF es la única nueva.
        assert (resultado.grafias_nuevas, resultado.grafias_actualizadas) == (1, 1)
        assert resultado.grafias_retenidas_a_cero == 0


class TestLaContabilidadDeLaMerma:
    """La cuenta de supervivientes, la lista de hundidas y las grafías que
    se retienen a cero son decisión sin ejecución: reciben lo que había con
    recuento, lo que trae el lote y las promociones, y no abren ninguna
    conexión. Se afirman aquí sin Postgres, con la doctrina de C-1 escrita
    caso a caso: superviviente es `min(antes, después)` **por entidad,
    sumando sus grafías** (desde 2026-09-23; por cadena hasta entonces, y una
    reescritura del nombre contaba como pérdida), **el crecimiento no es
    supervivencia**, y una clave promovida se mira por su clave nueva.

    **Mutaciones obligatorias**: sustituir el `min` por el recuento del lote
    (contar llegadas) -> el primer test en rojo; volver al `min` por grafía
    -> `test_una_regrafia_no_es_una_perdida` en rojo."""

    GRAFIA = (1, "nif:A", "A SOCIEDAD", entidades.FUENTE, 5)

    def test_el_crecimiento_no_es_supervivencia(self):
        del_lote = {("nif:A", "A SOCIEDAD", entidades.FUENTE): 9}
        merma = entidades._recuentos_conservados([self.GRAFIA], del_lote, {})
        assert (merma.anteriores, merma.supervivientes) == (5, 5)
        assert merma.antes_por_entidad == {"nif:A": 5}
        assert merma.despues_por_entidad == {"nif:A": 5}

    def test_una_perdida_se_cuenta_por_recuentos(self):
        del_lote = {("nif:A", "A SOCIEDAD", entidades.FUENTE): 2}
        merma = entidades._recuentos_conservados([self.GRAFIA], del_lote, {})
        assert (merma.anteriores, merma.supervivientes) == (5, 2)

    def test_una_grafia_ausente_del_lote_sobrevive_cero_y_se_retiene_a_cero(self):
        merma = entidades._recuentos_conservados([self.GRAFIA], {}, {})
        assert (merma.anteriores, merma.supervivientes) == (5, 0)
        assert entidades._grafias_a_cero([self.GRAFIA], {}, {}) == [1]

    def test_una_clave_promovida_se_mira_por_su_clave_nueva(self):
        previa = (7, "idp:7", "X ORGANIZACION", entidades.FUENTE, 4)
        promociones = {"idp:7": "nif:B"}
        del_lote = {("nif:B", "X ORGANIZACION", entidades.FUENTE): 4}
        merma = entidades._recuentos_conservados([previa], del_lote, promociones)
        assert merma.supervivientes == 4
        assert merma.antes_por_entidad == {"nif:B": 4}
        assert entidades._grafias_a_cero([previa], del_lote, promociones) == []

    def test_una_regrafia_no_es_una_perdida(self):
        """Medido en 5433 el 2026-09-23: 33 correcciones de `beneficiario_raw`
        con el mismo NIF hicieron saltar `EntidadHundida` en 33 entidades de
        una sola concesión que seguían teniéndola. La merma se mide por
        entidad: la grafía vieja va a cero, pero la entidad conserva su
        recuento.

        **Mutación obligatoria**: volver a `min` por grafía -> rojo."""
        del_lote = {("nif:A", "A SOCIEDAD SL", entidades.FUENTE): 5}
        merma = entidades._recuentos_conservados([self.GRAFIA], del_lote, {})
        assert (merma.anteriores, merma.supervivientes) == (5, 5)
        assert merma.despues_por_entidad == {"nif:A": 5}
        assert entidades._entidades_hundidas(
            merma.antes_por_entidad, merma.despues_por_entidad
        ) == []
        # La grafía vieja sí se retiene a cero: eso es por cadena, y sigue.
        assert entidades._grafias_a_cero([self.GRAFIA], del_lote, {}) == [1]

    def test_una_regrafia_parcial_conserva_lo_que_queda_y_no_mas(self):
        # 5 antes en una grafía; después 2 en la vieja y 1 en una nueva: la
        # entidad conserva 3, no 2 (por grafía) ni 5 (contar llegadas).
        del_lote = {
            ("nif:A", "A SOCIEDAD", entidades.FUENTE): 2,
            ("nif:A", "A SOCIEDAD SL", entidades.FUENTE): 1,
        }
        merma = entidades._recuentos_conservados([self.GRAFIA], del_lote, {})
        assert (merma.anteriores, merma.supervivientes) == (5, 3)
        assert merma.despues_por_entidad == {"nif:A": 3}

    def test_el_crecimiento_de_una_entidad_no_tapa_la_perdida_de_otra(self):
        grafias = [
            (1, "nif:A", "A SOCIEDAD", entidades.FUENTE, 5),
            (2, "nif:B", "B SOCIEDAD", entidades.FUENTE, 5),
        ]
        del_lote = {
            ("nif:A", "A SOCIEDAD", entidades.FUENTE): 50,
            ("nif:B", "B SOCIEDAD", entidades.FUENTE): 1,
        }
        merma = entidades._recuentos_conservados(grafias, del_lote, {})
        assert (merma.anteriores, merma.supervivientes) == (10, 6)
        assert merma.despues_por_entidad == {"nif:A": 5, "nif:B": 1}

    def test_una_entidad_se_hunde_por_debajo_del_umbral_y_no_en_el(self):
        antes = {"nif:A": 10, "nif:B": 10}
        despues = {"nif:A": 7, "nif:B": 8}
        assert entidades._entidades_hundidas(antes, despues) == ["nif:A"]


class TestDerivaEntreNifEIdPersona:
    """Medido 1:1 sobre 23.922 NIF, en los dos sentidos, cero violaciones.
    La unidad 4 guardó `id_persona` **precisamente** para poder contrastar
    nuestra extracción contra la agrupación de la propia BDNS.

    Es **advertencia de deriva, no aborto** (`PLAN.md` D-5): mismo trato
    que el proyecto ya da a las cifras absolutas de la API en vivo. Un
    aborto dejaría que un campo sin contrato público tumbase una ventana
    entera."""

    def _dos_nifs_un_id_persona(self, conn):
        base = _concesiones(F_UTE)[0]
        gemelas = [
            base._replace(
                id=base.id + 50_000_000 + i,
                cod_concesion=f"{base.cod_concesion}-D{i}",
                nif_beneficiario=nif,
                beneficiario_raw=f"{nif} ENTIDAD DE PRUEBA {i}",
                id_persona=base.id_persona + 50_000_000,
            )
            for i, nif in enumerate(["B00000001", "B00000002"])
        ]
        _sembrar(conn, gemelas)

    def test_avisa_y_no_aborta(self, conn):
        self._dos_nifs_un_id_persona(conn)
        with pytest.warns(entidades.DerivaNifIdPersona) as avisos:
            resultado = entidades.proyectar_entidades(conn)
        assert resultado.entidades_nuevas == 2
        assert set(_entidades(conn)) == {"nif:B00000001", "nif:B00000002"}
        texto = " ".join(str(a.message) for a in avisos)
        assert "id_persona" in texto

    def test_el_dueno_del_id_persona_puede_cambiar_sin_romper_la_unicidad(
        self, conn
    ):
        """El camino que suelta un `id_persona` de la fila que lo tenía.

        Sin él, la segunda pasada chocaría contra
        `entidad_id_persona_unico` y abortaría la proyección entera por un
        campo sin contrato público -- exactamente lo que D-5 dice que no
        puede pasar. Y sin **este test** esa rama no la recorrería ningún
        dato: en una primera pasada no hay nada almacenado de lo que
        soltar nada, que es la forma de defecto que esta unidad ya ha
        encontrado cinco veces (una rama alimentada por una lista siempre
        vacía)."""
        base = _concesiones(F_UTE)[0]
        id_persona = base.id_persona + 60_000_000

        def fila(i, nif):
            return base._replace(
                id=base.id + 60_000_000 + i,
                cod_concesion=f"{base.cod_concesion}-M{i}",
                nif_beneficiario=nif,
                beneficiario_raw=f"{nif} ENTIDAD DE PRUEBA {i}",
                id_persona=id_persona,
            )

        _sembrar(conn, [fila(0, "B00000002")])
        entidades.proyectar_entidades(conn)
        assert _entidades(conn)["nif:B00000002"]["id_persona"] == id_persona

        _sembrar(conn, [fila(1, "B00000001")])
        with pytest.warns(entidades.DerivaNifIdPersona):
            entidades.proyectar_entidades(conn)
        filas = _entidades(conn)
        assert filas["nif:B00000001"]["id_persona"] == id_persona
        assert filas["nif:B00000002"]["id_persona"] is None

    def test_el_aviso_es_un_userwarning(self):
        assert issubclass(entidades.DerivaNifIdPersona, UserWarning)

    def test_sin_deriva_no_hay_aviso(self, conn):
        """Control positivo: el aviso no puede ser incondicional, o dejaría
        de significar nada."""
        _sembrar(conn, _concesiones(F_UTE))
        with warnings.catch_warnings():
            warnings.simplefilter("error", entidades.DerivaNifIdPersona)
            entidades.proyectar_entidades(conn)


# --- propiedades estructurales ------------------------------------------------


class TestSinRedEstructural:
    """Que este fichero no nombre un cliente HTTP en sus imports.

    **Lo que esta clase NO da, dicho aquí para que nadie lo herede mal**
    (M-1 de la revisión): no es «ni una llamada de red». Mirar imports no
    puede serlo, porque `socket`, `ssl` y `urllib` **ya están en el grafo de
    importación** de este módulo, arrastrados por psycopg -- medido, no
    supuesto --, así que un `socket().connect_ex(...)` escrito dentro de
    `proyectar_entidades` no necesita importar nada que esto vea. La guarda
    que sí cubre eso es `TestNiUnaLlamadaDeRed`, más abajo, y es de
    conducta.

    El escáner en sí (`nombres_de_red_importados`) ya no se define aquí.
    La tarea 6 lo arregló en este mismo fichero -- `socket` y el prefijo
    `http.`, con la medición delante: la versión anterior prohibía
    `{http, httpx}` por el ÚLTIMO segmento y dejaba pasar `import socket`,
    `from socket import socket as _sock` e `import http.client`; pegado
    ese alias en `src/boe_agent/db/entidades.py`, este fichero entero se
    quedó en **65 passed** -- pero lo arregló **pegando una copia más**
    de la misma regla en vez de corregir la original de
    `tests/comandos/test_proyeccion.py`, que se quedó atrás durante dos unidades
    (instancia #21 de `PROGRESS.md` §13). La limpieza de la unidad 5
    consolidó esa copia, la de aquí y la de `tests/bdd/test_entidades.py`
    en `tests/apoyo/escaner_red.py`, que es de donde viene la función ahora."""

    def test_el_modulo_no_importa_httpx_ni_boe_agent_http(self):
        codigo = Path(entidades.__file__).read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo) == []

    @pytest.mark.parametrize(
        "fragmento",
        [
            "import httpx",
            "import boe_agent.red.cliente",
            "from boe_agent.red import cliente",
            "from boe_agent.red.cliente import Cliente",
            "from .http import Cliente",
            "from boe_agent.red.cliente import Cliente as _c",
            "import socket",
            "from socket import socket as _sock",
            "import http.client",
        ],
    )
    def test_cada_forma_de_import_prohibida_se_detecta(self, fragmento):
        """La sexta forma es la del incidente de la unidad 4: con alias. Un
        detector que mirase el nombre local no la vería.

        Las tres últimas las añade la tarea 6 con la medición delante: con
        la regla anterior (`{http, httpx}` por el último segmento) las tres
        pasaban de largo, y pegar la del alias en el módulo dejaba este
        fichero entero en verde."""
        assert nombres_de_red_importados(fragmento) != []

    def test_ninguna_funcion_publica_declara_un_parametro_cliente(self):
        """No basta con el import: una función podría recibir un objeto que
        otro módulo construyó. Se exige la lista **completa y exacta** de
        parámetros, así que un parámetro de más rompe aquí aunque se llame
        `sesion` o `descargador`.

        **Por construcción y no por inventario** (revisión de dientes,
        M-2). Aquí había una lista literal, y su gemela de
        `tests/bdd/test_entidades.py` tenía una copia que **ya discrepaba**:
        a aquélla le faltaba `cuota_de_utes`. Una lista que enumera lo que
        existe envejece cada vez que alguien añade algo y nadie se entera
        hasta que importa -- exactamente el defecto que esta unidad
        persiguió un piso más abajo entre `boe_agent.dominio.nif` y el
        texto de la migración. Ahora no hay ninguna lista: se recorre lo
        que el módulo tiene, así que una función pública nueva entra
        sola."""
        import inspect

        publicas = {
            nombre: funcion
            for nombre, funcion in inspect.getmembers(entidades, inspect.isfunction)
            if funcion.__module__ == entidades.__name__ and not nombre.startswith("_")
        }
        # Canario: con el conjunto vacío todo lo de abajo pasaría en vacío.
        assert publicas, entidades.__name__
        for nombre, funcion in sorted(publicas.items()):
            parametros = list(inspect.signature(funcion).parameters)
            assert parametros == ["conn"], (nombre, parametros)
        assert list(inspect.signature(comando_entidades._main).parameters) == []


class TestLaTransaccionEsDelLlamante:
    """Como `paginas_redactadas.py`, `conteos.py` y `concesiones_versionadas.py` -- y **no** como
    `taxonomias.py`, que comitea por dentro. Una función de aquí que
    cerrase la transacción por su cuenta se llevaría por delante lo que el
    conductor hubiera escrito antes en la misma."""

    def test_sin_transaccion_del_llamante_no_proyecta(self, conn):
        conn.autocommit = True
        with pytest.raises(ValueError) as excinfo:
            entidades.proyectar_entidades(conn)
        assert "autocommit" in str(excinfo.value)

    def test_no_comitea_ni_deshace_por_dentro(self, conn, monkeypatch):
        _sembrar(conn, _concesiones(F_UTE))
        llamadas: list[str] = []
        monkeypatch.setattr(
            psycopg.Connection,
            "commit",
            lambda self: llamadas.append("commit"),
        )
        monkeypatch.setattr(
            psycopg.Connection,
            "rollback",
            lambda self: llamadas.append("rollback"),
        )
        entidades.proyectar_entidades(conn)
        assert llamadas == []


class TestIdempotencia:
    """Recomputable es la única justificación de que esta tabla no esté
    versionada. Si dos pasadas sobre los mismos datos no dieran lo mismo,
    esa justificación se cae."""

    def test_dos_pasadas_dejan_la_misma_dimension(self, dia_sin_nif):
        primera = entidades.proyectar_entidades(dia_sin_nif)
        entidades_1, grafias_1 = _entidades(dia_sin_nif), _grafias(dia_sin_nif)
        segunda = entidades.proyectar_entidades(dia_sin_nif)
        assert _entidades(dia_sin_nif) == entidades_1
        assert _grafias(dia_sin_nif) == grafias_1
        assert primera.entidades_nuevas > 0
        assert segunda.entidades_nuevas == 0
        assert primera.cuota_no_atribuidos == segunda.cuota_no_atribuidos


class TestCuotaLlevaSiempreSuDenominador:
    """`_constraints.md` 6: una cifra sin su denominador y el nombre de su
    población no afirma nada comprobable. Aquí es imposible publicar una
    suelta porque el tipo no lo permite."""

    def test_los_tres_campos_son_obligatorios(self):
        assert entidades.Cuota._fields == ("numerador", "denominador", "poblacion")

    def test_el_porcentaje_se_calcula_de_los_dos(self):
        cuota = entidades.Cuota(numerador=144, denominador=2739, poblacion="prueba")
        assert round(cuota.porcentaje, 3) == 5.257

    def test_acepta_decimales_para_el_dinero(self):
        cuota = entidades.Cuota(
            numerador=Decimal("1"), denominador=Decimal("4"), poblacion="prueba"
        )
        assert cuota.porcentaje == 25.0


#: Las **dos** formas que puede tomar una línea de la salida del CLI, y no
#: hay una tercera. Copia deliberada de `tests/bdd/test_entidades.py` -- son
#: ficheros de test, no una librería compartida, y aquí no hay ninguna lista
#: de contenido que pueda desincronizarse: lo que se declara es la FORMA.
_LINEA_DE_CUOTA = re.compile(
    r"^ {2}(?P<etiqueta>[^:]+): "
    r"(?P<numerador>-?[\d.]+)/(?P<denominador>-?[\d.]+) = "
    r"(?P<porcentaje>sin denominador|-?[\d.]+%)"
    r" {2}\[(?P<poblacion>.+)\]$"
)
_CABECERA_DEL_REPARTO = re.compile(r"\d+ concesiones vigentes")
_ITEM_DEL_REPARTO = re.compile(r"\d+ [^\d,;]+")


def _es_linea_de_reparto(linea: str) -> bool:
    """El reparto: una cabecera con el denominador de todo lo demás, y tras
    ella grupos `nombre: N cosa, N cosa` donde cada cifra va pegada a lo que
    cuenta."""
    partes = linea.split("; ")
    if not _CABECERA_DEL_REPARTO.fullmatch(partes[0]):
        return False
    for grupo in partes[1:]:
        if ": " not in grupo:
            return False
        _nombre, items = grupo.split(": ", 1)
        if not all(_ITEM_DEL_REPARTO.fullmatch(i) for i in items.split(", ")):
            return False
    return True


#: El escáner de sentencias destructivas. **No clasifica por la primera
#: palabra** (revisión de dientes, m-2): `-- limpieza\nDELETE FROM ...` y un
#: `WITH x AS (DELETE FROM ... RETURNING id) SELECT ...` son borrados de
#: verdad que llegan a Postgres y que un `startswith("DELETE")` no ve. Se
#: quitan los comentarios primero -- para que un `DELETE` citado dentro de
#: uno no dé un falso positivo -- y después se busca el verbo como palabra
#: completa en cualquier posición.
_COMENTARIO_DE_LINEA = re.compile(r"--[^\n]*")
_COMENTARIO_DE_BLOQUE = re.compile(r"/\*.*?\*/", re.S)
_VERBO_DESTRUCTIVO = re.compile(r"\b(DELETE|TRUNCATE|DROP)\b", re.I)
_VERBO_INSERT = re.compile(r"\bINSERT\b", re.I)


def _sin_comentarios(sentencia: str) -> str:
    return _COMENTARIO_DE_LINEA.sub(
        " ", _COMENTARIO_DE_BLOQUE.sub(" ", sentencia)
    )


def _borra(sentencia: str) -> bool:
    """`True` si la sentencia contiene un verbo destructivo en cualquier
    posición, comentarios aparte."""
    return bool(_VERBO_DESTRUCTIVO.search(_sin_comentarios(sentencia)))


class ConexionQueNoSeCierra:
    """La conexión que ve el CLI en los tests: `_main` cierra la que abre,
    pero el test necesita seguir leyendo la base después. Copiado de
    `tests/comandos/test_proyeccion.py`, mismo motivo."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


class TestCLI:
    """El punto de entrada. Un script, no un CLI: sin argparse y sin
    opciones, igual que `taxonomias._main`. No toma rango de fechas, y eso
    es la API haciéndose visible -- la proyección es de toda la tabla
    vigente, no de una ventana."""

    def test_proyecta_confirma_y_publica_todas_las_cuotas(
        self, conn, monkeypatch, capsys
    ):
        _sembrar(conn, _concesiones(F_UTE))
        # `migraciones.aplicar` termina con un `rollback()` deliberado (deja
        # la conexión limpia cuando no hay nada pendiente), y `_main` la
        # llama antes de proyectar: lo sembrado tiene que estar confirmado
        # o desaparece antes de que la proyección lo vea.
        conn.commit()
        monkeypatch.setattr(
            comando_entidades, "conectar", lambda: ConexionQueNoSeCierra(conn)
        )
        comando_entidades._main()

        assert _entidades(conn), "el CLI no dejó nada escrito"
        salida = capsys.readouterr().out
        todas = salida.splitlines()

        # Las cuotas ENTREGABLES de la unidad, por su nombre. Aquí había un
        # inventario de las seis y un `len(lineas) == 6`, y los dos
        # envejecen igual: cuántas cifras publica el reparto es una decisión
        # de la proyección que crece cuando aprende a medir algo nuevo
        # (revisión de dientes, m-1 -- el paso BDD equivalente ya estaba
        # arreglado y éste se quedó atrás).
        lineas = [l for l in todas if l.startswith("  ")]
        assert lineas, salida
        etiquetas = {_LINEA_DE_CUOTA.match(l)["etiqueta"] for l in lineas}
        assert {"no atribuidos", "dinero no atribuido"} <= etiquetas, etiquetas

        # Y ninguna cifra se publica suelta (`_constraints.md` 6): **toda**
        # línea de la salida es una de las dos formas declaradas, no sólo
        # las sangradas ni sólo las que llevan `%` (M-3).
        for linea in todas:
            assert _LINEA_DE_CUOTA.match(linea) or _es_linea_de_reparto(linea), linea
        repartos = [l for l in todas if _es_linea_de_reparto(l)]
        assert len(repartos) == 1 and todas[0] == repartos[0], todas[:2]
        for linea in lineas:
            emparejada = _LINEA_DE_CUOTA.match(linea)
            assert emparejada["poblacion"].strip(), linea
            # Denominador cero se publica como tal, nunca como un cero
            # tranquilizador donde no hay nada medido.
            if Decimal(emparejada["denominador"]) == 0:
                assert emparejada["porcentaje"] == "sin denominador", linea

    def test_una_proyeccion_vacia_no_deja_la_base_a_medias(
        self, conn, monkeypatch
    ):
        """El CLI es el llamante, así que es quien confirma. Si la guarda
        lanza, no puede quedar nada escrito ni confirmado."""
        concesiones = _concesiones(F_UTE)
        _sembrar(conn, concesiones)
        conn.commit()
        monkeypatch.setattr(
            comando_entidades, "conectar", lambda: ConexionQueNoSeCierra(conn)
        )
        comando_entidades._main()
        antes = _grafias(conn)

        _enterrar(conn, [c.id for c in concesiones])
        conn.commit()
        with pytest.raises(entidades.DimensionVacia):
            comando_entidades._main()
        assert _grafias(conn) == antes


class TestLaRestriccionDiferidaSeFuerzaEnSitio:
    """`entidad_nombre_preferido_observado` es `DEFERRABLE INITIALLY
    DEFERRED` porque la dependencia entre las dos tablas es circular, y su
    precio -- dicho por la propia migración -- es que **el fallo llega en
    el `COMMIT`**, lejos de quien lo causó. La proyección lo adelanta.

    **Esta clase existe porque la mutación la pidió.** Quitar el
    `SET CONSTRAINTS ... IMMEDIATE` de `proyectar_entidades` dejaba las 63
    pruebas en verde: una guarda que ningún test ha visto fallar es una
    promesa, no una guarda -- y este proyecto lleva veintiuna instancias
    registradas de exactamente esa forma de defecto."""

    def test_una_preferida_no_observada_falla_antes_del_commit(self, conn):
        conn.execute(
            "INSERT INTO entidad "
            "  (nif, id_persona, nombre_preferido, nombre_preferido_fuente) "
            "VALUES ('U02560001', 1, 'NOMBRE QUE NADIE PUBLICO', 'bdns')"
        )
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
            entidades._forzar_la_restriccion_diferida(conn)
        assert "entidad_nombre_preferido_observado" in str(excinfo.value)

    def test_despues_vuelve_a_estar_diferida(self, conn):
        """Control positivo, y lo que justifica el segundo `SET
        CONSTRAINTS`: forzarla es de esta función, no del resto de la
        transacción del llamante. Si se quedara inmediata, escribir una
        entidad antes que su grafía -- que es el orden natural, y el que
        `entidad_nombre_entidad_fk` obliga a seguir -- dejaría de ser
        posible en la misma transacción."""
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        conn.execute(
            "INSERT INTO entidad "
            "  (nif, id_persona, nombre_preferido, nombre_preferido_fuente) "
            "VALUES ('B00000009', 999999, 'B00000009 OTRA', 'bdns')"
        )
        conn.execute(
            "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces) "
            "VALUES ('nif:B00000009', 'B00000009 OTRA', 'bdns', 1)"
        )
        conn.commit()
        assert "nif:B00000009" in _entidades(conn)


# =============================================================================
# Ronda de arreglo 1 — lo que la revisión encontró
# =============================================================================


def _ruido(n: int, semilla: int = 20260913) -> str:
    """`n` caracteres pseudoaleatorios, deterministas y **incompresibles**.

    Hace falta que sean incompresibles: PostgreSQL comprime el dato antes de
    medir la tupla del índice, así que `'A' * 4000` cabe en
    `entidad_nombre_grano` y 4.000 caracteres de ruido no. Ésa es
    exactamente la razón por la que la criba no puede ser un tope de bytes
    inventado -- ver `test_una_grafia_larga_pero_comprimible_si_se_retiene`."""
    generador = random.Random(semilla)
    alfabeto = string.ascii_uppercase + string.digits
    return "".join(generador.choice(alfabeto) for _ in range(n))


def _grafia_de(conn, clave: str) -> dict[str, int]:
    return {n: v for (c, n, _f), v in _grafias(conn).items() if c == clave}


def _suma_veces(conn) -> int:
    return sum(_grafias(conn).values())


def _fila(base: Concesion, i: int, **campos) -> Concesion:
    """Una `Concesion` derivada de una real, con `id` y `cod_concesion`
    únicos. Sintética y declarada: se usa donde la población real no puede
    ejercitar el caso."""
    return base._replace(
        id=base.id + 100_000_000 + i,
        cod_concesion=f"{base.cod_concesion}-R{i}",
        **campos,
    )


class TestLaMermaVigilaRecuentosYNoCadenas:
    """**C-1 de la revisión.** La guarda decía proteger recuentos y contaba
    la existencia de cadenas distintas: enterrando 1.792 de las 1.925 filas
    de `Q2866001G` y dejando viva **una fila por grafía**, `suma(veces)`
    caía de 1.925 a 133 -- el 93,1 % -- y la guarda no decía nada, con el
    reparto informando `retenidas_a_cero=0`.

    Es literalmente la forma del incidente de la unidad 4 que la propia
    clase cita en su docstring."""

    def _una_fila_viva_por_grafia(self, conn) -> int:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM concesion c WHERE valid_to IS NULL AND id <> ("
                "  SELECT min(id) FROM concesion o "
                "  WHERE o.valid_to IS NULL AND o.beneficiario_raw = c.beneficiario_raw)"
            )
            return _enterrar(conn, [f[0] for f in cur.fetchall()])

    def test_destruir_los_recuentos_sin_perder_una_grafia_se_rechaza(self, cruz_roja):
        entidades.proyectar_entidades(cruz_roja)
        antes = _grafias(cruz_roja)
        suma_antes = _suma_veces(cruz_roja)
        enterradas = self._una_fila_viva_por_grafia(cruz_roja)
        assert enterradas > 0

        with pytest.raises(entidades.DimensionMenguada) as excinfo:
            entidades.proyectar_entidades(cruz_roja)

        # El mensaje habla de recuentos, no de cadenas: un operador que lea
        # "133 de 133 grafías" ante una pérdida del 93 % no entiende nada.
        mensaje = str(excinfo.value)
        assert "recuento" in mensaje.lower()
        assert str(suma_antes) in mensaje
        assert _grafias(cruz_roja) == antes

    def test_el_conjunto_de_grafias_sobrevive_entero_y_aun_asi_se_rechaza(
        self, cruz_roja
    ):
        """El control que separa las dos magnitudes: tras el enterramiento
        **no se pierde ni una grafía**. Una guarda que contara cadenas
        vería una pasada perfecta."""
        entidades.proyectar_entidades(cruz_roja)
        nombres_antes = {n for _, n, _ in _grafias(cruz_roja)}
        self._una_fila_viva_por_grafia(cruz_roja)
        vivas = _beneficiarios_vigentes(cruz_roja)
        assert vivas == nombres_antes
        with pytest.raises(entidades.DimensionMenguada):
            entidades.proyectar_entidades(cruz_roja)

    def test_la_proyeccion_publica_los_recuentos_conservados(self, cruz_roja):
        """La sangría lenta (m-5) se ve en el reparto aunque sea legal: la
        cifra sale en cada pasada con su denominador."""
        entidades.proyectar_entidades(cruz_roja)
        resultado = entidades.proyectar_entidades(cruz_roja)
        cuota = resultado.cuota_recuentos_conservados
        assert cuota.numerador == cuota.denominador == _suma_veces(cruz_roja)
        assert cuota.porcentaje == 100.0
        assert cuota.poblacion.strip()


class TestUnHundimientoDeUnaSolaEntidadNoEsInvisible:
    """La otra mitad de C-1: una catástrofe concentrada en **una entidad**
    -- que es lo único que importa para un ranking de entidades, que es para
    lo que existe esta dimensión -- es pequeña vista desde la tabla entera.

    **Por qué se avisa y se publica en vez de rechazar, y está medido.**
    Sobre `organizaciones_2025-11-20.json`, **2.068 de las 2.238 entidades
    (92,4 %) tienen una sola concesión**. Un rechazo por entidad al 80 %
    haría que retirar **un solo** registro de cualquiera de esas 2.068
    tumbara la proyección entera, y sin bandera para saltárselo la dimensión
    quedaría irreconstruible -- el mismo daño que C-2. Así que el
    hundimiento por entidad se cuenta, se publica con su denominador y se
    avisa; la guarda que **rechaza** sigue siendo la global, ahora sobre
    recuentos."""

    def _entidad_pequena_que_se_hunde(self, conn):
        base = _concesiones(F_UTE)[0]
        filas = [
            _fila(
                base,
                i,
                nif_beneficiario="B55555555",
                beneficiario_raw="B55555555 ENTIDAD QUE SE HUNDE",
                id_persona=base.id_persona + 55_000_000,
            )
            for i in range(10)
        ]
        _sembrar(conn, filas)
        return filas

    def test_se_avisa_se_cuenta_y_se_publica(self, cruz_roja):
        filas = self._entidad_pequena_que_se_hunde(cruz_roja)
        entidades.proyectar_entidades(cruz_roja)
        assert _enterrar(cruz_roja, [f.id for f in filas[:9]]) == 9

        with pytest.warns(entidades.EntidadHundida) as avisos:
            resultado = entidades.proyectar_entidades(cruz_roja)

        assert resultado.entidades_hundidas == 1
        peor = resultado.peor_hundimiento
        assert (peor.numerador, peor.denominador) == (1, 10)
        assert "B55555555" in peor.poblacion
        assert "B55555555" in " ".join(str(a.message) for a in avisos)
        # **Dónde dice el aviso que pasó**, no sólo qué dice. `stacklevel`
        # se subió a 3 al sacar el `warn` a `_avisar_de_hundidas`, y nada
        # lo sostenía: el siguiente reparto que añada un marco haría que el
        # aviso culpase a `entidades.py` en vez de a quien lo llamó, con
        # este `pytest.warns` igual de verde. `pruebas.md`: se muta la
        # frase que lee el operador, no sólo el número que lleva dentro.
        assert avisos[0].filename == __file__

    def test_la_guarda_global_no_podia_verlo(self, cruz_roja):
        """El control que hace falsificable al anterior: la pérdida es tan
        pequeña vista desde la tabla que la guarda global la deja pasar --
        y ésa es justamente la razón de que el hundimiento por entidad
        tenga que publicarse."""
        filas = self._entidad_pequena_que_se_hunde(cruz_roja)
        entidades.proyectar_entidades(cruz_roja)
        suma_antes = _suma_veces(cruz_roja)
        _enterrar(cruz_roja, [f.id for f in filas[:9]])
        resultado = entidades.proyectar_entidades(cruz_roja)
        conservados = resultado.cuota_recuentos_conservados
        assert conservados.porcentaje > 80.0
        assert _suma_veces(cruz_roja) == suma_antes - 9

    def test_una_pasada_sana_no_avisa_de_ningun_hundimiento(self, cruz_roja):
        """Control positivo: el aviso no puede ser incondicional."""
        entidades.proyectar_entidades(cruz_roja)
        with warnings.catch_warnings():
            warnings.simplefilter("error", entidades.EntidadHundida)
            resultado = entidades.proyectar_entidades(cruz_roja)
        assert resultado.entidades_hundidas == 0


class TestUnaPromocionContraUnaClaveOcupada:
    """**C-2 de la revisión.** `UPDATE entidad SET nif=…` cambia la clave
    generada; si `nif:X` ya existe, saltaba `entidad_pkey` con una
    `UniqueViolation` **cruda** -- fuera de `ErrorIngesta` --, después de
    haber escrito, con la transacción del llamante en
    `InFailedSqlTransaction` y sin camino de vuelta: el estado que lo
    dispara es persistente, así que la pasada siguiente abortaba igual y la
    dimensión dejaba de ser recomputable. Y «recomputable» es la única
    justificación que D1 da para que `entidad` no esté versionada."""

    def _dos_filas_que_convergen(self, conn):
        base = _concesiones(F_UTE)[0]
        con_nif = _fila(
            base,
            1,
            nif_beneficiario="U02560001",
            beneficiario_raw="U02560001 LA MISMA ENTIDAD",
            id_persona=700_000_002,
        )
        sin_nif = _fila(
            base,
            2,
            nif_beneficiario=None,
            beneficiario_raw="000001045470 LA MISMA ENTIDAD SIN NIF",
            id_persona=700_000_001,
        )
        return base, con_nif, sin_nif

    def test_no_aborta_y_la_dimension_sigue_siendo_recomputable(self, conn):
        _lastre(conn)
        base, con_nif, sin_nif = self._dos_filas_que_convergen(conn)
        _sembrar(conn, [con_nif, sin_nif])
        entidades.proyectar_entidades(conn)
        assert {"nif:U02560001", f"idp:{sin_nif.id_persona}"} <= set(_entidades(conn))

        # BDNS deja de publicar la fila vieja y publica el mismo NIF bajo el
        # idPersona que hasta ahora vivía en el cubo sin NIF.
        _enterrar(conn, [con_nif.id])
        _sembrar(
            conn,
            [
                _fila(
                    base,
                    3,
                    nif_beneficiario="U02560001",
                    beneficiario_raw="U02560001 LA MISMA ENTIDAD",
                    id_persona=sin_nif.id_persona,
                )
            ],
        )

        with pytest.warns(entidades.DerivaNifIdPersona):
            entidades.proyectar_entidades(conn)

        assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
        assert "nif:U02560001" in _entidades(conn)
        # Y la tercera pasada tampoco aborta: eso es lo que significa
        # recomputable.
        entidades.proyectar_entidades(conn)
        entidades.proyectar_entidades(conn)

    def test_ninguna_grafia_se_pierde_en_el_choque(self, conn):
        _lastre(conn)
        base, con_nif, sin_nif = self._dos_filas_que_convergen(conn)
        _sembrar(conn, [con_nif, sin_nif])
        entidades.proyectar_entidades(conn)
        antes = {n for _, n, _ in _grafias(conn)}
        _enterrar(conn, [con_nif.id])
        _sembrar(
            conn,
            [
                _fila(
                    base,
                    3,
                    nif_beneficiario="U02560001",
                    beneficiario_raw="U02560001 LA MISMA ENTIDAD",
                    id_persona=sin_nif.id_persona,
                )
            ],
        )
        with pytest.warns(entidades.DerivaNifIdPersona):
            entidades.proyectar_entidades(conn)
        assert antes <= {n for _, n, _ in _grafias(conn)}


class TestNiUnaLlamadaDeRed:
    """**M-1 de la revisión.** La guarda anterior conocía dos nombres,
    `http` y `httpx`, y un `socket().connect_ex()` de verdad dentro de
    `proyectar_entidades` dejaba la tanda en **65 passed**. `socket`, `ssl`,
    `urllib` y `urllib.parse` ya están en el grafo de importación por
    psycopg, así que mirar imports no puede bastar: hay que mirar la
    conducta."""

    def test_la_proyeccion_no_abre_ninguna_conexion(self, conn, monkeypatch):
        _sembrar(conn, _concesiones(F_UTE))
        intentos: list[str] = []

        def prohibido(nombre):
            def _(*args, **kwargs):
                intentos.append(f"{nombre}{args[1:]!r}")
                raise AssertionError(f"la proyección intentó {nombre}")

            return _

        monkeypatch.setattr(socket.socket, "connect", prohibido("socket.connect"))
        monkeypatch.setattr(socket.socket, "connect_ex", prohibido("socket.connect_ex"))
        monkeypatch.setattr(
            socket, "create_connection", prohibido("socket.create_connection")
        )
        entidades.proyectar_entidades(conn)
        assert intentos == []

    def test_la_guarda_de_red_ve_una_conexion_de_verdad(self, conn, monkeypatch):
        """Control positivo del arnés: si el parche no interceptara nada, el
        test de arriba pasaría con cualquier implementación."""
        vistos: list[str] = []
        monkeypatch.setattr(
            socket.socket,
            "connect_ex",
            lambda self, direccion: vistos.append(direccion) or 1,
        )
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect_ex(("192.0.2.1", 80))
        assert vistos == [("192.0.2.1", 80)]


class TestNoSeTocaElOtroLibro:
    """**M-2 de la revisión.** `FUENTE` prometía que la proyección de BOE
    escribiría sus grafías «sin tocar estas filas»; la inversa no se
    cumplía: esta proyección leía **todas** las grafías sin filtrar por
    `fuente`, así que toda grafía `'boe'` era para ella una grafía perdida
    -- las ponía a cero y, con suficientes, se bloqueaba a sí misma."""

    def _con_una_grafia_de_boe(self, conn, cuantas: int = 1, veces: int = 9) -> None:
        conn.execute(
            "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces) "
            "SELECT clave, 'U02560001 NOMBRE PUBLICADO EN EL BOE ' || g, 'boe', %s "
            "FROM entidad, generate_series(1, %s) AS g WHERE nif = 'U02560001'",
            (veces, cuantas),
        )

    def test_las_grafias_de_boe_no_se_ponen_a_cero(self, conn):
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        self._con_una_grafia_de_boe(conn, cuantas=5)
        antes = {t: v for t, v in _grafias(conn).items() if t[2] == "boe"}
        assert len(antes) == 5 and set(antes.values()) == {9}

        resultado = entidades.proyectar_entidades(conn)

        despues = {t: v for t, v in _grafias(conn).items() if t[2] == "boe"}
        assert despues == antes, "la proyección de BDNS tocó las grafías de BOE"
        assert resultado.grafias_retenidas_a_cero == 0

    def test_una_grafia_de_boe_no_bloquea_la_proyeccion_de_bdns(self, conn):
        """Con dos grafías de BDNS, **una sola** de BOE bastaba para que
        `DimensionMenguada` rechazara toda pasada posterior, y no hay
        bandera para saltárselo.

        Los recuentos de BOE tienen que **pesar más** que los de BDNS, o el
        test no puede fallar: con la merma ya medida sobre recuentos (C-1),
        una grafía de BOE con nueve recuentos frente a los 180 de la UTE
        quedaría por encima del umbral aunque se contara. Medido durante la
        mutación R4: con `veces=9` este test pasaba con el filtro de
        `fuente` quitado, así que no vigilaba nada."""
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        propios = _suma_veces(conn)
        self._con_una_grafia_de_boe(conn, cuantas=5, veces=propios)
        entidades.proyectar_entidades(conn)

    def test_toda_grafia_que_escribe_esta_proyeccion_es_de_su_libro(self, conn):
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        assert {f for _, _, f in _grafias(conn)} == {"bdns"}


class TestUnaGrafiaQueNoCabeEnElIndice:
    """**M-3 de la revisión.** `entidad_nombre_grano` es un btree y no
    admite una tupla de más de ~2.704 bytes; `concesion.beneficiario_raw`
    no tiene ese techo. Un nombre incompresible largo daba
    `ProgramLimitExceeded` **fuera de `ErrorIngesta`**, con la transacción
    del llamante rota -- y, como la proyección es de toda la tabla y no
    tiene ventana ni cuarentena, **toda la dimensión** dejaba de poder
    construirse mientras esa fila siguiera vigente en L1.

    El trato es el de `concesiones_versionadas.Rechazo`: *una fila inescribible es un hecho sobre
    esa fila, no sobre la ventana*. Se cuenta, se publica y se avisa."""

    def _con_un_nombre_largo(self, conn, nombre: str):
        base = _concesiones(F_UTE)[0]
        fila = _fila(
            base,
            7,
            nif_beneficiario="B77777777",
            beneficiario_raw=nombre,
            id_persona=base.id_persona + 77_000_000,
        )
        corta = _fila(
            base,
            8,
            nif_beneficiario="B77777777",
            beneficiario_raw="B77777777 NOMBRE CORTO",
            id_persona=base.id_persona + 77_000_000,
        )
        _sembrar(conn, [fila, corta])
        return fila, corta

    def test_una_grafia_inretenible_no_tumba_la_dimension(self, conn):
        _sembrar(conn, _concesiones(F_UTE))
        largo, corta = self._con_un_nombre_largo(conn, "B77777777 " + _ruido(6000))

        with pytest.warns(entidades.GrafiaInretenible):
            resultado = entidades.proyectar_entidades(conn)

        assert resultado.grafias_inretenibles == 1
        assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
        grafias = _grafia_de(conn, "nif:B77777777")
        assert corta.beneficiario_raw in grafias
        assert largo.beneficiario_raw not in grafias
        # La entidad existe: no se pierde el dinero de sus concesiones.
        assert "nif:B77777777" in _entidades(conn)

    def test_una_grafia_larga_pero_comprimible_si_se_retiene(self, conn):
        """**La criba no es un tope de bytes inventado: decide la base.**
        4.000 caracteres repetitivos caben en el índice -- PostgreSQL
        comprime antes de medir la tupla -- y 6.000 de ruido no. Un tope
        estático habría tirado esta grafía, y perder una grafía que la base
        sí puede guardar es lo único que esta tabla no puede permitirse."""
        _sembrar(conn, _concesiones(F_UTE))
        largo, _corta = self._con_un_nombre_largo(conn, "B77777777 " + "A" * 4000)
        with warnings.catch_warnings():
            warnings.simplefilter("error", entidades.GrafiaInretenible)
            resultado = entidades.proyectar_entidades(conn)
        assert resultado.grafias_inretenibles == 0
        assert largo.beneficiario_raw in _grafia_de(conn, "nif:B77777777")

    def test_una_entidad_sin_ninguna_grafia_retenible_es_error_de_ingesta(self, conn):
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        antes = _grafias(conn)
        base = _concesiones(F_UTE)[0]
        _sembrar(
            conn,
            [
                _fila(
                    base,
                    9,
                    nif_beneficiario="B99999999",
                    beneficiario_raw="B99999999 " + _ruido(6000),
                    id_persona=base.id_persona + 99_000_000,
                )
            ],
        )
        with pytest.warns(entidades.GrafiaInretenible):
            with pytest.raises(entidades.EntidadSinGrafiaRetenible) as excinfo:
                entidades.proyectar_entidades(conn)
        assert "B99999999" in str(excinfo.value)
        # Antes de escribir nada: la dimensión queda como estaba y la
        # transacción del llamante sigue viva.
        assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
        assert _grafias(conn) == antes

    def test_es_un_error_de_ingesta(self):
        assert issubclass(entidades.EntidadSinGrafiaRetenible, ErrorIngesta)

    def test_el_camino_normal_no_criba_nada(self, conn):
        """Control positivo: la criba sólo mira las grafías que **pueden**
        no caber, así que una población normal no paga nada por ella. El
        `beneficiario_raw` más largo de las tres fixturas son 136 bytes."""
        _sembrar(conn, _concesiones(F_DIA_SIN_NIF))
        with warnings.catch_warnings():
            warnings.simplefilter("error", entidades.GrafiaInretenible)
            resultado = entidades.proyectar_entidades(conn)
        assert resultado.grafias_inretenibles == 0


class TestLosNombresDePoblacionDicenLaVerdad:
    """**M-5 de la revisión.** `Cuota` obliga a llevar el nombre de la
    población, y los dos tests que lo vigilaban afirmaban `isinstance(str)`
    y `.strip()`. Sustituyendo `POBLACION_CONCESIONES` por exactamente el
    denominador equivocado del incidente que la restricción 6 existe para
    impedir -- *«registros recibidos de la API el día entero»* -- la tanda
    seguía en verde.

    Por eso el texto se fija **literalmente**, igual que
    `tests/dominio/test_mascara.py` fija el patrón de la CHECK contra la constante:
    una afirmación sobre el contenido de una cadena no se puede comprobar
    de otra manera."""

    def test_la_poblacion_de_registros_niega_la_confusion_del_84_2(self):
        assert entidades.POBLACION_CONCESIONES == (
            "concesiones vigentes de BDNS (concesion WHERE valid_to IS NULL), "
            "no registros recibidos de la API"
        )

    def test_la_poblacion_del_dinero_nombra_la_columna_autoritativa(self):
        assert entidades.POBLACION_DINERO == (
            "ayuda_equivalente de las concesiones vigentes de BDNS "
            "(concesion WHERE valid_to IS NULL); ayuda_equivalente y no importe, "
            "que para instrumentos de GARANTÍA sobrestima hasta 16,7x"
        )

    def test_la_poblacion_de_entidades_dice_que_son_todas(self):
        assert entidades.POBLACION_ENTIDADES == (
            "filas de la dimensión entidad (todas las procedencias)"
        )

    def test_la_poblacion_de_utes_nombra_su_denominador(self):
        assert entidades.POBLACION_ENTIDADES_CON_NIF == (
            "entidades de la dimensión con NIF (entidad WHERE nif IS NOT NULL)"
        )

    def test_cada_cuota_lleva_la_poblacion_de_su_denominador(self, dia_sin_nif):
        """Y la mitad que un test de texto no puede dar: que el nombre
        corresponda a la consulta. Cada denominador se comprueba contra la
        población que su nombre dice contar."""
        with dia_sin_nif.cursor() as cur:
            cur.execute("SELECT count(*) FROM concesion WHERE valid_to IS NULL")
            (concesiones,) = cur.fetchone()
        entidades.proyectar_entidades(dia_sin_nif)
        with dia_sin_nif.cursor() as cur:
            cur.execute("SELECT count(*), count(*) FILTER (WHERE nif IS NOT NULL) FROM entidad")
            todas, con_nif = cur.fetchone()

        assert entidades.cuota_de_no_atribuidos(dia_sin_nif).denominador == concesiones
        assert (
            entidades.cuota_de_nif_sin_forma_juridica(dia_sin_nif).denominador == todas
        )
        assert entidades.cuota_de_utes(dia_sin_nif).denominador == con_nif


class TestLaCuotaDeUtes:
    """**m-6 de la revisión.** `es_ute` marca `true` a un identificador
    extranjero con forma de CIF español (`U1234567A`), confirmado y
    predicho por la revisión de la tarea 2. No hay guarda posible -- separar
    «CIF español» de «cadena con forma de CIF español» exige un dato que el
    proyecto no tiene --, así que se aplica el remedio que el propietario ya
    eligió para el caso gemelo en O1.3: **una cifra contada y publicada con
    su denominador**, en vez de un booleano afirmativo sin población."""

    def test_la_cuota_cuenta_las_utes_sobre_las_entidades_con_nif(self, dia_sin_nif):
        entidades.proyectar_entidades(dia_sin_nif)
        cuota = entidades.cuota_de_utes(dia_sin_nif)
        assert cuota.numerador == _cargar(F_DIA_SIN_NIF)["utes"]
        assert cuota.numerador > 0
        assert cuota.denominador == sum(
            1 for e in _entidades(dia_sin_nif).values() if e["nif"] is not None
        )

    def test_el_denominador_excluye_el_cubo_sin_nif(self, dia_sin_nif):
        """Sin NIF no hay forma jurídica que mirar, así que `es_ute` es
        NULL: meter esas filas en el denominador mezclaría «se sabe que no
        lo es» con «no hay dato», que es justo lo que `0008` razona al
        elegir NULL en vez de `false`."""
        entidades.proyectar_entidades(dia_sin_nif)
        cuota = entidades.cuota_de_utes(dia_sin_nif)
        assert cuota.denominador < len(_entidades(dia_sin_nif))

    def test_un_identificador_extranjero_con_forma_de_cif_entra_en_la_cuota(self, conn):
        """El caso de m-6, declarado sintético: se cuenta como UTE porque
        no hay manera de saber que no lo es, y la cuota es lo que hace
        visible esa incertidumbre."""
        base = _concesiones(F_UTE)[0]
        _sembrar(
            conn,
            [
                _fila(
                    base,
                    11,
                    nif_beneficiario="U1234567A",
                    beneficiario_raw="U1234567A SOCIETE ETRANGERE SARL",
                    id_persona=base.id_persona + 11_000_000,
                )
            ],
        )
        entidades.proyectar_entidades(conn)
        assert _entidades(conn)["nif:U1234567A"]["es_ute"] is True
        assert entidades.cuota_de_utes(conn).numerador == 1


class TestElCuboSePegaAlNifMenor:
    """**m-2 de la revisión.** `DerivaNifIdPersona` documenta *«la del NIF
    menor en orden de puntos de código»*, y cambiar `min` por `max` dejaba
    la tanda en verde. Es la regla que decide a qué entidad se cuelga el
    dinero de una fila sin NIF cuando su `idPersona` tiene varios."""

    def test_la_fila_sin_nif_se_cuelga_del_nif_menor(self, conn):
        base = _concesiones(F_UTE)[0]
        id_persona = base.id_persona + 33_000_000
        filas = [
            _fila(
                base,
                20 + i,
                nif_beneficiario=nif,
                beneficiario_raw=f"{nif} ENTIDAD DE PRUEBA",
                id_persona=id_persona,
            )
            for i, nif in enumerate(["B00000009", "B00000001"])
        ]
        filas.append(
            _fila(
                base,
                22,
                nif_beneficiario=None,
                beneficiario_raw="000001045470 LA MISMA SIN NIF",
                id_persona=id_persona,
            )
        )
        _sembrar(conn, filas)
        with pytest.warns(entidades.DerivaNifIdPersona):
            entidades.proyectar_entidades(conn)
        assert "000001045470 LA MISMA SIN NIF" in _grafia_de(conn, "nif:B00000001")
        assert "000001045470 LA MISMA SIN NIF" not in _grafia_de(conn, "nif:B00000009")


class TestLoQueLosControlesPositivosEncontraron:
    """Cuatro mutaciones **esperando verde**, y tres de las cuatro fueron
    hallazgos. Es la clase que el brief nombra como la que encuentra lo que
    uno no va a ver, y esta ronda lo confirma otra vez."""

    def test_el_peor_hundimiento_se_desempata_de_forma_determinista(self):
        """**PC2.** Quitarle el desempate por clave a `_peor_hundimiento`
        dejaba los 94 tests en verde: la cifra publicada como «la mayor
        caída» podía cambiar entre dos ejecuciones sobre los mismos datos
        según el orden de iteración del diccionario. Es el mismo defecto que
        `nombre_preferido` ya tuvo, en la otra cifra que esta proyección
        publica -- y la dimensión sólo se justifica por ser recomputable."""
        antes = {"nif:B00000002": 10, "nif:B00000001": 10}
        despues = {"nif:B00000002": 1, "nif:B00000001": 1}
        primero = entidades._peor_hundimiento(antes, despues)
        segundo = entidades._peor_hundimiento(
            {k: antes[k] for k in reversed(list(antes))},
            {k: despues[k] for k in reversed(list(despues))},
        )
        assert primero == segundo
        assert "nif:B00000001" in primero.poblacion

    def test_sin_grafias_previas_el_peor_hundimiento_no_finge_una_cifra(self):
        cuota = entidades._peor_hundimiento({}, {})
        assert (cuota.numerador, cuota.denominador) == (0, 0)
        assert cuota.porcentaje is None

    def test_el_camino_normal_no_crea_ninguna_tabla_temporal(
        self, conn, monkeypatch
    ):
        """**PC3.** Crear la tabla temporal de la criba
        incondicionalmente dejaba los 94 tests en verde: nada vigilaba que
        una población normal no pagara por una criba que no necesita.
        Medido de paso en PC1: con el umbral bajado a 1 byte -- es decir,
        preguntando por todas las grafías -- la tanda pasa de 27 s a 47 s y
        sigue verde, así que el coste existe y era invisible."""
        sentencias: list[str] = []
        original = psycopg.Cursor.execute

        def espiar(cur, query, params=None, **kwargs):
            sentencias.append(query if isinstance(query, str) else query.as_string(cur))
            return original(cur, query, params, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", espiar)
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        creaciones = [s for s in sentencias if s.lstrip().upper().startswith("CREATE")]
        assert creaciones == []
        assert sentencias, "el espía no vio nada: la aserción de arriba sería vacía"

    def test_los_recuentos_conservados_bajan_cuando_se_pierde_algo(self, cruz_roja):
        """**PC4.** Publicar siempre `anteriores/anteriores` -- es decir, un
        100 % perpetuo -- dejaba los 94 tests en verde. La cifra que hace
        visible la sangría lenta (m-5) no estaba fijada sobre ninguna pasada
        con pérdida."""
        entidades.proyectar_entidades(cruz_roja)
        con_recuento = _suma_veces(cruz_roja)
        with cruz_roja.cursor() as cur:
            cur.execute(
                "SELECT id FROM concesion WHERE valid_to IS NULL LIMIT 100"
            )
            ids = [f[0] for f in cur.fetchall()]
        assert _enterrar(cruz_roja, ids) == 100

        resultado = entidades.proyectar_entidades(cruz_roja)
        cuota = resultado.cuota_recuentos_conservados
        assert cuota.denominador == con_recuento
        assert cuota.numerador == con_recuento - 100
        assert cuota.porcentaje < 100.0


# =============================================================================
# Revisión de rama, eje de costuras — lo que vive entre dos módulos
# =============================================================================


def _otra_conexion(conn, dsn_contenedor):
    """Una segunda conexión a la MISMA base que `conn`.

    Hace falta para reproducir las costuras de concurrencia: bajo
    `READ COMMITTED` -- que es donde deja `conectar()` -- una escritura
    confirmada desde otra conexión es visible para la siguiente sentencia
    de ésta, y eso es justo lo que M-1 y M-7 miden."""
    partes = urlsplit(dsn_contenedor)
    return psycopg.connect(urlunsplit(partes._replace(path=f"/{conn.info.dbname}")))


class TestUnIdPersonaNoPositivo:
    """**C-1 de la revisión de costuras**, y la defensa va en tres sitios
    porque el defecto era precisamente que estaba en uno solo.

    `0008` impone `entidad_id_persona_positivo` y construye su clave
    primaria generada sobre `id_persona`; `0007` no imponía nada
    equivalente, así que `parsear` aceptaba `idPersona: 0`, el espejo de
    `concesiones_versionadas` devolvía `None`, la fila se escribía y **la
    ventana informaba
    éxito**. El daño salía en la siguiente recomputación: `CheckViolation`
    cruda, fuera de `ErrorIngesta`, transacción rota -- y **permanente**,
    porque el estado vive en L1 y esta proyección es de toda la tabla.

    Dónde va cada capa y por qué:

    1. **`0007`**, `concesion_id_persona_positivo`. Es el sitio del defecto:
       una restricción de la unidad 5 se apoyaba en una invariante que la
       unidad 4 no ofrecía. Arreglarlo sólo en el parser o sólo aquí lo
       habría dejado en convención -- el mismo patrón que la revisión
       señala aparte para `nif_beneficiario`. Se puede editar porque `0007`
       no está aplicada en ninguna base, el mismo caso y el mismo trato que
       `0008` documenta para sí misma.
    2. **`concesiones_versionadas._revisar_escribible`**, quinta comprobación, espejo exacto de
       esa CHECK: la fila va a `cuarentena` y la ventana sigue. Una fila
       inescribible es un hecho sobre esa fila, no sobre la ventana.
    3. **`entidades`**, `IdPersonaNoPositivo`: para las filas que ya
       estuvieran escritas antes de que existieran las dos anteriores. Sigue
       siendo permanente hasta que alguien arregle el dato, pero es
       **nombrado, dentro de `ErrorIngesta`, antes de escribir y con la
       transacción viva**.
    """

    def test_la_dimension_lo_rechaza_con_nombre_y_sin_escribir(self, conn):
        concesiones = _concesiones(F_UTE)
        _sembrar(conn, concesiones)
        entidades.proyectar_entidades(conn)
        antes = _entidades(conn)
        # Se escribe saltándose el espejo, que es la única forma de simular
        # una fila anterior a la guarda de `0007`.
        conn.execute(
            "ALTER TABLE concesion DROP CONSTRAINT concesion_id_persona_positivo"
        )
        base = concesiones[0]
        _sembrar(conn, [_fila(base, 80, id_persona=0)])

        with pytest.raises(entidades.IdPersonaNoPositivo) as excinfo:
            entidades.proyectar_entidades(conn)

        assert "id_persona" in str(excinfo.value)
        assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
        assert _entidades(conn) == antes

    def test_es_un_error_de_ingesta(self):
        assert issubclass(entidades.IdPersonaNoPositivo, ErrorIngesta)

    @pytest.mark.parametrize("valor", [0, -1])
    def test_el_esquema_de_l1_tambien_lo_rechaza(self, conn, valor):
        """La capa 1. Sin ella las otras dos serían convención."""
        base = _concesiones(F_UTE)[0]
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _sembrar(conn, [_fila(base, 81, id_persona=valor)])
        assert excinfo.value.diag.constraint_name == "concesion_id_persona_positivo"
        conn.rollback()


class TestNingunIdPersonaSeReclamaDosVeces:
    """**C-2 de la revisión de costuras.** El arreglo del Crítico anterior
    abrió a su hermano: `_promociones_seguras` devolvía a la entidad del
    lote el `id_persona` almacenado **sin comprobar que otra entidad del
    mismo lote ya lo reclamaba**, y el upsert chocaba contra
    `entidad_id_persona_unico` con una `UniqueViolation` cruda y permanente
    -- contradiciendo D-5 del PLAN, que dice advertencia de deriva y no
    aborto.

    Esta clase prueba **la invariante y no el síntoma**: ningún
    `id_persona` se reclama dos veces en un lote, sea cual sea el camino
    por el que se asignó. Un test del síntoma (el `UniqueViolation` de un
    escenario concreto) se pone verde en cuanto alguien tapa ese escenario;
    éste se pone rojo con cualquier forma de romperla."""

    def _resolver(self, agregado, almacenadas):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return entidades._resolver(agregado, almacenadas)

    @staticmethod
    def _duplicados(resueltas) -> list[int]:
        vistos: dict[int, list[str]] = {}
        for clave, entidad in resueltas.items():
            if entidad.id_persona is not None:
                vistos.setdefault(entidad.id_persona, []).append(clave)
        return [idp for idp, claves in vistos.items() if len(claves) > 1]

    @pytest.mark.parametrize(
        "agregado, almacenadas",
        [
            # (a) la deriva cruzada que reprodujo la revisión: B00000001 se
            # republica bajo P2 mientras P1 aparece bajo B00000009.
            (
                [
                    ("B00000001", 2, "B00000001 UNO", 1, Decimal(1)),
                    ("B00000009", 1, "B00000009 NUEVE", 1, Decimal(1)),
                ],
                {
                    "nif:B00000001": ("B00000001", 1),
                    "idp:2": (None, 2),
                },
            ),
            # (b) un idPersona con dos NIF en el mismo lote.
            (
                [
                    ("B00000001", 7, "B00000001 UNO", 1, Decimal(1)),
                    ("B00000002", 7, "B00000002 DOS", 1, Decimal(1)),
                ],
                {},
            ),
            # (c) un NIF con dos idPersona en el mismo lote.
            (
                [
                    ("B00000001", 8, "B00000001 UNO", 1, Decimal(1)),
                    ("B00000001", 9, "B00000001 UNO BIS", 1, Decimal(1)),
                ],
                {},
            ),
            # (d) el cubo sin NIF y una entidad con NIF disputándose el
            # mismo idPersona por la vía de la promoción bloqueada.
            (
                [
                    ("B00000001", 5, "B00000001 UNO", 1, Decimal(1)),
                    (None, 4, "000001045470 SIN NIF", 1, Decimal(1)),
                ],
                {"nif:B00000001": ("B00000001", 4), "idp:4": (None, 4)},
            ),
        ],
    )
    def test_la_invariante_se_sostiene(self, agregado, almacenadas):
        resueltas, _promociones = self._resolver(agregado, almacenadas)
        assert self._duplicados(resueltas) == []

    def test_el_prefijo_del_cubo_ordena_antes_que_el_del_nif(self):
        """El hecho del que depende que una entidad `idp:N` nunca ceda su
        `id_persona`: `'idp:' < 'nif:'`, así que el desempate genérico por
        orden de puntos de código ya la protege y no hace falta ninguna
        excepción escrita aparte.

        Se fija **el hecho** y no la excepción porque la excepción era
        código muerto -- una mutación que la borraba dejaba la tanda entera
        en verde. Lo que sí se rompería de verdad es que alguien cambiara
        uno de los dos prefijos de `0008`, y eso rompe aquí."""
        generada = Path("migraciones/0008_entidades.sql").read_text(
            encoding="utf-8"
        )
        assert "'nif:' || nif" in generada
        assert "'idp:' || id_persona" in generada
        assert "idp:" < "nif:"

    def test_una_entidad_idp_nunca_pierde_su_id_persona(self):
        """El desempate no puede quitarle el `id_persona` a una entidad
        `idp:N`: es parte de su clave generada, y sin él la fila no sería
        escribible.

        **Se prueba como unidad porque ningún dato puede alcanzarlo hoy**,
        y eso hay que decirlo en vez de fabricar un escenario que finja que
        sí. Para que `idp:N` exista en un lote, `N` no puede tener NIF ni en
        el lote ni almacenado; y la única vía por la que otra entidad
        reclamaría `N` es `_promociones_seguras`, que sólo devuelve un
        `id_persona` **almacenado en una fila con NIF** -- y esa fila haría
        que `N` sí tuviera NIF almacenado, así que la rama `idp:N` no se
        habría creado. La regla vive porque la invariante es genérica y
        corre siempre; una rama que ningún test toca es indistinguible de
        una que no funciona."""
        con_nif = entidades._Entidad("nif:B00000001", "B00000001")
        con_nif.id_persona = 4
        cubo = entidades._Entidad("idp:4", None)
        cubo.id_persona = 4
        resueltas = {"idp:4": cubo, "nif:B00000001": con_nif}
        with pytest.warns(entidades.DerivaNifIdPersona):
            entidades._un_solo_dueno_por_id_persona(resueltas)
        assert resueltas["idp:4"].id_persona == 4
        assert resueltas["nif:B00000001"].id_persona is None

    def test_la_deriva_cruzada_no_aborta_y_sigue_siendo_recomputable(self, conn):
        """El escenario de la revisión, de punta a punta."""
        _lastre(conn)
        base = _concesiones(F_UTE)[0]
        p1, p2 = base.id_persona + 81_000_000, base.id_persona + 82_000_000
        primero = _fila(
            base, 90, nif_beneficiario="B00000001",
            beneficiario_raw="B00000001 PRIMERA", id_persona=p1,
        )
        cubo = _fila(
            base, 91, nif_beneficiario=None,
            beneficiario_raw="000001045470 EL CUBO", id_persona=p2,
        )
        _sembrar(conn, [primero, cubo])
        entidades.proyectar_entidades(conn)

        _enterrar(conn, [primero.id, cubo.id])
        _sembrar(
            conn,
            [
                _fila(base, 92, nif_beneficiario="B00000001",
                      beneficiario_raw="B00000001 PRIMERA", id_persona=p2),
                _fila(base, 93, nif_beneficiario="B00000009",
                      beneficiario_raw="B00000009 NUEVE", id_persona=p1),
            ],
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            entidades.proyectar_entidades(conn)
            assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
            # Y la siguiente tampoco aborta: eso es recomputable.
            entidades.proyectar_entidades(conn)


class TestElRepartoDescribeUnSoloInstante:
    """**M-1 de la revisión de costuras.** `conectar()` no fija aislamiento,
    así que la conexión está en `READ COMMITTED` y cada sentencia toma su
    propia instantánea. Con las cifras repartidas entre cuatro lecturas de
    `concesion`, un mismo `ResultadoEntidades` publicaba
    `concesiones_vigentes=8` junto a `cuota_no_atribuidos=41/48`: seis
    cifras de las que no hubo ningún instante en que todas fueran ciertas a
    la vez, **y la pasada devolvía éxito**.

    Ahora las tres cifras sobre `concesion` salen del mismo agregado, que
    es una sola sentencia."""

    def test_una_escritura_concurrente_no_parte_el_reparto(
        self, conn, dsn_contenedor, monkeypatch
    ):
        _sembrar(conn, _concesiones(F_UTE))
        conn.commit()
        otra = _otra_conexion(conn, dsn_contenedor)
        original = entidades._agregado_de_l1

        def agregado_y_despues_una_escritura(c):
            filas = original(c)
            # Exactamente la carrera: otra conexión confirma DESPUÉS de que
            # la proyección haya leído su agregado.
            base = _concesiones(F_UTE)[0]
            marcadores = ", ".join(f"%({col})s" for col in _COLUMNAS)
            with otra.cursor() as cur:
                cur.executemany(
                    f"INSERT INTO concesion ({', '.join(_COLUMNAS)}) "
                    f"VALUES ({marcadores})",
                    [
                        {
                            **_fila(
                                base, 700 + i, nif_beneficiario=None,
                                beneficiario_raw=f"000001045470 INTRUSA {i}",
                                id_persona=base.id_persona + 700_000 + i,
                            )._asdict(),
                            "source_url": SOURCE_URL,
                            "parser_version": PARSER_VERSION,
                        }
                        for i in range(40)
                    ],
                )
            otra.commit()
            return filas

        monkeypatch.setattr(
            entidades, "_agregado_de_l1", agregado_y_despues_una_escritura
        )
        try:
            resultado = entidades.proyectar_entidades(conn)
        finally:
            otra.close()

        # Las tres cifras del reparto que hablan de `concesion` tienen que
        # ser las de UN estado, y la dimensión escrita tiene que cuadrar con
        # su propio denominador.
        assert resultado.concesiones_vigentes == resultado.cuota_no_atribuidos.denominador
        assert resultado.cuota_no_atribuidos.numerador == 0
        assert sum(_grafias(conn).values()) == resultado.concesiones_vigentes

    def test_sin_carrera_las_cifras_siguen_cuadrando(self, dia_sin_nif):
        """Control positivo: la identidad que el test de arriba afirma no
        puede cumplirse por casualidad sobre una población sin registros
        sin NIF."""
        resultado = entidades.proyectar_entidades(dia_sin_nif)
        assert resultado.concesiones_vigentes == resultado.cuota_no_atribuidos.denominador
        assert resultado.cuota_no_atribuidos.numerador > 0
        assert sum(_grafias(dia_sin_nif).values()) == resultado.concesiones_vigentes


class TestDosProyeccionesNoSePisan:
    """**M-7 de la revisión de costuras.** Medido sin candado: dos
    proyecciones concurrentes escriben las dos, sin error y sin bloqueo
    -- bajo `READ COMMITTED` no hay fallo de serialización --, y gana la
    última con una lectura anterior a la escritura de la otra."""

    def test_la_proyeccion_toma_un_candado_de_transaccion(
        self, conn, dsn_contenedor
    ):
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        otra = _otra_conexion(conn, dsn_contenedor)
        try:
            with otra.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_xact_lock(%s)",
                    (entidades.CLAVE_DE_CANDADO,),
                )
                (libre,) = cur.fetchone()
            assert libre is False, "otra proyección podría entrar a la vez"
        finally:
            otra.rollback()
            otra.close()

    def test_el_candado_se_suelta_al_deshacer(self, conn, dsn_contenedor):
        """Control positivo: un candado que no se soltara sería peor que no
        tenerlo. Es de transacción, así que el `rollback` del llamante lo
        libera -- incluido el camino en el que la proyección lanza."""
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        conn.rollback()
        otra = _otra_conexion(conn, dsn_contenedor)
        try:
            with otra.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_xact_lock(%s)",
                    (entidades.CLAVE_DE_CANDADO,),
                )
                (libre,) = cur.fetchone()
            assert libre is True
        finally:
            otra.rollback()
            otra.close()


class TestLaFronteraDeErrores:
    """**M-6 de la revisión de costuras.** El inventario decía que había un
    solo `try/except` en 1.353 líneas y cinco caminos que escapaban de
    `ErrorIngesta`, cuatro de ellos permanentes. Tres se cierran en su
    origen (C-1, C-2 y la criba); el tramo de escritura entero se
    reetiqueta."""

    def test_un_fallo_al_escribir_llega_como_error_de_ingesta(
        self, conn, monkeypatch
    ):
        _sembrar(conn, _concesiones(F_UTE))
        # La entidad se escribe y sus grafías no: `nombre_preferido` deja de
        # ser una grafía observada, que es exactamente el camino que
        # `_forzar_la_restriccion_diferida` existe para adelantar.
        monkeypatch.setattr(entidades, "_upsert_grafias", lambda conn, ents: None)
        with pytest.raises(entidades.DimensionIncoherente) as excinfo:
            entidades.proyectar_entidades(conn)
        assert "entidad_nombre_preferido_observado" in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, psycopg.errors.ForeignKeyViolation)

    def test_es_un_error_de_ingesta(self):
        assert issubclass(entidades.DimensionIncoherente, ErrorIngesta)

    def test_una_pasada_sana_no_reetiqueta_nada(self, conn):
        """Control positivo: el envoltorio no puede tragarse una pasada
        normal ni convertir un éxito en un error."""
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        assert _entidades(conn)


class TestLaDimensionSePuedeDatar:
    """**M-5 de la revisión de costuras.** La dimensión no llevaba ninguna
    marca de tiempo y ningún camino de la unidad 4 la recomputa, así que un
    ranking leído de `veces` podía estar a diez barridos del `concesion`
    que dice resumir y **nada permitía saberlo**."""

    def _marcas(self, conn) -> set:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT proyectada_en FROM entidad")
            return {f[0] for f in cur.fetchall()}

    def test_todas_las_filas_de_una_pasada_comparten_la_marca(self, dia_sin_nif):
        entidades.proyectar_entidades(dia_sin_nif)
        assert len(self._marcas(dia_sin_nif)) == 1

    def test_la_marca_se_mueve_en_cada_recomputacion(self, conn):
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        conn.commit()
        (primera,) = self._marcas(conn)
        entidades.proyectar_entidades(conn)
        (segunda,) = self._marcas(conn)
        assert segunda > primera, (
            "la marca contesta «¿de cuándo es este resumen?», no «¿cuándo "
            "cambió»: tiene que moverse aunque los valores no cambien"
        )


class TestCosturasMenores:
    def test_las_entidades_del_otro_libro_no_cuentan_como_retenidas(self, conn):
        """**m-8.** `entidad` no lleva `fuente` -- y con razón, es lo único
        que une los dos libros --, así que `previas` incluía entidades que
        sólo existen en BOE y cada proyección de BDNS las contaba como
        retenidas. Ahora «retenida» se mide sobre las entidades que **este
        libro** conocía."""
        _sembrar(conn, _concesiones(F_UTE))
        entidades.proyectar_entidades(conn)
        conn.execute(
            "INSERT INTO entidad (nif, id_persona, nombre_preferido, "
            "                     nombre_preferido_fuente) "
            "VALUES ('B44444444', 444444, 'B44444444 SOLO EN EL BOE', 'boe')"
        )
        conn.execute(
            "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces) "
            "VALUES ('nif:B44444444', 'B44444444 SOLO EN EL BOE', 'boe', 3)"
        )
        resultado = entidades.proyectar_entidades(conn)
        assert resultado.entidades_retenidas == 0
        assert "nif:B44444444" in _entidades(conn)

    def test_los_dos_literales_del_libro_de_bdns_son_el_mismo(self):
        """**m-4 de costuras.** `entidades.FUENTE` y `paginas_redactadas.FUENTE_BDNS` son la
        misma verdad escrita dos veces. Atarlos por import metería
        `paginas_redactadas` --
        y con él la ingesta entera -- en el grafo de la proyección, así que
        se atan desde el test, que es el único sitio que puede importar los
        dos sin coste."""
        from boe_agent.db import paginas_redactadas

        assert entidades.FUENTE == paginas_redactadas.FUENTE_BDNS


class TestLoQueLosControlesPositivosDeCosturasEncontraron:
    """Tres mutaciones esperando verde; dos fueron hallazgos y la tercera
    salió inválida y hubo que rehacerla."""

    def test_la_clave_del_candado_esta_fijada(self):
        """**PC5.** Cambiarle el valor a `CLAVE_DE_CANDADO` dejaba los 124
        tests en verde, y el valor **importa**: un candado consultivo sólo
        sirve si todos los procesos piden el mismo número. Dos despliegues
        con claves distintas se creerían protegidos y proyectarían a la vez,
        que es exactamente lo que M-7 existe para impedir. El test del
        candado usa la constante, así que le sigue a donde vaya; esto la
        clava.

        No es un hash del nombre del módulo a propósito: `hash()` de Python
        depende de `PYTHONHASHSEED`, así que dos procesos podrían calcular
        números distintos del mismo nombre."""
        assert entidades.CLAVE_DE_CANDADO == 50_008_0001

    def test_un_error_que_no_es_de_la_base_no_se_disfraza_de_incoherencia(
        self, conn, monkeypatch
    ):
        """**PC6.** Ensanchar `except psycopg.Error` a `except Exception`
        dejaba los 124 tests en verde, y eso convierte cualquier bug de
        programación del tramo de escritura -- un `TypeError`, un
        `AttributeError` -- en un `DimensionIncoherente` que nombra una
        restricción inexistente. Es la peor clase de diagnóstico: manda al
        siguiente a buscar en el esquema un fallo que está en el código.

        La frontera de errores existe para nombrar **condiciones de
        ingesta**, no para tragarse bugs. Ésta es la misma dirección que
        `concesiones_versionadas` toma con los `NOT NULL`: lo que no está
    clasificado sube en
        crudo."""

        def revienta(*_args, **_kwargs):
            raise RuntimeError("un bug del tramo de escritura")

        _sembrar(conn, _concesiones(F_UTE))
        monkeypatch.setattr(entidades, "_upsert_grafias", revienta)
        with pytest.raises(RuntimeError, match="bug del tramo"):
            entidades.proyectar_entidades(conn)


class TestElEslabonDelMedioDelNif:
    """**M-4 de la revisión de costuras.** `entidad.nif` exige una de las
    tres formas publicadas (`entidad_nif_es_una_forma_publicada`, atada
    carácter a carácter a `boe_agent.dominio.nif`);
    `concesion.nif_beneficiario` no exige ninguna. Lo único que hace verdad la forma es el parser, y ese
    eslabón no estaba fijado por nada.

    **Lo que este test da y lo que no.** Da la propiedad sobre las
    poblaciones reales que el proyecto posee: todo `nif_beneficiario` que
    sale del parser sobre las tres fixturas tiene una forma publicada. No da
    la garantía general -- para eso haría falta una CHECK en `0007`, y esta
    ronda decidió no ponerla: a diferencia de C-1, **no hay hoy ningún
    camino de código que la viole** (la revisión lo comprobó, y
    `TestConcesionesImportaExtraerNif` ata la importación por identidad de
    objeto), y el radio de una CHECK nueva sobre esa columna alcanza a todo
    test que inserte un NIF sintético. Queda nombrado en el informe como
    residuo, no tapado."""

    @pytest.mark.parametrize("fixtura", [F_CRUZ_ROJA, F_UTE, F_DIA_SIN_NIF])
    def test_todo_nif_del_parser_tiene_forma_publicada(self, fixtura):
        from boe_agent.dominio import nif as modulo_nif

        nifs = {
            c.nif_beneficiario
            for c in _concesiones(fixtura)
            if c.nif_beneficiario is not None
        }
        assert nifs, "la población no trae ningún NIF: el test no vigilaría nada"
        sin_forma = sorted(
            n
            for n in nifs
            if not (
                modulo_nif.DNI.match(n)
                or modulo_nif.NIE.match(n)
                or modulo_nif.CIF.match(n)
            )
        )
        assert sin_forma == []


# --- tipo_entidad (unidad P1) -------------------------------------------------
#
# Spec: `docs/superpowers/specs/2026-09-22-unidad-p1-tipo-entidad-design.md`
# §3.4 y §5 (P1-C5, P1-C6). Los dos NIF sembrados son sintéticos y
# declarados: `B00000077` (prefijo de sociedad limitada -> `empresa`) y
# `N0085425G` (entidad extranjera, sin fila de prefijo -> `sin_clasificar`).

_NIF_B = "B00000077"
_NIF_N = "N0085425G"
_NIF_HUERFANO = "B00000099"


def _con_un_b_y_un_n(conn):
    base = _concesiones(F_UTE)[0]
    _sembrar(
        conn,
        [
            _fila(
                base, 77, nif_beneficiario=_NIF_B,
                beneficiario_raw=f"{_NIF_B} SOCIEDAD DE PRUEBA SL (SINTETICA)",
                id_persona=base.id_persona + 77_000_000,
                ayuda_equivalente=Decimal("1000.00"),
            ),
            _fila(
                base, 78, nif_beneficiario=_NIF_N,
                beneficiario_raw=f"{_NIF_N} ENTIDAD EXTRANJERA DE PRUEBA (SINTETICA)",
                id_persona=base.id_persona + 78_000_000,
                ayuda_equivalente=Decimal("250.50"),
            ),
        ],
    )
    return conn


def _tipo(conn, nif: str) -> str | None:
    with conn.cursor() as cur:
        cur.execute("SELECT tipo_entidad FROM entidad WHERE nif = %s", (nif,))
        fila = cur.fetchone()
    return None if fila is None else fila[0]


def _pareja_de_dinero_independiente(conn) -> tuple[Decimal, Decimal]:
    """La definición del diseño §3.3, escrita aquí a mano: INNER JOIN."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT coalesce(sum(c.ayuda_equivalente) FILTER "
            "         (WHERE e.tipo_entidad = 'sin_clasificar'), 0), "
            "       coalesce(sum(c.ayuda_equivalente), 0) "
            "  FROM concesion c JOIN entidad e ON e.nif = c.nif_beneficiario "
            " WHERE c.valid_to IS NULL"
        )
        return cur.fetchone()


class TestTipoEntidadSeEscribe:
    """P1-C5: toda fila sale con un tipo del conjunto cerrado, y la lista
    curada gana al prefijo."""

    def test_cruz_roja_es_sin_animo_lucro(self, cruz_roja):
        entidades.proyectar_entidades(cruz_roja)
        assert _tipo(cruz_roja, "Q2866001G") == "sin_animo_lucro"

    def test_ninguna_fila_nula_y_todas_en_el_conjunto(self, cruz_roja):
        _con_un_b_y_un_n(cruz_roja)
        entidades.proyectar_entidades(cruz_roja)
        with cruz_roja.cursor() as cur:
            cur.execute("SELECT count(*) FROM entidad WHERE tipo_entidad IS NULL")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT DISTINCT tipo_entidad FROM entidad")
            tipos = {f[0] for f in cur.fetchall()}
        assert tipos <= dominio_tipo_entidad.TIPOS

    def test_el_prefijo_b_es_empresa_y_el_n_sin_clasificar(self, conn):
        _con_un_b_y_un_n(conn)
        entidades.proyectar_entidades(conn)
        assert _tipo(conn, _NIF_B) == "empresa"
        assert _tipo(conn, _NIF_B) != "sin_clasificar"
        assert _tipo(conn, _NIF_N) == "sin_clasificar"
        assert _tipo(conn, _NIF_N) != "empresa"


class TestUnCambioDelMapaEsUnaPasadaYNoUnaReingesta:
    """P1-C5, la mutación de la fila: cambiar el CSV y volver a proyectar
    mueve la fila por el `DO UPDATE`, sin tocar `concesion`."""

    def test_la_segunda_pasada_mueve_la_fila(self, cruz_roja, monkeypatch, tmp_path):
        entidades.proyectar_entidades(cruz_roja)
        assert _tipo(cruz_roja, "Q2866001G") == "sin_animo_lucro"
        with cruz_roja.cursor() as cur:
            cur.execute(
                "SELECT count(*), max(version_id), max(ingested_at) "
                "FROM concesion WHERE valid_to IS NULL"
            )
            concesion_antes = cur.fetchone()

        otro = tmp_path / "excepciones.csv"
        otro.write_text(
            "nif,nombre_observado,tipo,nota\n"
            "Q2866001G,CRUZ ROJA ESPAÑOLA,otros,prueba\n",
            encoding="utf-8",
        )
        real = dominio_tipo_entidad.tipo_de
        monkeypatch.setattr(
            entidades,
            "tipo_de",
            lambda nif: dominio_tipo_entidad.cargar_excepciones(ruta=otro).get(
                nif, real(nif)
            ),
        )
        entidades.proyectar_entidades(cruz_roja)

        assert _tipo(cruz_roja, "Q2866001G") == "otros"
        assert _tipo(cruz_roja, "Q2866001G") != "sin_animo_lucro"
        with cruz_roja.cursor() as cur:
            cur.execute(
                "SELECT count(*), max(version_id), max(ingested_at) "
                "FROM concesion WHERE valid_to IS NULL"
            )
            assert cur.fetchone() == concesion_antes


class TestCuotaDeSinClasificar:
    """P1-C6: las dos cuotas nuevas son pares contados con su población, y
    el par del dinero es el mismo que sirve `v_cobertura`."""

    def test_la_cuota_de_entidades_iguala_un_select_independiente(self, dia_sin_nif):
        _con_un_b_y_un_n(dia_sin_nif)
        resultado = entidades.proyectar_entidades(dia_sin_nif)
        with dia_sin_nif.cursor() as cur:
            cur.execute(
                "SELECT count(*) FILTER (WHERE tipo_entidad = 'sin_clasificar'), "
                "       count(*) FROM entidad WHERE nif IS NOT NULL"
            )
            esperado = cur.fetchone()
            cur.execute("SELECT count(*) FROM entidad")
            (todas,) = cur.fetchone()
        cuota = resultado.cuota_sin_clasificar
        assert (cuota.numerador, cuota.denominador) == esperado
        assert cuota.numerador >= 1
        # La población con NIF no es la de todas: el día tiene entidades sin NIF.
        assert cuota.denominador != todas
        assert cuota.poblacion == entidades.POBLACION_ENTIDADES_CON_NIF
        assert "con NIF" in cuota.poblacion
        assert cuota.poblacion != entidades.POBLACION_ENTIDADES
        assert entidades.cuota_de_sin_clasificar(dia_sin_nif) == cuota

    def test_la_cuota_de_dinero_iguala_un_select_independiente(self, dia_sin_nif):
        _con_un_b_y_un_n(dia_sin_nif)
        resultado = entidades.proyectar_entidades(dia_sin_nif)
        cuota = resultado.cuota_dinero_sin_clasificar
        assert (cuota.numerador, cuota.denominador) == _pareja_de_dinero_independiente(
            dia_sin_nif
        )
        assert cuota.numerador >= Decimal("250.50")
        assert isinstance(cuota.numerador, Decimal)
        assert cuota.poblacion == (
            "euros de ayuda_equivalente vigentes con fila en entidad"
        )
        assert entidades.POBLACION_DINERO_CON_ENTIDAD == cuota.poblacion
        assert "ayuda_equivalente" in cuota.poblacion
        assert "importe" not in cuota.poblacion
        assert entidades.cuota_de_dinero_sin_clasificar(dia_sin_nif) == cuota

    def test_las_dos_definiciones_coinciden_con_un_huerfano(self, conn):
        """El huérfano -- una concesión vigente cuyo NIF la dimensión aún no
        conoce -- se siembra DESPUÉS de proyectar: la proyección crea una
        fila para todo NIF que ve. Sin él, un `LEFT JOIN` daría lo mismo."""
        _con_un_b_y_un_n(conn)
        entidades.proyectar_entidades(conn)
        base = _concesiones(F_UTE)[0]
        _sembrar(
            conn,
            [
                _fila(
                    base, 99, nif_beneficiario=_NIF_HUERFANO,
                    beneficiario_raw=f"{_NIF_HUERFANO} HUERFANA DE PRUEBA (SINTETICA)",
                    id_persona=base.id_persona + 99_000_000,
                    ayuda_equivalente=Decimal("777.00"),
                )
            ],
        )
        assert _tipo(conn, _NIF_HUERFANO) is None
        cuota = entidades.cuota_de_dinero_sin_clasificar(conn)
        independiente = _pareja_de_dinero_independiente(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerador, denominador, poblacion FROM v_cobertura "
                "WHERE figura = 'dinero de beneficiario sin tipo'"
            )
            vista = cur.fetchone()
        assert (cuota.numerador, cuota.denominador) == independiente
        assert (vista[0], vista[1]) == (cuota.numerador, cuota.denominador)
        assert vista[2] == cuota.poblacion


class TestLaFraseDeSinTipo:
    """P1-C6, lo que lee el operador: `n/d = %  [población]`, con la
    población de las entidades con NIF y nunca la de todas."""

    def test_informar_imprime_las_dos_lineas(self, dia_sin_nif, capsys):
        _con_un_b_y_un_n(dia_sin_nif)
        resultado = entidades.proyectar_entidades(dia_sin_nif)
        capsys.readouterr()
        comando_entidades._informar(resultado)
        salida = capsys.readouterr().out
        cuota = resultado.cuota_sin_clasificar
        prefijo = f"  sin tipo de entidad: {cuota.numerador}/{cuota.denominador} = "
        lineas = [l for l in salida.splitlines() if l.startswith(prefijo)]
        assert len(lineas) == 1, salida
        assert lineas[0].endswith(f"[{entidades.POBLACION_ENTIDADES_CON_NIF}]"), lineas
        assert f"[{entidades.POBLACION_ENTIDADES}]" not in lineas[0]
        assert "  dinero sin tipo de entidad: " in salida
        dinero = resultado.cuota_dinero_sin_clasificar
        assert (
            f"  dinero sin tipo de entidad: {dinero.numerador}/{dinero.denominador} = "
            in salida
        )
        # La cifra sobre la población equivocada no aparece en ninguna línea.
        with dia_sin_nif.cursor() as cur:
            cur.execute("SELECT count(*) FROM entidad")
            (todas,) = cur.fetchone()
        assert f"sin tipo de entidad: {cuota.numerador}/{todas} = " not in salida
