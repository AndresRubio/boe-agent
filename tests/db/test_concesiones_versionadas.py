"""Tests del almacén versionado de L1 (`boe_agent.db.concesiones_versionadas`).

Todos llevan `@pytest.mark.db`: lo que se prueba aquí son semánticas de
versión sobre una Postgres real -- qué cierra una versión, qué abre otra y
qué no escribe nada -- y ninguna de esas afirmaciones se puede sostener
contra un doble.

Dos recursos se copian de donde ya están resueltos en esta casa, y se dice
de dónde:

- `EspiaSQL` viene de `tests/db/test_paginas_redactadas.py`. "Cero SQL en el camino sin
  cambios" no se demuestra contando filas: un INSERT seguido de un DELETE
  deja el mismo recuento. Lo que se comprueba es que la sentencia no llega
  a emitirse. **Con una diferencia medida y necesaria**: este espía
  intercepta también `Cursor.executemany`, que el de `test_l0.py` no
  intercepta porque `paginas_redactadas.guardar_pagina` no lo usa. `concesiones_versionadas.guardar_concesiones`
  sí lo usa para insertar el lote entero, así que un espía que sólo mirase
  `execute` daría "cero INSERT" mientras se insertan 291 filas -- la forma
  exacta de guarda satisfecha con la propiedad incumplida que esta unidad
  persigue. Hay un canario (`test_el_espia_ve_el_insert_de_una_ventana_nueva`)
  que lo demuestra en vez de prometerlo.
- El test de completitud contra el catálogo de Postgres viene de
  `tests/db/test_concesiones_versionadas_esquema.py`, que tenía la versión ya ampliada: mira
  `pg_constraint` con los cinco `contype` **y** los índices sueltos de
  `pg_index`, no sólo `contype = 'c'`. La versión vieja de
  `test_conteos.py` dejaba escapar UNIQUE, FOREIGN KEY, PRIMARY KEY e
  índices sueltos. Desde la poda del 2026-10-13 es la única red de
  completitud de `concesion` y `cuarentena` (`TestCompletitudClasificacion`).

Las `Concesion` de estos tests salen del parser real
(`parseo.concesiones.parsear`) sobre el fixture real
(`tests/fixtures/concesiones_2026-09-03.json`, 291 organizaciones), no de
diccionarios escritos a mano: los dos hashes que sostienen toda la
detección de cambios de este módulo tienen que ser los que el parser
produce de verdad.
"""

import copy
import json
from collections.abc import Collection, Mapping
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from boe_agent.dominio import mascara
from boe_agent.db import concesiones_versionadas, paginas_redactadas
from boe_agent.db.paginas_redactadas import hash_canonico, serializar_canonico
from boe_agent.db.concesiones_versionadas import (
    CUARENTENA_INSERTADA,
    CUARENTENA_REABIERTA,
    CUARENTENA_REPLAY,
    CausaAbierta,
    DiaAjenoIlegible,
    MINIMO_PARA_JUZGAR_MERMA,
    ProcedenciaL0,
    UMBRAL_MERMA,
    FilaIncoherente,
    IdRepetido,
    LoteVacio,
    VentanaAjena,
    VentanaMenguada,
    causas_abiertas,
    cuarentena_pendiente,
    guardar_concesiones,
    marcar_resuelta,
    poner_en_cuarentena,
    vigentes,
)
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import (
    INVARIANTE_VALOR_FUERA_DE_RANGO,
    PARSER_VERSION,
    Concesion,
    PersonaFisicaEnL1,
    indice_de_instrumentos,
    parsear,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

VENTANA = "2026-09-03"
OTRA_VENTANA = "2026-09-04"
SOURCE_URL = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026&pageSize=200&page=0"
)

#: Las coordenadas de la página de L0 que las filas de cuarentena de estos
#: tests referencian. `cuarentena` tiene una FOREIGN KEY de seis columnas
#: contra `l0_paginas_grano`, así que una fila de cuarentena sin su página
#: en L0 la rechaza la base de datos.
FETCHED_AT = "2026-09-03T12:00:00+00:00"

#: El instante de observación en L0 que estos tests dan a cada registro cuando
#: lo que se prueba no es cuál es más nuevo (`procedencia_por_id` es
#: obligatorio desde RV-3, diseño B6 §2.4).
INSTANTE_L0 = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)


def _cargar(nombre: str):
    return json.loads((FIXTURES / f"{nombre}.json").read_bytes().decode("utf-8"))


def _indice_instrumentos() -> dict[str, int]:
    return indice_de_instrumentos(
        [(t["id"], t["descripcion"]) for t in _cargar("instrumentos")]
    )


INSTRUMENTOS = _indice_instrumentos()


def _organizaciones(n: int | None = None) -> list[dict]:
    """Los registros de organización del fixture, copiados en profundidad.

    Copia porque varios tests mutan el crudo para simular una corrección de
    la fuente, y el fixture se carga una vez por llamada pero los
    diccionarios anidados se compartirían.

    El predicado es `es_persona_fisica`, el real de `fuentes.bdns`, no una
    reimplementación (mismo criterio que `test_parseo_concesiones.py`)."""
    registros = _cargar("concesiones_2026-09-03")["registros"]
    organizaciones = [r for r in registros if not es_persona_fisica(r)]
    return copy.deepcopy(organizaciones if n is None else organizaciones[:n])


def _parsear(registros: list[dict]) -> list[Concesion]:
    concesiones = []
    for registro in registros:
        resultado = parsear(registro, instrumentos=INSTRUMENTOS)
        assert isinstance(resultado, Concesion), resultado
        concesiones.append(resultado)
    return concesiones


class Recolector:
    """El `cuarentenar` de los tests: recoge los `Rechazo` en una lista.

    En producción el callback escribe una fila de `cuarentena` con las
    coordenadas L0 que sólo el conductor tiene; aquí basta con poder
    afirmar **qué** se le entregó y **cuántas veces**, que es la propiedad
    que el argumento obligatorio existe para sostener."""

    def __init__(self):
        self.recibidos: list[concesiones_versionadas.Rechazo] = []

    def __call__(self, rechazo: concesiones_versionadas.Rechazo) -> None:
        self.recibidos.append(rechazo)


def _guardar(
    conn,
    concesiones: list[Concesion],
    *,
    ventana: str = VENTANA,
    cuarentenar=None,
    ids_cuarentenados: Collection[int] = (),
    lapidas_consentidas: int = 0,
    procedencia_por_id: Mapping[int, ProcedenciaL0] | None = None,
) -> dict:
    return guardar_concesiones(
        conn,
        ventana=ventana,
        concesiones=concesiones,
        procedencia_por_id=(
            {c.id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0) for c in concesiones}
            if procedencia_por_id is None
            else procedencia_por_id
        ),
        cuarentenar=Recolector() if cuarentenar is None else cuarentenar,
        ids_cuarentenados=ids_cuarentenados,
        lapidas_consentidas=lapidas_consentidas,
    )


def _rehashear_fila(concesion: Concesion) -> Concesion:
    """Recalcula `fila_hash` sobre los valores normalizados de la propia
    fila -- exactamente lo que hace el parser al final de `parsear`.

    Sirve para fabricar el caso `reparseada`: mismos bytes crudos (mismo
    `content_hash`), otros valores normalizados. Que esta función reproduce
    de verdad el hash del parser no se promete, se comprueba:
    `test_el_rehasheo_de_los_tests_reproduce_el_del_parser`. Sin esa
    comprobación, un `fila_hash` inventado haría pasar el test de
    `reparseada` aunque el parser hasheara otra cosa."""
    valores = {
        campo: getattr(concesion, campo)
        for campo in Concesion._fields
        if campo not in ("content_hash", "fila_hash")
    }
    hasheables = {
        clave: str(valor) if isinstance(valor, (Decimal, date)) else valor
        for clave, valor in valores.items()
    }
    return concesion._replace(
        fila_hash=hash_canonico(serializar_canonico([hasheables]))
    )


class EspiaSQL:
    """Registra cada sentencia que se ejecuta contra Postgres.

    Intercepta `execute` **y** `executemany`: ver la cabecera del módulo."""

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
        return (
            self.de_tipo("INSERT") + self.de_tipo("UPDATE") + self.de_tipo("DELETE")
        )


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


def _filas(conn, id_: int | None = None) -> list[dict]:
    """Todas las versiones de `concesion`, en orden estable.

    Trae `version_id` e `ingested_at` a propósito: son las dos columnas que
    el camino `sin_cambios` no puede mover, y compararlas es lo que
    distingue "no escribió nada" de "reescribió lo mismo"."""
    columnas = (
        "version_id",
        "id",
        "cod_concesion",
        "importe",
        "nivel1",
        "content_hash",
        "fila_hash",
        "valid_from",
        "valid_to",
        "ingested_at",
        "parser_version",
    )
    with conn.cursor() as cur:
        consulta = f"SELECT {', '.join(columnas)} FROM concesion"
        parametros: tuple = ()
        if id_ is not None:
            consulta += " WHERE id = %s"
            parametros = (id_,)
        consulta += " ORDER BY id, version_id"
        cur.execute(consulta, parametros)
        return [dict(zip(columnas, fila, strict=True)) for fila in cur.fetchall()]


def _version_por_id(conn) -> dict[int, int]:
    """`id -> version_id` de las filas vigentes. Es lo que ata la
    granularidad "per record, not per page": si al corregir un registro
    cambiara el `version_id` de otro, es que se reescribió la ventana
    entera."""
    return {f["id"]: f["version_id"] for f in _filas(conn) if f["valid_to"] is None}


REPARTO_CERO = {
    "nuevas": 0,
    "sin_cambios": 0,
    "corregidas": 0,
    "reparseadas": 0,
    "desplazadas": 0,
    "lapidas": 0,
    # La sexta clave del reparto, añadida en la ronda de arreglo 1: las
    # filas que el esquema no admite y que por tanto no se escriben. Ver
    # `concesiones_versionadas.Rechazo` y `TestRechazoDeFilasInescribibles`.
    "rechazos": [],
    "ids_desplazados": set(),
}


def _reparto(**cambios) -> dict:
    return {**REPARTO_CERO, **cambios}


# --- los cinco estados -------------------------------------------------------


@pytest.mark.db
class TestLosCincoEstados:
    """`nueva`, `sin_cambios`, `corregida`, `reparseada`, `lapida`: uno a
    uno, y ninguno confundido con otro. El `sin_cambios` puro lo ata
    `TestCeroSQLEnElCaminoSinCambios::test_reguardar_lo_mismo_no_emite_ninguna_escritura`,
    que comprueba el mismo reparto y además que no se escribe nada."""

    def test_nueva_inserta_una_version_vigente_por_registro(self, conn):
        concesiones = _parsear(_organizaciones(5))

        reparto = _guardar(conn, concesiones)
        conn.commit()

        assert reparto == _reparto(nuevas=5)
        filas = _filas(conn)
        assert len(filas) == 5
        assert all(f["valid_to"] is None for f in filas)
        assert all(f["parser_version"] == PARSER_VERSION for f in filas)

    def test_un_crudo_distinto_es_corregida(self, conn):
        registros = _organizaciones(5)
        _guardar(conn, _parsear(registros))
        conn.commit()

        corregidos = _organizaciones(5)
        corregidos[2]["importe"] = 999999.99
        corregidos[2]["ayudaEquivalente"] = 999999.99
        reparto = _guardar(conn, _parsear(corregidos))
        conn.commit()

        assert reparto == _reparto(sin_cambios=4, corregidas=1)

    def test_un_campo_crudo_que_el_parser_ignora_tambien_es_corregida(self, conn):
        """El caso que sólo `content_hash` puede ver: la fuente empieza a
        publicar un campo que este parser todavía no lee (`finalidad` es el
        candidato real -- ver el apartado (a) del brief). Los valores
        normalizados no se mueven, así que `fila_hash` coincide; el crudo sí
        se movió, y esa versión nueva es la única constancia que quedará de
        que BDNS cambió el registro."""
        registros = _organizaciones(3)
        _guardar(conn, _parsear(registros))
        conn.commit()

        con_campo_nuevo = _organizaciones(3)
        con_campo_nuevo[1]["finalidad"] = 17
        concesiones = _parsear(con_campo_nuevo)
        antes = _parsear(_organizaciones(3))
        assert concesiones[1].fila_hash == antes[1].fila_hash
        assert concesiones[1].content_hash != antes[1].content_hash

        reparto = _guardar(conn, concesiones)
        conn.commit()

        assert reparto == _reparto(sin_cambios=2, corregidas=1)

    def test_el_mismo_crudo_con_otro_fila_hash_es_reparseada(self, conn):
        concesiones = _parsear(_organizaciones(5))
        _guardar(conn, concesiones)
        conn.commit()

        reparseadas = list(_parsear(_organizaciones(5)))
        reparseadas[3] = _rehashear_fila(
            reparseadas[3]._replace(nivel1="MINISTERIO RENOMBRADO POR EL PARSER")
        )
        assert reparseadas[3].content_hash == concesiones[3].content_hash
        assert reparseadas[3].fila_hash != concesiones[3].fila_hash

        reparto = _guardar(conn, reparseadas)
        conn.commit()

        assert reparto == _reparto(sin_cambios=4, reparseadas=1)

    def test_un_registro_que_ya_no_viene_queda_con_lapida(self, conn):
        registros = _organizaciones(5)
        _guardar(conn, _parsear(registros))
        conn.commit()
        desaparecido = registros[4]["id"]

        reparto = _guardar(conn, _parsear(_organizaciones(4)))
        conn.commit()

        assert reparto == _reparto(sin_cambios=4, lapidas=1)
        (fila,) = _filas(conn, desaparecido)
        assert fila["valid_to"] is not None
        assert {c["id"] for c in vigentes(conn, ventana=VENTANA)} == {
            r["id"] for r in _organizaciones(4)
        }


@pytest.mark.db
class TestReparseadaNoSeConfundeConCorregida:
    """La decisión portante de la unidad: son dos estados distintos a
    propósito. Mezclarlos haría que el historial de versiones no pudiera
    distinguir una corrección de la administración de un arreglo nuestro, y
    ese historial es justo lo que este proyecto acumula y la fuente no
    ofrece.

    Que el reparto diga `reparseada` o `corregida` lo atan las dos celdas de
    `TestLosCincoEstados` (`test_el_mismo_crudo_con_otro_fila_hash_es_reparseada`
    y `test_un_crudo_distinto_es_corregida`); aquí queda lo que el reparto no
    ve.

    **Mutación obligatoria**: quitar `fila_hash` de la comparación de
    vigencia. Sin él, el primer test de esta clase deja una sola versión y
    se pone rojo."""

    def test_los_dos_caminos_dejan_dos_versiones_del_mismo_id(self, conn):
        """Que se distingan en el reparto no basta: los dos tienen que
        cerrar la versión vigente y abrir una nueva, que es lo que el
        historial conserva."""
        concesiones = _parsear(_organizaciones(1))
        _guardar(conn, concesiones)
        conn.commit()

        _guardar(conn, [_rehashear_fila(concesiones[0]._replace(nivel2="X"))])
        conn.commit()

        filas = _filas(conn, concesiones[0].id)
        assert len(filas) == 2
        assert filas[0]["valid_to"] is not None
        assert filas[1]["valid_to"] is None

    def test_el_rehasheo_de_los_tests_reproduce_el_del_parser(self):
        """Sin esto, `_rehashear_fila` podría estar calculando otra cosa y
        los tests de `reparseada` pasarían igual: la propiedad que
        comprueban ("el parser produce ahora un hash distinto") no se
        estaría ejercitando con el hash del parser."""
        for concesion in _parsear(_organizaciones(20)):
            assert _rehashear_fila(concesion).fila_hash == concesion.fila_hash


class TestElPlanDeEscritura:
    """`_planificar` es la decisión sin la ejecución: recibe las
    escribibles y lo vigente por id, y devuelve qué se escribe, con qué
    estado y qué versión cierra. No abre ninguna conexión, así que los
    cuatro desenlaces se pueden afirmar sin Postgres -- y cada una de las
    cuatro claves de `_ESTADO_POR_HASHES` tiene aquí su test con su estado
    exacto: una combinación que faltara sería un `KeyError` en el suyo, y
    un valor equivocado, una aserción en rojo.

    **Mutación obligatoria**: la misma que la clase de arriba -- poner
    `(True, False)` a `sin_cambios` en la tabla -- y además la que sólo
    esta clase ve: `(False, False)` a `reparseada`."""

    VERSION_ID = 4242

    def _vigente(self, concesion: Concesion, **cambios) -> dict:
        vigente = {"content_hash": concesion.content_hash, "fila_hash": concesion.fila_hash}
        vigente.update(cambios)
        return {
            concesion.id: concesiones_versionadas._Vigente(
                self.VERSION_ID,
                vigente["content_hash"],
                vigente["fila_hash"],
                concesion.fecha_concesion,
            )
        }

    def test_sin_version_vigente_es_nueva_y_no_cierra_nada(self):
        (concesion,) = _parsear(_organizaciones(1))
        plan, sin_cambios = concesiones_versionadas._planificar([concesion], {})
        assert sin_cambios == 0
        (entrada,) = plan
        assert entrada.concesion is concesion
        assert entrada.cierra is None
        assert entrada.estado == concesiones_versionadas.ESTADO_NUEVA

    def test_los_dos_hashes_iguales_no_entra_en_el_plan(self):
        (concesion,) = _parsear(_organizaciones(1))
        plan, sin_cambios = concesiones_versionadas._planificar(
            [concesion], self._vigente(concesion)
        )
        assert plan == []
        assert sin_cambios == 1

    def test_el_crudo_distinto_es_corregida_y_cierra_la_vigente(self):
        (concesion,) = _parsear(_organizaciones(1))
        plan, sin_cambios = concesiones_versionadas._planificar(
            [concesion], self._vigente(concesion, content_hash="otro crudo")
        )
        assert sin_cambios == 0
        (entrada,) = plan
        assert entrada.cierra == self.VERSION_ID
        assert entrada.estado == concesiones_versionadas.ESTADO_CORREGIDA

    def test_el_mismo_crudo_con_otro_fila_hash_es_reparseada(self):
        (concesion,) = _parsear(_organizaciones(1))
        plan, _ = concesiones_versionadas._planificar(
            [concesion], self._vigente(concesion, fila_hash="otro parser")
        )
        (entrada,) = plan
        assert entrada.cierra == self.VERSION_ID
        assert entrada.estado == concesiones_versionadas.ESTADO_REPARSEADA

    def test_cuando_se_mueven_los_dos_hashes_manda_corregida(self):
        """La afirmación más fuerte: decir `reparseada` de un registro que
        la fuente también corrigió escondería la corrección detrás de un
        arreglo nuestro."""
        (concesion,) = _parsear(_organizaciones(1))
        plan, _ = concesiones_versionadas._planificar(
            [concesion],
            self._vigente(concesion, content_hash="otro crudo", fila_hash="otro parser"),
        )
        (entrada,) = plan
        assert entrada.estado == concesiones_versionadas.ESTADO_CORREGIDA

    def test_un_lote_mixto_conserva_el_orden_de_las_escribibles(self):
        nueva, igual, corregida = _parsear(_organizaciones(3))
        vigentes_por_id = {
            **self._vigente(igual),
            **self._vigente(corregida, content_hash="otro crudo"),
        }
        plan, sin_cambios = concesiones_versionadas._planificar(
            [nueva, igual, corregida], vigentes_por_id
        )
        assert sin_cambios == 1
        assert [(e.concesion.id, e.estado) for e in plan] == [
            (nueva.id, concesiones_versionadas.ESTADO_NUEVA),
            (corregida.id, concesiones_versionadas.ESTADO_CORREGIDA),
        ]


# --- cero SQL en el camino sin cambios ---------------------------------------


@pytest.mark.db
class TestCeroSQLEnElCaminoSinCambios:
    """Constraint global 5, y el gemelo en L1 de
    `test_l0.py::test_reguardar_el_mismo_contenido_no_emite_ningun_insert`.

    Tres comprobaciones sobre la misma propiedad porque cada una por
    separado se puede satisfacer sin que la propiedad se cumpla: ninguna
    sentencia de escritura emitida, ninguna fila nueva, y ni `ingested_at`
    ni `version_id` movidos."""

    def test_reguardar_lo_mismo_no_emite_ninguna_escritura(self, conn, monkeypatch):
        _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()
        antes = _filas(conn)

        espia = EspiaSQL(monkeypatch)
        reparto = _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()

        assert espia.escrituras() == []
        assert reparto == _reparto(sin_cambios=5)
        assert _filas(conn) == antes

    def test_el_espia_ve_el_insert_de_una_ventana_nueva(self, conn, monkeypatch):
        """El canario del arnés. El test de arriba sólo prueba algo si el
        espía es capaz de ver un INSERT cuando lo hay -- y en particular si
        ve el `executemany` con el que se inserta el lote, que un espía
        copiado de `test_l0.py` sin ampliar NO vería."""
        espia = EspiaSQL(monkeypatch)
        _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()

        assert len(espia.de_tipo("INSERT")) >= 1
        assert len(_filas(conn)) == 5

    def test_en_un_lote_mixto_los_sin_cambios_tampoco_se_tocan(
        self, conn, monkeypatch
    ):
        """Revisión, I-1. El primer test de esta clase guarda la ventana y la
        vuelve a guardar **idéntica**, así que sólo ata el caso del lote
        100 % sin cambios -- que en producción no existe: un replay diario
        es siempre mixto (290 `sin_cambios` y 1 `corregida`).

        El revisor lo demostró: una mutación que emite
        `UPDATE ... SET ingested_at = now()` sobre los `sin_cambios`
        **sólo cuando el lote tiene alguna inserción** deja la tanda
        entera en verde. M4 no la ve porque se ejercita con un lote puro, y
        `test_una_correccion_versiona_solo_ese_registro` tampoco porque
        sólo compara `version_id`, que la mutación no toca.

        Se comprueban las dos mitades: las sentencias emitidas son
        exactamente el cierre y la inserción del registro que cambió, y
        `ingested_at` de los demás no se ha movido **después del commit**
        (no dentro de la transacción, donde `now()` todavía podría
        engañar)."""
        registros = _organizaciones(5)
        _guardar(conn, _parsear(registros))
        conn.commit()
        antes = {f["id"]: f for f in _filas(conn)}
        corregido = registros[2]["id"]

        corregidos = _organizaciones(5)
        corregidos[2]["importe"] = 4242.42
        corregidos[2]["ayudaEquivalente"] = 4242.42
        espia = EspiaSQL(monkeypatch)
        reparto = _guardar(conn, _parsear(corregidos))
        conn.commit()

        assert reparto == _reparto(sin_cambios=4, corregidas=1)
        # Una sola sentencia de cierre y una sola de inserción: nada más.
        assert len(espia.de_tipo("UPDATE")) == 1
        assert len(espia.de_tipo("INSERT")) == 1
        assert espia.de_tipo("DELETE") == []

        vivas = {f["id"]: f for f in _filas(conn) if f["valid_to"] is None}
        for id_, fila_antes in antes.items():
            if id_ == corregido:
                continue
            assert vivas[id_]["ingested_at"] == fila_antes["ingested_at"], id_
            assert vivas[id_]["version_id"] == fila_antes["version_id"], id_


# --- la corrección simulada: granularidad por registro -----------------------


@pytest.mark.db
class TestLaCorreccionSimulada:
    """Criterio de aceptación de la unidad, y la mitad que de verdad ata la
    granularidad "per record, not per page" de `05-versionado.md`: que los
    demás registros de la ventana queden **intactos**, con el mismo
    `version_id`."""

    def test_una_correccion_versiona_solo_ese_registro(self, conn):
        registros = _organizaciones(6)
        _guardar(conn, _parsear(registros))
        conn.commit()
        versiones_antes = _version_por_id(conn)
        corregido = registros[3]["id"]

        corregidos = _organizaciones(6)
        corregidos[3]["importe"] = 12345.67
        corregidos[3]["ayudaEquivalente"] = 12345.67
        reparto = _guardar(conn, _parsear(corregidos))
        conn.commit()

        assert reparto == _reparto(sin_cambios=5, corregidas=1)

        filas = _filas(conn, corregido)
        assert len(filas) == 2
        vieja, nueva = filas
        assert vieja["valid_to"] is not None
        assert nueva["valid_to"] is None
        assert vieja["version_id"] != nueva["version_id"]
        assert nueva["importe"] == Decimal("12345.67")
        assert vieja["importe"] != nueva["importe"]

        versiones_despues = _version_por_id(conn)
        intactos = {i: v for i, v in versiones_antes.items() if i != corregido}
        assert {i: v for i, v in versiones_despues.items() if i != corregido} == intactos

    def test_la_version_vieja_sigue_consultable_con_su_valid_to(self, conn):
        """Append-only: la corrección añade una fila, no sustituye
        ninguna. BDNS sólo enseña el presente, así que estas dos filas son
        el único sitio donde quedará constancia de que el dato cambió."""
        registros = _organizaciones(1)
        importe_original = registros[0]["importe"]
        _guardar(conn, _parsear(registros))
        conn.commit()

        corregidos = _organizaciones(1)
        corregidos[0]["importe"] = 1.0
        corregidos[0]["ayudaEquivalente"] = 1.0
        _guardar(conn, _parsear(corregidos))
        conn.commit()

        vieja, nueva = _filas(conn, registros[0]["id"])
        assert vieja["importe"] == Decimal(str(importe_original))
        assert vieja["valid_to"] >= vieja["valid_from"]
        assert nueva["valid_from"] >= vieja["valid_to"]


# --- lápidas -----------------------------------------------------------------


@pytest.mark.db
class TestLapidas:
    """Una desaparición es una lápida (`valid_to`), nunca un `DELETE`
    (constraint global 4)."""

    def test_la_lapida_no_borra_la_fila(self, conn, monkeypatch):
        registros = _organizaciones(3)
        _guardar(conn, _parsear(registros))
        conn.commit()
        desaparecido = registros[2]["id"]

        espia = EspiaSQL(monkeypatch)
        reparto = _guardar(conn, _parsear(_organizaciones(2)))
        conn.commit()

        assert reparto["lapidas"] == 1
        assert espia.de_tipo("DELETE") == []
        assert len(_filas(conn)) == 3
        (fila,) = _filas(conn, desaparecido)
        assert fila["valid_to"] is not None
        assert fila["valid_to"] >= fila["valid_from"]

    def test_una_lapida_no_alcanza_a_otra_ventana(self, conn):
        """El paso de lápidas se limita a `fecha_concesion = ventana`: un
        registro de otro día no está "ausente" de esta ventana, es que no
        es de esta ventana."""
        registros = _organizaciones(3)
        _guardar(conn, _parsear(registros))
        conn.commit()

        de_otro_dia = _organizaciones(1)
        de_otro_dia[0]["id"] = 999_000_001
        de_otro_dia[0]["fechaConcesion"] = OTRA_VENTANA
        _guardar(conn, _parsear(de_otro_dia), ventana=OTRA_VENTANA)
        conn.commit()

        reparto = _guardar(conn, _parsear(_organizaciones(3)))
        conn.commit()

        assert reparto == _reparto(sin_cambios=3)
        assert len(vigentes(conn, ventana=OTRA_VENTANA)) == 1

    def test_un_registro_que_vuelve_abre_una_version_nueva(self, conn):
        """Y no resucita la cerrada: append-only también aquí."""
        registros = _organizaciones(2)
        _guardar(conn, _parsear(registros))
        conn.commit()
        _guardar(conn, _parsear(_organizaciones(1)))
        conn.commit()

        reparto = _guardar(conn, _parsear(_organizaciones(2)))
        conn.commit()

        assert reparto == _reparto(sin_cambios=1, nuevas=1)
        filas = _filas(conn, registros[1]["id"])
        assert len(filas) == 2
        assert filas[0]["valid_to"] is not None
        assert filas[1]["valid_to"] is None


@pytest.mark.db
class TestLosIdsCuarentenadosNoRecibenLapida:
    """`ids_cuarentenados` es la otra mitad del paso de lápidas: un `id` que
    el parser apartó en esta pasada sigue publicado, y su versión vigente no
    se entierra. Hasta la revisión de tests del 2026-10-13 (§1.10) ningún test
    pasaba un `ids_cuarentenados` no vacío, y `VentanaMenguada` sólo se probaba
    desde el conductor (`tests/comandos/test_proyeccion.py`)."""

    def test_un_id_apartado_conserva_su_version_vigente(self, conn):
        """El hueco que `VentanaMenguada` no cubre: seis vigentes y uno
        apartado. Sin nombrarlo sobrevivirían cinco de seis, por encima de
        `UMBRAL_MERMA`, y la lápida falsa caería en silencio."""
        n = MINIMO_PARA_JUZGAR_MERMA + 1
        registros = _organizaciones(n)
        _guardar(conn, _parsear(registros))
        conn.commit()
        apartado = registros[-1]["id"]
        assert n - 1 >= UMBRAL_MERMA * n, "el caso tiene que quedar por encima del umbral"

        reparto = _guardar(conn, _parsear(_organizaciones(n - 1)), ids_cuarentenados={apartado})
        conn.commit()

        assert reparto == _reparto(sin_cambios=n - 1)
        (fila,) = _filas(conn, apartado)
        assert fila["valid_to"] is None

    def test_una_ventana_casi_entera_apartada_no_es_una_ventana_menguada(self, conn):
        n = MINIMO_PARA_JUZGAR_MERMA + 1
        registros = _organizaciones(n)
        _guardar(conn, _parsear(registros))
        conn.commit()

        reparto = _guardar(
            conn,
            _parsear(_organizaciones(1)),
            ids_cuarentenados={r["id"] for r in registros[1:]},
        )
        conn.commit()

        assert reparto == _reparto(sin_cambios=1)
        assert len(vigentes(conn, ventana=VENTANA)) == n

    def test_sin_nombrarlos_la_misma_ventana_es_menguada_y_no_deja_lapidas(self, conn):
        """El control del anterior: la misma entrada sin `ids_cuarentenados`
        salta, así que lo que la deja pasar allí es la lista y no el umbral."""
        n = MINIMO_PARA_JUZGAR_MERMA + 1
        registros = _organizaciones(n)
        _guardar(conn, _parsear(registros))
        conn.commit()

        with pytest.raises(VentanaMenguada, match=f"lápida a {n - 1} de las {n}"):
            _guardar(conn, _parsear(_organizaciones(1)))
        conn.rollback()

        assert len(vigentes(conn, ventana=VENTANA)) == n


# --- las tres guardas --------------------------------------------------------


@pytest.mark.db
class TestLoteVacio:
    """Constraint global 6, y el defecto de `06-validation.md` ("Why the
    empty-result invariant exists") un nivel más abajo: un lote vacío
    creído habría puesto lápida a un día entero, la vista de vigentes se
    habría quedado a cero, y la siguiente pasada lo habría reinsertado todo
    fabricando un historial de correcciones que nunca ocurrió.

    **Mutación obligatoria**: quitar la guarda. El primer test se pone
    rojo, y sin ella el día entero queda con lápida."""

    def test_un_lote_vacio_sobre_una_ventana_poblada_lanza(self, conn, monkeypatch):
        _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()
        antes = _filas(conn)

        espia = EspiaSQL(monkeypatch)
        with pytest.raises(LoteVacio):
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=[],
                procedencia_por_id={},
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        # Sin `rollback()` -- y eso es el test (revisión, N-1). La guarda
        # lanza antes de tocar la base, así que la transacción no queda
        # abortada y se puede confirmar. Con el `rollback()` que había
        # aquí, estas tres aserciones no podían fallar aunque la función
        # hubiera enterrado el día entero antes de lanzar: el revisor lo
        # demostró moviendo la excepción detrás de las escrituras.
        conn.commit()

        # Y ninguna sentencia de escritura emitida: comparar filas no ve una
        # escritura que deja los mismos valores (`SET valid_to = valid_to`),
        # el espía sí (poda del 2026-10-13: era un test aparte).
        assert espia.escrituras() == []
        assert _filas(conn) == antes
        assert all(f["valid_to"] is None for f in _filas(conn))
        assert len(vigentes(conn, ventana=VENTANA)) == 5

    def test_un_lote_vacio_sobre_una_ventana_vacia_no_es_un_error(self, conn):
        """No hay nada que destruir: el reparto vuelve a cero y no se
        escribe nada. "No hay registros" y "no se ha proyectado" son cosas
        distintas, pero ninguna de las dos es esta."""
        reparto = guardar_concesiones(
            conn,
            ventana=VENTANA,
            concesiones=[],
            procedencia_por_id={},
            cuarentenar=Recolector(),
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()

        assert reparto == REPARTO_CERO
        assert _filas(conn) == []

    def test_un_lote_vacio_sobre_una_ventana_cuyas_filas_ya_estan_cerradas(self, conn):
        """La guarda mira las versiones **vigentes**, no las filas que
        haya. Una ventana enterrada del todo ya no sostiene nada, así que
        un lote vacío sobre ella no destruye nada -- y volver a lanzar
        `LoteVacio` para siempre dejaría ese día sin poder reproyectarse
        nunca."""
        _guardar(conn, _parsear(_organizaciones(2)))
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("UPDATE concesion SET valid_to = now()")
        conn.commit()

        reparto = guardar_concesiones(
            conn,
            ventana=VENTANA,
            concesiones=[],
            procedencia_por_id={},
            cuarentenar=Recolector(),
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()

        assert reparto == REPARTO_CERO
        assert len(_filas(conn)) == 2

    def test_una_ventana_vacia_no_entierra_otra_ventana(self, conn):
        """La guarda tiene que mirar la ventana pedida, no la tabla
        entera: si mirase `EXISTS (SELECT 1 FROM concesion ...)` sin
        filtrar por `fecha_concesion`, un día genuinamente vacío lanzaría
        `LoteVacio` en cuanto cualquier otro día estuviera proyectado."""
        _guardar(conn, _parsear(_organizaciones(3)))
        conn.commit()

        reparto = guardar_concesiones(
            conn,
            ventana=OTRA_VENTANA,
            concesiones=[],
            procedencia_por_id={},
            cuarentenar=Recolector(),
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()

        assert reparto == REPARTO_CERO
        assert len(vigentes(conn, ventana=VENTANA)) == 3


@pytest.mark.db
class TestMermaConfirmada:
    """`lapidas_consentidas` (diseño B6 §2.2): la cota del conductor, recibida como
    un valor, que deja pasar las lápidas de un día que mengua o de un lote vacío
    mientras no pasen de los registros menos que la fuente declaró. Con 0 (o con
    más versiones que enterrar) las dos guardas se comportan como siempre."""

    def test_una_merma_confirmada_pone_las_lapidas_que_antes_rechazaba(self, conn):
        _guardar(conn, _parsear(_organizaciones(10)))
        conn.commit()

        reparto = _guardar(
            conn, _parsear(_organizaciones(1)), lapidas_consentidas=9
        )
        conn.commit()

        assert reparto["lapidas"] == 9
        assert len(vigentes(conn, ventana=VENTANA)) == 1

    def test_una_cota_por_debajo_de_las_lapidas_sigue_rechazando(self, conn):
        """Una merma de 9 con cota de 8: las lápidas que pide el lote no las
        explica lo que la fuente declaró, y la guarda salta con su mensaje."""
        _guardar(conn, _parsear(_organizaciones(10)))
        conn.commit()

        with pytest.raises(VentanaMenguada) as excinfo:
            _guardar(conn, _parsear(_organizaciones(1)), lapidas_consentidas=8)
        conn.rollback()

        assert "admite 8 lápida(s)" in str(excinfo.value)
        assert len(vigentes(conn, ventana=VENTANA)) == 10

    def test_sin_confirmar_la_misma_merma_lanza_y_dice_cuanto_admite_la_cota(self, conn):
        _guardar(conn, _parsear(_organizaciones(10)))
        conn.commit()

        with pytest.raises(VentanaMenguada) as excinfo:
            _guardar(conn, _parsear(_organizaciones(1)), lapidas_consentidas=0)
        conn.rollback()

        assert "la cota de la merma admite 0 lápida(s)" in str(excinfo.value)
        assert "diseño B6 §2.2" in str(excinfo.value)
        assert len(vigentes(conn, ventana=VENTANA)) == 10

    def test_un_lote_vacio_confirmado_pone_lapida_a_todo_lo_vigente(self, conn):
        _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()

        reparto = _guardar(conn, [], lapidas_consentidas=5)
        conn.commit()

        assert reparto["lapidas"] == 5
        assert vigentes(conn, ventana=VENTANA) == []
        assert len(_filas(conn)) == 5  # lápidas, nunca un DELETE

    def test_un_lote_vacio_sin_confirmar_lanza_y_dice_cuanto_admite_la_cota(self, conn):
        _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()

        with pytest.raises(LoteVacio) as excinfo:
            _guardar(conn, [], lapidas_consentidas=0)
        conn.commit()

        assert "la cota de la merma admite 0 lápida(s)" in str(excinfo.value)
        assert "diseño B6 §2.2" in str(excinfo.value)
        assert len(vigentes(conn, ventana=VENTANA)) == 5

    def test_un_lote_vacio_con_una_cota_por_debajo_de_lo_vigente_lanza(self, conn):
        """La cota se compara con las versiones vigentes que el lote vacío
        enterraría: 5 vigentes y cota 4 no es una merma que la fuente declarara."""
        _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()

        with pytest.raises(LoteVacio) as excinfo:
            _guardar(conn, [], lapidas_consentidas=4)
        conn.commit()

        assert "admite 4 lápida(s)" in str(excinfo.value)
        assert len(vigentes(conn, ventana=VENTANA)) == 5

    def test_una_cota_negativa_es_un_valueerror_y_no_toca_la_tabla(self, conn):
        _guardar(conn, _parsear(_organizaciones(3)))
        conn.commit()

        with pytest.raises(ValueError, match="lapidas_consentidas"):
            _guardar(conn, [], lapidas_consentidas=-1)
        conn.commit()

        assert len(vigentes(conn, ventana=VENTANA)) == 3

    def test_un_lote_vacio_confirmado_sobre_una_ventana_vacia_no_escribe_nada(self, conn):
        reparto = _guardar(conn, [], lapidas_consentidas=5)
        conn.commit()

        assert reparto == REPARTO_CERO
        assert _filas(conn) == []

    def test_los_ids_cuarentenados_siguen_vivos_con_el_lote_vacio_confirmado(self, conn):
        """Confirmar una merma no entierra lo que la fuente sigue publicando: un
        `id` apartado por el parser entra en `vistos` también por esta puerta."""
        registros = _organizaciones(5)
        _guardar(conn, _parsear(registros))
        conn.commit()
        apartado = registros[0]["id"]

        reparto = _guardar(
            conn, [], ids_cuarentenados={apartado}, lapidas_consentidas=5
        )
        conn.commit()

        assert reparto["lapidas"] == 4
        (fila,) = _filas(conn, apartado)
        assert fila["valid_to"] is None


@pytest.mark.db
class TestDesplazadas:
    """Diseño B6 §2.4 (RV-3): una concesión que L0 sostiene bajo dos días la
    guarda L1 bajo el de la observación más nueva, y proyectar el día viejo no
    la mueve hacia atrás.

    `X` es un mismo `id` con el crudo de cada día (otra `fechaConcesion`, así que
    otro `content_hash`). `A` es el día más viejo (`VENTANA`) y `B` el otro
    (`OTRA_VENTANA`). Los instantes salen de `l0_paginas`, como los pasa el
    conductor: lo que cuenta es cuál se **observó** después, no cuál es el día."""

    A = VENTANA
    B = OTRA_VENTANA
    C = "2026-09-05"

    def _x(self, ventana: str) -> dict:
        return {**_organizaciones(1)[0], "fechaConcesion": ventana}

    def _otro(self, ventana: str, id_: int) -> dict:
        return {**_organizaciones(2)[1], "fechaConcesion": ventana, "id": id_}

    def _l0(self, conn, ventana: str, registros: list[dict], *, total: int | None = None) -> None:
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=200,
            pagina=0,
            total_elements=len(registros) if total is None else total,
            registros=registros,
            descartados=0,
            source_url=SOURCE_URL,
        )
        conn.commit()

    def _proyectar(self, conn, ventana: str, *, observado_en: dict | None = None) -> dict:
        """Lo que hace el conductor, sin el conductor: lee la ventana de L0, la
        parsea y la guarda con el instante de cada registro."""
        registros = paginas_redactadas.leer_ventana(conn, ventana=ventana)
        concesiones = _parsear([r.registro for r in registros])
        reparto = _guardar(
            conn,
            concesiones,
            ventana=ventana,
            procedencia_por_id={
                c.id: ProcedenciaL0(
                    SOURCE_URL, r.fetched_at if observado_en is None else observado_en[c.id]
                )
                for c, r in zip(concesiones, registros, strict=True)
            },
        )
        conn.commit()
        return reparto

    def _instante(self, conn, ventana: str) -> datetime:
        with conn.cursor() as cur:
            cur.execute("SELECT max(fetched_at) FROM l0_paginas WHERE ventana = %s", (ventana,))
            (instante,) = cur.fetchone()
        return instante

    def _fecha_vigente(self, conn, id_: int) -> date:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fecha_concesion FROM concesion WHERE id = %s AND valid_to IS NULL",
                (id_,),
            )
            (fecha,) = cur.fetchone()
        return fecha

    def _con_x_bajo_dos_dias(self, conn, *, mas_nueva: str) -> int:
        """L0 con X en A y en B, la copia de `mas_nueva` escrita la última.
        Devuelve el `id` de X."""
        orden = [self.B, self.A] if mas_nueva == self.A else [self.A, self.B]
        for ventana in orden:
            self._l0(conn, ventana, [self._x(ventana)])
        return self._x(self.A)["id"]

    def test_la_copia_vieja_de_un_dia_ya_movido_no_lo_trae_de_vuelta(self, conn, monkeypatch):
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)
        antes = _filas(conn, id_x)

        espia = EspiaSQL(monkeypatch)
        reparto = self._proyectar(conn, self.A)

        assert reparto["desplazadas"] == 1
        assert reparto["corregidas"] == 0
        assert reparto["nuevas"] == 0
        assert reparto["lapidas"] == 0
        assert espia.de_tipo("INSERT") + espia.de_tipo("UPDATE") == []
        assert _filas(conn, id_x) == antes
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)

    def test_la_copia_mas_nueva_de_un_dia_viejo_si_mueve_la_concesion(self, conn):
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.A)
        self._proyectar(conn, self.B)

        reparto = self._proyectar(conn, self.A)

        assert reparto["corregidas"] == 1
        assert reparto["desplazadas"] == 0
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.A)

    def test_con_el_mismo_instante_manda_lo_que_L1_ya_tiene(self, conn):
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)
        el_de_b = self._instante(conn, self.B)

        reparto = self._proyectar(conn, self.A, observado_en={id_x: el_de_b})

        assert reparto["desplazadas"] == 1
        assert reparto["corregidas"] == 0
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)

    def test_un_dia_ajeno_cuyo_recorte_no_cuadra_no_deja_proyectar_la_ventana(
        self, conn, monkeypatch
    ):
        """B guarda X más nuevo que A, pero una observación posterior de su única
        página declara un total que no suma: `observaciones_de` devuelve `None`.
        No se sabe qué copia es más nueva, así que la ventana no se confirma:
        `DiaAjenoIlegible` antes de escribir nada, con L1 como estaba (diseño B6
        §2.4). Dar la copia por `desplazada` perdía la concesión si B se enterraba
        después y nadie volvía a proyectarlo."""
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)
        self._l0(conn, self.B, [self._x(self.B)], total=5)
        antes = _filas(conn, id_x)

        espia = EspiaSQL(monkeypatch)
        with pytest.raises(DiaAjenoIlegible) as excinfo:
            self._proyectar(conn, self.A)
        conn.rollback()

        assert espia.de_tipo("INSERT") + espia.de_tipo("UPDATE") == []
        assert _filas(conn, id_x) == antes
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)
        mensaje = str(excinfo.value)
        assert self.A in mensaje and self.B in mensaje and "1 id(s)" in mensaje

    def test_un_dia_ajeno_sin_observaciones_tampoco_deja_proyectar_la_ventana(self, conn):
        """La vigente de X está fechada en B y L0 no tiene ni una observación de
        B: tampoco se sabe qué copia es más nueva, y la ventana espera."""
        (x,) = _parsear([self._x(self.B)])
        _guardar(conn, [x], ventana=self.B)
        conn.commit()
        self._l0(conn, self.A, [self._x(self.A)])

        with pytest.raises(DiaAjenoIlegible):
            self._proyectar(conn, self.A)
        conn.rollback()

        assert self._fecha_vigente(conn, x.id) == date.fromisoformat(self.B)

    def test_el_error_es_transitorio_y_no_escribe_lo_demas_del_lote(self, conn):
        """Ni siquiera lo que no depende del día ajeno: la ventana entera espera.
        Y es un `ErrorIngesta`, así que el conductor lo anota como fallo de esa
        ventana y sigue."""
        assert issubclass(DiaAjenoIlegible, ErrorIngesta)
        (x,) = _parsear([self._x(self.B)])
        _guardar(conn, [x], ventana=self.B)
        conn.commit()
        self._l0(conn, self.A, [self._x(self.A), self._otro(self.A, 7_000_001)])

        with pytest.raises(DiaAjenoIlegible):
            self._proyectar(conn, self.A)
        conn.rollback()

        assert concesiones_versionadas.vigentes(conn, ventana=self.A) == []

    def test_el_mensaje_nombra_cada_dia_ajeno_ilegible_con_sus_ids(self, conn):
        """B (dos ids) y C (uno), los dos sin observaciones: el mensaje dice
        cuántos ids espera de cada uno."""
        registros_b = [self._x(self.B), self._otro(self.B, 7_000_001)]
        _guardar(conn, _parsear(registros_b), ventana=self.B)
        _guardar(conn, _parsear([self._otro(self.C, 7_000_002)]), ventana=self.C)
        conn.commit()
        self._l0(
            conn,
            self.A,
            [self._x(self.A), self._otro(self.A, 7_000_001), self._otro(self.A, 7_000_002)],
        )

        with pytest.raises(DiaAjenoIlegible) as excinfo:
            self._proyectar(conn, self.A)
        conn.rollback()

        mensaje = str(excinfo.value)
        assert f"{self.B} (2 id(s))" in mensaje and f"{self.C} (1 id(s))" in mensaje

    def test_un_dia_ajeno_legible_no_se_ve_afectado(self, conn):
        """El error es sólo del día que no se puede leer: con B legible, A se
        proyecta como siempre."""
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)

        reparto = self._proyectar(conn, self.A)

        assert reparto["desplazadas"] == 1
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)

    def test_proyectar_los_dos_dias_una_y_otra_vez_deja_de_escribir_a_la_segunda_pasada(
        self, conn
    ):
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)

        repartos = [self._proyectar(conn, v) for v in (self.A, self.B, self.A, self.B)]

        assert [
            (r["nuevas"], r["corregidas"], r["desplazadas"], r["sin_cambios"]) for r in repartos
        ] == [
            (1, 0, 0, 0),
            (0, 1, 0, 0),
            (0, 0, 1, 0),
            (0, 0, 0, 1),
        ]
        assert len(_filas(conn, id_x)) == 2
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)

    def test_lo_demas_del_lote_se_escribe_con_normalidad(self, conn):
        """Una desplazada no frena a su vecina: Y, que sólo existe en A, entra."""
        id_x = self._x(self.A)["id"]
        self._l0(conn, self.A, [self._x(self.A), self._otro(self.A, 7_000_001)])
        self._l0(conn, self.B, [self._x(self.B)])
        self._proyectar(conn, self.B)

        reparto = self._proyectar(conn, self.A)

        assert (reparto["nuevas"], reparto["desplazadas"], reparto["corregidas"]) == (1, 1, 0)
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)
        assert self._fecha_vigente(conn, 7_000_001) == date.fromisoformat(self.A)

    def test_una_desplazada_cuenta_como_vista_en_el_diagnostico_de_merma(self, conn):
        """Sigue en `vistos`: el mensaje de `VentanaMenguada` cuenta los `id` que
        la ventana trajo, y la desplazada es uno de ellos aunque no se escriba."""
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)
        otros = _parsear(_organizaciones(11)[1:])
        _guardar(conn, otros)
        conn.commit()
        assert id_x not in {c.id for c in otros}

        with pytest.raises(VentanaMenguada) as excinfo:
            self._proyectar(conn, self.A)
        conn.rollback()

        assert "la ventana trajo 1 id(s)" in str(excinfo.value)

    def _espiar_observaciones(self, monkeypatch) -> list[str]:
        llamadas: list[str] = []
        original = paginas_redactadas.observaciones_de

        def espiada(conn, *, ventana, **kwargs):
            llamadas.append(ventana)
            return original(conn, ventana=ventana, **kwargs)

        monkeypatch.setattr(paginas_redactadas, "observaciones_de", espiada)
        return llamadas

    def test_sin_una_vigente_de_otro_dia_no_se_pregunta_a_L0(self, conn, monkeypatch):
        """Ni una consulta de más en el camino ordinario: sin ninguna versión
        vigente fechada en otro día no hay a quién preguntar."""
        self._l0(conn, self.A, [self._x(self.A)])
        self._proyectar(conn, self.A)
        llamadas = self._espiar_observaciones(monkeypatch)

        reparto = self._proyectar(conn, self.A)

        assert reparto["sin_cambios"] == 1
        assert llamadas == []

    def test_se_pregunta_una_vez_por_cada_dia_ajeno(self, conn, monkeypatch):
        """Dos concesiones cuyo vigente es de B y una cuyo vigente es de C: dos
        consultas, B y C, y no tres."""
        self._l0(conn, self.B, [self._x(self.B), self._otro(self.B, 7_000_001)])
        self._l0(conn, self.C, [self._otro(self.C, 7_000_002)])
        self._proyectar(conn, self.B)
        self._proyectar(conn, self.C)
        self._l0(
            conn,
            self.A,
            [self._x(self.A), self._otro(self.A, 7_000_001), self._otro(self.A, 7_000_002)],
        )
        llamadas = self._espiar_observaciones(monkeypatch)

        reparto = self._proyectar(conn, self.A)

        assert sorted(llamadas) == [self.B, self.C]
        assert reparto["desplazadas"] == 0  # A es la copia más nueva de las tres
        assert reparto["corregidas"] == 3

    def test_falta_el_instante_de_una_fila_escribible_es_un_valueerror(self, conn):
        concesiones = _parsear(_organizaciones(3))
        with pytest.raises(ValueError) as excinfo:
            _guardar(
                conn,
                concesiones,
                procedencia_por_id={concesiones[0].id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0)},
            )
        conn.rollback()
        assert "procedencia_por_id" in str(excinfo.value)
        assert str(concesiones[1].id) in str(excinfo.value)
        assert _filas(conn) == []


@pytest.mark.db
class TestVentanaAjena:
    """Sin esta guarda, un registro de otro día metido en la ventana
    equivocada haría que el paso de lápidas considerase "ausentes" a los
    registros reales del día y los enterrase a todos. `LoteVacio` no lo ve,
    porque el lote no está vacío.

    **Mutación obligatoria**: quitar la guarda -> el primer test en rojo."""

    def test_un_registro_de_otro_dia_lanza_y_no_deja_ninguna_lapida(
        self, conn, monkeypatch
    ):
        _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()

        ajeno = _organizaciones(1)
        ajeno[0]["id"] = 999_000_002
        ajeno[0]["fechaConcesion"] = OTRA_VENTANA

        espia = EspiaSQL(monkeypatch)
        with pytest.raises(VentanaAjena):
            _guardar(conn, _parsear(ajeno))
        # Sin `rollback()`: ver `TestLoteVacio` y la revisión, N-1. Es la
        # mitad que el brief pide expresamente ("comprobando además que no
        # quedó ninguna lápida puesta") y la que el `rollback()` volvía
        # incapaz de fallar.
        conn.commit()

        # Ninguna sentencia de escritura, tampoco una que deje los mismos
        # valores: ver `TestLoteVacio`.
        assert espia.escrituras() == []
        filas = _filas(conn)
        assert len(filas) == 5
        assert [f["valid_to"] for f in filas] == [None] * 5
        assert len(vigentes(conn, ventana=VENTANA)) == 5

    def test_basta_un_registro_ajeno_entre_muchos_propios(self, conn):
        """El caso que de verdad se dará: la ventana entera bien y uno
        colado. Si la guarda mirase sólo el primero, o parase de mirar al
        primer acierto, no lo vería."""
        registros = _organizaciones(5)
        registros[4]["fechaConcesion"] = OTRA_VENTANA

        with pytest.raises(VentanaAjena) as excinfo:
            _guardar(conn, _parsear(registros))
        conn.commit()  # sin rollback: revisión, N-1

        assert str(registros[4]["id"]) in str(excinfo.value)
        assert _filas(conn) == []

    def test_una_ventana_que_no_es_iso_es_un_error_de_uso(self, conn):
        """No es `VentanaAjena`: la ventana la fabrica nuestro propio
        código (aritmética de fechas del barrido), así que un
        'dd/mm/aaaa' colado aquí es un bug nuestro y no un fallo esperado
        de ingesta -- mismo criterio que `conteos_dia_ventana_es_iso`."""
        with pytest.raises(ValueError):
            _guardar(conn, _parsear(_organizaciones(1)), ventana="03/09/2026")


@pytest.mark.db
class TestFilaIncoherente:
    """`FilaIncoherente` envuelve las violaciones de restricción de
    `concesion`/`cuarentena` que están clasificadas, con un mensaje que
    nombra la fila y la restricción. Una restricción sin clasificar sube
    en crudo: ante la duda, que se vea."""

    def test_una_cadena_obligatoria_vacia_se_reetiqueta(self, conn):
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(FilaIncoherente) as excinfo:
            _guardar(conn, [concesion._replace(cod_concesion="")])
        conn.rollback()

        assert "concesion_cod_concesion_no_vacio" in str(excinfo.value)
        assert str(concesion.id) in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, psycopg.errors.CheckViolation)

    def test_es_un_error_ingesta_pero_describe_un_bug_nuestro(self, conn):
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(ErrorIngesta):
            _guardar(conn, [concesion._replace(convocatoria="")])
        conn.rollback()

    def test_si_el_espejo_deja_de_coincidir_el_mensaje_no_culpa_al_filtro(
        self, conn, monkeypatch
    ):
        """La rama de `_traducir` para las cuatro CHECK espejadas. Con el
        espejo bien puesto es inalcanzable -- por construcción: replica el
        mismo predicado --, así que para ejercitarla hay que hacerlos
        discrepar a propósito: se le cambia el carácter que mira y se le
        cuela un asterisco.

        Se monkeypatchea `boe_agent.dominio.mascara.MASCARA`, no una copia local
        de `concesiones_versionadas.py` -- desde la consolidación del predicado de la máscara,
        `concesiones_versionadas.py` ya no tiene una: `es_mascara_inicial`/`contiene_mascara`
        son, literalmente, las funciones de `boe_agent.dominio.mascara`
        (`tests/dominio/test_mascara.py::TestLasTresImportacionesComparten`), y
        ambas resuelven `MASCARA` en el espacio de nombres de ese módulo
        en el momento de la llamada -- así que tocarla ahí es suficiente
        para que el espejo deje de ver '*', sin que haga falta (ni sea
        posible) apuntar a un atributo de `l1`.

        Lo que se afirma es lo que la revisión pedía (C-1, punto 3): el
        mensaje **no** dice que el filtro de alcance haya fallado, ni
        escala a `PersonaFisicaEnL1`, porque en ese punto no se sabe dónde
        estaba el asterisco. Dice que los dos predicados han divergido,
        que es lo único cierto ahí."""
        monkeypatch.setattr(mascara, "MASCARA", "☢")  # el espejo deja de ver '*'
        (concesion,) = _parsear(_organizaciones(1))

        with pytest.raises(FilaIncoherente) as excinfo:
            _guardar(conn, [concesion._replace(beneficiario_raw=ORG_CON_ASTERISCO)])
        conn.rollback()

        mensaje = str(excinfo.value)
        assert not isinstance(excinfo.value, PersonaFisicaEnL1)
        assert "concesion_beneficiario_no_enmascarado" in mensaje
        assert "espejo" in mensaje
        assert "filtro de alcance" not in mensaje

    def test_las_restricciones_espejadas_estan_clasificadas(self):
        """El subconjunto tiene que serlo de verdad: si un nombre de
        `RESTRICCIONES_ESPEJADAS_EN_PYTHON` no estuviera en
        `RESTRICCIONES_DE_ESTE_CODIGO`, el test de completitud contra el
        catálogo lo daría por no clasificado.

        **Y es el único que vigila el espejo cuando se renombra una CHECK**
        (revisión adversaria de la ronda 2 de la poda, 2026-10-14; la ronda lo
        había borrado como duplicado). El test de completitud obliga a poner el
        nombre nuevo en `RESTRICCIONES_DE_ESTE_CODIGO`, `TestElEspejo` en
        `CHECK_DE_MASCARA`, y nada obliga a ponerlo en este conjunto: con el
        nombre viejo aquí, `_traducir` diagnosticaría esa CHECK como fallo de
        este código y no como espejo que dejó de coincidir. Con
        `cuarentena_detalle_no_enmascarad` en lugar del nombre real, sólo este
        test se pone rojo."""
        assert (
            concesiones_versionadas.RESTRICCIONES_ESPEJADAS_EN_PYTHON <= concesiones_versionadas.RESTRICCIONES_DE_ESTE_CODIGO
        )

    def test_un_not_null_sube_en_crudo(self, conn):
        """Una `NotNullViolation` no trae `constraint_name` en su
        diagnóstico -- no hay nombre por el que clasificarla -- así que
        sube tal cual. Es la dirección segura y está comprobada, no
        supuesta."""
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            _guardar(conn, [concesion._replace(nivel1=None)])
        conn.rollback()

        assert not isinstance(excinfo.value, ErrorIngesta)
        assert excinfo.value.diag.constraint_name is None

    def test_una_restriccion_sin_clasificar_sube_en_crudo(self, conn):
        """Se añade una restricción que ninguno de los dos conjuntos
        conoce y se comprueba que NO se reetiqueta. Es la mitad del test
        de completitud que el catálogo no puede dar: que la dirección por
        defecto sea la segura."""
        conn.execute(
            "ALTER TABLE concesion ADD CONSTRAINT concesion_prueba_sin_clasificar "
            "CHECK (importe < 1000000)"
        )
        conn.commit()

        (concesion,) = _parsear(_organizaciones(1))
        grande = concesion._replace(
            importe=Decimal("2000000"), ayuda_equivalente=Decimal("2000000")
        )
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _guardar(conn, [grande])
        conn.rollback()

        assert not isinstance(excinfo.value, ErrorIngesta)
        assert excinfo.value.diag.constraint_name == "concesion_prueba_sin_clasificar"


# --- el espejo de la máscara: C-1 -------------------------------------------

#: El valor exacto que la revisión usó como contraejemplo (C-1, a): una
#: organización cuyo nombre lleva un asterisco que **no** está al
#: principio. Pasa el filtro de alcance (`startswith("*")`), el parser
#: devuelve una `Concesion` válida, y `concesion_beneficiario_no_enmascarado`
#: (`NOT LIKE '%*%'`) la rechaza.
ORG_CON_ASTERISCO = "J44511038 ASOCIACION ESTRELLA * DEL MAR"
#: El patrón de enmascarado de verdad: el asterisco al principio.
PERSONA_ENMASCARADA = "***7919** PERSONA SINTETICA 001"


@pytest.mark.db
class TestElAsteriscoNoInicialNoEsUnaPersonaFisica:
    """Revisión, C-1 (a). El filtro de alcance mira
    `beneficiario.strip().startswith("*")`; la CHECK mira `'%*%'`. En el
    hueco entre los dos predicados vive una organización legítima cuyo
    nombre lleva un asterisco en medio.

    Antes de esta ronda, esa fila salía como `PersonaFisicaEnL1` -- que
    afirma que el filtro de alcance falló, cuando no falló; que hay una
    persona física, cuando no la hay; y que, por lo que la tarea 5 hace
    con ese nombre, **aborta la ventana entera para siempre**, porque cada
    reintento reproduce el mismo fallo.

    Ahora el espejo en Python decide por la POSICIÓN del asterisco, que es
    algo que la excepción de Postgres no puede saber porque no trae el
    valor."""

    def test_una_organizacion_con_asterisco_en_medio_no_aborta_la_ventana(self, conn):
        concesiones = _parsear(_organizaciones(4))
        concesiones[1] = concesiones[1]._replace(
            beneficiario_raw=ORG_CON_ASTERISCO
        )

        reparto = _guardar(conn, concesiones)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["nuevas"] == 3
        assert reparto["lapidas"] == 0
        assert len(vigentes(conn, ventana=VENTANA)) == 3

    def test_el_rechazo_trae_el_invariante_y_un_detalle_sin_el_texto_crudo(self, conn):
        """El `detalle` va derecho a `cuarentena.detalle`, que tiene su
        propia CHECK contra el asterisco -- así que no puede llevarlo. Y
        tampoco puede llevar el nombre: por si el asterisco fuera, después
        de todo, una máscara, el texto ofensor no se copia a ninguna capa.
        Quien lo necesite lo tiene en L0."""
        (concesion,) = _parsear(_organizaciones(1))
        reparto = _guardar(
            conn, [concesion._replace(beneficiario_raw=ORG_CON_ASTERISCO)]
        )
        conn.commit()

        (rechazo,) = reparto["rechazos"]
        assert rechazo.id == concesion.id
        assert rechazo.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "*" not in rechazo.detalle
        assert "ESTRELLA" not in rechazo.detalle
        assert "beneficiario_raw" in rechazo.detalle

    def test_un_rechazo_se_puede_poner_en_cuarentena_tal_cual(self, conn):
        """El circuito completo que la tarea 5 tiene que cerrar: lo que
        `guardar_concesiones` devuelve entra en `poner_en_cuarentena` sin
        tocarlo. Si el `detalle` no fuera aceptable para esa tabla, el
        registro no quedaría en ninguna parte."""
        _insertar_l0_pagina(conn)
        (concesion,) = _parsear(_organizaciones(1))
        reparto = _guardar(
            conn, [concesion._replace(beneficiario_raw=ORG_CON_ASTERISCO)]
        )
        (rechazo,) = reparto["rechazos"]

        assert _cuarentenar(
            conn,
            id_origen=rechazo.id,
            invariante=rechazo.invariante,
            detalle=rechazo.detalle,
        ) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn, ventana=VENTANA)
        assert fila.id_origen == concesion.id
        assert fila.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO

    def test_un_rechazo_no_entierra_la_version_que_ya_estaba(self, conn):
        """La otra mitad del requisito: no desaparecer en silencio. Si el
        registro ya tenía una versión vigente, sigue viva con sus valores
        anteriores -- su importe sigue cuadrando el total del organismo --
        y la anomalía queda en cuarentena. Sin la exclusión del paso de
        lápidas, la versión buena quedaría enterrada porque la nueva no se
        pudo escribir."""
        registros = _organizaciones(3)
        _guardar(conn, _parsear(registros))
        conn.commit()
        antes = _version_por_id(conn)

        renombrada = _parsear(_organizaciones(3))
        renombrada[0] = renombrada[0]._replace(beneficiario_raw=ORG_CON_ASTERISCO)
        reparto = _guardar(conn, renombrada)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["lapidas"] == 0
        assert _version_por_id(conn) == antes
        assert len(vigentes(conn, ventana=VENTANA)) == 3

    def test_un_lote_entero_rechazado_no_es_un_lote_vacio_ni_lapida_nada(self, conn):
        """El caso límite del camino nuevo: cero escribibles pero el lote
        no está vacío. No es `LoteVacio` -- la proyección sí produjo
        registros, lo que pasa es que ninguno cabe -- y no puede lapidar
        nada, porque todos esos ids siguen viniendo de la fuente."""
        registros = _organizaciones(2)
        _guardar(conn, _parsear(registros))
        conn.commit()
        antes = _version_por_id(conn)

        todas_sucias = [
            c._replace(beneficiario_raw=ORG_CON_ASTERISCO)
            for c in _parsear(_organizaciones(2))
        ]
        reparto = _guardar(conn, todas_sucias)
        conn.commit()

        assert len(reparto["rechazos"]) == 2
        assert reparto["lapidas"] == 0
        assert reparto["nuevas"] == 0
        assert _version_por_id(conn) == antes

    def test_un_beneficiario_enmascarado_al_principio_si_es_persona_fisica(self, conn):
        """La otra rama, y la que no se negocia (Global Constraint 1).
        Sube en crudo, no va a cuarentena, y **no** es `FilaIncoherente`:
        la tarea 5 la re-lanza sin capturarla."""
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1) as excinfo:
            _guardar(conn, [concesion._replace(beneficiario_raw=PERSONA_ENMASCARADA)])
        conn.commit()  # sin rollback: la guarda lanza antes de tocar la base

        assert not isinstance(excinfo.value, FilaIncoherente)
        assert excinfo.value.__cause__ is None  # la lanza el espejo, no la base
        assert _filas(conn) == []
        assert cuarentena_pendiente(conn) == []

    def test_una_mascara_desplazada_por_un_espacio_sigue_siendo_persona_fisica(
        self, conn
    ):
        """El espejo hace `strip()` antes de mirar la primera posición,
        igual que `bdns.es_persona_fisica`. `' ***7919** ...'` es el mismo
        patrón con un espacio delante."""
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            _guardar(
                conn, [concesion._replace(beneficiario_raw=" " + PERSONA_ENMASCARADA)]
            )
        conn.commit()

    def test_un_nif_enmascarado_al_principio_tambien(self, conn):
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            _guardar(conn, [concesion._replace(nif_beneficiario="***7919**")])
        conn.commit()

    def test_un_asterisco_en_una_columna_sin_check_se_escribe(self, conn):
        """El espejo no puede ser MÁS estricto que el esquema. `nivel1`,
        `convocatoria` y las demás columnas de texto no tienen CHECK de
        máscara, así que un asterisco ahí es un valor legítimo y la fila
        se guarda. Replicar la máscara en todas ellas rechazaría filas que
        la base acepta, que es la otra forma de equivocarse."""
        (concesion,) = _parsear(_organizaciones(1))
        reparto = _guardar(
            conn, [concesion._replace(convocatoria="PLAN * ESTRELLA 2026")]
        )
        conn.commit()

        assert reparto == _reparto(nuevas=1)
        assert vigentes(conn, ventana=VENTANA)[0]["convocatoria"] == (
            "PLAN * ESTRELLA 2026"
        )

    def test_un_nul_en_un_campo_de_texto_es_un_rechazo_y_no_un_dataerror(self, conn):
        """Revisión, N-2. Un `NUL` de la fuente (que `json.loads` acepta y
        `l0_paginas.contenido`, siendo `text`, transporta) salía como
        `psycopg.DataError` -- ni `IntegrityError`, así que `_traducir` no
        lo veía, ni `ErrorIngesta`, así que se llevaba la corrida por
        delante. Ahora va por el mismo canal que el asterisco no inicial."""
        concesiones = _parsear(_organizaciones(3))
        concesiones[1] = concesiones[1]._replace(convocatoria="ABC\x00DEF")

        reparto = _guardar(conn, concesiones)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["rechazos"][0].invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "NUL" in reparto["rechazos"][0].detalle
        assert reparto["nuevas"] == 2


@pytest.mark.db
class TestElDestinoDeLosRechazosEsObligatorio:
    """Re-revisión ronda 2, punto 1. La ronda anterior devolvía los
    rechazos en `reparto['rechazos']` y nada obligaba al conductor a
    mirarlos: un registro podía quedar **contado y no registrado**, en
    silencio. Mi propio report lo decía como preocupación y daba una razón
    para no arreglarlo (que pasar las coordenadas cambiaría demasiado la
    firma) que el revisor refutó — `source_url_por_id` ya es exactamente
    esa forma.

    La salida no es pasar coordenadas, que metería la cuarentena dentro de
    `guardar_concesiones`: es hacer del **destino** un argumento
    obligatorio. Una clave de un `dict` que el llamante puede no leer es
    el contrato más débil que existe; un parámetro obligatorio que falta
    es un `TypeError` antes de que corra nada."""

    def test_olvidarse_del_destino_es_un_typeerror(self, conn):
        """La propiedad entera en una línea: no se puede llamar a esto sin
        decir a dónde van las filas que no caben.

        `ids_cuarentenados` se pasa explícito para que el `TypeError` sea
        inequívocamente por `cuarentenar` y no por los dos a la vez -- ese
        otro parámetro tiene su propio test en
        `TestIdsCuarentenadosEsObligatorio`."""
        concesiones = _parsear(_organizaciones(1))
        with pytest.raises(TypeError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                procedencia_por_id={c.id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0) for c in concesiones},
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        assert "cuarentenar" in str(excinfo.value)
        assert _filas(conn) == []

    def test_cada_rechazo_llega_al_destino_exactamente_una_vez(self, conn):
        concesiones = _parsear(_organizaciones(4))
        concesiones[1] = concesiones[1]._replace(
            beneficiario_raw=ORG_CON_ASTERISCO
        )
        concesiones[3] = concesiones[3]._replace(convocatoria="A\x00B")
        recolector = Recolector()

        reparto = _guardar(conn, concesiones, cuarentenar=recolector)
        conn.commit()

        assert len(recolector.recibidos) == 2
        assert recolector.recibidos == reparto["rechazos"]
        assert {r.id for r in recolector.recibidos} == {
            concesiones[1].id,
            concesiones[3].id,
        }

    def test_sin_rechazos_no_se_llama(self, conn):
        recolector = Recolector()
        _guardar(conn, _parsear(_organizaciones(3)), cuarentenar=recolector)
        conn.commit()
        assert recolector.recibidos == []

    def test_el_destino_se_llama_con_el_lote_ya_escrito(self, conn):
        """Va al final a propósito: si fallara antes, la transacción
        quedaría abortada y todo el SQL posterior reventaría con un
        `InFailedSqlTransaction` que no dice nada de lo que pasó."""
        vistas = []
        concesiones = _parsear(_organizaciones(3))
        concesiones[0] = concesiones[0]._replace(
            beneficiario_raw=ORG_CON_ASTERISCO
        )

        _guardar(
            conn,
            concesiones,
            cuarentenar=lambda r: vistas.append(len(vigentes(conn, ventana=VENTANA))),
        )
        conn.commit()

        assert vistas == [2]

    def test_lo_que_lance_el_destino_sube_tal_cual(self, conn):
        """Un registro que no se puede escribir en `concesion` **ni**
        poner en cuarentena no tiene dónde quedar: tragarse ese fallo y
        seguir sería perderlo en silencio."""

        def explota(rechazo):
            raise RuntimeError("la cuarentena tampoco se pudo escribir")

        concesiones = _parsear(_organizaciones(2))
        concesiones[0] = concesiones[0]._replace(
            beneficiario_raw=ORG_CON_ASTERISCO
        )

        with pytest.raises(RuntimeError):
            _guardar(conn, concesiones, cuarentenar=explota)
        conn.rollback()


@pytest.mark.db
class TestIdsCuarentenadosEsObligatorio:
    """Revisión de rama completa, Critical 1, y el cierre de esta unidad.

    `ids_cuarentenados` fue opcional (`()` por defecto) desde la ronda de
    costuras hasta este cierre. La justificación que quedó escrita
    entonces en el docstring de `guardar_concesiones` -- que un llamante
    con `Concesion` ya hechas "no tiene nada que pasar, y obligarlo a
    escribir `()` no compra ninguna protección" -- era una racionalización
    de que `tests/bdd/test_proyeccion.py` (que llama a esta función
    directamente) estaba fuera de alcance en esa ronda, no la decisión que
    se habría tomado libre. Con el fichero ya dentro de alcance, el
    argumento de "imposible de olvidar" que sostiene a `cuarentenar` como
    obligatorio aplica exactamente igual aquí: olvidarlo cuando lo
    olvidado son uno o dos ids sueltos queda por debajo de
    `UMBRAL_MERMA` y `VentanaMenguada` no tiene de qué protegerse -- el
    hueco es silencioso, no un `TypeError` en el sitio de la llamada."""

    def test_olvidarse_de_ids_cuarentenados_es_un_typeerror(self, conn):
        """`cuarentenar` se pasa explícito para que el `TypeError` sea
        inequívocamente por `ids_cuarentenados`."""
        concesiones = _parsear(_organizaciones(1))
        with pytest.raises(TypeError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                procedencia_por_id={c.id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0) for c in concesiones},
                cuarentenar=Recolector(),
                lapidas_consentidas=0,
            )
        assert "ids_cuarentenados" in str(excinfo.value)
        assert _filas(conn) == []

    def test_olvidarse_de_lapidas_consentidas_es_un_typeerror(self, conn):
        """Lo que enterrar un día pide saber no tiene un valor por defecto que
        nadie haya elegido (diseño B6 §2.2)."""
        concesiones = _parsear(_organizaciones(1))
        with pytest.raises(TypeError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                procedencia_por_id={c.id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0) for c in concesiones},
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
            )
        assert "lapidas_consentidas" in str(excinfo.value)
        assert _filas(conn) == []

    def test_olvidarse_de_procedencia_por_id_es_un_typeerror(self, conn):
        """Qué copia es más nueva no tiene un valor por defecto que nadie haya
        elegido: sin el instante de L0 de cada registro, una concesión vista
        bajo dos días se decidiría a ciegas (diseño B6 §2.4)."""
        concesiones = _parsear(_organizaciones(1))
        with pytest.raises(TypeError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        assert "procedencia_por_id" in str(excinfo.value)
        assert _filas(conn) == []


@pytest.mark.db
class TestEnterosQueNoCabenEnSuColumna:
    """Re-revisión ronda 2, NUEVO-2. Tercera vía de la misma forma que el
    `NUL`: el parser comprueba `isinstance(valor, int)` y los `int` de
    Python no tienen tamaño, así que un `id` por encima de `2**63-1`
    produce una `Concesion` válida que Postgres rechaza con
    `NumericValueOutOfRange` — `DataError`, ni `IntegrityError` ni
    `ErrorIngesta`."""

    def test_un_id_que_no_cabe_en_bigint_es_un_rechazo(self, conn):
        (concesion,) = _parsear(_organizaciones(1))
        reparto = _guardar(conn, [concesion._replace(id=2**63)])
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["rechazos"][0].invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "no cabe en su columna" in reparto["rechazos"][0].detalle
        assert _filas(conn) == []

    @pytest.mark.parametrize("campo", ["id_persona", "id_convocatoria"])
    def test_los_otros_dos_bigint_tambien(self, conn, campo):
        (concesion,) = _parsear(_organizaciones(1))
        reparto = _guardar(conn, [concesion._replace(**{campo: 2**63})])
        conn.commit()
        assert len(reparto["rechazos"]) == 1

    def test_el_limite_exacto_de_bigint_se_acepta(self, conn):
        """El espejo no puede ser más estricto que la columna:
        `2**63 - 1` es un `bigint` legítimo y tiene que escribirse."""
        (concesion,) = _parsear(_organizaciones(1))
        reparto = _guardar(conn, [concesion._replace(id_persona=2**63 - 1)])
        conn.commit()

        assert reparto == _reparto(nuevas=1)
        assert vigentes(conn, ventana=VENTANA)[0]["id_persona"] == 2**63 - 1

    def test_instrumento_es_integer_y_no_bigint(self, conn):
        """`instrumento integer` en la migración, no `bigint`: el espejo
        replica el tipo de cada columna, no un rango genérico."""
        (concesion,) = _parsear(_organizaciones(1))
        reparto = _guardar(conn, [concesion._replace(instrumento=2**31)])
        conn.commit()
        assert len(reparto["rechazos"]) == 1


@pytest.mark.db
class TestLaMascaraInicialGanaAlResto:
    """Re-revisión ronda 2, NUEVO-3. El bucle miraba el `NUL` antes que la
    máscara, así que una fila con las dos cosas salía como `Rechazo` —
    o sea, a cuarentena— donde tocaba `PersonaFisicaEnL1`. Y el conductor
    manda a cuarentena todos los `Rechazo`, de modo que un registro de
    persona física acabaría con una fila en `cuarentena`, que es lo que la
    Global Constraint 1 prohíbe.

    No persistía ningún dato de la persona (el `detalle` lo construye este
    módulo, no copia el valor) y sólo se alcanza con una `Concesion`
    construida a mano —`parsear` lanza antes—, pero el orden correcto es
    gratis: la restricción del propietario gana a cualquier otra
    clasificación, siempre."""

    def test_una_mascara_inicial_gana_al_nul_del_mismo_campo(self, conn):
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            _guardar(
                conn,
                [concesion._replace(beneficiario_raw=PERSONA_ENMASCARADA + "\x00")],
            )
        conn.commit()
        assert cuarentena_pendiente(conn) == []

    def test_una_mascara_inicial_gana_al_nul_de_un_campo_anterior(self, conn):
        """`cod_concesion` va antes que `beneficiario_raw` en
        `Concesion._fields`, así que un bucle por campo veía el `NUL`
        primero."""
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            _guardar(
                conn,
                [
                    concesion._replace(
                        cod_concesion="A\x00B",
                        beneficiario_raw=PERSONA_ENMASCARADA,
                    )
                ],
            )
        conn.commit()
        assert cuarentena_pendiente(conn) == []

    def test_una_mascara_inicial_en_el_nif_gana_al_nul(self, conn):
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            _guardar(
                conn,
                [
                    concesion._replace(
                        nif_beneficiario="***7919**", convocatoria="A\x00B"
                    )
                ],
            )
        conn.commit()

    def test_una_mascara_inicial_gana_a_un_entero_desbordado(self, conn):
        (concesion,) = _parsear(_organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            _guardar(
                conn,
                [
                    concesion._replace(
                        id_persona=2**63, beneficiario_raw=PERSONA_ENMASCARADA
                    )
                ],
            )
        conn.commit()


@pytest.mark.db
class TestElFondoDeRed:
    """Re-revisión ronda 2, punto 2. El espejo es una lista de valores
    malos **conocidos**, y el conjunto de formas en que un valor puede ser
    inaceptable para el motor no está acotado por nada legible en la
    migración: el `NUL` y el desbordamiento no son CHECK sino el tipo, y
    la codificación no es siquiera cosa de Postgres. La advertencia de que
    la lista no estaba cerrada se cumplió en la propia re-revisión, que
    encontró dos vías más.

    Lo que generaliza no es otra entrada en la lista sino una red por
    **clase de excepción**: `DataError` -> `Rechazo`, con reinserción fila
    a fila sólo cuando el lote falla.

    El valor que se usa aquí es real, no inyectado: un `numeric` con
    200.001 dígitos que Postgres rechaza con `NumericValueOutOfRange`
    (`value overflows numeric format`). El espejo no lo ve —no mira los
    `Decimal`— y el parser tampoco. (Cómo llegaría desde la fuente, y por
    qué hoy no llega, en el report.)"""

    ENORME = Decimal("1E+200000")

    def _con_importe_enorme(self, concesion: Concesion) -> Concesion:
        # Las dos columnas al mismo valor para no tropezar antes con
        # `concesion_bandera_coherente`.
        return concesion._replace(
            importe=self.ENORME,
            ayuda_equivalente=self.ENORME,
            ayuda_supera_importe=False,
        )

    def test_una_via_que_el_espejo_no_preve_se_cuarentena_en_vez_de_tumbar(
        self, conn
    ):
        (concesion,) = _parsear(_organizaciones(1))
        # El espejo la da por escribible: es la premisa del test.
        assert concesiones_versionadas._revisar_escribible(self._con_importe_enorme(concesion)) is None

        recolector = Recolector()
        reparto = _guardar(
            conn, [self._con_importe_enorme(concesion)], cuarentenar=recolector
        )
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert len(recolector.recibidos) == 1
        assert reparto["nuevas"] == 0
        assert "NumericValueOutOfRange" in reparto["rechazos"][0].detalle
        assert "fondo de red" in reparto["rechazos"][0].detalle
        assert _filas(conn) == []

    def test_el_resto_del_lote_si_se_escribe(self, conn):
        """La reinserción fila a fila: la mala se aparta, las buenas
        entran, y los contadores describen lo que de verdad pasó."""
        concesiones = _parsear(_organizaciones(4))
        concesiones[2] = self._con_importe_enorme(concesiones[2])

        reparto = _guardar(conn, concesiones)
        conn.commit()

        assert reparto["nuevas"] == 3
        assert len(reparto["rechazos"]) == 1
        assert len(vigentes(conn, ventana=VENTANA)) == 3

    def test_una_corregida_que_la_red_aparta_conserva_su_version_anterior(
        self, conn
    ):
        """El motivo de meter **el cierre** dentro del savepoint y no sólo
        la inserción. Si el cierre se quedara fuera, una fila `corregida`
        cuya inserción falla dejaría su versión anterior cerrada y ninguna
        nueva: el registro desaparecería de `vigentes` sin que nada lo
        dijera, que es el mismo daño del que protege la exclusión de los
        rechazados en el paso de lápidas."""
        registros = _organizaciones(3)
        _guardar(conn, _parsear(registros))
        conn.commit()
        antes = _version_por_id(conn)

        # Tiene que ser una `corregida` de verdad -- crudo distinto, y por
        # tanto `content_hash` distinto -- antes de meterle el importe que
        # la base no admite. Si sólo se cambiara el `Decimal` con
        # `_replace`, los dos hashes seguirían coincidiendo y la fila sería
        # `sin_cambios`: no habría inserción y no habría nada que probar.
        crudos = _organizaciones(3)
        crudos[1]["importe"] = 99.0
        crudos[1]["ayudaEquivalente"] = 99.0
        segunda = _parsear(crudos)
        segunda[1] = self._con_importe_enorme(segunda[1])
        reparto = _guardar(conn, segunda)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["corregidas"] == 0
        assert reparto["sin_cambios"] == 2
        assert reparto["lapidas"] == 0
        assert _version_por_id(conn) == antes
        assert len(_filas(conn)) == 3

    def test_cada_superviviente_de_la_red_cuenta_con_SU_estado(self, conn):
        """El contador del camino lento, con dos estados a la vez.

        `_escribir_fila_a_fila` hace `contadores[_CONTADOR[entrada.estado]]
        += 1`, y hasta aquí ningún test podía distinguir eso de un
        `ESTADO_NUEVA` fijo: los lotes que recorren la red o son todos
        nuevos, o su única `corregida` es justo la fila que la red aparta.
        Aquí sobrevive una `corregida` al lado de una `sin_cambios` y de la
        que cae, así que los tres números dicen cosas distintas."""
        registros = _organizaciones(3)
        _guardar(conn, _parsear(registros))
        conn.commit()

        # Las DOS que se tocan tienen que ser `corregida` de verdad --crudo
        # distinto, luego `content_hash` distinto--. Con `_replace` a secas
        # los dos hashes coincidirían, la fila saldría `sin_cambios`, no se
        # insertaría y no habría red que recorrer: es el mismo tropiezo que
        # documenta `test_una_corregida_que_la_red_aparta...`, y lo volví a
        # dar aquí.
        crudos = _organizaciones(3)
        for i in (0, 2):
            crudos[i]["importe"] = 77.0
            crudos[i]["ayudaEquivalente"] = 77.0
        segunda = _parsear(crudos)
        segunda[2] = self._con_importe_enorme(segunda[2])  # la que tumba el lote

        reparto = _guardar(conn, segunda)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["corregidas"] == 1
        assert reparto["sin_cambios"] == 1
        assert reparto["nuevas"] == 0
        assert reparto["lapidas"] == 0

    def test_el_camino_rapido_no_reinserta_fila_a_fila(self, conn, monkeypatch):
        """La red es un camino lento que sólo se recorre cuando salta un
        `DataError`. Sin esta comprobación, reinsertar siempre fila a fila
        pasaría todos los demás tests igual."""
        espia = EspiaSQL(monkeypatch)
        _guardar(conn, _parsear(_organizaciones(5)))
        conn.commit()

        assert len(espia.de_tipo("INSERT")) == 1  # un solo executemany
        assert espia.de_tipo("ROLLBACK") == []


@pytest.mark.db
class TestElEspejoCoincideConElEsquema:
    """Lo único que sostiene que `RESTRICCIONES_DE_LA_FUENTE` siga vacío:
    que el predicado en Python y lo que el motor acepta coincidan, valor a
    valor, en **las cuatro** columnas espejadas.

    La versión anterior de este módulo afirmaba lo mismo apoyándose en
    "0 de 291 organizaciones del fixture llevan un asterisco", que es una
    inferencia sobre texto libre rellenado por 291 administraciones, no
    una medición de la propiedad -- y la revisión encontró el
    contraejemplo. Esto no infiere nada: pregunta a la base.

    **Extendido a las cuatro en la ronda 2 (NUEVO-4).** La ronda anterior
    sólo cubría `concesion.beneficiario_raw`, y el agujero de NUEVO-1
    vivía exactamente en una de las otras tres
    (`cuarentena.parcial`): el predicado de Python sobre `parcial` no era
    "lo que Postgres acepta en un `jsonb`" sino "lo que queda en una
    cadena después de `json.dumps`", y `json.dumps` escapa el `NUL`. Sólo
    preguntándole a la base valor a valor se ve esa diferencia -- y esta
    parametrización, tal como está, la habría visto.

    "Refuse" incluye las dos maneras: `CheckViolation` (la máscara) y
    `DataError` (el `NUL`). Que el motor rechace por una vía o por otra no
    cambia lo que el módulo tiene que saber, que es si puede escribirlo.

    Una `CheckViolation`, en cambio, tiene que traer el nombre de la CHECK de
    máscara de esa columna (`CHECK_DE_MASCARA`): es el nombre lo que
    `_traducir` busca en `RESTRICCIONES_ESPEJADAS_EN_PYTHON`, y dos CHECK con
    los nombres cruzados rechazarían los mismos valores con el catálogo igual
    de completo. Lo afirmaban, valor a valor, los rechazos de
    `test_concesiones_versionadas_esquema.py`, podados el 2026-10-13 a favor
    de esta igualdad, que inserta en crudo los mismos valores. Desde el
    2026-10-14 también los dos que no insertaba: la máscara con forma de NIF
    sin espacios y el asterisco dentro de una palabra."""

    #: La CHECK que tiene que rechazar el asterisco en cada columna espejada.
    CHECK_DE_MASCARA = {
        ("concesion", "beneficiario_raw"): "concesion_beneficiario_no_enmascarado",
        ("concesion", "nif_beneficiario"): "concesion_nif_beneficiario_no_enmascarado",
        ("cuarentena", "detalle"): "cuarentena_detalle_no_enmascarado",
        ("cuarentena", "parcial"): "cuarentena_parcial_no_enmascarado",
    }

    VALORES = [
        "J44511038 UNA ORGANIZACION SL",
        ORG_CON_ASTERISCO,
        PERSONA_ENMASCARADA,
        " " + PERSONA_ENMASCARADA,
        "7919***** ORGANIZACION",
        "TERMINA EN ASTERISCO *",
        "* EMPIEZA POR ASTERISCO",
        # Los dos que faltaban (segunda verificación de los borrados de la
        # ronda 2, 2026-10-14): una máscara con forma de NIF, sin espacios,
        # que es lo que llega a `nif_beneficiario` (con una CHECK que dejara
        # pasar el asterisco cuando no hay espacio, la tanda entera seguía
        # verde), y un asterisco dentro de una palabra.
        "***7919**",
        "ORG A*B SL",
        "CON UN NUL EN MEDIO \x00 Y MAS TEXTO",
        "\x00EMPIEZA POR NUL",
    ]

    def _rechaza_concesion(self, conn, columna: str, valor: str) -> bool:
        fila = {
            "id": 1,
            "cod_concesion": "C",
            "fecha_concesion": "2026-09-03",
            "fecha_alta": "2026-09-03",
            "beneficiario_raw": "B",
            "id_persona": 1,
            "importe": 0,
            "ayuda_equivalente": 0,
            "ayuda_supera_importe": False,
            "instrumento": 1,
            "instrumento_raw": "i",
            "id_convocatoria": 1,
            "numero_convocatoria": "n",
            "convocatoria": "c",
            "nivel1": "N1",
            "tiene_proyecto": False,
            "content_hash": "a" * 64,
            "fila_hash": "b" * 64,
            "source_url": "u",
            "parser_version": "p",
        }
        fila[columna] = valor
        marcas = ", ".join(f"%({c})s" for c in fila)
        try:
            conn.execute(
                f"INSERT INTO concesion ({', '.join(fila)}) VALUES ({marcas})", fila
            )
        except psycopg.errors.CheckViolation as exc:
            conn.rollback()
            assert exc.diag.constraint_name == self.CHECK_DE_MASCARA[("concesion", columna)]
            return True
        except psycopg.errors.DataError:
            conn.rollback()
            return True
        conn.rollback()
        return False

    def _rechaza_cuarentena(self, conn, columna: str, valor) -> bool:
        _insertar_l0_pagina(conn)
        fila = {
            "fuente": "bdns",
            "endpoint": "concesiones/busqueda",
            "ventana": VENTANA,
            "page_size": 200,
            "pagina": 0,
            "fetched_at": FETCHED_AT,
            "posicion": 0,
            "id_origen": 1,
            "invariante": "instrumento_desconocido",
            "detalle": "d",
            "parcial": None,
            "parser_version": "p",
        }
        fila[columna] = valor
        marcas = ", ".join(f"%({c})s" for c in fila)
        try:
            conn.execute(
                f"INSERT INTO cuarentena ({', '.join(fila)}) VALUES ({marcas})", fila
            )
        except psycopg.errors.CheckViolation as exc:
            conn.rollback()
            assert exc.diag.constraint_name == self.CHECK_DE_MASCARA[("cuarentena", columna)]
            return True
        except psycopg.errors.DataError:
            conn.rollback()
            return True
        conn.rollback()
        return False

    @pytest.mark.parametrize("valor", VALORES)
    @pytest.mark.parametrize("columna", ["beneficiario_raw", "nif_beneficiario"])
    def test_concesion_el_espejo_y_la_base_dicen_lo_mismo(self, conn, columna, valor):
        assert concesiones_versionadas._texto_sucio(valor) == self._rechaza_concesion(conn, columna, valor)

    @pytest.mark.parametrize("valor", VALORES)
    def test_cuarentena_detalle_el_espejo_y_la_base_dicen_lo_mismo(self, conn, valor):
        assert concesiones_versionadas._texto_sucio(valor) == self._rechaza_cuarentena(
            conn, "detalle", valor
        )

    @pytest.mark.parametrize("valor", VALORES)
    def test_cuarentena_parcial_el_espejo_y_la_base_dicen_lo_mismo(self, conn, valor):
        """La que habría encontrado NUEVO-1: con la versión anterior de
        `_sanear_para_cuarentena`, `json.dumps` escapaba el `NUL` y el
        predicado decía "limpio" mientras la base devolvía
        `UntranslatableCharacter`."""
        parcial = {"instrumento": valor}
        assert concesiones_versionadas._texto_sucio(parcial) == self._rechaza_cuarentena(
            conn, "parcial", Jsonb(parcial)
        )

    @pytest.mark.parametrize("valor", VALORES)
    def test_el_espejo_separa_persona_fisica_de_rechazo(self, conn, valor):
        """Y, de los que la base rechaza, cuáles son de verdad el patrón
        de enmascarado: los que empiezan por asterisco tras `strip()`."""
        (concesion,) = _parsear(_organizaciones(1))
        fila = concesion._replace(beneficiario_raw=valor)

        if valor.strip().startswith("*"):
            with pytest.raises(PersonaFisicaEnL1):
                concesiones_versionadas._revisar_escribible(fila)
            return

        rechazo = concesiones_versionadas._revisar_escribible(fila)
        if concesiones_versionadas._texto_sucio(valor):
            assert rechazo is not None
            assert rechazo.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        else:
            assert rechazo is None


@pytest.mark.db
class TestCuarentenaConTextoQueLaTablaRechaza:
    """Revisión, C-1 (b). El `detalle` que el parser construye para
    `instrumento_desconocido` es `f"instrumento={instrumento_raw!r}"` e
    incrusta el texto crudo de la fuente; si ese texto lleva un asterisco,
    `cuarentena_detalle_no_enmascarado` rechaza la fila.

    Y aquí no hay "un camino de cuarentena detrás": la fila de cuarentena
    **es** el último recurso, así que perderla deja el registro sin
    ninguna constancia y el día improyectable. La fila se escribe con el
    detalle redactado."""

    DETALLE_SUCIO = "instrumento='SUBVENCION * RARA QUE NO EMPAREJA'"

    def test_un_detalle_con_asterisco_se_redacta_y_la_fila_se_escribe(self, conn):
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, detalle=self.DETALLE_SUCIO) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert "*" not in fila.detalle
        assert "SUBVENCION" not in fila.detalle
        assert "redactado" in fila.detalle
        # Y remite a L0, que es donde sigue el texto original.
        assert "L0" in fila.detalle
        assert VENTANA in fila.detalle

    def test_un_parcial_con_asterisco_se_redacta_a_null(self, conn):
        _insertar_l0_pagina(conn)

        assert (
            _cuarentenar(conn, parcial={"instrumento": "SUBVENCION * RARA"}) == CUARENTENA_INSERTADA
        )
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial is None
        assert "redactado" in fila.detalle

    def test_un_nul_en_el_detalle_tambien_se_redacta(self, conn):
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, detalle="instrumento='A\x00B'") == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert "\x00" not in fila.detalle
        assert "redactado" in fila.detalle

    def test_un_nul_dentro_de_parcial_tambien_se_redacta(self, conn):
        """Re-revisión ronda 2, NUEVO-1: **la cuarta casilla del 2x2**
        {detalle, parcial} x {máscara, NUL}, y la única que faltaba.

        La versión anterior miraba `json.dumps(parcial)`, y `json.dumps`
        **escapa** el NUL como una secuencia de seis caracteres -- con
        `ensure_ascii=False` igual que sin él, porque JSON obliga a
        escapar los caracteres de control --, así que `_NUL in texto` era
        siempre falso. La fila llegaba a `jsonb` y Postgres la rechazaba
        con `UntranslatableCharacter`, que es `DataError`: ni
        `IntegrityError` (no pasaba por `_traducir`) ni `ErrorIngesta` (se
        llevaba la corrida). Era N-2 otra vez, por la otra columna de la
        misma función, en la ronda que lo cerró."""
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, parcial={"instrumento": "A\x00B"}) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial is None
        assert "redactado" in fila.detalle

    def test_un_nul_anidado_dentro_de_parcial_tambien(self, conn):
        """`_texto_sucio` recorre la estructura, no la superficie."""
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, parcial={"a": {"b": ["X\x00Y"]}}) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial is None

    def test_un_asterisco_anidado_dentro_de_parcial_tambien(self, conn):
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, parcial={"a": {"b": ["X * Y"]}}) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial is None

    def test_una_clave_sucia_de_parcial_tambien(self, conn):
        """Las claves de un `jsonb` son texto igual que los valores, y
        `cuarentena_parcial_no_enmascarado` mira el `::text` entero."""
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, parcial={"instru*mento": "limpio"}) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial is None

    def test_un_detalle_limpio_no_se_toca(self, conn):
        _insertar_l0_pagina(conn)
        limpio = "instrumento='SUBVENCION RARA QUE NO EMPAREJA'"

        _cuarentenar(conn, detalle=limpio)
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.detalle == limpio

    def test_un_parcial_limpio_no_se_toca(self, conn):
        _insertar_l0_pagina(conn)

        _cuarentenar(conn, parcial={"instrumento": "SUBVENCION RARA"})
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial == {"instrumento": "SUBVENCION RARA"}


@pytest.mark.db
class TestIdRepetidoEnElLote:
    """Extensión sobre el brief. **Es una guarda de diagnóstico, no de
    seguridad**, porque medirlo cambió la justificación: quitando la
    guarda, el `id` repetido se rechaza igual (lo para
    `concesion_id_actual_idx`, cero filas escritas), pero el mensaje culpa
    al parser y al esquema en vez de decir que la ventana trajo el mismo
    registro dos veces. Que el índice rechaza dos vigentes del mismo `id`
    lo prueba `test_concesiones_versionadas_esquema.py::TestConcesionIndiceUnicoParcial`.
    Ver el comentario de la guarda para el detalle y para lo que en esto es
    inferencia y no medición."""

    def test_el_mismo_id_dos_veces_lanza_nombrando_el_id_repetido(self, conn):
        """La afirmación es sobre el DIAGNÓSTICO: que el mensaje diga
        "repetidos" y nombre el `id`. Un test que sólo comprobara
        `pytest.raises(FilaIncoherente)` pasaría también sin la guarda --
        medido -- y no probaría nada de lo que esta guarda aporta."""
        (concesion,) = _parsear(_organizaciones(1))
        otra = concesion._replace(convocatoria="OTRA COSA")

        with pytest.raises(IdRepetido) as excinfo:
            _guardar(conn, [concesion, otra])
        conn.commit()  # sin rollback: revisión, N-1

        assert "repetidos" in str(excinfo.value)
        assert str(concesion.id) in str(excinfo.value)
        assert _filas(conn) == []

    def test_el_mismo_id_repetido_sobre_una_version_ya_vigente_tampoco_pasa(
        self, conn
    ):
        """El otro orden: el `id` ya existe en L1 y el lote lo trae dos
        veces. Sin guarda, los dos ejemplares se clasifican contra el
        mismo `SELECT` inicial, los dos cierran la misma versión y los dos
        se insertan."""
        (concesion,) = _parsear(_organizaciones(1))
        _guardar(conn, [concesion])
        conn.commit()

        movida = _rehashear_fila(concesion._replace(nivel2="Y"))
        with pytest.raises(IdRepetido) as excinfo:
            _guardar(conn, [movida, movida])
        conn.commit()  # sin rollback: revisión, N-1

        assert "repetidos" in str(excinfo.value)
        assert len(_filas(conn)) == 1
        assert _filas(conn)[0]["valid_to"] is None


@pytest.mark.db
class TestElOrdenDeLasGuardasDeLote:
    """`storage/05-versionado.md`, «The guards of `guardar_concesiones`»,
    dice que `VentanaAjena`,
    `IdRepetido` y el espejo de `_revisar_escribible` se comprueban **en ese
    orden**, y hasta aquí ningún test lo sostenía: cada guarda se probaba
    sola, con un lote que sólo disparaba a ella. Un lote que dispare dos a
    la vez es lo único que puede decir cuál gana, y es lo que un reparto de
    las guardas en funciones separadas puede reordenar sin que nada se
    ponga rojo.

    **Mutación obligatoria**: intercambiar dos guardas -> el test que las
    enfrenta, en rojo.

    Son tres parejas adyacentes y hacen falta las tres: la revisión de
    2026-09-17 señaló que las dos primeras estaban y la tercera --el espejo
    contra `source_url`-- no, así que ese intercambio concreto seguía siendo
    invisible."""

    def test_una_ajena_se_diagnostica_antes_que_un_id_repetido(self, conn):
        (propia, otra) = _parsear(_organizaciones(2))
        ajeno = _organizaciones(1)
        ajeno[0]["id"] = 999_000_004
        ajeno[0]["fechaConcesion"] = OTRA_VENTANA
        (ajena,) = _parsear(ajeno)

        with pytest.raises(VentanaAjena):
            _guardar(conn, [propia, ajena, otra, otra])
        conn.commit()  # sin rollback: revisión, N-1

        assert _filas(conn) == []

    def test_un_id_repetido_se_diagnostica_antes_que_el_espejo(self, conn):
        """Las dos copias llevan además la máscara inicial, que en el
        espejo es `PersonaFisicaEnL1`: es la única fila que el espejo no
        aparta sino que **lanza**, y por eso la única que puede decir qué
        guarda corrió primero (un asterisco no inicial da un `Rechazo` que
        no aborta, y `IdRepetido` saltaría igual después). Gana la guarda
        de lote, como documenta `storage/05-versionado.md`, «The guards of
        `guardar_concesiones`»; ninguna de las dos persiste
        nada, así que la Global Constraint 1 queda igual de sostenida."""
        (concesion,) = _parsear(_organizaciones(1))
        enmascarada = concesion._replace(beneficiario_raw=PERSONA_ENMASCARADA)
        recolector = Recolector()

        with pytest.raises(IdRepetido):
            _guardar(conn, [enmascarada, enmascarada], cuarentenar=recolector)
        conn.commit()  # sin rollback: revisión, N-1

        assert recolector.recibidos == []
        assert _filas(conn) == []

    def test_el_espejo_se_diagnostica_antes_que_un_source_url_que_falta(self, conn):
        """La tercera pareja, y la que menos se nota si se invierte.

        Las dos salidas rechazan el lote entero y ninguna escribe, así que
        la Global Constraint 1 aguanta en los dos órdenes. Lo que cambia es
        el diagnóstico: con el espejo detrás, un lote que trae una persona
        física **y** un `source_url` que falta vuelve como `ValueError` --un
        error de uso de la API interna-- en vez de como `PersonaFisicaEnL1`,
        que es el invariante más duro del proyecto. Degradar en silencio la
        etiqueta del peor hallazgo es justo lo que esta clase existe para
        impedir."""
        (concesion,) = _parsear(_organizaciones(1))
        enmascarada = concesion._replace(beneficiario_raw=PERSONA_ENMASCARADA)

        with pytest.raises(PersonaFisicaEnL1):
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=[enmascarada],
                procedencia_por_id={},  # el otro defecto del mismo lote
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        conn.commit()  # sin rollback: revisión, N-1

        assert _filas(conn) == []


@pytest.mark.db
class TestUsoDeLaApi:
    """Errores de uso de la API interna: `ValueError`, fuera de
    `ErrorIngesta` -- no son algo de lo que informar, son algo que
    arreglar (docstring de `ErrorIngesta`)."""

    def test_autocommit_true_se_rechaza(self, conn):
        conn.commit()
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                _guardar(conn, _parsear(_organizaciones(1)))
        finally:
            conn.autocommit = False

    def test_un_source_url_que_falta_se_rechaza_antes_de_escribir(self, conn):
        concesiones = _parsear(_organizaciones(3))
        with pytest.raises(ValueError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                procedencia_por_id={
                    concesiones[0].id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0),
                    concesiones[1].id: ProcedenciaL0("", INSTANTE_L0),
                },
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        conn.rollback()

        assert str(concesiones[1].id) in str(excinfo.value)
        assert _filas(conn) == []


# --- la vista de vigentes ----------------------------------------------------


@pytest.mark.db
class TestVigentes:
    def test_devuelve_una_fila_por_registro_con_todas_sus_columnas(self, conn):
        registros = _organizaciones(3)
        _guardar(conn, _parsear(registros))
        conn.commit()

        filas = vigentes(conn, ventana=VENTANA)

        assert len(filas) == 3
        assert set(filas[0]) == set(concesiones_versionadas.COLUMNAS_VERSION)
        assert all(f["valid_to"] is None for f in filas)
        assert all(f["source_url"] == SOURCE_URL for f in filas)
        assert all(f["parser_version"] == PARSER_VERSION for f in filas)

    def test_columnas_version_es_exactamente_la_tabla(self, conn):
        """`COLUMNAS_VERSION` se deriva de `Concesion._fields` más las
        columnas de linaje. Si la migración y el `NamedTuple` divergieran,
        el INSERT de este módulo nombraría columnas que no existen o
        dejaría fuera columnas que sí -- aquí se ata contra el catálogo de
        la base, no contra el texto de la migración."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = to_regclass('concesion') AND attnum > 0 "
                "AND NOT attisdropped"
            )
            columnas = {fila[0] for fila in cur.fetchall()}

        assert set(concesiones_versionadas.COLUMNAS_VERSION) == columnas

    def test_una_ventana_sin_nada_devuelve_la_lista_vacia(self, conn):
        assert vigentes(conn, ventana=VENTANA) == []

    def test_tras_una_correccion_solo_se_ve_la_version_nueva(self, conn):
        registros = _organizaciones(2)
        _guardar(conn, _parsear(registros))
        conn.commit()
        corregidos = _organizaciones(2)
        corregidos[0]["importe"] = 3.0
        corregidos[0]["ayudaEquivalente"] = 3.0
        _guardar(conn, _parsear(corregidos))
        conn.commit()

        filas = {f["id"]: f for f in vigentes(conn, ventana=VENTANA)}

        assert len(filas) == 2
        assert filas[registros[0]["id"]]["importe"] == Decimal("3.0")


@pytest.mark.db
class TestContarVigentes:
    """`contar_vigentes`: lo que la aceptación de una persona usa como cota
    (diseño B6 §2.3), sin traer las filas."""

    def test_una_ventana_sin_nada_cuenta_cero(self, conn):
        assert concesiones_versionadas.contar_vigentes(conn, ventana=VENTANA) == 0

    def test_cuenta_las_vigentes_de_su_ventana_y_no_las_de_otra(self, conn):
        _guardar(conn, _parsear(_organizaciones(3)))
        de_otro_dia = _organizaciones(2)
        for posicion, r in enumerate(de_otro_dia):
            r["id"] = 999_000_001 + posicion
            r["fechaConcesion"] = OTRA_VENTANA
        _guardar(conn, _parsear(de_otro_dia), ventana=OTRA_VENTANA)
        conn.commit()

        assert concesiones_versionadas.contar_vigentes(conn, ventana=VENTANA) == 3
        assert concesiones_versionadas.contar_vigentes(conn, ventana=OTRA_VENTANA) == 2

    def test_una_version_cerrada_no_cuenta_y_agrega_la_nueva_una_sola_vez(self, conn):
        registros = _organizaciones(2)
        _guardar(conn, _parsear(registros))
        conn.commit()
        corregidos = _organizaciones(2)
        corregidos[0]["importe"] = 3.0
        corregidos[0]["ayudaEquivalente"] = 3.0
        _guardar(conn, _parsear(corregidos))
        conn.commit()

        assert concesiones_versionadas.contar_vigentes(conn, ventana=VENTANA) == 2
        assert concesiones_versionadas.contar_vigentes(conn, ventana=VENTANA) == len(
            vigentes(conn, ventana=VENTANA)
        )


# --- cuarentena --------------------------------------------------------------


def _insertar_l0_pagina(conn, *, pagina: int = 0, page_size: int = 200) -> None:
    """La página de L0 a la que apuntan las filas de cuarentena de estos
    tests. `cuarentena_l0_paginas_fk` la exige."""
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size, pagina, "
        "total_elements, fetched_at, contenido, content_hash, registros, "
        "registros_descartados, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, %s, %s, 1, %s, '[]', %s, "
        "1, 0, %s, 'concesiones_l0/1') "
        "ON CONFLICT ON CONSTRAINT l0_paginas_grano DO NOTHING",
        (VENTANA, page_size, pagina, FETCHED_AT, "c" * 64, SOURCE_URL),
    )


def _cuarentenar(conn, **overrides) -> str:
    # `dict[str, Any]`: los valores van tal cual a `poner_en_cuarentena`,
    # mezclados con `overrides`, que a propósito admite cualquier campo.
    argumentos: dict[str, Any] = {
        "fuente": "bdns",
        "endpoint": "concesiones/busqueda",
        "ventana": VENTANA,
        "page_size": 200,
        "pagina": 0,
        "fetched_at": FETCHED_AT,
        "posicion": 0,
        "id_origen": 156987168,
        "invariante": "instrumento_desconocido",
        "detalle": "instrumento='UN TEXTO QUE NO EMPAREJA'",
        "parcial": None,
        "parser_version": PARSER_VERSION,
    }
    argumentos.update(overrides)
    return poner_en_cuarentena(conn, **argumentos)


@pytest.mark.db
class TestCuarentena:
    def test_la_primera_vez_inserta_y_devuelve_true(self, conn):
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn) == CUARENTENA_INSERTADA
        conn.commit()

        pendientes = cuarentena_pendiente(conn)
        assert len(pendientes) == 1
        assert pendientes[0].invariante == "instrumento_desconocido"
        assert pendientes[0].id_origen == 156987168
        assert pendientes[0].resuelta_en is None

    def test_reproyectar_con_el_mismo_parser_no_duplica_y_devuelve_false(self, conn):
        _insertar_l0_pagina(conn)
        _cuarentenar(conn)
        conn.commit()

        assert (
            _cuarentenar(conn, detalle="otro detalle, misma observacion")
            == CUARENTENA_REPLAY
        )
        conn.commit()

        assert len(cuarentena_pendiente(conn)) == 1

    def test_con_otro_parser_si_anade_una_fila(self, conn):
        _insertar_l0_pagina(conn)
        _cuarentenar(conn, parser_version="concesiones_l1/1")
        conn.commit()

        assert _cuarentenar(conn, parser_version="concesiones_l1/2") == CUARENTENA_INSERTADA
        conn.commit()

        assert len(cuarentena_pendiente(conn)) == 2

    def test_parcial_viaja_como_jsonb(self, conn):
        _insertar_l0_pagina(conn)
        _cuarentenar(conn, parcial={"instrumento": "texto libre sin emparejar"})
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial == {"instrumento": "texto libre sin emparejar"}

    def test_filtra_por_ventana(self, conn):
        _insertar_l0_pagina(conn)
        _cuarentenar(conn)
        conn.commit()

        assert len(cuarentena_pendiente(conn, ventana=VENTANA)) == 1
        assert cuarentena_pendiente(conn, ventana=OTRA_VENTANA) == []

    def test_sin_su_pagina_de_l0_es_una_fila_incoherente(self, conn):
        """La FK de seis columnas contra `l0_paginas_grano`: una fila de
        cuarentena que apunte a una página que no existe sería un puntero
        colgante, y el registro crudo que esta tabla renuncia a copiar
        sería irrecuperable."""
        with pytest.raises(FilaIncoherente) as excinfo:
            _cuarentenar(conn)
        conn.rollback()

        assert "cuarentena_l0_paginas_fk" in str(excinfo.value)

    def test_un_invariante_fuera_del_conjunto_cerrado_es_una_fila_incoherente(
        self, conn
    ):
        _insertar_l0_pagina(conn)
        with pytest.raises(FilaIncoherente) as excinfo:
            _cuarentenar(conn, invariante="persona_fisica")
        conn.rollback()

        assert "cuarentena_invariante_valido" in str(excinfo.value)


@pytest.mark.db
class TestUnaFilaResueltaQueSeVuelveARomper:
    """Revisión de rama completa, Critical 2, del lado del almacén.
    `cuarentena_grano` no incluye `resuelta_en`, así que una rotura nueva
    sobre una fila ya resuelta colisiona con ella. Con `DO NOTHING` eso
    era una fila que desaparecía; ahora la fila **se reabre** y el
    desenlace lo dice. El grano está en `0007`, ya fusionada: el arreglo
    tiene que caber aquí."""

    def test_la_fila_se_reabre_y_el_desenlace_lo_dice(self, conn):
        _insertar_l0_pagina(conn)
        assert _cuarentenar(conn) == CUARENTENA_INSERTADA
        (fila,) = cuarentena_pendiente(conn)
        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()
        assert cuarentena_pendiente(conn) == []

        assert _cuarentenar(conn, detalle="se ha roto otra vez") == CUARENTENA_REABIERTA
        conn.commit()

        pendientes = cuarentena_pendiente(conn)
        assert len(pendientes) == 1
        assert pendientes[0].id == fila.id, "es la misma fila: el grano no admite otra"
        assert pendientes[0].detalle.startswith("se ha roto otra vez")

    def test_el_detalle_conserva_cuando_estuvo_resuelta(self, conn):
        _insertar_l0_pagina(conn)
        _cuarentenar(conn)
        (fila,) = cuarentena_pendiente(conn)
        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT resuelta_en FROM cuarentena WHERE id = %s", (fila.id,))
            (resuelta_en,) = cur.fetchone()

        _cuarentenar(conn, detalle="se ha roto otra vez")
        conn.commit()

        (reabierta,) = cuarentena_pendiente(conn)
        assert "reabierta" in reabierta.detalle
        assert str(resuelta_en.year) in reabierta.detalle
        assert str(resuelta_en.day) in reabierta.detalle
        # Y `detectada_en` NO se mueve: una fila es una fila, y eso es lo
        # que promete `storage/05-versionado.md`, «What `poner_en_cuarentena`
        # records», en vez de fingir que sí.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT detectada_en FROM cuarentena WHERE id = %s", (fila.id,)
            )
            (detectada_en,) = cur.fetchone()
        assert detectada_en <= resuelta_en

    def test_reabrir_dos_veces_no_acumula_notas_en_el_detalle(self, conn):
        """La nota se cuelga del `detalle` de HOY, no del que hubiera: si
        se colgara del anterior, una fila que se rompe y se arregla cada
        semana acabaría con un `detalle` que crece sin fin."""
        _insertar_l0_pagina(conn)
        _cuarentenar(conn)
        (fila,) = cuarentena_pendiente(conn)
        for _ in range(2):
            marcar_resuelta(conn, id_cuarentena=fila.id)
            conn.commit()
            _cuarentenar(conn, detalle="se ha roto otra vez")
            conn.commit()

        (reabierta,) = cuarentena_pendiente(conn)
        assert reabierta.detalle.count("reabierta") == 1

    def test_un_replay_sobre_una_fila_pendiente_no_escribe_nada(self, conn, monkeypatch):
        """Revisión de rama completa, Important 4, en su origen: el
        replay ni emite sentencia de escritura ni consume un valor de
        `cuarentena_id_seq`. Antes emitía un `INSERT ... ON CONFLICT DO
        NOTHING` que quemaba uno en cada pasada."""
        _insertar_l0_pagina(conn)
        _cuarentenar(conn)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT last_value FROM cuarentena_id_seq")
            (antes,) = cur.fetchone()

        espia = EspiaSQL(monkeypatch)
        _cuarentenar(conn)
        conn.commit()

        assert espia.escrituras() == []
        with conn.cursor() as cur:
            cur.execute("SELECT last_value FROM cuarentena_id_seq")
            (despues,) = cur.fetchone()
        assert despues == antes


@pytest.mark.db
class TestMarcarResuelta:
    def test_marca_la_fila_y_deja_de_estar_pendiente(self, conn):
        _insertar_l0_pagina(conn)
        _cuarentenar(conn)
        conn.commit()
        (fila,) = cuarentena_pendiente(conn)

        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()

        assert cuarentena_pendiente(conn) == []
        with conn.cursor() as cur:
            cur.execute(
                "SELECT resuelta_en, detectada_en FROM cuarentena WHERE id = %s",
                (fila.id,),
            )
            resuelta_en, detectada_en = cur.fetchone()
        assert resuelta_en is not None
        assert resuelta_en >= detectada_en

    def test_volver_a_marcarla_no_mueve_la_marca(self, conn):
        """Reprocesar dos veces no puede reescribir cuándo se resolvió:
        el mismo criterio que el camino `sin_cambios`."""
        _insertar_l0_pagina(conn)
        _cuarentenar(conn)
        conn.commit()
        (fila,) = cuarentena_pendiente(conn)
        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT resuelta_en FROM cuarentena WHERE id = %s", (fila.id,))
            (antes,) = cur.fetchone()

        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT resuelta_en FROM cuarentena WHERE id = %s", (fila.id,))
            (despues,) = cur.fetchone()
        assert despues == antes

    def test_un_id_que_no_existe_es_un_error_de_uso(self, conn):
        with pytest.raises(ValueError):
            marcar_resuelta(conn, id_cuarentena=424242)
        conn.rollback()


@pytest.mark.db
class TestMarcarSustituida:
    """B3 (diseño `2026-10-15-revision-correcciones-design.md`, DR-3): una
    fila que una proyección posterior de su ventana ha vuelto a juzgar desde
    otra observación de L0, o con otro parser, se cierra -- pero no como
    admitida. `resuelta_en` se pone igual que en `marcar_resuelta`, y el
    `detalle` se queda con la nota que lo distingue, como ya hace una fila
    reabierta."""

    def _una_pendiente(self, conn):
        _insertar_l0_pagina(conn)
        _cuarentenar(conn)
        conn.commit()
        (fila,) = cuarentena_pendiente(conn)
        return fila

    def _leer(self, conn, id_cuarentena: int):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT resuelta_en, detectada_en, detalle FROM cuarentena WHERE id = %s",
                (id_cuarentena,),
            )
            return cur.fetchone()

    def test_cierra_la_fila_y_le_cuelga_la_nota(self, conn):
        fila = self._una_pendiente(conn)

        concesiones_versionadas.marcar_sustituida(conn, id_cuarentena=fila.id)
        conn.commit()

        assert cuarentena_pendiente(conn) == []
        resuelta_en, detectada_en, detalle = self._leer(conn, fila.id)
        assert resuelta_en is not None and resuelta_en >= detectada_en
        # El detalle de antes, entero, y la nota detrás: lo que se supo del
        # registro no se pierde por cerrarlo.
        assert detalle == fila.detalle + concesiones_versionadas.NOTA_SUSTITUIDA

    def test_la_nota_dice_que_no_se_admitio_y_la_tabla_la_acepta(self):
        # `cuarentena_detalle_no_enmascarado` rechaza un `*`, y Postgres no
        # guarda un NUL en `text`: la nota no puede llevar ninguno de los dos,
        # o cerrar la fila tiraría la ventana entera.
        nota = concesiones_versionadas.NOTA_SUSTITUIDA
        assert mascara.MASCARA not in nota
        assert "\x00" not in nota
        assert "sustituida" in nota and "no se admiti" in nota

    def test_una_fila_ya_resuelta_no_se_toca(self, conn, monkeypatch):
        """Ni `resuelta_en` ni el `detalle` se mueven, y no sale ninguna
        escritura: una fila admitida no pasa a sustituida por una segunda
        marca, y cerrar dos veces no reescribe cuándo se cerró."""
        fila = self._una_pendiente(conn)
        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()
        antes = self._leer(conn, fila.id)

        espia = EspiaSQL(monkeypatch)
        concesiones_versionadas.marcar_sustituida(conn, id_cuarentena=fila.id)
        conn.commit()

        assert espia.escrituras() == []
        assert self._leer(conn, fila.id) == antes

    def test_un_id_que_no_existe_es_un_error_de_uso(self, conn):
        with pytest.raises(ValueError):
            concesiones_versionadas.marcar_sustituida(conn, id_cuarentena=424242)
        conn.rollback()

    def test_sin_transaccion_no_escribe(self, conn):
        fila = self._una_pendiente(conn)
        conn.rollback()  # la lectura de arriba dejó una transacción abierta
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                concesiones_versionadas.marcar_sustituida(conn, id_cuarentena=fila.id)
        finally:
            conn.autocommit = False
        assert [f.id for f in cuarentena_pendiente(conn)] == [fila.id]


# --- completitud contra el catálogo -----------------------------------------


@pytest.mark.db
class TestCompletitudDeLosRangosEnteros:
    """Ronda 3. `_RANGOS_ENTEROS` era, hasta esta ronda, **una lista de
    columnas conocidas que se creía completa**: los límites estaban
    comprobados contra la base valor a valor, pero nada ataba que la lista
    de columnas enteras fuese la lista de columnas enteras. Si alguien
    añadía una columna `integer`, el espejo no la cubría, sólo la recogía
    el fondo de red, y el diagnóstico se perdía sin que nada avisara. Es la
    misma forma de defecto que esta unidad lleva quince instancias
    persiguiendo, aplicada a los tipos en vez de a las restricciones.

    La verdad está en el catálogo, así que se le pregunta: qué columnas de
    `concesion` y `cuarentena` son de verdad enteras, y con qué ancho. (La
    comprobación valor a valor contra la base, en `TestEnterosQueNoCabenEnSuColumna`,
    se podó el 2026-10-13: cada mutación de un rango o del tipo de una columna
    que veía la pone roja también `test_cada_rango_coincide_con_el_ancho_de_su_tipo`.)

    **Las dos columnas `GENERATED ALWAYS AS IDENTITY` quedan fuera, y no
    por una lista de nombres escrita a mano**: se excluyen preguntando al
    propio catálogo (`attidentity <> ''`). Las genera Postgres, este
    módulo nunca las escribe y no hay ningún valor nuestro que comprobar.
    Si mañana una de ellas dejara de ser identity, este test la exigiría
    en `_RANGOS_ENTEROS`."""

    #: El ancho de cada tipo entero de PostgreSQL, para comparar el rango
    #: declarado contra el tipo real de la columna. `int2` no lo usa
    #: ninguna columna hoy y está porque el tipo existe: si alguien
    #: declarase un `smallint`, el test tiene que poder juzgarlo en vez de
    #: reventar con un `KeyError` que no dice nada.
    _ANCHOS = {
        "int2": (-(2**15), 2**15 - 1),
        "int4": (-(2**31), 2**31 - 1),
        "int8": (-(2**63), 2**63 - 1),
    }

    def _columnas_enteras(self, conn) -> dict[tuple[str, str], str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT cl.relname, a.attname, t.typname "
                "FROM pg_attribute a "
                "JOIN pg_class cl ON cl.oid = a.attrelid "
                "JOIN pg_type t ON t.oid = a.atttypid "
                "WHERE cl.relname = ANY(%s) "
                "AND a.attnum > 0 AND NOT a.attisdropped "
                "AND t.typname = ANY(%s) "
                # Las identity las genera Postgres: este módulo no escribe
                # ningún valor suyo que pudiera no caber. Las generadas
                # (`retraso_publicacion`, `0017`), por lo mismo.
                "AND a.attidentity = '' AND a.attgenerated = ''",
                (["concesion", "cuarentena"], list(self._ANCHOS)),
            )
            return {(tabla, columna): tipo for tabla, columna, tipo in cur.fetchall()}

    def test_rangos_enteros_cubre_exactamente_las_columnas_enteras(self, conn):
        catalogo = self._columnas_enteras(conn)

        assert set(concesiones_versionadas._RANGOS_ENTEROS) == set(catalogo), (
            "columnas enteras sin rango declarado: "
            f"{sorted(set(catalogo) - set(concesiones_versionadas._RANGOS_ENTEROS))}; "
            "rangos declarados que ya no son columnas enteras: "
            f"{sorted(set(concesiones_versionadas._RANGOS_ENTEROS) - set(catalogo))}"
        )

    def test_cada_rango_coincide_con_el_ancho_de_su_tipo(self, conn):
        """No basta con que la columna esté en la lista: el rango tiene que
        ser el de su tipo. Un `integer` declarado aquí como `bigint` haría
        que el espejo diera por escribible un valor que la columna
        rechaza, y el diagnóstico se perdería igual -- sólo que en un caso
        más difícil de ver."""
        for clave, tipo in self._columnas_enteras(conn).items():
            assert concesiones_versionadas._RANGOS_ENTEROS[clave] == self._ANCHOS[tipo], (clave, tipo)


@pytest.mark.db
class TestEnterosDeCuarentenaQueNoCaben:
    """La otra mitad de la ronda 3: si `_RANGOS_ENTEROS` nombra las cuatro
    columnas enteras de `cuarentena`, algo tiene que usarlas -- una lista
    con entradas que ningún camino de código consulta es la misma lista
    que se satisface a sí misma, por el otro lado.

    Y son dos casos distintos, tratados distinto a propósito."""

    def test_una_coordenada_que_no_cabe_es_un_bug_nuestro(self, conn):
        """`page_size`, `pagina` y `posicion` salen de una página de L0,
        donde ya son `integer`: uno fuera de rango sólo puede venir de un
        fallo de este lado."""
        _insertar_l0_pagina(conn)
        with pytest.raises(FilaIncoherente) as excinfo:
            _cuarentenar(conn, posicion=2**31)
        conn.rollback()

        assert "posicion" in str(excinfo.value)
        assert "bug nuestro" in str(excinfo.value)

    # La tercera, `posicion`, es la del test de arriba.
    @pytest.mark.parametrize("campo", ["page_size", "pagina"])
    def test_las_tres_coordenadas(self, conn, campo):
        _insertar_l0_pagina(conn)
        with pytest.raises(FilaIncoherente):
            _cuarentenar(conn, **{campo: 2**31})
        conn.rollback()

    def test_un_id_origen_que_no_cabe_no_tira_la_fila(self, conn):
        """`id_origen` viene del registro de la fuente y la columna es
        nullable. Detrás de una fila de cuarentena no hay nada, así que
        perderla por el `id` sería perder el registro entero: se escribe
        con `id_origen = NULL` y el motivo en el `detalle`."""
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, id_origen=2**63) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.id_origen is None
        assert "id_origen omitido" in fila.detalle
        assert "recuperable desde L0" in fila.detalle

    def test_un_id_origen_en_el_limite_se_escribe(self, conn):
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, id_origen=2**63 - 1) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.id_origen == 2**63 - 1

    def test_un_id_origen_nulo_sigue_siendo_legitimo(self, conn):
        """`None` es el valor que el parser pone cuando no pudo leer el
        `id` antes de rendirse: no es un desbordamiento y no lleva nota."""
        _insertar_l0_pagina(conn)

        assert _cuarentenar(conn, id_origen=None) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.id_origen is None
        assert "omitido" not in fila.detalle


@pytest.mark.db
class TestCompletitudClasificacion:
    """El test que el brief pide: **toda** restricción de `concesion` y de
    `cuarentena` está clasificada en uno de los dos conjuntos.

    El recurso era el de `TestCompletitudRestricciones` en
    `tests/db/test_concesiones_versionadas_esquema.py`, que se podó el
    2026-10-13 porque sus listas a mano repetían lo que esta clase exige
    contra el catálogo, en los dos sentidos: la versión ya ampliada --
    `pg_constraint` con los cinco `contype` **más** los índices
    sueltos de `pg_index`/`pg_class`. La versión vieja de
    `test_conteos.py` filtraba por `contype = 'c'` y dejaba escapar UNIQUE,
    FOREIGN KEY, PRIMARY KEY e índices sueltos, y en estas dos tablas eso
    serían `cuarentena_grano`, `cuarentena_l0_paginas_fk`, las dos primary
    key y `concesion_id_actual_idx` -- el índice que sostiene "una sola
    versión vigente por id", o sea la pieza central de este módulo.

    `NOT NULL` queda fuera de esta red **y se dice por qué**: no tiene
    nombre de restricción (vive en `pg_attribute.attnotnull`), así que una
    `NotNullViolation` no trae `constraint_name` por el que clasificarla y
    sube siempre en crudo -- comprobado en
    `TestFilaIncoherente::test_un_not_null_sube_en_crudo`. Las columnas
    `NOT NULL` de estas dos tablas sí están atadas, en
    `tests/db/test_concesiones_versionadas_esquema.py::TestColumnasNotNull`."""

    _TIPOS = ["c", "u", "f", "p", "x"]

    def _restricciones_e_indices_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = to_regclass(%s) AND contype = ANY(%s)",
                (tabla, self._TIPOS),
            )
            restricciones = {fila[0] for fila in cur.fetchall()}
            cur.execute(
                "SELECT c.relname FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE i.indrelid = to_regclass(%s)",
                (tabla,),
            )
            indices = {fila[0] for fila in cur.fetchall()}
        return restricciones | indices

    def test_toda_restriccion_de_las_dos_tablas_esta_clasificada(self, conn):
        catalogo = self._restricciones_e_indices_de(
            conn, "concesion"
        ) | self._restricciones_e_indices_de(conn, "cuarentena")

        clasificadas = (
            concesiones_versionadas.RESTRICCIONES_DE_LA_FUENTE
            | concesiones_versionadas.RESTRICCIONES_DE_ESTE_CODIGO
            | concesiones_versionadas.INDICES_QUE_NO_RESTRINGEN
        )

        assert catalogo - clasificadas == set()
        assert clasificadas - catalogo == set()

    def test_los_tres_conjuntos_son_disjuntos(self):
        # El tercero lo añade la unidad 6 (O6-1) junto con el índice sobre
        # `fecha_concesion`: un índice no único no puede violarse, así que
        # decir de él que "sólo puede saltar por un fallo de este código"
        # sería afirmar algo que no puede pasar. Ver su comentario en `l1`.
        assert (
            concesiones_versionadas.RESTRICCIONES_DE_LA_FUENTE & concesiones_versionadas.RESTRICCIONES_DE_ESTE_CODIGO == frozenset()
        )
        assert (
            concesiones_versionadas.RESTRICCIONES_DE_LA_FUENTE & concesiones_versionadas.INDICES_QUE_NO_RESTRINGEN == frozenset()
        )
        assert (
            concesiones_versionadas.RESTRICCIONES_DE_ESTE_CODIGO & concesiones_versionadas.INDICES_QUE_NO_RESTRINGEN == frozenset()
        )


@pytest.mark.db
class TestUnIdPersonaNoPositivoVaACuarentena:
    """El espejo en Python de `concesion_id_persona_positivo`, que la
    revisión de costuras de la unidad 5 añadió a `0007` (C-1).

    *(2026-10-16, E13: la revisión no la añadió. Su C-1 proponía cerrar la
    costura en `_revisar_escribible` o en `_resolver`; la CHECK de `0007` es
    decisión de la ronda de arreglo, que puso la defensa en tres sitios
    (`tests/db/test_entidades.py::TestUnIdPersonaNoPositivo`). Copia de C-1 en
    `docs/superpowers/notas-citadas/unidad-5-entidades/revision-rama-costuras.md`.)*

    **Esta clase existe porque la mutación la pidió.** Apagar la quinta
    comprobación de `_revisar_escribible` dejaba `tests/db/test_concesiones_versionadas.py` entero
    en verde: la CHECK del esquema sí estaba probada, y el espejo -- que es
    lo que convierte un aborto de ventana en una fila de cuarentena -- no lo
    vigilaba nadie. La diferencia entre los dos importa: sin el espejo, la
    `CheckViolation` llega desde la base y se lleva por delante la ventana
    entera; con él, la fila va a `cuarentena` y las otras 290 del día se
    escriben."""

    @pytest.mark.parametrize("valor", [0, -1])
    def test_no_se_escribe_y_vuelve_como_rechazo(self, conn, valor):
        (concesion,) = _parsear(_organizaciones(1))
        recolector = Recolector()
        reparto = _guardar(
            conn, [concesion._replace(id_persona=valor)], cuarentenar=recolector
        )

        assert reparto["nuevas"] == 0
        assert _filas(conn) == []
        (rechazo,) = recolector.recibidos
        assert rechazo.id == concesion.id
        assert "id_persona" in rechazo.detalle
        assert str(valor) in rechazo.detalle

    def test_una_ventana_con_una_fila_mala_escribe_las_demas(self, conn):
        """Lo que el espejo compra, y es todo el motivo de que exista: la
        anomalía es un hecho sobre esa fila, no sobre la ventana."""
        concesiones = _parsear(_organizaciones(5))
        malas = [concesiones[0]._replace(id_persona=0), *concesiones[1:]]
        recolector = Recolector()
        reparto = _guardar(conn, malas, cuarentenar=recolector)

        assert reparto["nuevas"] == 4
        assert len(recolector.recibidos) == 1
        assert len(_filas(conn)) == 4


@pytest.mark.db
class TestCausasAbiertas:
    def test_causas_abiertas_una_causa_que_vuelve_no_es_nueva(self, conn):
        _insertar_l0_pagina(conn)
        t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
        desde = datetime(2026, 6, 1, tzinfo=timezone.utc)
        t1 = datetime(2026, 7, 1, tzinfo=timezone.utc)
        dia = timedelta(days=1)
        filas = [
            ("tipo_invalido", "beneficiario", t0, t0 + dia),
            ("tipo_invalido", "beneficiario", t1, None),
            ("fecha_invalida", "importe", t1, None),
            ("fecha_invalida", "importe", t1 + timedelta(hours=1), None),
            ("tipo_invalido", "otro", t0, t0 + dia),
        ]
        for posicion, (invariante, detalle, detectada, resuelta) in enumerate(filas):
            conn.execute(
                "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size, "
                "pagina, fetched_at, posicion, invariante, detalle, parser_version, "
                "detectada_en, resuelta_en) "
                "VALUES ('bdns', 'concesiones/busqueda', %s, 200, 0, %s, %s, %s, %s, "
                "%s, %s, %s)",
                (VENTANA, FETCHED_AT, posicion, invariante, detalle,
                 PARSER_VERSION, detectada, resuelta),
            )
        conn.commit()

        assert causas_abiertas(conn, desde=desde) == [
            CausaAbierta("fecha_invalida", "importe", 2, t1, True),
            CausaAbierta("tipo_invalido", "beneficiario", 1, t0, False),
        ]
