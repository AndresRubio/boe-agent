"""Tests del conductor de proyección L0 -> L1 (`boe_agent.comandos.proyeccion`).

Este es el módulo que demuestra el criterio de aceptación de la unidad:
*"los registros en cuarentena se reprocesan desde L0 sin ninguna llamada de
red"*. Por eso hay dos clases de test aquí que no aparecen en `test_l0.py`
ni en `test_l1.py`:

- `TestSinRedEstructural`, que hoy sólo fija la firma: ninguna función
  pública recibe un `Cliente` ni una sesión. Las importaciones del módulo las
  lee `tests/apoyo/test_escaner_red.py::TestFormasPermitidas`, y lo que de
  verdad carga Python al importarlo, `TestPurezaEstructural` (decisión B,
  2026-10-15). El escáner (`nombres_de_red_importados`) ya no vive aquí: la versión que este fichero escribió en la unidad 4
  sólo miraba el último segmento del nombre importado y dejaba pasar
  `import socket`, `from socket import socket as _sock` e `import
  http.client` -- instancia #21 de `PROGRESS.md` §13, cerrada en la
  limpieza de la unidad 5 consolidando las cuatro copias que había en el
  árbol (`tests/apoyo/escaner_red.py`, que explica la historia completa) en una
  sola, importada aquí y en los otros tres ficheros que la necesitan.
- `TestReconciliacion`, que cuadra los registros leídos de L0 contra la
  suma de los cuatro contadores de estado más las cuarentenas: la firma de
  `concesiones_versionadas.guardar_concesiones` hace obligatorio el callback de cuarentena
  precisamente para que esa suma no pueda dejar de cuadrar en silencio.

Las `Concesion`/registros de estos tests salen del fixture real
(`tests/fixtures/concesiones_2026-09-03.json`, 291 organizaciones) y de la
taxonomía real (`tests/fixtures/instrumentos.json`), no de diccionarios
escritos a mano -- igual que `test_l1.py`.
"""

import ast
import itertools
import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from tests.apoyo import servidor_concesiones
from tests.apoyo.conexiones import abrir_sin_cerrojo
from tests.apoyo.registro import capturado

from boe_agent.comandos import proyeccion, proyeccion_de_corrida
from boe_agent.db import conteos, mermas, paginas_redactadas, concesiones_versionadas, taxonomias
from boe_agent.db.concesiones_versionadas import ProcedenciaL0
from boe_agent.db.conteos import TotalObservado
from boe_agent.db.mermas import RecorteProyectado
from boe_agent.db.paginas_redactadas import Declaracion, hash_canonico, serializar_canonico
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import (
    Concesion,
    PersonaFisicaEnL1,
    TaxonomiaInstrumentosVacia,
    indice_de_instrumentos,
    parsear,
)
from boe_agent.comandos.proyeccion import (
    ESPERA_PARA_CONFIRMAR,
    ResultadoVentana,
    aceptacion_cubre_el_recorte,
    ancla_de_la_merma,
    lapidas_consentidas,
    merma_confirmada,
    proyectar,
    proyectar_ventana,
    reprocesar_cuarentena,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: El día del fixture, tal y como lo usan test_l0.py/test_l1.py.
VENTANA = servidor_concesiones.DIA.isoformat()
PAGE_SIZE = 200
#: El instante de L0 que se da a lo sembrado a mano (`procedencia_por_id` es
#: obligatorio desde RV-3).
INSTANTE_L0 = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)
SOURCE_URL_BASE = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?page={pagina}&pageSize=200&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
)

#: El id de "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN " en
#: `tests/fixtures/instrumentos.json`. Medido: 289 de los 291 registros de
#: organización del fixture lo usan (los otros 2 son GARANTÍA) -- excluir
#: esta fila de la taxonomía es lo que fuerza la cuarentena masiva del
#: escenario "cuarentena y reproceso".
ID_INSTRUMENTO_SUBVENCION = 1


class EspiaSQL:
    """Registra cada sentencia que se ejecuta contra Postgres.

    Copia de `tests/db/test_concesiones_versionadas.py` -- que a su vez lo copió de
    `tests/db/test_paginas_redactadas.py` ampliándolo con `executemany` --, por el criterio
    de esta casa: los ficheros de test no son una librería compartida y
    una dependencia entre tandas rompería una por un cambio pensado para
    la otra (ver la cabecera de `tests/bdd/test_proyeccion.py`).

    Lo que cambia aquí no es el espía sino **dónde se pone**: alrededor
    de `proyectar_ventana` entero y no de una llamada al almacén. Esa es
    toda la diferencia entre la propiedad que `test_l1.py` demuestra y la
    que la revisión de rama completa encontró incumplida."""

    def __init__(self, monkeypatch):
        self.sentencias: list[str] = []
        original_execute = psycopg.Cursor.execute
        original_executemany = psycopg.Cursor.executemany

        def _texto(cur, query) -> str:
            return query if isinstance(query, str) else query.as_string(cur)

        def espiar(cur, query, params=None, **kwargs):
            self.sentencias.append(_texto(cur, query))
            return original_execute(cur, query, params, **kwargs)

        def espiar_muchos(cur, query, params_seq, **kwargs):
            self.sentencias.append(_texto(cur, query))
            return original_executemany(cur, query, params_seq, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", espiar)
        monkeypatch.setattr(psycopg.Cursor, "executemany", espiar_muchos)

    def de_tipo(self, verbo: str) -> list[str]:
        return [s for s in self.sentencias if s.lstrip().upper().startswith(verbo)]

    def escrituras(self) -> list[str]:
        return self.de_tipo("INSERT") + self.de_tipo("UPDATE") + self.de_tipo("DELETE")


def _ultimo_valor_de_la_secuencia(conn) -> int:
    """`cuarentena_id_seq.last_value`. Un `INSERT ... ON CONFLICT DO
    NOTHING` que no inserta nada **consume igualmente** un valor de la
    identidad, así que esto ve lo que el recuento de filas no ve: la
    revisión midió `last_value` pasando de 289 a 578 en una ventana
    estable."""
    with conn.cursor() as cur:
        cur.execute("SELECT last_value FROM cuarentena_id_seq")
        (valor,) = cur.fetchone()
    return valor


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


def _cargar_json(nombre: str) -> list[dict]:
    return json.loads((FIXTURES / f"{nombre}.json").read_bytes().decode("utf-8"))


def _cargar_fixture_en_l0(conn, *, page_size: int = PAGE_SIZE) -> None:
    """Carga las tres páginas reales del fixture en L0 con
    `paginas_redactadas.guardar_pagina`, como hace `tests/db/test_paginas_redactadas.py`: cada página se
    filtra antes de guardarse (L0 nunca admite una persona física) y el
    número de descartes se guarda aparte."""
    registros = servidor_concesiones.registros_del_dia()
    total = len(registros)
    pagina = 0
    inicio = 0
    while inicio < total:
        trozo = registros[inicio : inicio + page_size]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=page_size,
            pagina=pagina,
            total_elements=total,
            registros=supervivientes,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=pagina),
        )
        inicio += page_size
        pagina += 1


def _cargar_taxonomia_instrumentos(
    conn,
    *,
    excluir_ids: frozenset[int] = frozenset(),
    redactar: dict[int, str] | None = None,
) -> None:
    """Carga la taxonomía `instrumentos` por el camino soportado
    (`taxonomias.cargar`), opcionalmente sin algunas filas o con la
    descripción de alguna reescrita.

    `redactar` es la vía realista de la revisión de rama completa: BDNS no
    retira una fila de la taxonomía, la **corrige** -- y una palabra
    distinta en la descripción es exactamente la inestabilidad de texto
    libre que `_normalizar_instrumento` existe para absorber cuando es de
    mayúsculas o espacios, y que no puede absorber cuando es una palabra
    de verdad."""
    registros = [r for r in _cargar_json("instrumentos") if r["id"] not in excluir_ids]
    if redactar:
        registros = [
            {**r, "descripcion": redactar.get(r["id"], r["descripcion"])} for r in registros
        ]
    taxonomias.cargar(conn, "instrumentos", registros, source_url="https://fixture/instrumentos")


#: La descripción de `ID_INSTRUMENTO_SUBVENCION` con **una palabra**
#: cambiada, tal y como la revisión de rama completa disparó el Critical
#: 1. No es una mayúscula ni un espacio de más: `_normalizar_instrumento`
#: absorbe esos dos, y el registro seguiría emparejando.
DESCRIPCION_SUBVENCION_CORREGIDA = (
    "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPARTIDA "
)


#: Una ventana distinta de la del fixture, para los escenarios que
#: necesitan un día **pequeño** de verdad -- la merma se juzga en
#: porcentaje, y con 291 registros no se puede montar "un día que pierde
#: 9 de 10" sin fabricar 261 desapariciones que nadie está probando.
VENTANA_PEQUENA = "2026-09-04"


def _cargar_dia_pequeno_en_l0(
    conn, *, ventana: str, cuantos: int, descartados: int = 0
) -> list[int]:
    """Escribe en L0 una observación nueva de la única página de
    `ventana` con los `cuantos` primeros registros de organización del
    fixture, con su `fechaConcesion` reescrita a `ventana`.

    `total_elements` va igual a `cuantos + descartados` (las personas físicas
    que la fuente declara y L0 no guarda), que es lo que hace que el recorte
    vigente de `paginas_redactadas._recorte_vigente` cuadre: lo que se simula es
    una fuente que publica menos registros para ese día, no una lectura
    incompleta de los mismos. Devuelve los `id` escritos.

    Llamarla dos veces con distinto `cuantos` es la forma reproducible de
    una ventana que **mengua**, sin tocar la base a mano."""
    registros = [
        {**r, "fechaConcesion": ventana}
        for r in servidor_concesiones.registros_del_dia()
        if not es_persona_fisica(r)
    ][:cuantos]
    paginas_redactadas.guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=ventana,
        page_size=PAGE_SIZE,
        pagina=0,
        total_elements=len(registros) + descartados,
        registros=registros,
        descartados=descartados,
        source_url=SOURCE_URL_BASE.format(pagina=0),
    )
    conn.commit()
    return [r["id"] for r in registros]


def _indice_instrumentos_fixture() -> dict[str, int]:
    """El índice completo, construido en Python y no leído de la base: lo
    usan los tests que fabrican una `Concesion` de prueba directamente
    (sin pasar por el conductor), igual que `test_l1.py`."""
    return indice_de_instrumentos([(t["id"], t["descripcion"]) for t in _cargar_json("instrumentos")])


def _concesion_de_prueba(*, id_: int, fecha_concesion: date) -> Concesion:
    """Una `Concesion` válida y real -- salida de `parsear` sobre un
    registro del fixture, no construida campo a campo -- con `id` y
    `fecha_concesion` sustituidos. Sirve para sembrar L1 con una versión
    vigente de una ventana que L0 no sostiene, que es justo lo que exige
    probar `LoteVacio`."""
    plantilla = next(
        r for r in servidor_concesiones.registros_del_dia() if not es_persona_fisica(r)
    )
    registro = {**plantilla, "id": id_, "fechaConcesion": fecha_concesion.isoformat()}
    resultado = parsear(registro, instrumentos=_indice_instrumentos_fixture())
    assert isinstance(resultado, Concesion), resultado
    return resultado


def _rechazo_inesperado(rechazo) -> None:
    raise AssertionError(
        f"cuarentenar invocado inesperadamente para {rechazo!r}: este test "
        f"siembra una Concesion ya válida, así que no debería haber ningún "
        f"rechazo que cuarentenar"
    )


def _sembrar_vigente(conn, *, id_: int, fecha_concesion: date, ventana: str) -> None:
    concesion = _concesion_de_prueba(id_=id_, fecha_concesion=fecha_concesion)
    concesiones_versionadas.guardar_concesiones(
        conn,
        ventana=ventana,
        concesiones=[concesion],
        procedencia_por_id={concesion.id: ProcedenciaL0("https://fixture/manual", INSTANTE_L0)},
        cuarentenar=_rechazo_inesperado,
        ids_cuarentenados=(),
        lapidas_consentidas=0,
    )
    conn.commit()


def _duplicar_id_en_l0(conn, *, pagina: int = 0, page_size: int = PAGE_SIZE) -> None:
    """Reescribe `pagina` en L0 (una observación nueva) con dos
    supervivientes distintos que comparten `id`. Es la vía más directa
    -- sin tocar la base a mano -- para que `concesiones_versionadas.guardar_concesiones` lance
    `FilaIncoherente` por "el lote trae el mismo id repetido": no hace
    falta ninguna violación de esquema, sólo dos registros de la fuente
    con el mismo `id`."""
    trozo = servidor_concesiones.registros_del_dia()[pagina * page_size : (pagina + 1) * page_size]
    supervivientes = [r for r in trozo if not es_persona_fisica(r)]
    descartados = len(trozo) - len(supervivientes)
    duplicados = [dict(r) for r in supervivientes]
    duplicados[1]["id"] = duplicados[0]["id"]
    paginas_redactadas.guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=VENTANA,
        page_size=page_size,
        pagina=pagina,
        total_elements=servidor_concesiones.TOTAL,
        registros=duplicados,
        descartados=descartados,
        source_url=SOURCE_URL_BASE.format(pagina=pagina),
    )


def _plantar_persona_fisica_en_l0(conn, *, pagina: int = 0, page_size: int = PAGE_SIZE) -> None:
    """Escribe una observación nueva de `pagina` en `l0_paginas` **sin
    pasar por `paginas_redactadas.guardar_pagina`** -- con un beneficiario enmascarado
    colado entre los supervivientes.

    Es la única manera de reproducir el escenario que protege
    `PersonaFisicaEnL1`: un filtro de una capa anterior que falló.
    `paginas_redactadas.guardar_pagina` normal lo rechaza siempre (`PersonaFisicaEnL0`,
    comprobado en `tests/db/test_paginas_redactadas.py`), así que probar esta guarda del
    conductor exige escribir la fila directamente, simulando justo el bug
    -- "el filtro no se aplicó" -- que la excepción documenta.

    Las cifras (`registros`, `registros_descartados`, `total_elements`) se
    dejan exactamente como estaban: sólo se sustituye el `beneficiario` de
    un superviviente por uno enmascarado, así que la contabilidad de
    `paginas_redactadas._recorte_vigente` sigue cuadrando (nada cambia en los conteos, sólo
    en el contenido de una fila)."""
    trozo = servidor_concesiones.registros_del_dia()[pagina * page_size : (pagina + 1) * page_size]
    supervivientes = [r for r in trozo if not es_persona_fisica(r)]
    descartados = len(trozo) - len(supervivientes)
    contaminados = [
        {**supervivientes[0], "beneficiario": "*1234567X NOMBRE ENMASCARADO"},
        *supervivientes[1:],
    ]
    canonico = serializar_canonico(contaminados)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_paginas (fuente, endpoint, ventana, pagina, page_size, "
            "total_elements, contenido, content_hash, registros, registros_descartados, "
            "source_url, parser_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                paginas_redactadas.FUENTE_BDNS,
                bdns.ENDPOINT_CONCESIONES,
                VENTANA,
                pagina,
                page_size,
                servidor_concesiones.TOTAL,
                canonico,
                hash_canonico(canonico),
                len(contaminados),
                descartados,
                SOURCE_URL_BASE.format(pagina=pagina),
                paginas_redactadas.PARSER_VERSION,
            ),
        )
    conn.commit()


def _cargar_fixture_en_l0_con_convocatoria_nul(conn, *, page_size: int = PAGE_SIZE) -> int:
    """Como `_cargar_fixture_en_l0`, con un byte NUL colado en el
    `convocatoria` de la primera organización del fixture.

    El parser (`parseo.concesiones.parsear`) no comprueba NUL en ningún
    campo de texto -- sólo lo hace `concesiones_versionadas._revisar_escribible`, el espejo del
    almacén -- así que este registro sale de `parsear` como una
    `Concesion` perfectamente válida y es `guardar_concesiones` quien la
    aparta como `Rechazo`. Es el único camino reproducible -- sin escribir
    SQL a mano -- para un `Rechazo` genuino del almacén (no del parser),
    que es justo lo que hace falta para que un test de reconciliación
    ejercite de verdad el término `len(reparto['rechazos'])`: en todos
    los demás escenarios de este fichero vale cero, y una fórmula que se
    olvidase de sumarlo pasaría desapercibida sobre ellos.

    Devuelve el `id` del registro contaminado."""
    registros = servidor_concesiones.registros_del_dia()
    id_contaminado = next(r["id"] for r in registros if not es_persona_fisica(r))
    registros = [
        {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == id_contaminado else r
        for r in registros
    ]
    total = len(registros)
    pagina = 0
    inicio = 0
    while inicio < total:
        trozo = registros[inicio : inicio + page_size]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=page_size,
            pagina=pagina,
            total_elements=total,
            registros=supervivientes,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=pagina),
        )
        inicio += page_size
        pagina += 1
    return id_contaminado


def _suma_ayuda_equivalente_del_fixture() -> Decimal:
    registros = servidor_concesiones.registros_del_dia()
    orgs = [r for r in registros if not es_persona_fisica(r)]
    total = Decimal(0)
    for r in orgs:
        total += Decimal(str(r["ayudaEquivalente"]))
    return total


def _fila_de_cuarentena(conn, id_cuarentena: int) -> concesiones_versionadas.FilaCuarentena:
    """Una fila de `cuarentena` por su `id`, resuelta o no: `cuarentena_pendiente`
    sólo devuelve las abiertas, y lo que se mira aquí es cómo se cerró una."""
    columnas = ", ".join(concesiones_versionadas.FilaCuarentena._fields)
    with conn.cursor() as cur:
        cur.execute(f"SELECT {columnas} FROM cuarentena WHERE id = %s", (id_cuarentena,))
        return concesiones_versionadas.FilaCuarentena(*cur.fetchone())


def _exigir_sustituida(conn, id_cuarentena: int) -> None:
    """B3: cerrada, y cerrada como SUSTITUIDA -- con la nota detrás de su
    `detalle` --, no como admitida."""
    fila = _fila_de_cuarentena(conn, id_cuarentena)
    assert fila.resuelta_en is not None, f"la fila {id_cuarentena} sigue abierta"
    assert fila.detalle.endswith(concesiones_versionadas.NOTA_SUSTITUIDA), fila.detalle


def _exigir_admitida(conn, id_cuarentena: int) -> None:
    """Cerrada como ADMITIDA: `resuelta_en` puesto y ninguna nota de sustituida."""
    fila = _fila_de_cuarentena(conn, id_cuarentena)
    assert fila.resuelta_en is not None, f"la fila {id_cuarentena} sigue abierta"
    assert concesiones_versionadas.NOTA_SUSTITUIDA not in fila.detalle, fila.detalle


@pytest.mark.db
class TestExtremoAExtremo:
    """Criterio 1 del brief: el fixture entero, de L0 a L1, con la
    taxonomía completa."""

    def test_carga_completa_produce_291_vigentes_sin_cuarentena(self, conn):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado == ResultadoVentana(
            ventana=VENTANA,
            leidos=291,
            nuevas=291,
            sin_cambios=0,
            corregidas=0,
            reparseadas=0,
            desplazadas=0,
            lapidas=0,
            cuarentenados=0,
            reabiertas=0,
            sustituidas=0,
        )
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []

        with conn.cursor() as cur:
            cur.execute("SELECT SUM(ayuda_equivalente) FROM concesion WHERE valid_to IS NULL")
            (suma,) = cur.fetchone()
        assert suma == _suma_ayuda_equivalente_del_fixture()


@pytest.mark.db
class TestLapidas:
    """Revisión, I-4: ningún test observaba `lapidas` distinto de cero a
    través del conductor -- fijar el campo a `0` en `proyectar_ventana`
    dejaba la tanda entera en verde. La Global Constraint 4 ("una
    desaparición es una lápida, nunca un DELETE") es justo lo que este
    campo tiene que propagar desde `concesiones_versionadas.guardar_concesiones`."""

    def test_un_registro_que_desaparece_de_l0_pone_lapida_y_se_observa_en_el_resultado(self, conn):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)

        # Una nueva observación de las TRES páginas, todas declarando el
        # mismo total_elements reducido en uno: encoger una sola página
        # sin re-declarar las demás rompería `paginas_redactadas._recorte_vigente` (los
        # `total_elements` de las páginas vigentes dejarían de coincidir).
        registros = servidor_concesiones.registros_del_dia()
        nuevo_total = len(registros) - 1
        id_desaparecido = None
        pagina = 0
        inicio = 0
        while inicio < len(registros):
            trozo = registros[inicio : inicio + PAGE_SIZE]
            if pagina == 0:
                idx_ultimo_superviviente = max(
                    i for i, r in enumerate(trozo) if not es_persona_fisica(r)
                )
                id_desaparecido = trozo[idx_ultimo_superviviente]["id"]
                trozo = trozo[:idx_ultimo_superviviente] + trozo[idx_ultimo_superviviente + 1 :]
            supervivientes = [r for r in trozo if not es_persona_fisica(r)]
            descartados = len(trozo) - len(supervivientes)
            paginas_redactadas.guardar_pagina(
                conn,
                fuente=paginas_redactadas.FUENTE_BDNS,
                endpoint=bdns.ENDPOINT_CONCESIONES,
                ventana=VENTANA,
                page_size=PAGE_SIZE,
                pagina=pagina,
                total_elements=nuevo_total,
                registros=supervivientes,
                descartados=descartados,
                source_url=SOURCE_URL_BASE.format(pagina=pagina),
            )
            inicio += PAGE_SIZE
            pagina += 1
        assert id_desaparecido is not None

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.leidos == 290
        assert resultado.lapidas == 1
        assert resultado.nuevas == 0
        assert resultado.corregidas == 0
        assert resultado.reparseadas == 0
        assert resultado.cuarentenados == 0

        vigentes_ids = {f["id"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert id_desaparecido not in vigentes_ids
        assert len(vigentes_ids) == 290


@pytest.mark.db
class TestUnaCuarentenaDelParserNoEntierraElRegistro:
    """Revisión de rama completa, **Critical 1**. La propiedad es *"un
    registro que la fuente sigue publicando no recibe lápida"*, y vivía
    entera en la costura: `concesiones_versionadas.guardar_concesiones` sólo puede proteger los
    ids que le pasan, y el conductor no le nombraba los que el parser
    había apartado. Ninguna revisión de una sola tarea podía verlo.

    El disparador es el que la revisión midió, por el camino soportado y
    sin SQL a mano: BDNS reescribe **una palabra** de la descripción de un
    instrumento y `taxonomias.cargar` la aplica como un `modificados: 1`
    perfectamente normal."""

    def test_una_taxonomia_que_retrocede_no_pone_289_lapidas(self, conn):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        primera = proyectar_ventana(conn, ventana=VENTANA)
        assert primera.nuevas == 291

        _cargar_taxonomia_instrumentos(
            conn,
            redactar={ID_INSTRUMENTO_SUBVENCION: DESCRIPCION_SUBVENCION_CORREGIDA},
        )

        segunda = proyectar_ventana(conn, ventana=VENTANA)

        assert segunda.cuarentenados == 289
        assert segunda.lapidas == 0
        # Lo que la revisión midió aquí: 2. El importe del día seguía
        # cuadrando sólo para dos registros y la reconciliación decía
        # True igualmente, porque `lapidas` queda fuera de esa suma.
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291
        assert segunda.leidos == (
            segunda.nuevas
            + segunda.sin_cambios
            + segunda.corregidas
            + segunda.reparseadas
            + segunda.desplazadas
            + segunda.cuarentenados
        )

    def test_y_por_eso_no_fabrica_289_primeras_apariciones(self, conn):
        """El agravante del hallazgo, que es lo que de verdad duele: con
        las lápidas puestas, arreglar la taxonomía devolvía los 289 como
        `nuevas` y cada id quedaba con dos versiones -- una enterrada
        afirmando que la fuente dejó de publicarlo, y otra afirmando que
        apareció por primera vez. Ninguna de las dos ocurrió."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        _cargar_taxonomia_instrumentos(
            conn,
            redactar={ID_INSTRUMENTO_SUBVENCION: DESCRIPCION_SUBVENCION_CORREGIDA},
        )
        proyectar_ventana(conn, ventana=VENTANA)

        _cargar_taxonomia_instrumentos(conn)  # la fuente deshace la corrección
        tercera = proyectar_ventana(conn, ventana=VENTANA)

        assert tercera.nuevas == 0
        assert tercera.sin_cambios == 291
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM concesion WHERE fecha_concesion = %s", (VENTANA,)
            )
            (versiones,) = cur.fetchone()
            cur.execute(
                "SELECT count(*) FROM concesion WHERE fecha_concesion = %s "
                "AND valid_to IS NOT NULL",
                (VENTANA,),
            )
            (enterradas,) = cur.fetchone()
        assert versiones == 291, "una versión por registro, ni una fabricada"
        assert enterradas == 0

    def test_un_rechazo_del_almacen_tampoco_entierra_su_id(self, conn):
        """La mitad que `concesiones_versionadas.py` ya protegía, aquí atravesando el conductor
        para que las dos queden ejercitadas por el mismo camino: un
        `Rechazo` del ALMACÉN (un NUL que el parser no mira) deja vivo el
        `id` con su versión anterior."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        id_contaminado = _cargar_fixture_en_l0_con_convocatoria_nul(conn)

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.cuarentenados == 1
        assert resultado.lapidas == 0
        assert id_contaminado in {f["id"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}


class TestMermaConfirmada:
    """`merma_confirmada` (diseño B6 §2.2), la regla pura: una observación
    completa del libro declara el total del recorte `ESPERA_PARA_CONFIRMAR` o más
    después de su página más nueva."""

    T0 = datetime(2026, 11, 14, 8, 0, tzinfo=timezone.utc)
    DECLARACION = Declaracion(total_elements=1, observada_en=T0, total_anterior=10)

    def _fila(self, despues: timedelta, total: int | None, accion: str = conteos.ACCION_SIN_CAMBIOS):
        return TotalObservado(self.T0 + despues, total, accion)

    def test_la_espera_son_doce_horas(self):
        """La cifra del diseño (DB6-3): 24 h perdería a un re-barrido diario que
        arranca unos minutos antes que el de ayer."""
        assert ESPERA_PARA_CONFIRMAR == timedelta(hours=12)

    def test_una_sonda_con_el_mismo_total_doce_horas_despues_confirma(self):
        assert merma_confirmada(self.DECLARACION, [self._fila(timedelta(hours=13), 1)])

    def test_justo_a_las_doce_horas_confirma_y_un_segundo_antes_no(self):
        justo = self._fila(ESPERA_PARA_CONFIRMAR, 1)
        antes = self._fila(ESPERA_PARA_CONFIRMAR - timedelta(seconds=1), 1)
        assert merma_confirmada(self.DECLARACION, [justo])
        assert not merma_confirmada(self.DECLARACION, [antes])

    def test_la_unica_sonda_posterior_demasiado_pronto_no_confirma(self):
        assert not merma_confirmada(self.DECLARACION, [self._fila(timedelta(minutes=1), 1)])

    def test_confirman_las_tres_acciones_completas_y_no_el_fallo(self):
        """DB6-13: sólo una observación completa confirma. Un `fallo` con el
        mismo total no basta: su recorrido no escribió nada o no terminó."""
        for accion in (conteos.ACCION_SIN_CAMBIOS, conteos.ACCION_REPAGINADA, conteos.ACCION_INGERIDA):
            assert merma_confirmada(self.DECLARACION, [self._fila(timedelta(hours=13), 1, accion)])
        fallo = self._fila(timedelta(hours=13), 1, conteos.ACCION_FALLO)
        assert not merma_confirmada(self.DECLARACION, [fallo])

    def test_el_conjunto_de_acciones_que_confirman_es_el_del_libro(self):
        """Una sola definición (`conteos.ACCIONES_COMPLETAS`), también para lo que
        caduca un 0 aceptado (`db/mermas.py`): no dos conjuntos que puedan divergir."""
        assert proyeccion.ACCIONES_QUE_CONFIRMAN is conteos.ACCIONES_COMPLETAS
        assert conteos.ACCIONES_COMPLETAS == {
            conteos.ACCION_SIN_CAMBIOS, conteos.ACCION_REPAGINADA, conteos.ACCION_INGERIDA
        }

    def test_una_fila_con_otro_total_no_bloquea(self):
        """El parpadeo que la revisión encontró (S-1): una fila con otro total no
        impide que una posterior confirme."""
        filas = [
            self._fila(timedelta(hours=1), 3, conteos.ACCION_FALLO),
            self._fila(timedelta(hours=13), 5),
            self._fila(timedelta(hours=25), 1),
        ]
        assert merma_confirmada(self.DECLARACION, filas)
        assert not merma_confirmada(self.DECLARACION, filas[:2])

    def test_una_fila_sin_total_no_cuenta(self):
        fallida = self._fila(timedelta(hours=13), None, conteos.ACCION_FALLO)
        buena = self._fila(timedelta(hours=14), 1)
        assert not merma_confirmada(self.DECLARACION, [fallida])
        assert merma_confirmada(self.DECLARACION, [fallida, buena])

    def test_sin_declaracion_o_sin_filas_no_confirma(self):
        assert not merma_confirmada(None, [self._fila(timedelta(hours=13), 1)])
        assert not merma_confirmada(self.DECLARACION, [])


class TestAnclaDeLaMerma:
    """`ancla_de_la_merma` (diseño B6 §2.2, DB6-11): el recorte que leyó la última
    proyección confirmada y, sin él, el total anterior de L0."""

    T0 = TestMermaConfirmada.T0

    def test_manda_el_ultimo_recorte_proyectado(self):
        declaracion = Declaracion(total_elements=1, observada_en=self.T0, total_anterior=10)
        assert ancla_de_la_merma(RecorteProyectado(200, self.T0), declaracion) == 200

    def test_sin_recorte_proyectado_es_el_total_anterior(self):
        declaracion = Declaracion(total_elements=1, observada_en=self.T0, total_anterior=10)
        assert ancla_de_la_merma(None, declaracion) == 10
        sin_anterior = declaracion._replace(total_anterior=None)
        assert ancla_de_la_merma(None, sin_anterior) is None
        assert ancla_de_la_merma(None, None) is None


class TestLapidasConsentidas:
    """`lapidas_consentidas` (diseño B6 §2.2), la cota pura: el ancla menos el total
    del recorte cuando la merma está confirmada y el ancla es mayor, y 0 si no."""

    T0 = TestMermaConfirmada.T0

    def _sonda(self, total: int) -> list[TotalObservado]:
        return [TotalObservado(self.T0 + timedelta(hours=13), total, conteos.ACCION_SIN_CAMBIOS)]

    def _declaracion(self, total: int) -> Declaracion:
        return Declaracion(total_elements=total, observada_en=self.T0, total_anterior=None)

    def test_las_secuencias_del_diseno(self):
        """10, 3 y 5 antes de confirmar da 5; 100, 10 y 8 da 92; 300, 100 y 200
        aplicados y después 190 da 10: el ancla es lo último que se proyectó."""
        assert lapidas_consentidas(self._declaracion(5), 10, self._sonda(5)) == 5
        assert lapidas_consentidas(self._declaracion(8), 100, self._sonda(8)) == 92
        assert lapidas_consentidas(self._declaracion(190), 200, self._sonda(190)) == 10

    def test_sin_confirmar_es_cero(self):
        declaracion = self._declaracion(1)
        assert lapidas_consentidas(declaracion, 10, []) == 0
        pronto = [TotalObservado(self.T0 + timedelta(minutes=1), 1, conteos.ACCION_SIN_CAMBIOS)]
        assert lapidas_consentidas(declaracion, 10, pronto) == 0
        assert lapidas_consentidas(declaracion, 10, self._sonda(5)) == 0

    def test_sin_ancla_o_sin_bajada_es_cero(self):
        """Una ventana cuyo total no bajó desde la última proyección conserva sus
        dos guardas por muchas sondas que coincidan."""
        assert lapidas_consentidas(None, 10, self._sonda(1)) == 0
        for ancla in (None, 1, 0):
            assert lapidas_consentidas(self._declaracion(1), ancla, self._sonda(1)) == 0, ancla
        assert lapidas_consentidas(self._declaracion(1), 2, self._sonda(1)) == 1


@pytest.mark.db
class TestVentanaMenguada:
    """La red que acompaña al arreglo de Critical 1, hermana de
    `taxonomias.LoteMenguado`: `ids_cuarentenados` cierra **el mecanismo
    que se midió**, y esto cierra el tamaño del daño venga por donde
    venga. Es la diferencia entre arreglar el caso conocido y vigilar la
    propiedad."""

    def test_un_dia_que_pierde_casi_todo_no_se_entierra(self, conn):
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)

        with pytest.raises(concesiones_versionadas.VentanaMenguada) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "9 de las 10" in str(excinfo.value)
        # Y no se escribe nada: la ventana se queda como estaba, con sus
        # diez vigentes, no con una.
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def _ultima_pagina_vista(self, conn) -> datetime:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT max(fetched_at) FROM l0_paginas WHERE ventana = %s",
                (VENTANA_PEQUENA,),
            )
            (visto,) = cur.fetchone()
        return visto

    def _sondar(
        self,
        conn,
        *,
        visto: datetime,
        despues: timedelta,
        total: int,
        accion: str = conteos.ACCION_SIN_CAMBIOS,
        error_accion: str | None = None,
    ) -> None:
        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=accion,
            total_elements=total,
            error_accion=error_accion,
            observado_en=visto + despues,
        )
        conn.commit()

    def test_una_merma_confirmada_pone_sus_lapidas(self, conn):
        """Diseño B6 §2.2: el recorrido propio es la primera observación y una
        sonda 13 h después que declara lo mismo, la segunda."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        visto = self._ultima_pagina_vista(conn)
        self._sondar(conn, visto=visto, despues=timedelta(minutes=1), total=1)
        self._sondar(conn, visto=visto, despues=timedelta(hours=13), total=1)

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 9
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 1

    def test_un_dia_que_encoge_en_dos_pasos_antes_de_confirmar_pone_sus_lapidas(
        self, conn
    ):
        """La revisión de la revisión final de B6: 10, luego 3 sin confirmar,
        luego 1 antes de que se confirmase el 3. La observación anterior sólo
        dice 3, pero el ancla es lo que leyó la última proyección (10), así que
        las nueve lápidas que L1 necesita entran y el día no se queda atascado
        (diseño B6 §2.2)."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=3)
        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        self._sondar(
            conn, visto=self._ultima_pagina_vista(conn), despues=timedelta(hours=13), total=1
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 9
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 1

    def test_una_fila_fallida_con_otro_total_no_bloquea_la_confirmacion(self, conn):
        """Revisión de B6, S-1: 10 a 1. Una hora después la fuente parpadea a 3 y
        el recorrido de ese 3 falla en su primera petición, así que L0 no cambia y
        el libro guarda un `fallo` con 3. La fuente vuelve a 1. Sólo las
        observaciones completas confirman (diseño B6 §2.2, DB6-13): el `fallo` ni
        confirma ni bloquea, y la sonda de 25 h confirma la merma."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        visto = self._ultima_pagina_vista(conn)
        self._sondar(
            conn, visto=visto, despues=timedelta(minutes=1), total=1,
            accion=conteos.ACCION_REPAGINADA,
        )
        self._sondar(
            conn, visto=visto, despues=timedelta(hours=1), total=3,
            accion=conteos.ACCION_FALLO, error_accion="ClienteParado: tope",
        )
        self._sondar(conn, visto=visto, despues=timedelta(hours=25), total=1)

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 9
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 1

    def test_una_sonda_posterior_con_otro_total_frena_la_confirmacion(self, conn):
        """Revisión de puerta de B6, SF-1: 10 a 4. Una sonda 13 h después confirma
        el 4, pero a las 20 h la fuente vuelve a declarar 10 y su recorrido falla,
        así que L0 no cambia y el libro guarda un `fallo` con 10. Lo último que dijo
        la fuente es 10: la merma no se aplica (diseño B6 §2.2). Cuando una
        observación completa más nueva vuelve a decir 4, sí."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=4)
        visto = self._ultima_pagina_vista(conn)
        self._sondar(conn, visto=visto, despues=timedelta(hours=13), total=4)
        self._sondar(
            conn, visto=visto, despues=timedelta(hours=20), total=10,
            accion=conteos.ACCION_FALLO, error_accion="ClienteParado: tope",
        )

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

        self._sondar(conn, visto=visto, despues=timedelta(hours=37), total=4)
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).lapidas == 6

    def test_una_merma_que_se_recupera_en_parte_antes_de_confirmar_pone_sus_lapidas(
        self, conn
    ):
        """Revisión de B6, S-2: 10, luego 3 sin confirmar, luego 5 (vuelven dos de
        los siete, ningún `id` nuevo). El ancla es lo que leyó la última
        proyección, 10, así que la cota es 5 y el día no se atasca (diseño B6
        §2.2)."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=3)
        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=5)
        self._sondar(
            conn, visto=self._ultima_pagina_vista(conn), despues=timedelta(hours=25), total=5
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 5
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 5

    def test_tras_una_merma_aplicada_un_entierro_de_nuestro_lado_vuelve_a_lanzar(
        self, conn
    ):
        """Revisión de B6, S-3: 10 a 1, confirmada y aplicada. Un mes después, con
        L0 igual, L1 sostiene cinco versiones de otros `id` bajo ese día (un
        entierro que viene de nuestro lado). La proyección que aplicó la merma
        dejó el ancla en 1, así que la cota vuelve a 0 y `VentanaMenguada` salta
        (diseño B6 §2.2)."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        visto = self._ultima_pagina_vista(conn)
        self._sondar(conn, visto=visto, despues=timedelta(hours=13), total=1)
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).lapidas == 9
        ajenas = [
            _concesion_de_prueba(
                id_=900_000_000 + i, fecha_concesion=date.fromisoformat(VENTANA_PEQUENA)
            )
            for i in range(5)
        ]
        concesiones_versionadas.guardar_concesiones(
            conn,
            ventana=VENTANA_PEQUENA,
            concesiones=ajenas,
            procedencia_por_id={
                c.id: ProcedenciaL0("https://fixture/manual", INSTANTE_L0) for c in ajenas
            },
            cuarentenar=_rechazo_inesperado,
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()
        self._sondar(conn, visto=visto, despues=timedelta(days=30), total=1)

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert {f["id"] for f in concesiones_versionadas.vigentes(
            conn, ventana=VENTANA_PEQUENA
        )} == {c.id for c in ajenas}

    def test_la_cota_parte_de_lo_ultimo_proyectado_y_no_del_mayor_dia_visto(self, conn):
        """Diseño B6 §2.2: 10, luego 2 (confirmada y aplicada), luego 9 (crece y se
        proyecta), luego ninguna organización y una persona física (total 1). El
        ancla es 9, lo que leyó la última proyección, así que la cota es 8 y el
        lote vacío sobre nueve vigentes se rechaza. El mayor día visto, 10, habría
        dado 9 y lo habría enterrado todo."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=2)
        self._sondar(
            conn, visto=self._ultima_pagina_vista(conn), despues=timedelta(hours=13), total=2
        )
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).lapidas == 8
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=9)
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).nuevas == 7
        self._guardar_pagina_sin_organizaciones(conn, descartados=1)
        self._sondar(
            conn, visto=self._ultima_pagina_vista(conn), despues=timedelta(hours=13), total=1
        )

        with pytest.raises(concesiones_versionadas.LoteVacio) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "admite 8 lápida(s)" in str(excinfo.value)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 9

    def _recortes_anotados(self, conn) -> list[tuple[int, datetime]]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT total_elements, observada_en FROM recorte_proyectado "
                "WHERE ventana = %s ORDER BY id",
                (VENTANA_PEQUENA,),
            )
            filas = cur.fetchall()
        conn.rollback()
        return filas

    def test_cada_proyeccion_confirmada_anota_su_recorte_una_vez(self, conn):
        """Diseño B6 §2.2: la proyección anota el recorte que leyó, y proyectar el
        mismo L0 otra vez no escribe otra fila."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        primera = self._ultima_pagina_vista(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert self._recortes_anotados(conn) == [(10, primera)]

        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=9)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        segunda = self._ultima_pagina_vista(conn)
        assert self._recortes_anotados(conn) == [(10, primera), (9, segunda)]
        assert mermas.ultimo_recorte_proyectado(
            conn, ventana=VENTANA_PEQUENA
        ) == RecorteProyectado(9, segunda)

    def test_una_proyeccion_que_no_se_confirma_no_anota_su_recorte(self, conn):
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert [total for total, _ in self._recortes_anotados(conn)] == [10]

    def test_un_recorte_sin_organizaciones_tambien_se_anota(self, conn):
        """El camino del lote vacío anota su recorte igual que el otro: una
        ventana sólo de personas físicas sobre una L1 vacía."""
        self._guardar_pagina_sin_organizaciones(conn, descartados=3)

        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert [total for total, _ in self._recortes_anotados(conn)] == [3]

    def test_una_merma_de_uno_confirmada_no_apaga_la_guarda_ante_un_entierro_mayor(
        self, conn
    ):
        """El defecto que la cota cierra (revisión final de B6): el día encogió en
        UN registro (11 a 10) y la sonda lo confirmó, pero L1 sostiene doce
        versiones de otros `id` que el lote no trae. Ninguna proyección ha anotado
        el recorte, así que el ancla es el total anterior de L0 (11) y la cota es
        una lápida: enterrarlas sigue siendo `VentanaMenguada` (diseño B6 §2.2)."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=11)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        ajenas = [
            _concesion_de_prueba(
                id_=900_000_000 + i, fecha_concesion=date.fromisoformat(VENTANA_PEQUENA)
            )
            for i in range(12)
        ]
        concesiones_versionadas.guardar_concesiones(
            conn,
            ventana=VENTANA_PEQUENA,
            concesiones=ajenas,
            procedencia_por_id={
                c.id: ProcedenciaL0("https://fixture/manual", INSTANTE_L0) for c in ajenas
            },
            cuarentenar=_rechazo_inesperado,
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()
        self._sondar(
            conn,
            visto=self._ultima_pagina_vista(conn),
            despues=timedelta(hours=13),
            total=10,
        )

        with pytest.raises(concesiones_versionadas.VentanaMenguada) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "admite 1 lápida(s)" in str(excinfo.value)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 12

    def test_una_merma_vista_una_vez_no_entierra(self, conn):
        """Sólo la sonda de un minuto después: no hay segunda observación."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        visto = self._ultima_pagina_vista(conn)
        self._sondar(conn, visto=visto, despues=timedelta(minutes=1), total=1)

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_una_ventana_estable_con_una_sonda_tardia_sigue_sin_enterrarse(self, conn):
        """Sin ancla no hay merma (diseño B6 §2.2): L0 de la ventana tiene una sola
        observación y ninguna proyección ha anotado su recorte, así que una sonda
        13 h después que coincide no confirma nada, y el entierro que viene de
        nuestro lado (doce versiones vigentes de otros `id`) sigue parado."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        ajenas = [
            _concesion_de_prueba(
                id_=900_000_000 + i, fecha_concesion=date.fromisoformat(VENTANA_PEQUENA)
            )
            for i in range(12)
        ]
        concesiones_versionadas.guardar_concesiones(
            conn,
            ventana=VENTANA_PEQUENA,
            concesiones=ajenas,
            procedencia_por_id={
                c.id: ProcedenciaL0("https://fixture/manual", INSTANTE_L0) for c in ajenas
            },
            cuarentenar=_rechazo_inesperado,
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()
        self._sondar(
            conn,
            visto=self._ultima_pagina_vista(conn),
            despues=timedelta(hours=13),
            total=10,
        )

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 12

    def _dejar_la_ventana_con_solo_personas_fisicas(
        self, conn, *, descartados: int, antes: int = 0
    ) -> None:
        """L1 con diez vigentes y después una observación más nueva de L0 sin
        ningún registro de organización: `descartados` personas físicas, el total
        cuadra y el recorte se lee como una lista vacía. `antes` son las personas
        físicas que la observación anterior declaraba además de las diez
        organizaciones: de ellas depende cuántos registros menos declaró la fuente."""
        _cargar_dia_pequeno_en_l0(
            conn, ventana=VENTANA_PEQUENA, cuantos=10, descartados=antes
        )
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        self._guardar_pagina_sin_organizaciones(conn, descartados=descartados)

    def _guardar_pagina_sin_organizaciones(self, conn, *, descartados: int) -> None:
        """Una observación nueva de la única página de la ventana con sólo
        `descartados` personas físicas: el recorte cuadra y se lee vacío."""
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_PEQUENA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=descartados,
            registros=[],
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )
        conn.commit()

    def test_un_dia_que_se_queda_sin_organizaciones_y_se_confirma_pone_todas_sus_lapidas(
        self, conn
    ):
        # De 13 registros declarados (diez organizaciones y tres personas) a 3:
        # la fuente declaró diez menos, tantas como lápidas pide el lote vacío.
        self._dejar_la_ventana_con_solo_personas_fisicas(
            conn, descartados=3, antes=3
        )
        self._sondar(
            conn,
            visto=self._ultima_pagina_vista(conn),
            despues=timedelta(hours=13),
            total=3,
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 10
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA) == []

    def test_un_dia_que_se_queda_sin_organizaciones_con_altas_a_la_vez_sigue_lanzando(
        self, conn
    ):
        """La merma confirmada es de 7 (de 10 a 3 registros declarados) y el lote
        vacío enterraría las diez versiones vigentes: una merma mezclada con
        altas no cabe en la cota y espera a una persona."""
        self._dejar_la_ventana_con_solo_personas_fisicas(conn, descartados=3)
        self._sondar(
            conn,
            visto=self._ultima_pagina_vista(conn),
            despues=timedelta(hours=13),
            total=3,
        )

        with pytest.raises(concesiones_versionadas.LoteVacio) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "admite 7 lápida(s)" in str(excinfo.value)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_dia_que_se_queda_sin_organizaciones_sin_confirmar_lanza_lote_vacio(
        self, conn
    ):
        self._dejar_la_ventana_con_solo_personas_fisicas(conn, descartados=3)

        with pytest.raises(concesiones_versionadas.LoteVacio):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_una_desaparicion_ordinaria_sigue_poniendo_su_lapida(self, conn):
        """La otra mitad, sin la cual la guarda sería inútil por
        estridente: un registro que la fuente deja de publicar es el caso
        ORDINARIO de esta unidad y tiene que seguir enterrándose."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=9)
        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 1
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 9

    def test_el_suelo_esta_derivado_del_umbral_y_no_elegido(self):
        """`MINIMO_PARA_JUZGAR_MERMA` no es un número redondo puesto a
        ojo: por debajo de él, UNA sola lápida -- el caso ordinario de
        arriba -- ya incumpliría el umbral, y la guarda rechazaría el
        funcionamiento normal en vez de una anomalía. Si alguien mueve
        `UMBRAL_MERMA` sin mover el suelo, esto se pone rojo."""
        suelo = concesiones_versionadas.MINIMO_PARA_JUZGAR_MERMA
        # La aritmética es la de la guarda, tal cual (`supervivientes >=
        # UMBRAL * vigentes`), y no una reescritura algebraica: con
        # `1 - 0.8` de por medio, la reescritura da 0,9999... y diría que
        # no en el caso justo, que es el que aquí se está fijando.
        assert (suelo - 1) >= concesiones_versionadas.UMBRAL_MERMA * suelo, (
            "en el suelo, una sola lápida tiene que pasar la guarda"
        )
        assert not ((suelo - 1) - 1 >= concesiones_versionadas.UMBRAL_MERMA * (suelo - 1)), (
            "un escalón por debajo del suelo, una sola lápida ya la "
            "incumpliría: por eso el suelo está donde está"
        )


class TestDesplazadasEnElConductor:
    """RV-3 por el camino de verdad (diseño B6 §2.4 y §2.6): el mismo `id` en L0
    bajo dos días, el viejo observado antes, y una proyección a mano de todo el
    rango, dos veces. Antes de la unidad, cada pasada del rango escribía dos
    `corregida` por concesión (el día viejo la devolvía atrás y el nuevo la
    volvía a traer), según la lectura del código del diseño B6 §1.3: ninguna
    prueba fijó aquel comportamiento."""

    DIA_VIEJO = date(2026, 9, 4)
    DIA_NUEVO = date(2026, 9, 5)

    def _l0_con_la_misma_concesion_bajo_dos_dias(self, conn) -> int:
        (id_x,) = _cargar_dia_pequeno_en_l0(conn, ventana=self.DIA_VIEJO.isoformat(), cuantos=1)
        _cargar_dia_pequeno_en_l0(conn, ventana=self.DIA_NUEVO.isoformat(), cuantos=1)
        _cargar_taxonomia_instrumentos(conn)
        return id_x

    def _versiones(self, conn) -> int:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM concesion")
            (cuantas,) = cur.fetchone()
        return cuantas

    @pytest.mark.db
    def test_una_segunda_proyeccion_a_mano_del_rango_no_escribe_nada(self, conn):
        id_x = self._l0_con_la_misma_concesion_bajo_dos_dias(conn)

        primera = proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)
        assert (primera["nuevas"], primera["corregidas"], primera["desplazadas"]) == (1, 1, 0)
        versiones = self._versiones(conn)
        assert versiones == 2

        por_ventana: list[ResultadoVentana] = []
        segunda = proyectar(
            conn, self.DIA_VIEJO, self.DIA_NUEVO, al_completar=por_ventana.append
        )

        assert segunda["corregidas"] == 0
        assert segunda["desplazadas"] == 1
        assert segunda["sin_cambios"] == 1
        assert segunda["nuevas"] == 0
        assert segunda["lapidas"] == 0
        assert self._versiones(conn) == versiones
        (vigente,) = concesiones_versionadas.vigentes(conn, ventana=self.DIA_NUEVO.isoformat())
        assert vigente["id"] == id_x
        assert concesiones_versionadas.vigentes(conn, ventana=self.DIA_VIEJO.isoformat()) == []
        for resultado in por_ventana:
            assert resultado.leidos == (
                resultado.nuevas
                + resultado.sin_cambios
                + resultado.corregidas
                + resultado.reparseadas
                + resultado.desplazadas
                + resultado.cuarentenados
            )
        assert [(r.ventana, r.desplazadas) for r in por_ventana] == [
            (self.DIA_VIEJO.isoformat(), 1),
            (self.DIA_NUEVO.isoformat(), 0),
        ]

    @pytest.mark.db
    @pytest.mark.parametrize(
        "parser_version",
        ["concesiones/0", proyeccion.PARSER_VERSION],
        ids=["de_otro_parser", "del_parser_de_hoy"],
    )
    def test_la_cuarentena_pendiente_de_una_copia_desplazada_se_cierra_sustituida(
        self, conn, parser_version
    ):
        """Una fila de cuarentena abierta sobre la copia vieja, de otro parser o
        del de hoy sobre la misma observación (una taxonomía cargada después y el
        día viejo reproyectado): la pasada que la da por `desplazada` no la
        escribe, así que la fila se cierra **sustituida** y no admitida (diseño
        B6 §2.4). Admitirla diría que el registro está en `concesion` desde esa
        observación, y no lo está; y la observación y el parser de hoy no la
        sustituyen por sí solos."""
        id_x = self._l0_con_la_misma_concesion_bajo_dos_dias(conn)
        proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)
        (copia_vieja,) = paginas_redactadas.leer_ventana(
            conn, ventana=self.DIA_VIEJO.isoformat()
        )
        concesiones_versionadas.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=self.DIA_VIEJO.isoformat(),
            page_size=copia_vieja.page_size,
            pagina=copia_vieja.pagina,
            fetched_at=copia_vieja.fetched_at,
            posicion=copia_vieja.posicion,
            id_origen=id_x,
            invariante="valor_fuera_de_rango",
            detalle="sintetico",
            parcial=None,
            parser_version=parser_version,
        )
        conn.commit()
        (pendiente,) = concesiones_versionadas.cuarentena_pendiente(
            conn, ventana=self.DIA_VIEJO.isoformat()
        )

        resultado = proyectar_ventana(conn, ventana=self.DIA_VIEJO.isoformat())

        assert resultado.desplazadas == 1
        assert resultado.sustituidas == 1
        _exigir_sustituida(conn, pendiente.id)

    @pytest.mark.db
    def test_reprocesar_cuenta_la_fila_de_una_copia_desplazada_aparte(self, conn):
        """Revisión de B6, S5: la reproyección cierra sustituida la fila pendiente
        de la copia vieja, así que el reproceso la cuenta en `desplazadas` (y en
        `sustituidas`, que es lo que la reproyección cerró), no en
        `siguen_en_cuarentena` (diseño B6 §2.4)."""
        id_x = self._l0_con_la_misma_concesion_bajo_dos_dias(conn)
        proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)
        (copia_vieja,) = paginas_redactadas.leer_ventana(
            conn, ventana=self.DIA_VIEJO.isoformat()
        )
        concesiones_versionadas.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=self.DIA_VIEJO.isoformat(),
            page_size=copia_vieja.page_size,
            pagina=copia_vieja.pagina,
            fetched_at=copia_vieja.fetched_at,
            posicion=copia_vieja.posicion,
            id_origen=id_x,
            invariante="valor_fuera_de_rango",
            detalle="sintetico",
            parcial=None,
            parser_version=proyeccion.PARSER_VERSION,
        )
        conn.commit()

        resumen = reprocesar_cuarentena(conn, ventana=self.DIA_VIEJO.isoformat())

        assert resumen["desplazadas"] == 1
        assert resumen["siguen_en_cuarentena"] == 0
        assert resumen["sustituidas"] == 1
        assert concesiones_versionadas.cuarentena_pendiente(
            conn, ventana=self.DIA_VIEJO.isoformat()
        ) == []

    @pytest.mark.db
    def test_los_eventos_del_conductor_llevan_las_desplazadas(self, conn):
        self._l0_con_la_misma_concesion_bajo_dos_dias(conn)
        proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)

        with capturado() as eventos:
            proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)

        assert [(e["ventana"], e["desplazadas"]) for e in eventos.de("proyeccion.ventana")] == [
            (self.DIA_VIEJO.isoformat(), 1),
            (self.DIA_NUEVO.isoformat(), 0),
        ]
        (rango,) = eventos.de("proyeccion.rango")
        assert rango["desplazadas"] == 1

    def _pagina_de_l0(self, conn, *, ventana, page_size, pagina, total, registros) -> None:
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=page_size,
            pagina=pagina,
            total_elements=total,
            registros=registros,
            descartados=0,
            source_url=SOURCE_URL_BASE.format(pagina=pagina),
        )
        conn.commit()

    def _fecha_vigente(self, conn, id_: int) -> date | None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fecha_concesion FROM concesion WHERE id = %s AND valid_to IS NULL", (id_,)
            )
            fila = cur.fetchone()
        conn.rollback()
        return None if fila is None else fila[0]

    @pytest.mark.db
    def test_una_concesion_que_cambia_de_dia_no_se_pierde_si_el_dia_viejo_se_lee_tarde(
        self, conn
    ):
        """Revisión de B6, r2. G pasa del día A al B. El recorrido de A se queda a medias
        (su recorte no cuadra) mientras el de B ya trae G. Proyectar B con A ilegible no
        puede dar G por `desplazada`: A acabaría enterrándola después, B no volvería a
        tocarse y G se quedaría sin versión vigente mientras el recorte de B la guarda.
        B espera (`DiaAjenoIlegible`, que el conductor anota como fallo de esa ventana);
        cuando A se lee y se proyecta, B se proyecta otra vez y G queda bajo B (diseño B6
        §2.4)."""
        a, b = self.DIA_VIEJO.isoformat(), self.DIA_NUEVO.isoformat()
        organizaciones = [
            r for r in servidor_concesiones.registros_del_dia() if not es_persona_fisica(r)
        ]
        de_a = [{**r, "fechaConcesion": a} for r in organizaciones[:6]]
        de_b = [{**organizaciones[0], "fechaConcesion": b}] + [
            {**r, "fechaConcesion": b} for r in organizaciones[6:8]
        ]
        g = de_a[0]["id"]
        _cargar_taxonomia_instrumentos(conn)

        self._pagina_de_l0(conn, ventana=a, page_size=3, pagina=0, total=6, registros=de_a[:3])
        self._pagina_de_l0(conn, ventana=a, page_size=3, pagina=1, total=6, registros=de_a[3:])
        assert proyectar_ventana(conn, ventana=a).nuevas == 6

        # G se va a B. A pierde a G (total 5) y su recorrido se detiene tras la página 0.
        self._pagina_de_l0(conn, ventana=a, page_size=3, pagina=0, total=5, registros=de_a[1:4])
        self._pagina_de_l0(conn, ventana=b, page_size=3, pagina=0, total=3, registros=de_b)

        resumen = proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)

        assert resumen["ventanas_con_fallo"] == [a, b]
        assert resumen["motivos_de_fallo"][b].startswith("DiaAjenoIlegible")
        assert self._fecha_vigente(conn, g) == self.DIA_VIEJO  # L1 sigue como estaba

        # La fuente termina el recorrido de A: sin G.
        self._pagina_de_l0(conn, ventana=a, page_size=3, pagina=1, total=5, registros=de_a[4:])
        resumen = proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)

        assert resumen["ventanas_con_fallo"] == []
        assert self._fecha_vigente(conn, g) == self.DIA_NUEVO

    def test_el_resumen_del_rango_suma_las_desplazadas(self, monkeypatch):
        def falso_proyectar_ventana(conn, *, ventana):
            return ResultadoVentana(
                ventana=ventana, leidos=10, nuevas=0, sin_cambios=0, corregidas=0,
                reparseadas=0, desplazadas=int(ventana[-1]), lapidas=0, cuarentenados=0,
                reabiertas=0, sustituidas=0,
            )

        monkeypatch.setattr(proyeccion, "proyectar_ventana", falso_proyectar_ventana)
        resumen = proyectar(object(), date(2025, 1, 2), date(2025, 1, 4))

        assert resumen["desplazadas"] == 2 + 3 + 4

    def test_la_linea_de_la_ventana_dice_cuantas_desplazo(self, capsys):
        proyeccion._informar(
            ResultadoVentana(
                ventana=VENTANA, leidos=11, nuevas=0, sin_cambios=7, corregidas=0,
                reparseadas=0, desplazadas=4, lapidas=0, cuarentenados=0, reabiertas=0,
                sustituidas=0,
            )
        )
        linea = capsys.readouterr().out.strip()
        assert "4 desplazadas" in linea, linea


@pytest.mark.db
class TestCuarentenaYReproceso:
    """Criterio 4, y el criterio de aceptación de la unidad: reprocesar
    desde L0 sin ninguna llamada de red."""

    def test_taxonomia_incompleta_pone_en_cuarentena_y_reprocesar_los_admite(self, conn):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        primero = proyectar_ventana(conn, ventana=VENTANA)

        assert primero.leidos == 291
        assert primero.nuevas == 2  # las dos GARANTÍA -- ver el módulo docstring
        assert primero.cuarentenados == 289
        pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 289
        assert {f.invariante for f in pendientes} == {"instrumento_desconocido"}
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 2

        _cargar_taxonomia_instrumentos(conn)  # taxonomía completa

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 289
        assert resumen["siguen_en_cuarentena"] == 0
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_proyectar_ventana_cierra_las_cuarentenas_que_ha_escrito(self, conn):
        """Revisión de rama completa, Minor 7. Un barrido diario normal
        llama a `proyectar_ventana`, no a `reprocesar_cuarentena`: si
        sólo la segunda resolviera, arreglar la taxonomía y reproyectar
        dejaría el día con sus 291 vigentes y 289 filas de cuarentena
        todavía pendientes sobre registros perfectamente escritos."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)
        assert len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

        _cargar_taxonomia_instrumentos(conn)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.nuevas == 289
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291
        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA) == []

    def test_una_cuarentena_que_sigue_rota_no_se_cierra_al_reproyectar(self, conn):
        """El canario de lo anterior: cerrar "lo que esta pasada ha
        escrito" no puede degenerar en cerrar todo lo pendiente de la
        ventana. Aquí la taxonomía NO se arregla, así que los 289 siguen
        rotos y sus filas tienen que seguir abiertas."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)

        proyectar_ventana(conn, ventana=VENTANA)

        assert len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

    def test_las_marcas_de_resuelta_viajan_con_la_proyeccion_que_las_justifica(
        self, conn, monkeypatch
    ):
        """Revisión de rama completa, Minor 9. Las marcas se confirman
        con la MISMA transacción que la escritura que las justifica: si
        la ventana no llega a confirmarse, no quedan marcas de una
        proyección que no ocurrió. Se fuerza el fallo en el `commit` de
        `proyectar_ventana`, que es lo último que pasa."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)
        _cargar_taxonomia_instrumentos(conn)

        commit_real = type(conn).commit
        monkeypatch.setattr(
            type(conn),
            "commit",
            lambda self: (_ for _ in ()).throw(RuntimeError("se cayó el commit")),
        )
        with pytest.raises(RuntimeError):
            proyectar_ventana(conn, ventana=VENTANA)
        monkeypatch.setattr(type(conn), "commit", commit_real)
        conn.rollback()

        # Ni la proyección ni las marcas: las dos cosas o ninguna.
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 2
        assert len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

    def test_reprocesar_sin_pendientes_no_hace_nada(self, conn):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)

        resumen = reprocesar_cuarentena(conn)

        assert resumen == {
            "ventanas": 0,
            "admitidas": 0,
            "siguen_en_cuarentena": 0,
            "sin_id_origen": 0,
            "sin_observacion_vigente": 0,
            "desplazadas": 0,
            "reabiertas": 0,
            "sustituidas": 0,
            "fallos": 0,
        }
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_un_rechazo_del_almacen_sobre_un_id_ya_vigente_no_se_marca_resuelto(self, conn):
        """Revisión, C-1: `reprocesar_cuarentena` no puede decidir "resuelto"
        mirando si el `id` está vigente -- un `id` puede seguir vigente con
        su versión ANTERIOR precisamente porque `guardar_concesiones` deja
        fuera del paso de lápidas a todo lo que rechaza
        (`docs/superpowers/specs/storage/05-versionado.md`, «The arguments of
        `guardar_concesiones`»: un id rechazado queda fuera del paso de
        lápidas). El caso: un registro ya vigente recibe una
        observación nueva con un NUL en `convocatoria` (que el parser no
        comprueba) y el importe corregido. El parser lo deja pasar; el
        almacén lo aparta como `Rechazo`; la versión vigente ANTERIOR
        sobrevive intacta, con el importe viejo. Reprocesar esa cuarentena
        no puede cerrarla: no se ha resuelto nada, la corrección se ha
        perdido, y el resumen no puede decir `admitidas` de esa fila."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []

        trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        id_afectado = supervivientes[0]["id"]
        importe_viejo = Decimal(str(supervivientes[0]["ayudaEquivalente"]))
        contaminados = [
            {**r, "convocatoria": r["convocatoria"] + "\x00", "importe": r["importe"] + 7}
            if r["id"] == id_afectado
            else r
            for r in supervivientes
        ]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=contaminados,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        proyectar_ventana(conn, ventana=VENTANA)  # crea la fila de cuarentena
        pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 1
        assert pendientes[0].id_origen == id_afectado
        vigente_antes = next(f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA) if f["id"] == id_afectado)
        assert vigente_antes["ayuda_equivalente"] == importe_viejo

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 0
        pendientes_despues = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes_despues) == 1
        assert pendientes_despues[0].id_origen == id_afectado
        vigente_despues = next(f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA) if f["id"] == id_afectado)
        assert vigente_despues["ayuda_equivalente"] == importe_viejo
        assert vigente_despues["version_id"] == vigente_antes["version_id"]

    def test_reordenar_dentro_de_la_pagina_no_admite_por_error_la_fila_vieja(self, conn):
        """Re-revisión, N-1: comparar sólo `(pagina, posicion)` -- la
        primera versión del arreglo de C-1 -- confunde "qué hay en esta
        posición hoy" con "qué había cuando se cuarentenó". Aquí se
        reordena el contenido de la página 0 (misma `page_size`, un
        `fetched_at` nuevo: es una observación distinta, no la misma):
        la posición que tenía el registro roto pasa a tener otro,
        siempre bueno. Sin comparar también `page_size`/`fetched_at`, ese
        otro registro -- que esta pasada sí escribe -- haría que la fila
        de cuarentena vieja (que apuntaba a esa posición) se marcase
        resuelta por error, mientras el registro que de verdad seguía roto
        -- ahora en otra posición -- generaría una fila nueva. El
        registro nunca se pierde (`db/concesiones_versionadas.py` sigue sosteniendo su versión
        vieja), pero `resuelta_en` y `admitidas` mentirían."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []

        trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        id_roto = supervivientes[0]["id"]
        contaminados = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == id_roto else r
            for r in supervivientes
        ]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=contaminados,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )
        proyectar_ventana(conn, ventana=VENTANA)  # crea la fila de cuarentena, en posición 0
        pendientes_antes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes_antes) == 1
        assert pendientes_antes[0].posicion == 0
        id_fila_vieja = pendientes_antes[0].id

        # Nueva observación de la misma página: los dos primeros
        # supervivientes intercambiados. El registro roto sigue roto --
        # sólo cambia de posición -- y el que ahora ocupa la posición 0
        # siempre fue válido.
        reordenados = [contaminados[1], contaminados[0], *contaminados[2:]]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=reordenados,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 0
        assert resumen["sin_observacion_vigente"] == 1
        # La que este modo cuenta sin observación vigente la cierra su propia
        # reproyección como sustituida, y el resumen lo dice (revisión
        # adversaria del 2026-10-15).
        assert resumen["sustituidas"] == 1
        pendientes_despues = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        # B3 (2026-10-15): la fila vieja ya no queda abierta para siempre. La
        # reproyección ha vuelto a juzgar el registro en su nueva posición, así
        # que la vieja se cierra como SUSTITUIDA -- no como admitida, que es lo
        # que N-1 prohíbe -- y el registro roto queda con una sola fila
        # abierta, la de la observación vigente.
        assert [(f.id_origen, f.posicion) for f in pendientes_despues] == [(id_roto, 1)]
        _exigir_sustituida(conn, id_fila_vieja)
        vigente = next(f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA) if f["id"] == id_roto)
        assert vigente is not None  # sigue vigente con su versión anterior, no perdido

    def test_repaginar_a_otro_page_size_no_admite_por_error_la_fila_vieja(self, conn):
        """Re-revisión, N-1, segunda vía: re-paginar la ventana entera a
        otro `page_size` -- lo que hace `paginas_redactadas.ingerir_dia`/`barrido` en
        cualquier barrido posterior, no un caso de laboratorio -- deja de
        existir la `pagina` que una fila de cuarentena señaló, o la
        reasigna a otra cosa. Aquí el día entero se re-observa en una
        sola página (`page_size` = el total del día): el registro que
        seguía roto sigue en `pagina=0`, pero con un `page_size` que ya no
        es el que la fila de cuarentena guardó."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []

        trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        id_roto = supervivientes[0]["id"]
        contaminados = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == id_roto else r
            for r in supervivientes
        ]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=contaminados,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )
        proyectar_ventana(conn, ventana=VENTANA)  # crea la fila de cuarentena
        pendientes_antes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes_antes) == 1
        id_fila_vieja = pendientes_antes[0].id

        # Re-paginado del día entero en una sola página, con el registro
        # roto todavía roto.
        todos = servidor_concesiones.registros_del_dia()
        todos_contaminados = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == id_roto else r
            for r in todos
        ]
        supervivientes_dia = [r for r in todos_contaminados if not es_persona_fisica(r)]
        descartados_dia = len(todos_contaminados) - len(supervivientes_dia)
        page_size_nuevo = servidor_concesiones.TOTAL
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=page_size_nuevo,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=supervivientes_dia,
            descartados=descartados_dia,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 0
        assert resumen["sin_observacion_vigente"] == 1
        # La que este modo cuenta sin observación vigente la cierra su propia
        # reproyección como sustituida, y el resumen lo dice (revisión
        # adversaria del 2026-10-15).
        assert resumen["sustituidas"] == 1
        pendientes_despues = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        # B3 (2026-10-15): una sola fila abierta, la del `page_size` nuevo; la
        # vieja, cerrada como sustituida y no como admitida.
        assert [(f.id_origen, f.page_size) for f in pendientes_despues] == [
            (id_roto, page_size_nuevo)
        ]
        _exigir_sustituida(conn, id_fila_vieja)

    def test_el_detalle_distingue_id_ausente_de_id_desbordado(self, conn):
        """Re-revisión: dos vías distintas dejan `id_origen IS NULL`, y
        `detalle` es lo único que las distingue -- nada más lo comprobaba.

        - "No había id": el crudo no trae `id` en absoluto. El parser lo
          detecta primero (`INVARIANTE_CAMPO_AUSENTE`, detalle="id") y
          `_id_origen_seguro` ve `None`: `poner_en_cuarentena` no toca el
          `detalle`, así que llega tal cual.
        - "El id no cabía": un `id` que SÍ es un entero de verdad, pero
          por encima de `2**63-1` -- el parser sólo comprueba el tipo
          (`isinstance(valor, int)`), así que la fila llega hasta
          `concesiones_versionadas._revisar_escribible`, que la aparta como `Rechazo`
          (`valor_fuera_de_rango`). `poner_en_cuarentena` recibe ese `id`
          como `id_origen`, lo encuentra fuera de rango, lo anula y
          **añade** una nota al `detalle` que ya traía."""
        registros = servidor_concesiones.registros_del_dia()
        ids_organizaciones = [r["id"] for r in registros if not es_persona_fisica(r)]
        id_sin_id, id_desbordado = ids_organizaciones[0], ids_organizaciones[1]

        def _mutar(r):
            if r["id"] == id_sin_id:
                return {k: v for k, v in r.items() if k != "id"}
            if r["id"] == id_desbordado:
                return {**r, "id": 10**19}  # por encima de 2**63-1
            return r

        modificados = [_mutar(r) for r in registros]
        total = len(modificados)
        pagina = 0
        inicio = 0
        while inicio < total:
            trozo = modificados[inicio : inicio + PAGE_SIZE]
            supervivientes = [r for r in trozo if not es_persona_fisica(r)]
            descartados = len(trozo) - len(supervivientes)
            paginas_redactadas.guardar_pagina(
                conn,
                fuente=paginas_redactadas.FUENTE_BDNS,
                endpoint=bdns.ENDPOINT_CONCESIONES,
                ventana=VENTANA,
                page_size=PAGE_SIZE,
                pagina=pagina,
                total_elements=total,
                registros=supervivientes,
                descartados=descartados,
                source_url=SOURCE_URL_BASE.format(pagina=pagina),
            )
            inicio += PAGE_SIZE
            pagina += 1
        _cargar_taxonomia_instrumentos(conn)

        proyectar_ventana(conn, ventana=VENTANA)

        pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        sin_id_pendientes = [f for f in pendientes if f.invariante == "campo_obligatorio_ausente"]
        desbordados_pendientes = [
            f for f in pendientes if f.invariante == "valor_fuera_de_rango" and f.id_origen is None
        ]
        assert len(sin_id_pendientes) == 1
        assert len(desbordados_pendientes) == 1
        sin_id_fila, desbordado_fila = sin_id_pendientes[0], desbordados_pendientes[0]

        assert sin_id_fila.id_origen is None
        assert desbordado_fila.id_origen is None
        assert sin_id_fila.detalle == "id"
        assert "[id_origen omitido:" in desbordado_fila.detalle
        assert sin_id_fila.detalle != desbordado_fila.detalle

    def test_una_cuarentena_con_id_origen_null_que_sigue_rota_cuenta_como_sin_id_origen(self, conn):
        """Revisión, I-2/re-revisión: una fila sin `id_origen` (el `id` no
        cabía en su columna, o ni siquiera se pudo leer -- ver
        `concesiones_versionadas.poner_en_cuarentena`) que sigue sin resolverse esta pasada se
        cuenta aparte de `siguen_en_cuarentena`: no hay `id` con el que un
        operador pueda ir a mirarla.

        Re-revisión: el nombre es `sin_id_origen`, no `irreconciliables`
        -- ver el otro test de esta clase, que demuestra que una fila así
        SÍ se reconcilia en cuanto esta pasada la escribe. `sin_id_origen`
        describe un hecho de esta pasada, no una promesa sobre el futuro
        de la fila."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 289
        fila_falseada = pendientes[0]
        with conn.cursor() as cur:
            cur.execute("UPDATE cuarentena SET id_origen = NULL WHERE id = %s", (fila_falseada.id,))
        conn.commit()

        # La taxonomía se deja incompleta a propósito: lo que se comprueba
        # es el reparto del contador cuando nada se resuelve, no que esta
        # fila en concreto llegue a admitirse.
        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 0
        assert resumen["sin_id_origen"] == 1
        assert resumen["siguen_en_cuarentena"] == 288

    def test_una_cuarentena_con_id_origen_null_que_se_resuelve_cuenta_como_admitida(self, conn):
        """Re-revisión: `sin_id_origen` no puede prometer "nunca se
        cerrará" -- si esta pasada SÍ escribe el registro, la fila se
        marca resuelta igual que cualquier otra, `id_origen` ausente o no.
        Medido por el revisor sobre la entrega anterior: con la taxonomía
        ya arreglada, una fila con `id_origen` falseado a `NULL` entraba
        igual en las 289 `admitidas`. Se fija aquí como test permanente."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 289
        fila_falseada = pendientes[0]
        with conn.cursor() as cur:
            cur.execute("UPDATE cuarentena SET id_origen = NULL WHERE id = %s", (fila_falseada.id,))
        conn.commit()

        _cargar_taxonomia_instrumentos(conn)  # taxonomía completa: ahora sí se resuelve

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 289
        assert resumen["sin_id_origen"] == 0
        assert resumen["siguen_en_cuarentena"] == 0
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []

    def test_una_ventana_cuya_reproyeccion_falla_se_anota_como_fallo_y_no_toca_sus_pendientes(
        self, conn
    ):
        """Revisión, I-3: el camino `fallos` de `reprocesar_cuarentena` no
        tenía ningún test -- mutado a `raise AssertionError(...)`, la tanda
        entera seguía en verde. Aquí se provoca un `ErrorIngesta` genuino
        (no de `_BUGS_QUE_NO_SE_ANOTAN`) durante la reproyección: dos
        observaciones vigentes de la misma ventana declarando dos
        `total_elements` distintos hacen que `paginas_redactadas.leer_ventana` -- y por
        tanto `proyectar_ventana`, dentro de `reprocesar_cuarentena` --
        lance `CoberturaIrreconciliable`."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        pendientes_antes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes_antes) == 289

        _cargar_taxonomia_instrumentos(conn)  # se arreglaría bien de no ser por lo de abajo

        # Página 0 declara un total_elements distinto al de las páginas
        # 1 y 2: `paginas_redactadas._recorte_vigente` deja de poder cuadrar la ventana.
        trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL + 1,
            registros=supervivientes,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        with capturado() as eventos:
            resumen = reprocesar_cuarentena(conn)

        assert resumen["fallos"] == 1
        # La clase queda en el registro; el mensaje de la excepción no (T2d).
        [fallida] = eventos.de("proyeccion.ventana_fallida")
        assert fallida["ventana"] == VENTANA and fallida["reprocesando"] is True
        assert fallida["level"] == "ERROR" and fallida["motivo"]
        assert "error" not in fallida
        assert resumen["ventanas"] == 0
        assert resumen["admitidas"] == 0
        assert resumen["siguen_en_cuarentena"] == 0
        assert resumen["sin_id_origen"] == 0
        assert resumen["sin_observacion_vigente"] == 0
        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA) == pendientes_antes


@pytest.mark.db
class TestUnaFilaAbiertaPorRegistro:
    """B3 (diseño `2026-10-15-revision-correcciones-design.md`, DR-3): el grano
    de `cuarentena` lleva la observación de L0 y el parser, así que re-paginar
    una ventana, o reproyectarla con otro parser, le daba a un registro que
    sigue roto una fila NUEVA y dejaba la vieja abierta para siempre -- y
    `v_cobertura` y la retención contaban el registro una vez por fila.

    Ahora cada proyección cierra lo que ha sustituido: tras ella, cada registro
    tiene un solo juicio vivo -- escrito (su fila se cierra admitida),
    cuarentenado otra vez (una fila con el grano de hoy) o ausente de la fuente."""

    def test_una_ventana_repaginada_deja_una_fila_abierta_por_registro(self, conn):
        _cargar_taxonomia_instrumentos(conn)
        id_roto = _cargar_fixture_en_l0_con_convocatoria_nul(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        (vieja,) = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)

        # El día entero re-paginado a una sola página, con el registro roto
        # todavía roto: la fila vieja apunta a un `page_size` que ya no es el
        # del recorte vigente.
        _cargar_fixture_en_l0_con_convocatoria_nul(conn, page_size=servidor_concesiones.TOTAL)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sustituidas == 1
        abiertas = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert [(f.id_origen, f.page_size) for f in abiertas] == [
            (id_roto, servidor_concesiones.TOTAL)
        ]
        _exigir_sustituida(conn, vieja.id)
        # `v_cobertura` (`0032`) lo cuenta una vez en cada término. Este par
        # sólo se movería con las dos mitades rotas a la vez -- la vista que
        # cuenta filas lo ve `tests/db/test_vistas.py`, con las dos filas
        # abiertas que dejaba la base de antes de B3 --; aquí se lee el
        # escenario entero, de la proyección a la cifra.
        assert _cobertura_de_concesiones(conn, "cuarentena") == _registros_intentados(conn) == (
            1, 291,
        )
        # Y la reproyección siguiente, sobre la misma observación, ya no
        # sustituye nada: la fila de hoy es su propio juicio.
        assert proyectar_ventana(conn, ventana=VENTANA).sustituidas == 0
        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA) == abiertas

    def test_un_parser_nuevo_deja_una_fila_abierta_por_registro(self, conn, monkeypatch):
        _cargar_taxonomia_instrumentos(conn)
        id_roto = _cargar_fixture_en_l0_con_convocatoria_nul(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        (vieja,) = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)

        # La misma observación, otro parser: el registro sigue sin escribirse.
        nuevo = f"{vieja.parser_version}+b3"
        monkeypatch.setattr(proyeccion, "PARSER_VERSION", nuevo)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sustituidas == 1
        (abierta,) = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert (abierta.id_origen, abierta.parser_version) == (id_roto, nuevo)
        assert (abierta.page_size, abierta.pagina, abierta.fetched_at, abierta.posicion) == (
            vieja.page_size, vieja.pagina, vieja.fetched_at, vieja.posicion,
        )
        _exigir_sustituida(conn, vieja.id)

    def test_lo_escrito_se_cierra_admitido_aunque_su_fila_sea_de_otro_parser(
        self, conn, monkeypatch
    ):
        """Lo admitido gana: el registro está en `concesion`, y su fila de un
        parser viejo se cierra como resuelta, no como sustituida. Comprobar el
        parser antes que `escritas` las daría por sustituidas a las 289."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        viejas = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(viejas) == 289

        _cargar_taxonomia_instrumentos(conn)
        monkeypatch.setattr(proyeccion, "PARSER_VERSION", f"{viejas[0].parser_version}+b3")
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert (resultado.nuevas, resultado.cuarentenados, resultado.sustituidas) == (289, 0, 0)
        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA) == []
        for fila in viejas:
            _exigir_admitida(conn, fila.id)

    def test_una_ventana_que_se_queda_sin_registros_cierra_lo_sustituido(self, conn):
        """El camino de la ventana sin registros también juzga: su observación
        vigente ya no trae el registro, así que la fila que apuntaba a la
        anterior está sustituida. Se llega aquí con una ventana sin concesión
        vigente -- con alguna, `LoteVacio` -- y una fila abierta de una
        observación anterior; el estado se escribe por los caminos de L0 y del
        almacén, no con SQL a mano."""
        (id_registro,) = _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        (registro_l0,) = paginas_redactadas.leer_ventana(conn, ventana=VENTANA_PEQUENA)
        concesiones_versionadas.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_PEQUENA,
            page_size=registro_l0.page_size,
            pagina=registro_l0.pagina,
            fetched_at=registro_l0.fetched_at,
            posicion=registro_l0.posicion,
            id_origen=id_registro,
            invariante="valor_fuera_de_rango",
            detalle="sintetico",
            parcial=None,
            parser_version=proyeccion.PARSER_VERSION,
        )
        conn.commit()
        (vieja,) = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA_PEQUENA)
        # Una observación nueva de la página sin ninguna organización.
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_PEQUENA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=1,
            registros=[],
            descartados=1,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert (resultado.leidos, resultado.sustituidas) == (0, 1)
        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA_PEQUENA) == []
        _exigir_sustituida(conn, vieja.id)

    def test_la_fila_de_otro_endpoint_no_es_de_esta_proyeccion(self, conn):
        """Esta proyección sólo juzga lo que lee: `bdns` y
        `ENDPOINT_CONCESIONES`. Una fila de la misma ventana que apunte a otra
        página de L0 no la ha sustituido nadie, aunque su página no esté en el
        recorte que se acaba de leer."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        otro_endpoint = bdns.ENDPOINT_GRANDES_BENEFICIARIOS
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=otro_endpoint,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=1,
            registros=[{"id": 1, "beneficiario": "G11111111 ENTIDAD FABRICADA"}],
            descartados=0,
            source_url="https://fixture/otro-endpoint",
        )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fetched_at FROM l0_paginas WHERE endpoint = %s", (otro_endpoint,)
            )
            (fetched_at,) = cur.fetchone()
        concesiones_versionadas.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=otro_endpoint,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            fetched_at=fetched_at,
            posicion=0,
            id_origen=1,
            invariante="valor_fuera_de_rango",
            detalle="sintetico",
            parcial=None,
            parser_version="otro/1",
        )
        conn.commit()
        (ajena,) = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sustituidas == 0
        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA) == [ajena]

    def test_la_linea_de_la_ventana_dice_cuantas_sustituyo(self, capsys):
        proyeccion._informar(
            ResultadoVentana(
                ventana=VENTANA, leidos=11, nuevas=8, sin_cambios=0, corregidas=0,
                reparseadas=0, desplazadas=0, lapidas=0, cuarentenados=3, reabiertas=1,
                sustituidas=7,
            )
        )
        linea = capsys.readouterr().out.strip()
        assert "3 cuarentenados" in linea and "7 sustituidas" in linea, linea

    def test_el_resumen_del_rango_suma_las_sustituidas(self, conn, monkeypatch):
        def falso_proyectar_ventana(conn, *, ventana):
            return ResultadoVentana(
                ventana=ventana, leidos=10, nuevas=10, sin_cambios=0, corregidas=0,
                reparseadas=0, desplazadas=0, lapidas=0, cuarentenados=0,
                reabiertas=0, sustituidas=int(ventana[-1]),
            )

        monkeypatch.setattr(proyeccion, "proyectar_ventana", falso_proyectar_ventana)
        resumen = proyectar(conn, date(2025, 1, 2), date(2025, 1, 4))

        assert resumen["sustituidas"] == 2 + 3 + 4


def _cobertura_de_concesiones(conn, figura: str) -> tuple:
    """`(numerador, denominador)` de una fila sin ventana de `v_cobertura`."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = %s AND ventana IS NULL",
            (figura,),
        )
        return cur.fetchone()


def _registros_intentados(conn) -> tuple[int, int]:
    """El par de `concesiones / cuarentena` contado en Python: los registros
    con cuarentena abierta, y los de la unión con los que tienen concesión
    vigente. Un registro es su `id` (aquí todos lo tienen) en su ventana."""
    abiertos = {
        (f.ventana, f.id_origen) for f in concesiones_versionadas.cuarentena_pendiente(conn)
    }
    with conn.cursor() as cur:
        cur.execute("SELECT fecha_concesion, id FROM concesion WHERE valid_to IS NULL")
        vigentes = {(fecha.isoformat(), id_) for fecha, id_ in cur.fetchall()}
    return len(abiertos), len(abiertos | vigentes)


@pytest.mark.db
class TestLaCoberturaCuentaCadaRegistroUnaVez:
    """B3 de punta a punta, del conductor a la cifra: un registro con su
    versión anterior vigente y la observación nueva en cuarentena es UN
    registro intentado (`0032`). El re-paginado de punta a punta está en
    `TestUnaFilaAbiertaPorRegistro`."""

    def test_un_registro_con_su_version_anterior_vigente_cuenta_una_vez(self, conn):
        """El caso de `ids_cuarentenados`: escrito limpio en una pasada, roto en
        la observación siguiente; la versión anterior sigue vigente y el
        registro es UNO intentado, en cuarentena y con concesión vigente."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        id_roto = _cargar_fixture_en_l0_con_convocatoria_nul(conn)
        proyectar_ventana(conn, ventana=VENTANA)

        assert id_roto in {f["id"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert _cobertura_de_concesiones(conn, "cuarentena") == _registros_intentados(conn) == (1, 291)
        assert _cobertura_de_concesiones(conn, "cuarentena con concesion vigente") == (1, 1)


def _reflejo(conn) -> tuple:
    return _cobertura_de_concesiones(conn, "ventanas de L0 sin reflejo en L1")


def _reflejo_contado(conn) -> tuple[int, int]:
    """La misma fila contada en Python: por cada ventana con páginas en L0, lo
    que su recorte vigente sostiene (`paginas_redactadas.cobertura`, la regla
    que lee la proyección) frente a lo que L1 sostiene de ella (concesión
    vigente o cuarentena abierta, cada registro una vez)."""
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT ventana FROM l0_paginas")
        ventanas = [v for (v,) in cur.fetchall()]
        cur.execute("SELECT fecha_concesion, id FROM concesion WHERE valid_to IS NULL")
        en_l1 = {(fecha.isoformat(), id_) for fecha, id_ in cur.fetchall()}
    en_l1 |= {(f.ventana, f.id_origen) for f in concesiones_versionadas.cuarentena_pendiente(conn)}
    sin_reflejo = [
        v
        for v in ventanas
        if paginas_redactadas.cobertura(conn, ventana=v)["registros"]
        != sum(1 for ventana, _ in en_l1 if ventana == v)
    ]
    return len(sin_reflejo), len(ventanas)


@pytest.mark.db
class TestElReflejoDeL0EnL1:
    """B4 de punta a punta (`0032`, `ventanas de L0 sin reflejo en L1`): una
    ventana recogida y sin proyectar se ve; proyectada, deja de verse; y una
    observación nueva de L0 que cambia la cuenta la vuelve a ver hasta que se
    reproyecta. Lo que S9b sólo vio por un código de salida."""

    def test_recogida_proyectada_y_re_observada(self, conn):
        _cargar_taxonomia_instrumentos(conn)
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        assert _reflejo(conn) == _reflejo_contado(conn) == (1, 1)

        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert _reflejo(conn) == _reflejo_contado(conn) == (0, 1)

        # La fuente publica uno menos: L0 lo sabe y L1 todavía no.
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=9)
        assert _reflejo(conn) == _reflejo_contado(conn) == (1, 1)

        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert _reflejo(conn) == _reflejo_contado(conn) == (0, 1)

    def test_lo_que_sigue_en_cuarentena_tambien_es_reflejo(self, conn):
        """Un registro que no se pudo escribir está en L1 como cuarentena: la
        ventana proyectada con uno roto no es una ventana sin reflejo."""
        _cargar_taxonomia_instrumentos(conn)
        _cargar_fixture_en_l0_con_convocatoria_nul(conn)
        proyectar_ventana(conn, ventana=VENTANA)

        assert len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)) == 1
        assert _reflejo(conn) == _reflejo_contado(conn) == (0, 1)


class TestSinRedEstructural:
    """El criterio de aceptación de la unidad, hecho estructural: ninguna
    función del módulo puede recibir un cliente HTTP, se llame como se llame
    el parámetro.

    La otra mitad, que el módulo no importe ninguno, ya no vive aquí. Hasta
    la Decisión B (2026-10-14) esta clase pasaba el escáner
    (`tests/apoyo/escaner_red.py`) por el fuente del módulo y por ocho
    fragmentos sueltos, y las dos cosas las repetía otro test que se queda:
    el barrido de `comandos.proyeccion` en
    `tests/apoyo/test_escaner_red.py::TestFormasPermitidas::test_los_modulos_de_produccion_que_no_deben_hablar_con_la_red_pasan_limpios`
    (rojo con `import socket`, `import httpx` y `from boe_agent.red import
    cliente` pegados en el módulo), la tabla de verdad de
    `TestFormasDetectadas` en ese mismo fichero (las ocho formas y dos más), y
    `TestPurezaEstructural`, más abajo, que mide lo que de verdad carga un
    intérprete limpio. La historia del escáner -- la instancia #21 de
    `PROGRESS.md` §13, que vivió en este fichero dos unidades -- está en el
    docstring de `tests/apoyo/escaner_red.py`.

    Las firmas, en cambio, sólo las mira este test: un `sesion=None` añadido a
    `proyectar_ventana` lo pone rojo a él y a ningún test de `tests/apoyo` ni
    de `tests/guardas`."""

    def test_ninguna_funcion_publica_declara_un_parametro_cliente(self):
        """Complementa la guarda de importaciones (ver el docstring de la
        clase): ni siquiera con `httpx` fuera del módulo, una función podría
        recibir un objeto que otro módulo construyó y llamarlo -- por eso
        también se mira la firma.

        Revisión, m-7 (Minor): la primera versión sólo emparejaba el
        nombre literal `cliente`/la anotación literal `Cliente` --
        `proyectar_ventana(conn, ventana, sesion=None)` la habría pasado
        sin más, con `sesion` haciendo exactamente el trabajo de un
        cliente HTTP bajo otro nombre. Aquí se exige la lista **completa y
        exacta** de parámetros de cada función: cualquier parámetro de más
        -- llámese como se llame -- rompe esto, no sólo los que se llaman
        como algo relacionado con red."""
        import inspect

        firmas_esperadas = {
            "proyectar_ventana": ["conn", "ventana"],
            "proyectar": ["conn", "desde", "hasta", "al_completar"],
            "reprocesar_cuarentena": ["conn", "ventana"],
            "_main": [],
        }
        for nombre, esperados in firmas_esperadas.items():
            funcion = getattr(proyeccion, nombre)
            parametros = list(inspect.signature(funcion).parameters)
            assert parametros == esperados, (
                f"{nombre} tiene los parámetros {parametros}, se esperaban "
                f"exactamente {esperados}: un parámetro añadido sin decisión "
                f"explícita rompe aquí, incluido uno que reintrodujera un "
                f"cliente HTTP con otro nombre"
            )


class TestPurezaEstructural:
    """Revisión, m-8 (Minor): `TestFormasPermitidas` de
    `tests/apoyo/test_escaner_red.py` mide la fuente de este módulo con
    `ast.parse` (antes lo hacía `TestSinRedEstructural`, aquí), pero eso no
    mide lo que de verdad carga
    Python al importarlo -- y `parseo/concesiones.py` (`TestPurezaEstructural`
    en `tests/parseo/test_concesiones.py`) ya tiene el equivalente para sí
    mismo. Aquí faltaba.

    Medido el 2026-10-13 en un intérprete limpio (no en el proceso de
    pytest, que para cuando llega aquí ya ha importado media librería del
    proyecto por otras razones), módulo a módulo, con
    `uv run python -I -c "import sys, <módulo>; print('httpx' in sys.modules)"`:

        boe_agent.comandos.proyeccion         True
        boe_agent.fuentes.bdns                True   (importa red.cliente, que importa httpx)
        boe_agent.db.paginas_redactadas       True   (importa fuentes.bdns)
        boe_agent.db.concesiones_versionadas  True   (importa db.paginas_redactadas)
        boe_agent.parseo.concesiones          False

    La fuga llegaba a este módulo por dos caminos, y los dos acababan en
    `fuentes.bdns`, que importaba `red.cliente` para el tipo `Cliente` y la
    excepción `RespuestaInvalida`:

    - directo: `from boe_agent.fuentes.bdns import ENDPOINT_CONCESIONES`
      en `comandos/proyeccion.py`;
    - por `db/`: `db.paginas_redactadas`, que este módulo importa y que
      `db.concesiones_versionadas` también importa, importa `fuentes.bdns`.

    Hasta el 2026-10-14 esto fue un `xfail(strict=True)` que medía la fuga.
    Se cerró en su origen: la jerarquía de `ErrorFuente` vive en
    `dominio/errores.py` (`red/cliente.py` la reexporta) y `fuentes.bdns`
    importa `Cliente` sólo bajo `TYPE_CHECKING`. Medido de nuevo ese día, con
    la misma orden (`httpx` cargado, `red.cliente` cargado):

        boe_agent.comandos.proyeccion         False  False
        boe_agent.fuentes.bdns                False  False
        boe_agent.db.paginas_redactadas       False  False
        boe_agent.db.concesiones_versionadas  False  False
        boe_agent.db.conteos                  False  False
        boe_agent.red.cliente                 True   True

    Los dos caminos siguen existiendo y ya no cargan la red; si alguno
    vuelve a hacerlo, este test se pone rojo."""

    def test_importar_el_modulo_no_carga_httpx_ni_boe_agent_http(self):
        codigo = (
            "import sys\n"
            "import boe_agent.comandos.proyeccion\n"
            "prohibidos = sorted(\n"
            "    m for m in ('httpx', 'boe_agent.red.cliente') if m in sys.modules\n"
            ")\n"
            "print(','.join(prohibidos))\n"
        )
        resultado = subprocess.run(
            [sys.executable, "-c", codigo],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert resultado.returncode == 0, (
            f"el subproceso de verificación falló antes de poder comprobar "
            f"nada: stderr={resultado.stderr!r}"
        )
        cargados = resultado.stdout.strip()
        assert cargados == "", f"módulos prohibidos cargados transitivamente: {cargados}"


@pytest.mark.db
class TestReconciliacion:
    """'Añadidos del coordinador': los registros leídos de L0 tienen que
    cuadrar exactamente con la suma de los cuatro contadores de estado más
    las cuarentenas.

    Revisión, I-1: la aritmética por sí sola (`leidos == nuevas +
    sin_cambios + corregidas + reparseadas + cuarentenados`) cuadra
    **contadores contra contadores** -- `reparto['rechazos']` lo devuelve
    `guardar_concesiones` haya escrito o no el callback, así que esa suma
    no puede distinguir "registrado" de "meramente contado". Medido:
    sustituir `cuarentenar` por un no-op deja las tres aserciones de
    aritmética en verde. Lo que de verdad protege la propiedad -- que cada
    cuarentena contada tenga su fila -- es la aserción de más abajo, que
    cuadra contra `concesiones_versionadas.cuarentena_pendiente`, la base de datos, no contra
    otro campo del mismo `ResultadoVentana`.

    Con la taxonomía completa no hace falta escenario propio:
    `TestExtremoAExtremo` fija el `ResultadoVentana` entero (291 nuevas y
    todo lo demás a cero) y la cuarentena vacía en la base."""

    def test_leidos_igual_a_la_suma_de_estados_mas_cuarentena_taxonomia_incompleta(self, conn):
        """Sin el instrumento dominante, 289 de las 291 van a cuarentena y 2
        entran: la suma se cumple con población en dos ramas, no con
        `291 == 291 + 0 + 0 + 0 + 0`, y el reparto se fija aparte porque dos
        contadores cruzados (`nuevas` por `sin_cambios`) siguen sumando lo
        mismo. Esa última aserción viene del escenario «The same
        reconciliation holds when most of the day goes to cuarentena», que
        se fue con la Decisión B (2026-10-14) junto con el resto del volumen
        de L1; cruzar los dos contadores la pone en rojo."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.leidos == 291
        assert resultado.leidos == (
            resultado.nuevas
            + resultado.sin_cambios
            + resultado.corregidas
            + resultado.reparseadas
            + resultado.desplazadas
            + resultado.cuarentenados
        )
        assert (resultado.nuevas, resultado.cuarentenados) == (2, 289)
        assert resultado.cuarentenados == len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA))

    def test_leidos_igual_a_la_suma_de_estados_mas_rechazo_del_almacen(self, conn):
        """A diferencia del test anterior, aquí
        `reparto['rechazos']` -- el `Rechazo` del ALMACÉN, no del parser --
        no está vacío: sin sumarlo, `cuarentenados` contaría de menos y
        esta aserción lo notaría, cosa que el otro escenario de esta clase
        no puede hacer."""
        id_contaminado = _cargar_fixture_en_l0_con_convocatoria_nul(conn)
        _cargar_taxonomia_instrumentos(conn)

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.leidos == 291
        assert resultado.cuarentenados >= 1
        assert resultado.leidos == (
            resultado.nuevas
            + resultado.sin_cambios
            + resultado.corregidas
            + resultado.reparseadas
            + resultado.desplazadas
            + resultado.cuarentenados
        )
        assert resultado.cuarentenados == len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA))
        pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert any(f.id_origen == id_contaminado for f in pendientes)


@pytest.mark.db
class TestBugsQueNoSeAnotan:
    """'Añadidos del coordinador': PersonaFisicaEnL1 y FilaIncoherente no
    se anotan como un fallo de ventana -- suben en crudo, tanto desde
    `proyectar_ventana` como desde el barrido multi-ventana `proyectar`,
    y por el mismo motivo que en `barrido._BUGS_QUE_NO_SE_ANOTAN`: son
    bugs nuestros, y anotarlos convertiría la ventana en "procesada"."""

    def test_persona_fisica_en_l1_sube_en_crudo_desde_proyectar(self, conn):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        _plantar_persona_fisica_en_l0(conn)

        with pytest.raises(PersonaFisicaEnL1):
            proyectar(conn, servidor_concesiones.DIA, servidor_concesiones.DIA)

    def test_una_ventana_abortada_por_bug_no_deja_cuarentenas_a_medias(self, conn):
        """'Todo en una transacción por ventana': si el bug se descubre
        después de que el bucle de parseo ya haya escrito cuarentenas de
        registros anteriores (páginas 0 y 1), esas escrituras -- todavía
        sin `commit` -- tienen que deshacerse con la excepción. Sin el
        `rollback()` de `proyectar_ventana`, esta misma conexión seguiría
        viendo esas filas (son suyas, sin confirmar todavía) al leer justo
        después. Es también la prueba de que sube en crudo desde
        `proyectar_ventana`."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        _plantar_persona_fisica_en_l0(conn, pagina=2)  # tarde: 0 y 1 ya se habrían recorrido

        with pytest.raises(PersonaFisicaEnL1):
            proyectar_ventana(conn, ventana=VENTANA)

        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA) == []
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []

    def test_persona_fisica_en_l1_sube_en_crudo_desde_reprocesar_cuarentena(self, conn):
        """La misma propiedad, del lado de `reprocesar_cuarentena`: si la
        reproyección de una ventana con pendientes encuentra un bug
        nuestro, no se anota como un `fallo` más de reproceso -- sube."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)  # deja pendientes en cuarentena
        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA) != []

        _plantar_persona_fisica_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)  # taxonomía completa: se reprocesaría bien de no ser por el bug

        with pytest.raises(PersonaFisicaEnL1):
            reprocesar_cuarentena(conn)


@pytest.mark.db
class TestUnaRepaginacionNoFabricaCorrecciones:
    """Revisión de rama completa, **Minor 10**: `source_url` no entra en
    `content_hash` ni en `fila_hash`. Eso se queda como está, y esta
    clase es la decisión escrita en forma de test en vez de en forma de
    comentario -- porque medida tiene las dos caras.

    La cara buena, que es la que decide: si `source_url` entrase en
    cualquiera de los dos hashes, una re-paginación de L0 -- que
    `paginas_redactadas.ingerir_dia` hace en cualquier barrido con otro `page_size`, sin
    que la fuente haya cambiado ni un dato -- produciría una versión
    nueva de cada registro del día. 291 `corregidas` (o 291
    `reparseadas`) que nunca ocurrieron, en un almacén cuya única
    aportación sobre la fuente es no fabricar historial.

    La cara mala, declarada y no disimulada: el `source_url` que queda en
    la fila es el de la página que ya no contiene ese registro. El linaje
    queda desfasado. Arreglarlo **sin** fabricar versiones exigiría
    moverlo por fuera del versionado -- un UPDATE de una columna de
    linaje sobre la fila vigente --, que es exactamente lo que "cero SQL
    en el camino sin cambios" prohíbe, porque `ingested_at` se movería
    con él. Las dos cosas no caben a la vez en `0007`."""

    @staticmethod
    def _cargar_con_url_por_page_size(conn, *, page_size: int) -> None:
        todos = servidor_concesiones.registros_del_dia()
        for pagina, inicio in enumerate(range(0, len(todos), page_size)):
            trozo = todos[inicio : inicio + page_size]
            supervivientes = [r for r in trozo if not es_persona_fisica(r)]
            paginas_redactadas.guardar_pagina(
                conn,
                fuente=paginas_redactadas.FUENTE_BDNS,
                endpoint=bdns.ENDPOINT_CONCESIONES,
                ventana=VENTANA,
                page_size=page_size,
                pagina=pagina,
                total_elements=len(todos),
                registros=supervivientes,
                descartados=len(trozo) - len(supervivientes),
                source_url=(
                    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/"
                    f"busqueda?page={pagina}&pageSize={page_size}"
                    "&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
                ),
            )
        conn.commit()

    def test_repaginar_deja_las_291_sin_cambios_y_el_source_url_viejo(self, conn):
        self._cargar_con_url_por_page_size(conn, page_size=200)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        urls_antes = {f["id"]: f["source_url"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert {u.split("pageSize=")[1][:3] for u in urls_antes.values()} == {"200"}

        self._cargar_con_url_por_page_size(conn, page_size=100)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sin_cambios == 291
        assert resultado.corregidas == 0
        assert resultado.reparseadas == 0
        # Y el precio, dicho: el linaje se queda apuntando a la
        # paginación vieja. Es un hecho declarado, no una sorpresa.
        urls_despues = {f["id"]: f["source_url"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert urls_despues == urls_antes

    def test_la_repaginacion_de_verdad_cambia_la_url_de_los_registros(self, conn):
        """El canario: si las dos paginaciones produjeran la misma URL
        para cada registro, el test de arriba pasaría sin probar nada."""
        self._cargar_con_url_por_page_size(conn, page_size=200)
        urls_200 = {r.registro["id"]: r.source_url for r in paginas_redactadas.leer_ventana(conn, ventana=VENTANA)}

        self._cargar_con_url_por_page_size(conn, page_size=100)
        urls_100 = {r.registro["id"]: r.source_url for r in paginas_redactadas.leer_ventana(conn, ventana=VENTANA)}

        assert urls_200.keys() == urls_100.keys()
        assert all(urls_200[id_] != urls_100[id_] for id_ in urls_200)


@pytest.mark.db
class TestReparseadaDePuntaAPunta:
    """Revisión de rama completa, **Important 5**. `reparseada` es la
    decisión portante de la unidad -- los DOS hashes, no uno -- y estaba
    verificada en una capa de las tres: las únicas tres pruebas que la
    mutación ponía en rojo viven en `test_l1.py` y parten de `Concesion`
    construidas con `_replace` sobre un `fila_hash`. En el conductor,
    todas las aserciones sobre `reparseadas` eran `== 0`.

    Aquí va el caso real: **el parser cambia y el crudo no se mueve**. Se
    proyecta el día con un parser al que le falta la extracción de NIF
    (un bug plausible: `_extraer_nif` mira sólo el primer token y no
    valida el dígito de control, así que una versión anterior que
    devolviera `None` siempre no es una invención), y luego con el parser
    de verdad. L0 no recibe ni una escritura entre las dos pasadas:
    `content_hash` no puede haberse movido, y aun así las 291 filas
    tienen que reescribirse -- que es lo único que impide que un arreglo
    del parser se despliegue sin arreglar nada mientras todas las guardas
    dicen que todo está bien."""

    @staticmethod
    def _parser_sin_nif(monkeypatch) -> None:
        """El parser 'de antes': el mismo, salvo que no sabe extraer el
        NIF del beneficiario. Se sustituye la función en su módulo, que
        es donde `parsear` la resuelve en cada llamada; el resto del
        parseo -- y `content_hash`, que se calcula sobre el registro
        crudo entero -- queda intacto."""
        monkeypatch.setattr(
            "boe_agent.parseo.concesiones._extraer_nif", lambda beneficiario: None
        )

    def test_un_arreglo_del_parser_reescribe_las_291_como_reparseadas(
        self, conn, monkeypatch
    ):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        with monkeypatch.context() as parser_viejo:
            self._parser_sin_nif(parser_viejo)
            primera = proyectar_ventana(conn, ventana=VENTANA)
        assert primera.nuevas == 291
        vigentes_antes = {f["id"]: f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert all(f["nif_beneficiario"] is None for f in vigentes_antes.values())

        # Ni una escritura en L0 entre las dos pasadas: lo único que ha
        # cambiado es el parser.
        segunda = proyectar_ventana(conn, ventana=VENTANA)

        assert segunda.reparseadas == 291
        assert segunda.corregidas == 0
        assert segunda.sin_cambios == 0
        assert segunda.nuevas == 0
        assert segunda.lapidas == 0

        vigentes_despues = {f["id"]: f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert len(vigentes_despues) == 291
        assert all(f["nif_beneficiario"] is not None for f in vigentes_despues.values())
        # Los dos hashes, cada uno diciendo lo suyo: el crudo no se ha
        # movido (la fuente no ha cambiado) y los valores sí.
        for id_, fila in vigentes_despues.items():
            assert fila["content_hash"] == vigentes_antes[id_]["content_hash"]
            assert fila["fila_hash"] != vigentes_antes[id_]["fila_hash"]

    def test_y_deja_dos_versiones_de_cada_id_sin_perder_la_anterior(
        self, conn, monkeypatch
    ):
        """Append-only atravesando el conductor: la versión mal parseada
        no se pisa, se cierra."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        with monkeypatch.context() as parser_viejo:
            self._parser_sin_nif(parser_viejo)
            proyectar_ventana(conn, ventana=VENTANA)

        proyectar_ventana(conn, ventana=VENTANA)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*), count(*) FILTER (WHERE valid_to IS NULL) "
                "FROM concesion WHERE fecha_concesion = %s",
                (VENTANA,),
            )
            versiones, vigentes_ahora = cur.fetchone()
        assert versiones == 582
        assert vigentes_ahora == 291

    def test_el_tercer_replay_ya_no_reescribe_nada(self, conn, monkeypatch):
        """El canario: si `reparseadas` saliera de algo que no son los
        hashes, saldría 291 otra vez en la tercera pasada."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        with monkeypatch.context() as parser_viejo:
            self._parser_sin_nif(parser_viejo)
            proyectar_ventana(conn, ventana=VENTANA)
        proyectar_ventana(conn, ventana=VENTANA)

        tercera = proyectar_ventana(conn, ventana=VENTANA)

        assert tercera.sin_cambios == 291
        assert tercera.reparseadas == 0


@pytest.mark.db
class TestUnaRoturaSobreUnaFilaYaResuelta:
    """Revisión de rama completa, **Critical 2**. `cuarentena_grano` no
    incluye `resuelta_en`, así que una rotura nueva sobre una fila ya
    resuelta colisionaba con ella y el `ON CONFLICT DO NOTHING` se la
    tragaba entera; y los dos llamantes tiraban el valor de retorno que
    `poner_en_cuarentena` devuelve precisamente para poder decir "no he
    dejado constancia". Medido entonces: `cuarentenados=289` con
    `cuarentena_pendiente=0` y los 289 registros en ninguna de las dos
    tablas de L1.

    El ciclo completo -- romper, arreglar, reprocesar (que RESUELVE las
    filas), y volver a romper -- es la única forma de llegar a ese
    estado, y por eso este escenario no cabía en `test_l1.py`: hace falta
    el conductor entero y `reprocesar_cuarentena`."""

    def _romper_arreglar_y_reprocesar(self, conn) -> None:
        """Deja la ventana del fixture con sus 291 vigentes y con las 289
        filas de cuarentena **resueltas**, que es la precondición del
        hallazgo."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)
        _cargar_taxonomia_instrumentos(conn)
        resumen = reprocesar_cuarentena(conn)
        assert resumen["admitidas"] == 289
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_la_rotura_siguiente_deja_constancia_y_se_cuenta_como_reabierta(self, conn):
        self._romper_arreglar_y_reprocesar(conn)

        # La taxonomía retrocede: los mismos 289 se rompen otra vez, en
        # la misma observación de L0 y con el mismo parser -- el grano
        # exacto de las filas que acaban de resolverse.
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.cuarentenados == 289
        assert resultado.reabiertas == 289
        # LA aserción del hallazgo: el contador cuadrado contra la BASE,
        # no contra otro contador. Antes valía 0 aquí.
        assert resultado.cuarentenados == len(
            concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        )
        # Y, con Critical 1 arreglado, siguen vigentes con sus valores
        # anteriores en vez de enterradas.
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_y_el_reproceso_los_vuelve_a_recuperar(self, conn):
        """El daño real era que `reprocesar_cuarentena` -- la herramienta
        que existe para recuperarlos -- devolvía un parte impecable
        (`{'ventanas': 0, 'fallos': 0}`) sobre 289 registros que ya sólo
        existían en L0, y no volvía a mirar ese día nunca porque no tenía
        pendientes que lo motivaran."""
        self._romper_arreglar_y_reprocesar(conn)
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)

        _cargar_taxonomia_instrumentos(conn)
        resumen = reprocesar_cuarentena(conn)

        assert resumen["ventanas"] == 1
        assert resumen["admitidas"] == 289
        assert concesiones_versionadas.cuarentena_pendiente(conn) == []
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_reabrir_no_borra_en_silencio_que_estuvo_resuelta(self, conn):
        """Reabrir pisa `resuelta_en`, que es un hecho. No se puede
        guardar en una columna -- el grano y el esquema son de `0007` y
        no se tocan --, así que se queda en el `detalle`, fechado."""
        self._romper_arreglar_y_reprocesar(conn)
        # El `resuelta_en` de cada fila antes de reabrirla, como texto y
        # formateado por Postgres en esta misma sesión: es exactamente lo
        # que la nota de reapertura concatena al `detalle`.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, resuelta_en::text FROM cuarentena WHERE ventana = %s",
                (VENTANA,),
            )
            resuelta_en_anterior = dict(cur.fetchall())
        assert len(resuelta_en_anterior) == 289
        assert None not in resuelta_en_anterior.values()
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )

        proyectar_ventana(conn, ventana=VENTANA)

        pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 289
        assert all("reabierta" in f.detalle for f in pendientes)
        assert all(f.invariante == "instrumento_desconocido" for f in pendientes)
        # La marca de la resolución anterior de ESA fila, entera, y no una
        # etiqueta vacía que diga "reabierta" y nada más. Se compara con
        # la marca leída arriba y no con el año de la fixture: el único
        # timestamp del `detalle` es un `now()`, y el año de la fixture
        # sólo coincidía con él en 2026.
        for fila in pendientes:
            assert fila.detalle.endswith(
                f"resuelta_en anterior: {resuelta_en_anterior[fila.id]}]"
            ), fila.detalle

    def test_un_replay_ordinario_no_cuenta_como_reabierta(self, conn):
        """El canario: si `reabiertas` contara cualquier colisión de
        grano, contaría 289 en cada replay normal y no significaría
        nada."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        primera = proyectar_ventana(conn, ventana=VENTANA)
        assert primera.cuarentenados == 289
        assert primera.reabiertas == 0

        segunda = proyectar_ventana(conn, ventana=VENTANA)

        assert segunda.cuarentenados == 289
        assert segunda.reabiertas == 0
        assert len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

    def test_el_conductor_no_se_traga_un_desenlace_que_no_conoce(self, monkeypatch):
        """La otra mitad de "atiende el valor de retorno": un desenlace
        nuevo que nadie haya enseñado a contar no se cuenta como cero.
        Sin esta puerta, añadir un cuarto caso a `poner_en_cuarentena` lo
        dejaría sumando a `cuarentenados` sin que nada lo mirase, que es
        exactamente la forma del hallazgo."""
        with pytest.raises(AssertionError) as excinfo:
            proyeccion._contar_reabierta("un_desenlace_que_no_existe")

        assert "no sabe tratar" in str(excinfo.value)
        assert proyeccion._contar_reabierta(concesiones_versionadas.CUARENTENA_INSERTADA) == 0
        assert proyeccion._contar_reabierta(concesiones_versionadas.CUARENTENA_REPLAY) == 0
        assert proyeccion._contar_reabierta(concesiones_versionadas.CUARENTENA_REABIERTA) == 1


@pytest.mark.db
class TestCeroEscriturasAtravesandoElConductor:
    """Revisión de rama completa, **Important 4**. "El camino sin cambios
    no emite SQL" se sostenía en `concesiones_versionadas.guardar_concesiones` -- y su test lo
    comprobaba espiando sólo el almacén -- pero no atravesando el
    conductor: una ventana estable con 289 cuarentenas emitía 289
    `INSERT ... ON CONFLICT DO NOTHING` por pasada y quemaba 289 valores
    de `cuarentena_id_seq` cada vez.

    El espía viene de `tests/db/test_concesiones_versionadas.py` (que a su vez lo copió de
    `tests/db/test_paginas_redactadas.py`), con la diferencia que hace que este test exista:
    envuelve `proyectar_ventana` **entero**, no una llamada al almacén.
    Igual que allí, hay canario.

    La mitad sin cuarentena -- la ventana estable de las 291 -- la ata desde
    la Decisión B (2026-10-14) el escenario "Projecting an unchanged window
    writes no second version of anything" de `tests/bdd/test_proyeccion.py`,
    con el mismo espía alrededor del conductor y su canario."""

    def test_una_ventana_estable_con_cuarentena_no_emite_ninguna_escritura(
        self, conn, monkeypatch
    ):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)
        secuencia_antes = _ultimo_valor_de_la_secuencia(conn)

        espia = EspiaSQL(monkeypatch)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sin_cambios == 2
        assert resultado.cuarentenados == 289
        assert espia.escrituras() == []
        assert _ultimo_valor_de_la_secuencia(conn) == secuencia_antes

    def test_el_espia_ve_las_escrituras_de_la_primera_pasada(self, conn, monkeypatch):
        """El canario, sin el cual el test de arriba no prueba nada."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )

        espia = EspiaSQL(monkeypatch)
        proyectar_ventana(conn, ventana=VENTANA)

        assert len(espia.de_tipo("INSERT")) >= 289


@pytest.mark.db
class TestUnIdRepetidoEsUnaAnomaliaDeLaFuente:
    """Revisión de rama completa, Important 3. Un `id` repetido lo produce
    la FUENTE -- el comentario de la guarda en `concesiones_versionadas.py` lo dice: *"la
    ventana trajo el mismo registro dos veces"*, y nada en L0 lo impediría
    --, así que tiene que clasificarse como `VentanaAjena`, la otra
    anomalía de lote: se anota como fallo de esa ventana y el barrido
    sigue. Mientras viajó como `FilaIncoherente` abortaba la corrida
    entera y dejaba el rango sin proyectar."""

    def test_desde_proyectar_ventana_sube_y_no_es_un_bug_nuestro(self, conn):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        _duplicar_id_en_l0(conn)

        with pytest.raises(concesiones_versionadas.IdRepetido) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA)

        # La mitad que de verdad importa, y la que la clasificación
        # anterior incumplía: no es de las que abortan la corrida.
        assert not isinstance(excinfo.value, proyeccion._BUGS_QUE_NO_SE_ANOTAN)
        assert not isinstance(excinfo.value, concesiones_versionadas.FilaIncoherente)
        assert "repetidos" in str(excinfo.value)

    def test_desde_proyectar_se_anota_como_fallo_y_los_demas_dias_siguen(self, conn):
        """Medido por la revisión sobre el estado anterior: `proyectar(D,
        D+3)` abortaba con `FilaIncoherente`, no escribía nada y ni
        siquiera intentaba los tres días siguientes. Ahora el día malo es
        un `fallo` y los otros tres se proyectan."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        _duplicar_id_en_l0(conn)

        resumen = proyectar(
            conn, servidor_concesiones.DIA, servidor_concesiones.DIA + timedelta(days=3)
        )

        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == [VENTANA]
        assert resumen["ventanas"] == 3  # los tres días siguientes, vacíos en L0 y en L1
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA) == []

    def test_el_dia_vuelve_a_proyectarse_cuando_la_fuente_deja_de_duplicar(self, conn):
        """El otro lado de "no deja el día sin camino de vuelta": la
        ventana no queda marcada de ninguna forma, así que en cuanto L0
        recibe una observación sin el duplicado, el día entra entero."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        _duplicar_id_en_l0(conn)
        with pytest.raises(concesiones_versionadas.IdRepetido):
            proyectar_ventana(conn, ventana=VENTANA)

        _cargar_fixture_en_l0(conn)  # observación nueva, ya sin el duplicado

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.nuevas == 291
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291


@pytest.mark.db
class TestProyectarRangoDeVentanas:
    def test_ventana_fallida_se_anota_y_las_demas_siguen(self, conn):
        _sembrar_vigente(conn, id_=900000002, fecha_concesion=date(2026, 9, 5), ventana="2026-09-05")
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)

        resumen = proyectar(conn, date(2026, 9, 3), date(2026, 9, 5))

        assert resumen["ventanas"] == 2  # 09-03 y 09-04 (vacía en L0 y en L1: a cero)
        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == ["2026-09-05"]
        assert resumen["nuevas"] == 291
        assert resumen["leidos"] == 291

    def test_un_rango_sin_fallos_trae_los_motivos_de_fallo_vacios(self, conn):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)

        resumen = proyectar(conn, date(2026, 9, 3), date(2026, 9, 4))

        assert resumen["fallos"] == 0
        assert resumen["motivos_de_fallo"] == {}

    def test_rango_al_reves_lanza(self, conn):
        with pytest.raises(ValueError):
            proyectar(conn, date(2026, 9, 5), date(2026, 9, 3))


class TestAceptacionCubreElRecorte:
    """La parte pura de la aceptación de una persona (diseño B6 §2.3): sólo la del
    total del recorte cubre la merma entera."""

    T0 = datetime(2026, 9, 4, 8, tzinfo=timezone.utc)

    def _declaracion(self, total: int) -> Declaracion:
        return Declaracion(total, self.T0, None)

    def _aceptada(self, total: int) -> mermas.MermaAceptada:
        return mermas.MermaAceptada(total, self.T0 + timedelta(hours=1), "visto")

    def test_cubre_cuando_el_total_es_el_del_recorte(self):
        assert aceptacion_cubre_el_recorte(self._aceptada(4), self._declaracion(4), None)

    def test_no_cubre_otro_total_ni_sin_aceptacion_ni_sin_recorte(self):
        assert not aceptacion_cubre_el_recorte(self._aceptada(5), self._declaracion(4), None)
        assert not aceptacion_cubre_el_recorte(None, self._declaracion(4), None)
        assert not aceptacion_cubre_el_recorte(self._aceptada(4), None, None)

    def test_una_aceptacion_ya_gastada_no_cubre(self):
        """La proyección que aplicó la aceptación anotó su recorte con el mismo
        instante: desde ahí manda otra vez la regla automática."""
        aceptada = self._aceptada(4)
        assert not aceptacion_cubre_el_recorte(
            aceptada, self._declaracion(4), aceptada.aceptada_en
        )
        assert aceptacion_cubre_el_recorte(
            aceptada, self._declaracion(4), aceptada.aceptada_en - timedelta(seconds=1)
        )

    def test_una_aceptacion_de_cero_no_cubre_un_recorte_con_registros(self):
        """El día vacío no pasa por aquí: proyecta sin leer el recorte."""
        assert not aceptacion_cubre_el_recorte(self._aceptada(0), self._declaracion(4), None)


class TestAceptarMermaArgumentos:
    """`--aceptar-merma` valida sus argumentos **antes** de conectar: con el doble
    de `abrir` que falla, un uso incorrecto no toca ninguna base."""

    @pytest.mark.parametrize(
        "argumentos",
        [
            pytest.param(["--aceptar-merma"], id="solo_el_flag"),
            pytest.param(["--aceptar-merma", "2026-09-04", "4"], id="sin_motivo"),
            pytest.param(
                ["--aceptar-merma", "2026-09-04", "4", "visto", "de_mas"], id="argumento_de_mas"
            ),
            pytest.param(["--aceptar-merma", "2026-13-04", "4", "visto"], id="dia_imposible"),
            pytest.param(["--aceptar-merma", "ayer", "4", "visto"], id="dia_no_es_fecha"),
            pytest.param(
                ["--aceptar-merma", "2026-09-04", "cuatro", "visto"], id="total_no_numerico"
            ),
            pytest.param(["--aceptar-merma", "2026-09-04", "-3", "visto"], id="total_negativo"),
            pytest.param(["--aceptar-merma", "2026-09-04", "4.5", "visto"], id="total_decimal"),
            pytest.param(["--aceptar-merma", "2026-09-04", "4", "   "], id="motivo_en_blanco"),
        ],
    )
    def test_un_uso_incorrecto_sale_sin_conectar(self, monkeypatch, argumentos):
        def no_conectar():
            raise AssertionError("no debería haber conectado")

        monkeypatch.setattr(proyeccion, "abrir", no_conectar)
        monkeypatch.setattr("sys.argv", ["proyeccion", *argumentos])

        with pytest.raises(SystemExit) as excinfo:
            proyeccion._main()

        assert excinfo.value.code not in (0, None)

    def test_un_uso_correcto_se_lee_entero(self):
        assert proyeccion._argumentos_de_aceptar_merma(
            ["--aceptar-merma", "2026-09-04", "4", "  lo vi en la web  "]
        ) == ("2026-09-04", 4, "lo vi en la web")
        assert proyeccion._argumentos_de_aceptar_merma(
            ["--aceptar-merma", "2026-09-04", "0", "vacío"]
        ) == ("2026-09-04", 0, "vacío")

    def test_otra_orden_no_es_suya(self):
        assert proyeccion._argumentos_de_aceptar_merma(["2026-09-01", "2026-09-12"]) is None
        assert proyeccion._argumentos_de_aceptar_merma(["--reprocesar-cuarentena"]) is None
        assert proyeccion._argumentos_de_aceptar_merma([]) is None


def _ultima_pagina_de(conn, ventana: str) -> datetime:
    with conn.cursor() as cur:
        cur.execute("SELECT max(fetched_at) FROM l0_paginas WHERE ventana = %s", (ventana,))
        (visto,) = cur.fetchone()
    conn.rollback()
    return visto


def _cargar_ids_en_l0(conn, *, ventana: str, posiciones: list[int]) -> list[int]:
    """Una observación nueva de la única página de `ventana` con los registros de
    organización del fixture que están en `posiciones` (su `fechaConcesion`
    reescrita a `ventana`): a diferencia de `_cargar_dia_pequeno_en_l0`, deja
    elegir qué `id` entran, así que un día puede perder unos y ganar otros."""
    organizaciones = [
        {**r, "fechaConcesion": ventana}
        for r in servidor_concesiones.registros_del_dia()
        if not es_persona_fisica(r)
    ]
    registros = [organizaciones[i] for i in posiciones]
    paginas_redactadas.guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=ventana,
        page_size=PAGE_SIZE,
        pagina=0,
        total_elements=len(registros),
        registros=registros,
        descartados=0,
        source_url=SOURCE_URL_BASE.format(pagina=0),
    )
    conn.commit()
    return [r["id"] for r in registros]


def _filas_de(conn, tabla: str, ventana: str = VENTANA_PEQUENA) -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {tabla} WHERE ventana = %s", (ventana,))
        (cuantas,) = cur.fetchone()
    conn.rollback()
    return cuantas


def _filas_de_versiones(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM concesion")
        (cuantas,) = cur.fetchone()
    conn.rollback()
    return cuantas


@pytest.mark.db
class TestAceptarMerma:
    """Diseño B6 §2.3: lo que la regla automática no aplica solo lo aplica una
    persona, con `aceptar_merma_y_proyectar` -- la fila de `merma_aceptada` y la
    proyección en una transacción."""

    def _un_dia_de_diez_que_pierde_seis_y_gana_dos(self, conn) -> list[int]:
        """L1 con los diez primeros registros. Luego la fuente publica cuatro: dos
        de los de antes y dos que no estaban. Con el ancla en 10, una merma de seis
        registros declarados no cubre las ocho lápidas que pide el lote."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        return _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 10, 11])

    def _confirmar_la_merma(self, conn, *, total: int) -> None:
        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=total,
            error_accion=None,
            observado_en=_ultima_pagina_de(conn, VENTANA_PEQUENA) + timedelta(hours=13),
        )
        conn.commit()

    def _el_libro_dice(
        self,
        conn,
        *,
        accion: str,
        total: int | None = None,
        error: str | None = None,
        error_accion: str | None = None,
        despues_de_la_pagina: timedelta = timedelta(minutes=1),
    ) -> None:
        """Una fila del libro de VENTANA_PEQUENA observada `despues_de_la_pagina`
        de la última página de L0 (en negativo, antes)."""
        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=accion,
            total_elements=total,
            error=error,
            error_accion=error_accion,
            observado_en=_ultima_pagina_de(conn, VENTANA_PEQUENA) + despues_de_la_pagina,
        )
        conn.commit()

    def _la_fuente_dio_cero(self, conn) -> None:
        """Lo que anota el barrido cuando la sonda declara 0 sobre un día que L0
        ya guarda: un `fallo` sin total cuyo error es `VentanaVacia`."""
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_FALLO,
            error=f"{bdns.VentanaVacia.__name__}: la fuente declara 0 registros",
        )

    def _un_dia_de_diez_proyectado(self, conn) -> None:
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

    def test_una_merma_por_encima_de_su_cota_no_se_aplica_sin_aceptacion(self, conn):
        """Hasta una merma confirmada por la regla (cota 6) deja fuera las ocho
        lápidas: mezcla bajas con altas, y espera a una persona."""
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        self._confirmar_la_merma(conn, total=4)

        with pytest.raises(concesiones_versionadas.VentanaMenguada) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "admite 6 lápida(s)" in str(excinfo.value)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10
        assert _filas_de(conn, "merma_aceptada") == 0

    def test_aceptada_en_el_total_del_recorte_se_proyecta_con_sus_lapidas(self, conn):
        ids = self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        self._confirmar_la_merma(conn, total=4)
        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="lo vi en la web"
        )

        assert (resultado.lapidas, resultado.nuevas, resultado.sin_cambios) == (8, 2, 2)
        assert {f["id"] for f in concesiones_versionadas.vigentes(
            conn, ventana=VENTANA_PEQUENA
        )} == set(ids)
        aceptada = mermas.ultima_merma_aceptada(conn, ventana=VENTANA_PEQUENA)
        assert (aceptada.total_elements, aceptada.motivo) == (4, "lo vi en la web")
        # El ancla pasa a ser el recorte que leyó la proyección.
        assert mermas.ultimo_recorte_proyectado(
            conn, ventana=VENTANA_PEQUENA
        ) == RecorteProyectado(4, _ultima_pagina_de(conn, VENTANA_PEQUENA))

    def test_la_aceptacion_se_gasta_y_un_entierro_posterior_vuelve_a_lanzar(self, conn):
        """Tras la proyección aceptada, L0 no cambia y aparecen bajo el día cinco
        versiones vigentes de otros `id` (un entierro de nuestro lado). La
        aceptación ya se gastó: la cota vuelve a ser la automática, 0, y
        `VentanaMenguada` para el entierro (diseño B6 §2.3)."""
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto"
        )
        ajenas = [
            _concesion_de_prueba(
                id_=900_000_000 + i, fecha_concesion=date.fromisoformat(VENTANA_PEQUENA)
            )
            for i in range(5)
        ]
        concesiones_versionadas.guardar_concesiones(
            conn,
            ventana=VENTANA_PEQUENA,
            concesiones=ajenas,
            procedencia_por_id={
                c.id: concesiones_versionadas.ProcedenciaL0("https://fixture/manual", INSTANTE_L0)
                for c in ajenas
            },
            cuarentenar=_rechazo_inesperado,
            ids_cuarentenados=(),
            # La siembra entierra las cuatro de verdad: L1 queda con cinco ajenas,
            # y la proyección siguiente tiene que enterrar las cinco para poner
            # las cuatro de L0.
            lapidas_consentidas=4,
        )
        conn.commit()

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 5

    def test_un_recorte_que_ya_es_el_ancla_no_se_acepta(self, conn):
        """Nada que aceptar: L1 ya refleja el recorte vigente, y la aceptación no se
        gastaría nunca porque la proyección no anotaría nada nuevo."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        with pytest.raises(proyeccion.AceptacionInvalida, match="no hay merma que aceptar"):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=10, motivo="visto"
            )

        assert _filas_de(conn, "merma_aceptada") == 0

    def test_la_tuberia_vuelve_a_proyectar_un_cero_que_caduco(self, conn):
        """Revisión de puerta de B6, SF-2: la fuente dice 0, una persona lo acepta y
        el día se entierra. La fuente vuelve con los mismos diez: la sonda coincide
        con el recorte viejo de L0 y anota `sin_cambios` sin recorrer, así que L0
        no se mueve y el 0 caduca por el libro. La proyección de la tubería tiene
        que elegir el día igualmente (`mermas.ventanas_con_cero_caducado`) y las
        diez vuelven como `nuevas` (diseño B6 §2.3)."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        conteos.registrar_observacion(
            conn, ventana=VENTANA_PEQUENA, accion=conteos.ACCION_FALLO,
            error="VentanaVacia: la fuente declara 0 registros",
            observado_en=_ultima_pagina_de(conn, VENTANA_PEQUENA) + timedelta(hours=1),
        )
        conn.commit()
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="la web lo da vacío"
        )
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA) == []
        aceptada = mermas.ultima_merma_aceptada(conn, ventana=VENTANA_PEQUENA)
        conteos.registrar_observacion(
            conn, ventana=VENTANA_PEQUENA, accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=10, observado_en=aceptada.aceptada_en + timedelta(hours=24),
        )
        conn.commit()
        assert mermas.ventanas_con_cero_caducado(conn) == [VENTANA_PEQUENA]
        conn.rollback()

        hecha = proyeccion_de_corrida.proyectar_fuente(
            conn, "bdns", empezada_en=aceptada.aceptada_en + timedelta(hours=25)
        )

        assert VENTANA_PEQUENA not in hecha.sin_proyectar
        assert hecha.cuentas.get("nuevas") == 10
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10
        # Y sale de la lista: el ancla ya es el recorte que se leyó.
        assert mermas.ventanas_con_cero_caducado(conn) == []

    def test_un_cero_que_sigue_valiendo_no_se_vuelve_a_proyectar(self, conn):
        """Mientras el 0 vale, la tubería no lo elige por esta vía."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        _cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        conteos.registrar_observacion(
            conn, ventana=VENTANA_PEQUENA, accion=conteos.ACCION_VACIA,
            error="VentanaVacia: la fuente declara 0 registros",
            observado_en=_ultima_pagina_de(conn, VENTANA_PEQUENA) + timedelta(hours=1),
        )
        conn.commit()
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="la web lo da vacío"
        )

        assert mermas.ventanas_con_cero_caducado(conn) == []

    def test_proyectar_lee_la_aceptacion_y_nunca_la_escribe(self, conn):
        """Una proyección corriente después del comando sigue sin escribir nada y
        no añade filas a `merma_aceptada`."""
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto"
        )

        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert _filas_de(conn, "merma_aceptada") == 1

    def test_una_aceptacion_mas_vieja_que_la_ultima_pagina_de_l0_no_se_aplica(self, conn):
        """La persona vio el 4; después la fuente sirvió otro contenido para el día.
        Lo que no vio no se acepta: vuelve a hablar el recorte y lanza como antes."""
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        mermas.aceptar_merma(conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto")
        conn.commit()
        _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 10, 12])

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_dia_aceptado_vacio_entierra_todo_aunque_l0_guarde_registros(self, conn):
        self._un_dia_de_diez_proyectado(conn)
        self._la_fuente_dio_cero(conn)

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="la web lo da vacío"
        )

        assert (resultado.lapidas, resultado.leidos) == (10, 0)
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA) == []
        assert paginas_redactadas.leer_ventana(conn, ventana=VENTANA_PEQUENA), (
            "la premisa: L0 sigue guardando el día viejo"
        )
        # El ancla es el día vacío, con el instante de la aceptación.
        ancla = mermas.ultimo_recorte_proyectado(conn, ventana=VENTANA_PEQUENA)
        assert ancla == RecorteProyectado(
            0, mermas.ultima_merma_aceptada(conn, ventana=VENTANA_PEQUENA).aceptada_en
        )

    def test_un_dia_aceptado_vacio_no_se_vuelve_a_escribir_al_reproyectar(
        self, conn, monkeypatch
    ):
        self._un_dia_de_diez_proyectado(conn)
        self._la_fuente_dio_cero(conn)
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="vacío"
        )
        versiones = _filas_de_versiones(conn)
        espia = EspiaSQL(monkeypatch)

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert (resultado.lapidas, resultado.nuevas, resultado.corregidas) == (0, 0, 0)
        assert espia.escrituras() == []
        assert _filas_de_versiones(conn) == versiones
        assert _filas_de(conn, "recorte_proyectado") == 2  # el 10 de antes y el 0 aceptado

    def test_un_cero_aceptado_caduca_cuando_la_fuente_vuelve_con_los_mismos_registros(
        self, conn
    ):
        """BDNS falla y declara 0 un día que L0 guarda; una persona lo mira durante el
        fallo y acepta el 0. BDNS se recupera con los mismos diez registros: la sonda
        coincide con el recorte viejo de L0, el barrido anota `sin_cambios` y no
        escribe ninguna página. La aceptación tiene que caducar con esa observación:
        proyectar otra vez trae los diez de vuelta (diseño B6 §2.3)."""
        self._un_dia_de_diez_proyectado(conn)
        self._la_fuente_dio_cero(conn)
        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="la web lo da vacío"
        )
        assert resultado.lapidas == 10
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA) == []

        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=10,
            observado_en=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        conn.commit()
        assert mermas.aceptacion_vigente(conn, ventana=VENTANA_PEQUENA) is None
        conn.rollback()

        vuelta = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert (vuelta.leidos, vuelta.nuevas) == (10, 10)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_cero_no_se_acepta_en_un_dia_cuya_fuente_nunca_dijo_cero(self, conn):
        """En un día sano (el libro sólo dice `sin_cambios` con diez) un `0` enterraría
        el día entero por un error de dedo: se rechaza sin escribir nada."""
        self._un_dia_de_diez_proyectado(conn)
        self._el_libro_dice(conn, accion=conteos.ACCION_SIN_CAMBIOS, total=10)

        with pytest.raises(proyeccion.AceptacionInvalida, match="no declaró 0"):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="me equivoqué de día"
            )

        assert _filas_de(conn, "merma_aceptada") == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    @pytest.mark.parametrize(
        "ultima_fila",
        [
            pytest.param(None, id="el_libro_no_dice_nada_del_dia"),
            pytest.param(
                dict(accion=conteos.ACCION_FALLO, error="PaginacionIncompleta: faltan"),
                id="un_fallo_que_no_es_un_cero",
            ),
            pytest.param(
                dict(accion=conteos.ACCION_FALLO, total=10, error_accion="Timeout: x"),
                id="un_fallo_posterior_a_la_sonda_con_total",
            ),
            pytest.param(
                dict(
                    accion=conteos.ACCION_FALLO,
                    error=f"{bdns.VentanaVacia.__name__}: 0",
                    despues_de_la_pagina=-timedelta(hours=1),
                ),
                id="un_cero_anterior_a_la_ultima_pagina",
            ),
        ],
    )
    def test_un_cero_se_rechaza_si_la_ultima_fila_del_libro_no_lo_dice(self, conn, ultima_fila):
        self._un_dia_de_diez_proyectado(conn)
        if ultima_fila is not None:
            self._el_libro_dice(conn, **ultima_fila)

        with pytest.raises(proyeccion.AceptacionInvalida):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="visto"
            )

        assert _filas_de(conn, "merma_aceptada") == 0

    def test_manda_la_fila_mas_nueva_del_libro_y_no_un_cero_viejo(self, conn):
        """Un cero del libro seguido de una observación completa con registros: la
        fuente ya no dice 0."""
        self._un_dia_de_diez_proyectado(conn)
        self._la_fuente_dio_cero(conn)
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total=10,
            despues_de_la_pagina=timedelta(minutes=2),
        )

        with pytest.raises(proyeccion.AceptacionInvalida):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="visto"
            )

    def test_un_cero_se_acepta_con_una_sonda_vacia_del_libro(self, conn):
        self._un_dia_de_diez_proyectado(conn)
        self._el_libro_dice(
            conn, accion=conteos.ACCION_VACIA, error=f"{bdns.VentanaVacia.__name__}: 0"
        )

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="vacío"
        )

        assert resultado.lapidas == 10

    def test_un_cero_sin_nada_en_l0_se_acepta_como_hasta_ahora(self, conn):
        """Sin ninguna página de L0 no hay última página con la que comparar el libro:
        la aceptación se escribe, como antes de esta comprobación, y no entierra nada
        porque no hay nada que proyectar."""
        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="vacío"
        )

        assert (resultado.leidos, resultado.lapidas) == (0, 0)
        assert _filas_de(conn, "merma_aceptada") == 1

    def test_no_se_acepta_un_total_que_la_fuente_ya_desmintio(self, conn):
        """L1 guarda diez y un recorrido deja un recorte de cuatro. La sonda siguiente
        vuelve a ver diez y su recorrido falla (`fallo` con total diez, después del
        recorte): la última palabra de la fuente no es cuatro, y aceptarlo enterraría
        seis concesiones que sigue publicando (diseño B6 §2.3)."""
        self._un_dia_de_diez_proyectado(conn)
        _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 2, 3])
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_FALLO,
            total=10,
            error_accion="PaginacionIncompleta: x",
            despues_de_la_pagina=timedelta(hours=24),
        )

        with pytest.raises(proyeccion.AceptacionInvalida, match="declara 10"):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="ayer"
            )

        assert _filas_de(conn, "merma_aceptada") == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_total_que_la_ultima_observacion_con_total_confirma_se_acepta(self, conn):
        """La fila con total más nueva coincide con el recorte, aunque una anterior
        dijera otra cosa; y una posterior sin total (un `fallo` de sonda) no cuenta."""
        self._un_dia_de_diez_proyectado(conn)
        _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 2, 3])
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_FALLO,
            total=10,
            error_accion="Timeout: x",
            despues_de_la_pagina=timedelta(hours=1),
        )
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total=4,
            despues_de_la_pagina=timedelta(hours=2),
        )
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_FALLO,
            error="ErrorDeRed: x",
            despues_de_la_pagina=timedelta(hours=3),
        )

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto"
        )

        assert resultado.lapidas == 6

    def test_una_fila_con_otro_total_anterior_al_recorte_no_desmiente_la_aceptacion(self, conn):
        """La sonda que vio diez es anterior al recorrido que dejó el recorte de
        cuatro: el recorte es lo último que dijo la fuente."""
        self._un_dia_de_diez_proyectado(conn)
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total=10,
            despues_de_la_pagina=-timedelta(hours=1),
        )
        _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 2, 3])

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto"
        )

        assert resultado.lapidas == 6

    def test_un_total_que_no_es_el_del_recorte_ni_cero_se_rechaza_sin_escribir(self, conn):
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)

        with pytest.raises(proyeccion.AceptacionInvalida) as excinfo:
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=5, motivo="visto"
            )

        assert "declara 4" in str(excinfo.value)
        assert _filas_de(conn, "merma_aceptada") == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_total_sobre_una_ventana_sin_l0_se_rechaza(self, conn):
        with pytest.raises(proyeccion.AceptacionInvalida):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=3, motivo="visto"
            )

        assert _filas_de(conn, "merma_aceptada") == 0

    def test_si_la_proyeccion_falla_la_aceptacion_tampoco_queda(self, conn):
        """Una transacción: aceptar el total del recorte pero que la proyección
        suba (aquí, sin taxonomía de instrumentos) deshace también la fila."""
        _cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)

        with pytest.raises(TaxonomiaInstrumentosVacia):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=10, motivo="visto"
            )

        assert _filas_de(conn, "merma_aceptada") == 0

    def test_el_comando_proyecta_e_imprime_la_linea_de_la_ventana(
        self, conn, monkeypatch, capsys
    ):
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr(
            "sys.argv",
            ["proyeccion", "--aceptar-merma", VENTANA_PEQUENA, "4", "lo vi en la web"],
        )

        proyeccion._main()  # no lanza SystemExit: el código de salida es 0

        salida = capsys.readouterr().out
        assert salida.startswith(f"{VENTANA_PEQUENA}: 4 leídos, 2 nuevas, 2 sin_cambios")
        assert "8 lapidas" in salida
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 4

    def test_el_comando_rechazado_sale_distinto_de_cero_y_no_escribe(
        self, conn, monkeypatch
    ):
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr(
            "sys.argv", ["proyeccion", "--aceptar-merma", VENTANA_PEQUENA, "5", "visto"]
        )

        with pytest.raises(SystemExit) as excinfo:
            proyeccion._main()

        assert excinfo.value.code not in (0, None)
        assert "no se escribió nada" in str(excinfo.value)
        assert _filas_de(conn, "merma_aceptada") == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10


@pytest.mark.db
class TestUnDiaQueEncogeYRegresaAlTotalViejo:
    """Diseño B6 §2.1, la revisión de puerta (N-2). Un día de seis registros a
    `page_size=3` (a, b, c | d, e, f) encoge a tres y la merma se confirma: d, e
    y f quedan con lápida. Vuelve a seis con otros registros (x, y, z en la
    página 1) y el recorrido se corta tras la página 0. El recorte sería la
    página 0 nueva y la 1 de antes del encogimiento, que declara también seis y
    cuadra: d, e y f volverían como nuevas y x, y y z no se leerían nunca. La
    sonda siguiente declara seis, coincide con el recorte y no vuelve a pedir la
    página 1. El recorte se niega hasta que un recorrido completo escribe la 1."""

    def _organizaciones(self) -> list[dict]:
        return [
            {**r, "fechaConcesion": VENTANA_PEQUENA}
            for r in servidor_concesiones.registros_del_dia()
            if not es_persona_fisica(r)
        ]

    def _pagina(self, conn, *, pagina: int, total: int, registros: list[dict]) -> str:
        estado = paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_PEQUENA,
            page_size=3,
            pagina=pagina,
            total_elements=total,
            registros=registros,
            descartados=0,
            source_url=SOURCE_URL_BASE.format(pagina=pagina),
        )
        conn.commit()
        return estado

    def _vigente(self, conn, id_: int) -> bool:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM concesion WHERE id = %s AND valid_to IS NULL", (id_,)
            )
            (cuantas,) = cur.fetchone()
        conn.rollback()
        return cuantas == 1

    def _dia_encogido_y_confirmado(self, conn):
        """Seis proyectados; el día encoge a tres, una sonda 13 h después lo
        confirma y d, e y f se entierran. Devuelve `(abc, def, xyz)`."""
        orgs = self._organizaciones()
        abc, def_, xyz = orgs[0:3], orgs[3:6], orgs[6:9]
        _cargar_taxonomia_instrumentos(conn)
        self._pagina(conn, pagina=0, total=6, registros=abc)
        self._pagina(conn, pagina=1, total=6, registros=def_)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        self._pagina(conn, pagina=0, total=3, registros=abc)
        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=3,
            error_accion=None,
            observado_en=_ultima_pagina_de(conn, VENTANA_PEQUENA) + timedelta(hours=13),
        )
        conn.commit()
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).lapidas == 3
        assert not any(self._vigente(conn, r["id"]) for r in def_)
        return abc, def_, xyz

    def test_un_regreso_parcial_no_resucita_lo_retirado(self, conn):
        abc, def_, xyz = self._dia_encogido_y_confirmado(conn)

        self._pagina(conn, pagina=0, total=6, registros=abc)

        with pytest.raises(paginas_redactadas.CoberturaIrreconciliable):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert not any(self._vigente(conn, r["id"]) for r in def_)
        assert not any(self._vigente(conn, r["id"]) for r in xyz)
        assert all(self._vigente(conn, r["id"]) for r in abc)

    def test_el_recorrido_completo_lee_x_y_z_y_deja_d_e_f_con_su_lapida(self, conn):
        abc, def_, xyz = self._dia_encogido_y_confirmado(conn)
        self._pagina(conn, pagina=0, total=6, registros=abc)
        self._pagina(conn, pagina=1, total=6, registros=xyz)

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.nuevas == 3
        assert resultado.lapidas == 0
        assert all(self._vigente(conn, r["id"]) for r in abc + xyz)
        assert not any(self._vigente(conn, r["id"]) for r in def_)

    def test_si_vuelven_los_mismos_registros_el_recorrido_completo_los_devuelve(self, conn):
        """Si d, e y f vuelven de verdad (la página 1 idéntica a la de antes), el
        recorrido completo la re-observa (`redeclarada`, no `sin_cambios`) y la
        proyección los pone como nuevos: la regla no deja el día negado para
        siempre."""
        abc, def_, _ = self._dia_encogido_y_confirmado(conn)
        self._pagina(conn, pagina=0, total=6, registros=abc)
        assert self._pagina(conn, pagina=1, total=6, registros=def_) == "redeclarada"

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.nuevas == 3
        assert all(self._vigente(conn, r["id"]) for r in abc + def_)


@pytest.mark.db
class TestCLI:
    """El punto de entrada. Un script, no un CLI, igual que
    `barrido._main`/`paginas_redactadas._main`."""

    def test_sin_los_dos_argumentos_ni_el_flag_no_hace_nada(self, monkeypatch):
        """Los argumentos se validan **antes** de conectar. Sin el doble de
        `abrir`, una validación que se moviera detrás conectaría a la base
        de `BOE_AGENT_DSN` -- la que exporte la shell, quizá la de 5433 -- y
        le aplicaría las migraciones; con él, el test cae sin tocar nada.
        Mismo doble que `tests/comandos/test_proyeccion_boe.py`."""

        def no_conectar():
            raise AssertionError("no debería haber conectado")

        monkeypatch.setattr(proyeccion, "abrir", no_conectar)
        monkeypatch.setattr("sys.argv", ["proyeccion", VENTANA])
        with pytest.raises(SystemExit):
            proyeccion._main()

    def test_sale_con_cero_cuando_ninguna_ventana_falla(self, conn, monkeypatch):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr("sys.argv", ["proyeccion", VENTANA, VENTANA])

        proyeccion._main()  # no lanza SystemExit: el código de salida es 0

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_sale_con_codigo_no_cero_cuando_alguna_ventana_falla(self, conn, monkeypatch, capsys):
        _sembrar_vigente(conn, id_=900000003, fecha_concesion=date(2026, 9, 6), ventana="2026-09-06")
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr("sys.argv", ["proyeccion", "2026-09-06", "2026-09-06"])

        with pytest.raises(SystemExit) as excinfo:
            proyeccion._main()

        assert excinfo.value.code != 0
        assert "2026-09-06" in capsys.readouterr().out

    def test_modo_reprocesar_cuarentena(self, conn, monkeypatch):
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        _cargar_taxonomia_instrumentos(conn)
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr("sys.argv", ["proyeccion", "--reprocesar-cuarentena"])

        proyeccion._main()

        assert concesiones_versionadas.cuarentena_pendiente(conn) == []
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291


#: El id de "GARANTÍA" en `tests/fixtures/instrumentos.json`. Con este y
#: `ID_INSTRUMENTO_SUBVENCION` fuera, la taxonomía sigue teniendo filas
#: (PRÉSTAMO, VENTAJA FISCAL, ...) pero ninguna que empareje con el día:
#: es la forma de montar una ventana que se va **entera** a cuarentena sin
#: vaciar la taxonomía, que es lo que distingue esta guarda de la otra.
ID_INSTRUMENTO_GARANTIA = 4


@pytest.mark.db
class TestTaxonomiaDeInstrumentosVacia:
    """Unidad 6, C-42, primera mitad: **proyectar contra una taxonomía de
    instrumentos vacía tiene que ser imposible, no silencioso.**

    Sin esta guarda, `_leer_instrumentos_vigentes` devolvía `[]`,
    `indice_de_instrumentos([])` devolvía `{}`, y con el índice vacío
    **todo** registro salía `INVARIANTE_INSTRUMENTO`. Sobre una tabla
    virgen -- que es donde vive un backfill -- ni `LoteVacio` (no hay
    vigentes que proteger) ni `VentanaMenguada` (no hay lápidas) saltan,
    así que la ventana se confirmaba con cero escrituras en `concesion` y
    un día entero en `cuarentena`, y la corrida salía con código 0.

    El control positivo -- la misma ventana con la taxonomía cargada no
    lanza, sin el cual una guarda que lanzara SIEMPRE pasaría los dos
    tests de aquí -- es `TestExtremoAExtremo`.

    Que la guarda **aborta la corrida entera** en vez de anotarse como el
    fallo de cada ventana vive desde la Decisión B (2026-10-14) sólo en el
    primer escenario de unidad-6-el-backfill-vacio-no-es-silencioso.feature,
    que proyecta tres ventanas y además exige que no salga ningún resumen y
    que `concesion` y `cuarentena` sigan vacías."""

    def test_proyectar_una_ventana_sin_la_taxonomia_cargada_aborta(self, conn):
        _cargar_fixture_en_l0(conn)
        # La taxonomía NO se carga: es exactamente el olvido de operación
        # que la guarda nombra.

        with pytest.raises(TaxonomiaInstrumentosVacia) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA)

        mensaje = str(excinfo.value)
        assert "instrumentos" in mensaje
        # El mensaje dice el ARREGLO, no sólo el síntoma: es un error de
        # operación y quien lo lee tiene que saber qué correr.
        assert "taxonomias" in mensaje

    def test_no_se_cuarentena_ni_un_registro_antes_de_abortar(self, conn):
        """Lo que separa esta guarda de "la ventana acaba fallando de
        todos modos": aborta **antes** del primer registro, así que no
        deja ni una fila de cuarentena ni una de `concesion`."""
        _cargar_fixture_en_l0(conn)

        with pytest.raises(TaxonomiaInstrumentosVacia):
            proyectar_ventana(conn, ventana=VENTANA)

        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA) == []
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA) == []
        assert _ultimo_valor_de_la_secuencia(conn) == 1


class TestElUmbralDeCuarentenaEstaDerivado:
    """Unidad 6, C-42, segunda mitad, en aritmética pura: el umbral y sus
    bordes, sin base de datos. Los tres números son los tres medidos sobre
    la misma población -- las 291 organizaciones del día de la fixture.

    **Y desde la ronda A de arreglos, también sobre los dos mega-días.**
    Hasta entonces toda la población de `leidos` en esta clase era
    `{0, 1, 291}`: la cara 4 del defecto de la casa -- la rama a la escala
    en la que esta guarda va a correr de verdad no existía para los tests.
    Lo que 291 no puede ver, medido: `UMBRAL_CUARENTENA = 0.9954` se
    comporta a 291 exactamente igual que 0,995 (pasa 289, rechaza 290, y el
    mensaje sigue diciendo 99,5 %) y a 4.596 deja perder una fila más."""

    #: Los dos mega-días que la unidad 6 recorrió enteros, con el techo que
    #: `UMBRAL_CUARENTENA` les deja: `(leidos, pasa_hasta, rechaza_desde)`.
    #: 4.291 es 2025-12-01 y 4.596 es 2025-11-03 -- las dos cifras están
    #: medidas y escritas en `db/paginas_redactadas.py:979` y `db/concesiones_versionadas.py:185`, no elegidas
    #: aquí. El techo es `⌊0,995·n⌋`, calculado a mano a propósito: un
    #: esperado derivado de la misma fórmula que la guarda no comprueba
    #: nada.
    MEGA_DIAS = ((4291, 4269, 4270), (4596, 4573, 4574))

    def test_el_escenario_de_aceptacion_de_la_unidad_4_queda_por_debajo(self):
        """289 de 291 = 99,312 % es un estado que este repositorio
        **sostiene a propósito** (criterio de aceptación de la unidad 4:
        cuarentena y reproceso desde L0 sin red). El umbral tiene que
        dejarlo pasar o habría que desactivarlo para trabajar.

        Y por eso esta guarda no necesita suelo, al revés que
        `concesiones_versionadas.MINIMO_PARA_JUZGAR_MERMA`: un umbral que
        deja pasar 289 de 291 está por encima de 1/2, así que una
        cuarentena suelta sólo lo supera en una ventana de un registro."""
        proyeccion._verificar_tasa_de_cuarentena(ventana=VENTANA, leidos=291, cuarentenados=289)

    def test_un_registro_mas_ya_lo_supera(self):
        """Y justo por encima, rechaza: el umbral no es decorativo."""
        with pytest.raises(proyeccion.CuarentenaExcesiva):
            proyeccion._verificar_tasa_de_cuarentena(
                ventana=VENTANA, leidos=291, cuarentenados=290
            )

    def test_el_cero_por_vacio_no_se_juzga_y_el_cero_por_roto_si(self):
        """La restricción 6 de la unidad, en dos líneas: una ventana que
        no trajo nada no es asunto de esta guarda (ese cero es de
        `LoteVacio` y de `conteos_dia.accion = 'vacia'`); una que trajo
        uno y no escribió ninguno sí."""
        proyeccion._verificar_tasa_de_cuarentena(ventana=VENTANA, leidos=0, cuarentenados=0)
        with pytest.raises(proyeccion.CuarentenaExcesiva):
            proyeccion._verificar_tasa_de_cuarentena(ventana=VENTANA, leidos=1, cuarentenados=1)

    def test_el_techo_del_mega_dia_esta_en_filas_y_no_solo_en_porcentaje(self):
        """**Cara 4 del defecto de la casa, cerrada.** La consecuencia que
        el comentario de `UMBRAL_CUARENTENA` publica --"una ventana puede
        perder hasta el 99,4 %"-- es el techo de una ventana de 291 filas:
        289 concesiones. Sobre el mayor día real del año son **4.573**, y
        esa magnitud no aparecía en ningún sitio del código.

        Qué otra cosa podría satisfacer estas aserciones: cualquier guarda
        que aceptase `techo` y rechazase `uno_mas` para los dos mega-días.
        Eso es exactamente la propiedad, no una coincidencia -- el par
        (pasa, rechaza) en el borde es lo único que fija un umbral. Lo que
        NO afirman, y hace falta decirlo: que 0,995 sea el valor correcto.
        Afirman qué precio tiene, con su denominador."""
        for leidos, techo, uno_mas in self.MEGA_DIAS:
            proyeccion._verificar_tasa_de_cuarentena(
                ventana=VENTANA, leidos=leidos, cuarentenados=techo
            )
            with pytest.raises(proyeccion.CuarentenaExcesiva):
                proyeccion._verificar_tasa_de_cuarentena(
                    ventana=VENTANA, leidos=leidos, cuarentenados=uno_mas
                )

    def test_el_mensaje_del_mega_dia_lleva_su_denominador_real_y_no_el_de_291(self):
        """Restricción 5 a escala de mega-día. Un mensaje probado sólo
        sobre 291 no acredita que el denominador sea el de la ventana en
        vez de una constante: aquí el denominador es 4.596."""
        with pytest.raises(proyeccion.CuarentenaExcesiva) as excinfo:
            proyeccion._verificar_tasa_de_cuarentena(
                ventana=VENTANA, leidos=4596, cuarentenados=4574
            )

        mensaje = str(excinfo.value)
        assert "4596" in mensaje
        assert "4574" in mensaje
        assert proyeccion.POBLACION_CUARENTENA in mensaje

    def test_el_mensaje_lleva_denominador_y_nombre_de_poblacion(self):
        """Restricción 5 de la unidad: toda cifra publicada lleva su
        denominador y el nombre de su población. Una tasa a secas no dice
        sobre qué se ha medido."""
        with pytest.raises(proyeccion.CuarentenaExcesiva) as excinfo:
            proyeccion._verificar_tasa_de_cuarentena(
                ventana=VENTANA, leidos=291, cuarentenados=291
            )

        mensaje = str(excinfo.value)
        assert "291" in mensaje
        assert proyeccion.POBLACION_CUARENTENA in mensaje
        assert "99,5" in mensaje or "99.5" in mensaje


@pytest.mark.db
class TestTasaDeCuarentenaSobreLaVentana:
    """La misma guarda atravesando el conductor entero, con población de
    verdad: las 291 organizaciones del fixture contra una taxonomía que
    tiene filas pero ninguna que empareje.

    El control positivo -- 289 de 291, el escenario de aceptación de la
    unidad 4, se confirma -- atraviesa el conductor en
    `TestUnaRoturaSobreUnaFilaYaResuelta::test_un_replay_ordinario_no_cuenta_como_reabierta`
    y en `TestLaCuotaDeRangoSobrePoblacionReal`; el mensaje con su
    denominador y su población, en `TestElUmbralDeCuarentenaEstaDerivado`."""

    def test_no_queda_escrita_ni_una_fila_de_las_291_cuarentenas(self, conn):
        """La guarda salta con las 291 filas de cuarentena ya insertadas
        en la transacción: lo que prueba que la ventana no se confirma es
        que después no quede ninguna."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn,
            excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION, ID_INSTRUMENTO_GARANTIA}),
        )

        with pytest.raises(proyeccion.CuarentenaExcesiva):
            proyectar_ventana(conn, ventana=VENTANA)

        assert concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA) == []
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA) == []

    def test_la_ventana_cuenta_como_fallo_y_el_barrido_sigue(self, conn):
        """A diferencia de la taxonomía vacía, una tasa alta puede ser de
        un día concreto (la fuente publicó un instrumento que la taxonomía
        todavía no tiene), así que se anota y el rango continúa -- pero la
        corrida no sale limpia."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(
            conn,
            excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION, ID_INSTRUMENTO_GARANTIA}),
        )

        resumen = proyectar(conn, date(2026, 9, 3), date(2026, 9, 4))

        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == [VENTANA]
        assert resumen["ventanas"] == 1  # el 2026-09-04, que L0 no sostiene
        assert list(resumen["motivos_de_fallo"]) == [VENTANA]
        assert resumen["motivos_de_fallo"][VENTANA].startswith("CuarentenaExcesiva: ")


#: **Las cinco tasas de cuarentena que este repositorio ha medido sobre
#: datos reales**, `(ventana, leidos, cuarentenados)`, y la población de
#: la que sale `UMBRAL_CUARENTENA_RANGO`. Las cuatro primeras cifras de
#: `leidos` son organizaciones que L0 sostuvo de verdad; la quinta
#: columna de cuarentena que no es cero son las 150 filas de D6-9.
#:
#: | ventana | leídos | cuarentenados |
#: |---|---|---|
#: | 2026-09-03 | 291 | 0 |
#: | 2025-01-01 | 1.585 | 0 |
#: | 2025-06-30 | 5.186 | 0 |
#: | 2025-11-03 | 4.596 | **150** |
#: | 2025-12-01 | 4.291 | 0 |
#:
#: **La procedencia de cada fila, con su cobertura L0 y su fecha de
#: medición, está en `docs/superpowers/specs/ingestion/08-measurements.md`
#: §"Projection L0 -> L1"** -- versionada desde la ronda D, porque hasta
#: entonces vivía en notas de sesión ignoradas por git y en un directorio
#: temporal que se borra.
#:
#: El 2025-06-30 **no** estaba en el encargo del arreglo de la ronda C,
#: que enumeraba cuatro: se añadió porque la población manda sobre la
#: premisa.
CUARENTENA_MEDIDA = (
    ("2026-09-03", 291, 0),
    ("2025-01-01", 1585, 0),
    ("2025-06-30", 5186, 0),
    ("2025-11-03", 4596, 150),
    ("2025-12-01", 4291, 0),
)

#: El agregado de la tabla de arriba: 150 de 15.949 = 0,9405 %. Es la
#: única "tasa de rango" que este repositorio ha medido nunca.
LEIDOS_MEDIDOS = sum(leidos for _, leidos, _ in CUARENTENA_MEDIDA)
CUARENTENADOS_MEDIDOS = sum(c for _, _, c in CUARENTENA_MEDIDA)


def _verificar_rango(
    *,
    leidos,
    cuarentenados,
    proyectadas=("2025-01-01", "2025-01-02"),
    sin_intentar=(),
    con_fallo=(),
):
    """Llamada corta a la guarda pura, con los dos números delante. Las
    tres listas tienen valor por defecto porque los tests del umbral y del
    suelo de denominador hablan de la aritmética, no de qué ventana se
    proyectó -- **dos** ventanas por defecto, que es el otro suelo:
    `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO`, probado aparte."""
    proyeccion._verificar_cuota_de_cuarentena_del_rango(
        leidos=leidos,
        cuarentenados=cuarentenados,
        proyectadas=tuple(proyectadas),
        sin_intentar=tuple(sin_intentar),
        con_fallo=tuple(con_fallo),
    )


class TestLaCuotaDeCuarentenaDeRangoEstaDerivada:
    """La cuota de RANGO, en aritmética pura y sin base de datos: el
    hueco que `UMBRAL_CUARENTENA` dice de sí mismo que no cubre --
    *"juzga cada ventana por separado, así que 365 días al 99 % pasan uno
    a uno"*.

    Toda la población de estos tests está medida: las cinco ventanas de
    `CUARENTENA_MEDIDA` y las dos escalas que separan este umbral de sus
    vecinos. La cara 4 del defecto de la casa se cierra por construcción
    -- `leidos` va de 1 a 365.000 y no de `{0, 1, 291}`."""

    def test_la_poblacion_medida_entera_pasa_en_cualquier_orden(self):
        """**El control positivo que manda.** Las cinco ventanas medidas,
        acumuladas prefijo a prefijo en las 120 ordenaciones posibles:
        ninguna dispara la cuota. Si la disparase, el arreglo estaría
        rechazando lo único que este repositorio ha visto de verdad --
        que es la forma exacta de guarda que hay que desactivar para
        trabajar.

        Las 120 ordenaciones y no sólo la cronológica porque la cuota se
        evalúa **después de cada ventana**: lo que se juzga es cada
        prefijo, y el peor prefijo juzgable es el mega-día de D6-9 con la
        ventana más pequeña detrás (150 de 4.887 = 3,069 %); el 3,2637 %
        del mega-día solo es la cota que fija el umbral, aunque ese
        prefijo de una ventana no llegue a juzgarse."""
        for orden in itertools.permutations(CUARENTENA_MEDIDA):
            leidos = cuarentenados = 0
            for indice, (_ventana, l_ventana, c_ventana) in enumerate(orden):
                leidos += l_ventana
                cuarentenados += c_ventana
                _verificar_rango(
                    leidos=leidos,
                    cuarentenados=cuarentenados,
                    proyectadas=[v for v, _, _ in orden[: indice + 1]],
                    sin_intentar=[v for v, _, _ in orden[indice + 1 :]],
                )

    def test_el_techo_del_rango_esta_en_filas_y_no_solo_en_porcentaje(self):
        """Restricción 5 aplicada al precio: sobre el mayor día real,
        `UMBRAL_CUARENTENA_RANGO` deja perder **229 filas** de 4.596
        antes de parar la corrida (`⌊0,05·4.596⌋ = 229`, calculado a mano:
        un esperado derivado de la fórmula de la guarda no comprueba
        nada). La ventana sola dejaba perder 4.573.

        **El denominador son 4.596 acumulados sobre DOS ventanas o más**
        -- las que `_verificar_rango` pone por defecto --, no un día
        corrido como su propio rango: ahí esta cuota no juzga y el precio
        es otro. Lo mide el test de abajo; esta cifra no se publica sin
        él."""
        _verificar_rango(leidos=4596, cuarentenados=229)
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            _verificar_rango(leidos=4596, cuarentenados=230)

    def test_las_229_filas_no_son_el_precio_de_un_dia_corrido_solo(self):
        """**El sesgo de la cifra de arriba, aplicado en vez de sabido**
        (C-47 es exactamente este defecto: una medición con denominador y
        población correctos cuyo sesgo conocido nunca se aplica).

        `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2` sale del mismo commit
        que el umbral, así que el mayor día real corrido como su propio
        rango **no llega nunca a esta cuota**: no pierde 229 de 4.596,
        puede perder los 4.596 menos los 23 que la guarda de ventana
        confirma. Las 229 son el precio de un rango de dos ventanas o más
        cuyo acumulado sea 4.596."""
        # Un día solo, a la tasa que la guarda de ventana confirma a
        # propósito: esta cuota no dice nada.
        _verificar_rango(leidos=4596, cuarentenados=4573, proyectadas=["2025-11-03"])
        # Y tampoco a 230, que es donde sí para en cuanto hay dos ventanas.
        _verificar_rango(leidos=4596, cuarentenados=230, proyectadas=["2025-11-03"])
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            _verificar_rango(
                leidos=4596, cuarentenados=230, proyectadas=["2025-11-03", "2025-11-04"]
            )

    def test_el_suelo_esta_derivado_del_umbral_y_no_elegido(self):
        """`MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO` es el denominador a partir
        del cual **una cuarentena suelta** -- el caso ordinario, y medido:
        las 150 de D6-9 existen en producción -- deja de superar la cuota.
        Por debajo la superaría, y la guarda rechazaría el funcionamiento
        normal en vez de una anomalía.

        Escrito como la propiedad y no como la fórmula: `1 / 19 = 5,26 %`
        está por encima del 5 % y `1 / 20 = 5 %` no."""
        suelo = proyeccion.MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO
        assert 1 > proyeccion.UMBRAL_CUARENTENA_RANGO * (suelo - 1)
        assert 1 <= proyeccion.UMBRAL_CUARENTENA_RANGO * suelo
        for leidos in range(suelo, 6000):
            _verificar_rango(leidos=leidos, cuarentenados=1)

    def test_en_el_suelo_la_cuota_ya_juzga(self):
        """Y el otro lado del suelo, que es lo que impide que sea una
        puerta abierta: en cuanto el rango acumula el denominador del
        suelo, una ventana que se va entera a cuarentena para la corrida."""
        suelo = proyeccion.MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO
        _verificar_rango(leidos=suelo - 1, cuarentenados=suelo - 1)
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            _verificar_rango(leidos=suelo, cuarentenados=suelo)

    def test_el_hueco_entre_los_dos_suelos_esta_medido_y_no_supuesto(self):
        """**El hueco que ninguna de las dos guardas ve**, escrito como
        test porque un hueco declarado es lo más barato de verificar y lo
        más fácil de olvidar.

        El comentario de `MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO` dice que lo
        que el suelo deja pasar lo tapa `UMBRAL_CUARENTENA`, *"que juzga
        esa ventana entera y a 1/1 lanza"*. Es cierto a 1/1 y falso en
        medio: tres ventanas de 6 registros con 2 en cuarentena cada una
        son **6 de 18 = 33,33 %** perdido, y no lo ve ninguna de las dos --
        el rango no llega al suelo de denominador (18 < 20) y cada ventana
        está en el 33 %, lejísimos del 99,5 %.

        No es alcanzable con la población real medida (el día más pequeño
        que este repositorio ha proyectado trae 291 organizaciones), y por
        eso el hueco se declara en vez de cerrarse. Si alguien mueve
        cualquiera de los dos suelos, este test dice qué deja de ser
        cierto."""
        _verificar_rango(
            leidos=18, cuarentenados=6, proyectadas=["2025-01-01", "2025-01-02", "2025-01-03"]
        )
        for _ in range(3):
            proyeccion._verificar_tasa_de_cuarentena(
                ventana="2025-01-01", leidos=6, cuarentenados=2
            )

    def test_un_rango_de_una_sola_ventana_no_es_un_rango(self):
        """**El segundo suelo, y lo midió la tanda.** Con una sola ventana
        confirmada, `leidos` y `cuarentenados` del rango SON los de la
        ventana: las dos guardas juzgarían el mismo número con dos
        umbrales. Y ese número tiene decisión del propietario detrás --
        289 de 291 es el escenario de aceptación de la unidad 4, un día
        que se confirma a propósito. La cuota de rango sólo habla de la
        COMPOSICIÓN de ventanas, que es lo que la de ventana no ve.

        En cuanto hay dos, habla."""
        _verificar_rango(leidos=291, cuarentenados=289, proyectadas=["2026-09-03"])
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            _verificar_rango(
                leidos=291, cuarentenados=289, proyectadas=["2026-09-03", "2026-09-04"]
            )

    def test_el_mensaje_lleva_numerador_denominador_porcentaje_umbral_y_poblacion(self):
        """Restricción 5 de la unidad 6, en el sitio donde se lee. Y la
        población es **otra** que la de la ventana: el denominador de
        rango sólo suma las ventanas que se llegaron a proyectar."""
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _verificar_rango(
                leidos=4596,
                cuarentenados=460,
                proyectadas=["2025-11-03", "2025-11-04"],
                sin_intentar=["2025-11-05", "2025-11-06"],
            )

        mensaje = str(excinfo.value)
        assert "460" in mensaje
        assert "4596" in mensaje
        assert "10.009%" in mensaje  # 460/4596, con tres decimales
        assert f"{proyeccion.UMBRAL_CUARENTENA_RANGO:.1%}" in mensaje
        # La población lleva dentro cuántas ventanas aportaron el
        # denominador, así que se nombra con su cifra. **Esta afirmación no
        # vale por sí sola** -- compara la constante consigo misma, que es
        # como la ronda C dejó pasar un nombre falso --; quien comprueba
        # que el nombre dice la verdad es
        # `TestElParteDeUnaCorridaParada::test_el_nombre_de_la_poblacion_se_comprueba_contra_la_aritmetica`,
        # que escribe el texto a mano contra la aritmética.
        assert proyeccion.POBLACION_CUARENTENA_RANGO.format(ventanas=2) in mensaje

    def test_el_mensaje_dice_lo_proyectado_lo_fallido_y_lo_que_no_se_intento(self):
        """Lo que un operador necesita para reanudar sin volver a
        proyectar lo que ya está: qué se intentó, qué falló y **desde
        dónde** sigue pendiente. Y que no se pueda leer como "rango
        completo"."""
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _verificar_rango(
                leidos=1000,
                cuarentenados=500,
                proyectadas=["2025-01-01", "2025-01-03"],
                sin_intentar=["2025-01-04", "2025-01-05", "2025-01-06"],
                con_fallo=["2025-01-02"],
            )

        error = excinfo.value
        assert error.proyectadas == ("2025-01-01", "2025-01-03")
        assert error.sin_intentar == ("2025-01-04", "2025-01-05", "2025-01-06")
        assert error.con_fallo == ("2025-01-02",)
        mensaje = str(error)
        assert "2025-01-02" in mensaje  # la que falló, por su nombre
        assert "2025-01-04" in mensaje and "2025-01-06" in mensaje  # lo pendiente
        assert "no se" in mensaje.lower()


class TestElBordeDeLaUltimaVentanaDelRango:
    """Cuando la cuota salta en la **última** ventana (`sin_intentar`
    vacío) no queda nada por intentar: el rango se intentó entero y
    terminó por encima de la cuota. **No es lo mismo que una corrida
    parada a mitad**, y el operador tiene que hacer una cosa distinta
    --mirar la tasa, no reanudar--, así que el parte tiene que decir una
    cosa distinta.

    Es, además, el desenlace **más probable** de un backfill real: la tasa
    acumulada se cruza tarde, no en la ventana 2.

    Hasta la ronda D esta rama no tenía un solo test encima y el mensaje
    decía a la vez *"no queda ninguna ventana por intentar"* y *"Mírala
    antes de reanudar por la primera ventana que no se intentó"* -- una
    instrucción que no se puede seguir."""

    def test_sin_ventanas_pendientes_el_parte_no_promete_una_para_reanudar(self):
        """500 de 9.192 (5,44 %) en un rango de dos ventanas, las dos
        confirmadas. La cuota salta y no hay ninguna ventana pendiente."""
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _verificar_rango(
                leidos=9192,
                cuarentenados=500,
                proyectadas=["2025-01-01", "2025-01-02"],
                sin_intentar=[],
            )

        error = excinfo.value
        mensaje = str(error)
        assert error.sin_intentar == ()
        assert error.rango_intentado_entero is True
        # Lo que no se puede prometer: una ventana que no existe.
        assert "reanudar por la primera ventana que no se intentó" not in mensaje
        # Ni llamar "parada" a una corrida que llegó al final del rango.
        assert "la corrida se para en" not in mensaje
        # Lo que sí es cierto, y es lo único que era cierto antes.
        assert "no queda ninguna ventana por intentar" in mensaje
        assert "El rango se intentó entero" in mensaje

    def test_con_ventanas_pendientes_el_parte_sigue_diciendo_por_donde_reanudar(self):
        """**Control positivo, y es el que hace que el de arriba
        signifique algo**: el caso de la corrida parada a mitad no cambia.
        Un mensaje que dejase de decir por dónde reanudar pasaría el test
        de arriba y rompería éste."""
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _verificar_rango(
                leidos=9192,
                cuarentenados=500,
                proyectadas=["2025-01-01", "2025-01-02"],
                sin_intentar=["2025-01-03", "2025-01-04"],
            )

        error = excinfo.value
        mensaje = str(error)
        assert error.rango_intentado_entero is False
        assert "la corrida se para en '2025-01-02'" in mensaje
        assert "reanudar por la primera ventana que no se intentó" in mensaje
        assert "2 ventana(s) NO se han intentado (2025-01-03..2025-01-04)" in mensaje
        assert "El rango se intentó entero" not in mensaje


def _plan_de_ventanas(monkeypatch, plan):
    """Sustituye `proyectar_ventana` por un plan `ventana -> (leidos,
    cuarentenados)` (o una excepción que lanzar), y devuelve la lista de
    ventanas que el conductor llega a **intentar**.

    Es la única forma de meterle a `proyectar` población de RANGO de
    verdad -- cientos de ventanas, con los tamaños medidos -- sin pedirle
    a Postgres 365 días de mega-día. Lo que se prueba aquí es el
    conductor: cómo acumula, cuándo para y qué dice haber hecho; lo que
    se prueba contra la base, con las 2.739 organizaciones reales del
    2025-11-20, está más abajo."""
    intentadas: list[str] = []

    def falso_proyectar_ventana(conn, *, ventana):
        intentadas.append(ventana)
        efecto = plan(ventana)
        if isinstance(efecto, Exception):
            raise efecto
        leidos, cuarentenados = efecto
        return ResultadoVentana(
            ventana=ventana,
            leidos=leidos,
            nuevas=leidos - cuarentenados,
            sin_cambios=0,
            corregidas=0,
            reparseadas=0,
            desplazadas=0,
            lapidas=0,
            cuarentenados=cuarentenados,
            reabiertas=0,
            sustituidas=0,
        )

    monkeypatch.setattr(proyeccion, "proyectar_ventana", falso_proyectar_ventana)
    return intentadas


class _ConexionDePapel:
    """La conexión que `_main` abre y cierra cuando el test no quiere
    Postgres. Lo que se prueba con ella es el **rótulo y el parte**, que se
    componen en `_main` y en `proyectar` antes de cualquier SQL; la mitad
    que sí toca la base está en `TestLaCuotaDeRangoSobrePoblacionReal`."""

    def close(self) -> None:
        pass


def _main_con_plan(monkeypatch, plan, desde: str, hasta: str) -> SystemExit:
    """`python -m boe_agent.comandos.proyeccion desde hasta` con el plan de ventanas
    de `_plan_de_ventanas`, sin base y sin migraciones. Devuelve el
    `SystemExit` con el que sale."""
    _plan_de_ventanas(monkeypatch, plan)
    monkeypatch.setattr(proyeccion, "abrir", lambda: _ConexionDePapel())
    monkeypatch.setattr("sys.argv", ["proyeccion", desde, hasta])

    with pytest.raises(SystemExit) as excinfo:
        proyeccion._main()
    return excinfo.value


def _parte_impreso(salida: str, rotulo: str) -> dict:
    """El parte que `_main` imprime, leído como diccionario. Que se pueda
    leer así es la mitad del asunto: `excedida.resumen = None` imprime la
    palabra `None` y aquí no hay nada que leer."""
    lineas = [linea for linea in salida.splitlines() if linea.startswith(rotulo)]
    assert len(lineas) == 1, f"esperaba una línea que empiece por {rotulo!r}: {salida!r}"
    return ast.literal_eval(lineas[0][lineas[0].index("{") :])


#: Un año entero, que es la escala a la que este backfill va a correr.
ENERO = date(2025, 1, 1)
NOCHEVIEJA = date(2025, 12, 31)
DIAS_DE_2025 = 365


class TestLaCuotaDeRangoAEscalaDeAnio:
    """El conductor de rango con **365 ventanas**, no tres. Los tamaños de
    `leidos` son los medidos (`CUARENTENA_MEDIDA`), y las dos escalas que
    pide la cara 4 están las dos: la que la cuota tiene que dejar pasar
    (un año como el medido) y la que tiene que rechazar (el año al 99 %
    que `UMBRAL_CUARENTENA` deja pasar ventana a ventana)."""

    def _tamano_medido(self, ventana: str) -> tuple[int, int]:
        """El tamaño de una de las cinco ventanas medidas, rotando. Un año
        de días de 291 registros no sería un año de este backfill."""
        dia = date.fromisoformat(ventana)
        _, leidos, cuarentenados = CUARENTENA_MEDIDA[dia.toordinal() % len(CUARENTENA_MEDIDA)]
        return leidos, cuarentenados

    def test_un_anio_como_el_medido_se_proyecta_entero(self, monkeypatch):
        """**Control positivo a escala de año.** 365 ventanas con los
        tamaños y las cuarentenas medidos -- incluidos los días con las
        150 filas de D6-9 -- y la corrida llega a Nochevieja. Un umbral
        que parase aquí sería un umbral que hay que desactivar para
        hacer el backfill."""
        intentadas = _plan_de_ventanas(monkeypatch, self._tamano_medido)

        resumen = proyectar(object(), ENERO, NOCHEVIEJA)

        assert len(intentadas) == DIAS_DE_2025
        assert resumen["ventanas"] == DIAS_DE_2025
        assert resumen["fallos"] == 0
        assert resumen["leidos"] > 1_000_000  # población de rango de verdad
        assert resumen["cuarentenados"] / resumen["leidos"] < proyeccion.UMBRAL_CUARENTENA_RANGO

    def test_el_anio_al_99_por_ciento_que_la_ventana_deja_pasar_se_para_en_el_dia_2(
        self, monkeypatch
    ):
        """**El hueco, cerrado.** 4.573 de 4.596 (99,4996 %) es la tasa
        medida que `UMBRAL_CUARENTENA` confirma ventana a ventana (lo fija
        `TestElUmbralDeCuarentenaEstaDerivado::test_el_techo_del_mega_dia_esta_en_filas_y_no_solo_en_porcentaje`,
        sin lo cual esto no sería el hueco sino un duplicado): 23
        filas escritas de un mega-día y la corrida saliendo con 0. A 365
        días eso son 365 ventanas "procesadas", 1.669.145 filas retenidas
        y 8.395 escritas -- medido, no supuesto.

        Para en la **segunda**, que es donde empieza a haber rango
        (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO`): 9.192 leídos en vez
        de 1.677.540."""
        intentadas = _plan_de_ventanas(monkeypatch, lambda _v: (4596, 4573))

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyectar(object(), ENERO, NOCHEVIEJA)

        error = excinfo.value
        assert intentadas == ["2025-01-01", "2025-01-02"]
        assert error.proyectadas == ("2025-01-01", "2025-01-02")
        assert error.leidos == 2 * 4596
        assert len(error.sin_intentar) == DIAS_DE_2025 - 2
        assert error.sin_intentar[0] == "2025-01-03"
        assert error.sin_intentar[-1] == "2025-12-31"

    def test_un_anio_al_4_5_por_ciento_pasa_y_uno_al_5_5_se_para(self, monkeypatch):
        """La población que separa 0,05 de los dos vecinos que la
        derivación consideró -- 4 % y 6,5 % --, a escala de año y
        atravesando el conductor: 365 ventanas de 10.000 al 4,5 % llegan a
        Nochevieja (a 4 % se pararían); al 5,5 % la corrida para (a 6,5 %
        seguiría)."""
        intentadas = _plan_de_ventanas(monkeypatch, lambda _v: (10000, 450))
        resumen = proyectar(object(), ENERO, NOCHEVIEJA)
        assert resumen["ventanas"] == DIAS_DE_2025
        assert len(intentadas) == DIAS_DE_2025

        _plan_de_ventanas(monkeypatch, lambda _v: (10000, 550))
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            proyectar(object(), ENERO, NOCHEVIEJA)

    def test_las_ventanas_que_fallan_no_entran_en_el_denominador(self, monkeypatch):
        """La población de esta cuota tiene nombre propio porque su
        denominador **no** es el rango: una ventana que falló no escribió
        nada y no aporta `leidos`. Aquí la mitad del rango falla y el
        denominador es exactamente el de la otra mitad."""

        fallidas = ("2025-01-01", "2025-01-02", "2025-01-03")

        def plan(ventana):
            if ventana in fallidas:
                return concesiones_versionadas.LoteVacio(f"{ventana}: L1 sostiene lo que L0 ya no trae")
            return (1000, 100)

        _plan_de_ventanas(monkeypatch, plan)

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyectar(object(), ENERO, NOCHEVIEJA)

        error = excinfo.value
        # Tres ventanas fallidas delante y el denominador sigue siendo el
        # de las dos que se proyectaron: 200/2.000, no 200/5.000.
        assert error.con_fallo == fallidas
        assert error.proyectadas == ("2025-01-04", "2025-01-05")
        assert error.leidos == 2000
        assert error.cuarentenados == 200

    def test_la_cuota_se_evalua_por_prefijos_y_eso_es_la_decision(self, monkeypatch):
        """**Dónde se evalúa, pinchado como propiedad.** Evaluar después
        de cada ventana es evaluar cada PREFIJO, y el final del rango es
        uno de ellos: detecta todo lo que detectaría una evaluación al
        final, y además para antes de escribir el resto.

        El precio, que se dice en voz alta: un mismo conjunto de ventanas
        da un veredicto distinto según el orden. Diez ventanas al 90 % al
        principio paran la corrida en la primera; las mismas diez al final
        quedan diluidas por los 355 días limpios (9.000 de 365.000 =
        2,47 %) y no la paran. La cuota juzga el prefijo tal y como es, no
        como habría acabado."""
        rotas_al_principio = {(ENERO + timedelta(days=n)).isoformat() for n in range(10)}
        intentadas_al_principio = _plan_de_ventanas(
            monkeypatch,
            lambda v: (1000, 900) if v in rotas_al_principio else (1000, 0),
        )
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyectar(object(), ENERO, NOCHEVIEJA)
        assert excinfo.value.proyectadas == ("2025-01-01", "2025-01-02")
        assert len(intentadas_al_principio) == 2  # 363 días sin escribir nada

        rotas_al_final = {(NOCHEVIEJA - timedelta(days=n)).isoformat() for n in range(10)}
        intentadas = _plan_de_ventanas(
            monkeypatch,
            lambda v: (1000, 900) if v in rotas_al_final else (1000, 0),
        )
        resumen = proyectar(object(), ENERO, NOCHEVIEJA)
        assert len(intentadas) == DIAS_DE_2025
        assert resumen["cuarentenados"] == 9000
        assert resumen["cuarentenados"] / resumen["leidos"] < proyeccion.UMBRAL_CUARENTENA_RANGO

    def test_al_completar_ve_la_ventana_que_dispara_la_cuota(self, monkeypatch):
        """El parte por ventana se emite antes de que la cuota pare: quien
        lee la salida ve la ventana que la disparó, no un corte a
        oscuras."""
        _plan_de_ventanas(monkeypatch, lambda _v: (4596, 4573))
        vistas: list[str] = []

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            proyectar(object(), ENERO, NOCHEVIEJA, al_completar=lambda r: vistas.append(r.ventana))

        assert vistas == ["2025-01-01", "2025-01-02"]


class TestElParteDeUnaCorridaParada:
    """Todo lo que va **desde que la guarda decide parar hasta que el
    operador lee por qué**. La ronda C dejó ese tramo entero sin dientes:
    el parte parcial se podía borrar con la suite en verde (y lo que se
    imprimía era `None`), el mensaje podía nombrar una ventana distinta de
    aquella en la que la corrida se paró, contar mal las intentadas y
    mentir sobre su propia población.

    **La población de estos tests está elegida para que ningún número sea
    dos cosas a la vez**, que es como los tests de la ronda C pasaban por
    coincidencia: el rango pedido es 2025-03-01..2025-03-10 (diez
    ventanas), las dos primeras fallan, las dos siguientes proyectan 1.000
    leídos con 100 en cuarentena, y la cuota salta en 2025-03-04 con 200 de
    2.000 = 10 %. Así:

    - la ventana donde se para (`2025-03-04`) **no** es un extremo del
      rango pedido;
    - la primera proyectada (`2025-03-03`) **no aparece en ninguna otra
      parte** del mensaje, así que si aparece es que el mensaje nombra la
      ventana equivocada;
    - el denominador (2.000) no es ni el del rango pedido (10.000) ni el de
      lo intentado (4.000)."""

    DESDE = date(2025, 3, 1)
    HASTA = date(2025, 3, 10)
    VENTANAS_PEDIDAS = 10
    FALLIDAS = ("2025-03-01", "2025-03-02")
    PROYECTADAS = ("2025-03-03", "2025-03-04")

    def _plan(self, ventana):
        if ventana in self.FALLIDAS:
            return concesiones_versionadas.LoteVacio(f"{ventana}: L1 sostiene lo que L0 ya no trae")
        return (1000, 100)

    def _parar(self, monkeypatch) -> proyeccion.CuotaDeCuarentenaDeRangoExcedida:
        _plan_de_ventanas(monkeypatch, self._plan)
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            # `object()` y no una conexión: `_plan_de_ventanas` sustituye
            # todo lo que tocaría la base, así que nunca se usa.
            proyectar(object(), self.DESDE, self.HASTA)  # type: ignore[arg-type]  # `object()` hace de conexión y nunca se usa
        return excinfo.value

    def test_el_mensaje_nombra_la_ventana_en_la_que_se_paro_y_no_otra(self, monkeypatch):
        """El mensaje termina diciendo *"Mírala antes de reanudar"*, así
        que la ventana que nombra es la que el operador va a mirar. Tiene
        que ser la **última confirmada**, que es donde la corrida se paró,
        no la primera: en un rango largo la diferencia no es de un día."""
        error = self._parar(monkeypatch)
        mensaje = str(error)

        assert error.proyectadas == self.PROYECTADAS
        assert "la corrida se para en '2025-03-04'" in mensaje
        # La primera proyectada no sale por ninguna otra ruta del mensaje.
        assert "2025-03-03" not in mensaje

    def test_el_recuento_de_intentadas_cuenta_tambien_las_que_fallaron(self, monkeypatch):
        """Un parte no puede contradecirse a sí mismo: decir *"se
        intentaron 2, de las que 2 fallaron"* mientras publica dos ventanas
        confirmadas, y nombrar como fallidas dos fechas que caen **fuera**
        del intervalo que acaba de publicar como intentado."""
        error = self._parar(monkeypatch)
        mensaje = str(error)

        publicado = re.search(
            r"Se intentaron (\d+) ventana\(s\) \((\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d)\)",
            mensaje,
        )
        assert publicado is not None, mensaje
        cuantas = int(publicado.group(1))
        primera, ultima = publicado.group(2, 3)

        assert cuantas == len(error.proyectadas) + len(error.con_fallo) == 4
        assert (primera, ultima) == ("2025-03-01", "2025-03-04")
        # La propiedad, y no sólo las cifras: ninguna ventana que el
        # mensaje llame fallida puede caer fuera del intervalo que él mismo
        # publica como intentado.
        for fallida in error.con_fallo:
            assert primera <= fallida <= ultima

    def test_el_nombre_de_la_poblacion_se_comprueba_contra_la_aritmetica(self, monkeypatch):
        """**Restricción 5, verificada de verdad.** Las afirmaciones que
        había comparaban la constante consigo misma (`POBLACION_… in
        mensaje`), así que cualquier nombre pasaba -- incluido uno que
        dijese *"de TODO el rango pedido"*, que es justo la lectura que la
        constante existe para impedir.

        Aquí el texto está escrito **a mano** y se comprueba contra la
        aritmética que la función ejecuta: el denominador son las 2
        ventanas que se llegaron a proyectar, no las 10 pedidas ni las 4
        intentadas, y el nombre lleva ese 2 dentro. Si se cambia el
        nombre, este test hay que cambiarlo a mano: ése es el precio de que
        no se compare consigo mismo."""
        error = self._parar(monkeypatch)
        mensaje = str(error)

        # La aritmética: sólo lo proyectado aporta denominador.
        assert error.leidos == 2000
        assert len(error.proyectadas) == 2
        assert len(error.proyectadas) + len(error.con_fallo) == 4  # ni lo intentado

        # Y el texto que la nombra, con su cifra dentro.
        assert (
            "200 de los 2000 registros de organización que L0 sostuvo para las "
            "2 ventana(s) del rango que se llegaron a proyectar en cuarentena "
            "(10.000%)"
        ) in mensaje

    def test_el_parte_parcial_viaja_entero_con_la_excepcion(self, monkeypatch):
        """**El hallazgo mayor de la revisión de dientes**: el bloque que
        traslada el parte a la excepción se podía borrar entero con la
        suite en verde, y lo que el operador leía era `resumen PARCIAL
        (...): None`.

        El parte es el único sitio donde están las filas escritas: el
        mensaje da tasas y ventanas, no `nuevas`. Se compara **entero**
        para que no haya media asignación que pase."""
        error = self._parar(monkeypatch)

        assert error.resumen == {
            "ventanas": 2,
            "leidos": 2000,
            "nuevas": 1800,
            "sin_cambios": 0,
            "corregidas": 0,
            "reparseadas": 0,
            "desplazadas": 0,
            "lapidas": 0,
            "cuarentenados": 200,
            "reabiertas": 0,
            "sustituidas": 0,
            "fallos": 2,
            "ventanas_con_fallo": list(self.FALLIDAS),
            "motivos_de_fallo": {
                ventana: f"LoteVacio: {ventana}: L1 sostiene lo que L0 ya no trae"
                for ventana in self.FALLIDAS
            },
        }

    def test_main_imprime_el_parte_parcial_entero_y_no_la_palabra_None(
        self, monkeypatch, capsys
    ):
        """La mitad operativa del parte: lo que sale por `stdout` tiene que
        poder leerse como el parte, no como la palabra `None`. Se afirma
        sobre `ventanas` y `nuevas`, que `_informar` **no** imprime: la
        línea por ventana no puede sostener este verde."""
        salida_del_sistema = _main_con_plan(
            monkeypatch, self._plan, self.DESDE.isoformat(), self.HASTA.isoformat()
        )
        salida = capsys.readouterr().out

        parte = _parte_impreso(salida, "resumen PARCIAL")
        assert parte["ventanas"] == 2
        assert parte["nuevas"] == 1800
        assert parte["leidos"] == 2000
        assert parte["cuarentenados"] == 200
        assert parte["fallos"] == 2
        assert parte["ventanas_con_fallo"] == list(self.FALLIDAS)
        assert salida_del_sistema.code != 0

    def test_main_no_rotula_PARCIAL_un_rango_que_se_intento_entero(self, monkeypatch, capsys):
        """**El borde de la última ventana, atravesando `_main`.** Las dos
        ventanas del rango se intentaron y se confirmaron: el parte es el
        parte **completo** y llamarlo PARCIAL es la misma mentira de rótulo
        del otro lado. Sigue saliendo con código distinto de cero -- el
        rango está sucio --, pero no manda a nadie a reanudar por una
        ventana que no existe."""
        salida_del_sistema = _main_con_plan(
            monkeypatch,
            lambda ventana: (4596, 0) if ventana == "2025-01-01" else (4596, 500),
            "2025-01-01",
            "2025-01-02",
        )
        salida = capsys.readouterr().out

        assert "PARCIAL" not in salida
        parte = _parte_impreso(salida, "resumen COMPLETO PERO POR ENCIMA DE LA CUOTA")
        assert parte["ventanas"] == 2
        assert parte["leidos"] == 9192
        assert parte["cuarentenados"] == 500
        assert salida_del_sistema.code != 0
        assert "reanudar por la primera ventana que no se intentó" not in str(
            salida_del_sistema.code
        )

    def test_la_parada_de_corrida_no_se_degrada_a_fallo_de_ventana(self, monkeypatch):
        """**Que esto pare la corrida no puede depender de dónde está
        escrita la llamada.** La guarda se llama fuera del `try` que anota
        fallos de ventana, a propósito; pero si alguien mueve esas líneas
        dentro --o si algún día la lanza `proyectar_ventana`--, un
        `except ErrorIngesta` la convertiría en tres contadores y el bucle
        seguiría. Aquí se lanza desde dentro del `try` y tiene que subir
        igual: la propiedad la sostiene el **tipo**, no la colocación.

        El control positivo de que esto no apaga la anotación de fallos
        está al lado: `test_las_ventanas_que_fallan_no_entran_en_el_denominador`
        y `TestProyectarRangoDeVentanas::test_ventana_fallida_se_anota_y_las_demas_siguen`
        siguen anotando `LoteVacio` ventana a ventana."""

        def plan(ventana):
            return proyeccion.CuotaDeCuarentenaDeRangoExcedida(
                f"{ventana}: lanzada desde dentro del try de la ventana",
                leidos=1000,
                cuarentenados=1000,
                proyectadas=(ventana,),
                sin_intentar=(),
                con_fallo=(),
            )

        _plan_de_ventanas(monkeypatch, plan)

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            proyectar(object(), ENERO, NOCHEVIEJA)


class TestRegistroDeEventos:
    """`proyectar` deja `proyeccion.ventana` por ventana, `proyeccion.rango` al
    final y, cuando algo sale mal, `proyeccion.ventana_fallida` o
    `proyeccion.parada` (diseño 2026-10-20-registro)."""

    def test_un_rango_limpio_deja_una_proyeccion_ventana_por_dia_y_el_rango_en_info(
        self, monkeypatch
    ):
        _plan_de_ventanas(monkeypatch, lambda _v: (291, 1))

        with capturado() as eventos:
            proyectar(object(), ENERO, ENERO + timedelta(days=2))

        ventanas = eventos.de("proyeccion.ventana")
        assert [e["ventana"] for e in ventanas] == ["2025-01-01", "2025-01-02", "2025-01-03"]
        assert {e["level"] for e in ventanas} == {"INFO"}
        assert {e["fuente"] for e in ventanas} == {"bdns"}
        assert {(e["leidos"], e["nuevas"], e["cuarentenados"]) for e in ventanas} == {(291, 290, 1)}
        assert eventos.de("proyeccion.ventana_fallida") == []

        (rango,) = eventos.de("proyeccion.rango")
        assert rango["level"] == "INFO"
        assert rango["fuente"] == "bdns"
        assert (rango["desde"], rango["hasta"]) == ("2025-01-01", "2025-01-03")
        assert rango["ventanas"] == 3
        assert rango["fallos"] == 0
        assert rango["leidos"] == 3 * 291

    @pytest.mark.db
    def test_una_ventana_que_falla_deja_su_motivo_en_error_y_el_rango_en_warning(self, conn):
        _sembrar_vigente(conn, id_=900000002, fecha_concesion=date(2026, 9, 5), ventana="2026-09-05")
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)

        with capturado() as eventos:
            proyectar(conn, date(2026, 9, 3), date(2026, 9, 5))

        assert [e["ventana"] for e in eventos.de("proyeccion.ventana")] == ["2026-09-03", "2026-09-04"]
        (fallida,) = eventos.de("proyeccion.ventana_fallida")
        assert fallida["level"] == "ERROR"
        assert fallida["fuente"] == "bdns"
        assert fallida["ventana"] == "2026-09-05"
        assert fallida["motivo"] == "LoteVacio"
        assert "error" not in fallida

        (rango,) = eventos.de("proyeccion.rango")
        assert rango["level"] == "WARNING"
        assert rango["fallos"] == 1
        assert rango["ventanas_con_fallo"] == ["2026-09-05"]
        assert "motivos_de_fallo" not in rango

    def test_el_mensaje_de_una_ventana_fallida_se_corta_a_400_caracteres(self, monkeypatch):
        def plan(ventana):
            return concesiones_versionadas.LoteVacio("x" * 1000)

        _plan_de_ventanas(monkeypatch, plan)
        with capturado() as eventos:
            resumen = proyectar(object(), ENERO, ENERO)

        (fallida,) = eventos.de("proyeccion.ventana_fallida")
        assert fallida["motivo"] == "LoteVacio"
        assert "error" not in fallida and "x" * 50 not in str(fallida)
        (rango,) = eventos.de("proyeccion.rango")
        assert "motivos_de_fallo" not in rango and "x" * 50 not in str(rango)
        # El mensaje sigue, cortado, en el resumen que devuelve la función.
        mensaje = resumen["motivos_de_fallo"][ENERO.isoformat()]
        assert len(mensaje) == proyeccion.LARGO_DEL_ERROR
        assert mensaje.endswith("x" * 100)

    def test_la_cuota_de_cuarentena_del_rango_deja_proyeccion_parada_en_error(self, monkeypatch):
        _plan_de_ventanas(monkeypatch, lambda _v: (4596, 4573))

        with capturado() as eventos:
            with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as parado:
                proyectar(object(), ENERO, NOCHEVIEJA)

        assert [e["ventana"] for e in eventos.de("proyeccion.ventana")] == [
            "2025-01-01",
            "2025-01-02",
        ]
        (parada,) = eventos.de("proyeccion.parada")
        # El evento no lleva los motivos; el resumen de la excepción sí (T2d).
        assert "motivos_de_fallo" not in parada
        assert "motivos_de_fallo" in parado.value.resumen
        assert parada["level"] == "ERROR"
        assert parada["fuente"] == "bdns"
        assert parada["motivo"] == "CuotaDeCuarentenaDeRangoExcedida"
        assert parada["ventana"] == "2025-01-02"
        assert parada["ventanas"] == 2
        assert parada["leidos"] == 2 * 4596
        # La corrida no llegó al final: no hay parte de rango.
        assert eventos.de("proyeccion.rango") == []


#: Las 2.739 organizaciones reales del 2025-11-20 (`organizaciones_2025-11-20.json`),
#: repartidas en las tres páginas con las que se capturaron. Medido con el
#: parser real: con la taxonomía completa, **0 de 2.739** caen en
#: cuarentena; sin `SUBVENCIÓN Y ENTREGA DINERARIA...` (id 1), **2.438 de
#: 2.739 = 89,01 %** -- por debajo de `UMBRAL_CUARENTENA`, así que la
#: ventana se confirma, que es justo lo que hace falta para probar la
#: cuota de rango con población real.
F_DIA_REAL_2025 = "organizaciones_2025-11-20"
VENTANA_REAL_2025 = "2025-11-20"
CUARENTENA_REAL_SIN_SUBVENCION = 2438
ORGANIZACIONES_REALES_2025 = 2739


def _cargar_dia_real_de_2025_en_l0(conn) -> None:
    """Carga el día real de 2.739 organizaciones en L0 con la misma
    estructura de páginas con la que se capturó (`paginas_capturadas`):
    tres páginas de `pageSize=10000` con 867, 532 y 1.340 supervivientes y
    sus descartes de persona física. No se fabrica nada y no se
    subsamplea: el denominador de los tests de abajo es el real."""
    fixture = json.loads((FIXTURES / f"{F_DIA_REAL_2025}.json").read_bytes().decode("utf-8"))
    registros = fixture["registros"]
    inicio = 0
    for pagina in fixture["paginas_capturadas"]:
        supervivientes = pagina["recibidos"] - pagina["descartados"]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_REAL_2025,
            page_size=fixture["page_size_capturado"],
            pagina=pagina["numero"],
            total_elements=fixture["total_elements"],
            registros=registros[inicio : inicio + supervivientes],
            descartados=pagina["descartados"],
            source_url=f"{fixture['url_pagina_0']}&_pagina={pagina['numero']}",
        )
        inicio += supervivientes
    assert inicio == len(registros) == ORGANIZACIONES_REALES_2025


@pytest.mark.db
class TestLaCuotaDeRangoSobrePoblacionReal:
    """La cuota de rango atravesando el conductor entero, con las 2.739
    organizaciones verbatim del 2025-11-20 y una taxonomía a la que le
    falta el instrumento dominante -- la causa real y medida de una
    cuarentena masiva (la revisión de la unidad 4 la disparó cambiando
    una palabra de una descripción).

    89,01 % es el número que hace falta: por debajo de
    `UMBRAL_CUARENTENA`, así que la ventana **se confirma** y el hueco
    que esta guarda cierra queda a la vista."""

    def test_para_la_corrida_nombrando_las_dos_cifras_reales(self, conn):
        _cargar_dia_real_de_2025_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyectar(conn, date(2025, 11, 20), date(2025, 11, 30))

        error = excinfo.value
        assert error.leidos == ORGANIZACIONES_REALES_2025
        assert error.cuarentenados == CUARENTENA_REAL_SIN_SUBVENCION
        # Dos ventanas confirmadas -- el día real y el 21, que L0 no
        # sostiene -- porque con una sola la cuota de rango no juzga
        # (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO`). Un día vacío suma
        # ventana y no suma denominador, que es exactamente lo que dice el
        # nombre de la población.
        assert error.proyectadas == (VENTANA_REAL_2025, "2025-11-21")
        assert len(error.sin_intentar) == 9
        assert error.sin_intentar[0] == "2025-11-22"
        mensaje = str(error)
        assert str(CUARENTENA_REAL_SIN_SUBVENCION) in mensaje
        assert str(ORGANIZACIONES_REALES_2025) in mensaje
        # Sobre población real, el texto entero: las 2.739 organizaciones
        # salieron de UNA ventana, pero el denominador lo aportan las dos
        # que se llegaron a proyectar -- la del día real y el día vacío del
        # 21, que suma ventana y no suma denominador. El nombre de la
        # población lo dice con su cifra.
        assert (
            f"{CUARENTENA_REAL_SIN_SUBVENCION} de los {ORGANIZACIONES_REALES_2025} "
            "registros de organización que L0 sostuvo para las 2 ventana(s) del "
            "rango que se llegaron a proyectar en cuarentena"
        ) in mensaje

    def test_lo_ya_confirmado_sigue_escrito_porque_la_cuota_no_deshace(self, conn):
        """Lo que esta guarda **no** puede hacer, medido en vez de
        prometido: la ventana ya hizo su `commit` antes de que la cuota
        mirase, así que las 301 concesiones y las 2.438 cuarentenas siguen
        ahí. Parar la corrida es dejar de escribir más, no deshacer -- y
        el camino de vuelta desde L0 sigue intacto."""
        _cargar_dia_real_de_2025_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            proyectar(conn, date(2025, 11, 20), date(2025, 11, 30))

        vigentes = concesiones_versionadas.vigentes(conn, ventana=VENTANA_REAL_2025)
        pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA_REAL_2025)
        assert len(vigentes) == ORGANIZACIONES_REALES_2025 - CUARENTENA_REAL_SIN_SUBVENCION
        assert len(pendientes) == CUARENTENA_REAL_SIN_SUBVENCION

    def test_el_dia_de_aceptacion_de_la_unidad_4_corrido_como_rango_sigue_saliendo_limpio(
        self, conn
    ):
        """**El control positivo que midió el segundo suelo.** 289 de 291
        a cuarentena es el escenario de aceptación de la unidad 4, y
        `unidad-6-el-volumen-de-l1-se-mide-con-denominador.feature` lo
        corría como rango de un día (retirado por la decisión B,
        2026-10-15: este test es ahora quien lo fija). Con la cuota juzgando desde la primera
        ventana, esa corrida se paraba: dos guardas sobre el mismo número,
        y una de ellas contra una decisión del propietario.

        Aquí queda pinchado en la tanda de este módulo para que no vuelva
        a colarse: el día se confirma, la corrida sale limpia y las 289
        filas de cuarentena -- el camino de vuelta desde L0 -- siguen
        ahí."""
        _cargar_fixture_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        resumen = proyectar(conn, date(2026, 9, 3), date(2026, 9, 3))

        assert resumen["ventanas"] == 1
        assert resumen["fallos"] == 0
        assert resumen["leidos"] == 291
        assert resumen["cuarentenados"] == 289
        assert len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

    def test_una_llamada_de_un_dia_no_alcanza_la_cuota_de_rango(self, conn):
        """Diseño T1 §1.11 y §2.10: la proyección programada de T2 proyecta un
        día por llamada, y con un solo día la cuota de rango no puede
        dispararse (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2`).

        La población es la misma que para el rango de arriba, que sí lanza
        `CuotaDeCuarentenaDeRangoExcedida` sobre estos mismos días: el día real
        al 89,01 %, por debajo de `UMBRAL_CUARENTENA`. Llamado solo, el día
        se confirma, el resumen sale sin fallos y sus filas quedan escritas."""
        _cargar_dia_real_de_2025_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        resumen = proyectar(conn, date(2025, 11, 20), date(2025, 11, 20))

        assert resumen["fallos"] == 0
        assert resumen["ventanas"] == 1
        assert resumen["cuarentenados"] == CUARENTENA_REAL_SIN_SUBVENCION
        vigentes = concesiones_versionadas.vigentes(conn, ventana=VENTANA_REAL_2025)
        assert len(vigentes) == ORGANIZACIONES_REALES_2025 - CUARENTENA_REAL_SIN_SUBVENCION

    def test_control_positivo_el_mismo_dia_con_la_taxonomia_completa_entra_entero(self, conn):
        """**Cara 2.** La misma población, el mismo rango, la taxonomía
        completa: 2.739 de 2.739 entran y la corrida llega al final. Sin
        esto, una cuota que parase siempre pasaría los tests de arriba que
        esperan la parada."""
        _cargar_dia_real_de_2025_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn)

        resumen = proyectar(conn, date(2025, 11, 20), date(2025, 11, 30))

        assert resumen["ventanas"] == 11
        assert resumen["leidos"] == ORGANIZACIONES_REALES_2025
        assert resumen["cuarentenados"] == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_REAL_2025)) == ORGANIZACIONES_REALES_2025

    def test_main_sale_con_codigo_no_cero_y_el_parte_no_dice_rango_completo(
        self, conn, monkeypatch, capsys
    ):
        """La mitad operativa, sobre la base real: `_main` no puede salir
        con 0 ni imprimir un resumen que se lea como una corrida entera.

        **Las dos afirmaciones que este test tenía no lo comprobaban.**
        `"PARCIAL" in salida` lo pone la cadena literal del `print`, y
        `VENTANA_REAL_2025 in salida` se satisface con la línea que
        `_informar` imprime por cada ventana -- `"2025-11-20"` es a la vez
        el primer día del rango, una línea del informe por ventana y
        contenido del parte. Con el traslado del parte borrado, las dos
        seguían verdes mientras lo que se imprimía era la palabra `None`.
        Ahora el parte se lee como diccionario y se afirma sobre
        `ventanas`/`nuevas`, que **sólo** puede haber puesto el parte."""
        _cargar_dia_real_de_2025_en_l0(conn)
        _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        conn.commit()
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr("sys.argv", ["proyeccion", "2025-11-20", "2025-11-30"])

        with pytest.raises(SystemExit) as excinfo:
            proyeccion._main()

        assert excinfo.value.code != 0
        salida = capsys.readouterr().out
        parte = _parte_impreso(salida, "resumen PARCIAL")
        assert parte["ventanas"] == 2  # el día real y el 21, que L0 no sostiene
        assert parte["leidos"] == ORGANIZACIONES_REALES_2025
        assert parte["cuarentenados"] == CUARENTENA_REAL_SIN_SUBVENCION
        assert parte["nuevas"] == ORGANIZACIONES_REALES_2025 - CUARENTENA_REAL_SIN_SUBVENCION
        assert parte["fallos"] == 0
