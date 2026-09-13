"""Bindings de pytest-bdd para las puertas de aceptación de la unidad 4
("BDNS parse to L1"): una corrección deja historial de versiones, la
cuarentena se reprocesa desde L0 sin ninguna llamada de red, un lote vacío
no entierra un día que L1 ya sostiene, y el instrumento decide qué columna
de dinero es de fiar.

Ronda de arreglo de la revisión de aceptación
(`.superpowers/sdd/unidad-4-l1/revision-aceptacion.md`). La regla que
ordena estos pasos, y que es lo que la revisión encontró incumplido: **un
criterio de aceptación no se acredita con el parte del componente que se
está probando**. Donde antes se leía un contador que produce el conductor
(`resumen["admitidas"]`, `ResultadoVentana`), ahora se lee además la tabla
-- `concesion` y `cuarentena` --, que es la que puede contradecirlo.

Los `.feature` viven en tests/features/unidades/, igual que los de la
unidad 2, que es el modelo explícito de esta tanda: `Feature` en inglés,
pasos ejecutables de verdad (nada de escenarios decorativos que pasarían
igual con el código roto) y comentarios/docstrings en español.

Este módulo no depende de otro fichero de test para su propio andamiaje
-- mismo criterio que tests/test_bdd_unidad_2.py --, así que reimplementa
sus propios helpers de carga de fixtures aunque tests/test_proyeccion.py
y tests/test_l1.py ya tengan versiones equivalentes: son ficheros de test,
no una librería compartida, y una dependencia entre tandas de test podría
romper ésta por un cambio pensado sólo para la otra.

Ver PROGRESS.md §13 y .superpowers/sdd/unidad-4-l1/progress.md.
"""

import copy
import socket
from datetime import date
from pathlib import Path

import httpx
import psycopg
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

import servidor_concesiones

from boe_agent import proyeccion
from boe_agent import http as boe_http
from boe_agent.db import l0, l1, taxonomias
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import (
    INVARIANTE_INSTRUMENTO,
    Concesion,
    RegistroEnCuarentena,
    indice_de_instrumentos,
    parsear,
)

scenarios("features/unidades/unidad-4-una-correccion-deja-historial.feature")
scenarios("features/unidades/unidad-4-la-cuarentena-se-reprocesa-sin-red.feature")
scenarios("features/unidades/unidad-4-un-lote-vacio-no-entierra-un-dia.feature")
scenarios("features/unidades/unidad-4-el-instrumento-decide-el-dinero.feature")


FIXTURES = Path(__file__).parent / "fixtures"

#: El día real del fixture (291 organizaciones, 309 personas físicas
#: sintéticas) y el tamaño de página con el que se cargó en L0 en el resto
#: de la suite -- mismas cifras que tests/test_proyeccion.py y
#: tests/test_l1.py, medidas sobre la fuente real.
VENTANA = servidor_concesiones.DIA.isoformat()
PAGE_SIZE = 200
SOURCE_URL_BASE = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?page={pagina}&pageSize=200&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
)

#: El id de "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN " en
#: tests/fixtures/instrumentos.json. Excluirlo de la taxonomía es lo que
#: fuerza la cuarentena masiva (289 de 291) del escenario de reproceso.
ID_INSTRUMENTO_SUBVENCION = 1

#: El id al que la corrección de taxonomía mueve esa misma descripción, en
#: el escenario `reparseada`. El 3 es el hueco de los ids del propio
#: fixture (1, 2, 4, 5, 6, 7), así que el movimiento cae en un id que la
#: taxonomía no usa ya -- y `taxonomias.cargar` lo trata como lo que es:
#: una retirada del 1 y un alta del 3 ("una corrección que cambió el id",
#: en sus propias palabras).
ID_INSTRUMENTO_SUBVENCION_MOVIDO = 3

#: Los 291 registros del día son los 289 de la subvención más las 2
#: garantías; la corrección de taxonomía mueve exactamente a los primeros.
REGISTROS_DEL_DIA = 291
REGISTROS_CON_SUBVENCION = 289

#: El `id` de la versión que el escenario del lote vacío siembra a mano en
#: L1, para una ventana que L0 no sostiene.
ID_SEMBRADO = 900000001


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones ya aplicadas (0001..0007) -- mismo
    patrón que tests/test_bdd_unidad_2.py, redefinido aquí porque
    tests/conftest.py no se toca."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _cargar_json(nombre: str) -> list[dict]:
    import json

    return json.loads((FIXTURES / f"{nombre}.json").read_bytes().decode("utf-8"))


def _cargar_fixture_en_l0(conn, *, page_size: int = PAGE_SIZE) -> None:
    """Carga las tres páginas reales del fixture en L0, filtrando cada
    página antes de guardarla -- L0 nunca admite una persona física."""
    registros = servidor_concesiones.registros_del_dia()
    total = len(registros)
    pagina = 0
    inicio = 0
    while inicio < total:
        trozo = registros[inicio : inicio + page_size]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        l0.guardar_pagina(
            conn,
            fuente=l0.FUENTE_BDNS,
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


def _cargar_taxonomia_instrumentos(conn, *, excluir_ids: frozenset[int] = frozenset()) -> None:
    registros = [r for r in _cargar_json("instrumentos") if r["id"] not in excluir_ids]
    taxonomias.cargar(conn, "instrumentos", registros, source_url="https://fixture/instrumentos")


def _indice_instrumentos_fixture() -> dict[str, int]:
    return indice_de_instrumentos([(t["id"], t["descripcion"]) for t in _cargar_json("instrumentos")])


def _normalizar_para_indice(descripcion: str) -> str:
    """Copia deliberada, y no una importación, de la normalización de
    `parseo.concesiones._normalizar_instrumento`: lo que este paso
    necesita es construir la MISMA clave que usa `indice_de_instrumentos`
    para poder mirar qué id le tocó a una descripción, no reutilizar la
    función privada del módulo bajo prueba."""
    return " ".join(descripcion.split()).casefold()


def _plantilla() -> dict:
    """Un registro real de organización, copiado, para fabricar variantes
    de un solo campo sin retipear los diecinueve campos a mano."""
    organizacion = next(r for r in servidor_concesiones.registros_del_dia() if not es_persona_fisica(r))
    return copy.deepcopy(organizacion)


def _rechazo_inesperado(rechazo) -> None:
    raise AssertionError(
        f"cuarentenar invocado inesperadamente para {rechazo!r}: este escenario "
        f"siembra una Concesion ya válida, así que no debería haber ningún "
        f"rechazo que cuarentenar"
    )


def _concesion_de_prueba(*, id_: int, fecha_concesion: date) -> Concesion:
    """Una `Concesion` válida y real -- salida de `parsear` sobre un
    registro del fixture, no construida campo a campo -- con `id` y
    `fecha_concesion` sustituidos. Sirve para sembrar L1 con una versión
    vigente de una ventana que L0 no sostiene, que es justo lo que exige
    el escenario del lote vacío."""
    plantilla = _plantilla()
    registro = {**plantilla, "id": id_, "fechaConcesion": fecha_concesion.isoformat()}
    resultado = parsear(registro, instrumentos=_indice_instrumentos_fixture())
    assert isinstance(resultado, Concesion), resultado
    return resultado


def _sembrar_vigente(conn, *, id_: int, fecha_concesion: date, ventana: str) -> int:
    """Siembra una versión vigente y devuelve su `version_id`.

    El `version_id` es lo que permite al paso "no se ha escrito nada"
    distinguir la fila sembrada de una fila **reinsertada** con los mismos
    valores: es la identidad de la versión, no de la concesión."""
    concesion = _concesion_de_prueba(id_=id_, fecha_concesion=fecha_concesion)
    l1.guardar_concesiones(
        conn,
        ventana=ventana,
        concesiones=[concesion],
        source_url_por_id={concesion.id: "https://fixture/manual"},
        cuarentenar=_rechazo_inesperado,
        ids_cuarentenados=(),
    )
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("SELECT version_id FROM concesion WHERE id = %s", (id_,))
        filas = cur.fetchall()
    assert len(filas) == 1, filas
    return filas[0][0]


class _EspiaSQL:
    """Registra cada sentencia que se ejecuta contra Postgres, `execute` y
    `executemany`.

    Copia deliberada de `tests/test_l1.py::EspiaSQL` -- mismo motivo para
    no importarla que el resto del andamiaje de este módulo (ver el
    docstring de arriba). Intercepta las dos porque el lote de
    `guardar_concesiones` se inserta con `executemany`, y un espía que
    sólo mirase `execute` no vería la escritura más grande de todas."""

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


#: Los tres nombres que valen por "esto puede hablar con la red":
#: `httpx` (el cliente del proyecto), `http` (tanto `boe_agent.http` como
#: el `http.client` de la librería estándar) y `socket` (el transporte que
#: hay debajo de los dos). `socket` y el prefijo `http.` los añade la
#: revisión de aceptación: la primera versión de la regla prohibía sólo
#: `{http, httpx}` por el ÚLTIMO segmento, así que `import socket` y
#: `import http.client` -- cuyo último segmento es `client` -- pasaban el
#: escáner de largo (los cazaba sólo el andamio de red del escenario @db).
_SEGMENTOS_DE_RED = frozenset({"http", "httpx", "socket"})


def _nombres_de_red_importados(codigo_fuente: str) -> list[str]:
    """Los nombres importados en `codigo_fuente` cuyo primer o último
    segmento es uno de `_SEGMENTOS_DE_RED`, en cualquier forma sintáctica.

    Copia deliberada de `tests/test_proyeccion.py::_nombres_de_red_importados`
    (misma lógica, mismo motivo para no importarla: ver el docstring del
    módulo). **Hoy las dos copias divergen**: ésta prohíbe además `socket`
    y el prefijo `http.`; la de `test_proyeccion.py` es la de la revisión
    C-2 y pertenece a otra ronda de arreglo. La divergencia es en el
    sentido seguro -- ésta marca un superconjunto de lo que marca
    aquélla -- y el escenario que corre contra el módulo real sigue en
    verde con las dos.

    Revisión, C-2: comparar el nombre completo contra
    `("httpx", "boe_agent.http")` deja pasar `from boe_agent import http`
    (`nodo.module` vale `"boe_agent"`, el paquete) y cualquier import
    relativo. Mirar los segmentos de los extremos acierta en las siete
    formas sin tener que resolver relativos contra el paquete del
    fichero: el último segmento caza `boe_agent.http`, y el primero
    `http.client`."""
    import ast

    arbol = ast.parse(codigo_fuente)
    candidatos: set[str] = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            candidatos.update(alias.name for alias in nodo.names)
        elif isinstance(nodo, ast.ImportFrom):
            if nodo.module:
                candidatos.add(nodo.module)
            candidatos.update(alias.name for alias in nodo.names)

    def _es_de_red(nombre: str) -> bool:
        segmentos = nombre.split(".")
        return bool(_SEGMENTOS_DE_RED & {segmentos[0], segmentos[-1]})

    return sorted(nombre for nombre in candidatos if _es_de_red(nombre))


# ---------------------------------------------------------------------------
# unidad-4-una-correccion-deja-historial.feature (@db)
# ---------------------------------------------------------------------------


@given("the day 2026-09-03 is projected whole into L1", target_fixture="contexto_historial")
def _dado_dia_proyectado_entero(conn, monkeypatch):
    """Deja el día proyectado y el espía de SQL puesto, con su canario ya
    cobrado: esta primera proyección inserta las 291 con un `executemany`,
    así que si el espía no viera ese camino tampoco vería la escritura que
    el segundo escenario prohíbe -- y "cero escrituras" sería cierto de un
    espía ciego, no del conductor."""
    _cargar_fixture_en_l0(conn)
    _cargar_taxonomia_instrumentos(conn)
    espia = _EspiaSQL(monkeypatch)
    primero = proyeccion.proyectar_ventana(conn, ventana=VENTANA)
    assert primero.nuevas == REGISTROS_DEL_DIA and primero.cuarentenados == 0
    assert espia.de_tipo("INSERT") != []
    espia.sentencias.clear()
    return {"conn": conn, "ventana": VENTANA, "espia": espia}


@when("one record's importe is corrected in L0 and the window is projected again")
def _corrige_importe_y_reproyecta(contexto_historial):
    conn = contexto_historial["conn"]
    trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
    supervivientes = [r for r in trozo if not es_persona_fisica(r)]
    descartados = len(trozo) - len(supervivientes)
    id_corregido = supervivientes[0]["id"]
    corregidos = [
        {**r, "importe": r["importe"] + 1} if r["id"] == id_corregido else r
        for r in supervivientes
    ]
    l0.guardar_pagina(
        conn,
        fuente=l0.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=VENTANA,
        page_size=PAGE_SIZE,
        pagina=0,
        total_elements=servidor_concesiones.TOTAL,
        registros=corregidos,
        descartados=descartados,
        source_url=SOURCE_URL_BASE.format(pagina=0),
    )
    contexto_historial["id_corregido"] = id_corregido
    contexto_historial["resultado"] = proyeccion.proyectar_ventana(conn, ventana=VENTANA)


@when("the same window is projected again with nothing changed in L0")
def _reproyecta_sin_cambios(contexto_historial):
    conn = contexto_historial["conn"]
    contexto_historial["resultado"] = proyeccion.proyectar_ventana(
        conn, ventana=contexto_historial["ventana"]
    )


@then("that record has two versions, the old one closed and the new one current")
def _dos_versiones_del_corregido(contexto_historial):
    conn = contexto_historial["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT valid_to FROM concesion WHERE id = %s ORDER BY version_id",
            (contexto_historial["id_corregido"],),
        )
        filas = cur.fetchall()
    assert len(filas) == 2, filas
    (valid_to_vieja,), (valid_to_nueva,) = filas
    assert valid_to_vieja is not None  # la versión anterior queda cerrada
    assert valid_to_nueva is None  # la nueva es la vigente


def _versiones_por_id(conn) -> dict[int, list[tuple]]:
    """`{id: [(version_id, valid_to, content_hash, fila_hash, instrumento), ...]}`,
    cada lista en orden de `version_id`: **todas** las versiones, cerradas
    incluidas.

    Contar por `id` a secas -- lo que hacían estos pasos antes de la
    revisión de aceptación (Minor 2) -- no distingue "la fila sigue
    vigente" de "se enterró y no se reinsertó": una mutación que pusiera
    lápida a los 290 sin cambios dejaba el conteo por `id` en 1 y el paso
    pasaba."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, version_id, valid_to, content_hash, fila_hash, instrumento "
            "FROM concesion ORDER BY id, version_id"
        )
        filas = cur.fetchall()
    versiones: dict[int, list[tuple]] = {}
    for id_, *resto in filas:
        versiones.setdefault(id_, []).append(tuple(resto))
    return versiones


@then("the other 290 records keep exactly one version each, still current")
def _el_resto_no_se_mueve(contexto_historial):
    versiones = _versiones_por_id(contexto_historial["conn"])
    versiones.pop(contexto_historial["id_corregido"])
    assert len(versiones) == REGISTROS_DEL_DIA - 1
    assert all(len(v) == 1 for v in versiones.values())
    # Y esa única versión es la vigente: sin esto, enterrar a los 290 --
    # ni reinsertarlos -- dejaría el conteo intacto.
    assert all(v[0][1] is None for v in versiones.values())


@then("no id in the window gains a second version, and all 291 stay current")
def _ningun_id_gana_version(contexto_historial):
    versiones = _versiones_por_id(contexto_historial["conn"])
    assert len(versiones) == REGISTROS_DEL_DIA
    assert all(len(v) == 1 for v in versiones.values())
    assert all(v[0][1] is None for v in versiones.values())


@then("the second projection emits no INSERT, UPDATE or DELETE, only reads")
def _cero_sql_mas_alla_de_la_lectura(contexto_historial):
    """Global Constraint 5, con aserción y no sólo con prosa (revisión de
    aceptación, Minor 3). El espía lleva puesto desde la primera
    proyección -- donde cobró su canario -- y se vació justo después, así
    que lo que hay registrado aquí es lo que ha emitido la segunda."""
    espia = contexto_historial["espia"]
    assert espia.escrituras() == []
    assert espia.de_tipo("SELECT") != []


@then(
    parsers.parse(
        "the projection reports {corregidas:d} corrected and {sin_cambios:d} "
        "unchanged, nothing else moved"
    )
)
def _el_reparto_cuadra(contexto_historial, corregidas, sin_cambios):
    resultado = contexto_historial["resultado"]
    assert resultado.corregidas == corregidas
    assert resultado.sin_cambios == sin_cambios
    assert resultado.nuevas == 0
    assert resultado.reparseadas == 0
    assert resultado.lapidas == 0
    assert resultado.cuarentenados == 0


@when(
    parsers.parse(
        "the instrumentos taxonomy moves the instrumento of {afectados:d} records "
        "to another id and the window is projected again"
    )
)
def _la_taxonomia_mueve_el_instrumento(contexto_historial, afectados):
    """La corrección que reparsea el MISMO crudo: la descripción que
    cubre a 289 de los 291 registros pasa del id 1 al id 3.

    L0 no se toca -- `content_hash` no se puede mover --, y sin embargo
    `Concesion.instrumento` (que es el id de la taxonomía, y entra en
    `fila_hash`) cambia para esos 289. Es el único camino de los tres
    escenarios de este fichero que necesita el segundo hash, y es real:
    `taxonomias.cargar` documenta la retirada de un id como "una
    corrección que cambió el id", y la tabla `instrumentos` está
    versionada justamente porque BDNS la corrige."""
    conn = contexto_historial["conn"]
    registros = [
        {**r, "id": ID_INSTRUMENTO_SUBVENCION_MOVIDO}
        if r["id"] == ID_INSTRUMENTO_SUBVENCION
        else r
        for r in _cargar_json("instrumentos")
    ]
    resumen = taxonomias.cargar(
        conn, "instrumentos", registros, source_url="https://fixture/instrumentos-corregidos"
    )
    assert resumen["nuevos"] == 1 and resumen["tombstones"] == 1, resumen
    contexto_historial["afectados_esperados"] = afectados
    contexto_historial["resultado"] = proyeccion.proyectar_ventana(
        conn, ventana=contexto_historial["ventana"]
    )


@then(
    parsers.parse(
        "those {afectados:d} records each have two versions, the old one closed "
        "and the new one current"
    )
)
def _los_reparseados_tienen_dos_versiones(contexto_historial, afectados):
    versiones = _versiones_por_id(contexto_historial["conn"])
    assert len(versiones) == REGISTROS_DEL_DIA
    con_dos = {id_: v for id_, v in versiones.items() if len(v) == 2}
    assert len(con_dos) == afectados
    for id_, (vieja, nueva) in con_dos.items():
        assert vieja[1] is not None, id_  # la anterior queda cerrada
        assert nueva[1] is None, id_  # la nueva es la vigente
    # Y los que no se movieron siguen con una sola versión, vigente: el
    # cambio de taxonomía no puede haber enterrado a las 2 garantías.
    intactos = {id_: v for id_, v in versiones.items() if id_ not in con_dos}
    assert len(intactos) == REGISTROS_DEL_DIA - afectados
    assert all(len(v) == 1 and v[0][1] is None for v in intactos.values())
    contexto_historial["versiones_reparseadas"] = con_dos


@then("each new version repeats the old content_hash and carries a different fila_hash")
def _mismo_crudo_distinto_parseo(contexto_historial):
    """La aserción por la que existe este escenario: mismo `content_hash`
    (el crudo de L0 no se ha tocado) y distinto `fila_hash` (los valores
    normalizados sí). Quitar `fila_hash` de la comparación de
    `guardar_concesiones` -- la mutación que la cabecera del .feature
    exige ver en rojo -- deja estos registros en `sin_cambios`, sin
    segunda versión que mirar."""
    con_dos = contexto_historial["versiones_reparseadas"]
    for id_, (vieja, nueva) in con_dos.items():
        _, _, content_vieja, fila_vieja, instrumento_viejo = vieja
        _, _, content_nueva, fila_nueva, instrumento_nuevo = nueva
        assert content_nueva == content_vieja, id_
        assert fila_nueva != fila_vieja, id_
        # Y el valor que se movió es el que se esperaba: el reparseo es
        # el de la taxonomía corregida, no un cambio de cualquier otra
        # columna que también habría movido `fila_hash`.
        assert instrumento_viejo == ID_INSTRUMENTO_SUBVENCION, id_
        assert instrumento_nuevo == ID_INSTRUMENTO_SUBVENCION_MOVIDO, id_


@then(
    parsers.parse(
        "the projection reports {reparseadas:d} reparsed and {sin_cambios:d} "
        "unchanged, nothing else moved"
    )
)
def _el_reparto_de_reparseadas_cuadra(contexto_historial, reparseadas, sin_cambios):
    resultado = contexto_historial["resultado"]
    assert resultado.reparseadas == reparseadas
    assert resultado.sin_cambios == sin_cambios
    assert resultado.nuevas == 0
    assert resultado.corregidas == 0
    assert resultado.lapidas == 0
    assert resultado.cuarentenados == 0


# ---------------------------------------------------------------------------
# unidad-4-la-cuarentena-se-reprocesa-sin-red.feature
# ---------------------------------------------------------------------------


@given(parsers.parse('a source fragment that reads "{fragmento}"'), target_fixture="contexto_red")
def _dado_fragmento(fragmento):
    return {"codigo": fragmento}


@given("the source of boe_agent.proyeccion", target_fixture="contexto_red")
def _dado_fuente_del_modulo():
    return {"codigo": Path(proyeccion.__file__).read_text(encoding="utf-8")}


@when("it is scanned for an import of the network client")
def _escanea_importaciones(contexto_red):
    contexto_red["colados"] = _nombres_de_red_importados(contexto_red["codigo"])


@then("a network import is detected")
def _se_detecta_import(contexto_red):
    assert contexto_red["colados"] != []


@then("no network import is detected")
def _no_se_detecta_import(contexto_red):
    assert contexto_red["colados"] == []


@given(
    parsers.parse(
        "the day 2026-09-03 was projected with an incomplete instrumentos "
        "taxonomy, leaving {pendientes:d} records in quarantine"
    ),
    target_fixture="contexto_reproceso",
)
def _dado_cuarentena_por_taxonomia_incompleta(conn, pendientes):
    _cargar_fixture_en_l0(conn)
    _cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
    resultado = proyeccion.proyectar_ventana(conn, ventana=VENTANA)
    assert resultado.cuarentenados == pendientes
    assert len(l1.cuarentena_pendiente(conn, ventana=VENTANA)) == pendientes
    return {"conn": conn}


@given("every socket and the HTTP client are rigged to explode if touched")
def _dado_red_rota(contexto_reproceso, monkeypatch):
    """Cuatro andamios independientes, cada uno capaz de tumbar el
    escenario por su cuenta si algo intentase hablar con la red: el
    constructor de sockets de la librería estándar (lo que usaría
    cualquier transporte HTTP por debajo), **la clase de socket en sí**
    (`connect`/`connect_ex`), y los constructores de `httpx.Client` y de
    `boe_agent.http.Cliente` -- éste último por si algo lo instanciase sin
    pasar por `httpx` directamente.

    La clase, y no sólo el atributo del módulo, porque parchear
    `socket.socket` sustituye **el nombre en el módulo** y no la clase:
    un `from socket import socket as _sock` ligado en tiempo de import
    conserva la clase original y se salta ese andamio. Es la única de las
    cinco formas de llamar a la red que la revisión de aceptación midió
    escapándose (C-2); parchear `connect`/`connect_ex` alcanza también a
    los alias. Por eso la clase se captura y se parchea ANTES de
    sustituir el atributo del módulo -- después, `socket.socket` ya sería
    `_explota` y el parche caería sobre la función."""

    def _explota(*_args, **_kwargs):
        raise AssertionError(
            "se ha intentado tocar la red durante un reproceso que se supone "
            "que no la necesita"
        )

    clase_socket = socket.socket
    monkeypatch.setattr(clase_socket, "connect", _explota)
    monkeypatch.setattr(clase_socket, "connect_ex", _explota)
    monkeypatch.setattr(socket, "socket", _explota)
    monkeypatch.setattr(httpx.Client, "__init__", _explota)
    monkeypatch.setattr(boe_http.Cliente, "__init__", _explota)


@when("the taxonomy is completed and the quarantine is reprocessed")
def _completa_taxonomia_y_reprocesa(contexto_reproceso):
    conn = contexto_reproceso["conn"]
    _cargar_taxonomia_instrumentos(conn)
    contexto_reproceso["resumen"] = proyeccion.reprocesar_cuarentena(conn)


@then(parsers.parse("the {pendientes:d} records are admitted and none remain in quarantine"))
def _los_pendientes_se_admiten(contexto_reproceso, pendientes):
    resumen = contexto_reproceso["resumen"]
    assert resumen["admitidas"] == pendientes
    assert l1.cuarentena_pendiente(contexto_reproceso["conn"]) == []


@then(
    parsers.parse("L1 holds {total:d} current versions of the day, read back from concesion")
)
def _l1_sostiene_el_dia_entero(contexto_reproceso, total):
    """La pregunta se le hace a la TABLA, y no al conductor que se está
    probando.

    Revisión de aceptación, C-1: las dos aserciones del paso anterior son
    contabilidad que produce `reprocesar_cuarentena` (`admitidas` sale de
    un contador en memoria, y la cuarentena queda vacía porque él mismo
    marcó las filas resueltas). Un reproceso que no reproyectara nada, no
    escribiera un solo registro y se limitara a marcarlas las satisfacía
    las dos con `concesion` en 2 registros en vez de 291."""
    vigentes = l1.vigentes(contexto_reproceso["conn"], ventana=VENTANA)
    assert len(vigentes) == total


# ---------------------------------------------------------------------------
# unidad-4-un-lote-vacio-no-entierra-un-dia.feature (@db)
# ---------------------------------------------------------------------------


@given(
    "a version of a record is seeded directly into L1 for a window L0 has never held",
    target_fixture="contexto_lote_vacio",
)
def _dado_version_sembrada(conn):
    ventana = "2026-09-05"
    version_id = _sembrar_vigente(
        conn, id_=ID_SEMBRADO, fecha_concesion=date(2026, 9, 5), ventana=ventana
    )
    assert l0.leer_ventana(conn, ventana=ventana) == []
    return {"conn": conn, "ventana": ventana, "version_id": version_id}


@given(
    "a window that neither L0 nor L1 has ever held anything for",
    target_fixture="contexto_lote_vacio",
)
def _dado_ventana_virgen(conn):
    ventana = "2099-01-01"
    assert l0.leer_ventana(conn, ventana=ventana) == []
    assert l1.vigentes(conn, ventana=ventana) == []
    return {"conn": conn, "ventana": ventana}


def _proyecta_capturando_lote_vacio(contexto_lote_vacio) -> None:
    conn = contexto_lote_vacio["conn"]
    try:
        contexto_lote_vacio["resultado"] = proyeccion.proyectar_ventana(
            conn, ventana=contexto_lote_vacio["ventana"]
        )
    except l1.LoteVacio as exc:
        contexto_lote_vacio["error"] = exc


@when("that same window is projected")
def _proyecta_la_misma_ventana(contexto_lote_vacio):
    _proyecta_capturando_lote_vacio(contexto_lote_vacio)


@when("that window is projected")
def _proyecta_la_ventana(contexto_lote_vacio):
    _proyecta_capturando_lote_vacio(contexto_lote_vacio)


@then("it refuses as an empty batch over a window L1 already holds")
def _rechaza_como_lote_vacio(contexto_lote_vacio):
    assert isinstance(contexto_lote_vacio.get("error"), l1.LoteVacio)
    assert "resultado" not in contexto_lote_vacio


@then(
    "the seeded version is still the only version of its id, still current and "
    "never reinserted"
)
def _nada_escrito_en_l1(contexto_lote_vacio):
    """La fila sembrada sigue siendo la única versión de ese `id`: ni se le
    ha puesto lápida (que sería el daño exacto del que protege
    `LoteVacio`) ni se ha insertado ninguna versión nueva.

    Se lee por `SELECT` sobre todas las versiones y no por `l1.vigentes`,
    que filtra `valid_to IS NULL`: mirando sólo lo vigente, "la fila está
    intacta" y "se cerró y se reinsertó una versión nueva" cuentan lo
    mismo -- y lo segundo es justo el historial fabricado que el
    encabezado del .feature nombra (revisión de aceptación, Major 1). El
    `version_id` es lo que las separa: una reinserción trae uno nuevo."""
    conn = contexto_lote_vacio["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT version_id, valid_to FROM concesion WHERE id = %s ORDER BY version_id",
            (ID_SEMBRADO,),
        )
        filas = cur.fetchall()
    assert len(filas) == 1, filas
    ((version_id, valid_to),) = filas
    assert version_id == contexto_lote_vacio["version_id"]
    assert valid_to is None
    # Y la ventana entera: lo sembrado es lo único que L1 sostiene de ese
    # día, sin filas nuevas de ningún otro `id`.
    vigentes = l1.vigentes(conn, ventana=contexto_lote_vacio["ventana"])
    assert [v["id"] for v in vigentes] == [ID_SEMBRADO]


@then("the result is all zero and nothing is refused")
def _resultado_a_cero_sin_error(contexto_lote_vacio):
    assert "error" not in contexto_lote_vacio
    resultado = contexto_lote_vacio["resultado"]
    assert resultado.leidos == 0
    assert resultado.nuevas == 0
    assert resultado.sin_cambios == 0
    assert resultado.corregidas == 0
    assert resultado.reparseadas == 0
    assert resultado.lapidas == 0
    assert resultado.cuarentenados == 0


@then("L1 still holds nothing at all for that window")
def _l1_sigue_sin_sostener_nada(contexto_lote_vacio):
    """El contrapeso también se le pregunta a la tabla: "el resultado es a
    cero" es el parte del conductor, y lo que la ventana virgen tiene que
    demostrar es que proyectarla no ha escrito nada -- ni una versión, ni
    una lápida, ni una fila de cuarentena. Se cuentan TODAS las versiones
    de la ventana, no sólo las vigentes."""
    conn = contexto_lote_vacio["conn"]
    ventana = contexto_lote_vacio["ventana"]
    assert l1.vigentes(conn, ventana=ventana) == []
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM concesion WHERE fecha_concesion = %s", (ventana,)
        )
        (versiones,) = cur.fetchone()
    assert versiones == 0
    assert l1.cuarentena_pendiente(conn, ventana=ventana) == []


# ---------------------------------------------------------------------------
# unidad-4-el-instrumento-decide-el-dinero.feature
# (funciones puras: ni red ni Postgres, sin @db)
# ---------------------------------------------------------------------------


@given(
    "the 291 organisations of the day 2026-09-03 fixture and the real "
    "instrumentos taxonomy",
    target_fixture="contexto_instrumento",
)
def _dado_organizaciones_y_taxonomia():
    orgs = [r for r in servidor_concesiones.registros_del_dia() if not es_persona_fisica(r)]
    assert len(orgs) == 291
    return {"registros": orgs, "instrumentos": _indice_instrumentos_fixture()}


@given(
    "a record whose instrumento text matches nothing in the taxonomy",
    target_fixture="contexto_instrumento",
)
def _dado_instrumento_sin_pareja():
    registro = _plantilla()
    registro["instrumento"] = "UN INSTRUMENTO QUE NO EXISTE EN LA TAXONOMÍA"
    return {"registro": registro, "instrumentos": _indice_instrumentos_fixture()}


@given(
    parsers.parse(
        "a record whose importe is {importe:f} and whose ayudaEquivalente is {ayuda:f}"
    ),
    target_fixture="contexto_instrumento",
)
def _dado_importe_y_ayuda(importe, ayuda):
    registro = _plantilla()
    registro["importe"] = importe
    registro["ayudaEquivalente"] = ayuda
    return {"registro": registro, "instrumentos": _indice_instrumentos_fixture()}


@when("each record is parsed")
def _parsea_cada_registro(contexto_instrumento):
    instrumentos = contexto_instrumento["instrumentos"]
    contexto_instrumento["resultados"] = [
        parsear(r, instrumentos=instrumentos) for r in contexto_instrumento["registros"]
    ]


@when("it is parsed")
def _parsea_un_registro(contexto_instrumento):
    contexto_instrumento["resultado"] = parsear(
        contexto_instrumento["registro"], instrumentos=contexto_instrumento["instrumentos"]
    )


@then("all 291 produce a Concesion and none is quarantined for its instrumento")
def _ninguna_cuarentena_de_instrumento(contexto_instrumento):
    resultados = contexto_instrumento["resultados"]
    cuarentenas_de_instrumento = [
        r
        for r in resultados
        if isinstance(r, RegistroEnCuarentena) and r.invariante == INVARIANTE_INSTRUMENTO
    ]
    assert cuarentenas_de_instrumento == []
    assert all(isinstance(r, Concesion) for r in resultados)


@then(
    parsers.parse(
        '{con_subvencion:d} match the id of "{descripcion_subvencion}" and '
        '{con_garantia:d} match "{descripcion_garantia}"'
    )
)
def _cuentas_por_instrumento(
    contexto_instrumento, con_subvencion, descripcion_subvencion, con_garantia, descripcion_garantia
):
    resultados = contexto_instrumento["resultados"]
    indice = contexto_instrumento["instrumentos"]
    id_subvencion = indice[_normalizar_para_indice(descripcion_subvencion)]
    id_garantia = indice[_normalizar_para_indice(descripcion_garantia)]

    con_id_subvencion = sum(
        1 for r in resultados if isinstance(r, Concesion) and r.instrumento == id_subvencion
    )
    con_id_garantia = sum(
        1 for r in resultados if isinstance(r, Concesion) and r.instrumento == id_garantia
    )
    assert con_id_subvencion == con_subvencion
    assert con_id_garantia == con_garantia
    # Y las dos cifras agotan el total: ningún registro fue a parar a un
    # tercer instrumento ni se perdió por el camino.
    assert con_id_subvencion + con_id_garantia == len(resultados)


@then(
    "it is quarantined as an unknown instrumento, and the detail quotes the "
    "unmatched text itself"
)
def _cuarentena_por_instrumento_desconocido(contexto_instrumento):
    """El listón es el de la unidad 2 (`tests/test_bdd_unidad_2.py`: el
    mensaje nombra **los valores**, no la palabra): `"instrumento" in
    resultado.detalle` se cumple con un `detalle` que sea literalmente
    `"instrumento"`, y medido -- un `detalle` que dejaba de nombrar el
    texto sin pareja dejaba los 16 escenarios en verde (revisión de
    aceptación, Major 3). Quien lee una fila de cuarentena necesita el
    texto que no emparejó, que es lo único que le dice qué falta en la
    taxonomía."""
    resultado = contexto_instrumento["resultado"]
    assert isinstance(resultado, RegistroEnCuarentena)
    assert resultado.invariante == INVARIANTE_INSTRUMENTO
    assert contexto_instrumento["registro"]["instrumento"] in resultado.detalle


@then("it is not returned as a Concesion")
def _no_es_una_concesion(contexto_instrumento):
    assert not isinstance(contexto_instrumento["resultado"], Concesion)


@then(parsers.parse("it produces a Concesion whose ayuda_supera_importe is {bandera}"))
def _bandera_de_ayuda(contexto_instrumento, bandera):
    resultado = contexto_instrumento["resultado"]
    assert isinstance(resultado, Concesion)
    esperado = {"true": True, "false": False}[bandera]
    assert resultado.ayuda_supera_importe is esperado
