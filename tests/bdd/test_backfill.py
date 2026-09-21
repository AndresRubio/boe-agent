"""Bindings de pytest-bdd para las puertas de aceptación de la unidad 6
(«el backfill de BDNS de 2025»).

Los cinco ficheros `.feature` de la unidad, uno por criterio más uno por
las guardas que la unidad añadió:

* la conciliación publica su cobertura con denominador (criterio 1);
* el mega-día completa, y el que no, no se llama completo (criterio 2);
* el volumen de L1 se mide con su denominador (criterio 3);
* el rango sabe qué días no se intentaron nunca (criterio 4) y el modo
  `--completitud` no aplica migraciones (C-44);
* un backfill que no escribe nada no es silencioso
  (`TaxonomiaInstrumentosVacia`, `CuarentenaExcesiva`).

## La regla que ordena todos los pasos de este fichero

**Un criterio de aceptación no se acredita con el parte de la cosa que se
está juzgando**, que es la regla que dejó escrita la unidad 5 y que este
proyecto ha pagado varias veces. Aquí significa que ningún `Then` se
conforma con el diccionario que devuelve `barrer`, `proyectar` o
`ingerir_dia`: la completitud se relee del libro y de L0, el volumen se
recuenta contra `concesion` y `cuarentena` con un `SELECT` propio, y la
conciliación se contrasta contra una suma que este fichero calcula por su
cuenta.

## Y la regla propia de esta unidad

**Cada escenario dice de dónde sale la población que lo ejercita.** La
trampa de la unidad, dicha antes de escribir nada, era una conciliación
que informa «casan todas» sobre las entidades que consiguió cruzar. La
segunda, más callada, es un escenario cuya población no puede hacerlo
fallar: la unidad 5 vivió esa en su forma pura -- dos de sus tres
criterios no tenían ni una instancia natural en el único fixture del
proyecto --. Por eso las poblaciones están nombradas en la cabecera de
cada `.feature`, y donde una población podría no ejercitar la propiedad
hay un **control positivo** que lo comprueba.

**Medido, y dicho en voz alta porque es una premisa que estaba a punto de
colarse**: sobre `concesiones_nif_U02560001.json` y
`concesiones_nif_Q2866001G.json`, `importe == ayudaEquivalente` en
**todos** sus registros, así que el criterio «suma `ayudaEquivalente`, no
`importe`» **no tiene instancia natural** en las dos fixturas por NIF: un
escenario de casación escrito sobre ellas pasa igual de bien con el
módulo sumando la columna equivocada. La instancia natural está en
`organizaciones_2025-11-20.json` -- 72 registros de 2.739, 66 entidades de
2.207, 9.752.942,87 € de diferencia en un solo día --, y por eso el
escenario de la columna corre ahí y recuenta esa divergencia en un `Then`
propio.

## Andamiaje propio

Mismo criterio que `tests/bdd/test_ingesta_de_un_dia.py`, `..._4.py` y `..._5.py`:
este módulo no depende de ningún otro fichero de test para su andamiaje y
reimplementa sus propios ayudantes aunque `tests/comandos/test_barrido.py` o
`tests/comandos/test_proyeccion.py` tengan versiones equivalentes. Son ficheros de
test, no una librería, y una dependencia entre tandas podría romper ésta
por un cambio pensado sólo para la otra. Lo que la unidad 5 sí importa
(`tests/apoyo/escaner_red.py`) es una **regla de aceptación** y no andamiaje;
aquí lo que hace falta es el aparejo de sockets, que sí es andamiaje.

Los `.feature` viven en `tests/bdd/features/unidades/`. Registro fijo:
palabras clave en inglés, sustantivos del dominio en español y literales;
comentarios y docstrings en español.
"""

import copy
import json
import shutil
import socket
import sys
import time
import warnings
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.comandos import barrido, conciliacion, ingesta_de_un_dia, proyeccion
from boe_agent.red import cliente as red_cliente
from boe_agent.db import conteos, paginas_redactadas, taxonomias
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes import bdns
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    TaxonomiaInstrumentosVacia,
    indice_de_instrumentos,
    parsear,
)

scenarios("features/unidades/unidad-6-la-conciliacion-publica-su-cobertura.feature")
scenarios("features/unidades/unidad-6-el-mega-dia-completa.feature")
scenarios("features/unidades/unidad-6-el-volumen-de-l1-se-mide-con-denominador.feature")
scenarios("features/unidades/unidad-6-el-rango-sabe-que-dias-no-se-intentaron.feature")
scenarios("features/unidades/unidad-6-el-backfill-vacio-no-es-silencioso.feature")


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: Las fixturas de la unidad, por su nombre, para que una renombrada
#: rompa aquí y no desaparezca en silencio.
F_GB = "grandesbeneficiarios_2026-09-13.json"
F_DIA_2025 = "organizaciones_2025-11-20.json"
F_DIA_600 = "concesiones_2026-09-03.json"
F_UTE = "concesiones_nif_U02560001.json"
F_CRUZ_ROJA = "concesiones_nif_Q2866001G.json"

SOURCE_URL = "https://fixture/bdd-unidad-6"

#: El día de la fixtura de 600 registros y su reparto medido: 291
#: organizaciones y 309 personas físicas enmascaradas, en tres páginas de
#: 200. Es el denominador de todo el criterio 3.
DIA_600 = "2026-09-03"
TOTAL_600 = 600
ORGANIZACIONES_600 = 291
ENMASCARADOS_600 = 309
PAGE_SIZE_600 = 200

#: El id de "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN " en
#: `tests/fixtures/instrumentos.json`. Medido: 289 de las 291
#: organizaciones del día lo usan; las otras 2 son GARANTÍA. Quitar esta
#: fila de la taxonomía es lo que produce la tasa de cuarentena del
#: 99,312 % que fijó `UMBRAL_CUARENTENA`.
ID_INSTRUMENTO_DOMINANTE = 1
CUARENTENADOS_SIN_DOMINANTE = 289

#: La divergencia medida entre las dos columnas sobre el día verbatim de
#: 2025-11-20. Es la población que hace falsificable el criterio 1: sin
#: ella, sumar `importe` pasa en verde.
NIFS_QUE_DIFIEREN_EN_2025_11_20 = 66
DIFERENCIA_IMPORTE_MENOS_AYUDA = Decimal("9752942.87")

#: Las dos cifras del mega-día, medidas por el coordinador (`_medido.md`
#: §7.2). El spec decía 2025-12-01, que es el segundo.
MEGA_DIA = "2025-11-03"
MEGA_DIA_REGISTROS = 2_199_126
SEGUNDO_DIA = "2025-12-01"
SEGUNDO_DIA_REGISTROS = 2_147_632

#: Deriva por encima de la cual el escenario `@red` avisa, sin fallar. La
#: regla del diseño de Gherkin: sólo una RELACIÓN rota falla un escenario.
DERIVA_TOLERADA = 0.05

#: Segundos entre peticiones del escenario `@red`. Es un servicio público
#: (restricción 13), y la restricción se aplica también aquí.
PAUSA_RED = 1.0


def _cargar(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


def _instrumentos_fixture() -> list[dict]:
    return _cargar("instrumentos.json")


def _indice_instrumentos() -> dict[str, int]:
    return indice_de_instrumentos(
        [(t["id"], t["descripcion"]) for t in _instrumentos_fixture()]
    )


INSTRUMENTOS = _indice_instrumentos()


def _concesiones(nombre: str) -> list[Concesion]:
    """Las `Concesion` de una fixtura, por el parser real.

    Se exige que **todas** parseen: si alguna cayera en cuarentena, la
    población del escenario sería más pequeña que la que su texto declara
    y las cifras de aceptación dejarían de cuadrar sin que nada lo
    dijera. Mismo criterio que `tests/bdd/test_entidades.py`."""
    concesiones = []
    for registro in copy.deepcopy(_cargar(nombre)["registros"]):
        resultado = parsear(registro, instrumentos=INSTRUMENTOS)
        assert isinstance(resultado, Concesion), resultado
        concesiones.append(resultado)
    return concesiones


_COLUMNAS = list(Concesion._fields) + ["source_url", "parser_version"]


def _sembrar(conn, concesiones: list[Concesion]) -> None:
    """Escribe versiones vigentes de `concesion` directamente.

    Mismo motivo que en `tests/bdd/test_entidades.py`: la conciliación lee
    `concesion`, y sembrar por `concesiones_versionadas.guardar_concesiones` obligaría a
    trocear cada fixtura en ventanas de un día. Lo que sí se conserva es
    el parser real, así que `nif_beneficiario` y `ayuda_equivalente` son
    los que extrae el código de producción."""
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
    conn.commit()


# ---------------------------------------------------------------------------
# Lo que dicen las TABLAS, que es lo único que acredita aquí
# ---------------------------------------------------------------------------


def _contar(conn, tabla: str, donde: str = "") -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {tabla} {donde}")
        return cur.fetchone()[0]


def _sumas_por_nif(conn, ejercicio: int) -> dict[str, tuple[Decimal, Decimal, int]]:
    """`nif -> (suma de ayuda_equivalente, suma de importe, un idPersona)`
    del ejercicio, recontado de `concesion` con un `SELECT` propio.

    Es la segunda consulta sin la cual un `Then` tendría que creerse lo
    que `totales_de_l1` dice de sí misma: la comparación se hace entre dos
    cálculos independientes de la misma tabla, no entre una función y su
    propio resultado.

    **El año se filtra con `EXTRACT`, a propósito, y la producción lo
    filtra con un rango medio abierto sobre `fecha_concesion`.** Las dos
    expresiones dan lo mismo y sólo una usa el índice que la decisión O6-1
    metió en `0007`; escribir aquí la misma que allí haría que un borde
    mal puesto se cancelara con su copia y ningún escenario lo notara."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT nif_beneficiario, sum(ayuda_equivalente), sum(importe), "
            "       min(id_persona) "
            "  FROM concesion "
            " WHERE valid_to IS NULL AND nif_beneficiario IS NOT NULL "
            "   AND EXTRACT(YEAR FROM fecha_concesion) = %s "
            " GROUP BY nif_beneficiario",
            (ejercicio,),
        )
        filas = cur.fetchall()
    conn.rollback()
    return {nif: (ayuda, importe, idp) for nif, ayuda, importe, idp in filas}


def _migraciones_aplicadas(conn) -> list[tuple]:
    """Las filas del libro de migraciones, enteras.

    Fila por fila y no un recuento: lo que hay que poder distinguir es
    «no se aplicó ninguna migración» de «se aplicaron dos y se borró
    otra», y un `count(*)` no lo distingue."""
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM migracion ORDER BY 1")
        filas = cur.fetchall()
    conn.rollback()
    return filas


def _cuotas_publicadas(resultado) -> dict[str, object]:
    """Todas las cuotas que `ResultadoConciliacion` publica, **derivadas
    del tipo** y no de una lista escrita a mano.

    Una lista literal envejece cada vez que alguien añade una cuota, y
    nadie se entera hasta que importa -- la unidad 5 lo midió en su propio
    escáner de funciones públicas. Así, una cuota nueva con un denominador
    equivocado rompe aquí en vez de publicarse sin que nada lo mire."""
    return {
        nombre: getattr(resultado, nombre)
        for nombre in dir(type(resultado))
        if nombre.startswith("cuota_")
    }


def _linea_con(texto: str, aguja: str) -> str:
    lineas = [linea for linea in texto.splitlines() if aguja in linea]
    assert len(lineas) == 1, (aguja, texto)
    return lineas[0]


# ---------------------------------------------------------------------------
# La fuente falsa: BDNS paginando un día
# ---------------------------------------------------------------------------

ADVERTENCIA = (
    "Los datos son de naturaleza dinámica y están sometidos a correcciones."
)


def _organizaciones(dia: date, cuantas: int, *, desplazamiento: int = 0) -> list[dict]:
    """`cuantas` concesiones de organización fechadas en `dia`.

    Fabricadas a propósito y sin un solo nombre de persona: donde hace
    falta población real (la conciliación, el volumen, la cuarentena) se
    usan las fixturas verbatim; aquí lo que se ejercita son **recuentos de
    página**, y una fixtura real no diría nada más sobre ellos."""
    base = dia.toordinal() * 100_000 + desplazamiento
    return [
        {
            "id": base + i,
            "beneficiario": f"A{(base + i) % 100_000_000:08d} ORGANIZACION {i}",
            "fechaConcesion": dia.isoformat(),
            "importe": 100.0 + i,
        }
        for i in range(cuantas)
    ]


class FuenteFalsa:
    """El BDNS de mentira de este módulo: un día paginado, y la lista de
    las páginas que se le han pedido.

    Las páginas pedidas se cuentan aquí y no en el resumen del recorrido:
    «la reanudación no vuelve a la página 0» es una afirmación sobre las
    peticiones que salen, y preguntárselo al propio recorrido sería
    acreditar la cosa juzgada con su propio parte."""

    def __init__(self, dia: date, registros: list[dict], *, total: int | None = None):
        self.dia = dia
        self.registros = registros
        #: Lo que la fuente DECLARA. Se puede separar de lo que sirve para
        #: reproducir un día que se ha movido entre dos pasadas.
        self.total = len(registros) if total is None else total
        self.paginas_pedidas: list[int] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        pagina = int(params.get("page", 0))
        page_size = int(params.get("pageSize", 20))
        if page_size != 1:
            self.paginas_pedidas.append(pagina)
        trozo = self.registros[pagina * page_size : (pagina + 1) * page_size]
        total_paginas = max(1, -(-self.total // page_size))
        cuerpo = {
            "content": trozo,
            "totalElements": self.total,
            "totalPages": total_paginas,
            "last": pagina >= total_paginas - 1,
            "number": pagina,
            "size": page_size,
            "advertencia": ADVERTENCIA,
        }
        return httpx.Response(
            200,
            content=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

    def cliente(self) -> red_cliente.Cliente:
        return red_cliente.Cliente(
            transport=httpx.MockTransport(self.handler), reintentos=1
        )


class ClienteDeFixtura:
    """Un `Cliente` sobre un `MockTransport` que sirve un cuerpo fijo.

    Lo usa el CLI de la conciliación, que pagina `grandesbeneficiarios`
    entero."""

    def __init__(self, filas: list[dict]):
        self.filas = filas
        self.peticiones = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.peticiones += 1
        cuerpo = {
            "content": self.filas,
            "totalElements": len(self.filas),
            "totalPages": 1,
            "last": True,
            "number": 0,
            "size": len(self.filas),
            "advertencia": ADVERTENCIA,
        }
        return httpx.Response(
            200,
            content=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

    #: La clase real, capturada al definir el módulo. El CLI se parchea
    #: sustituyendo `boe_agent.red.cliente.Cliente` por esta fábrica, así que
    #: pedirle la clase al módulo aquí dentro sería pedírsela al parche.
    _CLASE = red_cliente.Cliente

    def cliente(self, **_kwargs):
        return self._CLASE(transport=httpx.MockTransport(self.handler), reintentos=1)


class ConexionQueNoSeCierra:
    """La conexión que ven los CLI: cierran la que abren -- y dos de ellos
    la usan como gestor de contexto --, y el escenario necesita seguir
    leyendo la base después."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def close(self):
        pass


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0008).

    `aplicar` termina con un `rollback()` deliberado, así que se confirma
    aquí: lo que se siembre después tiene que encontrarse el esquema."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    return conexion_bd




# ---------------------------------------------------------------------------
# Given: las poblaciones de la conciliación
# ---------------------------------------------------------------------------


def _filas_del_agregado() -> list[dict]:
    return copy.deepcopy(_cargar(F_GB)["registros"])


@given(
    parsers.parse(
        "the {cuantas:d} rows of ejercicio {ejercicio:d} of grandesbeneficiarios, "
        "and nothing in L1"
    ),
    target_fixture="contexto",
)
def _dado_agregado_sin_l1(conn, cuantas, ejercicio):
    filas = _filas_del_agregado()
    del_ejercicio = [f for f in filas if f["ejercicio"] == ejercicio]
    assert len(del_ejercicio) == cuantas, len(del_ejercicio)
    assert _contar(conn, "concesion") == 0
    conn.rollback()
    return {"conn": conn, "filas": filas, "ejercicio": ejercicio, "esperadas": cuantas}


@given(
    parsers.parse(
        "the {cuantas:d} rows of ejercicio {ejercicio:d} of grandesbeneficiarios, "
        "and only two of the four entidades current in L1"
    ),
    target_fixture="contexto",
)
def _dado_agregado_con_dos_entidades(conn, cuantas, ejercicio):
    """La UTE entera y la Cruz Roja adelgazada: entre las dos dan los
    tres estados que no son «sin clave» -- casa, discrepa y sin
    contrapartida -- sobre una sola población."""
    _sembrar(conn, _concesiones(F_UTE))
    _sembrar(conn, _concesiones(F_CRUZ_ROJA))
    filas = _filas_del_agregado()
    assert len([f for f in filas if f["ejercicio"] == ejercicio]) == cuantas
    return {"conn": conn, "filas": filas, "ejercicio": ejercicio, "esperadas": cuantas}


@given(
    parsers.parse("the {cuantas:d} organisations of the day {dia} are current in L1"),
    target_fixture="contexto",
)
def _dado_dia_de_2025(conn, cuantas, dia):
    concesiones = _concesiones(F_DIA_2025)
    assert len(concesiones) == cuantas
    assert _cargar(F_DIA_2025)["dia"] == dia
    _sembrar(conn, concesiones)
    return {"conn": conn, "dia": dia, "ejercicio": 2025}


@given("an agregado whose ayudaETotal is each NIF's ayuda_equivalente, recounted from concesion")
def _dado_agregado_derivado_de_l1(contexto):
    """El agregado se construye con la suma que **este fichero** calcula,
    no con la que devuelve `totales_de_l1`.

    Es lo que hace el escenario falsificable en vez de tautológico: los
    dos cálculos son independientes, así que un módulo que sumara
    `importe` daría otra cifra para las 66 entidades cuyas dos columnas
    difieren y el escenario caería. El `beneficiario` lleva el NIF por
    delante -- que es como publica la fuente -- y detrás un literal fijo:
    el nombre **no es una clave** y no debe hacer falta que se parezca a
    nada."""
    sumas = _sumas_por_nif(contexto["conn"], contexto["ejercicio"])
    contexto["sumas"] = sumas
    contexto["filas"] = [
        {
            "idPersona": id_persona,
            "beneficiario": f"{nif} ENTIDAD DEL AGREGADO",
            "ejercicio": contexto["ejercicio"],
            "ayudaETotal": str(ayuda),
        }
        for nif, (ayuda, _importe, id_persona) in sorted(sumas.items())
    ]


@given("an agregado row that carries the nombre of one of them and no NIF and no idPersona")
def _dado_agregado_solo_con_nombre(contexto):
    """La fila que sólo comparte el nombre. El NIF es el primer token de
    `beneficiario`, así que quitarlo deja exactamente eso: un nombre."""
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT nif_beneficiario, beneficiario_raw, sum(ayuda_equivalente) "
            "  FROM concesion "
            " WHERE valid_to IS NULL AND nif_beneficiario IS NOT NULL "
            " GROUP BY nif_beneficiario, beneficiario_raw "
            " ORDER BY nif_beneficiario LIMIT 1"
        )
        nif, raw, _suma = cur.fetchone()
    conn.rollback()
    solo_nombre = raw.split(" ", 1)[1]
    # Control positivo del propio Given: si el nombre solo diera NIF
    # extraíble, la fila cruzaría por NIF y el escenario no ejercitaría
    # nada de lo que dice vigilar.
    from boe_agent.dominio.nif import extraer_nif

    assert extraer_nif(solo_nombre) is None, solo_nombre
    contexto["nif_copiado"] = nif
    contexto["filas"] = [
        {
            "beneficiario": solo_nombre,
            "ejercicio": contexto["ejercicio"],
            "ayudaETotal": "1000.00",
        }
    ]


@given(
    parsers.parse("an agregado with rows of every ejercicio except {ejercicio:d}"),
    target_fixture="contexto",
)
def _dado_agregado_de_otros_ejercicios(ejercicio):
    filas = [f for f in _filas_del_agregado() if f["ejercicio"] != ejercicio]
    assert filas and all(f["ejercicio"] != ejercicio for f in filas)
    return {"filas": filas, "ejercicio": ejercicio}


@given(
    parsers.parse("a base with only the migraciones up to {hasta} applied"),
    target_fixture="contexto",
)
def _dada_base_a_medias(conexion_bd, tmp_path, hasta):
    """Una base migrada a medias, que es el estado **real** de la base
    persistente del proyecto: `0001`..`0006` aplicadas, `0007` y `0008`
    nunca aplicadas a ninguna base (`_estado-bd.md`).

    Sin esta población el escenario de C-44 no existe: sobre una base con
    las ocho puestas, «no aplica ninguna migración» no se distingue de «no
    había ninguna que aplicar»."""
    directorio = tmp_path / "migraciones"
    directorio.mkdir()
    copiadas = [
        f for f in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")) if f.name[:4] <= hasta
    ]
    assert copiadas, hasta
    for fichero in copiadas:
        shutil.copy(fichero, directorio / fichero.name)
    aplicadas = aplicar(conexion_bd, directorio)
    assert len(aplicadas) == len(copiadas), aplicadas
    conexion_bd.commit()
    return {
        "conn": conexion_bd,
        "migraciones_antes": _migraciones_aplicadas(conexion_bd),
        "filas": _filas_del_agregado(),
        "ejercicio": 2025,
    }


# ---------------------------------------------------------------------------
# When / Then: la conciliación
# ---------------------------------------------------------------------------


@when(parsers.parse("the ejercicio {ejercicio:d} is reconciled against L1"))
def _concilia(contexto, ejercicio):
    conn = contexto["conn"]
    totales = conciliacion.totales_de_l1(conn, ejercicio=ejercicio)
    # La cuarentena propia se lee de la misma base y en la misma
    # transacción de sólo lectura, como en producción: el parte no puede
    # publicar una discrepancia sin decir qué parte de ella es nuestra.
    retencion = conciliacion.retencion_de_cuarentena(conn, ejercicio=ejercicio)
    conn.rollback()
    contexto["resultado"] = conciliacion.conciliar(
        contexto["filas"], ejercicio=ejercicio, totales=totales, retencion=retencion
    )


@when(
    parsers.parse(
        "the ejercicio {ejercicio:d} is reconciled against a L1 with no rows either"
    )
)
def _concilia_sin_base(contexto, ejercicio):
    """Sin Postgres: `TotalesL1` es un valor, y una L1 vacía es un valor
    vacío. El escenario que separa «población vacía» de «cobertura cero»
    no necesita una base para existir."""
    totales = conciliacion.TotalesL1(ejercicio=ejercicio, por_nif={}, por_id_persona={})
    # Y una cuarentena vacía es otro valor vacío: «de este ejercicio no
    # retenemos nada» es una respuesta medida, con su denominador cero,
    # distinta de no haber mirado.
    retencion = conciliacion.RetencionCuarentena(ejercicio=ejercicio, celdas=())
    try:
        contexto["resultado"] = conciliacion.conciliar(
            contexto["filas"], ejercicio=ejercicio, totales=totales, retencion=retencion
        )
    except conciliacion.PoblacionVacia as exc:
        contexto["error"] = exc


@then(
    parsers.parse(
        "the informe says discrepan {discrepan:d} de {filas:d} and COBERTURA "
        "{cubiertas:d} de {denominador:d} at {porcentaje} per cent"
    )
)
def _el_informe_dice_las_dos_cosas(contexto, discrepan, filas, cubiertas, denominador, porcentaje):
    """Las dos cifras juntas, que es el escenario entero.

    `discrepan: 0 de 4` es el aspecto exacto de «todo cuadra»; al lado, la
    cobertura dice que no se ha comparado nada. Las dos palabras que este
    paso fija -- «discrepan» y «COBERTURA» -- son las del criterio, no
    vocabulario de un mensaje: el criterio dice *publica su cobertura con
    denominador*."""
    informe = contexto["resultado"].informe()
    assert _linea_con(informe, "discrepan").strip().endswith(f"{discrepan} de {filas}")
    assert f"{cubiertas} de {denominador} ({porcentaje} %)" in _linea_con(
        informe, "COBERTURA"
    )
    assert contexto["resultado"].filas == filas


@then("every row is sin contrapartida en L1, and none of them is a casación")
def _todas_sin_contrapartida(contexto):
    resultado = contexto["resultado"]
    assert len(resultado.sin_contrapartida) == resultado.filas
    assert resultado.casan == ()
    assert resultado.discrepancias == ()
    assert resultado.sin_clave == ()


@then("no cuota takes as its denominador the rows it managed to cross")
def _ninguna_cuota_sobre_el_subconjunto(contexto):
    """La propiedad que `ResultadoConciliacion` existe para hacer
    imposible, comprobada sobre **todas** sus cuotas y no sobre una lista
    escrita a mano.

    Cada cuota o toma la población entera como denominador -- en filas o
    en euros --, o se publica **sin denominador**. Lo que no puede pasar
    es que una cuota se normalice sobre lo que consiguió cruzar y salga
    100 %."""
    resultado = contexto["resultado"]
    enteros = {resultado.filas, resultado.dinero_de_la_fuente}
    for nombre, cuota in _cuotas_publicadas(resultado).items():
        if cuota.denominador == 0:
            assert cuota.porcentaje is None, nombre
        else:
            assert cuota.denominador in enteros, (nombre, cuota)


@then("every row of the agregado casa al céntimo, over the whole población")
def _todas_casan(contexto):
    resultado = contexto["resultado"]
    assert resultado.discrepancias == (), resultado.discrepancias[:3]
    assert resultado.sin_contrapartida == ()
    assert resultado.sin_clave == ()
    assert resultado.cuota_conciliada.numerador == resultado.filas
    assert resultado.cuota_conciliada.denominador == resultado.filas
    assert resultado.filas == len(contexto["sumas"])


@then(
    parsers.parse(
        "{cuantas:d} of those entidades publish an importe that differs from "
        "their ayuda_equivalente"
    )
)
def _la_poblacion_separa_las_dos_columnas(contexto, cuantas):
    """**El control positivo de este escenario**, y sin él el escenario no
    vigila nada.

    Sobre las dos fixturas por NIF del proyecto las dos columnas coinciden
    en todos sus registros, así que «casa al céntimo» pasaría igual con el
    módulo sumando `importe`. Este paso recuenta, sobre el día verbatim de
    2025-11-20, cuántas entidades separan de verdad las dos columnas: si
    la fuente dejara de publicarlas distintas, el escenario de arriba
    dejaría de ejercitar la columna y hay que enterarse aquí."""
    difieren = [
        nif for nif, (ayuda, importe, _idp) in contexto["sumas"].items()
        if ayuda != importe
    ]
    assert len(difieren) == cuantas, len(difieren)
    contexto["difieren"] = difieren


@then("the difference between the two columns over the day is not zero")
def _la_diferencia_no_es_cero(contexto):
    ayuda = sum((v[0] for v in contexto["sumas"].values()), Decimal(0))
    importe = sum((v[1] for v in contexto["sumas"].values()), Decimal(0))
    assert importe - ayuda == DIFERENCIA_IMPORTE_MENOS_AYUDA, importe - ayuda


@then(
    parsers.parse(
        "the cobertura is {cubiertas:d} de {filas:d} and the cuota conciliada is "
        "{casan:d} de {denominador:d}, never {casan_mal:d} de {cruzadas:d}"
    )
)
def _cobertura_parcial(contexto, cubiertas, filas, casan, denominador, casan_mal, cruzadas):
    resultado = contexto["resultado"]
    assert (resultado.cuota_cubierta.numerador, resultado.cuota_cubierta.denominador) == (
        cubiertas,
        filas,
    )
    assert (
        resultado.cuota_conciliada.numerador,
        resultado.cuota_conciliada.denominador,
    ) == (casan, denominador)
    # Y la cifra que NO se publica: la casación normalizada sobre lo que
    # se consiguió cruzar, que es la forma que el criterio prohíbe.
    assert cruzadas == len(resultado.casan) + len(resultado.discrepancias)
    assert (casan, denominador) != (casan_mal, cruzadas)


@then("the two entidades without a counterpart have no diferencia, not a diferencia of their whole importe")
def _sin_contrapartida_sin_diferencia(contexto):
    resultado = contexto["resultado"]
    assert len(resultado.sin_contrapartida) == 2, resultado.sin_contrapartida
    for celda in resultado.sin_contrapartida:
        assert celda.l1 is None
        assert celda.diferencia is None
        assert celda.fuente > 0


@then("the thinned entidad discrepa by the money its fixture does not carry, recounted against concesion")
def _la_adelgazada_discrepa(contexto):
    """La discrepancia se recuenta contra `concesion`, no se lee del
    parte de la conciliación."""
    (celda,) = contexto["resultado"].discrepancias
    sumas = _sumas_por_nif(contexto["conn"], contexto["ejercicio"])
    ayuda_en_l1, _importe, _idp = sumas[celda.nif]
    assert celda.l1 == ayuda_en_l1
    assert celda.diferencia == celda.fuente - ayuda_en_l1
    assert celda.diferencia > 0


@then("that row is sin clave cruzable and carries no total from L1")
def _la_fila_del_nombre_no_cruza(contexto):
    resultado = contexto["resultado"]
    assert resultado.filas == 1
    (celda,) = resultado.sin_clave
    assert celda.nif is None and celda.id_persona is None
    assert celda.l1 is None and celda.clave is None
    assert resultado.casan == () and resultado.discrepancias == ()


@then("the entidad whose nombre it copied is in L1 with its own total")
def _la_entidad_copiada_si_esta(contexto):
    """El control positivo: sin él, «no cruza» se cumpliría también sobre
    una entidad que L1 no tiene, y el escenario no diría nada sobre el
    emparejamiento por nombre."""
    sumas = _sumas_por_nif(contexto["conn"], contexto["ejercicio"])
    assert contexto["nif_copiado"] in sumas, contexto["nif_copiado"]
    assert sumas[contexto["nif_copiado"]][0] > 0


@then("it is refused as a población vacía, and no resultado is produced")
def _poblacion_vacia(contexto):
    assert isinstance(contexto.get("error"), conciliacion.PoblacionVacia)
    assert "resultado" not in contexto


# ---------------------------------------------------------------------------
# When / Then: los dos CLI de sólo lectura
# ---------------------------------------------------------------------------


@when(
    parsers.parse(
        "the ejercicio {ejercicio:d} is reconciled through python -m boe_agent.comandos.conciliacion"
    )
)
def _corre_cli_conciliacion(contexto, ejercicio, monkeypatch, capsys):
    """El enganche entero, que es el camino que corre un operador.

    `conciliacion._main` importa `conectar` y `Cliente` **dentro** de la
    función, así que se parchean en su módulo de origen."""
    from boe_agent.db import conexion as modulo_conexion

    cliente = ClienteDeFixtura(contexto["filas"])
    contexto["cliente"] = cliente
    monkeypatch.setattr(
        modulo_conexion, "conectar", lambda *_a, **_k: ConexionQueNoSeCierra(contexto["conn"])
    )
    monkeypatch.setattr(red_cliente, "Cliente", cliente.cliente)
    monkeypatch.setattr(sys, "argv", ["boe_agent.comandos.conciliacion", str(ejercicio)])
    with pytest.raises(SystemExit) as salida:
        conciliacion._main()
    contexto["salida"] = salida.value
    contexto["impreso"] = capsys.readouterr()


@when("the completitud of 2025 is asked through python -m boe_agent.comandos.barrido --completitud")
def _corre_cli_completitud(contexto, monkeypatch, capsys):
    monkeypatch.setattr(
        barrido, "conectar", lambda *_a, **_k: ConexionQueNoSeCierra(contexto["conn"])
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["boe_agent.comandos.barrido", "--completitud", "2025-01-01", "2025-12-31"],
    )
    with pytest.raises(SystemExit) as salida:
        barrido._main()
    contexto["salida"] = salida.value
    contexto["impreso"] = capsys.readouterr()


@then("it exits non-zero naming the tablas it cannot read")
def _sale_distinto_de_cero_nombrando_la_tabla(contexto):
    salida = contexto["salida"]
    assert salida.code not in (0, None), salida.code
    mensaje = f"{salida.code}\n{contexto['impreso'].out}\n{contexto['impreso'].err}"
    assert "concesion" in mensaje or "l0_paginas" in mensaje, mensaje


@then(parsers.parse("it exits non-zero because the {pedidos:d} days of the year were never attempted"))
def _sale_distinto_de_cero_por_el_ano_entero(contexto, pedidos):
    """El modo **contesta** sobre la base a medias en vez de fabricar el
    esquema para poder contestar. Que conteste es la mitad que hace
    falsificable la otra: si se hubiera negado, «no aplicó migraciones»
    sería cierto por no haber llegado a nada."""
    assert contexto["salida"].code not in (0, None)
    salida = contexto["impreso"].out
    assert f"{pedidos} de {pedidos}" in _linea_con(salida, "NUNCA INTENTADOS"), salida
    assert "completo: False" in salida, salida


@then("the migraciones the base had applied are exactly the ones it still has, row by row")
def _no_se_aplico_ninguna_migracion(contexto):
    """C-44 dicho por donde duele: no «no se creó ninguna tabla», sino
    **el libro de migraciones fila por fila**.

    Aplicar `0007` congela su checksum -- fichero entero, comentarios
    incluidos -- para siempre, y eso pasa aunque la tabla ya existiera.
    Lo que hay que poder ver es que el libro no ha ganado ni una fila."""
    assert _migraciones_aplicadas(contexto["conn"]) == contexto["migraciones_antes"]


@then("it exits non-zero, and the informe it printed carries the cobertura and its denominador")
def _el_cli_imprime_la_cobertura(contexto):
    assert contexto["salida"].code not in (0, None)
    salida = contexto["impreso"].out
    assert "COBERTURA" in salida, salida
    assert f"de {contexto['esperadas']}" in _linea_con(salida, "COBERTURA")
    # Y sí habló con la fuente: 1 página del agregado. No es un modo
    # gratis, a diferencia de `--completitud`.
    assert contexto["cliente"].peticiones >= 1


# ---------------------------------------------------------------------------
# Given / When / Then: el mega-día y la completitud del rango
# ---------------------------------------------------------------------------

#: El pageSize del backfill, fijado por medición: el coste lo manda el
#: offset, no el tamaño de página, y a 200 el mega-día son ~35 h.
PAGE_SIZE_MEGA = 10_000

#: Organizaciones almacenadas por página del mega-día. Medido sobre el
#: día real: ~98,6 % de sus registros son personas físicas enmascaradas
#: que el filtro de alcance descarta en el borde, así que de 10.000
#: recibidos L0 guarda del orden de 136. Lo que el doble reproduce es el
#: número de páginas, el total declarado y la proporción de descarte; lo
#: que escala es cuántos supervivientes guarda cada página, porque «el día
#: está completo» se decide comparando recuentos contra `total_elements` y
#: nunca por el tamaño de un cuerpo.
ORGANIZACIONES_POR_PAGINA_MEGA = 136


def _sembrar_dia_en_l0(conn, *, ventana: str, total: int, page_size: int, paginas: int) -> None:
    """Deja en L0 un día con la forma medida de un mega-día: `paginas`
    páginas que suman exactamente `total` recibidos."""
    dia = date.fromisoformat(ventana)
    calculadas = max(1, -(-total // page_size))
    assert calculadas == paginas, (calculadas, paginas)
    restantes = total
    for numero in range(paginas):
        recibidos = min(page_size, restantes)
        cuantas = min(ORGANIZACIONES_POR_PAGINA_MEGA, recibidos)
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=page_size,
            pagina=numero,
            total_elements=total,
            registros=_organizaciones(dia, cuantas, desplazamiento=numero * 1000),
            descartados=recibidos - cuantas,
            source_url=f"{SOURCE_URL}/{ventana}/{numero}",
        )
        restantes -= recibidos
    assert restantes == 0


@given(
    parsers.parse(
        "the day {ventana} is in L0 with its {paginas:d} pages and "
        "{registros:d} declared records"
    ),
    target_fixture="contexto",
)
def _dado_mega_dia_en_l0(conn, ventana, paginas, registros):
    _sembrar_dia_en_l0(
        conn, ventana=ventana, total=registros, page_size=PAGE_SIZE_MEGA, paginas=paginas
    )
    return {"conn": conn, "ventana": ventana, "paginas": paginas, "total": registros}


@given("the book says the day was ingerida")
def _dado_libro_dice_ingerida(contexto):
    conteos.registrar_observacion(
        contexto["conn"],
        ventana=contexto["ventana"],
        accion=conteos.ACCION_INGERIDA,
        total_elements=contexto["total"],
    )
    contexto["conn"].commit()


@given("one page in the middle of the day is missing from L0")
def _dada_una_pagina_que_falta(contexto):
    conn = contexto["conn"]
    perdida = contexto["paginas"] // 2
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM l0_paginas WHERE ventana = %s AND pagina = %s",
            (contexto["ventana"], perdida),
        )
        assert cur.rowcount == 1
    conn.commit()
    contexto["pagina_perdida"] = perdida


#: El motivo que `_barrer_dia` escribe con una ventana vacía. La columna
#: es NOT NULL para `vacia` por CHECK: una ventana vacía sin decir por qué
#: es tan inútil como no tener la fila.
MOTIVO_VACIA = "la fuente declara 0 registros para esta ventana"


def _anotar_vacias(conn, dias) -> None:
    for dia in dias:
        conteos.registrar_observacion(
            conn,
            ventana=dia.isoformat(),
            accion=conteos.ACCION_VACIA,
            error=MOTIVO_VACIA,
        )
    conn.commit()


@given(
    parsers.parse("a book with a vacía observación for each day of 2025 from {desde}"),
    target_fixture="contexto",
)
def _dado_libro_a_medias(conn, desde):
    """El libro que produjo C-43: se relanzó el backfill sobre el segundo
    semestre y el resumen dijo `{'dias': 165, 'fallos': 0}` sobre un año
    con 200 días sin mirar.

    Los 165 anotados van como `vacia` y no como `ingerida` a propósito:
    `vacia` es el único estado que **no** deja nada en L0, así que el
    escenario mide exactamente los días que faltan del libro y no arrastra
    de paso una falta de respaldo en L0, que es otra cosa y tiene su
    propio escenario."""
    dias = barrido.dias_del_rango(date.fromisoformat(desde), date(2025, 12, 31))
    _anotar_vacias(conn, dias)
    return {"conn": conn, "anotados": len(dias)}


@given(
    parsers.parse("a book with a vacía observación for each of the {cuantos:d} days of 2025"),
    target_fixture="contexto",
)
def _dado_libro_entero_vacio(conn, cuantos):
    dias = barrido.dias_del_rango(date(2025, 1, 1), date(2025, 12, 31))
    assert len(dias) == cuantos
    _anotar_vacias(conn, dias)
    return {"conn": conn, "anotados": len(dias)}


@given(
    parsers.parse("a book that says {ventana} was ingerida, and nothing in L0"),
    target_fixture="contexto",
)
def _dado_libro_sin_respaldo(conn, ventana):
    conteos.registrar_observacion(
        conn, ventana=ventana, accion=conteos.ACCION_INGERIDA, total_elements=600
    )
    conn.commit()
    assert _contar(conn, "l0_paginas") == 0
    conn.rollback()
    return {"conn": conn, "ventana": ventana}


@given(
    parsers.parse("a vacía observación for the other {cuantos:d} days of {desde} .. {hasta}")
)
def _dadas_las_vacias_alrededor(contexto, cuantos, desde, hasta):
    """Los vecinos del día sin respaldo, anotados `vacia`, para que el
    rango tenga cinco días y **el día quede en medio**.

    Es el arreglo de la instancia 48 por el lado del escenario: mientras el
    rango fue `2026-09-03 .. 2026-09-03`, la ventana y los dos extremos del
    rango eran la misma cadena, así que "el motivo nombra el día" lo
    satisfacía igual de bien la guarda de cierre, que sólo imprime
    `[desde, hasta]`.

    `vacia` y no `ingerida` a propósito, por el mismo motivo que
    `_dado_libro_a_medias`: un día vacío es un hecho comprobado, no aporta
    motivo de salida y no deja nada en L0, así que el único motivo que este
    rango produce sigue siendo el del día sin respaldo -- y el nombre de
    ese día ya no puede salir de un extremo."""
    dias = [
        dia
        for dia in barrido.dias_del_rango(
            date.fromisoformat(desde), date.fromisoformat(hasta)
        )
        if dia.isoformat() != contexto["ventana"]
    ]
    assert len(dias) == cuantos, dias
    assert contexto["ventana"] not in (desde, hasta), contexto["ventana"]
    _anotar_vacias(contexto["conn"], dias)


@given("every socket and the HTTP client are rigged to explode if touched")
def _dada_red_rota(contexto, monkeypatch):
    """Cuatro andamios independientes, cada uno capaz de tumbar el
    escenario por su cuenta. La clase de socket se parchea **antes** que
    el atributo del módulo: parchear `socket.socket` sustituye el nombre
    en el módulo y no la clase, y un `from socket import socket as _sock`
    ligado en tiempo de import conserva la original -- la forma exacta que
    la unidad 4 midió escapándose."""

    def _explota(*_args, **_kwargs):
        raise AssertionError(
            "el modo --completitud se anuncia como cero peticiones a BDNS y "
            "acaba de intentar tocar la red"
        )

    clase_socket = socket.socket
    monkeypatch.setattr(clase_socket, "connect", _explota)
    monkeypatch.setattr(clase_socket, "connect_ex", _explota)
    monkeypatch.setattr(socket, "socket", _explota)
    monkeypatch.setattr(httpx.Client, "__init__", _explota)
    monkeypatch.setattr(red_cliente.Cliente, "__init__", _explota)


def _motivos(completitud: dict) -> list[str]:
    """Los motivos por los que un rango no puede salir con 0, como los
    construye `barrido._main`.

    Se llama a la decisión en vez de al CLI entero porque es **la
    decisión**: `_motivos_de_salida` es la función que el CLI usa para
    decidir el código de salida, tiene sus propias pruebas, y correr el
    enganche completo en cada escenario de mega-día multiplicaría su coste
    sin acreditar nada más. El CLI entero sí se corre, dos veces, en los
    escenarios de `--completitud`."""
    return barrido._motivos_de_salida(
        {
            "dias": completitud["dias_pedidos"],
            "dias_pedidos": completitud["dias_pedidos"],
            "fallos": 0,
            "ventanas_con_fallo": [],
            "completitud": completitud,
        }
    )


@when(parsers.parse("the completitud of the rango {desde} .. {hasta} is asked"))
def _pregunta_completitud(contexto, desde, hasta):
    conn = contexto["conn"]
    contexto["completitud"] = barrido.completitud_del_rango(
        conn, desde=date.fromisoformat(desde), hasta=date.fromisoformat(hasta)
    )
    conn.rollback()


@then(
    parsers.parse(
        "L0 declares the cobertura of {ventana} with its {registros:d} recibidos "
        "over {paginas:d} pages"
    )
)
def _l0_declara_la_cobertura(contexto, ventana, registros, paginas):
    conn = contexto["conn"]
    cobertura = paginas_redactadas.cobertura(conn, ventana=ventana)
    conn.rollback()
    assert cobertura["total_elements"] == registros
    assert cobertura["recibidos"] == registros
    assert cobertura["paginas"] == paginas
    assert cobertura["registros"] + cobertura["descartados"] == registros
    # Y el descarte es el del mega-día medido, no un detalle: es la cifra
    # que separa «el volumen de L1» del «volumen del día».
    assert cobertura["descartados"] > cobertura["registros"]


@then(parsers.parse("the day is cubierto, {cubiertos:d} de {pedidos:d}, and the rango is completo"))
def _el_dia_esta_cubierto(contexto, cubiertos, pedidos):
    completitud = contexto["completitud"]
    assert completitud["cubiertos"] == cubiertos
    assert completitud["dias_pedidos"] == pedidos
    assert completitud["sin_respaldo_en_l0"] == 0
    assert completitud["nunca_intentados"] == 0
    assert completitud["completo"] is True


@then("no motivo de salida is raised for that rango")
def _sin_motivos(contexto):
    assert _motivos(contexto["completitud"]) == []


@then(
    parsers.parse(
        "the day is not cubierto, and it counts as sin respaldo en L0, "
        "{cuantos:d} de {pedidos:d}"
    )
)
@then(
    parsers.parse(
        "the day counts as sin respaldo en L0, {cuantos:d} de {pedidos:d}, and not as cubierto"
    )
)
def _el_dia_no_tiene_respaldo(contexto, cuantos, pedidos):
    completitud = contexto["completitud"]
    assert completitud["sin_respaldo_en_l0"] == cuantos
    assert completitud["dias_pedidos"] == pedidos
    assert completitud["cubiertos"] == 0
    assert completitud["ventanas_sin_respaldo_en_l0"] == [contexto["ventana"]]


@then("the rango is not completo, and the motivo de salida names the day")
def _rango_incompleto_nombrando_el_dia(contexto):
    """**Instancia 48 del defecto de la casa, cerrada.** La aserción era
    `any(ventana in motivo)` a secas, y los dos escenarios que usan este
    paso preguntaban por un rango de un solo día: la ventana y los dos
    extremos del rango son la misma cadena, así que la guarda de cierre de
    `_motivos_de_salida` --que imprime `[desde, hasta]`-- la satisfacía
    igual. Con la rama `sin_respaldo_en_l0` borrada entera, este paso
    seguía verde y la tanda completa en `1499 passed`.

    Qué otra cosa podría satisfacer la aserción de abajo: cualquier motivo
    que nombrara el día Y dijera esa frase. La frase vive en una constante
    del módulo (`barrido.MOTIVO_SIN_RESPALDO`) y no la copia ninguna de las
    otras cinco ramas, así que sólo la produce la que se vigila. Y en el
    escenario de `unidad-6-el-rango-sabe-que-dias-no-se-intentaron` el
    rango es de cinco días con el día en medio, para que el nombre del día
    tampoco pueda salir de un extremo -- dos instrumentos independientes
    sobre la misma propiedad."""
    completitud = contexto["completitud"]
    assert completitud["completo"] is False
    motivos = _motivos(completitud)
    assert motivos, completitud
    culpables = [
        motivo
        for motivo in motivos
        if contexto["ventana"] in motivo and barrido.MOTIVO_SIN_RESPALDO in motivo
    ]
    assert len(culpables) == 1, motivos


@then("L0 refuses to declare any cobertura for the day rather than declaring a smaller one")
def _l0_se_niega_a_declarar(contexto):
    conn = contexto["conn"]
    with pytest.raises(paginas_redactadas.CoberturaIrreconciliable):
        paginas_redactadas.cobertura(conn, ventana=contexto["ventana"])
    conn.rollback()


@then(
    parsers.parse(
        "{nunca:d} of the {pedidos:d} days were never attempted, and they are "
        "reported as contiguous tramos"
    )
)
def _los_dias_nunca_intentados(contexto, nunca, pedidos):
    completitud = contexto["completitud"]
    assert completitud["nunca_intentados"] == nunca
    assert completitud["dias_pedidos"] == pedidos
    # Un tramo, no doscientas fechas sueltas: truncar el parte de lo que
    # falta es el defecto que la tarea 2 vino a cerrar.
    assert completitud["tramos_nunca_intentados"] == [("2025-01-01", "2025-07-19")]


@then(parsers.parse("the five states add up to the {pedidos:d} days of the calendar"))
def _las_cinco_ramas_suman(contexto, pedidos):
    completitud = contexto["completitud"]
    suma = sum(
        completitud[clave]
        for clave in (
            "cubiertos",
            "vacios",
            "fallidos",
            "nunca_intentados",
            "sin_respaldo_en_l0",
        )
    )
    assert suma == pedidos == completitud["dias_pedidos"]


@then("the rango is not completo, and the motivo de salida names the tramo and its denominador")
def _motivo_con_tramo_y_denominador(contexto):
    completitud = contexto["completitud"]
    assert completitud["completo"] is False
    motivos = _motivos(completitud)
    assert motivos
    texto = "; ".join(motivos)
    assert "2025-01-01..2025-07-19" in texto, texto
    assert f"de los {completitud['dias_pedidos']} días" in texto, texto


@then(
    parsers.parse(
        "{vacios:d} of the {pedidos:d} days are vacíos and none is cubierto"
    )
)
def _todos_vacios(contexto, vacios, pedidos):
    completitud = contexto["completitud"]
    assert completitud["vacios"] == vacios
    assert completitud["dias_pedidos"] == pedidos
    # La pareja entera del escenario anterior: los dos tienen cubiertos 0.
    assert completitud["cubiertos"] == 0


@then("the rango is completo, and no motivo de salida is raised for that rango")
def _rango_completo_sin_motivos(contexto):
    assert contexto["completitud"]["completo"] is True
    assert _motivos(contexto["completitud"]) == []


@then("it exits non-zero, and what it printed carries every cifra with its denominador")
def _el_cli_de_completitud_publica_denominadores(contexto):
    assert contexto["salida"].code not in (0, None)
    salida = contexto["impreso"].out
    total = 365
    for nombre in ("cubiertos", "vacíos", "fallidos", "NUNCA INTENTADOS"):
        assert f" de {total}" in _linea_con(salida, nombre), (nombre, salida)


@then(parsers.parse("the {cuantos:d} days never attempted are named in what it printed"))
def _el_cli_nombra_los_tramos(contexto, cuantos):
    salida = f"{contexto['impreso'].out}\n{contexto['salida'].code}"
    assert f"{cuantos} de 365" in salida, salida
    assert "2025-01-01" in salida and "2025-07-19" in salida, salida


# ---------------------------------------------------------------------------
# La reanudación de un día interrumpido
# ---------------------------------------------------------------------------

#: El día pequeño de los dos escenarios de reanudación, y su forma: 20
#: páginas de 5. La propiedad -- «se empieza por la página de control y no
#: por la 0» -- se decide por índices de página, así que 20 páginas la
#: ejercitan igual que 220 y no hay nada que ganar pagando las otras 200.
DIA_REANUDACION = date(2026, 9, 5)
PAGE_SIZE_REANUDACION = 5
PAGINAS_REANUDACION = 20
ALMACENADAS_REANUDACION = 18


def _sembrar_prefijo(conn, fuente: FuenteFalsa, *, cuantas: int, total: int) -> None:
    """Escribe en L0 las `cuantas` primeras páginas **tal y como las sirve
    la fuente**, para que la página de control coincida de verdad.

    Si el prefijo se fabricara aparte, el hash de la página de control no
    casaría y la reanudación se abandonaría siempre: el escenario pasaría
    por el camino equivocado."""
    ventana = fuente.dia.isoformat()
    for numero in range(cuantas):
        trozo = fuente.registros[
            numero * PAGE_SIZE_REANUDACION : (numero + 1) * PAGE_SIZE_REANUDACION
        ]
        supervivientes, descartados = bdns.filtrar_personas_fisicas(trozo)
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=PAGE_SIZE_REANUDACION,
            pagina=numero,
            total_elements=total,
            registros=supervivientes,
            descartados=descartados,
            source_url=f"{SOURCE_URL}/{ventana}/{numero}",
        )
    conn.commit()


@given(
    parsers.parse(
        "a day of {paginas:d} pages whose first {almacenadas:d} pages are already in L0"
    ),
    target_fixture="contexto",
)
def _dado_dia_interrumpido(conn, paginas, almacenadas):
    total = paginas * PAGE_SIZE_REANUDACION
    fuente = FuenteFalsa(
        DIA_REANUDACION, _organizaciones(DIA_REANUDACION, total), total=total
    )
    _sembrar_prefijo(conn, fuente, cuantas=almacenadas, total=total)
    return {
        "conn": conn,
        "fuente": fuente,
        "ventana": DIA_REANUDACION.isoformat(),
        "paginas": paginas,
        "almacenadas": almacenadas,
        "total": total,
    }


@given(
    parsers.parse(
        "a day of {paginas:d} pages whose stored prefix declares a total the "
        "fuente no longer declares"
    ),
    target_fixture="contexto",
)
def _dado_dia_que_se_movio(conn, paginas):
    """El contrapeso. Entre dos pasadas separadas por horas el total se
    mueve -- 2025 perdió 3.956 registros netos en uno o dos días --, y
    entonces lo almacenado y lo que viene ahora describen dos estados
    distintos que no se pueden sumar."""
    total_almacenado = paginas * PAGE_SIZE_REANUDACION
    total_ahora = total_almacenado + PAGE_SIZE_REANUDACION
    fuente = FuenteFalsa(
        DIA_REANUDACION,
        _organizaciones(DIA_REANUDACION, total_ahora),
        total=total_ahora,
    )
    _sembrar_prefijo(
        conn, fuente, cuantas=ALMACENADAS_REANUDACION, total=total_almacenado
    )
    return {
        "conn": conn,
        "fuente": fuente,
        "ventana": DIA_REANUDACION.isoformat(),
        "paginas": paginas + 1,
        "total": total_ahora,
    }


@when("the day is ingested again")
def _ingiere_de_nuevo(contexto):
    fuente = contexto["fuente"]
    fuente.paginas_pedidas.clear()
    with fuente.cliente() as cliente:
        contexto["resumen"] = ingesta_de_un_dia.ingerir_dia(
            contexto["conn"],
            cliente,
            fuente.dia,
            page_size=PAGE_SIZE_REANUDACION,
        )


@then("the pages asked of the fuente start at the control page, not at page 0")
def _empieza_por_la_pagina_de_control(contexto):
    """Las peticiones que SALEN, contadas por la fuente falsa. El resumen
    del recorrido también trae `desde_pagina`, y creérselo sería acreditar
    la reanudación con el parte de la reanudación."""
    control = contexto["almacenadas"] - 1
    esperadas = list(range(control, contexto["paginas"]))
    assert contexto["fuente"].paginas_pedidas == esperadas
    assert 0 not in contexto["fuente"].paginas_pedidas
    # Y el ahorro, dicho como cifra con su denominador: 3 de 20.
    assert len(esperadas) < contexto["paginas"]


@then("nothing is raised, and every page from 0 is asked of the fuente")
def _paga_el_dia_entero(contexto):
    pedidas = contexto["fuente"].paginas_pedidas
    assert set(range(contexto["paginas"])) <= set(pedidas), pedidas
    # Se pidió la de control primero y se abandonó: no se lanzó nada.
    assert contexto["resumen"]["desde_pagina"] == 0


@then("every page of the day is in L0 afterwards, and its cobertura cuadra")
def _el_dia_queda_entero(contexto):
    conn = contexto["conn"]
    cobertura = paginas_redactadas.cobertura(conn, ventana=contexto["ventana"])
    conn.rollback()
    assert cobertura["paginas"] == contexto["paginas"]
    assert cobertura["recibidos"] == contexto["total"]
    assert cobertura["total_elements"] == contexto["total"]


# ---------------------------------------------------------------------------
# El volumen de L1, y las dos guardas del backfill vacío
# ---------------------------------------------------------------------------


def _registros_del_dia_600() -> list[dict]:
    return copy.deepcopy(_cargar(F_DIA_600)["registros"])


def _sembrar_600_en_l0(conn, *, page_size: int = PAGE_SIZE_600) -> None:
    """Las tres páginas reales del día de 600, filtradas en el borde como
    las filtra la ingesta: L0 no admite jamás una persona física."""
    registros = _registros_del_dia_600()
    assert len(registros) == TOTAL_600
    for numero, inicio in enumerate(range(0, len(registros), page_size)):
        trozo = registros[inicio : inicio + page_size]
        supervivientes, descartados = bdns.filtrar_personas_fisicas(trozo)
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=DIA_600,
            page_size=page_size,
            pagina=numero,
            total_elements=TOTAL_600,
            registros=supervivientes,
            descartados=descartados,
            source_url=f"{SOURCE_URL}/{DIA_600}/{numero}",
        )
    conn.commit()


def _organizaciones_del_dia_600() -> list[dict]:
    supervivientes, _ = bdns.filtrar_personas_fisicas(_registros_del_dia_600())
    assert len(supervivientes) == ORGANIZACIONES_600
    return supervivientes


#: El índice de instrumentos sin el dominante. Se construye una vez.
INSTRUMENTOS_SIN_EL_DOMINANTE = indice_de_instrumentos(
    [
        (t["id"], t["descripcion"])
        for t in _instrumentos_fixture()
        if t["id"] != ID_INSTRUMENTO_DOMINANTE
    ]
)


def _que_la_taxonomia_reducida_no_cubre(registros: list[dict]) -> list[dict]:
    """Los registros que el parser manda a cuarentena con la taxonomía sin
    el instrumento dominante. Medido: 289 de 291; los otros 2 son GARANTÍA.

    La clasificación la hace **el parser de producción** y no una
    comparación de cadenas escrita aquí: la fuente publica
    `"SUBVENCIÓN y ENTREGA..."` con `y` minúscula y la taxonomía
    `"SUBVENCIÓN Y ENTREGA..."`, así que comparar literales daría cero
    coincidencias y el escenario ejercitaría lo contrario de lo que dice."""
    return [
        r
        for r in registros
        if not isinstance(
            parsear(copy.deepcopy(r), instrumentos=INSTRUMENTOS_SIN_EL_DOMINANTE),
            Concesion,
        )
    ]


def _cargar_taxonomia(conn, *, excluir: frozenset[int] = frozenset()) -> None:
    registros = [t for t in _instrumentos_fixture() if t["id"] not in excluir]
    taxonomias.cargar(
        conn, "instrumentos", registros, source_url=f"{SOURCE_URL}/instrumentos"
    )
    conn.commit()


@given(
    parsers.parse("the {cuantos:d} records of {ventana} are in L0 in their three real pages"),
    target_fixture="contexto",
)
def _dado_el_dia_de_600(conn, cuantos, ventana):
    assert (cuantos, ventana) == (TOTAL_600, DIA_600)
    _sembrar_600_en_l0(conn)
    return {"conn": conn, "ventana": ventana, "dia": date.fromisoformat(ventana)}


@given("one of the three pages is missing from L0")
def _dada_una_de_las_tres_que_falta(contexto):
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM l0_paginas WHERE ventana = %s AND pagina = 1",
            (contexto["ventana"],),
        )
        assert cur.rowcount == 1
    conn.commit()


@given("the instrumentos taxonomy is loaded whole")
def _dada_taxonomia_entera(contexto):
    _cargar_taxonomia(contexto["conn"])


@given("the instrumentos taxonomy holds no vigente row")
def _dada_taxonomia_vacia(contexto):
    """Ni una fila vigente: es el estado de una base a la que no se le ha
    corrido `python -m boe_agent.comandos.taxonomias`, que es exactamente el
    principio de un backfill."""
    assert _contar(contexto["conn"], "instrumentos", "WHERE valid_to IS NULL") == 0
    contexto["conn"].rollback()


@given("the instrumentos taxonomy is loaded without its dominant instrumento")
def _dada_taxonomia_sin_el_dominante(contexto):
    _cargar_taxonomia(contexto["conn"], excluir=frozenset({ID_INSTRUMENTO_DOMINANTE}))


def _sembrar_ventana(conn, *, ventana: str, registros: list[dict]) -> None:
    """Una ventana de L0 con `registros`, fechados en ella."""
    dia = date.fromisoformat(ventana)
    fechados = [{**r, "fechaConcesion": dia.isoformat()} for r in registros]
    paginas_redactadas.guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=ventana,
        page_size=max(1, len(fechados)),
        pagina=0,
        total_elements=len(fechados),
        registros=fechados,
        descartados=0,
        source_url=f"{SOURCE_URL}/{ventana}/0",
    )
    conn.commit()


#: Las tres ventanas del escenario de la taxonomía vacía. Tres y no una:
#: «aborta la corrida» y «anota el fallo de cada ventana» son
#: indistinguibles sobre un rango de uno.
VENTANAS_TRES = ("2026-09-10", "2026-09-11", "2026-09-12")


@given(
    parsers.parse("the {cuantas:d} organisations of {dia} are in L0 under three ventanas"),
    target_fixture="contexto",
)
def _dadas_las_291_en_tres_ventanas(conn, cuantas, dia):
    organizaciones = _organizaciones_del_dia_600()
    assert (cuantas, dia) == (len(organizaciones), DIA_600)
    corte = len(organizaciones) // 3
    trozos = [
        organizaciones[:corte],
        organizaciones[corte : 2 * corte],
        organizaciones[2 * corte :],
    ]
    for ventana, trozo in zip(VENTANAS_TRES, trozos, strict=True):
        _sembrar_ventana(conn, ventana=ventana, registros=trozo)
    return {"conn": conn, "ventanas": list(VENTANAS_TRES), "esperadas": cuantas}


@given(
    parsers.parse("the {cuantas:d} organisations of {dia} are in L0 under one ventana"),
    target_fixture="contexto",
)
def _dadas_las_291_en_una_ventana(conn, cuantas, dia):
    organizaciones = _organizaciones_del_dia_600()
    assert (cuantas, dia) == (len(organizaciones), DIA_600)
    ventana = VENTANAS_TRES[0]
    _sembrar_ventana(conn, ventana=ventana, registros=organizaciones)
    return {"conn": conn, "ventanas": [ventana], "esperadas": cuantas}


@given(
    parsers.parse(
        "a ventana of {cuantas:d} organisations in L0 whose instrumento the "
        "taxonomy does not cover"
    ),
    target_fixture="contexto",
)
def _dada_ventana_que_se_cuarentena_entera(conn, cuantas):
    """La población que hace alcanzable la rama de `CuarentenaExcesiva`:
    `cuantas` organizaciones que usan **todas** el instrumento dominante,
    con la taxonomía cargada sin él. 200 de 200 = 100 %, por encima del
    umbral de 99,5 %."""
    sin_cubrir = _que_la_taxonomia_reducida_no_cubre(_organizaciones_del_dia_600())
    assert len(sin_cubrir) == CUARENTENADOS_SIN_DOMINANTE, len(sin_cubrir)
    assert len(sin_cubrir) >= cuantas
    ventana = VENTANAS_TRES[0]
    _sembrar_ventana(conn, ventana=ventana, registros=sin_cubrir[:cuantas])
    _cargar_taxonomia(conn, excluir=frozenset({ID_INSTRUMENTO_DOMINANTE}))
    return {"conn": conn, "ventanas": [ventana], "esperadas": cuantas}


@when("the three ventanas are projected")
def _proyecta_las_ventanas(contexto):
    """La corrida entera, que es donde se ve la diferencia entre «aborta»
    y «anota el fallo de cada ventana»: `proyectar` atrapa `ErrorIngesta`
    y sigue, y deja subir en crudo lo que es un bug o un error de
    operación."""
    conn = contexto["conn"]
    ventanas = contexto["ventanas"]
    try:
        contexto["resumen"] = proyeccion.proyectar(
            conn, date.fromisoformat(ventanas[0]), date.fromisoformat(ventanas[-1])
        )
    except TaxonomiaInstrumentosVacia as exc:
        contexto["error"] = exc
    conn.rollback()


@when("the ventana is projected")
def _proyecta_una_ventana(contexto):
    """Una ventana sola, y no la corrida: `proyectar` atraparía la
    `CuarentenaExcesiva` y la convertiría en un contador, y lo que el
    escenario tiene que poder mirar es el rechazo con sus dos cifras."""
    conn = contexto["conn"]
    try:
        contexto["resultado_ventana"] = proyeccion.proyectar_ventana(
            conn, ventana=contexto["ventanas"][0]
        )
    except ErrorIngesta as exc:
        contexto["error"] = exc
    conn.rollback()


@when("the day is projected into L1")
def _proyecta_el_dia_600(contexto):
    conn = contexto["conn"]
    contexto["resumen"] = proyeccion.proyectar(conn, contexto["dia"], contexto["dia"])
    conn.rollback()


@when("the cobertura of the day is asked")
def _pregunta_cobertura(contexto):
    conn = contexto["conn"]
    try:
        contexto["cobertura"] = paginas_redactadas.cobertura(conn, ventana=contexto["ventana"])
    except paginas_redactadas.CoberturaIrreconciliable as exc:
        contexto["error"] = exc
    conn.rollback()


@then("the run aborts naming the taxonomía, and no resumen of failed ventanas is produced")
def _la_corrida_aborta(contexto):
    """Lo que se afirma no es la redacción del mensaje sino **qué clase de
    fallo es**: sube en crudo y se lleva la corrida por delante, en vez de
    anotarse como el fallo de cada una de las tres ventanas. Si la
    taxonomía está vacía para el día 1 de un backfill lo está para los
    365, y 365 fallos anotados entierran la causa."""
    assert isinstance(contexto.get("error"), TaxonomiaInstrumentosVacia)
    assert "resumen" not in contexto
    assert "taxonom" in str(contexto["error"]).lower()


@then("concesion and cuarentena are both empty")
@then("concesion and cuarentena are both empty, so not even the cuarentena was written")
def _nada_escrito(contexto):
    conn = contexto["conn"]
    assert _contar(conn, "concesion") == 0
    assert _contar(conn, "cuarentena") == 0
    conn.rollback()


@then(parsers.parse("concesion holds {cuantas:d} vigentes and cuarentena is empty"))
def _concesion_entera(contexto, cuantas):
    conn = contexto["conn"]
    assert _contar(conn, "concesion", "WHERE valid_to IS NULL") == cuantas
    assert _contar(conn, "cuarentena") == 0
    conn.rollback()
    assert cuantas == contexto["esperadas"]


@then("it is refused as cuarentena excesiva, naming the two figures and the umbral")
def _cuarentena_excesiva(contexto):
    """Las dos cifras y el umbral, no la redacción: lo que un operador
    necesita para distinguir una pérdida de tres de una de doscientas es
    el numerador, el denominador y el listón."""
    error = contexto.get("error")
    assert isinstance(error, proyeccion.CuarentenaExcesiva), contexto
    mensaje = str(error)
    assert str(contexto["esperadas"]) in mensaje, mensaje
    assert f"{proyeccion.UMBRAL_CUARENTENA:.1%}" in mensaje, mensaje


@then("the ventana counts as a fallo of the run and is named among the ventanas con fallo")
def _la_ventana_cuenta_como_fallo(contexto):
    """`CuarentenaExcesiva` es una anomalía de una ventana, no un bug
    nuestro: el barrido la anota y sigue. Se comprueba sobre una segunda
    corrida, porque la primera se dejó subir para poder mirar el
    mensaje."""
    conn = contexto["conn"]
    ventana = contexto["ventanas"][0]
    dia = date.fromisoformat(ventana)
    resumen = proyeccion.proyectar(conn, dia, dia)
    conn.rollback()
    assert resumen["fallos"] == 1
    assert resumen["ventanas_con_fallo"] == [ventana]


@then(
    parsers.parse(
        "nothing is refused, and cuarentena holds {cuantas:d} pending rows of "
        "the {leidos:d} read"
    )
)
def _la_cuarentena_del_criterio_de_la_unidad_4(contexto, cuantas, leidos):
    conn = contexto["conn"]
    assert "error" not in contexto, contexto.get("error")
    assert _contar(conn, "cuarentena", "WHERE resuelta_en IS NULL") == cuantas
    conn.rollback()
    assert leidos == contexto["esperadas"]
    contexto["cuarentenados"] = cuantas


@then(parsers.parse("concesion holds the {cuantas:d} that did not go to cuarentena"))
def _las_dos_que_pasaron(contexto, cuantas):
    conn = contexto["conn"]
    assert _contar(conn, "concesion", "WHERE valid_to IS NULL") == cuantas
    conn.rollback()
    assert cuantas + contexto["cuarentenados"] == contexto["esperadas"]


@then("the rate it tolerated is below the umbral, and one more would have been above it")
def _el_umbral_esta_justo_encima(contexto):
    """El control positivo del contrapeso: sin él, «nada se rechaza» lo
    cumpliría también una tasa del 1 %, y el escenario no diría nada sobre
    dónde está el listón. 289/291 pasa; 290/291 no."""
    leidos = contexto["esperadas"]
    cuarentenados = contexto["cuarentenados"]
    assert cuarentenados <= proyeccion.UMBRAL_CUARENTENA * leidos
    assert not (cuarentenados + 1 <= proyeccion.UMBRAL_CUARENTENA * leidos)


@then(
    parsers.parse(
        "L0 declares {registros:d} registros and {descartados:d} descartados over "
        "{recibidos:d} recibidos, and {total:d} is the total the fuente declared"
    )
)
def _el_volumen_con_su_denominador(contexto, registros, descartados, recibidos, total):
    conn = contexto["conn"]
    cobertura = paginas_redactadas.cobertura(conn, ventana=contexto["ventana"])
    conn.rollback()
    assert cobertura["registros"] == registros
    assert cobertura["descartados"] == descartados
    assert cobertura["recibidos"] == recibidos
    assert cobertura["total_elements"] == total
    contexto["cobertura"] = cobertura


@then(parsers.parse("concesion holds exactly the {cuantas:d} that L0 sostiene, counted against the table"))
def _l1_tiene_lo_que_l0_sostiene(contexto, cuantas):
    conn = contexto["conn"]
    vigentes = _contar(conn, "concesion", "WHERE valid_to IS NULL")
    conn.rollback()
    assert vigentes == cuantas == contexto["cobertura"]["registros"]


@then("the descartados are more than a third of the day, so the volume is not the total")
def _el_descarte_es_grande(contexto):
    """El control positivo de la población: si el descarte fuera
    despreciable, «el volumen lleva su denominador» pasaría con un volumen
    que ignorase el descarte. Aquí son 309 de 600."""
    cobertura = contexto["cobertura"]
    assert cobertura["descartados"] * 3 > cobertura["total_elements"]
    assert cobertura["registros"] != cobertura["total_elements"]


@then("L0 refuses to declare it, naming the ventana")
def _se_niega_nombrando_la_ventana(contexto):
    error = contexto.get("error")
    assert isinstance(error, paginas_redactadas.CoberturaIrreconciliable), contexto
    assert contexto["ventana"] in str(error)


@then("no smaller figure is returned in its place")
def _no_hay_cifra_menor(contexto):
    assert "cobertura" not in contexto


@then(
    "the leídos equal the nuevas plus sin cambios plus corregidas plus reparseadas "
    "plus cuarentenados"
)
def _la_reconciliacion_de_la_ventana(contexto):
    resumen = contexto["resumen"]
    assert resumen["leidos"] == (
        resumen["nuevas"]
        + resumen["sin_cambios"]
        + resumen["corregidas"]
        + resumen["reparseadas"]
        + resumen["cuarentenados"]
    )
    assert resumen["fallos"] == 0


@then(
    parsers.parse(
        "the reparto has población in two branches: {nuevas:d} nuevas and "
        "{cuarentenados:d} cuarentenados"
    )
)
def _el_reparto_tiene_dos_ramas(contexto, nuevas, cuarentenados):
    """El control positivo de la reconciliación: sin él la suma se cumple
    con `291 == 291 + 0 + 0 + 0 + 0` y no vigila ninguno de los otros
    cuatro sumandos."""
    resumen = contexto["resumen"]
    assert resumen["nuevas"] == nuevas
    assert resumen["cuarentenados"] == cuarentenados
    assert resumen["fallos"] == 0


@then("the leídos are the registros L0 sostiene for the day, not a count of its own")
def _los_leidos_salen_de_l0(contexto):
    """La mitad que impide que la reconciliación se cumpla sola: un
    `leidos` producido por el propio bucle cuadraría con cualquier
    reparto. Se recuenta contra L0."""
    conn = contexto["conn"]
    cobertura = paginas_redactadas.cobertura(conn, ventana=contexto["ventana"])
    conn.rollback()
    assert contexto["resumen"]["leidos"] == cobertura["registros"]


# ---------------------------------------------------------------------------
# El único escenario que le pregunta a la fuente
# ---------------------------------------------------------------------------


@given("the live BDNS API", target_fixture="contexto")
def _dada_la_api_en_vivo():
    return {}


@when(
    parsers.parse(
        "the days {primero} and {segundo} are counted, one request each with a pause"
    ),
    target_fixture="contexto",
)
def _cuenta_los_dos_dias(primero, segundo):
    """Dos peticiones, de día y nunca de rango ancho, con pausa entre
    ellas: la fuente es un servicio público (restricción 13)."""
    with red_cliente.Cliente(reintentos=3, timeout=60.0) as cliente:
        mayor = bdns.contar_dia(cliente, date.fromisoformat(primero))
        time.sleep(PAUSA_RED)
        segundo_conteo = bdns.contar_dia(cliente, date.fromisoformat(segundo))
    return {
        "medidos": {primero: mayor, segundo: segundo_conteo},
        "documentados": {primero: MEGA_DIA_REGISTROS, segundo: SEGUNDO_DIA_REGISTROS},
    }


@then("both counts are non-negative integers")
def _los_dos_son_enteros(contexto):
    for dia, conteo in contexto["medidos"].items():
        assert isinstance(conteo, int) and not isinstance(conteo, bool), (dia, conteo)
        assert conteo >= 0, (dia, conteo)


@then(parsers.parse("{mayor} is strictly bigger than {menor}"))
def _el_mega_dia_es_el_mayor(contexto, mayor, menor):
    """**La relación, no el cardinal.** El spec nombraba 2025-12-01 como el
    día de la carga máxima y su cifra era exacta, que es por lo que nadie
    lo cazó. Lo que esta unidad corrigió es cuál de los dos es el mayor, y
    eso es lo que se afirma: si un día dejara de serlo, el criterio de la
    unidad estaría mal y hay que enterarse."""
    assert contexto["medidos"][mayor] > contexto["medidos"][menor], contexto["medidos"]


@then("each count is reported against its documented figure, drift above 5 per cent warned")
def _informa_la_deriva(contexto):
    """Informa, no falla: BDNS declara sus datos *de naturaleza dinámica*,
    así que un cardinal absoluto se pondría rojo por motivos correctos,
    se silenciaría y dejaría de proteger nada. Sólo una relación rota
    falla un escenario."""
    for dia, medido in contexto["medidos"].items():
        documentado = contexto["documentados"][dia]
        deriva = abs(medido - documentado) / documentado
        if deriva > DERIVA_TOLERADA:
            warnings.warn(
                f"deriva de {dia}: documentado {documentado}, medido {medido} "
                f"({deriva:.1%})",
                UserWarning,
                stacklevel=1,
            )
        assert documentado > 0
