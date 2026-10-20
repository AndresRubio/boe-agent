"""Cada CHECK de `0010` salta, y cada uno está clasificado."""

from __future__ import annotations

import shutil

import psycopg
import pytest

from boe_agent.db import contratos
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema
from tests.apoyo.base_demo import RELACIONES_DE_0039, VISTAS_DE_0038, aplicar_roles, dsn_de_rol
from tests.parseo.test_anuncios import CAMPOS_DE_L1

#: Las cinco columnas que `0013` añade a `contrato`, en el orden del ALTER.
COLUMNAS_DEL_COMPRADOR = (
    "nif_organo",
    "organo_raw",
    "nuts_organo",
    "departamento_codigo",
    "departamento_raw",
)

#: Las cuatro columnas que `0026` añade a `contrato` (S6b), en el orden del ALTER.
COLUMNAS_DEL_PROCEDIMIENTO = (
    "procedimiento_codigo",
    "procedimiento_raw",
    "tipo_contrato_codigo",
    "tipo_contrato_raw",
)

#: Las tres columnas que `0034` añade a `contrato` (A2+A3), en el orden del ALTER.
COLUMNAS_DE_A2_A3 = (
    "cpv_codigos",
    "cpv_raw",
    "es_pyme",
)

pytestmark = pytest.mark.db

HASH_OK = "b" * 64


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _fila(conn, **cambios):
    fila = {
        "documento_id": "BOE-B-2025-8960",
        "lote": None,
        "adjudicatario_raw": "Suministros Fabricados Uno, S.A.",
        "nif_adjudicatario": "A08435356",
        "importe_adjudicacion": "4526.60",
        "fila_hash": HASH_OK,
        "source_url": "https://www.boe.es/x",
        "parser_version": "anuncios_l1/2",
        # Las cinco columnas del comprador (`0013`): nadie las escribe
        # todavía desde Python -- esta tarea es sólo el esquema--, así que
        # el valor por defecto es `NULL`, igual que lo verían los 4 de 47
        # announcements sin bloque `Poder adjudicador`.
        "nif_organo": None,
        "organo_raw": None,
        "nuts_organo": None,
        "departamento_codigo": None,
        "departamento_raw": None,
        "procedimiento_codigo": None,
        "procedimiento_raw": None,
        "tipo_contrato_codigo": None,
        "tipo_contrato_raw": None,
        "cpv_codigos": None,
        "cpv_raw": None,
        "es_pyme": None,
    }
    fila.update(cambios)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO contrato (documento_id, lote, adjudicatario_raw,"
            " nif_adjudicatario, importe_adjudicacion,"
            " fila_hash, source_url, parser_version,"
            " nif_organo, organo_raw, nuts_organo, departamento_codigo,"
            " departamento_raw, procedimiento_codigo, procedimiento_raw,"
            " tipo_contrato_codigo, tipo_contrato_raw,"
            " cpv_codigos, cpv_raw, es_pyme) VALUES"
            " (%(documento_id)s, %(lote)s, %(adjudicatario_raw)s,"
            " %(nif_adjudicatario)s, %(importe_adjudicacion)s,"
            " %(fila_hash)s, %(source_url)s,"
            " %(parser_version)s, %(nif_organo)s, %(organo_raw)s,"
            " %(nuts_organo)s, %(departamento_codigo)s, %(departamento_raw)s,"
            " %(procedimiento_codigo)s, %(procedimiento_raw)s,"
            " %(tipo_contrato_codigo)s, %(tipo_contrato_raw)s,"
            " %(cpv_codigos)s::text[], %(cpv_raw)s, %(es_pyme)s)",
            fila,
        )


class TestLaFilaValidaEntra:
    """Control positivo: sin él, toda esta clase pasa porque nada entra."""

    def test_una_fila_sin_lote_entra(self, conn):
        _fila(conn)

    def test_una_fila_con_lote_entra(self, conn):
        _fila(conn, lote="001")


class TestLaTablaNoTieneColumnaParaLaPuja:
    """El mismo cierre que `TestL1NoLlevaNadaDeLaPuja`, un nivel más abajo.

    Hace falta aquí además de en el parser porque una columna puede entrar en
    la tabla sin pasar por `Contrato`: una migración posterior que la añada
    *«por si acaso»* dejaría verde el test del parser. La decisión 16
    (`specs/storage/00-decisions.md`) descarta `valor_oferta_mayor_coste`,
    `valor_oferta_menor_coste`, `numero_ofertas_recibidas` y
    `numero_ofertas_pymes`; el propietario la reafirmó el 2026-09-17.
    """

    def _columnas(self, conn, tabla: str) -> list[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = %s ORDER BY ordinal_position",
                (tabla,),
            )
            return [f[0] for f in cur.fetchall()]

    def test_el_conjunto_de_columnas_esta_cerrado(self, conn):
        # El ORDEN físico de la tabla no puede ser el de `CAMPOS_DE_L1`:
        # `0013` y `0026` añaden columnas con `ALTER TABLE ... ADD COLUMN`, y
        # Postgres siempre añade al final, aunque `Contrato._fields` las
        # intercale antes de `fila_hash`. Aun así el orden se DERIVA de la
        # única fuente y no se copia: los campos originales en el orden de
        # `CAMPOS_DE_L1`, las columnas de auditoría, los cinco del comprador
        # en el orden de `0013` y los cuatro del procedimiento en el de `0026`.
        # *2026-09-25, S6b:* la tabla crece en exactamente esos cuatro.
        # *2026-10-16, A2+A3:* y en exactamente tres más, en el orden de `0034`:
        # el CPV (lo que se compró) y `es_pyme` (el ganador), ninguno de la puja.
        auditoria = ["valid_from", "valid_to", "ingested_at", "source_url", "parser_version"]
        anadidas = COLUMNAS_DEL_COMPRADOR + COLUMNAS_DEL_PROCEDIMIENTO + COLUMNAS_DE_A2_A3
        originales = [c for c in CAMPOS_DE_L1 if c not in anadidas]
        assert set(anadidas) <= set(CAMPOS_DE_L1)
        assert self._columnas(conn, "contrato") == [
            "version_id",
            *originales,
            *auditoria,
            *COLUMNAS_DEL_COMPRADOR,
            *COLUMNAS_DEL_PROCEDIMIENTO,
            *COLUMNAS_DE_A2_A3,
        ]

    def test_la_cuarentena_tampoco_tiene_columna_para_la_puja(self, conn):
        """La hermana por la que se colaría lo que las otras dos cierran.

        `contrato` y `Contrato` están cerrados; `contrato_cuarentena` no lo
        estaba, así que una migración podía añadirle `ofertas_recibidas` con
        los dos tests en verde. Queda dicho también que `parcial` es `jsonb`
        libre: lo que va ahí son RECUENTOS de lo que no se entendió
        (`{"adjudicatarios": n, "importes": n}`), nunca valores de oferta --
        eso no lo puede fijar una lista de columnas, y por eso se dice aquí."""
        assert self._columnas(conn, "contrato_cuarentena") == [
            "id",
            "fuente",
            "endpoint",
            "ventana",
            "documento_id",
            "fetched_at",
            "invariante",
            "detalle",
            "parcial",
            "parser_version",
            "detectada_en",
            "resuelta_en",
        ]


class TestCadaCheckSalta:
    @pytest.mark.parametrize(
        "cambios, restriccion",
        [
            ({"fila_hash": "corto"}, "contrato_fila_hash_es_sha256_hex"),
            # El cero ya no está aquí: `0028` (S9b) lo admite, porque es lo
            # que el BOE publica; lo prueba `test_importe_cero_esquema.py`.
            ({"importe_adjudicacion": "-1"}, "contrato_importe_no_negativo"),
            ({"documento_id": "BDNS-1"}, "contrato_documento_es_un_anuncio"),
            ({"lote": "uno"}, "contrato_lote_es_numerico"),
            ({"adjudicatario_raw": ""}, "contrato_adjudicatario_no_vacio"),
        ],
    )
    def test_la_restriccion_nombrada_es_la_que_salta(self, conn, cambios, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == restriccion


class TestElImporteEsUnNumeroYNoSoloPositivo:
    """`> 0` no dice "es un número", y `numeric` tiene dos valores que no lo son.

    PostgreSQL admite `'NaN'` e `'Infinity'` en una columna `numeric`, y en el
    orden de `numeric` NaN compara como **mayor** que cualquier finito: un
    `importe_adjudicacion > 0` desnudo los deja pasar a los dos. Es la misma
    corrección que la revisión C1 le hizo a `concesion_importes_no_negativos`
    en `0007`, y aquí pesa más porque un contrato tiene una sola columna de
    dinero.

    Por qué importa: sin la guarda, una sola fila NaN convierte en NaN todo
    `sum()` sobre la tabla sin que nada se queje.
    """

    @pytest.mark.parametrize("valor", ["NaN", "Infinity"])
    def test_ni_nan_ni_infinito_entran(self, conn, valor):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, importe_adjudicacion=valor)
        assert exc.value.diag.constraint_name == "contrato_importe_no_negativo"


def _anclar(
    conn,
    *,
    documento_id: str = "BOE-B-2025-8960",
    ventana: str = "2025-01-02",
    fuente: str = "boe",
    endpoint: str = "anuncio",
    fetched_at: str = "1999-01-01",
) -> str:
    """El documento de L0 del que cuelga una cuarentena. Devuelve `fetched_at`."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documentos (fuente, endpoint, ventana,"
            " documento_id, fetched_at, contenido, content_hash, source_url,"
            " parser_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (fuente, endpoint, ventana, documento_id, fetched_at,
             "<x/>", "a" * 64, "https://www.boe.es/x", "boe_l0/1"),
        )
    return fetched_at


def _cuarentena(conn, **cambios):
    fila = {
        "fuente": "boe",
        "endpoint": "anuncio",
        "ventana": "2025-01-02",
        "documento_id": "BOE-B-2025-8960",
        "fetched_at": "1999-01-01",
        "invariante": "xml_ilegible",
        "detalle": "no se entiende",
        "parser_version": "anuncios_l1/2",
    }
    fila.update(cambios)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO contrato_cuarentena (fuente, endpoint, ventana,"
            " documento_id, fetched_at, invariante, detalle, parser_version)"
            " VALUES (%(fuente)s, %(endpoint)s, %(ventana)s, %(documento_id)s,"
            " %(fetched_at)s, %(invariante)s, %(detalle)s, %(parser_version)s)",
            fila,
        )


class TestLasColumnasDelComprador:
    """Las cinco columnas nullables que `0013` añade a `contrato`
    (diseño §3.1): ninguna la escribe todavía ningún módulo Python --
    esta tarea es sólo el esquema--, así que los INSERT son crudos.

    Cada `_no_vacio` sigue la misma regla I1 de `0007`: `NULL` significa
    "la fuente no publicó esto" y es legítimo -- `_fila` deja las cinco a
    `NULL`, así que cada INSERT de este fichero lo prueba --; `''` no
    significa nada.
    """

    @pytest.mark.parametrize(
        "columna, restriccion",
        [
            ("nif_organo", "contrato_nif_organo_no_vacio"),
            ("organo_raw", "contrato_organo_raw_no_vacio"),
            ("nuts_organo", "contrato_nuts_organo_no_vacio"),
            ("departamento_codigo", "contrato_departamento_codigo_no_vacio"),
            ("departamento_raw", "contrato_departamento_raw_no_vacio"),
        ],
    )
    def test_la_columna_vacia_se_rechaza_por_nombre(self, conn, columna, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **{columna: ""})
        assert exc.value.diag.constraint_name == restriccion


class TestLasColumnasDelProcedimiento:
    """Las cuatro columnas nullables que `0026` añade (S6b). La regla I1 de
    `0007` en la forma de `0013`: `NULL` es "la fuente no lo publicó" (y
    `_fila` las deja a `NULL`, como las del comprador), `''` no significa
    nada. Y ninguna CHECK sobre qué códigos existen (decisión 4 del dueño):
    el vocabulario no se conoce todavía."""

    @pytest.mark.parametrize("columna", COLUMNAS_DEL_PROCEDIMIENTO)
    def test_la_columna_vacia_se_rechaza_por_nombre(self, conn, columna):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **{columna: ""})
        assert exc.value.diag.constraint_name == f"contrato_{columna}_no_vacio"

    def test_un_codigo_que_nadie_ha_visto_entra(self, conn):
        # Un día, dos códigos y el vacío: cerrar el conjunto en un fichero que se
        # congela sería la apuesta que `0013` (c) ya rechazó.
        _fila(
            conn,
            procedimiento_codigo="99", procedimiento_raw="Un procedimiento nuevo",
            tipo_contrato_codigo="99", tipo_contrato_raw="Un tipo nuevo",
        )


class TestLasColumnasDelCpvYDeLaPyme:
    """Las tres columnas nullables que `0034` añade (A2+A3). `_fila` las deja a
    `NULL`, así que cada INSERT de este fichero prueba que `NULL` es legítimo:
    "el anuncio no lo dice", o una fila escrita antes de `anuncios_l1/7`."""

    @pytest.mark.parametrize(
        "cambios, restriccion",
        [
            # La regla I1 de `0007` en la forma de `0013`.
            ({"cpv_raw": ""}, "contrato_cpv_raw_no_vacio"),
            # Una lista vacía de códigos no dice nada: el parser da `None`.
            ({"cpv_codigos": []}, "contrato_cpv_codigos_no_vacio"),
            # `true` o `NULL`, nunca `false`: la fuente no publica un no
            # (decisión del dueño, 2026-10-16; diseño DA3-1).
            ({"es_pyme": False}, "contrato_es_pyme_solo_si"),
        ],
    )
    def test_la_restriccion_nombrada_es_la_que_salta(self, conn, cambios, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == restriccion

    def test_una_fila_con_las_tres_entra_tal_cual(self, conn):
        _fila(
            conn,
            cpv_codigos=["45000000", "71000000", "45000000"],
            cpv_raw="45000000 Obras\n71000000 Arquitectura\n45000000 Obras",
            es_pyme=True,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT cpv_codigos, cpv_raw, es_pyme FROM contrato")
            assert cur.fetchall() == [(
                ["45000000", "71000000", "45000000"],
                "45000000 Obras\n71000000 Arquitectura\n45000000 Obras",
                True,
            )]

    def test_un_codigo_que_nadie_ha_visto_entra(self, conn):
        # Ninguna CHECK sobre qué códigos existen ni sobre su forma (DA2-2,
        # como `0026` (c)): dos meses no enseñan el vocabulario.
        _fila(conn, cpv_codigos=["99999999", "no es un código"], cpv_raw="99999999 Nuevo")


#: Las tres vistas de `0035` (A5), que una base anterior no tiene.
VISTAS_DE_0035 = (
    "v_metrica_concentracion_organo_top3",
    "v_metrica_dependencia_adjudicatario",
    "v_metrica_pares_organo_adjudicatario",
)


class TestElChatNoVeLoQueAnade0034:
    """DA-4: `0034` sólo toca `contrato`, y el texto del esquema que lee el
    chat (`pregunta/esquema.texto_del_esquema`, del que sale la huella del
    prompt, `instrucciones.HUELLA`) es el mismo antes y después. Sin esto, añadir el
    CPV o `es_pyme` a `v_adjudicacion` "de paso" cambiaría la huella y el
    modelo horneado dejaría de servir; eso va con el re-horneado de C8, que
    es del dueño (A2b/A3b).

    Antes es una base con las migraciones anteriores a `0034`; después, la
    misma base con `0034` aplicada y los roles de la demo vueltos a correr,
    como se haría al desplegar. Ninguna de las dos tiene `0035`, así que los
    roles van sin los `GRANT` de sus tres vistas (A5, `base_demo.roles_sin`),
    ni `0038`, así que tampoco el de la suya (A6), ni `0039` (A2b+A3b)."""

    def _texto_del_chat(self, conexion_bd, dsn_contenedor) -> str:
        aplicar_roles(conexion_bd, sin=VISTAS_DE_0035 + VISTAS_DE_0038 + RELACIONES_DE_0039)
        conn = conectar(
            dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT)
        )
        try:
            return esquema.texto_del_esquema(conn)
        finally:
            conn.close()

    def test_el_texto_del_esquema_del_chat_no_cambia(self, conexion_bd, dsn_contenedor, tmp_path):
        antes_de_0034 = tmp_path / "migraciones"
        antes_de_0034.mkdir()
        for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
            if fichero.name < "0034":
                shutil.copy(fichero, antes_de_0034 / fichero.name)
        aplicar(conexion_bd, antes_de_0034)
        conexion_bd.commit()
        antes = self._texto_del_chat(conexion_bd, dsn_contenedor)

        shutil.copy(DIRECTORIO_POR_DEFECTO / "0034_cpv_pyme.sql", antes_de_0034)
        assert aplicar(conexion_bd, antes_de_0034) == ["0034_cpv_pyme"]
        conexion_bd.commit()
        despues = self._texto_del_chat(conexion_bd, dsn_contenedor)

        assert despues == antes
        assert "cpv" not in despues and "es_pyme" not in despues


class TestUnaVersionNoTerminaAntesDeEmpezar:
    """`contrato_vigencia_coherente`, copiada de `0007`.

    `valid_from`/`valid_to` los pone este código con `now()`, así que un
    intervalo invertido es un bug nuestro, no una anomalía del BOE. El
    control positivo (una versión cerrada en orden convive con una viva) es
    `TestUnSoloContratoVigentePorLoteYAdjudicatario::test_pero_una_cerrada_y_una_viva_conviven`.
    """

    def test_valid_to_anterior_a_valid_from_se_rechaza(self, conn):
        with conn.cursor() as cur, pytest.raises(psycopg.errors.CheckViolation) as exc:
            cur.execute(
                "INSERT INTO contrato (documento_id, adjudicatario_raw,"
                " importe_adjudicacion, fila_hash, source_url, parser_version,"
                " valid_from, valid_to) VALUES ('BOE-B-2025-1', 'X, S.L.', 1,"
                " %s, 'u', 'p', '2026-01-01', '2020-01-01')",
                ("a" * 64,),
            )
        assert exc.value.diag.constraint_name == "contrato_vigencia_coherente"


class TestNingunaColumnaDeTextoGuardaLaCadenaVacia:
    """La regla I1 de `0007` --"un valor vacío no es un dato"-- en las tres
    columnas de `contrato` que no la tenían.

    `nif_adjudicatario` es el caso con matiz: `NULL` es legítimo (el BOE
    publica anuncios sin NIF) y `''` no lo es. Y la CHECK **no** prohíbe el
    asterisco, que sigue siendo legal aquí: `<> ''` no es `NOT LIKE '%*%'`.
    """

    @pytest.mark.parametrize(
        "cambios, restriccion",
        [
            ({"nif_adjudicatario": ""}, "contrato_nif_adjudicatario_no_vacio"),
            ({"source_url": ""}, "contrato_source_url_no_vacio"),
            ({"parser_version": ""}, "contrato_parser_version_no_vacio"),
        ],
    )
    def test_la_restriccion_nombrada_es_la_que_salta(self, conn, cambios, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == restriccion

    def test_pero_un_nif_ausente_de_verdad_sigue_entrando(self, conn):
        _fila(conn, nif_adjudicatario=None)

    def test_y_el_nif_enmascarado_sigue_entrando(self, conn):
        # **La divergencia con BDNS.** `0007` prohíbe el `*` en cuatro
        # columnas porque allí una máscara significa persona física y el
        # proyecto no las persiste. Aquí el BOE conserva a todos sus
        # adjudicatarios por decisión del propietario, y **4 de 30** NIF
        # medidos vienen enmascarados. Una CHECK como la de `0007` habría
        # rechazado el 13% de las filas válidas.
        _fila(conn, nif_adjudicatario="****6603*")


class TestLaCuarentenaCuelgaDeUnDocumentoQueExiste:
    """`contrato_cuarentena_l0_documentos_fk`, la revisión C2 de `0007`.

    El encabezado de `0010` promete que una cuarentena se puede reprocesar
    *«desde los bytes exactos que la produjeron, sin red»*. Hasta esta FK era
    sólo una promesa: una fila con la `ventana` o el `fetched_at` mal escritos
    era un puntero colgante y los bytes se volvían irrecuperables.
    """

    def test_sin_fila_en_l0_la_cuarentena_no_entra(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as exc:
            _cuarentena(conn, documento_id="NO-EXISTE-EN-L0")
        assert (
            exc.value.diag.constraint_name == "contrato_cuarentena_l0_documentos_fk"
        )

    def test_con_su_documento_en_l0_entra(self, conn):
        _anclar(conn)
        _cuarentena(conn)

    def test_las_cinco_coordenadas_cuentan_no_solo_el_documento(self, conn):
        """Anclar el documento en OTRA ventana no vale: la FK es sobre las
        cinco columnas, que es lo que hace del par un puntero y no un nombre."""
        _anclar(conn, ventana="2025-01-02")
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _cuarentena(conn, ventana="2025-01-03")


class TestReproyectarNoDuplicaLaCuarentena:
    """`contrato_cuarentena_grano`, y es lo que sostiene las guardas de la D9-6.

    Las tasas de cuarentena por día y acumulada del rango se cuentan sobre
    esta tabla y **detienen el barrido**. Reproyectar es lo barato (22 minutos
    recoger un mes, 7 segundos proyectarlo) y por tanto lo frecuente, así que
    sin este UNIQUE cada replay infla el numerador y la guarda acaba
    disparándose contra sus propias repeticiones.
    """

    def test_el_mismo_parser_sobre_la_misma_observacion_no_duplica(self, conn):
        _anclar(conn)
        _cuarentena(conn)
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _cuarentena(conn)
        assert exc.value.diag.constraint_name == "contrato_cuarentena_grano"

    def test_pero_OTRO_parser_si_anade_una_fila(self, conn):
        """Saber que la versión 3 también lo rechazó --o que dejó de
        rechazarlo-- es información que este libro existe para conservar. Es
        la mitad del grano que un `UNIQUE` sin `parser_version` perdería."""
        _anclar(conn)
        _cuarentena(conn, parser_version="anuncios_l1/2")
        _cuarentena(conn, parser_version="anuncios_l1/3")
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato_cuarentena")
            assert cur.fetchone()[0] == 2


class TestLaCuarentenaTambienExigeQueSusTextosDiganAlgo:
    @pytest.mark.parametrize(
        "cambios, restriccion",
        [
            ({"fuente": ""}, "contrato_cuarentena_fuente_no_vacio"),
            ({"endpoint": ""}, "contrato_cuarentena_endpoint_no_vacio"),
            ({"detalle": ""}, "contrato_cuarentena_detalle_no_vacio"),
            ({"parser_version": ""},
             "contrato_cuarentena_parser_version_no_vacio"),
        ],
    )
    def test_la_restriccion_nombrada_es_la_que_salta(self, conn, cambios, restriccion):
        # Las CHECK se evalúan antes que la FK, así que no hace falta anclar:
        # la fila muere en la CHECK y el nombre que sale es el suyo.
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _cuarentena(conn, **cambios)
        assert exc.value.diag.constraint_name == restriccion

    def test_no_se_resuelve_algo_antes_de_detectarlo(self, conn):
        _anclar(conn)
        with conn.cursor() as cur, pytest.raises(psycopg.errors.CheckViolation) as exc:
            cur.execute(
                "INSERT INTO contrato_cuarentena (fuente, endpoint, ventana,"
                " documento_id, fetched_at, invariante, detalle,"
                " parser_version, detectada_en, resuelta_en) VALUES"
                " ('boe', 'anuncio', '2025-01-02', 'BOE-B-2025-8960',"
                " '1999-01-01', 'xml_ilegible', 'x', 'p', '2026-01-01',"
                " '2020-01-01')"
            )
        assert (
            exc.value.diag.constraint_name == "contrato_cuarentena_resuelta_despues"
        )


class TestUnSoloContratoVigentePorLoteYAdjudicatario:
    """`contrato_vigente_unico`. `0010` lo declaró por `(documento_id, lote)`;
    `0029` (S9c) le añade la clave del adjudicatario, porque un lote puede
    tener varios. Aquí las filas llevan siempre el mismo adjudicatario, así
    que lo que se prueba es lo que no cambió; lo nuevo lo prueba
    `test_varios_adjudicatarios_esquema.py`."""

    def test_dos_filas_vivas_del_mismo_lote_y_adjudicatario_se_rechazan(self, conn):
        _fila(conn)
        with pytest.raises(psycopg.errors.UniqueViolation):
            _fila(conn)

    def test_pero_una_cerrada_y_una_viva_conviven(self, conn):
        _fila(conn)
        with conn.cursor() as cur:
            cur.execute("UPDATE contrato SET valid_to = now()")
        _fila(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == 2

    def test_lotes_distintos_del_mismo_documento_conviven(self, conn):
        _fila(conn, lote="1")
        _fila(conn, lote="2")
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 2


class TestLasRestriccionesEstanClasificadas:
    def test_ninguna_queda_sin_clasificar(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c JOIN pg_class t"
                " ON t.oid = c.conrelid WHERE t.relname = 'contrato'"
                " AND c.contype = 'c'"
            )
            en_la_base = {f[0] for f in cur.fetchall()}
        clasificadas = contratos._CHECKS_DE_LA_FUENTE | contratos._CHECKS_DE_ESTE_CODIGO
        assert en_la_base == clasificadas

    def test_las_dos_familias_son_disjuntas(self):
        assert not (contratos._CHECKS_DE_LA_FUENTE & contratos._CHECKS_DE_ESTE_CODIGO)


class TestNoHayCheckDeMascara:
    def test_ninguna_restriccion_prohibe_el_asterisco(self, conn):
        """Lo contrario de `0007`, y dicho como test y no sólo como comentario.

        Si alguien copiase la CHECK de `concesion` a esta tabla "por
        coherencia", rechazaría las 4 de 30 filas cuyo NIF el BOE enmascara.
        """
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = 'contrato' AND c.contype = 'c'"
            )
            definiciones = [f[0] for f in cur.fetchall()]
        con_mascara = [d for d in definiciones if "*" in d and "LIKE" in d.upper()]
        assert con_mascara == [], con_mascara
