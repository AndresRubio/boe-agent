"""Comportamiento de `migraciones/0018_busqueda.sql` (unidad P3): el
normalizador, las cuatro funciones `buscar_*` y los índices que las sirven.
Criterios P3-C1, C2, C4 y C5 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-p3-busqueda-design.md` §4). C3, el
normalizador a los dos lados, se lee en la última definición de cada índice y
función (`tests/db/test_definiciones_vigentes.py`); C4, lo crudo no se toca, es
`TestLoCrudoNoSeRepara`, que aplica `0018` y `0024` sobre grafías ya guardadas.

## De dónde sale cada población

- **Cruz Roja**: `concesiones_nif_Q2866001G.json`, 1.925 registros verbatim
  bajo 133 grafías, sembrados en `concesion` y proyectados con
  `proyectar_entidades` -- exactamente como `tests/db/test_entidades.py`,
  cuyos ayudantes se importan para que la población sea la misma y no una
  copia. Las cifras que se afirman sobre ella se CALCULAN del fichero en el
  propio test, nunca se copian del diseño.
- **Un señuelo**: una segunda entidad sintética que comparte `ROJA` con
  Cruz Roja y no `CREU` ni `CRUZ`, para que "exactamente una fila" pueda
  fallar (con una sola entidad sembrada no podría).
- **Convocantes, órganos, convocatorias**: filas sintéticas con los
  ayudantes de `tests/db/test_vistas.py` y las dimensiones recomputadas por
  `proyectar_convocantes` / `proyectar_organos`; cada test nombra lo que
  siembra.
"""

import json
import re
import shutil

import pytest

from boe_agent.db import entidades
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.organos import proyectar_organos
from tests.db.test_entidades import (
    F_CRUZ_ROJA,
    F_UTE,
    FIXTURES,
    _concesiones,
    _sembrar,
)
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos

pytestmark = pytest.mark.db

NIF_CRUZ_ROJA = "Q2866001G"

#: Las migraciones que una base "sin `0018`" tiene que dejar fuera: `0018` y
#: las que llaman a lo que crea. `0024` (P3b) define `buscar_adjudicatarios`
#: con `normalizar_busqueda`, así que sin `0018` no se puede aplicar.
DEPENDEN_DE_0018 = ("0018", "0024")

#: Las seis familias de mojibake: las cinco del diseño §1.1 más `&XD1`, cada una como la palabra
#: `ESPAÑOLA` corrompida tal y como la publica BDNS en la fixtura.
ESPANOLA_CORROMPIDA = (
    "ESPA¿OLA",  # U+00BF
    "ESPAÃ¿OLA",  # U+00C3 U+00BF
    "ESPAÐOLA",  # U+00D0
    "ESPAÃ‘OLA",  # U+00C3 U+2018
    "ESPAÃ?OLA",  # U+00C3 + '?'
    "ESPA&XD1OLA",  # `&#XD1;` mutilada: 14 registros de la fixtura, la sexta
)

#: `ESPAÑOLA` como PALABRA entera, limpia o en cualquiera de las seis
#: familias. Palabra entera porque la búsqueda trabaja por lexemas:
#: `ESPAÑOLACUENCA` (una grafía real de la fixtura, 32 registros) contiene
#: la cadena y no es la palabra, y ningún normalizador la parte.
_PALABRA_ESPANOLA = re.compile(
    r"(?<!\w)ESPA(?:Ñ|¿|Ã¿|Ð|Ã‘|Ã\?|&XD1)OLA(?!\w)"
)


def _beneficiarios_de_la_fixtura() -> set[str]:
    datos = json.loads((FIXTURES / F_CRUZ_ROJA).read_text(encoding="utf-8"))
    return {r["beneficiario"] for r in datos["registros"]}


def _uno(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()[0]


def _filas(conn, consulta: str, parametros=()) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        columnas = [d.name for d in cur.description]
        return [dict(zip(columnas, f, strict=True)) for f in cur.fetchall()]


def _buscar_entidades(conn, texto: str) -> list[dict]:
    return _filas(conn, "SELECT * FROM buscar_entidades(%s)", (texto,))


def _sembrar_senuelo(conn) -> None:
    """Una entidad que comparte `ROJA` con Cruz Roja y ninguna otra palabra.
    Sintética a propósito: sale de un registro de la fixtura UTE con otro
    NIF, otro `id_persona` y otro nombre, como el `_lastre` de
    `test_entidades.py`."""
    base = _concesiones(F_UTE)[0]
    _sembrar(
        conn,
        [
            base._replace(
                id=base.id + 80_000_000,
                cod_concesion=f"{base.cod_concesion}-SENUELO",
                nif_beneficiario="B12345674",
                beneficiario_raw="B12345674 FUNDACION CASA ROJA",
                id_persona=base.id_persona + 80_000_000,
            )
        ],
    )


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@pytest.fixture
def cruz_roja(conn):
    """La fixtura de Cruz Roja más el señuelo, proyectados y confirmados
    (la FK diferida de `0008` se comprueba en el COMMIT)."""
    _sembrar(conn, _concesiones(F_CRUZ_ROJA))
    _sembrar_senuelo(conn)
    entidades.proyectar_entidades(conn)
    conn.commit()
    return conn


# --- el normalizador ---------------------------------------------------------


class TestElNormalizador:
    @pytest.mark.parametrize("corrompida", ESPANOLA_CORROMPIDA)
    def test_cada_familia_vuelve_a_ser_espanola(self, conn, corrompida):
        assert _uno(conn, "SELECT normalizar_busqueda(%s)", (corrompida,)) == _uno(
            conn, "SELECT normalizar_busqueda('ESPAÑOLA')"
        )

    def test_la_e_acentuada_corrompida_tambien(self, conn):
        # `COMITÃ‰` es la quinta familia en su otra letra (U+00C3 U+2030).
        assert _uno(conn, "SELECT normalizar_busqueda('COMITÃ‰')") == "COMITE"

    def test_quita_la_tilde_y_conserva_la_enye(self, conn):
        assert _uno(conn, "SELECT normalizar_busqueda('Coruña')") == "CORUÑA"
        assert _uno(conn, "SELECT normalizar_busqueda('Política')") == "POLITICA"

    def test_es_estricto(self, conn):
        assert _uno(conn, "SELECT normalizar_busqueda(NULL)") is None

    def test_una_pregunta_no_pierde_su_primera_palabra(self, conn):
        # `¿` sólo es mojibake entre dos letras; al principio de una
        # pregunta es puntuación y se queda como está.
        assert _uno(conn, "SELECT normalizar_busqueda('¿cruz roja?')") == "¿CRUZ ROJA?"
        assert _uno(conn, "SELECT normalizar_busqueda('ESPA¿OLA')") == "ESPAÑOLA"
        assert _uno(conn, "SELECT normalizar_busqueda('¿ESPA¿OLA?')") == "¿ESPAÑOLA?"

    def test_una_pregunta_encuentra_lo_mismo_que_su_texto(self, cruz_roja):
        assert _buscar_entidades(cruz_roja, "¿española?") == _buscar_entidades(
            cruz_roja, "ESPAÑOLA"
        )

    def test_las_minusculas_suben_sin_depender_de_lc_ctype(self, conn):
        # `translate` lleva las minúsculas acentuadas y la `ñ`; se comprueba
        # que el resultado no depende de que `upper()` las conozca.
        assert _uno(conn, "SELECT normalizar_busqueda('española')") == "ESPAÑOLA"
        assert _uno(conn, "SELECT normalizar_busqueda('áéíóúü')") == "AEIOUU"


# --- P3-C1: el criterio de la unidad ----------------------------------------


class TestTodaGrafiaEncuentraSuEntidad:
    @pytest.mark.parametrize(
        "consulta", ["CREU ROJA", "CRUZ VERMELLA", "CRUZ ROJA ESPAÃ‘OLA"]
    )
    def test_cada_consulta_resuelve_a_cruz_roja_y_a_nadie_mas(
        self, cruz_roja, consulta
    ):
        filas = _buscar_entidades(cruz_roja, consulta)
        assert [f["nif"] for f in filas] == [NIF_CRUZ_ROJA], filas

    def test_el_senuelo_existe_y_se_encuentra(self, cruz_roja):
        # Sin esto, "a nadie más" podría ser verde porque el señuelo no se
        # proyectó: se comprueba que sí está y que `ROJA` sola lo alcanza.
        nifs = {f["nif"] for f in _buscar_entidades(cruz_roja, "roja")}
        assert nifs == {NIF_CRUZ_ROJA, "B12345674"}

    def test_la_consulta_corrompida_encuentra_lo_mismo_que_la_limpia(
        self, cruz_roja
    ):
        # Más fuerte que "devuelve una fila": si la consulta corrompida sólo
        # casase con la grafía igual de corrompida (los dos lados rotos a la
        # vez), seguiría devolviendo Cruz Roja con UNA grafía coincidente.
        (limpia,) = _buscar_entidades(cruz_roja, "CRUZ ROJA ESPAÑOLA")
        (corrompida,) = _buscar_entidades(cruz_roja, "CRUZ ROJA ESPAÃ‘OLA")
        assert corrompida == limpia
        assert limpia["grafias_coincidentes"] > 1

    def test_la_forma_de_la_fila(self, cruz_roja):
        (fila,) = _buscar_entidades(cruz_roja, "CREU ROJA")
        assert list(fila) == [
            "clave",
            "nif",
            "nombre_preferido",
            "grafias_coincidentes",
            "veces_coincidentes",
        ]
        assert fila["clave"] == f"nif:{NIF_CRUZ_ROJA}"
        assert fila["veces_coincidentes"] >= fila["grafias_coincidentes"] > 0


# --- P3-C2: las grafías corrompidas cuentan ---------------------------------


class TestLasGrafiasCorrompidasCuentan:
    def test_espanola_cuenta_las_cinco_familias(self, cruz_roja):
        beneficiarios = _beneficiarios_de_la_fixtura()
        esperadas = {b for b in beneficiarios if _PALABRA_ESPANOLA.search(b)}
        # La población tiene que llevar las cinco familias, o el test no
        # prueba lo que dice.
        for corrompida in ESPANOLA_CORROMPIDA:
            assert any(corrompida in b for b in esperadas), corrompida

        (fila,) = _buscar_entidades(cruz_roja, "ESPAÑOLA")
        assert fila["nif"] == NIF_CRUZ_ROJA
        assert fila["grafias_coincidentes"] >= len(esperadas)

    def test_cada_grafia_corrompida_esta_entre_las_coincidentes(self, cruz_roja):
        # La misma afirmación, grafía a grafía, contra `entidad_nombre`:
        # el `>=` de arriba podría cuadrar con otras grafías de más.
        coincidentes = {
            f["nombre_raw"]
            for f in _filas(
                cruz_roja,
                "SELECT nombre_raw FROM entidad_nombre"
                " WHERE to_tsvector('spanish', normalizar_busqueda(nombre_raw))"
                "    @@ plainto_tsquery('spanish', normalizar_busqueda('ESPAÑOLA'))",
            )
        }
        for corrompida in ESPANOLA_CORROMPIDA:
            assert any(corrompida in c for c in coincidentes), corrompida

    def test_una_consulta_corrompida_encuentra_las_limpias(self, cruz_roja):
        # El lado de la consulta: sin normalizarla, `ESPA¿OLA` se parte en
        # `espa` y `ola` y no casa con ninguna grafía limpia.
        (limpia,) = _buscar_entidades(cruz_roja, "ESPAÑOLA")
        (corrompida,) = _buscar_entidades(cruz_roja, "ESPA¿OLA")
        assert corrompida == limpia


# --- P3-C4: lo crudo no se repara nunca ---------------------------------------


class TestLoCrudoNoSeRepara:
    """`entidad_nombre.nombre_raw` es la prueba de lo que la fuente publicó,
    byte a byte; la forma normalizada vive sólo en los índices y en las
    consultas. Sólo es falsable si `0018` (y `0024`, que usa su normalizador)
    corren sobre grafías que ya existen: sobre una base vacía, un `UPDATE
    entidad_nombre` metido en ellas no tocaría ninguna fila. Así que se migra
    sin ellas, se siembra y se proyecta, y sólo entonces se aplica el directorio
    real.

    La misma maniobra fija que `aplicar` llena un hueco: aplica `0018` y `0024`
    aunque `0031` ya esté aplicada. Con `aplicar` saltándose lo que queda por
    debajo de la última aplicada, `tests/db/test_migraciones.py` sigue verde.

    Hasta la decisión B (2026-10-14) lo llevaba sólo un escenario BDD de P3,
    que se borró. Un `UPDATE` de reparación metido en `0018` lo ve también la
    huella de `tests/db/test_migraciones_congeladas.py`, como edición de un
    congelado; este test dice qué regla rompe."""

    def test_0018_y_0024_sobre_grafias_ya_guardadas_no_tocan_ninguna(
        self, conexion_bd, tmp_path
    ):
        sin_0018 = tmp_path / "migraciones"
        sin_0018.mkdir()
        for fichero in DIRECTORIO_POR_DEFECTO.glob("*.sql"):
            if not fichero.name.startswith(DEPENDEN_DE_0018):
                shutil.copyfile(fichero, sin_0018 / fichero.name)
        aplicar(conexion_bd, sin_0018)
        _sembrar(conexion_bd, _concesiones(F_CRUZ_ROJA))
        entidades.proyectar_entidades(conexion_bd)
        conexion_bd.commit()

        assert aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO) == [
            "0018_busqueda",
            "0024_buscar_adjudicatarios",
        ]
        grafias = [
            f["nombre_raw"]
            for f in _filas(
                conexion_bd,
                "SELECT nombre_raw FROM entidad_nombre WHERE entidad_clave = %s",
                (f"nif:{NIF_CRUZ_ROJA}",),
            )
        ]
        # Con el mojibake dentro, o no habría nada que reparar.
        assert any("¿" in g for g in grafias)
        assert sorted(g.encode("utf-8") for g in grafias) == sorted(
            b.encode("utf-8") for b in _beneficiarios_de_la_fixtura()
        )


# --- una consulta vacía es vacía ---------------------------------------------


class TestLaConsultaVaciaNoDevuelveNada:
    @pytest.mark.parametrize("consulta", ["", "de la", "ZZZQXJ"])
    def test_cero_filas(self, cruz_roja, consulta):
        assert _buscar_entidades(cruz_roja, consulta) == []

    @pytest.mark.parametrize("consulta", ["", "de la"])
    def test_el_tsquery_es_de_verdad_vacio(self, conn, consulta):
        # Lo que el diseño §2.3 supone, medido y no creído.
        assert (
            _uno(
                conn,
                "SELECT plainto_tsquery('spanish', normalizar_busqueda(%s))::text",
                (consulta,),
            )
            == ""
        )


# --- P3-C5: la búsqueda usa el índice -----------------------------------------


def _nodos(plan: dict):
    yield plan
    for hijo in plan.get("Plans", []):
        yield from _nodos(hijo)


def _escaneos_de_indice(conn, consulta: str, parametros=()) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SET LOCAL enable_seqscan = off")
        cur.execute(f"EXPLAIN (FORMAT JSON) {consulta}", parametros)
        (plan,) = cur.fetchone()[0]
    conn.rollback()
    return {
        nodo["Index Name"]
        for nodo in _nodos(plan["Plan"])
        if nodo["Node Type"] == "Bitmap Index Scan"
    }


class TestLaBusquedaUsaElIndice:
    def test_la_consulta_sobre_las_grafias(self, cruz_roja):
        assert "entidad_nombre_busqueda_idx" in _escaneos_de_indice(
            cruz_roja,
            "SELECT * FROM entidad_nombre"
            " WHERE to_tsvector('spanish', normalizar_busqueda(nombre_raw))"
            "    @@ plainto_tsquery('spanish', normalizar_busqueda('CREU ROJA'))",
        )

    def test_buscar_entidades_entra_por_los_dos_indices(self, cruz_roja):
        # La función es SQL y `STABLE`: el planificador la despliega en la
        # consulta y sus dos ramas llegan a sus índices.
        assert _escaneos_de_indice(
            cruz_roja, "SELECT * FROM buscar_entidades('CREU ROJA')"
        ) >= {"entidad_nombre_busqueda_idx", "entidad_busqueda_idx"}


# --- las otras tres funciones --------------------------------------------------


class TestBuscarConvocantes:
    def test_encuentra_el_suyo_y_no_el_otro(self, conn):
        # Sintético: dos terceros niveles distintos bajo el mismo ministerio.
        _sembrar_concesiones(
            conn,
            [
                {"nivel3": "DIRECCION GENERAL DE POLITICA FORESTAL"},
                {"nivel3": "SERVICIO DE SALUD"},
                {"nivel3": "DIRECCION GENERAL DE POLITICA FORESTAL"},
            ],
        )
        proyectar_convocantes(conn)
        filas = _filas(conn, "SELECT * FROM buscar_convocantes(%s)", ("política forestal",))
        # `convocante.nivel3` es la forma que normaliza `dominio.convocante`
        # (minúsculas); la grafía cruda es la que casa.
        assert [(f["nivel3"].upper(), f["grafias_coincidentes"]) for f in filas] == [
            ("DIRECCION GENERAL DE POLITICA FORESTAL", 1)
        ]
        assert list(filas[0]) == ["id", "nivel1", "nivel2", "nivel3", "grafias_coincidentes"]
        assert _filas(conn, "SELECT * FROM buscar_convocantes('ZZZQXJ')") == []


class TestBuscarOrganos:
    def test_encuentra_el_suyo_y_no_el_otro(self, conn):
        # Sintético: dos compradores; la consulta lleva la tilde que la
        # grafía no lleva.
        _sembrar_contratos(
            conn,
            [
                {"nif_organo": "P1503000J",
                 "organo_raw": "JUNTA DE GOBIERNO DEL AYUNTAMIENTO DE A CORUÑA"},
                {"documento_id": "BOE-B-2025-9100", "nif_organo": "S2833002E",
                 "organo_raw": "JEFATURA DE ASUNTOS ECONOMICOS DEL EJERCITO"},
            ],
        )
        proyectar_organos(conn)
        assert _filas(conn, "SELECT * FROM buscar_organos(%s)", ("Ayuntamiento Coruña",)) == [
            {"nif_organo": "P1503000J", "grafias_coincidentes": 1}
        ]
        assert _filas(conn, "SELECT * FROM buscar_organos(%s)", ("económicos",)) == [
            {"nif_organo": "S2833002E", "grafias_coincidentes": 1}
        ]
        assert _filas(conn, "SELECT * FROM buscar_organos('ZZZQXJ')") == []


class TestBuscarConvocatorias:
    def test_por_titulo_y_por_descripcion_cooficial_solo_vigentes(self, conn):
        # Sintético: la convocatoria 1 con dos concesiones vigentes y una
        # versión con lápida (no cuenta); la 2 sólo casa por su
        # descripción cooficial.
        _sembrar_concesiones(
            conn,
            [
                {"id_convocatoria": 1,
                 "convocatoria": "AYUDAS A LA CONTRATACIÓN DE JÓVENES"},
                {"id_convocatoria": 1,
                 "convocatoria": "AYUDAS A LA CONTRATACIÓN DE JÓVENES"},
                {"id_convocatoria": 2,
                 "convocatoria": "SUBVENCIONES PARA EL FOMENTO DEL EUSKERA",
                 "descripcion_cooficial": "EUSKARA SUSTATZEKO DIRULAGUNTZAK"},
            ],
        )
        # La versión anterior (con lápida) de la primera concesión: aparte,
        # porque `_sembrar_concesiones` toma las columnas de su primera fila.
        _sembrar_concesiones(
            conn,
            [
                {"id": 900_000, "id_convocatoria": 1,
                 "convocatoria": "AYUDAS A LA CONTRATACIÓN DE JÓVENES",
                 "content_hash": "e" * 64, "fila_hash": "e" * 64,
                 "valid_from": "2025-01-01", "valid_to": "2025-02-01"},
            ],
        )
        assert _filas(conn, "SELECT * FROM buscar_convocatorias(%s)", ("contratacion jovenes",)) == [
            {"id_convocatoria": 1,
             "convocatoria": "AYUDAS A LA CONTRATACIÓN DE JÓVENES",
             "concesiones": 2}
        ]
        assert _filas(conn, "SELECT * FROM buscar_convocatorias(%s)", ("euskara",)) == [
            {"id_convocatoria": 2,
             "convocatoria": "SUBVENCIONES PARA EL FOMENTO DEL EUSKERA",
             "concesiones": 1}
        ]
        assert _filas(conn, "SELECT * FROM buscar_convocatorias('ZZZQXJ')") == []
