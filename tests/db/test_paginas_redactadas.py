"""Capa L0 para concesiones: serialización canónica, hash de contenido y
almacén append-only por página.

Los seis criterios de la unidad 2 viven aquí y en tests/fuentes/test_bdns.py. Cada
uno tiene que poder fallar; donde el criterio es "una guarda existe", el
test comprueba que la guarda *rechaza*, no solo que el camino feliz pasa.

Ver docs/superpowers/specs/ingestion/07-layers.md y 05-scope-rules.md.
"""

import hashlib
import inspect
import json

import httpx
import psycopg
import pytest

from tests.apoyo import servidor_concesiones
# `cliente_con` vive en test_bdns.py y se importa en vez de copiarse: es el
# mismo protocolo de cliente de prueba y dos copias podrían divergir.
from tests.fuentes.test_bdns import cliente_con

from boe_agent.comandos.ingesta_de_un_dia import ingerir_dia
from boe_agent.db import paginas_redactadas
from boe_agent.db.paginas_redactadas import (
    PARSER_VERSION,
    CoberturaIrreconciliable,
    PaginaIncoherente,
    PersonaFisicaEnL0,
    RegistroL0,
    cobertura,
    guardar_pagina,
    hash_canonico,
    leer_ventana,
    serializar_canonico,
)
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import BeneficiarioAusente, VentanaVacia
from boe_agent.red.cliente import BloqueoWAF

VENTANA = servidor_concesiones.DIA.isoformat()
SOURCE_URL = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?page=0&pageSize=200&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
)

UNA_ORGANIZACION = {"id": 1, "beneficiario": "A28000000 ORG UNO", "importe": 10.5}
OTRA_ORGANIZACION = {"id": 2, "beneficiario": "B28000001 ORG DOS", "importe": 20.0}
UNA_PERSONA_FISICA = {"id": 3, "beneficiario": "****1234* NOMBRE APELLIDO"}


def dia_de(cuantos: int) -> list[dict]:
    """El día de la fixture con exactamente `cuantos` registros.

    Por debajo de 600 recorta por el final, que es como encoge un día en la
    fuente -- lo que desaparece son concesiones, no las primeras--; por
    encima añade organizaciones sintéticas al final, que es la forma
    medida en que un día crece (+13,9 % en 24 horas ocho días después de
    la fecha de concesión).

    Las añadidas son organizaciones y no personas físicas a propósito:
    mover a la vez el total declarado y el número de descartes haría que un
    test no pudiera decir cuál de las dos cosas disparó la escritura. Cada
    una lleva su propio `id` -- `recorrer_dia` comprueba que dos páginas no
    empiecen por el mismo registro -- y hereda el `fechaConcesion` de la
    fixture, que `_verificar_dia` exige que sea el día pedido."""
    registros = servidor_concesiones.registros_del_dia()
    if cuantos <= len(registros):
        return registros[:cuantos]
    plantilla = next(r for r in registros if not r["beneficiario"].startswith("*"))
    return registros + [
        {
            **plantilla,
            "id": 999_000_000 + i,
            "codConcesion": f"SINTETICOTARDIO{i}",
            "beneficiario": f"A990{i:05d} ORG TARDIA {i}",
        }
        for i in range(cuantos - len(registros))
    ]


def cobertura_esperada(registros: list[dict], *, paginas: int, page_size: int) -> dict:
    """La cobertura que `cobertura()` debería declarar para ese día.

    Las cifras se derivan de los registros y no se escriben a mano: un día
    recortado a 500 tiene un reparto de personas físicas que solo sale de
    mirar la fixture, y una constante copiada envejecería en silencio en
    cuanto la fixture cambiase."""
    organizaciones = [r for r in registros if not r["beneficiario"].strip().startswith("*")]
    return {
        "paginas": paginas,
        "page_size": page_size,
        "total_elements": len(registros),
        "registros": len(organizaciones),
        "descartados": len(registros) - len(organizaciones),
        "recibidos": len(registros),
    }


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0004)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


_COLUMNAS = (
    "fuente",
    "endpoint",
    "ventana",
    "page_size",
    "pagina",
    "total_elements",
    "fetched_at",
    "contenido",
    "content_hash",
    "registros",
    "registros_descartados",
    "source_url",
    "parser_version",
)


def _filas(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {', '.join(_COLUMNAS)} FROM l0_paginas "
            f"ORDER BY ventana, pagina, fetched_at, id"
        )
        columnas = [d.name for d in cur.description]
        return [dict(zip(columnas, fila)) for fila in cur.fetchall()]


def _guardar(
    conn,
    registros,
    *,
    pagina=0,
    descartados=0,
    source_url=SOURCE_URL,
    page_size=200,
    total_elements=None,
):
    """`total_elements` por defecto es lo que trajo esta página: en los
    tests de una sola página la ventana entera cabe en ella, que es lo que
    las restricciones de la tabla exigen."""
    return guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=VENTANA,
        page_size=page_size,
        pagina=pagina,
        total_elements=(
            len(registros) + descartados if total_elements is None else total_elements
        ),
        registros=registros,
        descartados=descartados,
        source_url=source_url,
    )


class EspiaSQL:
    """Registra cada sentencia que se ejecuta contra Postgres.

    "Cero INSERT" es la afirmación del criterio 5, y contar filas no la
    demuestra: un INSERT seguido de un DELETE deja el mismo recuento. Lo
    que se comprueba aquí es que la sentencia no llega a emitirse."""

    def __init__(self, monkeypatch):
        self.sentencias: list[str] = []
        original = psycopg.Cursor.execute

        def espiar(cur, query, params=None, **kwargs):
            self.sentencias.append(
                query if isinstance(query, str) else query.as_string(cur)
            )
            return original(cur, query, params, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", espiar)

    def de_tipo(self, verbo: str) -> list[str]:
        return [s for s in self.sentencias if s.lstrip().upper().startswith(verbo)]


class TestSerializarCanonico:
    """Criterio 6: el serializador es determinista. Es de carga ahora que
    el hash es sobre *nuestra* serialización y no sobre los bytes de la
    respuesta: si el mismo contenido produjera bytes distintos, cada
    re-ejecución parecería una corrección y L0 crecería sin límite
    fabricando eventos de cambio que nunca ocurrieron."""

    def test_el_orden_de_las_claves_no_cambia_los_bytes(self):
        uno = [{"id": 1, "beneficiario": "A ORG", "importe": 10.5}]
        otro = [{"importe": 10.5, "beneficiario": "A ORG", "id": 1}]

        assert serializar_canonico(uno) == serializar_canonico(otro)
        assert hash_canonico(serializar_canonico(uno)) == hash_canonico(
            serializar_canonico(otro)
        )

    def test_el_dia_entero_serializa_igual_con_las_claves_barajadas(self):
        """El caso pequeño puede pasar por casualidad; este recorre los 600
        registros reales con sus 19 claves invertidas una a una."""
        registros = servidor_concesiones.registros_del_dia()
        barajados = [dict(reversed(list(r.items()))) for r in registros]
        assert [list(r) for r in barajados] != [list(r) for r in registros]

        assert serializar_canonico(barajados) == serializar_canonico(registros)

    def test_el_orden_de_los_registros_si_importa(self):
        """La posición dentro de la página forma parte de lo que se
        almacena: el serializador no debe ordenar los registros. Si los
        ordenara, dos páginas distintas de la misma fuente podrían hashear
        igual y una corrección que solo cambiase el orden se perdería."""
        assert serializar_canonico(
            [UNA_ORGANIZACION, OTRA_ORGANIZACION]
        ) != serializar_canonico([OTRA_ORGANIZACION, UNA_ORGANIZACION])

    def test_no_escapa_los_caracteres_no_ascii(self):
        """`ensure_ascii=False`: lo que se guarda y lo que se hashea son
        los mismos bytes UTF-8. Con el escapado por defecto, "ESPAÑA"
        ocuparía `ESPA\\u00d1A` y el texto almacenado dejaría de parecerse
        al que devolvió la fuente."""
        canonico = serializar_canonico([{"descripcion": "ES - ESPAÑA "}])
        assert "ESPAÑA" in canonico
        assert "\\u" not in canonico

    def test_conserva_los_artefactos_del_servidor(self):
        """"Store what the source said": el espacio final de
        `"ES - ESPAÑA "` sobrevive a la serialización."""
        assert '"ES - ESPAÑA "' in serializar_canonico([{"x": "ES - ESPAÑA "}])


@pytest.mark.db
class TestGuardarPagina:
    def test_guarda_una_pagina_con_su_linaje(self, conn):
        estado = _guardar(conn, [UNA_ORGANIZACION, OTRA_ORGANIZACION], descartados=7)

        assert estado == "nueva"
        (fila,) = _filas(conn)
        assert fila["fuente"] == "bdns"
        assert fila["endpoint"] == "concesiones/busqueda"
        assert fila["ventana"] == VENTANA
        assert fila["pagina"] == 0
        assert fila["registros"] == 2
        assert fila["registros_descartados"] == 7
        assert fila["source_url"] == SOURCE_URL
        assert fila["parser_version"] == PARSER_VERSION
        assert fila["fetched_at"] is not None

    def test_el_texto_guardado_son_exactamente_los_bytes_hasheados(self, conn):
        """La razón de que la columna sea `text` y no `jsonb`. jsonb
        reordena claves y descarta espacio insignificante, así que los
        bytes que devolvería no serían los que se hashearon y cada
        re-ejecución parecería un cambio. Se comprueba recalculando el
        sha256 sobre lo que vuelve de Postgres, no sobre lo que se
        mandó."""
        # Solo organizaciones: la guarda de L0 rechaza -- con razón -- una
        # página que traiga personas físicas, y la primera versión de este
        # test cortaba los 50 primeros registros de la fixture sin filtrar.
        registros = [
            r
            for r in servidor_concesiones.registros_del_dia()
            if not r["beneficiario"].startswith("*")
        ][:50]
        _guardar(conn, registros, descartados=3)

        (fila,) = _filas(conn)
        recalculado = hashlib.sha256(fila["contenido"].encode("utf-8")).hexdigest()
        assert recalculado == fila["content_hash"]
        assert fila["contenido"] == serializar_canonico(registros)
        assert json.loads(fila["contenido"]) == registros

    def test_una_columna_jsonb_se_detecta_al_escribir_y_no_meses_despues(
        self, conn, monkeypatch
    ):
        """El error que la migración existe para impedir, reproducido: la
        misma tabla con `contenido` en `jsonb`. jsonb reordena claves y
        descarta espacio insignificante, así que devuelve un JSON
        equivalente pero no los bytes que se hashearon.

        Lo importante es *cuándo* se nota. Sin esta guarda, nada falla al
        escribir: el INSERT funciona, `content_hash` se guarda, y la
        comparación de "sin cambios" sigue dando bien porque compara
        contra el hash almacenado y no contra el texto. El criterio 5
        seguiría en verde. El fallo aparecería en la unidad 4, al replayar
        L0 y encontrar unos bytes cuyo sha256 no cuadra con el registrado,
        sin saber cuál de los dos miente."""
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE l0_jsonb (LIKE l0_paginas INCLUDING ALL)"
            )
            cur.execute(
                "ALTER TABLE l0_jsonb ALTER COLUMN contenido "
                "TYPE jsonb USING contenido::jsonb"
            )
        conn.commit()
        monkeypatch.setattr(paginas_redactadas, "TABLA", "l0_jsonb")

        with pytest.raises(paginas_redactadas.ContenidoAlterado, match="jsonb"):
            _guardar(conn, [UNA_ORGANIZACION, OTRA_ORGANIZACION], descartados=1)

        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM l0_jsonb")
            (filas,) = cur.fetchone()
        assert filas == 0

    def test_una_pagina_sin_supervivientes_se_guarda_con_sus_descartes(self, conn):
        """Una página entera de personas físicas deja cero supervivientes.
        Tiene que guardarse igualmente: si no, se perdería el descarte y el
        día parecería tener menos registros de los que la fuente publicó.
        En 2025-12-01 (~94 % personas físicas) habrá páginas así."""
        estado = _guardar(conn, [], descartados=200)

        assert estado == "nueva"
        (fila,) = _filas(conn)
        assert fila["registros"] == 0
        assert fila["registros_descartados"] == 200
        assert fila["contenido"] == "[]"

    def test_una_pagina_ni_con_registros_ni_con_descartes_se_rechaza(self, conn):
        """Guardar una fila de L0 que no representa ningún registro es
        registrar una petición que no trajo nada como si fuera dato.

        Sale **cruda**, no envuelta en `PaginaIncoherente`: `recorrer_dia`
        nunca entrega una página vacía, así que llegar aquí con cero
        registros y cero descartes solo puede ser un fallo de quien llama.
        Ver `_CHECKS_DE_LA_FUENTE`."""
        with pytest.raises(psycopg.errors.CheckViolation):
            _guardar(conn, [], descartados=0)

        conn.rollback()
        assert _filas(conn) == []

    def test_una_persona_fisica_en_el_lote_lanza_y_no_escribe_nada(self, conn):
        """La última línea, y la que importa. El filtro corre en la fuente;
        esta guarda comprueba, sobre los bytes que están a punto de
        escribirse, que efectivamente corrió. Un filtro desconectado por un
        refactor, un llamante que pasa `pagina.registros` sin filtrar o un
        orden de operaciones invertido acaban todos aquí.

        Comprueba el texto serializado y no la lista de entrada a
        propósito: la propiedad que se protege es "esto no llega a disco",
        así que lo que hay que mirar es exactamente lo que iría a disco."""
        with pytest.raises(PersonaFisicaEnL0):
            _guardar(
                conn,
                [UNA_ORGANIZACION, UNA_PERSONA_FISICA, OTRA_ORGANIZACION],
                descartados=0,
            )

        assert _filas(conn) == []

    def test_un_registro_sin_beneficiario_lanza_y_no_escribe_nada(self, conn):
        """Falla cerrado también aquí: si el campo desapareciera, la guarda
        no puede responder "entonces no hay ninguna persona física"."""
        with pytest.raises(BeneficiarioAusente):
            _guardar(conn, [{"id": 1, "importe": 3.0}], descartados=0)

        assert _filas(conn) == []

    def test_reguardar_el_mismo_contenido_no_emite_ningun_insert(self, conn, monkeypatch):
        """Criterio 5. `fetched_at` es parte del grano, así que un INSERT de
        más no choca contra ninguna restricción: pasaría inadvertido y
        triplicaría el almacén en cada re-backfill. Se comprueba a la vez
        que no se emite la sentencia, que no aparece la fila y que el
        `fetched_at` de la que ya estaba no se ha movido."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=5)
        antes = _filas(conn)

        espia = EspiaSQL(monkeypatch)
        estado = _guardar(conn, [UNA_ORGANIZACION], descartados=5)

        assert estado == "sin_cambios"
        assert espia.de_tipo("INSERT") == []
        assert espia.de_tipo("UPDATE") == []
        assert _filas(conn) == antes

    def test_el_espia_veria_el_insert_de_una_pagina_nueva(self, conn, monkeypatch):
        """El test de arriba solo prueba algo si el espía es capaz de ver
        un INSERT cuando lo hay. Sin esto, un espía roto -- que no
        interceptara nada -- haría pasar el criterio 5 siempre."""
        espia = EspiaSQL(monkeypatch)
        _guardar(conn, [UNA_ORGANIZACION], descartados=5)

        assert len(espia.de_tipo("INSERT")) == 1

    def test_un_contenido_distinto_anade_una_version_sin_tocar_la_anterior(self, conn):
        """L0 es append-only: una corrección en la fuente añade una
        observación, no sustituye la anterior. Es el único registro que
        quedará de que el dato cambió -- BDNS solo enseña el presente."""
        # `total_elements` se fija a mano en las dos llamadas. Por defecto
        # `_guardar` lo deriva de los registros, así que el contenido nuevo
        # movería también el total declarado y la escritura podría venir
        # de cualquiera de las dos cosas: el test dejaría de poder
        # distinguir "se compara el contenido" de "se compara el total", y
        # una comparación que se olvidara del hash seguiría en verde.
        _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=100)
        antes = _filas(conn)

        estado = _guardar(
            conn, [UNA_ORGANIZACION, OTRA_ORGANIZACION], descartados=5,
            total_elements=100,
        )

        assert estado == "modificada"
        filas = _filas(conn)
        assert len(filas) == 2
        assert filas[0] == antes[0]
        assert filas[0]["content_hash"] != filas[1]["content_hash"]
        assert json.loads(filas[0]["contenido"]) == [UNA_ORGANIZACION]

    def test_un_descarte_distinto_con_el_mismo_contenido_anade_observacion(self, conn):
        """El defecto que esto existe para excluir: `content_hash` cubre el
        texto de los supervivientes y nada más, así que comparar solo el
        hash deja `registros_descartados` fuera de la decisión de escribir.
        Una página cuyas organizaciones no se mueven pero cuyo número de
        personas físicas descartadas sí, se registraba como `sin_cambios`
        y la cifra de cobertura se quedaba vieja en disco.

        No es una cifra interna: `05-scope-rules.md` pide el descarte por
        día precisamente para que un titular pueda declarar su propia
        cobertura ("de los N registros del día, M eran personas físicas
        excluidas por alcance"). Con el descarte viejo, esa frase es falsa
        mientras todas las guardas informan de salud.

        Lo correcto en una capa append-only es una observación nueva: son
        dos momentos distintos y los dos son ciertos."""
        # `total_elements` fijo en las dos llamadas, y a mano: por defecto
        # `_guardar` lo deriva de los descartes, de modo que subir el
        # descarte subiría también el total declarado y la escritura
        # podría venir de cualquiera de los dos. Desde que la comparación
        # mira también el total (unidad 3), sin fijarlo este test pasaría
        # igual con `registros_descartados` fuera de la comparación --
        # comprobado mutando el código --, que es exactamente la clase de
        # test satisfecho mientras la propiedad que protege se incumple.
        _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=100)

        estado = _guardar(conn, [UNA_ORGANIZACION], descartados=99, total_elements=100)

        assert estado == "recontada"
        vieja, nueva = _filas(conn)
        # Que falle por la razón correcta: el contenido es idéntico, así
        # que lo único que puede haber disparado la escritura es el
        # descarte.
        assert vieja["content_hash"] == nueva["content_hash"]
        assert vieja["contenido"] == nueva["contenido"]
        assert vieja["total_elements"] == nueva["total_elements"] == 100
        assert (vieja["registros_descartados"], nueva["registros_descartados"]) == (
            5,
            99,
        )

    def test_recontada_y_modificada_no_se_confunden(self, conn):
        """Dos hechos distintos que un solo contador mezclaría. "La fuente
        corrigió el contenido de esta página" y "los mismos supervivientes
        con otra cuenta de descartes" no son lo mismo: un operador que
        leyera `{'modificadas': 3}` concluiría que hubo tres correcciones
        de datos de concesión donde no hubo ninguna. Cuando cambian las
        dos cosas manda `modificada`, que es la afirmación más fuerte.

        El `total_elements` se fija a mano y no se mueve en ninguno de los
        cuatro pasos, para que "solo el descarte" y "solo el contenido"
        sean literalmente ciertos: con el valor por defecto, que se deriva
        de los registros y los descartes, cada paso movería también el
        total y el test no podría decir qué disparó la escritura."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=100)

        # Solo el descarte.
        assert (
            _guardar(conn, [UNA_ORGANIZACION], descartados=6, total_elements=100)
            == "recontada"
        )
        # Solo el contenido.
        assert (
            _guardar(
                conn, [UNA_ORGANIZACION, OTRA_ORGANIZACION], descartados=6,
                total_elements=100,
            )
            == "modificada"
        )
        # Las dos a la vez: manda `modificada`. Este caso hay que montarlo
        # contra la última observación, no contra la primera -- la primera
        # versión de este test cambiaba el descarte respecto de una
        # observación que ya tenía las dos organizaciones, con lo que en
        # realidad solo cambiaba una cosa y el estado correcto era
        # `recontada`.
        assert (
            _guardar(conn, [UNA_ORGANIZACION], descartados=9, total_elements=100)
            == "modificada"
        )
        assert len(_filas(conn)) == 4

    def test_un_total_declarado_distinto_anade_observacion(self, conn):
        """El defecto de la unidad 3, en su forma mínima. `total_elements`
        es lo que la **ventana entera** declara, y no entra en el hash --
        que cubre el texto de los supervivientes de *esta* página y nada
        más -- ni en el número de descartes. Una página de un día
        multipágina que crece sigue trayendo exactamente los mismos
        registros y los mismos descartes, y con la comparación limitada a
        esas dos cosas se quedaba en `sin_cambios` declarando para siempre
        el total viejo.

        Lo que eso rompe no es esta fila, sino la ventana: `cobertura`
        exige que las páginas vigentes declaren el mismo total, así que un
        día con una página vieja y otra nueva no vuelve a cuadrar por
        muchas veces que se re-pagine."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=6)

        estado = _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=9)

        assert estado == "redeclarada"
        vieja, nueva = _filas(conn)
        # Que falle por la razón correcta: el contenido y el descarte son
        # idénticos, así que lo único que puede haber disparado la
        # escritura es el total declarado.
        assert vieja["content_hash"] == nueva["content_hash"]
        assert vieja["registros_descartados"] == nueva["registros_descartados"] == 5
        assert (vieja["total_elements"], nueva["total_elements"]) == (6, 9)

    def test_redeclarada_no_se_confunde_con_recontada_ni_con_modificada(self, conn):
        """Tres hechos distintos que un solo estado mezclaría, y el motivo
        de no reutilizar `recontada`: ese nombre ya significa "los mismos
        supervivientes con otra cuenta de descartes", y un segundo
        significado encima escondería cuál de las dos cosas se movió.

        El orden de precedencia es el de la afirmación más fuerte a la más
        débil -- contenido, descartes, total declarado --, por el mismo
        motivo por el que `modificada` ya mandaba sobre `recontada`:
        `redeclarada` dice "en esta página no ha cambiado nada, solo lo que
        la ventana declara", y decirlo de una página cuyo contenido también
        cambió sería falso."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=6)

        # Solo el total de la ventana.
        assert (
            _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=9)
            == "redeclarada"
        )
        # El descarte, y de paso el total: manda `recontada`, que es lo que
        # de verdad se movió en esta página.
        assert (
            _guardar(conn, [UNA_ORGANIZACION], descartados=6, total_elements=12)
            == "recontada"
        )
        # El contenido, y de paso las otras dos: manda `modificada`.
        assert (
            _guardar(
                conn,
                [UNA_ORGANIZACION, OTRA_ORGANIZACION],
                descartados=7,
                total_elements=15,
            )
            == "modificada"
        )
        # Y las tres iguales siguen sin escribir nada.
        assert (
            _guardar(
                conn,
                [UNA_ORGANIZACION, OTRA_ORGANIZACION],
                descartados=7,
                total_elements=15,
            )
            == "sin_cambios"
        )
        assert len(_filas(conn)) == 4

    def test_reguardar_con_el_mismo_total_sigue_sin_escribir(self, conn, monkeypatch):
        """La otra cara de haber ampliado la comparación por tercera vez:
        no puede convertir una re-ejecución idéntica en una escritura. Si
        lo hiciera, el criterio 5 de la unidad 2 -- re-ejecutar es gratis --
        se cumpliría por no comparar nada, y un re-backfill del histórico
        duplicaría L0 entero."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=9)
        antes = _filas(conn)

        espia = EspiaSQL(monkeypatch)
        estado = _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=9)

        assert estado == "sin_cambios"
        assert espia.de_tipo("INSERT") == []
        assert _filas(conn) == antes

    def test_todo_estado_que_devuelve_guardar_pagina_tiene_contador(self, conn):
        """`ingerir_dia` traduce cada estado a un contador con
        `CONTADOR[estado]`, así que un estado nuevo sin entrada allí no es
        un contador que falte: es un `KeyError` en mitad de una descarga de
        215 páginas, con las anteriores ya confirmadas.

        Se comprueba ejercitando de verdad los cinco caminos y comparando
        contra las claves de `CONTADOR`, no contra una lista escrita a
        mano en este fichero: dos listas a mano envejecen juntas. La
        igualdad va en los dos sentidos -- una entrada de `CONTADOR` que
        ningún camino produzca también pone esto en rojo, porque sería un
        contador que informa de un estado que no existe."""
        estados = {
            _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=6),
            _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=6),
            _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=9),
            _guardar(conn, [UNA_ORGANIZACION], descartados=6, total_elements=9),
            _guardar(
                conn, [UNA_ORGANIZACION, OTRA_ORGANIZACION], descartados=6,
                total_elements=9,
            ),
        }

        assert estados == set(paginas_redactadas.CONTADOR)

    def test_reguardar_con_el_mismo_descarte_sigue_sin_escribir(self, conn, monkeypatch):
        """La otra cara: ampliar la comparación no puede convertir una
        re-ejecución idéntica en una escritura. Si lo hiciera, el criterio
        5 se cumpliría por no comparar nada."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=5)
        antes = _filas(conn)

        espia = EspiaSQL(monkeypatch)
        estado = _guardar(conn, [UNA_ORGANIZACION], descartados=5)

        assert estado == "sin_cambios"
        assert espia.de_tipo("INSERT") == []
        assert _filas(conn) == antes

    def test_paginas_distintas_del_mismo_dia_son_filas_distintas(self, conn):
        _guardar(conn, [UNA_ORGANIZACION], pagina=0, descartados=1)
        _guardar(conn, [OTRA_ORGANIZACION], pagina=1, descartados=2)

        filas = _filas(conn)
        assert [f["pagina"] for f in filas] == [0, 1]

    def test_el_mismo_contenido_en_otra_pagina_se_guarda_igual(self, conn):
        """El hash se compara dentro de su grano, no globalmente: dos
        páginas del mismo día podrían (en teoría) coincidir en contenido y
        las dos tienen que existir."""
        _guardar(conn, [UNA_ORGANIZACION], pagina=0, descartados=1)
        estado = _guardar(conn, [UNA_ORGANIZACION], pagina=1, descartados=1)

        assert estado == "nueva"
        assert len(_filas(conn)) == 2

    def test_conexion_en_autocommit_lanza(self, conn):
        conn.autocommit = True

        with pytest.raises(ValueError):
            _guardar(conn, [UNA_ORGANIZACION], descartados=1)


@pytest.mark.db
class TestIngerirDia:
    """Los criterios 1 a 5 de la unidad 2, de extremo a extremo sobre la
    fixture del 2026-09-03."""

    def test_el_dia_completo_queda_en_l0_sin_ninguna_persona_fisica(self, conn):
        """Criterios 1 y 2."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert resumen["recibidos"] == servidor_concesiones.TOTAL
        assert resumen["total_elements"] == servidor_concesiones.TOTAL
        assert resumen["paginas"] == 3
        assert resumen["nuevas"] == 3

        filas = _filas(conn)
        assert len(filas) == 3

        almacenados = [r for f in filas for r in json.loads(f["contenido"])]
        # Las dos mitades del criterio 2, y las dos hacen falta: un filtro
        # que descartara *todo* dejaría 0 personas físicas y no 291
        # registros; uno que no descartara nada dejaría 600.
        assert len(almacenados) == servidor_concesiones.ORGANIZACIONES
        assert not [
            r for r in almacenados if r["beneficiario"].strip().startswith("*")
        ]
        # Y lo que se guardó son los registros que sobreviven, no otros.
        esperados = [
            r
            for r in servidor_concesiones.registros_del_dia()
            if not r["beneficiario"].strip().startswith("*")
        ]
        assert almacenados == esperados

    def test_los_descartes_son_309_por_pagina_y_suman(self, conn):
        """Criterio 3: la cifra tiene que ser la correcta, no solo estar
        presente. 95 + 85 + 129 = 309; un contador que devolviera 0, o que
        repartiera el total a partes iguales, falla aquí."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        filas = _filas(conn)
        assert tuple(f["registros_descartados"] for f in filas) == (
            servidor_concesiones.DESCARTES_POR_PAGINA_200
        )
        assert sum(f["registros_descartados"] for f in filas) == (
            servidor_concesiones.PERSONAS_FISICAS
        )
        assert resumen["descartados"] == servidor_concesiones.PERSONAS_FISICAS
        # La cobertura del día sale de la tabla sin necesidad de ninguna
        # otra: 291 + 309 = 600. Se pide por `cobertura` y no con un
        # `sum(...)` a pelo porque, en cuanto una página tenga más de una
        # observación, sumar la tabla entera cuenta dos veces.
        assert cobertura(conn, ventana=VENTANA) == {
            "paginas": 3,
            "page_size": 200,
            "total_elements": servidor_concesiones.TOTAL,
            "registros": servidor_concesiones.ORGANIZACIONES,
            "descartados": servidor_concesiones.PERSONAS_FISICAS,
            "recibidos": servidor_concesiones.TOTAL,
        }

    def test_cada_fila_guarda_la_url_de_su_propia_pagina(self, conn):
        """Procedencia: la URL tiene que reproducir la petición de *esa*
        página. Guardar la del día, o la de la página 0 en las tres, haría
        irrepetible el control."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        urls = [f["source_url"] for f in _filas(conn)]
        assert len(set(urls)) == 3
        for pagina, url in enumerate(urls):
            assert f"page={pagina}" in url
            assert "pageSize=200" in url
            assert "03%2F09%2F2026" in url

    def test_un_bloqueo_del_waf_no_escribe_nada(self, conn):
        """Criterio 4. El bloqueo llega como HTML con status 200: si se
        leyera como dato, la página quedaría guardada como si estuviera
        vacía."""

        def alterar(numero, cuerpo):
            return httpx.Response(
                200,
                content=(
                    "<html><head><title>Página Rechazada</title></head></html>"
                ).encode("latin-1"),
            )

        with cliente_con(servidor_concesiones.servidor(alterar=alterar)) as cliente:
            with pytest.raises(BloqueoWAF):
                ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        assert _filas(conn) == []

    def test_un_bloqueo_a_mitad_conserva_lo_ya_confirmado(self, conn):
        """Consecuencia declarada de confirmar por página (decisión 3): un
        fallo a mitad del día deja un día parcial, y re-ejecutar lo
        completa. Lo que no puede pasar es que la página bloqueada se
        guarde."""

        def alterar(numero, cuerpo):
            if numero == 1:
                return httpx.Response(200, content=b"<html>Pagina Rechazada</html>")
            return cuerpo

        with cliente_con(servidor_concesiones.servidor(alterar=alterar)) as cliente:
            with pytest.raises(BloqueoWAF):
                ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        filas = _filas(conn)
        assert [f["pagina"] for f in filas] == [0]
        assert filas[0]["registros"] == (
            servidor_concesiones.SUPERVIVIENTES_POR_PAGINA_200[0]
        )

    def test_la_segunda_ejecucion_no_emite_ningun_insert(self, conn, monkeypatch):
        """Criterio 5: re-ejecutar es gratis. Tres comprobaciones sobre la
        misma propiedad, porque cada una sola se puede satisfacer sin que
        la propiedad se cumpla: cero INSERT emitidos, el mismo número de
        filas, y ningún `fetched_at` movido. Es el gemelo en L0 de
        `test_recarga_identica_no_toca_nada` para las taxonomías."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        antes = _filas(conn)

        espia = EspiaSQL(monkeypatch)
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert espia.de_tipo("INSERT") == []
        assert espia.de_tipo("UPDATE") == []
        assert espia.de_tipo("DELETE") == []
        assert resumen["sin_cambios"] == 3
        assert resumen["nuevas"] == 0
        assert _filas(conn) == antes
        assert [f["fetched_at"] for f in _filas(conn)] == [
            f["fetched_at"] for f in antes
        ]

    def test_una_correccion_en_una_pagina_solo_reescribe_esa_pagina(self, conn):
        """La cara contraria del criterio 5: si la fuente corrige un
        registro, esa página -- y solo esa -- gana una observación nueva.
        Un almacén que no escribiera nada nunca cumpliría "cero INSERT" de
        forma trivial."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        corregidos = servidor_concesiones.registros_del_dia()
        # Un registro de organización de la página 1 (índices 200..399).
        indice = next(
            i
            for i, r in enumerate(corregidos)
            if i >= 200 and not r["beneficiario"].startswith("*")
        )
        corregidos[indice] = {**corregidos[indice], "importe": 999999.99}

        with cliente_con(servidor_concesiones.servidor(corregidos)) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert resumen == {**resumen, "modificadas": 1, "sin_cambios": 2, "nuevas": 0}
        filas = _filas(conn)
        assert len(filas) == 4
        assert [f["pagina"] for f in filas] == [0, 1, 1, 2]
        # Las dos versiones de la página 1 conviven y la vieja conserva el
        # importe anterior: es el único sitio donde quedará constancia.
        vieja, nueva = filas[1], filas[2]
        assert vieja["fetched_at"] <= nueva["fetched_at"]
        assert json.loads(vieja["contenido"]) != json.loads(nueva["contenido"])
        assert 999999.99 not in [
            r["importe"] for r in json.loads(vieja["contenido"])
        ]
        assert 999999.99 in [r["importe"] for r in json.loads(nueva["contenido"])]

    def test_un_dia_con_paginas_de_10000_cabe_en_una_fila(self, conn):
        """El `pageSize` por defecto de producción es 10.000: el día entero
        cabe en una página y en una fila."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            resumen = ingerir_dia(conn, cliente, servidor_concesiones.DIA)

        assert resumen["paginas"] == 1
        (fila,) = _filas(conn)
        assert fila["registros"] == servidor_concesiones.ORGANIZACIONES
        assert fila["registros_descartados"] == servidor_concesiones.PERSONAS_FISICAS

    def test_un_dia_que_se_declara_vacio_lanza_y_no_escribe_nada(self, conn):
        """Cuarto invariante al grano de ventana. Lo que hacía esto grave
        no era la fila que falta, sino que el resumen volvía en ceros y
        sin error: el recorrido se declaraba completo sobre una ventana
        de la que no se sabe nada."""
        with cliente_con(servidor_concesiones.servidor([])) as cliente:
            with pytest.raises(VentanaVacia):
                ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        assert _filas(conn) == []

    def test_la_ventana_vacia_no_deja_a_cobertura_mintiendo(self, conn):
        """La interacción entre las dos capas, que es lo que hacía falso
        un mensaje de la de lectura. `cobertura` distingue "no ingerida" de
        "sin registros"; si el recorrido aceptara una ventana declarada
        vacía, esa ventana quedaría ingerida-y-sin-filas y el mensaje sería
        confiadamente falso. Rechazar en la escritura es lo que mantiene
        cierta la distinción."""
        with cliente_con(servidor_concesiones.servidor([])) as cliente:
            with pytest.raises(VentanaVacia):
                ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        with pytest.raises(CoberturaIrreconciliable, match="no se ha ingerido"):
            cobertura(conn, ventana=VENTANA)

    def test_informa_de_cada_pagina_segun_se_confirma_no_al_final(self, conn):
        """`guardar_pagina` confirma por página, así que lo escrito antes de
        un fallo es estado real y duradero. Si el informe solo se emitiera
        al devolver, la excepción se lo llevaría por delante y el operador
        no sabría qué llegó a aplicarse -- exactamente el defecto que
        `cargar_todas` ya tuvo una vez."""
        completadas: list = []

        def alterar(numero, cuerpo):
            if numero == 2:
                return httpx.Response(200, content=b"<html>Rechazada</html>")
            return cuerpo

        with cliente_con(servidor_concesiones.servidor(alterar=alterar)) as cliente:
            with pytest.raises(BloqueoWAF):
                ingerir_dia(
                    conn,
                    cliente,
                    servidor_concesiones.DIA,
                    page_size=200,
                    al_completar=lambda pagina, estado: completadas.append(
                        (pagina, estado)
                    ),
                )

        assert completadas == [(0, "nueva"), (1, "nueva")]
        assert [f["pagina"] for f in _filas(conn)] == [0, 1]

    def _una_persona_fisica_mas(self) -> list[dict]:
        """El día con una persona física más al final: el escenario real
        que produjo este defecto. Entre las dos mediciones de 2026-09-03
        aparecieron 73 registros, 57 de ellos personas físicas."""
        registros = servidor_concesiones.registros_del_dia()
        plantilla = registros[0]
        return registros + [
            {
                **plantilla,
                "id": 999_000_001,
                "codConcesion": "SINTETICOTARDIO",
                "beneficiario": "****0000* PERSONA FISICA TARDIA",
            }
        ]

    def test_una_persona_fisica_tardia_actualiza_la_cobertura(self, conn):
        """El defecto, de extremo a extremo. Llega una concesión más a un
        día ya ingerido y es una persona física: los supervivientes de la
        página no se mueven -- mismo texto, mismo hash -- pero la cobertura
        del día sí. Con la comparación limitada al hash, la segunda
        ejecución decía `sin_cambios` y en disco quedaba 309 cuando la
        verdad eran 310."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA)

        with cliente_con(
            servidor_concesiones.servidor(self._una_persona_fisica_mas())
        ) as cliente:
            resumen = ingerir_dia(conn, cliente, servidor_concesiones.DIA)

        assert resumen["recontadas"] == 1
        assert resumen["modificadas"] == 0
        assert resumen["sin_cambios"] == 0
        assert resumen["recibidos"] == servidor_concesiones.TOTAL + 1

        vieja, nueva = _filas(conn)
        assert vieja["content_hash"] == nueva["content_hash"]
        assert vieja["registros_descartados"] == servidor_concesiones.PERSONAS_FISICAS
        assert nueva["registros_descartados"] == (
            servidor_concesiones.PERSONAS_FISICAS + 1
        )

    def test_el_resumen_tiene_un_hueco_para_cada_contador(self, conn):
        """El reparto por estado se arranca desde `CONTADOR`, no desde un
        dict escrito a mano al lado: con dos listas, un estado nuevo suma
        sobre una clave que nadie lee y el resumen informa de menos páginas
        de las que se tocaron sin que nada falle."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert set(paginas_redactadas.CONTADOR.values()) <= set(resumen)
        assert sum(resumen[n] for n in paginas_redactadas.CONTADOR.values()) == resumen["paginas"]

    def test_la_cobertura_del_dia_no_cuenta_dos_veces_una_pagina_reobservada(
        self, conn
    ):
        """La frase que 05-scope-rules.md pide poder publicar -- "de los N
        registros del día, M eran personas físicas excluidas por alcance"
        -- tiene que seguir siendo cierta cuando una página tiene varias
        observaciones. Sumar la tabla entera daría 291+291 y 309+310."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA)
        with cliente_con(
            servidor_concesiones.servidor(self._una_persona_fisica_mas())
        ) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA)

        assert len(_filas(conn)) == 2
        assert cobertura(conn, ventana=VENTANA) == {
            "paginas": 1,
            "page_size": paginas_redactadas.PAGE_SIZE_POR_DEFECTO,
            "total_elements": servidor_concesiones.TOTAL + 1,
            "registros": servidor_concesiones.ORGANIZACIONES,
            "descartados": servidor_concesiones.PERSONAS_FISICAS + 1,
            "recibidos": servidor_concesiones.TOTAL + 1,
        }


@pytest.mark.db
class TestCoberturaReconcilia:
    """`cobertura` no devuelve un número si no puede cuadrarlo.

    Las dos reproducciones son de la revisión adversaria del conjunto, que
    encontró que la primera versión de esta función era el quinto caso del
    fallo característico del proyecto -- y dentro de la función añadida
    para impedirlo. `DISTINCT ON (pagina)` tomaba la última observación de
    *toda* página vista alguna vez en la ventana, sin noción de cuáles
    pertenecen al recorrido actual, y devolvía con aplomo un número
    equivocado.

    La causa estaba en el modelo de datos, no en la consulta: `pagina` no
    significa nada por sí sola -- la página 3 con pageSize=200 y la página
    3 con pageSize=10000 son recortes distintos de la fuente -- y la tabla
    no guardaba ni `page_size` ni `total_elements`, así que ninguna guarda
    *podía* cazarlo."""

    def test_un_dia_que_encoge_no_devuelve_cobertura_sino_que_lanza(self, conn):
        """Reproducción (a). El día pasa de 600 a 380 registros con el
        mismo pageSize. Las páginas 0 y 1 reciben observación nueva; la
        página 2 ya no existe en la fuente, pero su observación vieja sigue
        en la tabla. Sumar la última observación de cada página da
        281/299/580 para un día que tiene 210/170/380.

        No se puede declarar la cobertura de esa ventana, así que no se
        declara. Re-paginar un día que encoge es de la unidad 3."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        encogido = servidor_concesiones.registros_del_dia()[:380]
        with cliente_con(servidor_concesiones.servidor(encogido)) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        with pytest.raises(CoberturaIrreconciliable) as excinfo:
            cobertura(conn, ventana=VENTANA)

        # Lo caza la primera de las dos comprobaciones -- las páginas
        # vigentes ya no declaran el mismo `totalElements` --, que es el
        # diagnóstico más preciso de los dos: dice *por qué* no cuadra, no
        # solo que no cuadra. El mensaje tiene que nombrar los dos estados
        # que conviven; un operador que lea "no cuadra" a secas no sabe
        # por dónde empezar.
        mensaje = str(excinfo.value)
        assert "380" in mensaje and "600" in mensaje

    def test_reingerir_con_otro_page_size_no_mezcla_los_dos_recortes(self, conn):
        """Reproducción (b). El mismo día, primero a pageSize=200 (3
        páginas) y luego a 10000 (1 página). Sin `page_size` en el grano,
        la página 0 de 10000 se comparaba contra la página 0 de 200 y
        salía `modificada` -- un evento de corrección que no ocurrió -- y
        la cobertura sumaba las dos particiones: 477/523/1000 para un día
        de 291/309/600.

        Son dos recortes distintos de la misma ventana y los dos son
        observaciones válidas. La cobertura es la del recorte más
        reciente."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        with cliente_con(servidor_concesiones.servidor()) as cliente:
            resumen = ingerir_dia(conn, cliente, servidor_concesiones.DIA)

        assert resumen["nuevas"] == 1
        assert resumen["modificadas"] == 0
        assert resumen["recontadas"] == 0

        assert cobertura(conn, ventana=VENTANA) == {
            "paginas": 1,
            "page_size": paginas_redactadas.PAGE_SIZE_POR_DEFECTO,
            "registros": servidor_concesiones.ORGANIZACIONES,
            "descartados": servidor_concesiones.PERSONAS_FISICAS,
            "recibidos": servidor_concesiones.TOTAL,
            "total_elements": servidor_concesiones.TOTAL,
        }
        # Las cuatro filas siguen ahí: L0 no borra nada.
        assert len(_filas(conn)) == 4

    def test_una_ventana_que_suma_de_mas_tampoco_declara_cobertura(self, conn):
        """La mitad que faltaba de la tercera comprobación. Su docstring
        dice que la suma no puede "llegar (o pasarse)" del total
        declarado, y el caso de quedarse corta estaba cubierto por el día
        a medias; el de pasarse, por nada -- una propiedad documentada sin
        ningún test que la sostenga, que es la forma más barata del fallo
        característico de este proyecto. Encontrado mutando `!=` a `<` en
        la comprobación: la suite entera seguía en verde.

        Se llega ahí corrompiendo una fila, que es el modo verosímil: los
        CHECK de la tabla impiden que **una** página se pase del total,
        pero no que la **suma** de varias lo haga, y `cobertura` es
        justamente la función que existe para no publicar un número que no
        cuadra. Se hincha `registros` de la última página, que a
        pageSize=200 tiene 100 registros y sitio de sobra dentro de su
        propia página.

        Que las tres páginas sigan declarando el mismo total importa: si
        no, saltaría la primera comprobación y esta seguiría sin
        ejercitarse."""
        with cliente_con(servidor_concesiones.servidor(dia_de(500))) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        assert cobertura(conn, ventana=VENTANA)["recibidos"] == 500

        with conn.cursor() as cur:
            cur.execute(
                "UPDATE l0_paginas SET registros = registros + 100 "
                "WHERE ventana = %s AND pagina = 2",
                (VENTANA,),
            )
        conn.commit()

        with pytest.raises(CoberturaIrreconciliable) as excinfo:
            cobertura(conn, ventana=VENTANA)

        mensaje = str(excinfo.value)
        assert "600" in mensaje and "500" in mensaje

    def test_una_ventana_sin_observaciones_lanza_en_vez_de_devolver_cero(self, conn):
        """Un cero con aspecto de dato es el cuarto invariante del
        proyecto al revés. "No he ingerido esa ventana" y "esa ventana no
        tiene registros" son cosas distintas y la diferencia importa
        justo cuando se publica una cobertura."""
        with pytest.raises(CoberturaIrreconciliable):
            cobertura(conn, ventana="2026-01-01")

    def test_una_ventana_completa_y_coherente_si_devuelve_su_cobertura(self, conn):
        """La cara contraria: la guarda no puede rechazar siempre. Una
        ventana ingerida entera y sin observaciones huérfanas cuadra."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        assert cobertura(conn, ventana=VENTANA) == {
            "paginas": 3,
            "page_size": 200,
            "registros": servidor_concesiones.ORGANIZACIONES,
            "descartados": servidor_concesiones.PERSONAS_FISICAS,
            "recibidos": servidor_concesiones.TOTAL,
            "total_elements": servidor_concesiones.TOTAL,
        }

    def test_un_dia_a_medias_no_declara_cobertura(self, conn):
        """El otro camino de la guarda, y el caso más corriente de los
        dos: un recorrido que se rompe a mitad -- aquí un bloqueo del WAF
        en la tercera página -- deja el día incompleto. Las páginas que
        hay declaran todas el mismo `totalElements`, así que la primera
        comprobación no salta; lo que no cuadra es la suma, 400 de 600.

        Es el día parcial que la decisión de confirmar por página produce
        a propósito, así que tiene que poder existir en la tabla -- pero
        no puede declarar cobertura mientras esté a medias."""

        def alterar(numero, cuerpo):
            if numero == 2:
                return httpx.Response(200, content=b"<html>Rechazada</html>")
            return cuerpo

        with cliente_con(servidor_concesiones.servidor(alterar=alterar)) as cliente:
            with pytest.raises(BloqueoWAF):
                ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        assert len(_filas(conn)) == 2

        with pytest.raises(CoberturaIrreconciliable, match="400"):
            cobertura(conn, ventana=VENTANA)

    def test_una_pagina_mas_grande_que_su_page_size_es_un_error_de_ingesta(self, conn):
        """Las restricciones CHECK de 0005 protegen invariantes reales,
        pero una violación llegaba como `psycopg.errors.CheckViolation`
        cruda. `AGENTS.md` promete una única base de la que derivan todos
        los fallos esperados, y "la fuente devolvió más filas de las que se
        le pidieron" es un fallo esperado de esta API -- descarta en
        silencio los parámetros que no reconoce --, no un error de
        programación. El orquestador tiene que poder capturarlo con el
        mismo `except` que todo lo demás."""
        registros = [
            {"id": i, "beneficiario": f"A{i:08d} ORG {i}"} for i in range(5)
        ]

        with pytest.raises(PaginaIncoherente) as excinfo:
            _guardar(conn, registros, descartados=0, page_size=3, total_elements=5)

        assert isinstance(excinfo.value, ErrorIngesta)
        assert _filas(conn) == []


@pytest.mark.db
class TestLeerVentana:
    """Task 2 de la unidad 4: la puerta de lectura de L0. Devuelve los
    registros vigentes de una ventana con las coordenadas (`pagina`,
    `fetched_at`, `posicion`, `source_url`) que permiten volver a
    apuntarlos sin copiarlos.

    Comparte con `cobertura` la misma regla de recorte
    (`paginas_redactadas._recorte_vigente`): el `page_size` más reciente, la última
    observación de cada página y cuadrar contra `total_elements` en vez
    de publicar la suma. Los dos modos de fallo son los mismos, salvo
    uno: aquí "la ventana no tiene ninguna observación" no es un error --
    la pregunta es "¿qué sostiene L0 ahora mismo?" y la respuesta honesta
    es "nada"--, mientras que "lo que hay no cuadra" sigue siendo
    `CoberturaIrreconciliable` en los dos sitios."""

    def test_tres_paginas_devuelven_sus_registros_en_orden_de_pagina_y_posicion(
        self, conn
    ):
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        registros = leer_ventana(conn, ventana=VENTANA)

        # La página no decrece nunca...
        assert [r.pagina for r in registros] == sorted(r.pagina for r in registros)
        # ...y dentro de cada página la posición empieza en 0 y sube de
        # uno en uno: el índice dentro de la lista que trajo esa página.
        posiciones_por_pagina: dict[int, list[int]] = {}
        for r in registros:
            posiciones_por_pagina.setdefault(r.pagina, []).append(r.posicion)
        for posiciones in posiciones_por_pagina.values():
            assert posiciones == list(range(len(posiciones)))

        # Y son justo los supervivientes esperados, en ese mismo orden.
        esperados = [
            r
            for r in servidor_concesiones.registros_del_dia()
            if not r["beneficiario"].strip().startswith("*")
        ]
        assert [r.registro for r in registros] == esperados

    def test_una_pagina_con_dos_observaciones_devuelve_solo_la_ultima(self, conn):
        """`total_elements` se fija a mano en las dos escrituras -- igual
        que en los tests de `guardar_pagina` -- para que lo único que
        pueda haber cambiado sea el contenido, y así la lectura de vuelta
        no pueda confundir "dos observaciones" con "no cuadra".

        Nota de la revisión (I2 la nombra sobre el test 5, pero es la
        misma observación aquí): bajo la mutación obligatoria (quitar el
        `DISTINCT ON` de `_recorte_vigente`) esto también se pone rojo,
        pero por `CoberturaIrreconciliable` -- las dos observaciones
        duplicadas suman `totalElements` distintos (6 y 7) antes de que
        la aserción de abajo llegue a evaluarse -- y no por la aserción
        que seguiría a esta docstring. Se deja igual el `total_elements`
        distinto entre las dos escrituras, que es lo que hace falta para
        que el camino feliz no pueda confundir "contenido cambiado" con
        "total redeclarado" (ver el comentario equivalente en
        `TestGuardarPagina`); demostrar que esta aserción concreta
        también puede fallar por sí sola no es lo que este test necesita
        proteger."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=6)
        _guardar(
            conn,
            [UNA_ORGANIZACION, OTRA_ORGANIZACION],
            descartados=5,
            total_elements=7,
        )

        registros = leer_ventana(conn, ventana=VENTANA)

        assert [r.registro for r in registros] == [UNA_ORGANIZACION, OTRA_ORGANIZACION]

    def test_dos_page_size_distintos_devuelve_solo_el_recorte_mas_reciente(
        self, conn
    ):
        """El mismo día, primero a pageSize=200 (3 páginas) y luego al
        pageSize por defecto (1 página): dos particiones de la misma
        ventana, y solo la más reciente cuenta."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA)

        registros = leer_ventana(conn, ventana=VENTANA)

        assert {r.pagina for r in registros} == {0}
        assert len(registros) == cobertura(conn, ventana=VENTANA)["registros"]

    def test_cada_registro_lleva_el_page_size_del_recorte_vigente(self, conn):
        """Coordinación, unidad 4: el grano de `l0_paginas` (y de la
        `FOREIGN KEY` de `cuarentena` contra él, tarea 1) son SEIS
        columnas -- `(fuente, endpoint, ventana, page_size, pagina,
        fetched_at)` --, y `RegistroL0` sólo traía cinco: le faltaba
        `page_size`. Sin él, unas coordenadas de `RegistroL0` no bastan
        para identificar una página de `l0_paginas` -- quien pone un
        registro en cuarentena tenía que ir a buscarlo por otro lado
        (`paginas_redactadas.cobertura(...)['page_size']`, una segunda consulta para un
        dato que `_recorte_vigente` ya tenía delante)."""
        _guardar(conn, [UNA_ORGANIZACION, OTRA_ORGANIZACION], descartados=0, page_size=200)

        registros = leer_ventana(conn, ventana=VENTANA)

        assert len(registros) == 2
        assert all(r.page_size == 200 for r in registros)

    def test_con_dos_page_size_el_registro_lleva_el_de_la_observacion_mas_reciente(
        self, conn
    ):
        """Simetría con `test_dos_page_size_distintos_devuelve_solo_el_
        recorte_mas_reciente`: no basta con que `RegistroL0.page_size`
        tenga algún valor, tiene que ser el del recorte VIGENTE -- el
        `page_size` de la observación más reciente -- y no el de la
        partición vieja que `_recorte_vigente` descarta."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA)

        registros = leer_ventana(conn, ventana=VENTANA)

        assert registros
        assert all(r.page_size == paginas_redactadas.PAGE_SIZE_POR_DEFECTO for r in registros)
        assert all(r.page_size != 200 for r in registros)

    def test_una_ventana_con_una_pagina_fantasma_no_cuadra_lanza(self, conn):
        """Reproducción de `TestCoberturaReconcilia`: el día encoge de 600
        a 380 sin perder ninguna página observada -- la página 2 vieja se
        queda declarando 600 en disco. `leer_ventana` no puede devolver
        una lista corta con aplomo: se niega, igual que `cobertura`.

        Esto ejercita el paso 2 de la reconciliación
        (`total_min != total_max`, "totalElements distintos"), **no** el
        paso 3 que nombra el test 4 del brief ("las páginas no suman
        total_elements") -- son dos guardas distintas dentro de
        `_recorte_vigente` y las dos hacen falta cubrirlas; la de la suma
        la ejercita el test siguiente."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        encogido = servidor_concesiones.registros_del_dia()[:380]
        with cliente_con(servidor_concesiones.servidor(encogido)) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        with pytest.raises(CoberturaIrreconciliable, match="totalElements distintos"):
            leer_ventana(conn, ventana=VENTANA)

    def test_una_ventana_cuya_suma_no_alcanza_el_total_lanza(self, conn):
        """El test 4 del brief en su forma mínima, y la que de verdad
        ejercita el paso 3 ("cuadrar contra `total_elements`, no publicar
        la suma") sin pasar antes por el paso 2.

        Una sola página, así que `totales_distintos` no puede saltar --
        solo hay un valor de `total_elements` en juego, el suyo propio --
        y aun así no cuadra: la fila declara `total_elements=5` pero solo
        trae un registro y cero descartes. El CHECK de la tabla permite
        esto (`registros + registros_descartados <= total_elements`, no
        `==`), así que la escritura se acepta y la reconciliación de
        lectura es la única que lo detecta.

        Encontrado por mutación: el test que había aquí antes (el día que
        encoge de 600 a 380) dispara `totalElements distintos` antes de
        llegar a la comprobación de la suma -- comprobado quitando esa
        comprobación por completo (`if recibidos != total_max:` ->
        `if False:`) y viendo que la tanda de `TestLeerVentana` seguía
        entera en verde. Este escenario sí se pone rojo con esa misma
        mutación (ver el report para la salida)."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=0, total_elements=5)

        with pytest.raises(CoberturaIrreconciliable, match="no cuadra"):
            leer_ventana(conn, ventana=VENTANA)

    def test_leer_ventana_y_cobertura_cuentan_lo_mismo(self, conn):
        """Que el número de registros que devuelve `leer_ventana` sea el
        mismo que declara `registros` en `cobertura()`, sobre una ventana
        con una página reobservada (dos observaciones en una página, una
        sola en las otras dos).

        **Historia de este docstring, para que la distinción quede a la
        vista y no se repita.** Tras la ronda de arreglo 1 (I2) esto
        afirmaba que la mutación obligatoria (quitar el `DISTINCT ON`) no
        podía validar esta aserción -- cierto, cae por
        `CoberturaIrreconciliable`, no por el `==` -- y de ahí saltaba a
        **"no existe ninguna mutación realista que ponga esto en rojo por
        su propia comparación"**. Esa segunda frase era más fuerte que la
        evidencia que la sostenía: "no la encontré" y "no existe" no son
        la misma afirmación, y la re-revisión de la tarea encontró la que
        sí existía.

        **La mutación que sí valida esto** (encontrada por la
        re-revisión, reproducida aquí): intercambiar `registros` y
        `registros_descartados` **solo en la lista de columnas de la rama
        `con_contenido=False`** de `_recorte_vigente` -- la que usa
        `cobertura`, no la que usa `leer_ventana`. Con eso, `cobertura()`
        devuelve el recuento de descartes con la etiqueta `registros`
        puesta; `leer_ventana` (rama `con_contenido=True`, no tocada)
        sigue devolviendo el recuento real de organizaciones. Salida real
        de esa mutación, sobre el código de esta misma ronda antes del
        arreglo de raíz de más abajo:

        ```
        FAILED test_leer_ventana_y_cobertura_cuentan_lo_mismo
        assert 291 == 309
         +  where 291 = len(leer_ventana(...))
         +  and 309 = cobertura(...)["registros"]
        ```

        Rojo por el `==` exacto que este test declara vigilar, no por una
        excepción: **sí es un test validado por mutación**, y la
        afirmación de imposibilidad estructural era falsa cuando se
        escribió.

        **Por qué era posible.** `cobertura()` y `leer_ventana` llaman a
        `_recorte_vigente` por separado (`con_contenido=False` y `=True`
        respectivamente), cada llamada con su propia consulta SQL. Elegir
        el tipo de fila y la lista de columnas "en el mismo `if`" (ronda
        2) solo protegía que las dos decisiones fueran consistentes
        *entre sí*; no protegía que la lista de columnas de **cada**
        rama, escrita como texto a mano, coincidiera con el orden de
        campos de su propio `NamedTuple`. Ese hueco es la misma raíz que
        M3 dejó sin cerrar del todo (dos columnas físicas por SQL que
        conviven con un `NamedTuple` nombrado, pero sin nada que ate una
        cosa a la otra dentro de una sola rama).

        **Arreglo de raíz (ronda 3), no solo de este test.**
        `_recorte_vigente` ya no escribe la lista de columnas: la genera
        con `sql.SQL(", ").join(sql.Identifier(c) for c in
        fila_cls._fields)`, es decir, pide exactamente los campos del
        `NamedTuple` elegido, en su propio orden, y con `sql.Identifier`
        por columna. Pedir la columna `registros` es ahora, literalmente,
        pedir la columna que se llama así; no hay una segunda cadena de
        texto que pueda decir otra cosa. Con ese arreglo puesto, reproduje
        la mutación que sí funcionaba: no es ya expresable de la misma
        forma, porque no queda ninguna lista de columnas escrita a mano
        que tocar por separado. La aproximación más cercana posible --
        intercambiar el **orden de declaración** de `registros` y
        `registros_descartados` dentro de `_FilaVigenteConContenido`, la
        única fuente de la que salen las dos ramas -- deja la tanda
        entera en verde (`306 passed, 8 deselected`), porque el `SELECT`
        y la construcción de la fila se mueven juntos: cambiar qué
        columna se pide primero cambia también, a la vez, en qué posición
        del `NamedTuple` cae su valor.

        **Lo que esto sí permite afirmar, con la evidencia al lado.**
        Para la clase de divergencia que la re-revisión encontró --nombre
        de campo y columna física desincronizados dentro de una sola
        rama-- hoy es estructuralmente imposible, porque ya no hay una
        segunda lista de texto que pueda desincronizarse: se comprobó
        intentando la mutación análoga más cercana (arriba) y observando
        que la tanda completa se queda en verde. Esto **no** es la
        afirmación más amplia de que ninguna mutación futura pueda
        romper esta comparación por ningún otro camino -- esa es
        precisamente la clase de afirmación que este mismo docstring
        aprendió a no hacer sin haberla puesto a prueba."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        corregidos = servidor_concesiones.registros_del_dia()
        indice = next(
            i
            for i, r in enumerate(corregidos)
            if i >= 200 and not r["beneficiario"].startswith("*")
        )
        corregidos[indice] = {**corregidos[indice], "importe": 999999.99}
        with cliente_con(servidor_concesiones.servidor(corregidos)) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        assert len(leer_ventana(conn, ventana=VENTANA)) == (
            cobertura(conn, ventana=VENTANA)["registros"]
        )

    def test_ventana_inexistente_devuelve_lista_vacia(self, conn):
        """"No la he ingerido" no es un error para esta pregunta: es la
        respuesta. Decidir si eso es un problema le toca a quien llama
        (tarea 5, restricción global 6), no a esta función."""
        assert leer_ventana(conn, ventana="2026-01-01") == []

    def test_las_coordenadas_apuntan_a_la_fila_de_l0_de_cada_registro(self, conn):
        """Las cuatro coordenadas son justo lo que la cuarentena necesita
        para apuntar a un registro sin copiarlo -- y son justamente las
        que se confundirían si `leer_ventana` mezclase la procedencia de
        una página con la de otra.

        Revisión de la tarea 2 (C2): la primera versión de este test
        montaba **una sola página con una sola observación**, así que
        "el `fetched_at`/`source_url` de cada registro es el de su
        propia fila" era verdad por construcción para cualquier
        implementación que sacara el valor de *alguna* fila -- no había
        una segunda fila con la que poder confundirse, y `fetched_at`/
        `source_url` mal calculados pasaban con la tanda entera en verde
        (comprobado por mutación: tres formas distintas de hacer que
        todos los registros tomasen la procedencia de la página 0, y las
        tres, 62 passed).

        Aquí hay **dos páginas y dos observaciones por página**, cada una
        con su propio `source_url` y su propio contenido, para que una
        coordenada cruzada -- de página a página, o de una observación
        vieja a la vigente -- tenga algo con lo que no coincidir."""
        org_a = {"id": 9001, "beneficiario": "A90010000 ORG A"}
        org_b = {"id": 9002, "beneficiario": "A90020000 ORG B"}
        org_c = {"id": 9003, "beneficiario": "A90030000 ORG C"}
        org_d = {"id": 9004, "beneficiario": "A90040000 ORG D"}

        # Página 0: una observación vieja (descartada por el recorte) y
        # la vigente. `total_elements` de la vieja no tiene que cuadrar
        # con nada -- no es la que cuenta.
        _guardar(
            conn, [org_a], pagina=0, descartados=0, total_elements=10,
            source_url="https://x/pagina0-vieja",
        )
        _guardar(
            conn, [org_a, org_b], pagina=0, descartados=0, total_elements=4,
            source_url="https://x/pagina0-vigente",
        )
        # Página 1: lo mismo, con su propio contenido y su propia URL.
        _guardar(
            conn, [org_c], pagina=1, descartados=0, total_elements=10,
            source_url="https://x/pagina1-vieja",
        )
        _guardar(
            conn, [org_c, org_d], pagina=1, descartados=0, total_elements=4,
            source_url="https://x/pagina1-vigente",
        )

        # La última observación de cada página, leída de la tabla real:
        # `_filas` viene ordenada por `fetched_at` ascendente dentro de
        # cada página, así que la última sobrescribe.
        ultima_por_pagina: dict[int, dict] = {}
        for f in _filas(conn):
            ultima_por_pagina[f["pagina"]] = f
        assert {f["source_url"] for f in ultima_por_pagina.values()} == {
            "https://x/pagina0-vigente",
            "https://x/pagina1-vigente",
        }

        registros = leer_ventana(conn, ventana=VENTANA)

        assert len(registros) == 4
        assert {r.pagina for r in registros} == {0, 1}
        for r in registros:
            esperada = ultima_por_pagina[r.pagina]
            assert r.source_url == esperada["source_url"]
            assert r.fetched_at == esperada["fetched_at"]
            assert r.registro == json.loads(esperada["contenido"])[r.posicion]
            assert isinstance(r, RegistroL0)


@pytest.mark.db
class TestRecorteVigenteTiposDeFila:
    """Revisión de la tarea 2, ronda 2. `_recorte_vigente` devolvía un
    único tipo de fila con `contenido: str | None`, y `None` era el valor
    real cuando se llamaba con `con_contenido=False` (el caso de
    `cobertura`): un contrato implícito -- "si vas a leer `contenido`,
    acuérdate de pasar `con_contenido=True`" -- que un tercer llamante
    futuro (la tarea 5 lo será) podía pisar sin ningún aviso, obteniendo
    `None` donde espera texto y notándolo, si acaso, muy lejos de aquí.

    Ahora son dos tipos: `_FilaVigenteConContenido` tiene el campo,
    `_FilaVigenteSinContenido` no lo tiene en absoluto. Pisar el contrato
    es un `AttributeError` inmediato, en el sitio exacto donde se pisa,
    no un valor que viaja."""

    def test_sin_con_contenido_leer_el_campo_lanza_attributeerror(self, conn):
        _guardar(conn, [UNA_ORGANIZACION], descartados=5)

        recorte = paginas_redactadas._recorte_vigente(
            conn,
            ventana=VENTANA,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
        )

        assert isinstance(recorte.filas[0], paginas_redactadas._FilaVigenteSinContenido)
        with pytest.raises(AttributeError):
            recorte.filas[0].contenido

    def test_con_con_contenido_el_campo_esta_disponible_y_es_correcto(self, conn):
        _guardar(conn, [UNA_ORGANIZACION], descartados=5)

        recorte = paginas_redactadas._recorte_vigente(
            conn,
            ventana=VENTANA,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            con_contenido=True,
        )

        assert isinstance(recorte.filas[0], paginas_redactadas._FilaVigenteConContenido)
        assert recorte.filas[0].contenido == serializar_canonico([UNA_ORGANIZACION])

    def test_los_campos_numericos_no_se_confunden_entre_si(self, conn):
        """Defensa en profundidad, añadida en la ronda 3 junto con el
        arreglo de raíz de `_recorte_vigente` (una sola lista de columnas,
        generada desde `_fields`, en vez de dos cadenas de texto escritas
        a mano). El arreglo de raíz es lo que cierra la clase de bug que
        la re-revisión encontró -- `registros`/`registros_descartados`
        desincronizados dentro de una rama --, pero un valor por campo que
        se distinga de los demás es barato y deja una segunda red si
        alguna vez se vuelve a escribir una lista de columnas a mano en
        algún sitio nuevo: cuatro cifras distintas (`pagina=0`,
        `registros=2`, `registros_descartados=5`, `total_elements=7`) para
        que intercambiar cualquier par de campos numéricos se note aquí
        también, y no solo en el test que ata `leer_ventana` con
        `cobertura`."""
        _guardar(
            conn,
            [UNA_ORGANIZACION, OTRA_ORGANIZACION],
            descartados=5,
            total_elements=7,
        )

        recorte = paginas_redactadas._recorte_vigente(
            conn,
            ventana=VENTANA,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
        )

        (fila,) = recorte.filas
        assert fila.pagina == 0
        assert fila.registros == 2
        assert fila.registros_descartados == 5
        assert fila.total_elements == 7


@pytest.mark.db
class TestUnDiaMultipaginaQueCambiaDeTamano:
    """Qué le pasa a una ventana de varias páginas cuando el día se mueve
    después de ingerido.

    Es el hueco que la unidad 2 no podía ver: sus tests de crecimiento
    corrían sobre un día de **una sola página**, donde el total declarado
    va siempre en la misma fila que el contenido y no puede quedarse atrás.
    El defecto se escondía detrás del tamaño de la fixture, que es la forma
    más silenciosa del fallo característico de este proyecto -- una guarda
    satisfecha mientras la propiedad que protege se incumple.

    A `pageSize=10000` esto no es una rareza de laboratorio: afecta
    exactamente a los días que llevan más dinero (2025-07-15 con 26.144
    registros en 3 páginas, 2026-03-12 con 124.097 en 13, 2025-12-01 con
    2.147.632 en 215). Aquí se reproduce con `pageSize=200`, que parte la
    fixture de 600 en tres páginas de verdad.

    Todo se comprueba contra `cobertura()`, que es quien tiene que
    contestar, y no contra el reparto por estado que devuelve
    `ingerir_dia`: un contador que diga `{'redeclaradas': 3}` no demuestra
    que la ventana vuelva a cuadrar, y es justo la clase de parte de salud
    que este proyecto lleva corrigiendo."""

    def _sin_escrituras(self, conn, monkeypatch, registros: list[dict]) -> dict:
        """Vuelve a paginar el día y exige que no se escriba nada.

        Devuelve el resumen. Se mira la sentencia emitida y además las
        filas, porque contar filas no distingue "no se escribió" de "se
        escribió y se borró"."""
        antes = _filas(conn)
        espia = EspiaSQL(monkeypatch)
        with cliente_con(servidor_concesiones.servidor(registros)) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )
        assert espia.de_tipo("INSERT") == []
        assert espia.de_tipo("UPDATE") == []
        assert espia.de_tipo("DELETE") == []
        assert _filas(conn) == antes
        return resumen

    def test_un_dia_que_crece_ganando_una_pagina_vuelve_a_cuadrar(
        self, conn, monkeypatch
    ):
        """El defecto cerrado, en su forma más pura: el día crece por el
        final y **ninguna** de las páginas que ya estaban cambia de
        contenido.

        600 registros en 3 páginas de 200 pasan a 630 en 4. Las páginas 0,
        1 y 2 traen exactamente los mismos registros y los mismos
        descartes; lo único que se ha movido es el total que declara la
        ventana. Con la comparación limitada al contenido y al descarte se
        quedaban en `sin_cambios` declarando 600, la página 3 declaraba
        630, y `cobertura` veía dos totales conviviendo -- para siempre, por
        muchas veces que se re-paginase el día.

        Lo que se exige aquí no es un contador: es que `cobertura` conteste
        con la cifra del día crecido."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        assert cobertura(conn, ventana=VENTANA)["total_elements"] == (
            servidor_concesiones.TOTAL
        )

        crecido = dia_de(630)
        with cliente_con(servidor_concesiones.servidor(crecido)) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        # Ninguna página vieja cambió de contenido ni de descartes: las
        # tres se re-escriben solo porque la ventana declara otro total.
        assert resumen["redeclaradas"] == 3
        assert resumen["nuevas"] == 1
        assert resumen["modificadas"] == 0
        assert resumen["recontadas"] == 0
        assert resumen["sin_cambios"] == 0

        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            crecido, paginas=4, page_size=200
        )

        # Y el día ya está quieto: volver a paginarlo no escribe nada.
        segundo = self._sin_escrituras(conn, monkeypatch, crecido)
        assert segundo["sin_cambios"] == 4
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            crecido, paginas=4, page_size=200
        )

    def test_un_dia_que_crece_dentro_de_sus_paginas_tambien_vuelve_a_cuadrar(
        self, conn, monkeypatch
    ):
        """El mismo crecimiento sin estrenar página: 500 registros en 3
        páginas (200+200+100) pasan a 530 (200+200+130).

        Hace falta además del anterior porque aquí conviven los dos
        estados nuevos en la misma ventana -- la última página cambia de
        contenido (`modificada`) y las dos primeras solo de total
        (`redeclarada`) --, que es la mezcla que un `elif` mal ordenado
        convertiría en un solo estado sin que la cobertura lo delatase."""
        inicial = dia_de(500)
        with cliente_con(servidor_concesiones.servidor(inicial)) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        crecido = dia_de(530)
        with cliente_con(servidor_concesiones.servidor(crecido)) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert resumen["redeclaradas"] == 2
        assert resumen["modificadas"] == 1
        assert resumen["nuevas"] == 0
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            crecido, paginas=3, page_size=200
        )

        segundo = self._sin_escrituras(conn, monkeypatch, crecido)
        assert segundo["sin_cambios"] == 3

    def test_un_dia_que_encoge_perdiendo_una_pagina_sigue_sin_cuadrar(
        self, conn, monkeypatch
    ):
        """**Límite conocido, medido y deliberadamente no arreglado.**

        600 registros en 3 páginas encogen a 380, que caben en 2. Las
        páginas 0 y 1 reciben observación nueva declarando 380, pero la
        página 2 ya no existe en la fuente: nadie la vuelve a pedir, así
        que su última observación se queda en la tabla declarando 600. Las
        páginas vigentes de la ventana no coinciden en el total y
        `cobertura` se niega, igual que antes de meter `total_elements` en
        la comparación.

        Meter el total en la comparación **no** arregla esto, y no podía:
        el problema no es una página que no se reescribe, es una página que
        ya no se pide. Arreglarlo exigiría que L0 supiera marcar como
        caducada una observación de una capa que no borra nada, que es un
        cambio de modelo de datos y no de esta corrección. El proyecto ya
        se ha llevado un disgusto con un arreglo que amplió su propio
        alcance.

        Se fija con un test y no con un párrafo porque un límite descrito
        en prosa envejece sin avisar: si alguien lo arregla de verdad, esto
        se pone rojo y hay que sustituirlo por la versión que sí cuadra.
        Encoger nunca se ha observado en vivo -- crecer sí --, y a
        `pageSize=10000` un día solo llega aquí si pierde 10.000 registros
        de golpe."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        encogido = dia_de(380)
        with cliente_con(servidor_concesiones.servidor(encogido)) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        # La página 0 no cambia de contenido: solo la declara otro total.
        assert resumen["redeclaradas"] == 1
        assert resumen["modificadas"] == 1
        assert resumen["paginas"] == 2

        with pytest.raises(CoberturaIrreconciliable) as excinfo:
            cobertura(conn, ventana=VENTANA)
        # El diagnóstico tiene que nombrar los dos estados que conviven:
        # 380 es el día de hoy y 600 el que declara la página fantasma.
        mensaje = str(excinfo.value)
        assert "totalElements distintos" in mensaje
        assert "380" in mensaje and "600" in mensaje

        # Y no converge: re-paginarlo no mueve ya nada, así que insistir no
        # lo cura. Es lo que justifica que el barrido re-pagine una sola
        # vez y anote el fallo en vez de entrar en bucle.
        self._sin_escrituras(conn, monkeypatch, encogido)
        with pytest.raises(CoberturaIrreconciliable):
            cobertura(conn, ventana=VENTANA)

    def test_un_dia_que_encoge_sin_perder_ninguna_pagina_si_vuelve_a_cuadrar(
        self, conn, monkeypatch
    ):
        """La otra mitad de lo que pasa al encoger, y la parte que sí
        mejora: 600 registros en 3 páginas encogen a 500, que siguen
        ocupando 3 (200+200+100).

        Ninguna página desaparece, así que todas reciben observación nueva
        -- la última porque cambia de contenido, las dos primeras porque el
        total declarado ya no es el mismo -- y la ventana vuelve a cuadrar.
        Antes de esta corrección tampoco cuadraba: las dos primeras se
        quedaban en `sin_cambios` declarando 600.

        Dicho en una frase, porque es la forma precisa del límite y
        conviene no exagerarlo en ninguna de las dos direcciones: lo que no
        converge no es encoger, es **perder una página entera**."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        encogido = dia_de(500)
        with cliente_con(servidor_concesiones.servidor(encogido)) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert resumen["redeclaradas"] == 2
        assert resumen["modificadas"] == 1
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            encogido, paginas=3, page_size=200
        )

        segundo = self._sin_escrituras(conn, monkeypatch, encogido)
        assert segundo["sin_cambios"] == 3


@pytest.mark.db
class TestQueSeEnvuelveYQueNo:
    """`PaginaIncoherente` traduce a la jerarquía `ErrorIngesta` los CHECK
    de `l0_paginas` que describen una anomalía **de la fuente**. Los que
    solo pueden saltar por un fallo **de este módulo** tienen que subir
    crudos.

    La distinción importa porque la unidad 3 es el orquestador, y su
    `except ErrorIngesta` está pensado para "la fuente devolvió algo
    raro: anótalo y sigue". Un hash roto entrando por esa puerta se
    trataría como una anomalía de origen, se saltaría la página y el
    proceso continuaría: una guarda que convierte un bug en un fallo
    esperado se cumple mientras la propiedad que protege -- que los bugs
    salgan a la luz -- se incumple. Es lo que dice el propio docstring de
    `ErrorIngesta`."""

    def test_una_anomalia_de_la_fuente_se_envuelve(self, conn):
        """Más filas de las que se pidieron: la fuente descarta en
        silencio los parámetros que no reconoce, así que un `pageSize`
        que dejara de reconocerse produce exactamente esto. Es un fallo
        esperado y el orquestador tiene que poder capturarlo."""
        registros = [{"id": i, "beneficiario": f"A{i:08d} ORG {i}"} for i in range(5)]

        with pytest.raises(PaginaIncoherente):
            _guardar(conn, registros, descartados=0, page_size=3, total_elements=5)

        assert _filas(conn) == []

    def test_un_hash_roto_no_se_disfraza_de_anomalia_de_la_fuente(
        self, conn, monkeypatch
    ):
        """El caso que motiva la distinción. Si nuestra propia función de
        hash devolviera algo que no es un sha256, la restricción salta --
        y eso no es que la fuente haya hecho nada raro, es que este módulo
        está roto. Tiene que subir crudo, fuera de `ErrorIngesta`, para
        que el orquestador no lo anote como una página anómala más y siga
        adelante con el hash estropeado."""
        monkeypatch.setattr(paginas_redactadas, "hash_canonico", lambda _canonico: "no-es-un-sha256")

        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _guardar(conn, [UNA_ORGANIZACION], descartados=1)

        assert not isinstance(excinfo.value, ErrorIngesta)
        conn.rollback()
        assert _filas(conn) == []

    def test_una_pagina_negativa_tampoco_se_envuelve(self, conn):
        """`pagina` la pone `recorrer_dia` con un contador que empieza en
        0 y solo sube: un número negativo es un fallo de este código."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _guardar(conn, [UNA_ORGANIZACION], descartados=1, pagina=-1)

        assert not isinstance(excinfo.value, ErrorIngesta)
        conn.rollback()

    def test_dos_filas_del_mismo_grano_violan_la_unique_sin_pasar_por_el_modulo(
        self, conn
    ):
        """Hallazgo de la unidad 4, limpieza de integración, al ampliar
        `TestCompletitudRestricciones` (más abajo) a los cinco tipos de
        restricción: `l0_paginas_grano` -- la UNIQUE que declara el grano
        de toda esta tabla append-only, `(fuente, endpoint, ventana,
        page_size, pagina, fetched_at)` -- no tenía ningún test que la
        ejercitase. `guardar_pagina` nunca intenta violarla a propósito
        (compara contra la última observación y sólo escribe si algo
        cambió, y `fetched_at` es `now()` en cada INSERT), así que hace
        falta un INSERT directo que rodee el módulo -- el mismo recurso
        que `test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo` en
        `test_conteos.py` -- para demostrar que es la COLUMNA, no una
        comprobación de Python, la que no admite dos filas del mismo
        grano.

        Sube cruda, sin envolver en `ErrorIngesta`: ver el docstring de
        `PaginaIncoherente` -- "una violación de unicidad... sería dos
        escrituras del mismo grano... y eso es algo que arreglar, no algo
        de lo que informar"."""
        columnas = (
            "fuente, endpoint, ventana, pagina, fetched_at, contenido, "
            "content_hash, registros, registros_descartados, source_url, "
            "parser_version, page_size, total_elements"
        )
        valores = (
            paginas_redactadas.FUENTE_BDNS,
            bdns.ENDPOINT_CONCESIONES,
            VENTANA,
            0,
            "2026-09-03T12:00:00+00:00",
            "[]",
            hashlib.sha256(b"grano-de-prueba").hexdigest(),
            1,
            0,
            SOURCE_URL,
            paginas_redactadas.PARSER_VERSION,
            200,
            1,
        )
        marcadores = ", ".join(["%s"] * len(valores))
        sentencia = f"INSERT INTO l0_paginas ({columnas}) VALUES ({marcadores})"

        conn.execute(sentencia, valores)
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            conn.execute(sentencia, valores)

        assert not isinstance(excinfo.value, ErrorIngesta)
        conn.rollback()

    def test_toda_restriccion_check_de_la_tabla_esta_clasificada(self, conn):
        """La clasificación no puede quedarse atrás del esquema.

        Se le pregunta al catálogo de Postgres por los CHECK que tiene de
        verdad `l0_paginas` y se exige que cada uno esté en exactamente
        una de las dos listas. Añadir una restricción en una migración
        futura sin decidir de qué lado cae pone este test en rojo, que es
        el único momento en que alguien se lo va a plantear. Una lista a
        mano comparada contra otra lista a mano no serviría: las dos
        vivirían en este fichero y podrían envejecer juntas.

        Es el mismo recurso que `taxonomias._tabla_tiene_jerarquia`:
        preguntarle a la tabla en vez de mantener una copia de la
        verdad."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = to_regclass('l0_paginas') AND contype = 'c'"
            )
            en_la_tabla = {fila[0] for fila in cur.fetchall()}

        clasificadas = paginas_redactadas._CHECKS_DE_LA_FUENTE | paginas_redactadas._CHECKS_DE_ESTE_CODIGO

        assert en_la_tabla, "la tabla debería tener restricciones CHECK"
        assert en_la_tabla == clasificadas, (
            "hay restricciones CHECK sin clasificar (o clasificadas y ya "
            f"inexistentes): {en_la_tabla ^ clasificadas}"
        )
        # Y ninguna en las dos listas a la vez.
        assert not (paginas_redactadas._CHECKS_DE_LA_FUENTE & paginas_redactadas._CHECKS_DE_ESTE_CODIGO)


@pytest.mark.db
class TestCompletitudRestricciones:
    """Unidad 4, limpieza de integración: el mismo agujero que la tarea 1
    encontró y cerró en `tests/db/test_concesiones_versionadas_esquema.py`
    (`TestCompletitudRestricciones` de ese fichero, podada el 2026-10-13:
    la red de `concesion` y `cuarentena` es hoy
    `test_concesiones_versionadas.py::TestCompletitudClasificacion`, con la
    misma consulta), medido aquí contra `l0_paginas`.

    `test_toda_restriccion_check_de_la_tabla_esta_clasificada`, arriba,
    sólo mira `contype = 'c'` -- y con razón para lo que comprueba: si un
    CHECK está clasificado en `_CHECKS_DE_LA_FUENTE` o
    `_CHECKS_DE_ESTE_CODIGO`, una distinción que sólo tiene sentido para
    CHECK. Pero es la única red de completitud que tenía esta tabla, así
    que todo lo que no es CHECK -- UNIQUE, FOREIGN KEY, PRIMARY KEY,
    EXCLUDE, y un índice único suelto que no fuera una restricción de
    tabla -- llevaba sin ninguna guarda desde la unidad 2:
    `l0_paginas_grano` (la UNIQUE que sostiene el grano de esta tabla,
    `(fuente, endpoint, ventana, page_size, pagina, fetched_at)`) podía
    perderse en una migración futura sin que ningún test se enterase.
    Verificado en esta ronda (no supuesto): se añadió una UNIQUE de prueba
    sin ningún test que la esperase y la tanda completa se quedó en verde
    -- ver el report de esta tarea para la salida exacta.

    Mismo patrón que `TestCompletitudClasificacion` en
    `test_concesiones_versionadas.py`: se le pregunta al catálogo
    de Postgres por `pg_constraint` (los cinco tipos, no sólo `'c'`) y por
    `pg_index` (para los índices únicos sueltos, que `pg_constraint` no
    ve), y se compara el conjunto contra una lista escrita a mano. Para
    `l0_paginas` la unión no añade nada sobre `pg_constraint` -- no hay
    ningún índice suelto además de la PK y la UNIQUE del grano, y las dos
    ya salen de `pg_constraint` --, pero es el mismo método que para
    `cuarentena`/`concesion`, y sostiene el mismo caso si algún día
    aparece uno."""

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

    def test_l0_paginas_tiene_exactamente_las_restricciones_e_indices_esperados(
        self, conn
    ):
        assert self._restricciones_e_indices_de(conn, "l0_paginas") == {
            "l0_paginas_pkey",
            "l0_paginas_grano",
            "l0_paginas_pagina_no_negativa",
            "l0_paginas_registros_no_negativos",
            "l0_paginas_descartados_no_negativos",
            "l0_paginas_pagina_no_vacia",
            "l0_paginas_hash_es_sha256_hex",
            "l0_paginas_page_size_positivo",
            "l0_paginas_total_elements_no_negativo",
            "l0_paginas_cabe_en_su_pagina",
            "l0_paginas_no_excede_la_ventana",
            "l0_paginas_ventana_es_fecha_iso",
        }


@pytest.mark.db
class TestColumnasNotNull:
    """Unidad 4, limpieza de integración: la mitad de la red que
    `pg_constraint`/`pg_index` no puede dar por sí solos -- `NOT NULL`
    vive en `pg_attribute` (`attnotnull`), igual que en
    `test_concesiones_versionadas_esquema.py::TestColumnasNotNull`. Verificado en esta ronda: quitar el `NOT NULL`
    de una columna de prueba dejó la tanda completa en verde antes de este
    test -- ver el report de esta tarea.

    `l0_paginas` no tiene ninguna columna nullable: las 14 son `NOT NULL`
    -- coherente con que sea una tabla append-only donde cada fila describe
    una petición HTTP completa, sin ningún campo opcional."""

    def _columnas_not_null_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = to_regclass(%s) AND attnum > 0 "
                "AND NOT attisdropped AND attnotnull",
                (tabla,),
            )
            return {fila[0] for fila in cur.fetchall()}

    def test_l0_paginas_tiene_exactamente_las_columnas_not_null_esperadas(self, conn):
        assert self._columnas_not_null_de(conn, "l0_paginas") == {
            "id",
            "fuente",
            "endpoint",
            "ventana",
            "pagina",
            "fetched_at",
            "contenido",
            "content_hash",
            "registros",
            "registros_descartados",
            "source_url",
            "parser_version",
            "page_size",
            "total_elements",
        }
        # Ninguna columna nullable que dejar dicha aparte: las 14 son
        # NOT NULL.


@pytest.mark.db
class TestReanudarUnDiaInterrumpido:
    """Unidad 6, tarea 8: un mega-día interrumpido se reanuda sin volver a
    la página 0, y reanudarlo no puede fabricar una ventana incoherente.

    El coste medido: 2025-11-03 son 220 páginas a `pageSize=10000`, 1,57 GB
    y ~41 minutos, y el coste lo manda el offset, no el tamaño de página
    (11-14 s por petición pasados ~400.000 de offset). Un fallo en la
    página 200 tiraba 37 minutos y 1,4 GB ya escritos en L0.

    **La reanudación es exactamente la operación que puede fabricar una
    ventana que parece completa y no lo es**: mitad de las páginas de una
    pasada, mitad de otra, y `cobertura()` cuadrando porque los números
    suman. Por eso hay tres tests de negativa por cada uno de camino feliz,
    y cada uno aísla *una* de las comprobaciones:

    - el total declarado se ha movido, con el contenido de la página de
      control intacto -> sólo la comprobación del total puede morder;
    - el día se ha reordenado conservando el total, con lo que ninguna
      cifra se mueve -> sólo la comparación de contenido puede morder;
    - el prefijo almacenado tiene un hueco -> sólo la comprobación de
      contigüidad puede morder.
    """

    @staticmethod
    def _interrumpir_en(numero_roto: int):
        """Un servidor que devuelve la página de bloqueo del WAF a partir
        de `numero_roto`: el modo de fallo real de esta fuente, y el que
        deja el día a medias con lo anterior ya confirmado."""

        def alterar(numero, cuerpo):
            if numero >= numero_roto:
                return httpx.Response(200, content=b"<html>Pagina Rechazada</html>")
            return cuerpo

        return alterar

    @staticmethod
    def _organizaciones(registros: list[dict]) -> list[dict]:
        return [
            r for r in registros if not r["beneficiario"].strip().startswith("*")
        ]

    @classmethod
    def _reordenado(cls, registros: list[dict]) -> list[dict]:
        """El día con **el mismo `totalElements`** y otro contenido: se
        retira la primera organización y se añade otra al final.

        Es el caso que ninguna cifra delata. El total no se mueve (600
        antes y después), el número de organizaciones tampoco, el de
        personas físicas tampoco: `cobertura()` declara exactamente los
        mismos seis números para los dos días. Lo único que cambia es qué
        registros hay y en qué posición, que es justo lo que una
        reanudación a ciegas mezclaría -- y la fuente lo hace: 2025 perdió
        3.956 registros netos en uno o dos días mientras daba de alta
        otros."""
        i = next(
            i
            for i, r in enumerate(registros)
            if not r["beneficiario"].strip().startswith("*")
        )
        return [
            *registros[:i],
            *registros[i + 1 :],
            {
                **registros[i],
                "id": 999_000_001,
                "codConcesion": "SINTETICATARDIA",
                "beneficiario": "A99000001 ORG TARDIA",
            },
        ]

    def _interrumpido_en_la_pagina_2(self, conn, registros: list[dict]) -> None:
        """Deja en L0 las páginas 0 y 1 del día y nada más, por la vía por
        la que ocurre de verdad: el WAF corta a mitad del recorrido y
        `guardar_pagina` ya había confirmado lo anterior."""
        with cliente_con(
            servidor_concesiones.servidor(registros, alterar=self._interrumpir_en(2))
        ) as cliente:
            with pytest.raises(BloqueoWAF):
                ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        assert [f["pagina"] for f in _filas(conn)] == [0, 1]

    def test_reanudar_no_vuelve_a_pedir_las_paginas_ya_almacenadas(self, conn):
        """El criterio de la tarea. Las páginas 0 y 1 ya están en L0; la
        segunda pasada pide la 1 (como control) y la 2, y **no pide la 0**.

        Sobre el mega-día esto es la diferencia entre 220 peticiones y 21."""
        registros = servidor_concesiones.registros_del_dia()
        self._interrumpido_en_la_pagina_2(conn, registros)

        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(registros, pedidas=pedidas)
        ) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert pedidas == [(1, 200), (2, 200)]
        assert resumen["desde_pagina"] == 1
        # La página de control vuelve idéntica: no se reescribe.
        assert resumen["sin_cambios"] == 1
        assert resumen["nuevas"] == 1
        # Y el día queda declarable, igual que si se hubiera traído entero.
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            registros, paginas=3, page_size=200
        )

    def test_no_se_reanuda_si_el_total_declarado_se_ha_movido(self, conn):
        """El día crece por el final entre las dos pasadas: 600 -> 630.

        La página de control (la 1) trae **exactamente el mismo
        contenido** -- se comprueba aquí abajo --, así que la comparación
        de contenido no puede ser lo que salve esta ventana. Lo único que
        se ha movido es el `totalElements` que declara la ventana entera, y
        es esa comprobación la que tiene que impedir la reanudación.

        Sin ella: las páginas 0 y 1 se quedan declarando 600 y las 2 y 3
        declaran 630, y `cobertura` ve dos estados de la fuente conviviendo
        para siempre."""
        registros = servidor_concesiones.registros_del_dia()
        self._interrumpido_en_la_pagina_2(conn, registros)

        crecido = dia_de(630)
        assert crecido[200:400] == registros[200:400]

        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(crecido, pedidas=pedidas)
        ) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert sorted({p for p, _ in pedidas}) == [0, 1, 2, 3]
        assert resumen["desde_pagina"] == 0
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            crecido, paginas=4, page_size=200
        )

    def test_no_se_reanuda_si_el_dia_se_ha_reordenado_conservando_el_total(
        self, conn
    ):
        """El caso que ninguna cifra delata, y por eso el que de verdad
        mide si la reanudación es segura.

        El día conserva su `totalElements` (600), su número de
        organizaciones y su número de personas físicas: los seis números
        de `cobertura()` son idénticos a los del día anterior, así que
        **cuadrar no distingue nada aquí**. Lo que ha cambiado es el
        contenido, y con él la posición de cada registro dentro de su
        página.

        Sin la comparación de contenido de la página de control, la
        reanudación seguiría desde la página 2 sobre la numeración nueva:
        la organización retirada seguiría almacenada en la página 0, el
        registro que se desplazó de la página 2 a la 1 no lo capturaría
        nadie, y la suma daría 600 igual. Por eso lo que se afirma aquí no
        es una cifra: es la lista de registros que L0 sostiene."""
        registros = servidor_concesiones.registros_del_dia()
        self._interrumpido_en_la_pagina_2(conn, registros)

        reordenado = self._reordenado(registros)
        assert len(reordenado) == len(registros)
        assert len(self._organizaciones(reordenado)) == len(
            self._organizaciones(registros)
        )
        assert reordenado != registros

        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(reordenado, pedidas=pedidas)
        ) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert sorted({p for p, _ in pedidas}) == [0, 1, 2]
        assert resumen["desde_pagina"] == 0
        # La cifra cuadra en los dos casos -- ésa es la trampa --, así que
        # lo que se exige es el contenido: L0 sostiene el día nuevo entero
        # y en su orden, no una mezcla de dos pasadas que sume 600.
        assert [
            r.registro["id"] for r in leer_ventana(conn, ventana=VENTANA)
        ] == [r["id"] for r in self._organizaciones(reordenado)]
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            reordenado, paginas=3, page_size=200
        )

    def test_un_prefijo_con_un_hueco_no_se_reanuda(self, conn):
        """Reanudar desde "la última página almacenada" sin exigir que las
        anteriores estén todas es reanudar sobre un agujero: las páginas 0
        y 2 almacenadas dicen "tengo hasta la 2" y la 1 no la tiene nadie.

        No es la forma en que un recorrido interrumpido deja L0 --
        `guardar_pagina` confirma en orden --, y justamente por eso: un
        prefijo con hueco significa que pasó otra cosa, y la respuesta a
        "no sé cómo llegó esto aquí" no puede ser saltársela."""
        registros = servidor_concesiones.registros_del_dia()
        for numero in (0, 2):
            contenido = servidor_concesiones.sobre(
                registros, pagina=numero, page_size=200
            )["content"]
            supervivientes, descartados = bdns.filtrar_personas_fisicas(contenido)
            _guardar(
                conn,
                supervivientes,
                pagina=numero,
                descartados=descartados,
                page_size=200,
                total_elements=servidor_concesiones.TOTAL,
            )

        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(registros, pedidas=pedidas)
        ) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert sorted({p for p, _ in pedidas}) == [0, 1, 2]
        assert resumen["desde_pagina"] == 0
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            registros, paginas=3, page_size=200
        )

    def test_una_pagina_rezagada_en_medio_del_prefijo_no_se_reanuda(self, conn):
        """Una página del prefijo declara un total viejo, y las de su
        alrededor el de hoy.

        Es el estado que L0 admite por ser append-only y no caducar nada:
        la última observación de la página 1 se quedó declarando 700
        mientras la 0 y la 2 declaran 800. **Sólo se cura volviéndosela a
        pedir**, y reanudar es exactamente no volver a pedirla: la
        reanudación seguiría desde la página 3, la rezagada se quedaría
        donde está y `cobertura` vería dos totales conviviendo para
        siempre -- el modo no convergente que el re-paginado entero sí
        deshace.

        Ninguna de las otras condiciones lo ve: el prefijo es contiguo,
        tiene tres páginas y lo almacenado (600) no llega al total (800),
        que es la firma exacta de un día interrumpido."""
        dia = dia_de(800)
        for numero, declarado in ((0, 800), (1, 700), (2, 800)):
            contenido = servidor_concesiones.sobre(
                dia, pagina=numero, page_size=200
            )["content"]
            supervivientes, descartados = bdns.filtrar_personas_fisicas(contenido)
            _guardar(
                conn,
                supervivientes,
                pagina=numero,
                descartados=descartados,
                page_size=200,
                total_elements=declarado,
            )

        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(dia, pedidas=pedidas)
        ) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert sorted({p for p, _ in pedidas}) == [0, 1, 2, 3]
        assert resumen["desde_pagina"] == 0
        # La rezagada se ha vuelto a pedir, así que el día vuelve a cuadrar.
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            dia, paginas=4, page_size=200
        )


class TestElDesempateDelRecorteVigente:
    """`_recorte_vigente` desempata la "última observación" por `fetched_at DESC,
    id DESC` en sus dos pasos: el `page_size` vigente (paso 1) y la última
    observación de cada página (paso 2). `v_cobertura` lleva la misma regla en
    sus dos subconsultas de `descartes de L0`, y
    `tests/db/test_vistas.py::TestCadaPaginaCuentaUnaVez::test_dos_recortes_a_la_misma_hora_desempata_el_id`
    ve el paso 1 de los dos lados.

    **El paso 2 no lo ve ningún test de comportamiento**: con `id ASC` en el
    `ORDER BY pagina, ...` de esta función, los 640 tests de L0, barrido,
    proyección, conteos, vistas y sus escenarios siguieron verdes (medido el
    2026-10-13). Por eso se queda como atadura de texto. Viene de
    `tests/db/test_descartes_vigentes_texto.py`, que buscaba las dos cadenas en
    el módulo entero: `guardar_pagina` y `reanudacion_almacenada` llevan cada
    una su copia, así que mutar sólo esta función la dejaba en verde. Aquí se
    lee el código de la función, no el del módulo. Sin base de datos."""

    def test_desempata_por_fetched_at_e_id_en_los_dos_pasos(self):
        fuente = inspect.getsource(paginas_redactadas._recorte_vigente)
        assert "ORDER BY fetched_at DESC, id DESC LIMIT 1" in fuente  # paso 1
        assert "ORDER BY pagina, fetched_at DESC, id DESC" in fuente  # paso 2
