"""Capa L0 para concesiones: hash de contenido y almacén append-only por
página.

Los seis criterios de la unidad 2 viven aquí y en tests/fuentes/test_bdns.py,
salvo el sexto (la serialización canónica es determinista), que desde la poda
del 2026-10-13 vive junto a su módulo, en tests/dominio/test_canonico.py. Cada
uno tiene que poder fallar; donde el criterio es "una guarda existe", el
test comprueba que la guarda *rechaza*, no solo que el camino feliz pasa.

Ver docs/superpowers/specs/ingestion/07-layers.md y 05-scope-rules.md.
"""

import hashlib
import json
from datetime import datetime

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
    PersonaFisicaEnL0,
    RegistroL0,
    cobertura,
    declaracion_vigente,
    guardar_pagina,
    leer_ventana,
    observaciones_de,
    serializar_canonico,
)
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
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0004)."""
    return conexion_migrada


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
    ventana=VENTANA,
):
    """`total_elements` por defecto es lo que trajo esta página: en los
    tests de una sola página la ventana entera cabe en ella, que es lo que
    las restricciones de la tabla exigen."""
    return guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=ventana,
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


@pytest.mark.db
class TestGuardarPagina:
    def test_un_registro_con_un_sustituto_solitario_no_impide_guardar_su_pagina(self, conn):
        """Llega a L0 para que la proyección aparte sólo ese registro."""
        roto = {**UNA_ORGANIZACION, "convocatoria": "TÍTULO \ud800 ROTO"}
        assert _guardar(conn, [roto, OTRA_ORGANIZACION]) == "nueva"
        assert _guardar(conn, [roto, OTRA_ORGANIZACION]) == "sin_cambios"
        leidos = [r.registro for r in leer_ventana(conn, ventana=VENTANA)]
        assert leidos == [roto, OTRA_ORGANIZACION]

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

    def test_el_mensaje_dice_donde_esta_la_persona_y_no_quien_es(self, conn):
        """B7 de la revisión del 2026-10-15: el mensaje acaba en
        `cola_de_trabajo.ultimo_error` y en las trazas, así que lleva la
        ventana, la página y la posición del registro -- con eso se
        encuentra -- y ningún valor suyo. La persona es inventada, y la
        página y la posición difieren para que una no pase por la otra."""
        persona = {
            "id": 918273,
            "beneficiario": "****1234* NOMBRE INVENTADO",
            "importe": 4321.5,
            "codConcesion": "SB-INVENTADA-77",
        }
        with pytest.raises(PersonaFisicaEnL0) as info:
            _guardar(conn, [UNA_ORGANIZACION, OTRA_ORGANIZACION, persona], pagina=3)

        mensaje = str(info.value)
        assert VENTANA in mensaje
        assert "página 3" in mensaje
        assert "posición 2" in mensaje
        assert "****1234*" not in mensaje
        assert "NOMBRE INVENTADO" not in mensaje
        for valor in persona.values():
            assert str(valor) not in mensaje, valor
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
        `fetched_at` de la que ya estaba no se ha movido.

        `total_elements=9` y no el que `_guardar` deriva (1 + 5): en un día
        de varias páginas la ventana declara más registros de los que trae
        cada página, y con el total derivado una comparación que mirase la
        cuenta de la propia página en vez del total declarado seguiría en
        verde aquí (comprobado mutando el código, poda del 2026-10-13)."""
        _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=9)
        antes = _filas(conn)

        espia = EspiaSQL(monkeypatch)
        estado = _guardar(conn, [UNA_ORGANIZACION], descartados=5, total_elements=9)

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
    *podía* cazarlo.

    Desde la Decisión B (2026-10-14) las dos reproducciones, la ventana que
    no se ingirió nunca, la ventana entera y coherente y el día a medias
    viven en un solo sitio, los escenarios de
    `tests/bdd/features/unidades/unidad-2-cobertura-o-ninguna-cifra.feature`,
    que además exigen las dos cifras en el mensaje. Aquí queda el caso que
    ninguno de ellos ejercita."""

    def test_una_ventana_que_suma_de_mas_tampoco_declara_cobertura(self, conn):
        """La mitad que faltaba de la tercera comprobación. Su docstring
        dice que la suma no puede "llegar (o pasarse)" del total
        declarado, y el caso de quedarse corta lo cubre el día a medias
        (el escenario «A window whose pages do not sum…» de
        unidad-2-cobertura-o-ninguna-cifra.feature); el de pasarse, nada
        -- una propiedad documentada sin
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

    def test_una_ventana_con_una_pagina_vieja_mas_alla_del_final_se_lee_entera(self, conn):
        """El día encoge de 600 a 380 y la página 2 vieja se queda declarando
        600 en disco: `leer_ventana` la deja fuera del recorte y devuelve
        sólo los registros de las páginas 0 y 1.

        Por qué: hasta B6 este escenario lanzaba `totalElements distintos`;
        desde que el recorte acaba en el final que declara la observación más
        nueva (diseño B6 §2.1) la página 2 queda fuera por aritmética y la
        ventana cuadra. Lo que sigue sin cuadrar, un recorrido interrumpido
        dentro del nuevo rango, lo cubre el test de `cobertura` homólogo.
        La comprobación de la suma contra el total la ejercita el test
        siguiente."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        encogido = servidor_concesiones.registros_del_dia()[:380]
        with cliente_con(servidor_concesiones.servidor(encogido)) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        registros = leer_ventana(conn, ventana=VENTANA)

        assert {r.pagina for r in registros} == {0, 1}
        organizaciones = [r for r in encogido if not r["beneficiario"].startswith("*")]
        assert [r.registro["id"] for r in registros] == [r["id"] for r in organizaciones]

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
        encoge de 600 a 380; así era antes de diseño B6 §2.1, que hoy lo
        deja cuadrar) disparaba `totalElements distintos` antes de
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
        vieja a la vigente -- tenga algo con lo que no coincidir.

        Va a `page_size=2` y no a 200 porque el recorte acaba donde acaba el
        día (diseño B6 §2.1): con 4 registros declarados, una página 1 de 200
        empezaría más allá del final y no entraría en la lectura."""
        org_a = {"id": 9001, "beneficiario": "A90010000 ORG A"}
        org_b = {"id": 9002, "beneficiario": "A90020000 ORG B"}
        org_c = {"id": 9003, "beneficiario": "A90030000 ORG C"}
        org_d = {"id": 9004, "beneficiario": "A90040000 ORG D"}

        # Cada página: una observación vieja (descartada por el recorte) y la
        # vigente, con su propio contenido y su propia URL. `total_elements`
        # de la vieja no tiene que cuadrar con nada -- no es la que cuenta.
        # En el orden de dos recorridos de verdad, el viejo entero y luego el
        # vigente entero: una vieja de la página 1 escrita después de la
        # vigente de la 0 dejaría a ésta atrás del último cambio de total y el
        # recorte se negaría (diseño B6 §2.1, la revisión de puerta, N-2).
        _guardar(
            conn, [org_a], pagina=0, descartados=0, total_elements=10,
            source_url="https://x/pagina0-vieja", page_size=2,
        )
        _guardar(
            conn, [org_c], pagina=1, descartados=0, total_elements=10,
            source_url="https://x/pagina1-vieja", page_size=2,
        )
        _guardar(
            conn, [org_a, org_b], pagina=0, descartados=0, total_elements=4,
            source_url="https://x/pagina0-vigente", page_size=2,
        )
        _guardar(
            conn, [org_c, org_d], pagina=1, descartados=0, total_elements=4,
            source_url="https://x/pagina1-vigente", page_size=2,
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


def _paginas_con_sus_ids(conn) -> list[tuple[int, datetime, list[int]]]:
    """Cada observación de `l0_paginas` a `page_size=200` en orden de escritura:
    su página, su `fetched_at` y los `id` de los registros que guarda."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pagina, fetched_at, contenido FROM l0_paginas "
            "WHERE ventana = %s AND page_size = 200 ORDER BY id",
            (VENTANA,),
        )
        return [
            (pagina, fetched_at, [r["id"] for r in json.loads(contenido)])
            for pagina, fetched_at, contenido in cur.fetchall()
        ]


@pytest.mark.db
class TestUltimaPaginaVista:
    """`ultima_pagina_vista`: el `fetched_at` más nuevo de cualquier página de la
    ventana, cuadre o no el recorte (diseño B6 §2.3). Es con lo que se compara
    la aceptación de una persona."""

    def _fetched_at_mas_nuevo(self, conn, ventana: str):
        with conn.cursor() as cur:
            cur.execute("SELECT max(fetched_at) FROM l0_paginas WHERE ventana = %s", (ventana,))
            (visto,) = cur.fetchone()
        conn.rollback()
        return visto

    def test_una_ventana_sin_paginas_da_none(self, conn):
        assert paginas_redactadas.ultima_pagina_vista(conn, ventana=VENTANA) is None

    def test_es_el_fetched_at_mas_nuevo_de_cualquier_page_size(self, conn):
        """Dos recorridos con `pageSize` distinto: el recorte vigente es el
        segundo, pero la última página vista es la más nueva de las dos, y una
        ventana que no cuadra también tiene la suya."""
        _guardar(conn, [UNA_ORGANIZACION], page_size=200)
        _guardar(conn, [UNA_ORGANIZACION], page_size=100, descartados=1)

        visto = paginas_redactadas.ultima_pagina_vista(conn, ventana=VENTANA)

        assert visto == self._fetched_at_mas_nuevo(conn, VENTANA)
        assert visto is not None

    def test_una_ventana_que_no_cuadra_tambien_tiene_ultima_pagina(self, conn):
        _guardar(conn, [UNA_ORGANIZACION], total_elements=5)

        assert paginas_redactadas.ultima_pagina_vista(conn, ventana=VENTANA) is not None

    def test_la_pagina_de_otra_ventana_no_cuenta(self, conn):
        _guardar(conn, [UNA_ORGANIZACION], ventana="2026-09-05")

        assert paginas_redactadas.ultima_pagina_vista(conn, ventana=VENTANA) is None


@pytest.mark.db
class TestDeclaracionVigente:
    """`declaracion_vigente`: el total que declara el recorte y cuándo se
    observó (diseño B6 §2.1). Es lo que lee la proyección para decidir si una
    merma está confirmada."""

    def test_una_ventana_sin_observaciones_da_none(self, conn):
        assert declaracion_vigente(conn, ventana=VENTANA) is None

    def test_declara_el_total_y_la_pagina_mas_nueva_del_recorte(self, conn):
        """`observada_en` es el máximo de `fetched_at` entre las páginas del
        recorte: un `min(` lo pondría en la primera página."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        declaracion = declaracion_vigente(conn, ventana=VENTANA)

        assert declaracion is not None
        assert declaracion.total_elements == servidor_concesiones.TOTAL
        observaciones = _paginas_con_sus_ids(conn)
        assert len({f for _, f, _ in observaciones}) == 3
        assert declaracion.observada_en == max(f for _, f, _ in observaciones)
        assert declaracion.observada_en != min(f for _, f, _ in observaciones)

    def test_una_ventana_que_no_cuadra_lanza(self, conn):
        _guardar(conn, [UNA_ORGANIZACION], total_elements=5)

        with pytest.raises(CoberturaIrreconciliable):
            declaracion_vigente(conn, ventana=VENTANA)

    def _recorrer(self, conn, cuantos: int, *, page_size: int = 200) -> None:
        with cliente_con(servidor_concesiones.servidor(dia_de(cuantos))) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=page_size)

    def test_un_dia_recorrido_otra_vez_mas_pequeno_declara_el_total_anterior(self, conn):
        """`total_anterior` es el de la observación **más nueva** anterior al
        recorte, no el de la primera: tres recorridos, 300, 350 y 250."""
        self._recorrer(conn, 300)
        self._recorrer(conn, 350)
        self._recorrer(conn, 250)

        declaracion = declaracion_vigente(conn, ventana=VENTANA)

        assert declaracion is not None
        assert declaracion.total_elements == 250
        assert declaracion.total_anterior == 350

    def test_un_dia_recorrido_una_sola_vez_no_tiene_total_anterior(self, conn):
        self._recorrer(conn, servidor_concesiones.TOTAL)

        declaracion = declaracion_vigente(conn, ventana=VENTANA)

        assert declaracion is not None
        assert declaracion.total_anterior is None

    def test_un_dia_que_crecio_declara_el_total_anterior_mas_pequeno(self, conn):
        self._recorrer(conn, 380)
        self._recorrer(conn, servidor_concesiones.TOTAL)

        declaracion = declaracion_vigente(conn, ventana=VENTANA)

        assert declaracion is not None
        assert declaracion.total_elements == servidor_concesiones.TOTAL
        assert declaracion.total_anterior == 380

    def test_el_total_anterior_viene_de_cualquier_page_size(self, conn):
        self._recorrer(conn, 300, page_size=100)
        self._recorrer(conn, 250, page_size=200)

        declaracion = declaracion_vigente(conn, ventana=VENTANA)

        assert declaracion is not None
        assert declaracion.total_anterior == 300


@pytest.mark.db
class TestObservacionesDe:
    """`observaciones_de`: de cuándo es la página que sostiene cada `id` en el
    recorte cuadrado de la ventana (diseño B6 §2.1). Es lo que decide qué
    ventana habla cuando un mismo `id` aparece en dos días."""

    def test_cada_id_lleva_el_fetched_at_de_su_pagina(self, conn):
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        paginas = _paginas_con_sus_ids(conn)
        primera, ultima = paginas[0], paginas[2]
        id_primero, id_ultimo = primera[2][0], ultima[2][0]

        vistos = observaciones_de(
            conn, ventana=VENTANA, ids={id_primero, id_ultimo, -7}
        )

        assert vistos == {id_primero: primera[1], id_ultimo: ultima[1]}
        assert primera[1] != ultima[1]

    def test_un_id_que_no_esta_en_la_ventana_no_aparece(self, conn):
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        assert observaciones_de(conn, ventana=VENTANA, ids={-7}) == {}

    def test_una_ventana_sin_observaciones_da_none(self, conn):
        """`None`, distinto de un diccionario vacío: L0 no puede decir nada de
        ese día, y la proyección deja L1 como está (diseño B6 §2.4)."""
        assert observaciones_de(conn, ventana=VENTANA, ids={1, 2}) is None

    def test_una_ventana_que_no_cuadra_da_none(self, conn):
        """Una ventana cuyo recorte no cuadra queda fuera de la proyección, y
        tampoco dice de cuándo es ninguna de sus copias: devolver las fechas de
        una lectura que se niega haría hablar a un día que `leer_ventana` no deja
        leer (diseño B6 §2.4)."""
        _guardar(conn, [UNA_ORGANIZACION], total_elements=5)

        assert observaciones_de(conn, ventana=VENTANA, ids={1}) is None

    def test_un_registro_sin_id_no_aparece_y_no_tumba_la_lectura(self, conn):
        """Revisión de la PR 15: `recorrer_dia` deja llegar a L0 un registro sin
        `id` entero para que la proyección lo ponga en cuarentena él solo. Aquí
        no es ninguno de los buscados, que son `id` de L1, y leerlo con
        `registro["id"]` tumbaba con `KeyError` la proyección de otro día."""
        sin_id = {k: v for k, v in OTRA_ORGANIZACION.items() if k != "id"}
        con_nulo = {**OTRA_ORGANIZACION, "id": None, "importe": 30.0}
        _guardar(conn, [UNA_ORGANIZACION, sin_id, con_nulo])

        vistos = observaciones_de(conn, ventana=VENTANA, ids={1, 2})

        assert vistos is not None and set(vistos) == {1}

    def test_un_id_que_no_es_un_entero_no_pasa_por_el_de_una_concesion(self, conn):
        """Para Python `True == 1` y `2.0 == 2`, y una lista no entra en un
        conjunto. Esos registros van a la cuarentena y L1 no los tiene: si
        aquí pasaran por la concesión 1 o la 2, su día desplazaría a la copia
        buena de otro día, y la lista tumbaría la lectura con `TypeError`."""
        con_true = {**UNA_ORGANIZACION, "id": True}
        con_real = {**OTRA_ORGANIZACION, "id": 2.0}
        con_lista = {**OTRA_ORGANIZACION, "id": [2], "importe": 30.0}
        _guardar(conn, [con_true, con_real, con_lista])

        assert observaciones_de(conn, ventana=VENTANA, ids={1, 2}) == {}

    def test_una_pagina_vieja_mas_alla_del_final_no_se_lee(self, conn):
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        paginas = _paginas_con_sus_ids(conn)
        id_viejo, id_vivo = paginas[2][2][0], paginas[0][2][0]

        with cliente_con(servidor_concesiones.servidor(dia_de(380))) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        vistos = observaciones_de(conn, ventana=VENTANA, ids={id_viejo, id_vivo})

        assert set(vistos) == {id_vivo}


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

    def test_un_dia_que_encoge_perdiendo_una_pagina_vuelve_a_cuadrar(
        self, conn, monkeypatch
    ):
        """600 registros en 3 páginas encogen a 380, que caben en 2: la
        ventana vuelve a declarar su cobertura aunque la página 2 vieja siga
        en la tabla.

        Las páginas 0 y 1 reciben observación nueva declarando 380; la 2 ya
        no existe en la fuente, nadie la vuelve a pedir y su última
        observación se queda declarando 600. Hasta B6 eso dejaba dos totales
        conviviendo y `cobertura` se negaba para siempre. Ahora el recorte
        acaba donde la observación más nueva dice que acaba el día
        (`pagina * page_size < total_elements`): la página 2 empieza en el
        registro 400, más allá de los 380, y queda fuera por aritmética.

        Por qué no se marca nada en L0: L0 es append-only y esa observación
        es historia de lo que la fuente declaró; basta con que el recorte no
        la lea (diseño B6 §2.1). Por eso se comprueba que sigue en la tabla.
        Si un interrumpido dentro del nuevo rango sigue sin cuadrar es otro
        test, `test_un_recorrido_interrumpido_dentro_del_nuevo_rango_...`."""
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

        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            encogido, paginas=2, page_size=200
        )

        # Nada se borró ni se marcó: la página 2 vieja sigue ahí declarando 600.
        vieja = [f for f in _filas(conn) if f["pagina"] == 2]
        assert len(vieja) == 1
        assert vieja[0]["total_elements"] == servidor_concesiones.TOTAL

        # Y el día ya está quieto: volver a paginarlo no escribe nada.
        segundo = self._sin_escrituras(conn, monkeypatch, encogido)
        assert segundo["sin_cambios"] == 2
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            encogido, paginas=2, page_size=200
        )

    def test_un_recorrido_interrumpido_dentro_del_nuevo_rango_sigue_sin_cuadrar(
        self, conn
    ):
        """El día encoge de 600 a 380 y el recorrido se corta tras la página
        0: la 1, que sigue dentro del nuevo rango, declara todavía 600.

        Por qué no cuadra: el recorte acaba en el registro 380, así que
        incluye las páginas 0 y 1, y declaran totales distintos. Es la
        guarda que impide que el corte de B6 esconda un día a medias
        (diseño B6 §2.1)."""
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)

        primera = dia_de(380)[:200]
        organizaciones = [r for r in primera if not r["beneficiario"].startswith("*")]
        _guardar(
            conn,
            organizaciones,
            pagina=0,
            descartados=len(primera) - len(organizaciones),
            total_elements=380,
        )

        with pytest.raises(CoberturaIrreconciliable, match="totalElements distintos"):
            cobertura(conn, ventana=VENTANA)

    def test_la_pagina_mas_nueva_mas_alla_de_su_propio_final_no_cuadra(self, conn):
        """La página 0 declara 3 y 3 registros; después llega una observación
        más nueva de la página 1 declarando un total de 2.

        Por qué no cuadra: una página de `page_size=200` que empieza en el
        registro 200 no cabe en un día de 2, así que la fuente se contradice.
        Lo rechaza la guarda sobre la propia observación más nueva
        (`pagina * page_size < total_elements`), antes de mirar el recorte
        (diseño B6 §2.1)."""
        tres = [
            UNA_ORGANIZACION,
            OTRA_ORGANIZACION,
            {"id": 4, "beneficiario": "C28000002 ORG TRES", "importe": 1.0},
        ]
        _guardar(conn, tres, pagina=0)
        _guardar(
            conn,
            [{"id": 5, "beneficiario": "D28000003 ORG CUATRO", "importe": 2.0}],
            pagina=1,
            total_elements=2,
        )

        with pytest.raises(
            CoberturaIrreconciliable, match="más allá de su propio final"
        ):
            cobertura(conn, ventana=VENTANA)

    def test_una_unica_pagina_mas_alla_de_su_propio_final_no_declara_cobertura(
        self, conn
    ):
        """La única observación de la ventana es la página 1 a `page_size=200`
        declarando un total de 2: empieza en el registro 200, más allá de su
        propio final. `cobertura` se niega y `observaciones_de` no puede decir
        nada.

        Por qué: es el caso en que el recorte quedaría vacío. Lo para la
        guarda sobre la observación más nueva, antes de la consulta del
        recorte, así que lo que se comprueba es su mensaje (diseño B6 §2.1)."""
        _guardar(
            conn,
            [UNA_ORGANIZACION],
            pagina=1,
            total_elements=2,
        )

        with pytest.raises(
            CoberturaIrreconciliable, match="más allá de su propio final"
        ):
            cobertura(conn, ventana=VENTANA)
        assert observaciones_de(conn, ventana=VENTANA, ids={1}) is None

    def test_una_pagina_mas_nueva_fuera_de_su_final_no_cuadra_por_coincidencia(
        self, conn
    ):
        """La página 0 declara 2 con 2 registros, y después llega la página 1
        a `page_size=200` declarando también 2: el recorte (página 0) sumaría
        2 de 2 y cuadraría, ignorando una observación más nueva que se
        contradice.

        Por qué se rechaza igual: que el total coincida no hace creíble una
        página que empieza en el registro 200 de un día de 2. La guarda mira
        la observación más nueva por sí misma, no a través del recorte
        (diseño B6 §2.1)."""
        _guardar(conn, [UNA_ORGANIZACION, OTRA_ORGANIZACION], pagina=0)
        _guardar(
            conn,
            [{"id": 5, "beneficiario": "D28000003 ORG CUATRO", "importe": 2.0}],
            pagina=1,
            total_elements=2,
        )

        with pytest.raises(
            CoberturaIrreconciliable, match="más allá de su propio final"
        ):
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

        Dicho en una frase, porque es la forma precisa del límite que había y
        conviene no exagerarlo en ninguna de las dos direcciones: lo que no
        convergía no era encoger, era **perder una página entera**. Eso valía
        antes del diseño B6 §2.1: ahora el recorte acaba donde acaba el total
        declarado y un día que pierde una página también cuadra."""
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


def _organizaciones(*ids: int) -> list[dict]:
    """Una organización por `id`, distinta de las demás y sin ser persona física."""
    return [
        {"id": i, "beneficiario": f"A2810{i:04d} ORG {i}", "importe": float(i)}
        for i in ids
    ]


@pytest.mark.db
class TestUnDiaQueRegresaAlTotalViejo:
    """Un día que encoge y vuelve a crecer (diseño B6 §2.1, la revisión de
    puerta, N-2). Seis registros a `page_size=3` encogen a tres: su recorrido
    reescribe la página 0 con el total 3 y la 1 queda más allá del final. Al
    crecer otra vez a seis, la 1 vieja declara ya el total recuperado: sin una
    regla más, un recorrido que se corta tras la página 0 deja un recorte de
    una página nueva y una vieja que suma seis y cuadra, con registros de antes
    del encogimiento. La regla: una página del recorte observada antes del
    último cambio de total de la ventana no se alcanzó en el recorrido que fijó
    el total vigente, y el recorte se niega."""

    def _dia_encogido(self, conn) -> None:
        """Seis registros en dos páginas de tres, y después el día de tres."""
        _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=6)
        _guardar(conn, _organizaciones(4, 5, 6), pagina=1, page_size=3, total_elements=6)
        _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=3)
        assert cobertura(conn, ventana=VENTANA)["total_elements"] == 3

    def _regreso_parcial(self, conn) -> None:
        """El día vuelve a seis y el recorrido se corta tras la página 0."""
        self._dia_encogido(conn)
        estado = _guardar(
            conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=6
        )
        assert estado == "redeclarada"

    def test_un_regreso_parcial_con_la_pagina_vieja_no_cuadra(self, conn):
        self._regreso_parcial(conn)

        with pytest.raises(CoberturaIrreconciliable, match="último cambio de total"):
            cobertura(conn, ventana=VENTANA)
        with pytest.raises(CoberturaIrreconciliable, match="último cambio de total"):
            leer_ventana(conn, ventana=VENTANA)
        with pytest.raises(CoberturaIrreconciliable, match="último cambio de total"):
            declaracion_vigente(conn, ventana=VENTANA)
        assert observaciones_de(conn, ventana=VENTANA, ids={4}) is None

    def test_el_mensaje_nombra_la_pagina_y_el_instante_del_ultimo_cambio(self, conn):
        self._regreso_parcial(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fetched_at FROM l0_paginas WHERE ventana = %s "
                "AND pagina = 0 AND total_elements = 3",
                (VENTANA,),
            )
            (cambio,) = cur.fetchone()
        conn.rollback()

        with pytest.raises(CoberturaIrreconciliable) as excinfo:
            cobertura(conn, ventana=VENTANA)

        assert "página 1" in str(excinfo.value)
        assert str(cambio) in str(excinfo.value)

    def test_el_recorrido_completo_con_registros_nuevos_cuadra_y_solo_lee_los_nuevos(
        self, conn
    ):
        """La página 1 vuelve distinta (7, 8 y 9): se escribe, y el recorte son
        las dos páginas nuevas, sin rastro de 4, 5 y 6."""
        self._regreso_parcial(conn)

        estado = _guardar(
            conn, _organizaciones(7, 8, 9), pagina=1, page_size=3, total_elements=6
        )

        assert estado == "modificada"
        assert cobertura(conn, ventana=VENTANA)["registros"] == 6
        assert [r.registro["id"] for r in leer_ventana(conn, ventana=VENTANA)] == [
            1, 2, 3, 7, 8, 9
        ]

    def test_el_recorrido_completo_con_los_mismos_registros_tambien_cuadra(self, conn):
        """La página 1 vuelve idéntica a la que ya había, con el mismo total que
        declaraba: sin la regla de `guardar_pagina` quedaría `sin_cambios`, con su
        `fetched_at` de antes del encogimiento, y el recorte se negaría por
        mucho que se re-paginase. Se escribe una observación (`redeclarada`)."""
        self._regreso_parcial(conn)

        estado = _guardar(
            conn, _organizaciones(4, 5, 6), pagina=1, page_size=3, total_elements=6
        )

        assert estado == "redeclarada"
        assert cobertura(conn, ventana=VENTANA)["registros"] == 6
        assert [r.registro["id"] for r in leer_ventana(conn, ventana=VENTANA)] == [
            1, 2, 3, 4, 5, 6
        ]
        # Y ya está quieto: otra pasada no escribe nada.
        assert (
            _guardar(conn, _organizaciones(4, 5, 6), pagina=1, page_size=3, total_elements=6)
            == "sin_cambios"
        )

    def test_un_dia_que_encoge_y_vuelve_a_crecer_re_paginado_entero_cuadra(self, conn):
        """El mismo regreso por `ingerir_dia`, con la fixture de 600 en tres
        páginas de 200: 600, 380, 600. La página 2 no se pide en el recorrido
        pequeño y vuelve idéntica en el grande."""
        for cuantos in (servidor_concesiones.TOTAL, 380, servidor_concesiones.TOTAL):
            with cliente_con(servidor_concesiones.servidor(dia_de(cuantos))) as cliente:
                resumen = ingerir_dia(
                    conn, cliente, servidor_concesiones.DIA, page_size=200
                )

        # p0 y p2 sólo cambian de total, p1 vuelve a su contenido de antes.
        assert resumen["redeclaradas"] == 2
        assert resumen["modificadas"] == 1
        assert resumen["sin_cambios"] == 0
        assert cobertura(conn, ventana=VENTANA) == cobertura_esperada(
            dia_de(servidor_concesiones.TOTAL), paginas=3, page_size=200
        )

    def test_encoger_y_volver_a_recorrer_sin_cambiar_el_total_sigue_cuadrando(self, conn):
        """Ninguna regla nueva sobra aquí: tras el encogimiento, un recorrido que
        declara el mismo total escribe `sin_cambios` y el recorte, de una sola
        página, cuadra sin que la 1 vieja entre."""
        self._dia_encogido(conn)

        estado = _guardar(
            conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=3
        )

        assert estado == "sin_cambios"
        assert cobertura(conn, ventana=VENTANA) == {
            "paginas": 1, "page_size": 3, "total_elements": 3,
            "registros": 3, "descartados": 0, "recibidos": 3,
        }

    def test_un_cambio_de_page_size_sigue_cuadrando(self, conn):
        """El total no se mueve: de 3 a 2 y vuelta a 3 con seis registros, ninguna
        observación declara otro total y nada queda atrás."""
        _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=6)
        _guardar(conn, _organizaciones(4, 5, 6), pagina=1, page_size=3, total_elements=6)
        for pagina, ids in enumerate(((1, 2), (3, 4), (5, 6))):
            _guardar(conn, _organizaciones(*ids), pagina=pagina, page_size=2, total_elements=6)
        assert cobertura(conn, ventana=VENTANA)["page_size"] == 2

        # Vuelta a 3: sus páginas ya estaban y no cambian, así que no se escribe
        # nada y el recorte sigue siendo el de 2, el más nuevo, que cuadra.
        assert (
            _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=6)
            == "sin_cambios"
        )
        assert (
            _guardar(conn, _organizaciones(4, 5, 6), pagina=1, page_size=3, total_elements=6)
            == "sin_cambios"
        )
        assert cobertura(conn, ventana=VENTANA)["page_size"] == 2
        assert cobertura(conn, ventana=VENTANA)["recibidos"] == 6

    def test_un_cambio_de_page_size_con_otro_total_de_por_medio_tambien_cuadra(self, conn):
        """A page_size 3 con seis registros; el día pasa a cinco y se recorre a
        page_size 2; vuelve a seis a page_size 3 con las mismas páginas. Las dos
        páginas de 3 son anteriores al total de cinco y se re-observan."""
        _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=6)
        _guardar(conn, _organizaciones(4, 5, 6), pagina=1, page_size=3, total_elements=6)
        for pagina, ids in enumerate(((1, 2), (3, 4), (5,))):
            _guardar(conn, _organizaciones(*ids), pagina=pagina, page_size=2, total_elements=5)
        assert cobertura(conn, ventana=VENTANA)["total_elements"] == 5

        assert (
            _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=6)
            == "redeclarada"
        )
        assert (
            _guardar(conn, _organizaciones(4, 5, 6), pagina=1, page_size=3, total_elements=6)
            == "redeclarada"
        )
        assert cobertura(conn, ventana=VENTANA)["recibidos"] == 6

    def test_otra_ventana_con_otro_total_no_cuenta(self, conn):
        """El cambio de total es de la ventana: lo que declara otro día no
        envejece las páginas de éste."""
        _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=3)
        _guardar(
            conn, _organizaciones(4, 5), pagina=0, page_size=3, total_elements=2,
            ventana="2026-09-04",
        )
        assert (
            _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=3)
            == "sin_cambios"
        )
        assert cobertura(conn, ventana=VENTANA)["registros"] == 3

    def test_la_reanudacion_no_cambia_con_un_cambio_de_total_en_la_historia(self, conn):
        """Un recorrido interrumpido tras un cambio de total se sigue reanudando:
        sus páginas son posteriores al cambio y declaran un solo total."""
        _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=3)
        _guardar(conn, _organizaciones(1, 2, 3), pagina=0, page_size=3, total_elements=9)
        _guardar(conn, _organizaciones(4, 5, 6), pagina=1, page_size=3, total_elements=9)

        reanudacion = paginas_redactadas.reanudacion_almacenada(
            conn,
            ventana=VENTANA,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            page_size=3,
        )

        assert reanudacion is not None
        assert reanudacion.pagina_control == 1
        assert reanudacion.total_elements == 9
        assert reanudacion.recibidos_antes == 3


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
    `ErrorIngesta`.

    Los dos casos que motivan la distinción -- la página que no cabe en su
    `page_size` se envuelve, el hash roto sube crudo -- viven desde la
    Decisión B (2026-10-14) sólo en
    `tests/bdd/features/unidades/unidad-2-un-bug-no-es-una-anomalia-de-la-fuente.feature`,
    que además exige que el mensaje nombre la restricción y que la conexión
    vuelva utilizable sin un `rollback` a mano."""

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

    def test_una_pagina_guardada_dos_veces_cuenta_por_su_ultima_observacion(
        self, conn
    ):
        """La página 0 está guardada dos veces, y sólo la última declara el
        total de hoy.

        Así lo deja una historia corriente: una primera pasada guardó la
        página 0 cuando el día declaraba 700 y se cortó; el día creció a
        800; la segunda pasada empezó otra vez por la 0 --con una sola
        página almacenada no hay reanudación--, la volvió a guardar
        (`redeclarada`: mismo contenido, mismos descartes, otro total),
        guardó la 1 y se cortó en la 2. L0 es append-only, así que la
        observación de las 10:00 sigue al lado de la de las 14:00.

        Contando la última observación de cada página, el prefijo es
        contiguo, declara un solo total (800) y no llega a él: se reanuda
        desde la 1. Contando la más antigua de la 0, el prefijo declara 700
        y 800, la condición 3 lo rechaza y un día que ya se podía seguir se
        vuelve a pedir entero. Con `fetched_at ASC` en el `ORDER BY` de
        `reanudacion_almacenada`, los 272 tests de este fichero,
        `test_vistas.py`, `test_conteos.py`, `comandos/test_cobertura.py` y
        `comandos/test_barrido.py` seguían en verde (medido el 2026-10-14):
        los demás de esta clase llegan a preguntar por la reanudación sin
        ninguna página guardada dos veces.

        Las filas se escriben a mano porque la hora de cada observación es
        el dato. El `id DESC` que desempata detrás de `fetched_at` no se
        prueba: `fetched_at` está en el grano `l0_paginas_grano`, así que
        dos observaciones de la misma página nunca empatan."""
        # (pagina, fetched_at, total_elements, registros, descartados). El
        # hash sale del número de página: las dos observaciones de la 0 son
        # el mismo contenido. `contenido` no lo lee la función.
        for pagina, fetched_at, total, registros, descartados in (
            (0, "2026-09-03T10:00:00+00:00", 700, 190, 10),
            (0, "2026-09-03T14:00:00+00:00", 800, 190, 10),
            (1, "2026-09-03T14:00:05+00:00", 800, 185, 15),
        ):
            conn.execute(
                "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
                " pagina, fetched_at, total_elements, contenido, content_hash,"
                " registros, registros_descartados, source_url, parser_version)"
                " VALUES (%s, %s, %s, 200, %s, %s, %s, '[]', %s, %s, %s, %s, %s)",
                (
                    paginas_redactadas.FUENTE_BDNS,
                    bdns.ENDPOINT_CONCESIONES,
                    VENTANA,
                    pagina,
                    fetched_at,
                    total,
                    hashlib.sha256(f"pagina {pagina}".encode()).hexdigest(),
                    registros,
                    descartados,
                    SOURCE_URL,
                    PARSER_VERSION,
                ),
            )
        conn.commit()

        reanudacion = paginas_redactadas.reanudacion_almacenada(
            conn,
            ventana=VENTANA,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            page_size=200,
        )

        assert reanudacion == bdns.Reanudacion(
            pagina_control=1,
            recibidos_antes=200,
            total_elements=800,
            content_hash=hashlib.sha256(b"pagina 1").hexdigest(),
            descartados=15,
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


class TestRecorteVigenteTiposDeFila:
    """Revisión de la tarea 2, ronda 2. `_recorte_vigente` devolvía un
    único tipo de fila con `contenido: str | None`, y `None` era el valor
    real cuando se llamaba con `con_contenido=False` (el caso de
    `cobertura`): un contrato implícito -- "si vas a leer `contenido`,
    acuérdate de pasar `con_contenido=True`" -- que un tercer llamante
    futuro podía pisar sin ningún aviso, obteniendo `None` donde espera
    texto y notándolo, si acaso, muy lejos de aquí.

    Ahora son dos tipos: `_FilaVigenteConContenido` tiene el campo,
    `_FilaVigenteSinContenido` no lo tiene en absoluto. Pisar el contrato
    es un `AttributeError` inmediato, en el sitio exacto donde se pisa,
    no un valor que viaja.

    Se quitó el 2026-10-13 y volvió el 2026-10-14: con `fila_cls =
    _FilaVigenteConContenido` también cuando no se pide el contenido, la
    tanda entera seguía verde, porque ningún llamante de hoy lee el campo
    sin pedirlo. Este test es el contrato para el siguiente. Sus dos
    hermanos siguen fuera: lo que veían lo ven
    `TestLeerVentana::test_las_coordenadas_apuntan_a_la_fila_de_l0_de_cada_registro`
    y `TestCoberturaReconcilia`."""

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
            _ = recorte.filas[0].contenido


def _instante(conn):
    """El reloj de la base, en una transacción propia que se cierra: la
    siguiente escritura empieza después y su `now()` es posterior."""
    (ahora,) = conn.execute("SELECT clock_timestamp()").fetchone()
    conn.rollback()
    return ahora


class TestVentanasTocadas:
    def test_ventanas_tocadas_ve_el_dia_repaginado_y_no_el_identico(self, conn):
        dia_a, dia_b = "2025-03-12", "2025-03-13"
        antes = _instante(conn)
        _guardar(conn, [UNA_ORGANIZACION], ventana=dia_a)
        _guardar(conn, [UNA_ORGANIZACION], ventana=dia_b)
        desde = _instante(conn)

        cambiada = {**UNA_ORGANIZACION, "importe": 99.0}
        assert _guardar(conn, [cambiada], ventana=dia_a) == "modificada"
        assert _guardar(conn, [UNA_ORGANIZACION], ventana=dia_b) == "sin_cambios"

        assert paginas_redactadas.ventanas_tocadas(conn, desde=desde) == [dia_a]
        assert paginas_redactadas.ventanas_tocadas(conn, desde=antes) == [dia_a, dia_b]
