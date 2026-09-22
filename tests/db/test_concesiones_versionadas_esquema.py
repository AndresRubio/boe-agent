"""Tests del esquema de L1 (`concesion`, `cuarentena`): las restricciones que
protegen sus invariantes, siguiendo el mismo patrón que `tests/db/test_conteos.py`
y `tests/db/test_paginas_redactadas.py` -- donde el criterio es "una guarda existe", el test
comprueba que la guarda *rechaza* nombrando la restricción exacta, no solo que
"algo falló", y hay un test de completitud que le pregunta a `pg_constraint`
en vez de mantener una segunda lista a mano que podría envejecer sola.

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
comportamiento; ver `tarea-1-report.md` para el detalle."""

import re
from datetime import date, datetime, timedelta, timezone

import psycopg
import pytest

from tests.apoyo.migracion_texto import indices_sobre

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


# --- `l0_paginas` (para las filas de cuarentena que necesitan una página real
# --- a la que apuntar, tras la FK de la revisión C2) --------------------------

L0_VALIDA = {
    "fuente": "bdns",
    "endpoint": "concesiones/busqueda",
    "ventana": "2026-09-03",
    "pagina": 0,
    "fetched_at": datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc),
    "contenido": "[]",
    "content_hash": "c" * 64,
    "registros": 1,
    "registros_descartados": 0,
    "source_url": "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda",
    "parser_version": "l0-v1",
    "page_size": 200,
    "total_elements": 1,
}


def _insertar_l0_pagina(conn, **overrides) -> None:
    fila = {**L0_VALIDA, **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO l0_paginas ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _insertar_l0_pagina_si_falta(conn, **coordenadas) -> None:
    """Como `_insertar_l0_pagina`, pero idempotente sobre el grano: varios
    tests insertan más de una fila de cuarentena que comparte la misma
    página de L0 (p.ej. el mismo día reobservado con dos `parser_version`
    distintos), y la segunda provisión no debe chocar con la primera."""
    fila = {**L0_VALIDA, **coordenadas}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO l0_paginas ({', '.join(columnas)}) VALUES ({placeholders}) "
        "ON CONFLICT ON CONSTRAINT l0_paginas_grano DO NOTHING",
        fila,
    )


# --- `concesion` -------------------------------------------------------------

#: Una fila válida completa, medida sobre `tests/fixtures/concesiones_2026-09-03.json`
#: (ver el brief de la tarea): un beneficiario con NIF extraíble, un
#: `instrumento` normalizado y emparejado, sin campos enmascarados. Cada test
#: parte de esto y solo cambia lo que quiere romper -- así una fila que se
#: rechaza se rechaza por la restricción bajo prueba, no por accidente.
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

    def test_content_hash_no_hexadecimal_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, content_hash="no-es-un-hash-sha256")
        assert excinfo.value.diag.constraint_name == "concesion_hash_es_sha256_hex"
        conn.rollback()

    def test_content_hash_demasiado_corto_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, content_hash="a" * 63)
        assert excinfo.value.diag.constraint_name == "concesion_hash_es_sha256_hex"
        conn.rollback()

    def test_fila_hash_no_hexadecimal_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, fila_hash="tampoco-esto-es-hex")
        assert excinfo.value.diag.constraint_name == "concesion_fila_hash_es_sha256_hex"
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

    def test_valid_to_null_se_acepta(self, conn):
        _insertar_concesion(conn, valid_to=None)
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionImportesNoNegativos:
    """`concesion_importes_no_negativos`. Cero es legítimo (una garantía sin
    coste, o un importe de detalle real); negativo describiría algo que dijo
    la fuente y que el proyecto quiere ver, no un CHECK que lo dejara pasar."""

    def test_importe_negativo_se_rechaza(self, conn):
        # ayuda_equivalente también se pone en -1 (y no en el valor por
        # defecto, 1000): si no, ayuda_equivalente > importe pasaría a ser
        # verdad con la bandera por defecto en falso, y la fila violaría
        # `concesion_bandera_coherente` primero -- este test tiene que
        # aislar `concesion_importes_no_negativos`, no tropezar con otra.
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, importe=-1, ayuda_equivalente=-1)
        assert excinfo.value.diag.constraint_name == "concesion_importes_no_negativos"
        conn.rollback()

    def test_ayuda_equivalente_negativa_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, ayuda_equivalente=-1)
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

    @pytest.mark.parametrize("valor_malo", ["NaN", "Infinity"])
    def test_importe_nan_o_infinito_se_rechaza(self, conn, valor_malo):
        # ayuda_equivalente se pone al mismo valor malo para aislar esta
        # restricción de `concesion_bandera_coherente` (NaN/Infinity en una
        # sola de las dos columnas también dispararía esa otra CHECK).
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, importe=valor_malo, ayuda_equivalente=valor_malo)
        assert excinfo.value.diag.constraint_name == "concesion_importes_no_negativos"
        conn.rollback()

    @pytest.mark.parametrize("valor_malo", ["NaN", "Infinity"])
    def test_ayuda_equivalente_nan_o_infinito_se_rechaza(self, conn, valor_malo):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, importe=valor_malo, ayuda_equivalente=valor_malo)
        assert excinfo.value.diag.constraint_name == "concesion_importes_no_negativos"
        conn.rollback()

    def test_ayuda_equivalente_nan_con_bandera_verdadera_tambien_se_rechaza(self, conn):
        """El caso exacto que arrastraba a la bandera (revisión, C1):
        `'NaN'::numeric > 1000` es `true` en PostgreSQL, así que sin el
        arreglo esta fila pasaba `concesion_bandera_coherente` limpiamente
        y la tasa de banderas blandas la habría contado como una
        divergencia real. Ahora la para `concesion_importes_no_negativos`,
        antes de llegar a evaluar la bandera."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(
                conn, importe=1000, ayuda_equivalente="NaN", ayuda_supera_importe=True
            )
        assert excinfo.value.diag.constraint_name == "concesion_importes_no_negativos"
        conn.rollback()

    def test_menos_infinito_tambien_se_rechaza(self, conn):
        """`-Infinity` ya caía por el `>= 0` desnudo antes de esta ronda de
        arreglo -- test de regresión, no un caso nuevo que motivara C1."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, importe="-Infinity", ayuda_equivalente="-Infinity")
        assert excinfo.value.diag.constraint_name == "concesion_importes_no_negativos"
        conn.rollback()

    def test_valores_finitos_normales_se_aceptan(self, conn):
        _insertar_concesion(conn, importe=1000.55, ayuda_equivalente=1000.55)
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionBanderaCoherente:
    """`concesion_bandera_coherente`: la restricción importante del brief.
    `ayuda_supera_importe` no es un campo que quien llame rellene a su
    gusto -- es una función de las dos columnas de importe que tiene al
    lado. Sin esto, una tasa de banderas publicada podría ser cero mientras
    las filas la contradicen y nadie se enteraría."""

    def test_bandera_falsa_cuando_ayuda_supera_importe_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(
                conn, importe=100, ayuda_equivalente=200, ayuda_supera_importe=False
            )
        assert excinfo.value.diag.constraint_name == "concesion_bandera_coherente"
        conn.rollback()

    def test_bandera_verdadera_cuando_ayuda_supera_importe_se_acepta(self, conn):
        _insertar_concesion(
            conn, importe=100, ayuda_equivalente=200, ayuda_supera_importe=True
        )
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1

    def test_bandera_verdadera_cuando_ayuda_no_supera_importe_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(
                conn, importe=100, ayuda_equivalente=100, ayuda_supera_importe=True
            )
        assert excinfo.value.diag.constraint_name == "concesion_bandera_coherente"
        conn.rollback()

    def test_bandera_falsa_cuando_ayuda_no_supera_importe_se_acepta(self, conn):
        _insertar_concesion(
            conn, importe=100, ayuda_equivalente=100, ayuda_supera_importe=False
        )
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionCadenasNoVacias:
    """`concesion_cod_concesion_no_vacio` y `concesion_beneficiario_no_vacio`:
    una cadena vacía no es un dato -- si la fuente no trae el campo, la fila
    va a cuarentena (parser), no a una cadena vacía que nadie mira aquí."""

    def test_cod_concesion_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, cod_concesion="")
        assert excinfo.value.diag.constraint_name == "concesion_cod_concesion_no_vacio"
        conn.rollback()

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

    def test_nif_relleno_se_acepta(self, conn):
        _insertar_concesion(conn, nif_beneficiario="J44511038")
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
    def test_null_se_acepta(self, conn, columna):
        _insertar_concesion(conn, **{columna: None})
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1

    @pytest.mark.parametrize("columna", ["nivel2", "nivel3"])
    def test_relleno_se_acepta(self, conn, columna):
        _insertar_concesion(conn, **{columna: "DIRECCION GENERAL DE PRUEBA"})
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1


@pytest.mark.db
class TestConcesionBeneficiarioNoEnmascarado:
    """`concesion_beneficiario_no_enmascarado`: la restricción del
    propietario, en el esquema. El filtro real corre en el borde de
    ingesta (antes de L0); esto es la última línea, no la primera -- y por
    eso vive como CHECK y no como un comentario que confía en que el parser
    se acuerde.

    Revisión, I4: la versión original comprobaba solo el PREFIJO
    (`NOT LIKE '*%'`) y aceptaba una máscara desplazada por un espacio
    inicial o que no empezaba en la primera posición. Se sustituye por
    `NOT LIKE '%*%'`, estrictamente más fuerte: los 309 beneficiarios
    enmascarados de los 600 registros contienen `*`, y ninguno de los 291
    nombres de organización lo hace en ninguna posición -- sobre ESA
    población de un solo día.

    Corrección 2026-09-14: "sin coste medido" era la frase de aquí hasta
    esta fecha, y es falsa fuera de esa población -- está medido que lo
    es. Dos sondas en vivo, 2026-09-14: `grandesbeneficiarios` completo
    (149.057 filas, 47 con asterisco en 16 organizaciones, todas con NIF
    societario válido y 0 de 47 con el asterisco dentro del primer
    token) y cuatro días en vivo más fixtures (154.588 `beneficiario`,
    154 con el asterisco fuera del primer token y NIF societario válido,
    150 de ellas en la página 219 de 2025-11-03). La red ancha SÍ cuesta
    esos falsos rechazos; la hipótesis de truncamiento a 40 caracteres es
    falsa (0 de 47); y el asterisco fuera del primer token aparece
    también en 15 de 134.327 personas físicas enmascaradas, así que su
    posición sola no distingue. El desglose completo vive en el
    comentario de `concesion_beneficiario_no_enmascarado` en
    `migraciones/0007_l1_concesiones.sql`. La CHECK se queda ancha
    mientras **D6-9** (`PROGRESS.md` §14b) siga abierta -- decisión del
    propietario, no de este test."""

    def test_beneficiario_enmascarado_al_principio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, beneficiario_raw="****1234* NOMBRE APELLIDO")
        assert (
            excinfo.value.diag.constraint_name
            == "concesion_beneficiario_no_enmascarado"
        )
        conn.rollback()

    def test_beneficiario_no_enmascarado_se_acepta(self, conn):
        _insertar_concesion(conn, beneficiario_raw="J44511038 UNA ORGANIZACION SL")
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1

    def test_un_asterisco_en_medio_tambien_se_rechaza(self, conn):
        """Revisión, I4: sustituye a `test_un_asterisco_en_medio_no_es_
        mascara_y_se_acepta`, que afirmaba activamente que este caso debía
        aceptarse -- un test que fija la versión floja de una guarda es
        peor que no tenerlo, porque bloquea a quien mañana quiera
        endurecerla. Con `NOT LIKE '%*%'` este caso ahora se rechaza."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, beneficiario_raw="J44511038 ORG A*B SL")
        assert (
            excinfo.value.diag.constraint_name
            == "concesion_beneficiario_no_enmascarado"
        )
        conn.rollback()

    def test_una_mascara_desplazada_por_un_espacio_se_rechaza(self, conn):
        """Verificado en la revisión que la versión original (prefijo)
        aceptaba este caso."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(
                conn, beneficiario_raw=" ***7919** PERSONA SINTETICA 001"
            )
        assert (
            excinfo.value.diag.constraint_name
            == "concesion_beneficiario_no_enmascarado"
        )
        conn.rollback()

    def test_una_mascara_que_no_empieza_en_la_primera_posicion_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, beneficiario_raw="7919***** PERSONA FISICA")
        assert (
            excinfo.value.diag.constraint_name
            == "concesion_beneficiario_no_enmascarado"
        )
        conn.rollback()


@pytest.mark.db
class TestConcesionNifBeneficiarioNoEnmascarado:
    """Revisión, I4: la misma última línea, extendida a `nif_beneficiario`
    -- es una extracción nuestra del prefijo de `beneficiario_raw`, así que
    si el filtro de personas físicas fallase río arriba, el NIF "extraído"
    de una máscara sería la propia máscara."""

    def test_nif_enmascarado_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_concesion(conn, nif_beneficiario="***7919**")
        assert (
            excinfo.value.diag.constraint_name
            == "concesion_nif_beneficiario_no_enmascarado"
        )
        conn.rollback()

    def test_nif_null_se_acepta(self, conn):
        _insertar_concesion(conn, nif_beneficiario=None)
        conn.commit()
        assert _contar_concesiones(conn, 1) == 1

    def test_nif_normal_se_acepta(self, conn):
        _insertar_concesion(conn, nif_beneficiario="J44511038")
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


# --- `cuarentena` ------------------------------------------------------------

CUARENTENA_VALIDA = {
    "fuente": "bdns",
    "endpoint": "concesiones/busqueda",
    "ventana": "2026-09-03",
    "page_size": 200,
    "pagina": 0,
    "fetched_at": datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc),
    "posicion": 0,
    "id_origen": 7,
    "invariante": "instrumento_desconocido",
    "detalle": "el instrumento no empareja con ninguna fila de la taxonomía",
    "parcial": None,
    "parser_version": "l1-concesiones-v1",
    "resuelta_en": None,
}


def _insertar_cuarentena(conn, *, con_l0: bool = True, **overrides) -> None:
    """Inserta una fila de `cuarentena`.

    Desde la revisión (C2), `cuarentena` tiene una FK real contra
    `l0_paginas`: por defecto (`con_l0=True`) esta función provisiona antes,
    de forma idempotente, la página de L0 que le corresponde a las
    coordenadas de la fila -- así los tests que no están probando la FK en
    sí misma no tienen que preocuparse por ella. `con_l0=False` la salta,
    para los tests que sí quieren una fila sin página de L0 (comprobar que
    la FK rechaza) o cuyo valor a probar haría inválida la propia página de
    L0 de relleno (p.ej. `page_size=0`, que también rompería
    `l0_paginas_page_size_positivo`)."""
    fila = {**CUARENTENA_VALIDA, **overrides}
    if con_l0:
        _insertar_l0_pagina_si_falta(
            conn,
            fuente=fila["fuente"],
            endpoint=fila["endpoint"],
            ventana=fila["ventana"],
            page_size=fila["page_size"],
            pagina=fila["pagina"],
            fetched_at=fila["fetched_at"],
        )
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO cuarentena ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _contar_cuarentena(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cuarentena")
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestCuarentenaApuntaAUnaSolaPaginaDeL0:
    """Revisión, C2: las coordenadas de `cuarentena` tienen que resolver a
    UNA fila de L0, y antes de esta ronda no lo hacían -- faltaba
    `page_size`, que `0005` añadió al grano de `l0_paginas`. Ahora hay una
    FK real (`cuarentena_l0_paginas_fk`)."""

    def test_una_cuarentena_sin_pagina_de_l0_correspondiente_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
            _insertar_cuarentena(conn, con_l0=False)
        assert excinfo.value.diag.constraint_name == "cuarentena_l0_paginas_fk"
        conn.rollback()
        assert _contar_cuarentena(conn) == 0

    def test_una_cuarentena_con_su_pagina_de_l0_se_acepta(self, conn):
        _insertar_cuarentena(conn)
        conn.commit()
        assert _contar_cuarentena(conn) == 1

    def test_dos_paginas_l0_que_solo_difieren_en_page_size_no_se_confunden(self, conn):
        """El escenario medido en la revisión: dos páginas de L0 legítimas
        que sólo difieren en `page_size` antes empataban con la misma fila
        de cuarentena. Con `page_size` en el grano y en la FK, apuntar a
        `page_size=200` no confunde la fila con la de `page_size=10000`."""
        _insertar_l0_pagina(conn, page_size=200)
        _insertar_l0_pagina(conn, page_size=10000, content_hash="d" * 64)
        conn.commit()

        _insertar_cuarentena(conn, page_size=200, con_l0=False)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute(
                "SELECT l.page_size FROM l0_paginas l "
                "JOIN cuarentena c ON "
                "  c.fuente = l.fuente AND c.endpoint = l.endpoint AND "
                "  c.ventana = l.ventana AND c.page_size = l.page_size AND "
                "  c.pagina = l.pagina AND c.fetched_at = l.fetched_at"
            )
            filas = cur.fetchall()
        assert filas == [(200,)]


@pytest.mark.db
class TestCuarentenaVentanaEsIso:
    """`cuarentena_ventana_es_iso`, igual que `conteos_dia_ventana_es_iso`:
    confundir 'AAAA-MM-DD' con 'dd/mm/aaaa' escribiría una fila de
    cuarentena bajo una etiqueta que no empareja con ninguna página de L0."""

    @pytest.mark.parametrize("ventana", ["no soy una fecha", "03/09/2026", "", "2026-9-3"])
    def test_una_ventana_mal_formada_se_rechaza(self, conn, ventana):
        # con_l0=False: desde `0015` l0_paginas también exige una ventana
        # ISO (`l0_paginas_ventana_es_fecha_iso`), así que la página de
        # relleno fallaría antes del INSERT de cuarentena que se quiere aislar.
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, ventana=ventana, con_l0=False)
        assert excinfo.value.diag.constraint_name == "cuarentena_ventana_es_iso"
        conn.rollback()

    def test_una_ventana_iso_se_acepta(self, conn):
        _insertar_cuarentena(conn)
        conn.commit()
        assert _contar_cuarentena(conn) == 1


@pytest.mark.db
class TestCuarentenaNoNegativos:
    def test_pagina_negativa_se_rechaza(self, conn):
        # con_l0=False: l0_paginas también exige `pagina >= 0`
        # (`l0_paginas_pagina_no_negativa`), así que la provisión
        # automática de la página de relleno fallaría antes de llegar al
        # INSERT de cuarentena que este test quiere aislar.
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, pagina=-1, con_l0=False)
        assert excinfo.value.diag.constraint_name == "cuarentena_pagina_no_negativa"
        conn.rollback()

    def test_pagina_cero_se_acepta(self, conn):
        _insertar_cuarentena(conn, pagina=0)
        conn.commit()
        assert _contar_cuarentena(conn) == 1

    def test_posicion_negativa_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, posicion=-1)
        assert excinfo.value.diag.constraint_name == "cuarentena_posicion_no_negativa"
        conn.rollback()

    def test_posicion_cero_se_acepta(self, conn):
        _insertar_cuarentena(conn, posicion=0)
        conn.commit()
        assert _contar_cuarentena(conn) == 1


@pytest.mark.db
class TestCuarentenaPageSizePositiva:
    """Revisión, C2: mismo umbral que `l0_paginas_page_size_positivo`."""

    def test_page_size_cero_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, page_size=0, con_l0=False)
        assert excinfo.value.diag.constraint_name == "cuarentena_page_size_positivo"
        conn.rollback()

    def test_page_size_negativo_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, page_size=-1, con_l0=False)
        assert excinfo.value.diag.constraint_name == "cuarentena_page_size_positivo"
        conn.rollback()

    def test_page_size_positivo_se_acepta(self, conn):
        _insertar_cuarentena(conn, page_size=1)
        conn.commit()
        assert _contar_cuarentena(conn) == 1


@pytest.mark.db
class TestCuarentenaInvarianteValido:
    """`cuarentena_invariante_valido`: conjunto cerrado de CINCO valores tras
    la revisión (C3). Deliberadamente NO incluye `'persona_fisica'` --
    Global Constraint 1: una persona física no se pone en cuarentena, se
    lanza en crudo, porque una fila de cuarentena es persistencia y
    persistir a esa persona es exactamente lo que la restricción prohíbe."""

    @pytest.mark.parametrize(
        "invariante",
        [
            "instrumento_desconocido",
            "campo_obligatorio_ausente",
            "tipo_invalido",
            "fecha_invalida",
            "valor_fuera_de_rango",
        ],
    )
    def test_cada_invariante_del_conjunto_cerrado_se_acepta(self, conn, invariante):
        _insertar_cuarentena(conn, invariante=invariante)
        conn.commit()
        assert _contar_cuarentena(conn) == 1

    def test_un_invariante_fuera_del_conjunto_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, invariante="bogus")
        assert excinfo.value.diag.constraint_name == "cuarentena_invariante_valido"
        conn.rollback()

    def test_persona_fisica_no_es_un_invariante_valido(self, conn):
        """La persona física nunca llega aquí desde el parser (se lanza en
        crudo), pero el conjunto cerrado tiene que rechazarla estructuralmente
        también si algo la insertase por error: no es una opción disponible."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, invariante="persona_fisica")
        assert excinfo.value.diag.constraint_name == "cuarentena_invariante_valido"
        conn.rollback()

    def test_invariante_valido_acepta_exactamente_los_valores_del_conjunto_cerrado(
        self, conn
    ):
        """Revisión, m4: el nombre anterior de este test
        (`test_accion_valida_acepta_exactamente_los_cuatro_valores`) estaba
        copiado de `test_conteos.py` sin adaptarlo -- esta tabla no tiene
        ninguna columna `accion`, y el conjunto pasó de cuatro a cinco
        valores con C3. El recurso en sí (preguntarle a
        `pg_get_constraintdef` en vez de fiarse de que el comentario y el
        CHECK no diverjan) es el mismo que en `test_conteos.py`."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'cuarentena_invariante_valido'"
            )
            (definicion,) = cur.fetchone()
        assert set(re.findall(r"'([^']+)'", definicion)) == {
            "instrumento_desconocido",
            "campo_obligatorio_ausente",
            "tipo_invalido",
            "fecha_invalida",
            "valor_fuera_de_rango",
        }


@pytest.mark.db
class TestCuarentenaDetalleNoVacio:
    def test_detalle_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, detalle="")
        assert excinfo.value.diag.constraint_name == "cuarentena_detalle_no_vacio"
        conn.rollback()


@pytest.mark.db
class TestCuarentenaCamposDeTextoNoVacios:
    """Revisión, I1: `<> ''` en las columnas de texto NOT NULL de
    `cuarentena` que no tenían guarda (`ventana`, `invariante` y `detalle`
    ya quedan cubiertas por sus propios CHECK de forma/conjunto
    cerrado/vacío)."""

    @pytest.mark.parametrize(
        "columna,restriccion",
        [
            ("fuente", "cuarentena_fuente_no_vacio"),
            ("endpoint", "cuarentena_endpoint_no_vacio"),
            ("parser_version", "cuarentena_parser_version_no_vacio"),
        ],
    )
    def test_cadena_vacia_se_rechaza(self, conn, columna, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, **{columna: ""})
        assert excinfo.value.diag.constraint_name == restriccion
        conn.rollback()


@pytest.mark.db
class TestCuarentenaNoEnmascarada:
    """Revisión, I5: la restricción del propietario, también en
    `cuarentena` -- una fila de cuarentena ES persistencia, así que Global
    Constraint 1 se aplica igual que en `concesion`. Comprueba el patrón de
    enmascarado de BDNS (un `*` literal); no es una garantía completa de
    "esto no es una persona física" -- ver el comentario de la migración."""

    def test_detalle_con_asterisco_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(
                conn, detalle='no pude parsear "***7919** PERSONA SINTETICA 001"'
            )
        assert excinfo.value.diag.constraint_name == "cuarentena_detalle_no_enmascarado"
        conn.rollback()

    def test_detalle_sin_asterisco_se_acepta(self, conn):
        _insertar_cuarentena(conn, detalle="el instrumento no empareja tras normalizar")
        conn.commit()
        assert _contar_cuarentena(conn) == 1

    def test_parcial_con_beneficiario_enmascarado_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(
                conn,
                parcial='{"beneficiario": "***7919** PERSONA SINTETICA 001", "importe": 1000}',
            )
        assert excinfo.value.diag.constraint_name == "cuarentena_parcial_no_enmascarado"
        conn.rollback()

    def test_parcial_sin_asterisco_se_acepta(self, conn):
        _insertar_cuarentena(conn, parcial='{"instrumento": "texto libre sin emparejar"}')
        conn.commit()
        assert _contar_cuarentena(conn) == 1

    def test_parcial_null_se_acepta(self, conn):
        _insertar_cuarentena(conn, parcial=None)
        conn.commit()
        assert _contar_cuarentena(conn) == 1


@pytest.mark.db
class TestCuarentenaResueltaDespues:
    def test_resuelta_en_anterior_a_detectada_en_se_rechaza(self, conn):
        detectada = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        resuelta = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, detectada_en=detectada, resuelta_en=resuelta)
        assert excinfo.value.diag.constraint_name == "cuarentena_resuelta_despues"
        conn.rollback()

    def test_resuelta_en_null_se_acepta(self, conn):
        _insertar_cuarentena(conn, resuelta_en=None)
        conn.commit()
        assert _contar_cuarentena(conn) == 1

    def test_resuelta_en_igual_o_posterior_a_detectada_en_se_acepta(self, conn):
        detectada = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        resuelta = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        _insertar_cuarentena(conn, detectada_en=detectada, resuelta_en=resuelta)
        conn.commit()
        assert _contar_cuarentena(conn) == 1


@pytest.mark.db
class TestCuarentenaGrano:
    """`cuarentena_grano`: reproyectar la misma observación con el mismo
    parser no puede duplicar la fila; con un parser distinto sí, porque es
    una observación nueva sobre el mismo registro. Revisión, C2: `page_size`
    se añadió al grano."""

    def test_la_misma_observacion_con_el_mismo_parser_viola_el_grano(self, conn):
        _insertar_cuarentena(conn)
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_cuarentena(conn, detalle="otro detalle, misma observacion exacta")
        assert excinfo.value.diag.constraint_name == "cuarentena_grano"
        conn.rollback()
        assert _contar_cuarentena(conn) == 1

    def test_la_misma_observacion_con_otro_parser_anade_una_fila_nueva(self, conn):
        _insertar_cuarentena(conn, parser_version="l1-concesiones-v1")
        conn.commit()
        _insertar_cuarentena(conn, parser_version="l1-concesiones-v2")
        conn.commit()
        assert _contar_cuarentena(conn) == 2

    def test_el_mismo_pagina_fetched_at_con_otro_page_size_no_viola_el_grano(self, conn):
        """`page_size` es parte del grano: dos páginas de L0 que sólo
        difieren en `page_size` son observaciones DISTINTAS, así que sus
        filas de cuarentena tampoco deben chocar."""
        _insertar_l0_pagina(conn, page_size=200)
        _insertar_l0_pagina(conn, page_size=10000, content_hash="d" * 64)
        conn.commit()

        _insertar_cuarentena(conn, page_size=200, con_l0=False)
        conn.commit()
        _insertar_cuarentena(conn, page_size=10000, con_l0=False)
        conn.commit()
        assert _contar_cuarentena(conn) == 2


@pytest.mark.db
class TestCompletitudRestricciones:
    """El mismo recurso que `test_toda_restriccion_check_de_la_tabla_esta_
    clasificada` en `test_conteos.py`: preguntarle al catálogo de Postgres
    por las restricciones que tiene de verdad cada tabla, en vez de
    comparar dos listas escritas a mano que podrían envejecer juntas.

    Revisión, I3: la versión original filtraba por `contype = 'c'`, así que
    UNIQUE (`u`), FOREIGN KEY (`f`), PRIMARY KEY (`p`) y EXCLUDE (`x`)
    quedaban fuera de la red -- verificado en la revisión añadiendo una
    UNIQUE sin test y viendo la tanda seguir en verde. Se amplía a los
    cinco tipos: hoy cubre también `cuarentena_grano` (UNIQUE) y
    `cuarentena_l0_paginas_fk` (FOREIGN KEY), que antes no tenían ninguna
    red de completitud detrás, y las dos primary key (`concesion_pkey`,
    `cuarentena_pkey`).

    Re-revisión, R1: `pg_constraint` no es todo el catálogo -- un
    `CREATE UNIQUE INDEX` suelto (que no es una restricción de tabla, es
    solo un índice) no aparece ahí, así que seguía sin red incluso con los
    cinco tipos de arriba. Verificado en la re-revisión: un índice único
    nuevo sin test seguía pasando en verde. Se añade una segunda consulta,
    contra `pg_index`/`pg_class`, y se unen los dos conjuntos -- así
    `concesion_id_actual_idx` (el índice único parcial que sostiene "una
    sola versión vigente por `id`", la pieza central del versionado de
    esta tabla) queda por fin bajo la misma red que todo lo demás.

    Ronda 3, R2: `NOT NULL` no vive ni en `pg_constraint` ni en `pg_index`
    -- vive en `pg_attribute` (`attnotnull`) -- así que hasta ahora estaba
    ENTERO fuera de la red: 23 de las 30 columnas de `concesion` y 12 de
    las 15 de `cuarentena` son `NOT NULL`, y ninguna tenía nada que se
    rompiera si alguien la quitase. Verificado quitando el `NOT NULL` de
    `ayuda_supera_importe`: los 89 tests seguían en verde mientras se
    rompía en silencio lo que la línea 203 del fichero declara --"total
    respecto a NULL"--, porque una fila con `ayuda_equivalente=9999`,
    `importe=1000` y `ayuda_supera_importe=NULL` pasaría a aceptarse (la
    CHECK `ayuda_supera_importe = (ayuda_equivalente > importe)` evalúa a
    NULL, que en un CHECK CUENTA COMO ÉXITO -- no es lo mismo que una
    CHECK que evalúe a `false`). Se añaden `TestColumnasNotNull`, dos
    tests nuevos que consultan `pg_attribute` directamente y comparan
    contra la lista exacta de columnas `NOT NULL` de cada tabla."""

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

    def test_concesion_tiene_exactamente_las_restricciones_e_indices_esperados(
        self, conn
    ):
        assert self._restricciones_e_indices_de(conn, "concesion") == {
            "concesion_pkey",
            # El índice único parcial (R1): no es una restricción de tabla
            # (`pg_constraint` no lo ve), pero sí un índice sobre la tabla.
            "concesion_id_actual_idx",
            # El índice que sirve al paso de lápidas (unidad 6, O6-1). Aquí
            # es donde se fija su NOMBRE; que sirva de verdad al filtro por
            # ventana lo vigila `TestElIndiceQueSirveAlPasoDeLapidas`, y en
            # qué migración vive, `TestDondeViveElIndiceDeFechaConcesion`.
            "concesion_fecha_concesion_actual_idx",
            # `0018` (unidad P3): el GIN de expresión de la búsqueda de
            # texto, parcial sobre las vigentes. No restringe nada.
            "concesion_busqueda_idx",
            "concesion_hash_es_sha256_hex",
            "concesion_fila_hash_es_sha256_hex",
            "concesion_vigencia_coherente",
            "concesion_importes_no_negativos",
            "concesion_bandera_coherente",
            "concesion_id_persona_positivo",
            "concesion_cod_concesion_no_vacio",
            "concesion_beneficiario_no_vacio",
            "concesion_instrumento_raw_no_vacio",
            "concesion_numero_convocatoria_no_vacio",
            "concesion_convocatoria_no_vacio",
            "concesion_nivel1_no_vacio",
            "concesion_nivel2_no_vacio",
            "concesion_nivel3_no_vacio",
            "concesion_source_url_no_vacio",
            "concesion_parser_version_no_vacio",
            "concesion_nif_beneficiario_no_vacio",
            "concesion_nif_beneficiario_no_enmascarado",
            "concesion_beneficiario_no_enmascarado",
        }

    def test_cuarentena_tiene_exactamente_las_restricciones_e_indices_esperados(
        self, conn
    ):
        # cuarentena no tiene ningún índice suelto además de su PK (que ya
        # sale de pg_index igual que de pg_constraint, así que no añade
        # nada nuevo al conjunto) -- la unión no cambia nada aquí, pero el
        # método es el mismo para las dos tablas.
        assert self._restricciones_e_indices_de(conn, "cuarentena") == {
            "cuarentena_pkey",
            "cuarentena_ventana_es_iso",
            "cuarentena_pagina_no_negativa",
            "cuarentena_posicion_no_negativa",
            "cuarentena_page_size_positivo",
            "cuarentena_invariante_valido",
            "cuarentena_detalle_no_vacio",
            "cuarentena_fuente_no_vacio",
            "cuarentena_endpoint_no_vacio",
            "cuarentena_parser_version_no_vacio",
            "cuarentena_detalle_no_enmascarado",
            "cuarentena_parcial_no_enmascarado",
            "cuarentena_resuelta_despues",
            "cuarentena_grano",
            "cuarentena_l0_paginas_fk",
        }


@pytest.mark.db
class TestColumnasNotNull:
    """Re-revisión, ronda 3, R2: el cuarto agujero de la red de completitud
    de esta unidad, y el más grande. `NOT NULL` no es una restricción de
    tabla (`pg_constraint`) ni un índice (`pg_index`): vive en
    `pg_attribute`, como el atributo `attnotnull` de la columna. Ninguna de
    las dos consultas de `TestCompletitudRestricciones` lo ve, así que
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

    def _columnas_not_null_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = to_regclass(%s) AND attnum > 0 "
                "AND NOT attisdropped AND attnotnull",
                (tabla,),
            )
            return {fila[0] for fila in cur.fetchall()}

    def test_concesion_tiene_exactamente_las_columnas_not_null_esperadas(self, conn):
        assert self._columnas_not_null_de(conn, "concesion") == {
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
        # Las 7 nullable a propósito, para que quede dicho aquí también:
        # nif_beneficiario, descripcion_cooficial, nivel2, nivel3,
        # codigo_invente, url_br, valid_to. 24 + 7 = las 31 columnas de la
        # tabla desde `0017`.

    def test_cuarentena_tiene_exactamente_las_columnas_not_null_esperadas(self, conn):
        assert self._columnas_not_null_de(conn, "cuarentena") == {
            "id",
            "fuente",
            "endpoint",
            "ventana",
            "page_size",
            "pagina",
            "fetched_at",
            "posicion",
            "invariante",
            "detalle",
            "parser_version",
            "detectada_en",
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
#: es decir **el 0,085 % de la tabla por ventana**. Aquí se modela a escala:
#: 365 días de 140 filas = 51.100 filas, y una ventana es el **0,27 %**.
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
    `TestCompletitudRestricciones`, que es la red que existe para eso. Los
    dos juntos dicen "existe, se llama así, y sirve"; ninguno lo dice solo.

    **Los tres tests, y por qué hacen falta los tres.** Lo aprendió la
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
    condición acota el barrido o sólo lo filtra. Eso es lo que mira el
    tercer test, y por eso lo mira en `pg_index` y no en el texto del plan.
    """

    def test_el_plan_de_una_ventana_no_recorre_la_tabla_entera(self, conn):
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

    def test_el_plan_usa_fecha_concesion_como_condicion_de_indice(self, conn):
        dia = _poblar_un_anio_fabricado(conn)
        plan = _plan_de_lapidas(conn, dia)
        assert "Index Cond: (fecha_concesion = " in plan, (
            f"ningún nodo del plan filtra por `fecha_concesion` desde un "
            f"índice. Sin esta aserción, el test de arriba lo pasaría "
            f"cualquier plan que no sea un `Seq Scan` -- incluido uno que "
            f"entrara por `concesion_id_actual_idx` y filtrara la fecha "
            f"fila a fila, que es recorrer la tabla con otro nombre. "
            f"Plan:\n{plan}"
        )

    def test_la_fecha_es_la_primera_columna_de_clave_del_indice_que_se_usa(
        self, conn
    ):
        dia = _poblar_un_anio_fabricado(conn)
        plan = _plan_de_lapidas(conn, dia)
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


class TestDondeViveElIndiceDeFechaConcesion:
    """El índice se declara en `0007` y no en una migración posterior.

    **Esta es una propiedad distinta de la de arriba, y ninguna de las dos
    implica la otra**: un `0009` que creara el índice dejaría verde todo el
    test de comportamiento y aun así incumpliría la decisión O6-1 de la
    unidad 6. Lo que O6-1 decide no es *que* el índice exista, es *dónde*:
    `aplicar()` es lo primero que hace cada `_main` (`barrido.py`) y el
    checksum de una migración es el sha256 del fichero entero, comentarios
    incluidos (`db/migraciones.py`), así que **el primer comando de backfill
    congela `0007` para siempre**. Mientras no se haya aplicado a ninguna
    base, `0007` es editable y el índice se pliega dentro; después, ya no.

    Es una atadura de texto porque la propiedad es de texto: en qué fichero
    está escrito. Un test de comportamiento no puede verla -- las dos
    ubicaciones producen la misma base.
    """

    def test_el_unico_indice_sobre_fecha_concesion_lo_declara_0007(self):
        indices = indices_sobre("concesion", "fecha_concesion")
        assert indices, (
            "ninguna migración de `migraciones/` declara un índice sobre "
            "`concesion (fecha_concesion)`. Lo decidió O6-1 de la unidad 6, y "
            "la ventana para decidirlo se cierra en cuanto `0007` se aplique a "
            "una base: su checksum es el sha256 del fichero entero"
        )
        assert set(indices.values()) == {"0007_l1_concesiones.sql"}, (
            f"el índice sobre `concesion (fecha_concesion)` tiene que vivir "
            f"en `0007_l1_concesiones.sql`, que todavía es editable, y no en "
            f"una migración posterior (O6-1). Declarado en: {indices}"
        )
