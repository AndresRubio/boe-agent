"""La CHECK que `0015` añade a `l0_paginas` salta, con su nombre.

Mismo patrón que `tests/db/test_documentos_integros_esquema.py`: INSERT crudo
para que sea la COLUMNA la que rechace, y el nombre exacto de la restricción,
no "algo falló" -- es ese nombre lo que impide que el test pase porque la fila
se rechace por otra cosa. La fila trae UN registro: `l0_paginas_pagina_no_vacia`
saltaría antes que la ventana si no.

Que una ventana ISO entra no tiene test propio desde la poda del 2026-10-13:
lo escriben todos los `guardar_pagina` de `tests/db/test_paginas_redactadas.py`
(`2026-09-03`) y el INSERT crudo de `tests/comandos/test_cobertura.py`
(`2025-01-15`).
"""

import psycopg
import pytest

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

pytestmark = pytest.mark.db


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _fila(conn, *, ventana: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO l0_paginas
              (fuente, endpoint, ventana, pagina, contenido, content_hash,
               registros, registros_descartados, source_url, parser_version,
               page_size, total_elements)
            VALUES
              ('bdns', 'concesiones', %s, 0, '[{}]', repeat('a', 64),
               1, 0, 'https://ejemplo', 'test/1', 1, 1)
            """,
            (ventana,),
        )
    conn.commit()


class TestLaVentanaEsFechaIso:
    @pytest.mark.parametrize(
        "ventana",
        ["2025-01-01/2025-01-31", "2025-1-15", "15/01/2025", ""],
    )
    def test_cualquier_otra_forma_salta_por_su_nombre(self, conn, ventana):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, ventana=ventana)
        assert exc.value.diag.constraint_name == "l0_paginas_ventana_es_fecha_iso"
