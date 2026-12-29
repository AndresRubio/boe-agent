"""El día de la fixture (`servidor_concesiones`) puesto en L0, y lo mínimo para
proyectarlo: lo comparten las pruebas del conductor y sus puertas en Gherkin."""

from datetime import date, datetime, timezone

from boe_agent.db import concesiones_versionadas, cuarentena, paginas_redactadas, taxonomias
from boe_agent.db.concesiones_versionadas import ProcedenciaL0
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import Concesion
from tests.apoyo import servidor_concesiones
from tests.apoyo.concesiones import cargar, parsear_todos

VENTANA = servidor_concesiones.DIA.isoformat()
#: Otro día, para los escenarios que necesitan uno pequeño: la merma se juzga en
#: porcentaje, y con 291 registros no se monta "un día que pierde 9 de 10".
VENTANA_PEQUENA = "2026-09-04"
PAGE_SIZE = 200
#: El instante de L0 que se da a lo sembrado a mano.
INSTANTE_L0 = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)
SOURCE_URL_BASE = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?page={pagina}&pageSize=200&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
)

#: El id de "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN " en
#: `tests/fixtures/instrumentos.json`. Lo usan 289 de los 291 registros de
#: organización del día (los otros 2 son GARANTÍA): excluirlo de la taxonomía
#: fuerza una cuarentena masiva.
ID_INSTRUMENTO_SUBVENCION = 1


def guardar_pagina(
    conn, *, ventana: str, pagina: int, page_size: int, total: int, registros: list[dict]
) -> None:
    """Escribe una página de L0 como la recogida: filtra las personas físicas,
    que L0 no admite, y guarda aparte cuántas eran. No confirma."""
    supervivientes = [r for r in registros if not es_persona_fisica(r)]
    paginas_redactadas.guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=ventana,
        page_size=page_size,
        pagina=pagina,
        total_elements=total,
        registros=supervivientes,
        descartados=len(registros) - len(supervivientes),
        source_url=SOURCE_URL_BASE.format(pagina=pagina),
    )


def cargar_fixture_en_l0(
    conn, *, page_size: int = PAGE_SIZE, registros: list[dict] | None = None
) -> None:
    """Las páginas reales del día de la fixture, en L0, o las de `registros`,
    una variante suya."""
    if registros is None:
        registros = servidor_concesiones.registros_del_dia()
    for pagina, inicio in enumerate(range(0, len(registros), page_size)):
        guardar_pagina(
            conn,
            ventana=VENTANA,
            pagina=pagina,
            page_size=page_size,
            total=len(registros),
            registros=registros[inicio : inicio + page_size],
        )


def ultima_pagina_de(conn, ventana: str) -> datetime:
    """El `fetched_at` de la última observación de la ventana. Deshace la
    transacción, así que quien llama ya ha confirmado lo suyo."""
    with conn.cursor() as cur:
        cur.execute("SELECT max(fetched_at) FROM l0_paginas WHERE ventana = %s", (ventana,))
        (visto,) = cur.fetchone()
    conn.rollback()
    return visto


def cargar_taxonomia_instrumentos(
    conn,
    *,
    excluir_ids: frozenset[int] = frozenset(),
    redactar: dict[int, str] | None = None,
) -> None:
    """Carga la taxonomía `instrumentos` por el camino soportado, sin las filas
    de `excluir_ids` y con la descripción que dé `redactar` para un id."""
    registros = [
        {**r, "descripcion": (redactar or {}).get(r["id"], r["descripcion"])}
        for r in cargar("instrumentos.json")
        if r["id"] not in excluir_ids
    ]
    taxonomias.cargar(conn, "instrumentos", registros, source_url="https://fixture/instrumentos")


def concesion_de_prueba(*, id_: int, fecha_concesion: date) -> Concesion:
    """Una `Concesion` válida, salida de `parsear` sobre un registro de la
    fixture, con `id` y `fecha_concesion` sustituidos."""
    plantilla = next(
        r for r in servidor_concesiones.registros_del_dia() if not es_persona_fisica(r)
    )
    (concesion,) = parsear_todos(
        [{**plantilla, "id": id_, "fechaConcesion": fecha_concesion.isoformat()}]
    )
    return concesion


def rechazo_inesperado(rechazo) -> None:
    """El `cuarentenar` de quien siembra una concesión ya válida."""
    raise AssertionError(f"cuarentenar invocado inesperadamente para {rechazo!r}")


def sembrar_vigente(conn, *, id_: int, fecha_concesion: date, ventana: str) -> int:
    """Siembra en L1 una versión vigente que L0 no sostiene, confirma y
    devuelve su `version_id`, que distingue la fila sembrada de otra
    reinsertada con los mismos valores."""
    concesion = concesion_de_prueba(id_=id_, fecha_concesion=fecha_concesion)
    concesiones_versionadas.guardar_concesiones(
        conn,
        ventana=ventana,
        concesiones=[concesion],
        procedencia_por_id={concesion.id: ProcedenciaL0("https://fixture/manual", INSTANTE_L0)},
        cuarentenar=rechazo_inesperado,
        ids_cuarentenados=(),
        lapidas_consentidas=0,
    )
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("SELECT version_id FROM concesion WHERE id = %s", (id_,))
        ((version_id,),) = cur.fetchall()
    return version_id


def cargar_dia_pequeno_en_l0(
    conn, *, ventana: str, cuantos: int, descartados: int = 0
) -> list[int]:
    """Escribe en L0 una observación nueva de la única página de `ventana` con
    los `cuantos` primeros registros de organización de la fixture, fechados en
    `ventana`; confirma y devuelve sus `id`.

    `descartados` son las personas físicas que la fuente declara y L0 no
    guarda: van en `total_elements`, así que el recorte cuadra. Lo que se
    simula es una fuente que publica menos registros, no una lectura incompleta.
    Llamarla dos veces con distinto `cuantos` es una ventana que mengua."""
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


def ultimo_valor_de_la_secuencia(conn) -> int:
    """`cuarentena_id_seq.last_value`. Un `INSERT ... ON CONFLICT DO
    NOTHING` que no inserta nada **consume igualmente** un valor de la
    identidad, así que esto ve lo que el recuento de filas no ve: la
    revisión midió `last_value` pasando de 289 a 578 en una ventana
    estable."""
    with conn.cursor() as cur:
        cur.execute("SELECT last_value FROM cuarentena_id_seq")
        (valor,) = cur.fetchone()
    return valor


def cargar_fixture_en_l0_con_convocatoria_nul(conn, *, page_size: int = PAGE_SIZE) -> int:
    """Como `cargar_fixture_en_l0`, con un byte NUL colado en el
    `convocatoria` de la primera organización del fixture.

    El parser no comprueba NUL, así que el registro sale de `parsear` como una
    `Concesion` válida y es `guardar_concesiones` quien la aparta: es la única
    forma, sin SQL a mano, de conseguir un `Rechazo` del almacén y no del
    parser.

    Devuelve el `id` del registro contaminado."""
    registros = servidor_concesiones.registros_del_dia()
    id_contaminado = next(r["id"] for r in registros if not es_persona_fisica(r))
    registros = [
        {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == id_contaminado else r
        for r in registros
    ]
    cargar_fixture_en_l0(conn, page_size=page_size, registros=registros)
    return id_contaminado


def _fila_de_cuarentena(conn, id_cuarentena: int) -> cuarentena.FilaCuarentena:
    """Una fila de `cuarentena` por su `id`, resuelta o no: `cuarentena_pendiente`
    sólo devuelve las abiertas, y lo que se mira aquí es cómo se cerró una."""
    columnas = ", ".join(cuarentena.FilaCuarentena._fields)
    with conn.cursor() as cur:
        cur.execute(f"SELECT {columnas} FROM cuarentena WHERE id = %s", (id_cuarentena,))
        return cuarentena.FilaCuarentena(*cur.fetchone())


def exigir_sustituida(conn, id_cuarentena: int) -> None:
    """B3: cerrada, y cerrada como SUSTITUIDA -- con la nota detrás de su
    `detalle` --, no como admitida."""
    fila = _fila_de_cuarentena(conn, id_cuarentena)
    assert fila.resuelta_en is not None, f"la fila {id_cuarentena} sigue abierta"
    assert fila.detalle.endswith(cuarentena.NOTA_SUSTITUIDA), fila.detalle


def exigir_admitida(conn, id_cuarentena: int) -> None:
    """Cerrada como ADMITIDA: `resuelta_en` puesto y ninguna nota de sustituida."""
    fila = _fila_de_cuarentena(conn, id_cuarentena)
    assert fila.resuelta_en is not None, f"la fila {id_cuarentena} sigue abierta"
    assert cuarentena.NOTA_SUSTITUIDA not in fila.detalle, fila.detalle
