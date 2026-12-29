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

import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal

import pytest

from boe_agent.comandos import proyeccion
from boe_agent.comandos.proyeccion import (
    ResultadoVentana,
    proyectar,
    proyectar_ventana,
    reprocesar_cuarentena,
)
from boe_agent.db import concesiones_versionadas, cuarentena, paginas_redactadas
from boe_agent.db.paginas_redactadas import hash_canonico, serializar_canonico
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import PersonaFisicaEnL1

from tests.apoyo import servidor_concesiones
from tests.apoyo.dia_en_l0 import (
    ID_INSTRUMENTO_SUBVENCION,
    PAGE_SIZE,
    SOURCE_URL_BASE,
    VENTANA,
    cargar_fixture_en_l0,
    cargar_fixture_en_l0_con_convocatoria_nul,
    cargar_taxonomia_instrumentos,
    sembrar_vigente,
    ultimo_valor_de_la_secuencia,
)
from tests.apoyo.espia_sql import EspiaSQL


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


#: La descripción de `ID_INSTRUMENTO_SUBVENCION` con **una palabra**
#: cambiada, tal y como la revisión de rama completa disparó el Critical
#: 1. No es una mayúscula ni un espacio de más: `_normalizar_instrumento`
#: absorbe esos dos, y el registro seguiría emparejando.
DESCRIPCION_SUBVENCION_CORREGIDA = (
    "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPARTIDA "
)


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


def _suma_ayuda_equivalente_del_fixture() -> Decimal:
    registros = servidor_concesiones.registros_del_dia()
    orgs = [r for r in registros if not es_persona_fisica(r)]
    total = Decimal(0)
    for r in orgs:
        total += Decimal(str(r["ayudaEquivalente"]))
    return total


@pytest.mark.db
class TestExtremoAExtremo:
    """Criterio 1 del brief: el fixture entero, de L0 a L1, con la
    taxonomía completa."""

    def test_carga_completa_produce_291_vigentes_sin_cuarentena(self, conn):
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)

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
        assert cuarentena.cuarentena_pendiente(conn) == []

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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        primera = proyectar_ventana(conn, ventana=VENTANA)
        assert primera.nuevas == 291

        cargar_taxonomia_instrumentos(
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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        cargar_taxonomia_instrumentos(
            conn,
            redactar={ID_INSTRUMENTO_SUBVENCION: DESCRIPCION_SUBVENCION_CORREGIDA},
        )
        proyectar_ventana(conn, ventana=VENTANA)

        cargar_taxonomia_instrumentos(conn)  # la fuente deshace la corrección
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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        id_contaminado = cargar_fixture_en_l0_con_convocatoria_nul(conn)

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.cuarentenados == 1
        assert resultado.lapidas == 0
        assert id_contaminado in {f["id"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}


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
    cuadra contra `cuarentena.cuarentena_pendiente`, la base de datos, no contra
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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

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
        assert resultado.cuarentenados == len(cuarentena.cuarentena_pendiente(conn, ventana=VENTANA))

    def test_leidos_igual_a_la_suma_de_estados_mas_rechazo_del_almacen(self, conn):
        """A diferencia del test anterior, aquí
        `reparto['rechazos']` -- el `Rechazo` del ALMACÉN, no del parser --
        no está vacío: sin sumarlo, `cuarentenados` contaría de menos y
        esta aserción lo notaría, cosa que el otro escenario de esta clase
        no puede hacer."""
        id_contaminado = cargar_fixture_en_l0_con_convocatoria_nul(conn)
        cargar_taxonomia_instrumentos(conn)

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
        assert resultado.cuarentenados == len(cuarentena.cuarentena_pendiente(conn, ventana=VENTANA))
        pendientes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert any(f.id_origen == id_contaminado for f in pendientes)


@pytest.mark.db
class TestBugsQueNoSeAnotan:
    """'Añadidos del coordinador': PersonaFisicaEnL1 y FilaIncoherente no
    se anotan como un fallo de ventana -- suben en crudo, tanto desde
    `proyectar_ventana` como desde el barrido multi-ventana `proyectar`,
    y por el mismo motivo que en `barrido._BUGS_QUE_NO_SE_ANOTAN`: son
    bugs nuestros, y anotarlos convertiría la ventana en "procesada"."""

    def test_persona_fisica_en_l1_sube_en_crudo_desde_proyectar(self, conn):
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        _plantar_persona_fisica_en_l0(conn, pagina=2)  # tarde: 0 y 1 ya se habrían recorrido

        with pytest.raises(PersonaFisicaEnL1):
            proyectar_ventana(conn, ventana=VENTANA)

        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA) == []
        assert cuarentena.cuarentena_pendiente(conn) == []

    def test_persona_fisica_en_l1_sube_en_crudo_desde_reprocesar_cuarentena(self, conn):
        """La misma propiedad, del lado de `reprocesar_cuarentena`: si la
        reproyección de una ventana con pendientes encuentra un bug
        nuestro, no se anota como un `fallo` más de reproceso -- sube."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)  # deja pendientes en cuarentena
        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA) != []

        _plantar_persona_fisica_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)  # taxonomía completa: se reprocesaría bien de no ser por el bug

        with pytest.raises(PersonaFisicaEnL1):
            reprocesar_cuarentena(conn)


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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)
        secuencia_antes = ultimo_valor_de_la_secuencia(conn)

        espia = EspiaSQL(monkeypatch)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sin_cambios == 2
        assert resultado.cuarentenados == 289
        assert espia.escrituras() == []
        assert ultimo_valor_de_la_secuencia(conn) == secuencia_antes

    def test_el_espia_ve_las_escrituras_de_la_primera_pasada(self, conn, monkeypatch):
        """El canario, sin el cual el test de arriba no prueba nada."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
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
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        _duplicar_id_en_l0(conn)
        with pytest.raises(concesiones_versionadas.IdRepetido):
            proyectar_ventana(conn, ventana=VENTANA)

        cargar_fixture_en_l0(conn)  # observación nueva, ya sin el duplicado

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.nuevas == 291
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291


@pytest.mark.db
class TestProyectarRangoDeVentanas:
    def test_ventana_fallida_se_anota_y_las_demas_siguen(self, conn):
        sembrar_vigente(conn, id_=900000002, fecha_concesion=date(2026, 9, 5), ventana="2026-09-05")
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)

        resumen = proyectar(conn, date(2026, 9, 3), date(2026, 9, 5))

        assert resumen["ventanas"] == 2  # 09-03 y 09-04 (vacía en L0 y en L1: a cero)
        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == ["2026-09-05"]
        assert resumen["nuevas"] == 291
        assert resumen["leidos"] == 291

    def test_un_rango_sin_fallos_trae_los_motivos_de_fallo_vacios(self, conn):
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)

        resumen = proyectar(conn, date(2026, 9, 3), date(2026, 9, 4))

        assert resumen["fallos"] == 0
        assert resumen["motivos_de_fallo"] == {}

    def test_rango_al_reves_lanza(self, conn):
        with pytest.raises(ValueError):
            proyectar(conn, date(2026, 9, 5), date(2026, 9, 3))
