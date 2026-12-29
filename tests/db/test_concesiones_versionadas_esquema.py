"""Tests del esquema de L1 (`concesion`, `cuarentena`): las restricciones que
protegen sus invariantes, siguiendo el mismo patrón que `tests/db/test_conteos.py`
y `tests/db/test_paginas_redactadas.py` -- donde el criterio es "una guarda existe", el test
comprueba que la guarda *rechaza* nombrando la restricción exacta, no solo que
"algo falló". La completitud contra el catálogo (`pg_constraint` y
`pg_index`) vive en `test_concesiones_versionadas_espejo.py::TestCompletitudClasificacion`;
la de `NOT NULL`, aquí, en `TestColumnasNotNull`.

Esta tarea es solo el esquema (`migraciones/0007_l1_concesiones.sql`): no hay
todavía ningún módulo Python que envuelva estas tablas, así que todos los
INSERT de este fichero son crudos, con `conn.execute`/`cur.execute`
directamente -- exactamente el mismo motivo que
`test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo` en `test_conteos.py`:
sube la guarda desde la COLUMNA, no desde ningún `if` que todavía no existe.

Ronda de arreglo 1 (revisión: `.superpowers/sdd/unidad-4-l1/
revision-tarea-1.md`): añade las restricciones nuevas de esa ronda (C1 NaN/
Infinity, C2 `page_size` + FK contra `l0_paginas`, C3 el quinto invariante,
I1/I2 cadenas vacías, I4 la máscara `%*%`, I5 la guarda de `cuarentena`),
corrige el test de completitud para que no filtre por tipo de restricción
(I3), sustituye el test que fijaba la versión débil de la máscara (I4) y
renombra el que tenía un nombre copiado de `conteos_dia` (m4).

Ronda de arreglo 2 (re-revisión: `.superpowers/sdd/unidad-4-l1/
rerevision-tarea-1.md`): el único hallazgo de código (R1) amplía
`TestCompletitudRestricciones` para que también vea los índices sueltos
(`pg_index`/`pg_class`, no solo `pg_constraint`) -- antes
`concesion_id_actual_idx`, la pieza central del versionado, quedaba fuera
de esa red aunque tuviera sus propios tests. El resto de la ronda 2 fueron
correcciones de comentarios en la migración (N1-N6), sin cambios de
comportamiento; ver `tarea-1-report.md` para el detalle.

Poda de tests, 2026-10-13: `TestCompletitudRestricciones` se quitó. Sus dos
listas escritas a mano repetían, con la misma consulta, lo que
`TestCompletitudClasificacion` ya exige contra el catálogo en los dos
sentidos."""

import re
from datetime import date, datetime, timedelta, timezone

import psycopg
import pytest

from tests.apoyo.catalogo import columnas_not_null_de


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


# --- `concesion` -------------------------------------------------------------

#: Una fila válida completa, medida sobre `tests/fixtures/concesiones_2026-09-03.json`
#: (ver el brief de la tarea): un beneficiario con NIF extraíble, un
#: `instrumento` normalizado y emparejado, sin campos enmascarados. Cada test
#: parte de esto y solo cambia lo que quiere romper -- así una fila que se
#: rechaza se rechaza por la restricción bajo prueba, no por accidente.
#: Lleva `valid_to`, `nivel2` y `nivel3` a NULL, un NIF relleno, un
#: beneficiario sin asterisco, importes finitos y la bandera en falso con
#: `ayuda_equivalente == importe`: los acepta cualquier test que inserte la
#: fila tal cual, como `test_dos_hashes_sha256_hex_validos_se_aceptan`, y por
#: eso no tienen test de aceptación propio (comprobado mutando cada CHECK
#: hasta rechazarlos, poda del 2026-10-13). Salvo los decimales: los importes
#: de esta fila son enteros, y una CHECK que rechazara un importe con
#: céntimos la deja pasar; eso lo ve
#: `test_concesiones_versionadas.py::TestLosCincoEstados::test_nueva_inserta_una_version_vigente_por_registro`,
#: que escribe por el camino real (segunda verificación, 2026-10-14).
CONCESION_VALIDA = {
    "id": 1,
    "cod_concesion": "COD-0001",
    "fecha_concesion": date(2026, 9, 3),
    "fecha_alta": date(2026, 9, 3),
    "nif_beneficiario": "J44511038",
    "beneficiario_raw": "J44511038 AGROGANADERIA BELLES Y BELLES SCP",
    "id_persona": 555,
    "importe": 1000,
    "ayuda_equivalente": 1000,
    "ayuda_supera_importe": False,
    "instrumento": 1,
    "instrumento_raw": "subvencion y entrega dineraria sin contraprestacion",
    "id_convocatoria": 42,
    "numero_convocatoria": "CONV-42",
    "convocatoria": "Convocatoria de prueba",
    "descripcion_cooficial": None,
    "nivel1": "MINISTERIO DE PRUEBA",
    "nivel2": None,
    "nivel3": None,
    "codigo_invente": None,
    "url_br": None,
    "tiene_proyecto": False,
    "content_hash": "a" * 64,
    "fila_hash": "b" * 64,
    "valid_to": None,
    "source_url": "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda",
    "parser_version": "l1-concesiones-v1",
}


def _insertar_concesion(conn, **overrides) -> None:
    fila = {**CONCESION_VALIDA, **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO concesion ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _contar_concesiones(conn, id_: int) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM concesion WHERE id = %s", (id_,))
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestConcesionHashes:
    """`concesion_hash_es_sha256_hex` y `concesion_fila_hash_es_sha256_hex`:
    un hash truncado o de otro algoritmo compararía otra cosa (el mismo
    razonamiento que `l0_paginas_hash_es_sha256_hex`), y con dos columnas de
    hash la guarda tiene que existir en las dos por separado."""

    @pytest.mark.parametrize(
        ("columna", "valor", "restriccion"),
        [
            pytest.param("content_hash", "no-es-un-hash-sha256", "concesion_hash_es_sha256_hex",
                         id="content_hash_no_hexadecimal"),
            pytest.param("content_hash", "a" * 63, "concesion_hash_es_sha256_hex",
                         id="content_hash_demasiado_corto"),
            pytest.param("fila_hash", "tampoco-esto-es-hex", "concesion_fila_hash_es_sha256_hex",
                         id="fila_hash_no_hexadecimal"),
        ],
    )
    def test_un_hash_que_no_es_sha256_hex_se_rechaza(self, conn, columna, valor, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, **{columna: valor})
        assert excinfo.value.diag.constraint_name == restriccion
        conn.rollback()

    def test_dos_hashes_sha256_hex_validos_se_aceptan(self, conn):
        _insertar_concesion(conn)
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionVigenciaCoherente:
    """`concesion_vigencia_coherente`: una versión que terminase antes de
    empezar no es una versión (mismo defecto, un nivel más abajo, que
    `conteos_dia_accion_coherente` protege para las acciones)."""

    def test_valid_to_anterior_a_valid_from_se_rechaza(self, conn):
        inicio = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        fin = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, valid_from=inicio, valid_to=fin)
        assert excinfo.value.diag.constraint_name == "concesion_vigencia_coherente"
        conn.rollback()

    def test_valid_to_igual_a_valid_from_se_acepta(self, conn):
        instante = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        _insertar_concesion(conn, valid_from=instante, valid_to=instante)
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionImportesNoNegativos:
    """`concesion_importes_no_negativos`. Cero es legítimo (una garantía sin
    coste, o un importe de detalle real); negativo describiría algo que dijo
    la fuente y que el proyecto quiere ver, no un CHECK que lo dejara pasar."""

    @pytest.mark.parametrize(
        "importes",
        [
            # Sólo `importe` es malo, y la bandera va en verdadero (1000 > -1)
            # para que `concesion_bandera_coherente`, que PostgreSQL comprueba
            # antes por orden alfabético, pase y la que salte sea ésta.
            pytest.param(
                {"importe": -1, "ayuda_equivalente": 1000, "ayuda_supera_importe": True},
                id="importe",
            ),
            pytest.param({"ayuda_equivalente": -1}, id="ayuda_equivalente"),
        ],
    )
    def test_un_importe_negativo_se_rechaza(self, conn, importes):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, **importes)
        assert excinfo.value.diag.constraint_name == "concesion_importes_no_negativos"
        conn.rollback()

    def test_importes_cero_se_aceptan(self, conn):
        _insertar_concesion(conn, importe=0, ayuda_equivalente=0)
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionImportesFinitos:
    """Revisión, C1: `numeric` admite `'NaN'` e `'Infinity'`, que no son
    negativos y por tanto un `>= 0` desnudo no los rechaza. En el orden de
    `numeric`, `NaN` compara como MAYOR que cualquier valor finito --
    `'NaN'::numeric >= 0` es `true` -- así que una sola fila con
    `ayuda_equivalente = 'NaN'` envenena `sum(ayuda_equivalente)` de todo un
    organismo sin que ninguna guarda se entere."""

    @pytest.mark.parametrize(
        ("importe", "ayuda_equivalente", "bandera"),
        [
            # Una sola columna mala por caso: con las dos al valor malo, quitar
            # la mitad de la CHECK dejaría el test en verde.
            pytest.param("NaN", 1000, False, id="importe_nan"),
            pytest.param("Infinity", 1000, False, id="importe_infinito"),
            pytest.param(1000, "Infinity", True, id="ayuda_infinita"),
            pytest.param(1000, "NaN", True, id="ayuda_nan"),
            pytest.param("-Infinity", "-Infinity", False, id="los_dos_menos_infinito"),
        ],
    )
    def test_un_importe_no_finito_se_rechaza(self, conn, importe, ayuda_equivalente, bandera):
        """La bandera va en lo que `numeric` da para `ayuda > importe` (`NaN` e
        `Infinity` son mayores que 1000): al revés, la fila violaría también
        `concesion_bandera_coherente`, que PostgreSQL comprueba antes por orden
        alfabético, y la aserción nombraría la restricción equivocada."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(
                conn,
                importe=importe,
                ayuda_equivalente=ayuda_equivalente,
                ayuda_supera_importe=bandera,
            )
        assert excinfo.value.diag.constraint_name == "concesion_importes_no_negativos"
        conn.rollback()


@pytest.mark.db
class TestConcesionBanderaCoherente:
    """`concesion_bandera_coherente`: la restricción importante del brief.
    `ayuda_supera_importe` no es un campo que quien llame rellene a su
    gusto -- es una función de las dos columnas de importe que tiene al
    lado. Sin esto, una tasa de banderas publicada podría ser cero mientras
    las filas la contradicen y nadie se enteraría."""

    @pytest.mark.parametrize(
        ("ayuda_equivalente", "bandera"),
        [
            pytest.param(200, False, id="falsa_y_la_ayuda_supera"),
            pytest.param(100, True, id="verdadera_y_la_ayuda_no_supera"),
        ],
    )
    def test_una_bandera_que_contradice_los_importes_se_rechaza(
        self, conn, ayuda_equivalente, bandera
    ):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(
                conn,
                importe=100,
                ayuda_equivalente=ayuda_equivalente,
                ayuda_supera_importe=bandera,
            )
        assert excinfo.value.diag.constraint_name == "concesion_bandera_coherente"
        conn.rollback()

    def test_bandera_verdadera_cuando_ayuda_supera_importe_se_acepta(self, conn):
        _insertar_concesion(
            conn, importe=100, ayuda_equivalente=200, ayuda_supera_importe=True
        )
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionCadenasNoVacias:
    """`concesion_cod_concesion_no_vacio` y `concesion_beneficiario_no_vacio`:
    una cadena vacía no es un dato -- si la fuente no trae el campo, la fila
    va a cuarentena (parser), no a una cadena vacía que nadie mira aquí.

    La de `cod_concesion` la ata, por el camino de escritura y nombrándola,
    `test_concesiones_versionadas_espejo.py::TestFilaIncoherente::test_una_cadena_obligatoria_vacia_se_reetiqueta`."""

    def test_beneficiario_raw_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, beneficiario_raw="")
        assert excinfo.value.diag.constraint_name == "concesion_beneficiario_no_vacio"
        conn.rollback()


@pytest.mark.db
class TestConcesionCamposDeTextoNoVacios:
    """Revisión, I1: `<> ''` en las columnas de texto NOT NULL que, antes de
    esta ronda, no tenían ninguna guarda -- un solo INSERT metía `''` en las
    seis a la vez y la base lo aceptaba (verificado en la revisión)."""

    @pytest.mark.parametrize(
        "columna,restriccion",
        [
            ("instrumento_raw", "concesion_instrumento_raw_no_vacio"),
            ("numero_convocatoria", "concesion_numero_convocatoria_no_vacio"),
            ("convocatoria", "concesion_convocatoria_no_vacio"),
            ("nivel1", "concesion_nivel1_no_vacio"),
            ("source_url", "concesion_source_url_no_vacio"),
            ("parser_version", "concesion_parser_version_no_vacio"),
        ],
    )
    def test_cadena_vacia_se_rechaza(self, conn, columna, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, **{columna: ""})
        assert excinfo.value.diag.constraint_name == restriccion
        conn.rollback()


@pytest.mark.db
class TestConcesionNifBeneficiarioNoVacio:
    """Revisión, I1: `nif_beneficiario` es nullable (el cubo de "no
    identificado" es `IS NULL`), pero `''` no cae en ese cubo -- se cuenta
    como identificada sin identificar a nadie."""

    def test_nif_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, nif_beneficiario="")
        assert (
            excinfo.value.diag.constraint_name == "concesion_nif_beneficiario_no_vacio"
        )
        conn.rollback()

    def test_nif_null_se_acepta(self, conn):
        _insertar_concesion(conn, nif_beneficiario=None)
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionNivel2Nivel3NoVacios:
    """Revisión, I2: `nivel2`/`nivel3` son nullable de verdad, pero admitir
    `NULL` y `''` a la vez deja que "ausente" tenga dos deletreos que nada
    normaliza -- verificado en la revisión: el mismo organismo con una fila
    `nivel2 = ''` y otra `nivel2 = NULL` produce dos claves de pagador
    distintas en cualquier `GROUP BY (nivel1, nivel2, nivel3)`."""

    @pytest.mark.parametrize(
        "columna,restriccion",
        [
            ("nivel2", "concesion_nivel2_no_vacio"),
            ("nivel3", "concesion_nivel3_no_vacio"),
        ],
    )
    def test_cadena_vacia_se_rechaza(self, conn, columna, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, **{columna: ""})
        assert excinfo.value.diag.constraint_name == restriccion
        conn.rollback()

    @pytest.mark.parametrize("columna", ["nivel2", "nivel3"])
    def test_relleno_se_acepta(self, conn, columna):
        _insertar_concesion(conn, **{columna: "DIRECCION GENERAL DE PRUEBA"})
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionIndiceUnicoParcial:
    """El índice único parcial `concesion_id_actual_idx (id) WHERE valid_to
    IS NULL`: lo que hace imposible tener dos versiones vigentes del mismo
    `id`, igual que `instrumentos_id_actual_idx` en `0002`."""

    def test_dos_versiones_vigentes_del_mismo_id_se_rechazan(self, conn):
        _insertar_concesion(conn, id=10)
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_concesion(conn, id=10, cod_concesion="COD-OTRA-VERSION")
        assert excinfo.value.diag.constraint_name == "concesion_id_actual_idx"
        conn.rollback()
        assert _contar_concesiones(conn, 10) == 1

    def test_una_vigente_y_una_cerrada_del_mismo_id_se_aceptan(self, conn):
        apertura = datetime(2026, 9, 3, 8, 0, tzinfo=timezone.utc)
        cierre = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        _insertar_concesion(conn, id=11, valid_from=apertura, valid_to=cierre)
        conn.commit()
        _insertar_concesion(conn, id=11, cod_concesion="COD-VIGENTE")
        conn.commit()

        assert _contar_concesiones(conn, 11) == 2
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM concesion WHERE id = 11 AND valid_to IS NULL"
            )
            (vigentes,) = cur.fetchone()
        assert vigentes == 1

    def test_dos_versiones_cerradas_del_mismo_id_se_aceptan(self, conn):
        """El índice es parcial: solo protege `valid_to IS NULL`. Dos filas
        históricas del mismo `id`, ambas cerradas, no compiten por nada."""
        apertura = datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)
        cierre_1 = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)
        cierre_2 = datetime(2026, 9, 2, 0, 0, tzinfo=timezone.utc)
        _insertar_concesion(conn, id=12, valid_from=apertura, valid_to=cierre_1)
        conn.commit()
        _insertar_concesion(
            conn,
            id=12,
            cod_concesion="COD-CERRADA-2",
            valid_from=apertura,
            valid_to=cierre_2,
        )
        conn.commit()
        assert _contar_concesiones(conn, 12) == 2


@pytest.mark.db
class TestRetrasoPublicacionEsGenerado:
    """**P2-C1** (`0017`). `retraso_publicacion` es `fecha_alta -
    fecha_concesion` en días por construcción: ninguna ruta de código puede
    escribirlo mal porque ninguna puede escribirlo. Las fechas son
    sintéticas a propósito, elegidas para que el signo y la magnitud no
    puedan salir bien por accidente (41 días, no 0 ni 1)."""

    def test_el_valor_es_alta_menos_concesion(self, conn):
        _insertar_concesion(
            conn, fecha_concesion=date(2025, 1, 3), fecha_alta=date(2025, 2, 13)
        )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT retraso_publicacion, fecha_alta - fecha_concesion"
                " FROM concesion WHERE id = 1"
            )
            retraso, diferencia = cur.fetchone()
        assert retraso == diferencia == 41

    def test_nombrar_la_columna_en_un_insert_revienta(self, conn):
        with pytest.raises(psycopg.errors.GeneratedAlways):
            _insertar_concesion(conn, retraso_publicacion=41)
        conn.rollback()

    def test_un_retraso_negativo_se_acepta_y_se_lee_negativo(self, conn):
        # Sin CHECK de signo (DP2-1): una alta anterior a la concesión es un
        # hecho de la fuente que `v_cobertura` cuenta, no algo que el
        # esquema rechace.
        _insertar_concesion(
            conn, fecha_concesion=date(2025, 1, 10), fecha_alta=date(2025, 1, 7)
        )
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT retraso_publicacion FROM concesion WHERE id = 1")
            (retraso,) = cur.fetchone()
        assert retraso == -3


@pytest.mark.db
class TestColumnasNotNull:
    """Re-revisión, ronda 3, R2: el cuarto agujero de la red de completitud
    de esta unidad, y el más grande. `NOT NULL` no es una restricción de
    tabla (`pg_constraint`) ni un índice (`pg_index`): vive en
    `pg_attribute`, como el atributo `attnotnull` de la columna. Ninguna de
    las dos consultas de la red de completitud (hoy
    `test_concesiones_versionadas_espejo.py::TestCompletitudClasificacion`) lo ve, así que
    quitar el `NOT NULL` de cualquier columna -- 23 de las 30 de
    `concesion`, 12 de las 15 de `cuarentena` -- no rompía ni un solo test
    de los 89 que había antes de esta clase.

    El caso concreto que lo hace grave, no solo un hueco teórico: sin el
    `NOT NULL` de `ayuda_supera_importe`, una fila con
    `ayuda_equivalente=9999`, `importe=1000` y `ayuda_supera_importe=NULL`
    pasa `concesion_bandera_coherente` -- la CHECK evalúa
    `NULL = (9999 > 1000)`, es decir `NULL = true`, que en SQL es `NULL`
    (desconocido), y un CHECK que evalúa a NULL o a `true` ACEPTA la fila;
    solo `false` la rechaza. La línea 203 del fichero dice explícitamente
    que esta CHECK es "total respecto a NULL" -- y lo es, pero solo
    mientras el esquema garantice que las tres columnas nunca son NULL.
    Sin el `NOT NULL`, esa garantía deja de existir y la CHECK deja de ser
    total sin que ningún test se entere."""

    def test_concesion_tiene_exactamente_las_columnas_not_null_esperadas(self, conn):
        assert columnas_not_null_de(conn, "concesion") == {
            "version_id",
            "id",
            "cod_concesion",
            "fecha_concesion",
            "fecha_alta",
            "beneficiario_raw",
            "id_persona",
            "importe",
            "ayuda_equivalente",
            "ayuda_supera_importe",
            "instrumento",
            "instrumento_raw",
            "id_convocatoria",
            "numero_convocatoria",
            "convocatoria",
            "nivel1",
            "tiene_proyecto",
            "content_hash",
            "fila_hash",
            "valid_from",
            "ingested_at",
            "source_url",
            "parser_version",
            # `0017` (unidad P2): generada sobre dos columnas NOT NULL, y
            # NOT NULL declarado para que el catálogo lo diga.
            "retraso_publicacion",
        }
        # Las 3 nullable a propósito: id_origen, parcial, resuelta_en.
        # 12 + 3 = las 15 columnas de la tabla.


# --- El índice que sirve al paso de lápidas (unidad 6, tarea 3) ---------------

#: La consulta de `db/concesiones_versionadas.py:1508-1514`, literal salvo el nombre de la tabla,
#: que allí se interpola con `sql.Identifier`. Corre **una vez por ventana,
#: siempre** -- 365 veces en un backfill de año --, así que es la consulta
#: cuyo plan decide si `concesion` necesita un índice sobre `fecha_concesion`.
#: Se copia aquí a propósito: si alguien cambia la forma del filtro allí, este
#: test sigue midiendo la forma vieja y hay que venir a actualizarlo -- que es
#: justamente cuando toca volver a medir el índice.
CONSULTA_DE_LAPIDAS = (
    "SELECT version_id FROM concesion "
    "WHERE fecha_concesion = %s AND valid_to IS NULL AND id <> ALL(%s)"
)

#: La población fabricada de este test, y su denominador, que es lo que la
#: hace significar algo. Medido en la unidad 6 (`_medido.md` §7.3): L1 de 2025
#: son ~0,86-1,0 M filas repartidas en 365 días con mediana ~841 filas/día,
#: es decir **el 0,085 % de la tabla por ventana**. *(2026-10-16, E13: §7.3
#: da los ~0,86-1,0 M -- 863.000 y 1.005.000 por sus dos vías -- pero no la
#: mediana: 841 filas/día y el 0,085 % se midieron después, sobre 985.755
#: filas fabricadas, y los recoge `migraciones/0007_l1_concesiones.sql` en
#: «LA MEDICIÓN QUE ELIGIÓ ESTA FORMA». Copia de §7.3 en
#: `docs/superpowers/notas-citadas/unidad-6-backfill/_medido.md`.)*
#: Aquí se modela a escala: 365 días de 140 filas = 51.100 filas, y una
#: ventana es el **0,27 %**.
#: La escala es deliberadamente MENOS favorable al índice que la realidad
#: (una ventana pesa aquí tres veces más sobre el total), así que un plan que
#: aquí evita el recorrido completo lo evita con más razón a 1 M de filas.
DIAS_FABRICADOS = 365
FILAS_POR_DIA_FABRICADO = 140


def _poblar_un_anio_fabricado(conn) -> date:
    """Escribe `DIAS_FABRICADOS` x `FILAS_POR_DIA_FABRICADO` filas vigentes y
    devuelve el día del medio, que es el que se consulta.

    Todo es **fabricado**: ni un nombre ni un NIF de persona real (Global
    Constraint 1), y los textos se dejan del largo que tienen los de verdad
    para que el tamaño de la tabla -- que es la mitad de la comparación de
    costes que hace el planificador -- no salga artificialmente pequeño.
    """
    total = DIAS_FABRICADOS * FILAS_POR_DIA_FABRICADO
    conn.execute(
        """
        INSERT INTO concesion (
          id, cod_concesion, fecha_concesion, fecha_alta, nif_beneficiario,
          beneficiario_raw, id_persona, importe, ayuda_equivalente,
          ayuda_supera_importe, instrumento, instrumento_raw,
          id_convocatoria, numero_convocatoria, convocatoria, nivel1,
          tiene_proyecto, content_hash, fila_hash, source_url, parser_version)
        SELECT
          g.n,
          'COD-FABRICADO-' || g.n,
          DATE '2025-01-01' + (g.n / %(por_dia)s)::int,
          DATE '2025-01-01' + (g.n / %(por_dia)s)::int,
          'B' || lpad(((g.n %% 90000000) + 1)::text, 8, '0'),
          'ENTIDAD FABRICADA NUMERO ' || g.n || ' SOCIEDAD LIMITADA',
          g.n + 1,
          100.00, 100.00, false,
          1, 'SUBVENCION FABRICADA PARA ESTE TEST', 1,
          'CONV-FABRICADA-' || g.n,
          'CONVOCATORIA FABRICADA PARA ESTE TEST, NUMERO ' || g.n,
          'ADMINISTRACION FABRICADA PARA ESTE TEST',
          false,
          md5(g.n::text) || md5((g.n + 1)::text),
          md5((g.n + 2)::text) || md5((g.n + 3)::text),
          'https://ejemplo.invalido/fabricado/' || g.n,
          'esquema-l1-test'
        FROM generate_series(0, %(total)s - 1) AS g(n)
        """,
        {"por_dia": FILAS_POR_DIA_FABRICADO, "total": total},
    )
    # Sin `ANALYZE` el planificador no tiene estadísticas de esta tabla y
    # elige sobre estimaciones por defecto: el plan que saliera no diría
    # nada de lo que pasará en producción, donde autovacuum sí las mantiene.
    conn.execute("ANALYZE concesion")
    return date(2025, 1, 1) + timedelta(days=DIAS_FABRICADOS // 2)


def _primera_columna_de_clave(conn, indice: str) -> str:
    """El nombre de la PRIMERA columna de clave de `indice`.

    Es lo que decide si un `Index Cond` acota el barrido o sólo lo filtra:
    PostgreSQL acepta una condición sobre una columna **no** principal de un
    índice compuesto y la muestra igual como `Index Cond:`, pero entonces
    recorre el índice ENTERO. Ver el docstring de
    `TestElIndiceQueSirveAlPasoDeLapidas` para la medición.

    `indkey[0]` es la primera columna de la clave; las de `INCLUDE` van
    después y no cuentan como clave, así que no la enmascaran.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT a.attname FROM pg_index i "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0] "
            "WHERE i.indexrelid = to_regclass(%s)",
            (indice,),
        )
        fila = cur.fetchone()
    assert fila is not None, (
        f"el plan dice entrar por el índice {indice!r}, pero `pg_index` no lo "
        f"conoce o su primera columna de clave es una expresión"
    )
    return fila[0]


def _indice_del_plan(plan: str) -> str:
    """El índice por el que entra el plan, sea cual sea la forma del nodo."""
    coincidencia = re.search(
        r"(?:Index Scan|Index Only Scan|Bitmap Index Scan) using (\w+)", plan
    )
    assert coincidencia is not None, (
        f"el plan no entra por ningún índice. Plan:\n{plan}"
    )
    return coincidencia.group(1)


def _plan_de_lapidas(conn, dia: date) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "EXPLAIN (ANALYZE, BUFFERS) " + CONSULTA_DE_LAPIDAS,
            # Ids del tamaño que tienen los de BDNS (bigint): con enteros
            # pequeños psycopg infiere `smallint[]` y el plan sale con un
            # cast que en producción no existe.
            (dia, [1_200_000_001, 1_200_000_002, 1_200_000_003]),
        )
        return "\n".join(fila[0] for fila in cur.fetchall())


@pytest.mark.db
class TestElIndiceQueSirveAlPasoDeLapidas:
    """El paso de lápidas no recorre `concesion` entera para cerrar una
    ventana -- comprobado sobre el plan que PostgreSQL elige de verdad.

    **Qué propiedad vigila, y por qué ésta y no otra.** Hay dos maneras
    baratas de creerse que este índice existe, y las dos dejan pasar
    exactamente el fallo que importa:

      * buscar `CREATE INDEX` en el `.sql` demuestra que alguien escribió
        la línea, no que el índice llegue a existir en una base ni que el
        planificador lo use (un índice sobre las columnas equivocadas, o
        con un `WHERE` que no case con el de la consulta, se queda ahí
        mirando mientras la consulta recorre el millón de filas);
      * preguntarle a `pg_indexes` demuestra que el índice existe en
        **esta** base, y nada más: una base sembrada a mano lo tendría sin
        que `migraciones/` lo declarase.

    Lo que este test vigila es la propiedad de la que dependen las dos:
    **en una base construida sólo con `migraciones/`, el plan de la
    consulta de lápidas usa `fecha_concesion` como condición de índice y no
    recorre la tabla entera.** La base la levanta la fixture `conn`
    aplicando `migraciones/` sobre un contenedor vacío, así que un índice
    creado a mano en cualquier otro sitio no puede hacer pasar este test; y
    un `CREATE INDEX` mal escrito -- o escrito sobre otra columna -- se
    queda rojo aunque la cadena esté en el fichero.

    El nombre del índice no se afirma aquí a propósito: lo fija
    `test_concesiones_versionadas_espejo.py::TestCompletitudClasificacion`, contra
    `INDICES_QUE_NO_RESTRINGEN`, que es la red que existe para eso. Los
    dos juntos dicen "existe, se llama así, y sirve"; ninguno lo dice solo.

    **Las tres aserciones, y por qué hacen falta las tres.** Lo aprendió la
    ronda de mutación de esta misma tarea, que es lo único que lo habría
    encontrado. Con las dos primeras aserciones solas, el índice mutado a
    `(id, fecha_concesion)` -- con `id` por delante -- **pasaba la tanda
    entera**: PostgreSQL acepta una condición de igualdad sobre una columna
    no principal de un índice compuesto, la muestra igual como
    `Index Cond: (fecha_concesion = ...)` y no es un `Seq Scan`... pero
    recorre el índice ENTERO. Medido a la escala de este test, sobre las
    mismas 51.100 filas y la misma ventana de 140:

        (fecha_concesion) WHERE valid_to IS NULL ->  12 páginas, 0,073 ms
        (id, fecha_concesion) WHERE valid_to IS NULL -> 207 páginas, 0,558 ms
        sin índice (Seq Scan)                    -> 3.407 páginas, 7,084 ms

    Las dos primeras aserciones no distinguen la primera línea de la
    segunda: las dos producen la misma cadena. Lo que las distingue es
    **cuál es la primera columna de la clave**, que es lo que decide si la
    condición acota el barrido o sólo lo filtra. Eso es lo que mira la
    tercera, y por eso lo mira en `pg_index` y no en el texto del plan.

    Eran tres tests, uno por aserción, y cada uno poblaba su propio año
    fabricado (~3,3 s cada relleno). Desde la poda del 2026-10-13 las tres
    leen el mismo plan de un solo relleno; las mutaciones que separaban a los
    tres (sin índice; `(id, fecha_concesion)`, que sólo ve la tercera;
    `(valid_to, fecha_concesion)`, que la primera deja pasar) ponen rojo este
    test igual.
    """

    def test_el_plan_de_una_ventana_entra_por_la_fecha_sin_recorrer_la_tabla(
        self, conn
    ):
        dia = _poblar_un_anio_fabricado(conn)
        plan = _plan_de_lapidas(conn, dia)
        assert "Seq Scan on concesion" not in plan, (
            f"la consulta de lápidas recorre `concesion` ENTERA "
            f"({DIAS_FABRICADOS * FILAS_POR_DIA_FABRICADO} filas aquí, "
            f"~1.000.000 tras el backfill de 2025) para cerrar una ventana de "
            f"{FILAS_POR_DIA_FABRICADO} filas, y lo hace una vez por ventana, "
            f"365 veces en un año. Falta el índice sobre `fecha_concesion`, o "
            f"el que hay no sirve a este filtro. Plan:\n{plan}"
        )
        assert "Index Cond: (fecha_concesion = " in plan, (
            f"ningún nodo del plan filtra por `fecha_concesion` desde un "
            f"índice. Sin esta aserción, la de arriba la pasaría "
            f"cualquier plan que no sea un `Seq Scan` -- incluido uno que "
            f"entrara por `concesion_id_actual_idx` y filtrara la fecha "
            f"fila a fila, que es recorrer la tabla con otro nombre. "
            f"Plan:\n{plan}"
        )
        indice = _indice_del_plan(plan)
        primera = _primera_columna_de_clave(conn, indice)
        assert primera == "fecha_concesion", (
            f"el plan entra por el índice {indice!r}, cuya primera columna de "
            f"clave es {primera!r} y no `fecha_concesion`. Un `Index Cond` "
            f"sobre una columna no principal SE MUESTRA IGUAL en el plan, pero "
            f"no acota nada: recorre el índice entero. Medido en esta misma "
            f"tanda: 207 páginas frente a las 12 del índice con la fecha por "
            f"delante. Plan:\n{plan}"
        )
