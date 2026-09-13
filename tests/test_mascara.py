"""Tests de `boe_agent.mascara`: el carácter de máscara de BDNS y sus dos
predicados derivados.

Tres tandas de tests, cada una defendiendo una pieza distinta de "esto no
puede volver a separarse":

- `TestPredicados`: los predicados hacen lo que dicen, sobre valores
  sueltos -- offline, sin fixture ni base de datos.
- `TestElPatronDeLaMigracionNoSeMueveSinElCodigo`: el texto de las cuatro
  `CHECK ... NOT LIKE '%*%'` de `migraciones/0007_l1_concesiones.sql` se
  lee y se compara contra `MASCARA`, en vez de asumir que el esquema sigue
  diciendo lo que decía la última vez que alguien lo leyó a mano. Es la
  pieza que el Critical original no tenía: el esquema y el predicado que
  dice espejarlo, contrastados por texto, no por memoria.
- `TestLasTresImportacionesComparten`: `fuentes/bdns.py`,
  `parseo/concesiones.py` y `db/l1.py` tienen que ser, literalmente, la
  misma función -- no una copia que hoy calcula lo mismo. Compara
  identidad de objeto (`is`), no comportamiento: dos funciones que hacen
  lo mismo hoy pueden divergir mañana sin que ningún test de
  comportamiento lo vea venir hasta que alguien construya el valor exacto
  donde difieren, que es como se abrió el Critical la primera vez.
"""

import re
from pathlib import Path

import pytest

from boe_agent import mascara
from boe_agent.mascara import MASCARA, contiene_mascara, es_mascara_inicial

#: El contraejemplo exacto de la revisión que abrió esta unidad (C-1): una
#: organización cuyo nombre lleva un asterisco que no está al principio.
#: Pasaba el filtro de alcance (que sólo miraba el prefijo) y la base lo
#: rechazaba -- el hueco entre los dos predicados, hecho valor concreto.
ORG_CON_ASTERISCO = "J44511038 ASOCIACION ESTRELLA * DEL MAR"
PERSONA_ENMASCARADA = "***7919** PERSONA SINTETICA 001"


class TestPredicados:
    @pytest.mark.parametrize(
        "valor,esperado",
        [
            (PERSONA_ENMASCARADA, True),
            ("  " + PERSONA_ENMASCARADA, True),  # espacio delante: no la esconde
            ("* EMPIEZA POR ASTERISCO", True),
            ("J44511038 UNA ORGANIZACION SL", False),
            (ORG_CON_ASTERISCO, False),  # el asterisco no está al principio
            ("TERMINA EN ASTERISCO *", False),
        ],
    )
    def test_es_mascara_inicial(self, valor, esperado):
        assert es_mascara_inicial(valor) is esperado

    @pytest.mark.parametrize(
        "valor,esperado",
        [
            (PERSONA_ENMASCARADA, True),
            (ORG_CON_ASTERISCO, True),
            ("TERMINA EN ASTERISCO *", True),
            ("J44511038 UNA ORGANIZACION SL", False),
            ("", False),
        ],
    )
    def test_contiene_mascara(self, valor, esperado):
        assert contiene_mascara(valor) is esperado

    def test_inicial_implica_contiene_pero_no_al_reves(self):
        """El prefijo es un caso particular de "en cualquier posición":
        toda cadena enmascarada al principio también la contiene. Lo
        contrario es falso -- `ORG_CON_ASTERISCO` es la prueba -- y esa
        asimetría es exactamente la que separa "persona física" de
        "fila inescribible" en los tres llamantes."""
        assert es_mascara_inicial(PERSONA_ENMASCARADA)
        assert contiene_mascara(PERSONA_ENMASCARADA)

        assert not es_mascara_inicial(ORG_CON_ASTERISCO)
        assert contiene_mascara(ORG_CON_ASTERISCO)


def _ruta_migracion_concesion() -> Path | None:
    """Localiza `migraciones/0007_l1_concesiones.sql` en la raíz del
    repositorio -- mismo patrón que
    `tests/test_parseo_concesiones.py::_ruta_migracion_concesion`, sin
    rastrear worktrees hermanos (ya está fusionada en esta rama)."""
    raiz_repo = Path(__file__).resolve().parents[1]
    candidata = raiz_repo / "migraciones" / "0007_l1_concesiones.sql"
    if candidata.is_file():
        return candidata
    return None


#: Las cuatro CHECK de la migración que dicen espejar `MASCARA`
#: (`db/l1.py::RESTRICCIONES_ESPEJADAS_EN_PYTHON`).
_CONSTRAINTS_DE_MASCARA = (
    "concesion_beneficiario_no_enmascarado",
    "concesion_nif_beneficiario_no_enmascarado",
    "cuarentena_detalle_no_enmascarado",
    "cuarentena_parcial_no_enmascarado",
)


def _patron_not_like(sql: str, constraint: str) -> str:
    """El patrón literal entre comillas de la primera `NOT LIKE '...'` que
    aparece después de `CONSTRAINT {constraint}` en `sql`.

    No hace falta contar paréntesis como en
    `test_parseo_concesiones.py::_columnas_de_tabla`: cada CHECK de
    máscara es una línea, así que un fragmento corto tras la marca de
    inicio ya contiene el `NOT LIKE` completo."""
    marca = f"CONSTRAINT {constraint}"
    inicio = sql.index(marca)
    fragmento = sql[inicio : inicio + 300]
    coincidencia = re.search(r"NOT LIKE\s*'([^']*)'", fragmento)
    if not coincidencia:
        raise AssertionError(
            f"no se encontró 'NOT LIKE' tras {marca!r} en las 300 columnas "
            f"siguientes del fichero"
        )
    return coincidencia.group(1)


@pytest.mark.skipif(
    _ruta_migracion_concesion() is None,
    reason="migraciones/0007_l1_concesiones.sql no está en este checkout",
)
class TestElPatronDeLaMigracionNoSeMueveSinElCodigo:
    """La pieza que el Critical original no tenía: el predicado del
    espejo, contrastado contra el TEXTO de la CHECK que dice espejar --
    `migraciones/0007_l1_concesiones.sql` no se puede editar (el runner
    verifica su checksum), pero nada impide que un futuro `0008` reabra el
    mismo hueco ensanchando o estrechando el patrón de una de estas cuatro
    CHECK sin tocar `MASCARA`/`contiene_mascara`. Si eso pasara, esta clase
    es la que se pone roja -- no una memoria de "la última vez que until
    miré el fichero decía `%*%`".

    No corre contra una Postgres real: lee el `.sql` como texto, igual que
    ya hacen `test_parseo_concesiones.py::TestColumnasDeDominioCoincidenConLaMigracion`
    y compañía. `TestElEspejoCoincideConElEsquema` (`tests/test_l1.py`,
    `@pytest.mark.db`) sigue siendo la comprobación fuerte contra el motor
    real; ésta es la que no necesita Postgres para fallar por el motivo
    correcto."""

    @pytest.mark.parametrize("constraint", _CONSTRAINTS_DE_MASCARA)
    def test_la_check_sigue_siendo_not_like_porcentaje_mascara_porcentaje(
        self, constraint
    ):
        sql = _ruta_migracion_concesion().read_text(encoding="utf-8")
        patron = _patron_not_like(sql, constraint)
        assert patron == f"%{MASCARA}%", (
            f"{constraint} dice NOT LIKE '{patron}', pero MASCARA en "
            f"boe_agent.mascara es {MASCARA!r}: el patrón de la migración y "
            f"la constante del código ya no coinciden"
        )


class TestLasTresImportacionesComparten:
    """`fuentes/bdns.py`, `parseo/concesiones.py` y `db/l1.py` tienen que
    importar estas funciones, no reescribirlas. Se compara identidad de
    objeto (`is`), a propósito y no equivalencia de comportamiento: una
    reimplementación local que hoy calcula exactamente lo mismo pasaría
    cualquier comparación de comportamiento y seguiría siendo la misma
    trampa que abrió el Critical -- dos copias que hoy coinciden y que
    nada ata a que sigan haciéndolo.

    Ver "romper la propiedad" en el report de esta tarea: quitar cualquiera
    de estas tres importaciones y sustituirla por
    `valor.strip().startswith("*")`/`"*" in valor` escrito a mano dentro
    del propio módulo hace que la prueba correspondiente aquí se ponga
    roja, mientras que cualquier test de comportamiento sobre ese mismo
    módulo -- que sólo comprueba entradas conocidas -- sigue en verde."""

    def test_bdns_importa_es_mascara_inicial(self):
        import boe_agent.fuentes.bdns as bdns

        assert bdns.es_mascara_inicial is mascara.es_mascara_inicial

    def test_concesiones_importa_las_dos_funciones(self):
        import boe_agent.parseo.concesiones as concesiones

        assert concesiones.es_mascara_inicial is mascara.es_mascara_inicial
        assert concesiones.contiene_mascara is mascara.contiene_mascara

    def test_l1_importa_las_dos_funciones_y_la_constante(self):
        from boe_agent.db import l1

        assert l1.es_mascara_inicial is mascara.es_mascara_inicial
        assert l1.contiene_mascara is mascara.contiene_mascara
        assert l1.MASCARA is mascara.MASCARA
