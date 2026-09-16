"""Cada CHECK de 0009 salta, y cada uno está clasificado.

Mismo patrón que `tests/db/test_entidades_esquema.py`: donde el criterio es
"una guarda existe", el test comprueba que la guarda **rechaza**, nombrando la
restricción exacta y no sólo que "algo falló". Los INSERT son crudos, con
`conn.cursor()`, porque la guarda que se prueba es la de la COLUMNA y no la de
ningún `if` de `documentos_integros`.

**Cada caso viola una sola CHECK, y eso es una propiedad del caso, no una
casualidad.** Medido contra postgres:16-alpine: cuando una fila viola varias,
Postgres informa de la primera por orden **alfabético** de nombre de
restricción, no por el orden en que están escritas en la migración. Una fila
con `ventana = '12/03/2025'` viola también
`l0_documentos_anio_concuerda_con_ventana` (`left('12/03/2025', 4)` es
`'12/0'`, no `'2025'`) y Postgres informa de esa, no de la de la ventana: por
eso el caso de la ventana usa `'2025-3-12'`, que conserva el año y sólo rompe
la forma.

La única excepción es `l0_documentos_endpoint_conocido`, que **no se puede
violar en solitario**: `l0_documentos_prefijo_concuerda_con_endpoint` exige
que el endpoint sea `sumario` o `anuncio` para pasar, así que un tercer
endpoint viola las dos a la vez. Ahí el caso se apoya en el orden alfabético
(`endpoint_...` antes que `prefijo_...`), y se dice en voz alta en vez de
dejarlo como una coincidencia que alguien rompería renombrando.
"""

import psycopg
import pytest

from boe_agent.db import documentos_integros as docs
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

pytestmark = pytest.mark.db

HASH_OK = "a" * 64


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0009).

    Base de datos nueva por test (`conexion_bd` es de ámbito función), así que
    una transacción abortada por una violación de CHECK no puede contaminar el
    caso siguiente: cada parametrización arranca con su propia base.
    """
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _fila(conn, **cambios):
    fila = {
        "fuente": "boe", "endpoint": "anuncio", "ventana": "2025-03-12",
        "documento_id": "BOE-B-2025-8957", "contenido": "<documento/>",
        "content_hash": HASH_OK, "source_url": "https://x", "parser_version": "v1",
    }
    fila.update(cambios)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documentos (fuente, endpoint, ventana, documento_id,"
            " contenido, content_hash, source_url, parser_version)"
            " VALUES (%(fuente)s, %(endpoint)s, %(ventana)s, %(documento_id)s,"
            " %(contenido)s, %(content_hash)s, %(source_url)s, %(parser_version)s)",
            fila,
        )


class TestLaFilaValidaEntra:
    """El control: si la fila base no entrase, los casos de abajo podrían
    estar rechazándose por cualquier otra cosa."""

    def test_un_anuncio_entra(self, conn):
        _fila(conn)

    def test_un_sumario_entra(self, conn):
        _fila(conn, endpoint="sumario", documento_id="BOE-S-2025-61")


class TestCadaCheckSalta:
    @pytest.mark.parametrize(
        "cambios, restriccion",
        [
            ({"content_hash": "nope"}, "l0_documentos_hash_es_sha256_hex"),
            ({"contenido": ""}, "l0_documentos_contenido_no_vacio"),
            # Viola también la del prefijo -- es inevitable, ver el docstring
            # del módulo -- y Postgres informa de ésta por orden alfabético.
            ({"endpoint": "otro", "documento_id": "BOE-B-2025-1"},
             "l0_documentos_endpoint_conocido"),
            ({"endpoint": "sumario", "documento_id": "BOE-B-2025-1"},
             "l0_documentos_prefijo_concuerda_con_endpoint"),
            # `'2025-3-12'` y no `'12/03/2025'`: el año sigue siendo 2025, así
            # que lo único que se rompe es la forma de la fecha.
            ({"ventana": "2025-3-12"}, "l0_documentos_ventana_es_fecha_iso"),
            ({"documento_id": "BOE-B-2024-8957"},
             "l0_documentos_anio_concuerda_con_ventana"),
        ],
    )
    def test_la_restriccion_nombrada_es_la_que_salta(self, conn, cambios, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == restriccion


class TestElGranoEstaDeclaradoEnElEsquema:
    def test_la_misma_observacion_dos_veces_choca_contra_el_grano(self, conn):
        # `fetched_at` forma parte del grano y toma `now()`, que en
        # psycopg es el instante de inicio de la transacción: dos INSERT en la
        # MISMA transacción comparten valor y chocan. Es lo que hace que el
        # grano sea comprobable sin congelar el reloj.
        _fila(conn)
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _fila(conn)
        assert exc.value.diag.constraint_name == "l0_documentos_grano"


class TestLasRestriccionesEstanClasificadas:
    def test_ninguna_queda_sin_clasificar(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = 'l0_documentos' AND c.contype = 'c'"
            )
            en_la_base = {f[0] for f in cur.fetchall()}
        clasificadas = docs._CHECKS_DE_LA_FUENTE | docs._CHECKS_DE_ESTE_CODIGO
        assert en_la_base == clasificadas, (
            "toda CHECK tiene que decir si la puede violar la fuente o sólo "
            "nuestro código: sin eso, un bug entra por la puerta de "
            "`except ErrorIngesta` y el proceso sigue con la función rota"
        )

    def test_las_dos_familias_son_disjuntas(self):
        assert not (docs._CHECKS_DE_LA_FUENTE & docs._CHECKS_DE_ESTE_CODIGO)
