"""Capa L0 para concesiones: serialización canónica, hash de contenido y
almacén append-only por página.

Los seis criterios de la unidad 2 viven aquí y en tests/test_bdns.py. Cada
uno tiene que poder fallar; donde el criterio es "una guarda existe", el
test comprueba que la guarda *rechaza*, no solo que el camino feliz pasa.

Ver docs/superpowers/specs/ingestion/07-layers.md y 05-scope-rules.md.
"""

import hashlib
import json

import httpx
import psycopg
import pytest

import servidor_concesiones
# `cliente_con` vive en test_bdns.py y se importa en vez de copiarse: es el
# mismo protocolo de cliente de prueba y dos copias podrían divergir.
from test_bdns import cliente_con

from boe_agent.db import l0
from boe_agent.db.l0 import (
    PARSER_VERSION,
    CoberturaIrreconciliable,
    PaginaIncoherente,
    PersonaFisicaEnL0,
    cobertura,
    guardar_pagina,
    hash_canonico,
    ingerir_dia,
    serializar_canonico,
)
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import BeneficiarioAusente, VentanaVacia
from boe_agent.http import BloqueoWAF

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
        fuente=l0.FUENTE_BDNS,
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

    def test_es_estable_entre_llamadas(self):
        registros = servidor_concesiones.registros_del_dia()
        assert serializar_canonico(registros) == serializar_canonico(registros)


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
        monkeypatch.setattr(l0, "_TABLA", "l0_jsonb")

        with pytest.raises(l0.ContenidoAlterado, match="jsonb"):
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
        `_CONTADOR[estado]`, así que un estado nuevo sin entrada allí no es
        un contador que falte: es un `KeyError` en mitad de una descarga de
        215 páginas, con las anteriores ya confirmadas.

        Se comprueba ejercitando de verdad los cinco caminos y comparando
        contra las claves de `_CONTADOR`, no contra una lista escrita a
        mano en este fichero: dos listas a mano envejecen juntas. La
        igualdad va en los dos sentidos -- una entrada de `_CONTADOR` que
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

        assert estados == set(l0._CONTADOR)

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
        """El reparto por estado se arranca desde `_CONTADOR`, no desde un
        dict escrito a mano al lado: con dos listas, un estado nuevo suma
        sobre una clave que nadie lee y el resumen informa de menos páginas
        de las que se tocaron sin que nada falle."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            resumen = ingerir_dia(
                conn, cliente, servidor_concesiones.DIA, page_size=200
            )

        assert set(l0._CONTADOR.values()) <= set(resumen)
        assert sum(resumen[n] for n in l0._CONTADOR.values()) == resumen["paginas"]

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
            "page_size": l0.PAGE_SIZE_POR_DEFECTO,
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
            "page_size": l0.PAGE_SIZE_POR_DEFECTO,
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
        monkeypatch.setattr(l0, "hash_canonico", lambda _canonico: "no-es-un-sha256")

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

        clasificadas = l0._CHECKS_DE_LA_FUENTE | l0._CHECKS_DE_ESTE_CODIGO

        assert en_la_tabla, "la tabla debería tener restricciones CHECK"
        assert en_la_tabla == clasificadas, (
            "hay restricciones CHECK sin clasificar (o clasificadas y ya "
            f"inexistentes): {en_la_tabla ^ clasificadas}"
        )
        # Y ninguna en las dos listas a la vez.
        assert not (l0._CHECKS_DE_LA_FUENTE & l0._CHECKS_DE_ESTE_CODIGO)
