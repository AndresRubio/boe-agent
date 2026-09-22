"""Tests del esquema de la dimensión de convocantes (`convocante`,
`convocante_grafia`): las restricciones que protegen sus invariantes, con
el mismo patrón que `tests/db/test_entidades_esquema.py` -- donde el
criterio es "una guarda existe", el test comprueba que la guarda
**rechaza**, nombrando la restricción exacta, no sólo que "algo falló".

Esta tarea es sólo el esquema (`migraciones/0012_convocantes.sql`): todavía
no existe ningún módulo Python que envuelva estas dos tablas, así que
todos los INSERT de este fichero son crudos, con `conn.execute`
directamente -- el mismo motivo que en `test_entidades_esquema.py`: la
guarda que se prueba es la de la COLUMNA, no la de ningún `if` que aún no
existe.
"""

import psycopg
import pytest

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0012)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


# --- `convocante` -------------------------------------------------------------

#: Un convocante válido completo. Cada test parte de esto y sólo cambia lo
#: que quiere romper. `clave` NO aparece: es una columna generada y un
#: INSERT que la nombre es un error.
CONVOCANTE_VALIDO = {
    "nivel1": "ESTADO",
    "nivel2": "MINISTERIO DE X",
    "nivel3": "DIRECCION GENERAL DE Y",
    "codigo_invente": "E00123456",
    "concesiones_vigentes": 10,
    "ayuda_equivalente_vigente": 1000.50,
    "grafias": 1,
}


def _insertar(conn, **overrides) -> None:
    fila = {**CONVOCANTE_VALIDO, **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO convocante ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _contar(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM convocante")
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestConvocanteClaveGenerada:
    """La decisión portante de `0012`: la clave es una columna GENERADA
    sobre los tres niveles, no una `UNIQUE` de tres columnas -- porque en
    Postgres los NULL son distintos entre sí y una `UNIQUE` normal dejaría
    duplicarse justo a los 12 convocantes con `nivel3 IS NULL`."""

    def test_no_se_puede_escribir_la_clave(self, conn):
        with pytest.raises(psycopg.errors.GeneratedAlways):
            _insertar(conn, clave="ESTADO\x1fX\x1fY")
        conn.rollback()

    def test_dos_convocantes_solo_se_distinguen_por_la_ausencia_del_tercer_nivel(
        self, conn
    ):
        # 12 de los 421 convocantes medidos tienen `nivel3` NULL. Con una
        # UNIQUE de tres columnas esta pareja se insertaría dos veces sin
        # protestar; con la clave generada son dos filas distintas y una
        # repetición de cualquiera de las dos sí choca.
        _insertar(conn, nivel3=None)
        _insertar(conn, nivel3="x")
        conn.commit()
        assert _contar(conn) == 2
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _insertar(conn, nivel3=None)
        assert "convocante_clave_unica" in str(exc.value)
        conn.rollback()

    def test_la_misma_clave_dos_veces_choca_con_convocante_clave_unica(self, conn):
        _insertar(conn)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar(conn)
        assert excinfo.value.diag.constraint_name == "convocante_clave_unica"
        conn.rollback()
        assert _contar(conn) == 1


@pytest.mark.db
class TestConvocanteNivelesNoVacios:
    """`convocante_nivel1_no_vacio`, `..._nivel2_no_vacio`,
    `..._nivel3_no_vacio`: una cadena vacía no es "nivel ausente" -- ese
    significado lo lleva NULL, y `0007` ya prohíbe la misma confusión con
    `concesion_nivel3_no_vacio`."""

    def test_nivel1_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, nivel1="")
        assert excinfo.value.diag.constraint_name == "convocante_nivel1_no_vacio"
        conn.rollback()

    def test_nivel2_vacio_se_rechaza_por_nombre(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, nivel2="")
        assert excinfo.value.diag.constraint_name == "convocante_nivel2_no_vacio"
        conn.rollback()

    def test_nivel3_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, nivel3="")
        assert excinfo.value.diag.constraint_name == "convocante_nivel3_no_vacio"
        conn.rollback()

    def test_nivel1_null_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            _insertar(conn, nivel1=None)
        assert excinfo.value.diag.column_name == "nivel1"
        conn.rollback()

    def test_nivel2_null_es_valido(self, conn):
        """Medido: `nivel2 IS NULL` en 0 de 41.170 filas vigentes -- el
        esquema lo permite igualmente porque la población no lo ha
        enseñado nunca, no porque no pueda pasar."""
        _insertar(conn, nivel2=None)
        conn.commit()
        assert _contar(conn) == 1

    def test_nivel3_null_es_valido(self, conn):
        """251 de 41.170 filas vigentes (0,610 %) traen `nivel3` NULL."""
        _insertar(conn, nivel3=None)
        conn.commit()
        assert _contar(conn) == 1


@pytest.mark.db
class TestConvocanteNivelesSinControl:
    """`convocante_niveles_sin_control`: ningún nivel puede llevar `\\x1f`
    (separador de la clave) ni `\\x1e` (marca de ausencia), porque si uno
    lo hiciera dos convocantes distintos podrían producir la misma
    `clave`."""

    @pytest.mark.parametrize("caracter", ["\x1f", "\x1e"])
    def test_un_caracter_de_control_en_nivel1_se_rechaza(self, conn, caracter):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, nivel1=f"ESTADO{caracter}X")
        assert (
            excinfo.value.diag.constraint_name == "convocante_niveles_sin_control"
        )
        conn.rollback()

    def test_un_caracter_de_control_en_nivel3_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, nivel3="Y\x1fZ")
        assert (
            excinfo.value.diag.constraint_name == "convocante_niveles_sin_control"
        )
        conn.rollback()


@pytest.mark.db
class TestConvocanteCodigoInvente:
    """`convocante_codigo_invente_no_vacio`: nullable en 355 de los 421
    convocantes medidos (84,32 %), pero cuando está presente no puede ser
    la cadena vacía."""

    def test_codigo_invente_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, codigo_invente="")
        assert (
            excinfo.value.diag.constraint_name
            == "convocante_codigo_invente_no_vacio"
        )
        conn.rollback()

    def test_codigo_invente_null_se_acepta(self, conn):
        _insertar(conn, codigo_invente=None)
        conn.commit()
        assert _contar(conn) == 1


@pytest.mark.db
class TestConvocanteContadoresNoNegativos:
    """`convocante_concesiones_no_negativas` y
    `convocante_grafias_positivas`: los recuentos de la proyección no
    pueden ser negativos, y `grafias` no puede ser cero -- todo convocante
    nace de al menos una grafía observada."""

    def test_concesiones_vigentes_negativas_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, concesiones_vigentes=-1)
        assert (
            excinfo.value.diag.constraint_name
            == "convocante_concesiones_no_negativas"
        )
        conn.rollback()

    def test_concesiones_vigentes_cero_se_acepta(self, conn):
        """Cero es legítimo: un convocante que deja de tener concesiones
        vigentes conserva su fila con el contador a cero, nunca se borra."""
        _insertar(conn, concesiones_vigentes=0)
        conn.commit()
        assert _contar(conn) == 1

    def test_grafias_cero_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, grafias=0)
        assert excinfo.value.diag.constraint_name == "convocante_grafias_positivas"
        conn.rollback()

    def test_grafias_negativas_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, grafias=-1)
        assert excinfo.value.diag.constraint_name == "convocante_grafias_positivas"
        conn.rollback()


@pytest.mark.db
class TestConvocanteAyudaFinita:
    """`convocante_ayuda_finita`: ni NaN ni Infinity, y por la razón
    medida que `0007` ya documenta -- en el orden de `numeric`, NaN compara
    como MAYOR que cualquier valor finito, así que un `>= 0` desnudo lo
    deja pasar y una sola fila así convierte en NaN el `sum()` de toda la
    tabla."""

    def test_nan_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, ayuda_equivalente_vigente="NaN")
        assert excinfo.value.diag.constraint_name == "convocante_ayuda_finita"
        conn.rollback()

    def test_infinity_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, ayuda_equivalente_vigente="Infinity")
        assert excinfo.value.diag.constraint_name == "convocante_ayuda_finita"
        conn.rollback()

    def test_negativa_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar(conn, ayuda_equivalente_vigente=-0.01)
        assert excinfo.value.diag.constraint_name == "convocante_ayuda_finita"
        conn.rollback()

    def test_cero_se_acepta(self, conn):
        _insertar(conn, ayuda_equivalente_vigente=0)
        conn.commit()
        assert _contar(conn) == 1


# --- `convocante_grafia` ------------------------------------------------------

#: Una grafía válida. `convocante_id` se rellena en cada test con el id
#: real del convocante que se acaba de insertar.
GRAFIA_VALIDA = {
    "nivel1_raw": "ESTADO",
    "nivel2_raw": "MINISTERIO DE X",
    "nivel3_raw": "DIRECCION GENERAL DE Y",
    "veces": 1,
}


def _id_de(conn, nivel3: str | None = "DIRECCION GENERAL DE Y") -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM convocante WHERE nivel3 IS NOT DISTINCT FROM %s",
            (nivel3,),
        )
        (id_,) = cur.fetchone()
    return id_


def _insertar_grafia(conn, **overrides) -> None:
    fila = {**GRAFIA_VALIDA, **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO convocante_grafia ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _contar_grafias(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM convocante_grafia")
        (n,) = cur.fetchone()
    return n


@pytest.fixture
def conn_con_convocante(conn):
    """`conn` con un convocante ya escrito y confirmado, más su id."""
    _insertar(conn)
    conn.commit()
    return conn, _id_de(conn)


@pytest.mark.db
class TestConvocanteGrafiaSinControl:
    """`convocante_grafia_sin_control`: el hallazgo F6 que `0012` dejó
    abierto y `0013` cierra sin tocar `0012` (diseño §4.5). `0012` le dio a
    `convocante` una CHECK de control de caracteres sobre sus niveles
    NORMALIZADOS y no le dio la equivalente a las columnas CRUDAS de esta
    tabla -- un `\\x1f` en un nivel crudo se absorbería en la codificación
    de `clave_grafia` y dos triples distintos podrían producir una clave."""

    def test_un_caracter_de_control_en_nivel1_raw_se_rechaza(
        self, conn_con_convocante
    ):
        conn, id_ = conn_con_convocante
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn, convocante_id=id_, nivel1_raw="ESTADO\x1fX")
        assert (
            excinfo.value.diag.constraint_name == "convocante_grafia_sin_control"
        )
        conn.rollback()


@pytest.mark.db
class TestConvocanteGrafiaFk:
    """`convocante_grafia_convocante_id_fkey`: una grafía sin convocante
    se rechaza."""

    def test_una_grafia_sin_convocante_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insertar_grafia(conn, convocante_id=999999)
        conn.rollback()

    def test_una_grafia_con_su_convocante_se_acepta(self, conn_con_convocante):
        conn, id_ = conn_con_convocante
        _insertar_grafia(conn, convocante_id=id_)
        conn.commit()
        assert _contar_grafias(conn) == 1


@pytest.mark.db
class TestConvocanteGrafiaPorTriple:
    """`convocante_grafia_por_triple`: UNIQUE sobre TODA la tabla, no por
    convocante -- la instrumento que prueba que ningún raw triple se ha
    atado a dos convocantes distintos, que es justo lo que haría a C1
    pasar vacuamente."""

    def test_el_mismo_triple_bajo_dos_convocantes_se_rechaza(self, conn):
        _insertar(conn, nivel3="A")
        _insertar(conn, nivel3="B")
        conn.commit()
        id_a = _id_de(conn, nivel3="A")
        id_b = _id_de(conn, nivel3="B")

        _insertar_grafia(conn, convocante_id=id_a, nivel3_raw="MISMO TRIPLE")
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_grafia(conn, convocante_id=id_b, nivel3_raw="MISMO TRIPLE")
        assert excinfo.value.diag.constraint_name == "convocante_grafia_por_triple"
        conn.rollback()
        assert _contar_grafias(conn) == 1

    def test_el_mismo_convocante_no_puede_repetir_grafia(self, conn_con_convocante):
        conn, id_ = conn_con_convocante
        _insertar_grafia(conn, convocante_id=id_)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_grafia(conn, convocante_id=id_, veces=99)
        assert excinfo.value.diag.constraint_name in (
            "convocante_grafia_grano",
            "convocante_grafia_por_triple",
        )
        conn.rollback()
        assert _contar_grafias(conn) == 1


@pytest.mark.db
class TestConvocanteGrafiaNivelesNoVacios:
    def test_nivel1_raw_vacio_se_rechaza(self, conn_con_convocante):
        conn, id_ = conn_con_convocante
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn, convocante_id=id_, nivel1_raw="")
        assert (
            excinfo.value.diag.constraint_name
            == "convocante_grafia_nivel1_no_vacio"
        )
        conn.rollback()

    def test_nivel2_raw_vacio_se_rechaza(self, conn_con_convocante):
        conn, id_ = conn_con_convocante
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn, convocante_id=id_, nivel2_raw="")
        assert (
            excinfo.value.diag.constraint_name
            == "convocante_grafia_nivel2_no_vacio"
        )
        conn.rollback()

    def test_nivel3_raw_vacio_se_rechaza(self, conn_con_convocante):
        conn, id_ = conn_con_convocante
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn, convocante_id=id_, nivel3_raw="")
        assert (
            excinfo.value.diag.constraint_name
            == "convocante_grafia_nivel3_no_vacio"
        )
        conn.rollback()

    def test_nivel3_raw_null_se_acepta(self, conn_con_convocante):
        conn, id_ = conn_con_convocante
        _insertar_grafia(conn, convocante_id=id_, nivel3_raw=None)
        conn.commit()
        assert _contar_grafias(conn) == 1


@pytest.mark.db
class TestConvocanteGrafiaVeces:
    def test_veces_negativas_se_rechaza(self, conn_con_convocante):
        conn, id_ = conn_con_convocante
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_grafia(conn, convocante_id=id_, veces=-1)
        assert (
            excinfo.value.diag.constraint_name
            == "convocante_grafia_veces_no_negativas"
        )
        conn.rollback()

    def test_veces_cero_se_acepta(self, conn_con_convocante):
        """Cero es legítimo: una grafía retenida cuya única fila de
        `concesion` fue superseded, igual que en `entidad_nombre.veces`."""
        conn, id_ = conn_con_convocante
        _insertar_grafia(conn, convocante_id=id_, veces=0)
        conn.commit()
        assert _contar_grafias(conn) == 1
