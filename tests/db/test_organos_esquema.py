"""Tests del esquema de la dimensión de órganos (`organo`, `organo_grafia`):
las restricciones que protegen sus invariantes, con el mismo patrón que
`tests/db/test_convocantes_esquema.py` -- donde el criterio es "una guarda
existe", el test comprueba que la guarda **rechaza**, nombrando la
restricción exacta, no sólo que "algo falló".

Se escribió con el esquema (`migraciones/0013_organos.sql`), antes de que
ningún módulo Python envolviera estas dos tablas, y por eso todos los INSERT
de este fichero son crudos, con `conn.execute` directamente: lo que se
prueba es la guarda de la base.

Lo que cada guarda tiene que dejar entrar -- un `departamento_codigo` NULL,
un `dominio_politica` 0, contadores e importe a cero, una grafía sin nombre
o sin NUTS, `veces = 0`, una grafía con su órgano -- lo escribe
`proyectar_organos` en `tests/db/test_organos.py`, y una CHECK que lo
rechazara pone aquellos tests en rojo (comprobado estrechando cada una);
aquí queda lo que las guardas rechazan.
"""

import psycopg
import pytest

from boe_agent.dominio.convocante import AUSENTE, SEPARADOR


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0013)."""
    return conexion_migrada


# --- `organo` ------------------------------------------------------------

#: Un órgano válido completo. Cada test parte de esto y sólo cambia lo que
#: quiere romper. `nif_organo` es el publicado por la fuente, sin
#: normalizar -- no hay normalizador en S7 (diseño §1.4).
ORGANO_VALIDO = {
    "nif_organo": "S2817015G",
    "departamento_codigo": "9586",
    "dominio_politica": 0,
    "contratos_vigentes": 1,
    "importe_adjudicacion_vigente": 1000.50,
    "grafias": 1,
}


def _insertar(conn, **overrides) -> None:
    fila = {**ORGANO_VALIDO, **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO organo ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


@pytest.mark.db
class TestOrganoNifNoVacio:
    """`organo_nif_no_vacio`: la clave es el NIF que publica la fuente, y
    una cadena vacía no es un dato -- misma regla que `0007`'s I1."""

    def test_nif_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, nif_organo="")
        assert excinfo.value.diag.constraint_name == "organo_nif_no_vacio"
        conn.rollback()

    def test_nif_null_se_rechaza(self, conn):
        # El NOT NULL lo pone la PRIMARY KEY. No es redundante: con la clave
        # cambiada a un UNIQUE, que admite NULL, éste es el único test que se
        # pone rojo entre todos los que escriben o leen `organo` (medido el
        # 2026-10-13).
        with pytest.raises(psycopg.errors.NotNullViolation):
            _insertar(conn, nif_organo=None)
        conn.rollback()


@pytest.mark.db
class TestOrganoSinMarcas:
    """`organo_sin_marcas` (`0047`): el NIF no lleva ninguna de las dos marcas
    de `clave_grafia`. Lo que deja entrar lo escribe
    `TestUnCaracterDeControlNoParaLaDimension`, en `tests/db/test_organos.py`."""

    @pytest.mark.parametrize("marca", [SEPARADOR, AUSENTE])
    def test_una_marca_se_rechaza(self, conn, marca):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, nif_organo=f"S281{marca}015G")
        assert excinfo.value.diag.constraint_name == "organo_sin_marcas"
        conn.rollback()


@pytest.mark.db
class TestOrganoDepartamentoCodigo:
    """`organo_departamento_codigo_no_vacio`: nullable -- un órgano puede
    no resolver un departamento único (diseño §4.2) -- pero no vacío."""

    def test_departamento_codigo_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, departamento_codigo="")
        assert (
            excinfo.value.diag.constraint_name
            == "organo_departamento_codigo_no_vacio"
        )
        conn.rollback()


@pytest.mark.db
class TestOrganoDominioPolitica:
    """`organo_dominio_no_negativo`: `0` es el valor explícito de "no
    mapeado" (diseño §3.4) y es válido; negativo no lo es."""

    def test_dominio_politica_negativo_se_rechaza_por_nombre(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, dominio_politica=-1)
        assert excinfo.value.diag.constraint_name == "organo_dominio_no_negativo"
        conn.rollback()

    def test_dominio_politica_null_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.NotNullViolation):
            _insertar(conn, dominio_politica=None)
        conn.rollback()


@pytest.mark.db
class TestOrganoContadoresNoNegativos:
    def test_contratos_vigentes_negativos_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, contratos_vigentes=-1)
        assert (
            excinfo.value.diag.constraint_name == "organo_contratos_no_negativos"
        )
        conn.rollback()

    def test_grafias_cero_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, grafias=0)
        assert excinfo.value.diag.constraint_name == "organo_grafias_positivas"
        conn.rollback()

    def test_grafias_negativas_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, grafias=-1)
        assert excinfo.value.diag.constraint_name == "organo_grafias_positivas"
        conn.rollback()


@pytest.mark.db
class TestOrganoImporteFinito:
    """`organo_importe_finito`: ni NaN ni Infinity -- medido en este
    proyecto que `'NaN'::numeric >= 0` es `true`, así que un `>= 0` desnudo
    lo deja pasar y una sola fila así convierte en NaN el `sum()` de toda
    la tabla."""

    def test_nan_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, importe_adjudicacion_vigente="NaN")
        assert excinfo.value.diag.constraint_name == "organo_importe_finito"
        conn.rollback()

    def test_infinity_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, importe_adjudicacion_vigente="Infinity")
        assert excinfo.value.diag.constraint_name == "organo_importe_finito"
        conn.rollback()

    def test_negativo_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, importe_adjudicacion_vigente=-0.01)
        assert excinfo.value.diag.constraint_name == "organo_importe_finito"
        conn.rollback()


@pytest.mark.db
class TestOrganoColumnasCerradas:
    """`organo` no lleva `nombre` ni `nuts` -- diseño DS7-2, C4: tres NIFs
    de 26 publican más de un nombre y no hay columna escalar que pueda
    arbitrar entre valores igualmente reales."""

    def test_el_conjunto_de_columnas_esta_cerrado(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'organo' ORDER BY ordinal_position"
            )
            columnas = [f[0] for f in cur.fetchall()]
        assert columnas == [
            "nif_organo",
            "departamento_codigo",
            "dominio_politica",
            "contratos_vigentes",
            "importe_adjudicacion_vigente",
            "grafias",
        ]
        assert "nombre" not in columnas
        assert "nuts" not in columnas


# --- `organo_grafia` ------------------------------------------------------

#: Una grafía válida. `nif_organo` se rellena en cada test con el que se
#: acaba de insertar en `organo`.
GRAFIA_VALIDA = {
    "organo_raw": "Dirección General de Carreteras",
    "nuts_raw": "ES300",
    "departamento_codigo_raw": "9586",
    "departamento_raw": "Ministerio de Transportes y Movilidad Sostenible",
    "veces": 1,
}


def _insertar_grafia(conn, **overrides) -> None:
    fila = {**GRAFIA_VALIDA, "nif_organo": ORGANO_VALIDO["nif_organo"], **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO organo_grafia ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _contar_grafias(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM organo_grafia")
        (n,) = cur.fetchone()
    return n


@pytest.fixture
def conn_con_organo(conn):
    """`conn` con un órgano ya escrito y confirmado."""
    _insertar(conn)
    conn.commit()
    return conn


@pytest.mark.db
class TestOrganoGrafiaClaveGenerada:
    """La misma decisión portante que `convocante_grafia` (`0012`): la
    clave es una columna GENERADA sobre los cuatro campos crudos, no una
    UNIQUE, porque en Postgres los NULL son distintos entre sí -- y aquí
    NUTS y departamento faltan legítimamente (4 de 47 announcements)."""

    def test_no_se_puede_escribir_la_clave_grafia(self, conn_con_organo):
        with pytest.raises(psycopg.errors.GeneratedAlways):
            _insertar_grafia(conn_con_organo, clave_grafia="x\x1fy\x1fz\x1fw")
        conn_con_organo.rollback()

    def test_dos_grafias_de_un_nif_que_solo_difieren_en_nuts_null_vs_valor(
        self, conn_con_organo
    ):
        # `Q2826000H` (diseño §1.3): una grafía sin NUTS y otra con
        # `ES300` deben ser dos filas, y repetir cualquiera de las dos debe
        # chocar contra `organo_grafia_grano`.
        _insertar_grafia(conn_con_organo, nuts_raw=None)
        _insertar_grafia(conn_con_organo, nuts_raw="ES300")
        conn_con_organo.commit()
        assert _contar_grafias(conn_con_organo) == 2

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_grafia(conn_con_organo, nuts_raw=None)
        assert excinfo.value.diag.constraint_name == "organo_grafia_grano"
        conn_con_organo.rollback()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_grafia(conn_con_organo, nuts_raw="ES300")
        assert excinfo.value.diag.constraint_name == "organo_grafia_grano"
        conn_con_organo.rollback()
        assert _contar_grafias(conn_con_organo) == 2


@pytest.mark.db
class TestOrganoGrafiaFk:
    """La FK real hacia `organo(nif_organo)`: una grafía sin órgano se
    rechaza."""

    def test_una_grafia_sin_organo_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insertar_grafia(conn, nif_organo="Q9999999Z")
        conn.rollback()


@pytest.mark.db
class TestOrganoGrafiaColumnasNoVacias:
    def test_organo_raw_vacio_se_rechaza(self, conn_con_organo):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn_con_organo, organo_raw="")
        assert (
            excinfo.value.diag.constraint_name
            == "organo_grafia_organo_raw_no_vacio"
        )
        conn_con_organo.rollback()

    def test_nuts_raw_vacio_se_rechaza(self, conn_con_organo):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn_con_organo, nuts_raw="")
        assert (
            excinfo.value.diag.constraint_name == "organo_grafia_nuts_raw_no_vacio"
        )
        conn_con_organo.rollback()

    def test_departamento_codigo_raw_vacio_se_rechaza(self, conn_con_organo):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn_con_organo, departamento_codigo_raw="")
        assert (
            excinfo.value.diag.constraint_name
            == "organo_grafia_departamento_codigo_raw_no_vacio"
        )
        conn_con_organo.rollback()

    def test_departamento_raw_vacio_se_rechaza(self, conn_con_organo):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn_con_organo, departamento_raw="")
        assert (
            excinfo.value.diag.constraint_name
            == "organo_grafia_departamento_raw_no_vacio"
        )
        conn_con_organo.rollback()


@pytest.mark.db
class TestOrganoGrafiaVeces:
    def test_veces_negativas_se_rechaza(self, conn_con_organo):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn_con_organo, veces=-1)
        assert (
            excinfo.value.diag.constraint_name
            == "organo_grafia_veces_no_negativas"
        )
        conn_con_organo.rollback()


@pytest.mark.db
class TestOrganoGrafiaSinMarcas:
    """`organo_grafia_sin_marcas` (`0047`): una marca dentro de un campo crudo
    se confundiría con las que `clave_grafia` pone entre campos, y dos grafías
    distintas podrían dar la misma clave."""

    @pytest.mark.parametrize(
        "columna", ["organo_raw", "nuts_raw", "departamento_codigo_raw", "departamento_raw"]
    )
    @pytest.mark.parametrize("marca", [SEPARADOR, AUSENTE])
    def test_una_marca_en_cualquier_columna_se_rechaza(
        self, conn_con_organo, columna, marca
    ):
        # Los otros campos van a NULL: sin su `coalesce`, la CHECK daría NULL y
        # la fila entraría.
        crudos = dict.fromkeys(
            ["organo_raw", "nuts_raw", "departamento_codigo_raw", "departamento_raw"]
        )
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn_con_organo, **{**crudos, columna: f"X{marca}Y"})
        assert excinfo.value.diag.constraint_name == "organo_grafia_sin_marcas"
        conn_con_organo.rollback()
