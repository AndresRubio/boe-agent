"""Esquema y carga de las 8 dimensiones de taxonomía: versionado append-only.

Ver docs/superpowers/specs/storage/04-taxonomias.md y
docs/superpowers/specs/storage/05-versionado.md.
"""

import json
from pathlib import Path

import httpx
import psycopg
import pytest
from psycopg import sql

from boe_agent.comandos.taxonomias import cargar_todas
from boe_agent.db import taxonomias
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.taxonomias import (
    PARSER_VERSION,
    UMBRAL_MERMA,
    JerarquiaRota,
    LoteConIdDuplicado,
    LoteMenguado,
    LoteVacio,
    cargar,
    hash_contenido,
)
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import aplanar_regiones
from boe_agent.red.cliente import Cliente, RespuestaInvalida

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

SOURCE_URL = "https://www.infosubvenciones.es/bdnstrans/api/finalidades"


def _finalidades() -> list[dict]:
    """Copia fresca de la fixture: cada test parte de sus propios dicts,
    para poder mutarlos (test de edición) sin afectar a otros tests."""
    return json.loads((FIXTURES / "finalidades.json").read_text(encoding="utf-8"))


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones ya aplicadas (0001 + 0002)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


_COLUMNAS_COMUNES = (
    "id",
    "descripcion",
    "content_hash",
    "valid_from",
    "valid_to",
    "ingested_at",
    "source_url",
    "parser_version",
)


def _filas(conn, tabla: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT {} FROM {} ORDER BY id, valid_from").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in _COLUMNAS_COMUNES),
                sql.Identifier(tabla),
            )
        )
        columnas = [d.name for d in cur.description]
        return [dict(zip(columnas, fila)) for fila in cur.fetchall()]


class TestHashContenido:
    def test_estable_frente_al_orden_de_claves(self):
        assert hash_contenido({"a": 1, "b": 2}) == hash_contenido({"b": 2, "a": 1})


@pytest.mark.db
class TestCargar:
    def test_carga_inicial_produce_filas_actuales_para_cada_registro(self, conn):
        registros = _finalidades()

        resultado = cargar(conn, "finalidades", registros, SOURCE_URL)

        assert resultado == {
            "nuevos": 21,
            "modificados": 0,
            "sin_cambios": 0,
            "tombstones": 0,
        }
        filas = _filas(conn, "finalidades")
        assert len(filas) == 21
        assert all(f["valid_to"] is None for f in filas)
        # Las columnas de linaje son la razón de ser de esta tabla: deben
        # llegar tal cual, no solo escribirse sin verificarse.
        assert filas[0]["source_url"] == SOURCE_URL
        assert filas[0]["parser_version"] == PARSER_VERSION

    def test_recarga_identica_no_toca_nada(self, conn):
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)
        antes = {f["id"]: f["ingested_at"] for f in _filas(conn, "finalidades")}

        resultado = cargar(conn, "finalidades", _finalidades(), SOURCE_URL)

        assert resultado == {
            "nuevos": 0,
            "modificados": 0,
            "sin_cambios": 21,
            "tombstones": 0,
        }
        despues = {f["id"]: f["ingested_at"] for f in _filas(conn, "finalidades")}
        assert despues == antes

    def test_editar_una_descripcion_produce_dos_versiones(self, conn):
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)

        editados = _finalidades()
        id_editado = editados[0]["id"]
        descripcion_original = editados[0]["descripcion"]
        descripcion_nueva = descripcion_original + " (revisado)"
        editados[0]["descripcion"] = descripcion_nueva

        resultado = cargar(conn, "finalidades", editados, SOURCE_URL)

        assert resultado == {
            "nuevos": 0,
            "modificados": 1,
            "sin_cambios": 20,
            "tombstones": 0,
        }
        filas_id = [f for f in _filas(conn, "finalidades") if f["id"] == id_editado]
        assert len(filas_id) == 2
        historica = [f for f in filas_id if f["valid_to"] is not None]
        actual = [f for f in filas_id if f["valid_to"] is None]
        assert len(historica) == 1
        assert len(actual) == 1
        assert actual[0]["descripcion"] == descripcion_nueva
        # La razón de ser de un almacén append-only: la versión cerrada
        # conserva el contenido *anterior*, no una copia de la nueva. Una
        # regresión que sobrescribiera la fila histórica en vez de solo
        # cerrarla (valid_to) seguiría produciendo "una cerrada, una
        # actual" y pasaría las aserciones de arriba sin esta.
        assert historica[0]["descripcion"] == descripcion_original
        assert historica[0]["content_hash"] != actual[0]["content_hash"]

    def test_id_duplicado_en_el_mismo_lote_lanza_y_no_escribe_nada(self, conn):
        registros = _finalidades()
        # Mismo id dos veces en un único lote: sin criterio de desempate no
        # ambiguo, esto debe abortar con un error que nombre la tabla y el
        # id, no con un traceback crudo del índice único.
        con_id_repetido = registros + [dict(registros[0])]

        with pytest.raises(LoteConIdDuplicado):
            cargar(conn, "finalidades", con_id_repetido, SOURCE_URL)

        assert _filas(conn, "finalidades") == []

    def test_lote_vacio_lanza_y_no_tumba_la_dimension_entera(self, conn):
        """El fallo que este proyecto existe para excluir: un 200 con array
        vacío -- plausible en una fuente con tres modos de fallo que
        devuelven 200 -- leído como "se han retirado todos los ids" tumba
        la vista de estado actual de la dimensión completa, devuelve un
        dict de contadores optimista y no lanza nada. `WHERE valid_to IS
        NULL` es lo que leen todos los joins de aguas abajo: la cobertura
        pasaría a ser 0% sin que nada lo notase.

        Gemelo en la capa de almacenamiento de "un conteo fallido nunca se
        dobla en una suma": es un estado de error explícito, no un cero."""
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)
        antes = _filas(conn, "finalidades")

        with pytest.raises(LoteVacio):
            cargar(conn, "finalidades", [], SOURCE_URL)

        # No basta con que lance: debe lanzar *antes* de tocar la base de
        # datos. Si tumbara y luego lanzara, la dimensión quedaría igual de
        # vacía y el error solo llegaría después del daño.
        assert _filas(conn, "finalidades") == antes
        actuales = [f for f in _filas(conn, "finalidades") if f["valid_to"] is None]
        assert len(actuales) == 21

    def test_lote_vacio_sobre_tabla_vacia_tambien_lanza(self, conn):
        """Ninguno de los ocho endpoints está legítimamente vacío, así que
        un lote vacío es un error del lote, no una consecuencia del estado
        de la tabla: debe lanzar también en la carga inicial."""
        with pytest.raises(LoteVacio):
            cargar(conn, "finalidades", [], SOURCE_URL)

        assert _filas(conn, "finalidades") == []

    def test_lote_menguado_lanza_y_no_escribe_nada(self, conn):
        """El caso que motiva la regla: 3 de 21 no es una retirada masiva
        legítima, es una fuente que devolvió una fracción de la tabla.
        `_verificar_lote_no_vacio` no lo detecta -- el lote no está vacío --
        así que sin esta guarda `cargar` tumbaría los otros 18 ids y
        devolvería un dict de contadores de aspecto saludable.

        Lo importante no es solo que lance: es que las 21 filas siguen
        intactas después. El defecto que esto existe para excluir es la
        pérdida silenciosa de datos, no la ausencia de una excepción."""
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)
        antes = _filas(conn, "finalidades")

        con_solo_tres = registros[:3]

        with pytest.raises(LoteMenguado):
            cargar(conn, "finalidades", con_solo_tres, SOURCE_URL)

        # Ni una fila tumbada, ni una versión nueva escrita: la guarda vive
        # antes del bucle de escritura, así que no hay nada que deshacer.
        assert _filas(conn, "finalidades") == antes
        actuales = [f for f in _filas(conn, "finalidades") if f["valid_to"] is None]
        assert len(actuales) == 21

    def test_lote_justo_por_debajo_del_umbral_se_rechaza(self, conn):
        """0.8 * 21 = 16.8: 16 filas quedan estrictamente por debajo y se
        rechazan, aunque la tabla no esté ni remotamente vacía."""
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)

        with pytest.raises(LoteMenguado):
            cargar(conn, "finalidades", registros[:16], SOURCE_URL)

    def test_lote_justo_en_el_umbral_se_acepta(self, conn):
        """17 >= 0.8 * 21 = 16.8: justo por encima del umbral, se acepta y
        tumba las 4 restantes como retirada legítima."""
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)

        resultado = cargar(conn, "finalidades", registros[:17], SOURCE_URL)

        assert resultado["tombstones"] == 4
        actuales = [f for f in _filas(conn, "finalidades") if f["valid_to"] is None]
        assert len(actuales) == 17

    def test_perder_una_fila_dentro_del_umbral_se_acepta_y_tumba_una(self, conn):
        """20 de 21 es la retirada legítima que el umbral tiene que seguir
        permitiendo: por debajo de la merma, debe comportarse exactamente
        igual que antes de que existiera esta guarda."""
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)

        resultado = cargar(conn, "finalidades", registros[:20], SOURCE_URL)

        assert resultado == {
            "nuevos": 0,
            "modificados": 0,
            "sin_cambios": 20,
            "tombstones": 1,
        }
        actuales = [f for f in _filas(conn, "finalidades") if f["valid_to"] is None]
        assert len(actuales) == 20

    def test_carga_inicial_no_esta_sujeta_al_umbral_de_merma(self, conn):
        """Con la tabla vacía el umbral vale cero (0.8 * 0 == 0), así que
        cualquier lote no vacío lo cumple sin importar lo pequeño que sea.
        No es un caso especial en el código -- debe caer solo de la
        comparación -- así que se prueba con un lote de un único registro,
        muy por debajo de lo que exigiría el umbral en cualquier tabla ya
        poblada."""
        resultado = cargar(
            conn, "finalidades", [{"id": 1, "descripcion": "X"}], SOURCE_URL
        )

        assert resultado == {
            "nuevos": 1,
            "modificados": 0,
            "sin_cambios": 0,
            "tombstones": 0,
        }

    def test_lote_del_mismo_tamano_con_ids_completamente_distintos_se_rechaza(self, conn):
        """El agujero que deja contar la *llegada* en vez de la
        *supervivencia*: 21 registros con ids 101..121 frente a 21 vigentes
        con ids 1..21 cumple `21 >= 0.8 * 21` sin conservar ni una sola de
        las filas vigentes. El bucle insertaría 21 `nuevos`, el UPDATE de
        tombstoning tumbaría las 21 anteriores, y `cargar` devolvería
        {nuevos: 21, ..., tombstones: 21} sin lanzar nada: exactamente el
        dict de contadores de aspecto saludable sobre una dimensión
        vaciada que esta guarda existe para impedir."""
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)
        antes = _filas(conn, "finalidades")

        otros_ids = [{**r, "id": r["id"] + 100} for r in _finalidades()]
        # El lote no es más pequeño: la guarda no puede estar rechazándolo
        # por tamaño, y tampoco por vacío o por id duplicado.
        assert len(otros_ids) == len(registros)
        assert not ({r["id"] for r in otros_ids} & {r["id"] for r in registros})

        with pytest.raises(LoteMenguado, match="conserva 0 de las 21"):
            cargar(conn, "finalidades", otros_ids, SOURCE_URL)

        assert _filas(conn, "finalidades") == antes
        actuales = [f for f in _filas(conn, "finalidades") if f["valid_to"] is None]
        assert len(actuales) == 21

    def test_el_mensaje_distingue_lote_pequeno_de_lote_con_otros_ids(self, conn):
        """Un operador que lea "21 registros frente a 21 vigentes" junto a un
        rechazo no puede entender qué pasó. Las dos situaciones -- lote
        demasiado pequeño y lote de tamaño suficiente pero con otros ids --
        tienen que distinguirse en el texto, no solo en el tipo."""
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)

        with pytest.raises(LoteMenguado, match="suficientes en número"):
            cargar(
                conn,
                "finalidades",
                [{**r, "id": r["id"] + 100} for r in _finalidades()],
                SOURCE_URL,
            )

        with pytest.raises(LoteMenguado, match="en total"):
            cargar(conn, "finalidades", registros[:16], SOURCE_URL)

    def test_renombrar_ids_dentro_del_umbral_se_acepta(self, conn):
        """La cara contraria: 17 de los 21 ids vigentes siguen ahí y 4 son
        nuevos. Sobrevive el 81%, por encima del umbral, así que es una
        rotación legítima de ids y debe aplicarse -- 4 altas y 4
        retiradas--, no rechazarse por el mero hecho de que haya ids
        nuevos."""
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)

        rotado = registros[:17] + [{**r, "id": r["id"] + 100} for r in registros[17:]]
        assert len(rotado) == 21

        resultado = cargar(conn, "finalidades", rotado, SOURCE_URL)

        assert resultado == {
            "nuevos": 4,
            "modificados": 0,
            "sin_cambios": 17,
            "tombstones": 4,
        }

    def test_quitar_un_registro_del_lote_lo_tumba(self, conn):
        registros = _finalidades()
        cargar(conn, "finalidades", registros, SOURCE_URL)

        id_eliminado = registros[0]["id"]
        sin_uno = [r for r in _finalidades() if r["id"] != id_eliminado]

        resultado = cargar(conn, "finalidades", sin_uno, SOURCE_URL)

        assert resultado == {
            "nuevos": 0,
            "modificados": 0,
            "sin_cambios": 20,
            "tombstones": 1,
        }
        filas = _filas(conn, "finalidades")
        fila_eliminada = [f for f in filas if f["id"] == id_eliminado]
        assert len(fila_eliminada) == 1
        assert fila_eliminada[0]["valid_to"] is not None
        actuales = [f for f in filas if f["valid_to"] is None]
        assert len(actuales) == 20

    def test_conexion_en_autocommit_lanza(self, conn):
        conn.autocommit = True

        with pytest.raises(ValueError):
            cargar(conn, "finalidades", _finalidades(), SOURCE_URL)

    def test_indice_parcial_rechaza_una_segunda_fila_actual_para_el_mismo_id(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO finalidades "
                "(id, descripcion, content_hash, source_url, parser_version) "
                "VALUES (%s, %s, %s, %s, %s)",
                (1, "primera version", "hash-1", SOURCE_URL, "test"),
            )

            with pytest.raises(psycopg.errors.UniqueViolation):
                cur.execute(
                    "INSERT INTO finalidades "
                    "(id, descripcion, content_hash, source_url, parser_version) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (1, "segunda version, tambien actual", "hash-2", SOURCE_URL, "test"),
                )
        conn.rollback()

    def test_regiones_carga_el_arbol_real_con_jerarquia(self, conn):
        arbol = json.loads((FIXTURES / "regiones.json").read_text(encoding="utf-8"))
        registros = aplanar_regiones(arbol)

        resultado = cargar(
            conn,
            "regiones",
            registros,
            "https://www.infosubvenciones.es/bdnstrans/api/regiones",
        )

        assert resultado["nuevos"] == len(registros) == 153
        with conn.cursor() as cur:
            cur.execute("SELECT id, id_padre, nivel FROM regiones WHERE valid_to IS NULL")
            filas = cur.fetchall()
        assert len(filas) == 153
        ids_cargados = {id_ for id_, _id_padre, _nivel in filas}
        for id_, id_padre, nivel in filas:
            assert nivel is not None
            if id_padre is not None:
                assert id_padre in ids_cargados
        raices = [f for f in filas if f[1] is None]
        assert len(raices) == 30


def _arbol_valido() -> list[dict]:
    """Árbol pequeño y válido: dos raíces con hijos y dos raíces sueltas --
    6 filas en total, para que tumbar una sola raíz (5 de 6 = 83%) quede
    claramente por encima de `UMBRAL_MERMA` (80%) y el lote llegue de
    verdad a la comprobación de jerarquía en vez de rechazarse antes por
    `LoteMenguado`."""
    return [
        {"id": 1, "descripcion": "Raíz A", "id_padre": None, "nivel": 0},
        {"id": 2, "descripcion": "Hija A1", "id_padre": 1, "nivel": 1},
        {"id": 3, "descripcion": "Hija A2", "id_padre": 1, "nivel": 1},
        {"id": 4, "descripcion": "Raíz B", "id_padre": None, "nivel": 0},
        {"id": 5, "descripcion": "Raíz C", "id_padre": None, "nivel": 0},
        {"id": 6, "descripcion": "Raíz D", "id_padre": None, "nivel": 0},
    ]


_COLUMNAS_REGIONES = _COLUMNAS_COMUNES + ("id_padre", "nivel")


def _filas_regiones(conn) -> list[dict]:
    """Como `_filas`, pero también trae `id_padre` y `nivel`: son
    precisamente las columnas que el defecto D3 puede corromper en
    silencio, así que la comparación de "tabla intacta" tiene que
    cubrirlas."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT {} FROM regiones ORDER BY id, valid_from").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in _COLUMNAS_REGIONES)
            )
        )
        columnas = [d.name for d in cur.description]
        return [dict(zip(columnas, fila)) for fila in cur.fetchall()]


@pytest.mark.db
class TestJerarquiaRota:
    """D3: nada comprobaba la jerarquía en tiempo de ejecución. `cargar`
    escribe `id_padre` y nunca lo lee, así que un lote que tumba un padre
    sin tumbar a sus hijos dejaba un subárbol huérfano -- en silencio, con
    un dict de contadores de aspecto saludable. Ver el comentario de
    `migraciones/0002_taxonomias.sql` sobre por qué esto no puede ser una
    FOREIGN KEY."""

    def test_tumbar_un_padre_sin_tumbar_sus_hijos_lanza_y_no_escribe_nada(self, conn):
        """El caso que motiva la guarda: un lote que omite la raíz A pero
        mantiene a sus dos hijas los deja apuntando a un id_padre que ya
        no tiene fila vigente. Lo importante no es solo que lance: es que
        la tabla -- id_padre y nivel incluidos -- sigue intacta después,
        igual que exige `test_lote_menguado_lanza_y_no_escribe_nada` para
        el otro tipo de pérdida silenciosa."""
        arbol = _arbol_valido()
        cargar(conn, "regiones", arbol, SOURCE_URL)
        antes = _filas_regiones(conn)

        sin_la_raiz_a = [r for r in arbol if r["id"] != 1]
        # No basta con asumir que el lote pasa el umbral de merma: se
        # comprueba, para que este test falle por la razón correcta (jerarquía
        # rota) y no por LoteMenguado si alguien cambia el tamaño del árbol.
        assert len(sin_la_raiz_a) >= UMBRAL_MERMA * len(arbol)

        with pytest.raises(JerarquiaRota):
            cargar(conn, "regiones", sin_la_raiz_a, SOURCE_URL)

        assert _filas_regiones(conn) == antes

    def test_carga_completa_de_regiones_no_lanza(self, conn):
        """Un árbol completo y consistente no debe disparar la guarda."""
        resultado = cargar(conn, "regiones", _arbol_valido(), SOURCE_URL)

        assert resultado == {
            "nuevos": 6,
            "modificados": 0,
            "sin_cambios": 0,
            "tombstones": 0,
        }

    def test_hijo_con_id_padre_nunca_presente_se_rechaza(self, conn):
        """No hace falta un tombstoning previo para violar la jerarquía: un
        lote que trae de entrada un hijo cuyo id_padre no corresponde a
        ningún id -- ni siquiera dentro del propio lote -- tiene que
        rechazarse igual, en la carga inicial."""
        con_padre_fantasma = [
            {"id": 1, "descripcion": "Raíz A", "id_padre": None, "nivel": 0},
            {"id": 2, "descripcion": "Hija fantasma", "id_padre": 999, "nivel": 1},
        ]

        with pytest.raises(JerarquiaRota):
            cargar(conn, "regiones", con_padre_fantasma, SOURCE_URL)

        assert _filas(conn, "regiones") == []

    def test_un_lote_sin_la_clave_id_padre_no_apaga_la_comprobacion(self, conn):
        """La puerta no puede decidirse mirando la forma del lote. Un
        aplanador que dejara de emitir las claves nulas -- `id_padre: None`
        en las raíces -- produciría un primer registro sin la clave, y con
        eso bastaba para que la comprobación no llegara a ejecutarse: el
        huérfano de la segunda fila entraba y se confirmaba en silencio.
        La puerta tiene que depender de las columnas reales de la tabla,
        que no pueden desincronizarse del esquema."""
        raiz_sin_la_clave = [
            {"id": 1, "descripcion": "Raíz A", "nivel": 0},
            {"id": 2, "descripcion": "Hija fantasma", "id_padre": 999, "nivel": 1},
        ]
        assert "id_padre" not in raiz_sin_la_clave[0]

        with pytest.raises(JerarquiaRota, match="huérfana"):
            cargar(conn, "regiones", raiz_sin_la_clave, SOURCE_URL)

        assert _filas(conn, "regiones") == []

    def test_regiones_comprueba_la_jerarquia_aunque_ningun_registro_traiga_id_padre(
        self, conn, monkeypatch
    ):
        """El gemelo de `test_finalidades_no_ejecuta_la_comprobacion_de_
        jerarquia`: `regiones` tiene columna `id_padre`, así que la
        comprobación se ejecuta siempre, incluso si el lote entrante no
        trae la clave en ningún registro.

        Ese caso extremo -- que `id_padre` desapareciera de todos los
        registros -- no es el silencioso: si se lo llevara por delante
        también a `nivel`, la carga reventaría contra el NOT NULL de la
        columna, y si `nivel` sobreviviera, las hijas entrarían como
        raíces con nivel 1, 2 y 3 y las cazaría la comprobación de nivel.
        Las dos salidas son ruidosas, pero las dos dependen de que la
        puerta esté abierta: si mirase el lote, estaría cerrada justo
        aquí. Por eso se comprueba que la comprobación *corre*, no solo
        que no falla."""
        llamadas = []
        original = taxonomias._verificar_jerarquia

        def espia(cur, tabla, tabla_sql):
            llamadas.append(tabla)
            return original(cur, tabla, tabla_sql)

        monkeypatch.setattr(taxonomias, "_verificar_jerarquia", espia)

        sin_la_clave = [
            {"id": 1, "descripcion": "Raíz A", "nivel": 0},
            {"id": 4, "descripcion": "Raíz B", "nivel": 0},
        ]

        resultado = cargar(conn, "regiones", sin_la_clave, SOURCE_URL)

        assert resultado["nuevos"] == 2
        assert llamadas == ["regiones"]

    def test_un_ciclo_sin_raiz_se_rechaza(self, conn):
        """Dos filas que se apuntan entre sí pasan la comprobación de
        huérfanos: cada una tiene un padre vigente. No hay ids duplicados,
        sobreviven las dos filas vigentes, y ambas cuentan como
        `modificados`; sin la comprobación de `nivel` el ciclo se
        confirmaba y cualquier recorrido recursivo aguas abajo daría
        vueltas para siempre. `nivel` estrictamente creciente es imposible
        en un ciclo, así que comprobarlo lo caza como consecuencia."""
        arbol = [
            {"id": 1, "descripcion": "Raíz", "id_padre": None, "nivel": 0},
            {"id": 2, "descripcion": "Hija", "id_padre": 1, "nivel": 1},
        ]
        cargar(conn, "regiones", arbol, SOURCE_URL)
        antes = _filas_regiones(conn)

        ciclo = [
            {"id": 1, "descripcion": "Raíz", "id_padre": 2, "nivel": 0},
            {"id": 2, "descripcion": "Hija", "id_padre": 1, "nivel": 1},
        ]
        # Que falle por la razón correcta: los dos ids siguen vigentes, así
        # que no puede rechazarlo la guarda de merma, y cada id_padre tiene
        # fila vigente, así que tampoco la de huérfanos.
        assert {r["id"] for r in ciclo} == {r["id"] for r in arbol}

        with pytest.raises(JerarquiaRota, match="nivel"):
            cargar(conn, "regiones", ciclo, SOURCE_URL)

        assert _filas_regiones(conn) == antes

    def test_re_enraizar_una_fila_conservando_su_nivel_se_rechaza(self, conn):
        """`nivel` se escribía y no se leía nunca, así que una fila podía
        pasar a ser raíz (`id_padre` -> NULL) conservando `nivel: 1` y nada
        lo notaba: la fila queda descrita a la vez como raíz y como hija de
        alguien. Toda raíz vigente tiene que tener `nivel = 0`."""
        arbol = _arbol_valido()
        cargar(conn, "regiones", arbol, SOURCE_URL)
        antes = _filas_regiones(conn)

        re_enraizada = [
            {**r, "id_padre": None} if r["id"] == 2 else r for r in _arbol_valido()
        ]
        assert re_enraizada[1] == {
            "id": 2,
            "descripcion": "Hija A1",
            "id_padre": None,
            "nivel": 1,
        }

        with pytest.raises(JerarquiaRota, match="nivel"):
            cargar(conn, "regiones", re_enraizada, SOURCE_URL)

        assert _filas_regiones(conn) == antes

    def test_re_enraizar_una_fila_actualizando_su_nivel_se_acepta(self, conn):
        """La cara contraria: una fila que deja de tener padre y pasa a
        `nivel: 0` es una reorganización legítima del árbol y tiene que
        aplicarse. La comprobación mira la coherencia entre `id_padre` y
        `nivel`, no congela la forma del árbol."""
        cargar(conn, "regiones", _arbol_valido(), SOURCE_URL)

        re_enraizada = [
            {**r, "id_padre": None, "nivel": 0} if r["id"] == 2 else r
            for r in _arbol_valido()
        ]

        resultado = cargar(conn, "regiones", re_enraizada, SOURCE_URL)

        assert resultado == {
            "nuevos": 0,
            "modificados": 1,
            "sin_cambios": 5,
            "tombstones": 0,
        }

    def test_finalidades_no_ejecuta_la_comprobacion_de_jerarquia(self, conn, monkeypatch):
        """Las siete dimensiones planas no llevan `id_padre`: `cargar` no
        debe ni siquiera emitir la consulta de jerarquía para ellas, no
        solo evitar que falle -- la comprobación es cara (una subconsulta
        NOT EXISTS por tabla) y no tiene nada que comprobar donde no hay
        jerarquía."""
        llamadas = []
        original = taxonomias._verificar_jerarquia

        def espia(cur, tabla, tabla_sql):
            llamadas.append(tabla)
            return original(cur, tabla, tabla_sql)

        monkeypatch.setattr(taxonomias, "_verificar_jerarquia", espia)

        resultado = cargar(conn, "finalidades", _finalidades(), SOURCE_URL)

        assert resultado["nuevos"] == 21
        assert llamadas == []


#: Recuento de registros de cada dimensión, tal como los devolvió la API el
#: 11 de septiembre de 2026 y quedaron capturados en tests/fixtures/. Para
#: `regiones` es el número de nodos del árbol *aplanado* (153), no el de
#: raíces (30): es lo que `cargar` recibe.
CONTEOS_ESPERADOS = {
    "finalidades": 21,
    "instrumentos": 6,
    "actividades": 22,
    "regiones": 153,
    "beneficiarios": 5,
    "objetivos": 186,
    "reglamentos": 9,
    "sectores": 24,
}


def _servidor_de_fixtures(pedidas: list | None = None):
    """MockTransport que sirve las ocho taxonomías por ruta, desde
    tests/fixtures/. Enrutar por ruta (y no devolver siempre el mismo
    cuerpo) es lo que hace que el test distinga las ocho tablas: un
    `cargar_todas` que pidiera dos veces el mismo endpoint, o que
    escribiera todo en la misma tabla, fallaría aquí."""

    def handler(request):
        nombre = request.url.path.rsplit("/", 1)[-1]
        if pedidas is not None:
            pedidas.append(nombre)
        return httpx.Response(
            200, content=(FIXTURES / f"{nombre}.json").read_bytes()
        )

    return handler


@pytest.mark.db
class TestCargarTodas:
    """`cargar_todas` es el único código que une la unidad 3 (fuente) con la
    unidad 4 (almacenamiento), y hasta aquí no tenía cobertura alguna: la
    forma del registro de cinco de las ocho tablas descansaba en una única
    ejecución en vivo."""

    def test_carga_las_ocho_dimensiones_con_su_forma_y_su_procedencia(self, conn):
        completadas = []
        pedidas: list = []

        with Cliente(
            transport=httpx.MockTransport(_servidor_de_fixtures(pedidas)),
            reintentos=1,
        ) as cliente:
            resultados = cargar_todas(
                conn,
                cliente,
                al_completar=lambda tabla, contadores: completadas.append(
                    (tabla, contadores)
                ),
            )

        # Las ocho, cada una una vez, en el orden declarado y secuencialmente.
        assert pedidas == list(bdns.TAXONOMIAS)
        assert list(resultados) == list(bdns.TAXONOMIAS)
        assert [tabla for tabla, _ in completadas] == list(bdns.TAXONOMIAS)

        for tabla, esperado in CONTEOS_ESPERADOS.items():
            assert resultados[tabla]["nuevos"] == esperado, tabla
            filas = _filas(conn, tabla)
            assert len(filas) == esperado, tabla
            assert all(f["valid_to"] is None for f in filas), tabla
            # La forma del registro: `descripcion` es la clave que
            # `_insertar` lee de cada registro de las ocho tablas. Cinco de
            # ellas no estaban verificadas offline hasta ahora.
            assert all(f["descripcion"] for f in filas), tabla
            assert all(f["parser_version"] == PARSER_VERSION for f in filas), tabla
            # Procedencia: la URL guardada debe reproducir la petición que
            # se hizo de verdad, `vpd=GE` incluido. No porque el valor
            # seleccione una vertical -- medido el 12-09-2026, `vpd=GE` y
            # `vpd=` devuelven bytes idénticos, así que no selecciona nada
            # --, sino por replayabilidad: omitir el parámetro entero
            # devuelve 400 en `finalidades`, de modo que la URL sin él no
            # describe una petición que pueda repetirse.
            for fila in filas:
                assert "vpd=GE" in fila["source_url"], tabla
                assert fila["source_url"].startswith(
                    bdns.url_taxonomia(tabla)
                ), tabla

        # La rama de aplanado: solo `regiones` pasa por aplanar_regiones, y
        # su jerarquía tiene que haber llegado a la tabla.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM regiones "
                "WHERE valid_to IS NULL AND id_padre IS NULL"
            )
            (raices,) = cur.fetchone()
            cur.execute("SELECT max(nivel) FROM regiones WHERE valid_to IS NULL")
            (profundidad,) = cur.fetchone()
        assert raices == 30
        assert profundidad == 3

    def test_un_fallo_a_mitad_no_esconde_las_tablas_que_si_se_cargaron(self, conn):
        """`cargar` confirma por tabla, así que lo cargado antes de un fallo
        es estado real y duradero. Si los contadores solo se informan al
        final, la excepción se lleva por delante el informe entero y el
        operador no se entera de qué llegó a aplicarse -- que es justo lo
        que un sistema auditable no puede permitirse."""
        completadas = []

        def servidor(request):
            nombre = request.url.path.rsplit("/", 1)[-1]
            if nombre == "regiones":  # la 4.ª de las 8
                return httpx.Response(500, content=b"Internal Server Error")
            return httpx.Response(
                200, content=(FIXTURES / f"{nombre}.json").read_bytes()
            )

        with Cliente(transport=httpx.MockTransport(servidor), reintentos=1) as cliente:
            with pytest.raises(RespuestaInvalida):
                cargar_todas(
                    conn,
                    cliente,
                    al_completar=lambda tabla, contadores: completadas.append(
                        (tabla, contadores)
                    ),
                )

        assert [tabla for tabla, _ in completadas] == [
            "finalidades",
            "instrumentos",
            "actividades",
        ]
        assert dict(completadas)["actividades"]["nuevos"] == 22
        # Y esas tres están de verdad en la base, confirmadas.
        assert len(_filas(conn, "actividades")) == 22
        assert _filas(conn, "regiones") == []


@pytest.mark.db
class TestCoherenciaTemporal:
    """0003 añade CHECK (valid_to IS NULL OR valid_to >= valid_from) a las
    ocho tablas."""

    @pytest.mark.parametrize("tabla", bdns.TAXONOMIAS)
    def test_una_version_no_puede_cerrarse_antes_de_abrirse(self, conn, tabla):
        """Un intervalo invertido no rompe ninguna consulta: el estado
        actual se lee con `valid_to IS NULL`, así que una versión que dejó
        de valer antes de empezar a valer se queda ahí, descriptible y sin
        que nada la contradiga. La restricción es lo que convierte esa
        imposibilidad temporal en un error en vez de en un dato.

        Se comprueban las ocho tablas: la restricción se añade tabla por
        tabla, así que olvidar una es el modo de fallo probable."""
        registro = {"id": 1, "descripcion": "X"}
        if tabla == "regiones":
            registro = {"id": 1, "descripcion": "X", "id_padre": None, "nivel": 0}
        cargar(conn, tabla, [registro], SOURCE_URL)

        with conn.cursor() as cur:
            with pytest.raises(psycopg.errors.CheckViolation):
                cur.execute(
                    sql.SQL(
                        "UPDATE {} SET valid_to = valid_from - interval '1 second'"
                    ).format(sql.Identifier(tabla))
                )
        conn.rollback()

    def test_cerrar_una_version_en_el_mismo_instante_es_legal(self, conn):
        """`>=` y no `>`: `now()` es el instante de inicio de la
        transacción, así que una fila insertada y cerrada dentro de la
        misma recibe el mismo timestamptz en ambas columnas. Con `>`, el
        propio versionado sería ilegal."""
        cargar(conn, "finalidades", [{"id": 1, "descripcion": "X"}], SOURCE_URL)

        with conn.cursor() as cur:
            cur.execute("UPDATE finalidades SET valid_to = valid_from")
        conn.commit()

        (fila,) = _filas(conn, "finalidades")
        assert fila["valid_to"] == fila["valid_from"]
