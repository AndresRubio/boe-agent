"""Tests del almacén versionado de L1 (`boe_agent.db.concesiones_versionadas`).

Todos llevan `@pytest.mark.db`: lo que se prueba son semánticas de versión
sobre una Postgres real (qué cierra una versión, qué abre otra y qué no
escribe nada). El espejo del esquema va en
`test_concesiones_versionadas_espejo.py` y la cuarentena en
`test_cuarentena.py`.

Las `Concesion` salen del parser real sobre la fixture real
(`tests/apoyo/almacen_l1.py`), no de diccionarios escritos a mano: los dos
hashes que sostienen la detección de cambios tienen que ser los que el parser
produce de verdad."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from boe_agent.db import concesiones_versionadas, paginas_redactadas
from boe_agent.db.concesiones_versionadas import (
    MINIMO_PARA_JUZGAR_MERMA,
    UMBRAL_MERMA,
    DiaAjenoIlegible,
    IdRepetido,
    LoteVacio,
    ProcedenciaL0,
    VentanaAjena,
    VentanaMenguada,
    guardar_concesiones,
    vigentes,
)
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.parseo.concesiones import PARSER_VERSION, Concesion, PersonaFisicaEnL1

from tests.apoyo.almacen_l1 import (
    INSTANTE_L0,
    ORG_CON_ASTERISCO,
    OTRA_VENTANA,
    PERSONA_ENMASCARADA,
    REPARTO_CERO,
    SOURCE_URL,
    VENTANA,
    Recolector,
    filas_de_concesion,
    guardar,
    organizaciones,
    rehashear_fila,
    reparto_esperado,
    version_por_id,
)
from tests.apoyo.concesiones import parsear_todos
from tests.apoyo.espia_sql import EspiaSQL


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


# --- los cinco estados -------------------------------------------------------


@pytest.mark.db
class TestLosCincoEstados:
    """`nueva`, `sin_cambios`, `corregida`, `reparseada`, `lapida`: uno a
    uno, y ninguno confundido con otro. El `sin_cambios` puro lo ata
    `TestCeroSQLEnElCaminoSinCambios::test_reguardar_lo_mismo_no_emite_ninguna_escritura`,
    que comprueba el mismo reparto y además que no se escribe nada."""

    def test_nueva_inserta_una_version_vigente_por_registro(self, conn):
        concesiones = parsear_todos(organizaciones(5))

        reparto = guardar(conn, concesiones)
        conn.commit()

        assert reparto == reparto_esperado(nuevas=5)
        filas = filas_de_concesion(conn)
        assert len(filas) == 5
        assert all(f["valid_to"] is None for f in filas)
        assert all(f["parser_version"] == PARSER_VERSION for f in filas)

    def test_un_crudo_distinto_es_corregida(self, conn):
        registros = organizaciones(5)
        guardar(conn, parsear_todos(registros))
        conn.commit()

        corregidos = organizaciones(5)
        corregidos[2]["importe"] = 999999.99
        corregidos[2]["ayudaEquivalente"] = 999999.99
        reparto = guardar(conn, parsear_todos(corregidos))
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=4, corregidas=1)

    def test_un_campo_crudo_que_el_parser_ignora_tambien_es_corregida(self, conn):
        """El caso que sólo `content_hash` puede ver: la fuente empieza a
        publicar un campo que este parser todavía no lee (`finalidad` es el
        candidato real -- ver el apartado (a) del brief). Los valores
        normalizados no se mueven, así que `fila_hash` coincide; el crudo sí
        se movió, y esa versión nueva es la única constancia que quedará de
        que BDNS cambió el registro."""
        registros = organizaciones(3)
        guardar(conn, parsear_todos(registros))
        conn.commit()

        con_campo_nuevo = organizaciones(3)
        con_campo_nuevo[1]["finalidad"] = 17
        concesiones = parsear_todos(con_campo_nuevo)
        antes = parsear_todos(organizaciones(3))
        assert concesiones[1].fila_hash == antes[1].fila_hash
        assert concesiones[1].content_hash != antes[1].content_hash

        reparto = guardar(conn, concesiones)
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=2, corregidas=1)

    def test_el_mismo_crudo_con_otro_fila_hash_es_reparseada(self, conn):
        concesiones = parsear_todos(organizaciones(5))
        guardar(conn, concesiones)
        conn.commit()

        reparseadas = list(parsear_todos(organizaciones(5)))
        reparseadas[3] = rehashear_fila(
            reparseadas[3]._replace(nivel1="MINISTERIO RENOMBRADO POR EL PARSER")
        )
        assert reparseadas[3].content_hash == concesiones[3].content_hash
        assert reparseadas[3].fila_hash != concesiones[3].fila_hash

        reparto = guardar(conn, reparseadas)
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=4, reparseadas=1)

    def test_un_registro_que_ya_no_viene_queda_con_lapida(self, conn):
        registros = organizaciones(5)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        desaparecido = registros[4]["id"]

        reparto = guardar(conn, parsear_todos(organizaciones(4)))
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=4, lapidas=1)
        (fila,) = filas_de_concesion(conn, desaparecido)
        assert fila["valid_to"] is not None
        assert {c["id"] for c in vigentes(conn, ventana=VENTANA)} == {
            r["id"] for r in organizaciones(4)
        }


@pytest.mark.db
class TestReparseadaNoSeConfundeConCorregida:
    """La decisión portante de la unidad: son dos estados distintos a
    propósito. Mezclarlos haría que el historial de versiones no pudiera
    distinguir una corrección de la administración de un arreglo nuestro, y
    ese historial es justo lo que este proyecto acumula y la fuente no
    ofrece.

    Que el reparto diga `reparseada` o `corregida` lo atan las dos celdas de
    `TestLosCincoEstados` (`test_el_mismo_crudo_con_otro_fila_hash_es_reparseada`
    y `test_un_crudo_distinto_es_corregida`); aquí queda lo que el reparto no
    ve.

    **Mutación obligatoria**: quitar `fila_hash` de la comparación de
    vigencia. Sin él, el primer test de esta clase deja una sola versión y
    se pone rojo."""

    def test_los_dos_caminos_dejan_dos_versiones_del_mismo_id(self, conn):
        """Que se distingan en el reparto no basta: los dos tienen que
        cerrar la versión vigente y abrir una nueva, que es lo que el
        historial conserva."""
        concesiones = parsear_todos(organizaciones(1))
        guardar(conn, concesiones)
        conn.commit()

        guardar(conn, [rehashear_fila(concesiones[0]._replace(nivel2="X"))])
        conn.commit()

        filas = filas_de_concesion(conn, concesiones[0].id)
        assert len(filas) == 2
        assert filas[0]["valid_to"] is not None
        assert filas[1]["valid_to"] is None

    def test_el_rehasheo_de_los_tests_reproduce_el_del_parser(self):
        """Sin esto, `rehashear_fila` podría estar calculando otra cosa y
        los tests de `reparseada` pasarían igual: la propiedad que
        comprueban ("el parser produce ahora un hash distinto") no se
        estaría ejercitando con el hash del parser."""
        for concesion in parsear_todos(organizaciones(20)):
            assert rehashear_fila(concesion).fila_hash == concesion.fila_hash


class TestElPlanDeEscritura:
    """`_planificar` es la decisión sin la ejecución: recibe las
    escribibles y lo vigente por id, y devuelve qué se escribe, con qué
    estado y qué versión cierra. No abre ninguna conexión, así que los
    cuatro desenlaces se pueden afirmar sin Postgres -- y cada una de las
    cuatro claves de `_ESTADO_POR_HASHES` tiene aquí su test con su estado
    exacto: una combinación que faltara sería un `KeyError` en el suyo, y
    un valor equivocado, una aserción en rojo.

    **Mutación obligatoria**: la misma que la clase de arriba -- poner
    `(True, False)` a `sin_cambios` en la tabla -- y además la que sólo
    esta clase ve: `(False, False)` a `reparseada`."""

    VERSION_ID = 4242

    def _vigente(self, concesion: Concesion, **cambios) -> dict:
        vigente = {"content_hash": concesion.content_hash, "fila_hash": concesion.fila_hash}
        vigente.update(cambios)
        return {
            concesion.id: concesiones_versionadas._Vigente(
                self.VERSION_ID,
                vigente["content_hash"],
                vigente["fila_hash"],
                concesion.fecha_concesion,
            )
        }

    def test_sin_version_vigente_es_nueva_y_no_cierra_nada(self):
        (concesion,) = parsear_todos(organizaciones(1))
        plan, sin_cambios = concesiones_versionadas._planificar([concesion], {})
        assert sin_cambios == 0
        (entrada,) = plan
        assert entrada.concesion is concesion
        assert entrada.cierra is None
        assert entrada.estado == concesiones_versionadas.ESTADO_NUEVA

    def test_los_dos_hashes_iguales_no_entra_en_el_plan(self):
        (concesion,) = parsear_todos(organizaciones(1))
        plan, sin_cambios = concesiones_versionadas._planificar(
            [concesion], self._vigente(concesion)
        )
        assert plan == []
        assert sin_cambios == 1

    def test_el_crudo_distinto_es_corregida_y_cierra_la_vigente(self):
        (concesion,) = parsear_todos(organizaciones(1))
        plan, sin_cambios = concesiones_versionadas._planificar(
            [concesion], self._vigente(concesion, content_hash="otro crudo")
        )
        assert sin_cambios == 0
        (entrada,) = plan
        assert entrada.cierra == self.VERSION_ID
        assert entrada.estado == concesiones_versionadas.ESTADO_CORREGIDA

    def test_el_mismo_crudo_con_otro_fila_hash_es_reparseada(self):
        (concesion,) = parsear_todos(organizaciones(1))
        plan, _ = concesiones_versionadas._planificar(
            [concesion], self._vigente(concesion, fila_hash="otro parser")
        )
        (entrada,) = plan
        assert entrada.cierra == self.VERSION_ID
        assert entrada.estado == concesiones_versionadas.ESTADO_REPARSEADA

    def test_cuando_se_mueven_los_dos_hashes_manda_corregida(self):
        """La afirmación más fuerte: decir `reparseada` de un registro que
        la fuente también corrigió escondería la corrección detrás de un
        arreglo nuestro."""
        (concesion,) = parsear_todos(organizaciones(1))
        plan, _ = concesiones_versionadas._planificar(
            [concesion],
            self._vigente(concesion, content_hash="otro crudo", fila_hash="otro parser"),
        )
        (entrada,) = plan
        assert entrada.estado == concesiones_versionadas.ESTADO_CORREGIDA

    def test_un_lote_mixto_conserva_el_orden_de_las_escribibles(self):
        nueva, igual, corregida = parsear_todos(organizaciones(3))
        vigentes_por_id = {
            **self._vigente(igual),
            **self._vigente(corregida, content_hash="otro crudo"),
        }
        plan, sin_cambios = concesiones_versionadas._planificar(
            [nueva, igual, corregida], vigentes_por_id
        )
        assert sin_cambios == 1
        assert [(e.concesion.id, e.estado) for e in plan] == [
            (nueva.id, concesiones_versionadas.ESTADO_NUEVA),
            (corregida.id, concesiones_versionadas.ESTADO_CORREGIDA),
        ]


# --- cero SQL en el camino sin cambios ---------------------------------------


@pytest.mark.db
class TestCeroSQLEnElCaminoSinCambios:
    """Constraint global 5, y el gemelo en L1 de
    `test_l0.py::test_reguardar_el_mismo_contenido_no_emite_ningun_insert`.

    Tres comprobaciones sobre la misma propiedad porque cada una por
    separado se puede satisfacer sin que la propiedad se cumpla: ninguna
    sentencia de escritura emitida, ninguna fila nueva, y ni `ingested_at`
    ni `version_id` movidos."""

    def test_reguardar_lo_mismo_no_emite_ninguna_escritura(self, conn, monkeypatch):
        guardar(conn, parsear_todos(organizaciones(5)))
        conn.commit()
        antes = filas_de_concesion(conn)

        espia = EspiaSQL(monkeypatch)
        reparto = guardar(conn, parsear_todos(organizaciones(5)))
        conn.commit()

        assert espia.escrituras() == []
        assert reparto == reparto_esperado(sin_cambios=5)
        assert filas_de_concesion(conn) == antes

    def test_el_espia_ve_el_insert_de_una_ventana_nueva(self, conn, monkeypatch):
        """El canario del arnés. El test de arriba sólo prueba algo si el
        espía es capaz de ver un INSERT cuando lo hay -- y en particular si
        ve el `executemany` con el que se inserta el lote, que un espía
        copiado de `test_l0.py` sin ampliar NO vería."""
        espia = EspiaSQL(monkeypatch)
        guardar(conn, parsear_todos(organizaciones(5)))
        conn.commit()

        assert len(espia.de_tipo("INSERT")) >= 1
        assert len(filas_de_concesion(conn)) == 5

    def test_en_un_lote_mixto_los_sin_cambios_tampoco_se_tocan(
        self, conn, monkeypatch
    ):
        """Revisión, I-1. El primer test de esta clase guarda la ventana y la
        vuelve a guardar **idéntica**, así que sólo ata el caso del lote
        100 % sin cambios -- que en producción no existe: un replay diario
        es siempre mixto (290 `sin_cambios` y 1 `corregida`).

        El revisor lo demostró: una mutación que emite
        `UPDATE ... SET ingested_at = now()` sobre los `sin_cambios`
        **sólo cuando el lote tiene alguna inserción** deja la tanda
        entera en verde. M4 no la ve porque se ejercita con un lote puro, y
        `test_una_correccion_versiona_solo_ese_registro` tampoco porque
        sólo compara `version_id`, que la mutación no toca.

        Se comprueban las dos mitades: las sentencias emitidas son
        exactamente el cierre y la inserción del registro que cambió, y
        `ingested_at` de los demás no se ha movido **después del commit**
        (no dentro de la transacción, donde `now()` todavía podría
        engañar)."""
        registros = organizaciones(5)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        antes = {f["id"]: f for f in filas_de_concesion(conn)}
        corregido = registros[2]["id"]

        corregidos = organizaciones(5)
        corregidos[2]["importe"] = 4242.42
        corregidos[2]["ayudaEquivalente"] = 4242.42
        espia = EspiaSQL(monkeypatch)
        reparto = guardar(conn, parsear_todos(corregidos))
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=4, corregidas=1)
        # Una sola sentencia de cierre y una sola de inserción: nada más.
        assert len(espia.de_tipo("UPDATE")) == 1
        assert len(espia.de_tipo("INSERT")) == 1
        assert espia.de_tipo("DELETE") == []

        vivas = {f["id"]: f for f in filas_de_concesion(conn) if f["valid_to"] is None}
        for id_, fila_antes in antes.items():
            if id_ == corregido:
                continue
            assert vivas[id_]["ingested_at"] == fila_antes["ingested_at"], id_
            assert vivas[id_]["version_id"] == fila_antes["version_id"], id_


# --- la corrección simulada: granularidad por registro -----------------------


@pytest.mark.db
class TestLaCorreccionSimulada:
    """Criterio de aceptación de la unidad, y la mitad que de verdad ata la
    granularidad "per record, not per page" de `05-versionado.md`: que los
    demás registros de la ventana queden **intactos**, con el mismo
    `version_id`."""

    def test_una_correccion_versiona_solo_ese_registro(self, conn):
        registros = organizaciones(6)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        versiones_antes = version_por_id(conn)
        corregido = registros[3]["id"]

        corregidos = organizaciones(6)
        corregidos[3]["importe"] = 12345.67
        corregidos[3]["ayudaEquivalente"] = 12345.67
        reparto = guardar(conn, parsear_todos(corregidos))
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=5, corregidas=1)

        filas = filas_de_concesion(conn, corregido)
        assert len(filas) == 2
        vieja, nueva = filas
        assert vieja["valid_to"] is not None
        assert nueva["valid_to"] is None
        assert vieja["version_id"] != nueva["version_id"]
        assert nueva["importe"] == Decimal("12345.67")
        assert vieja["importe"] != nueva["importe"]

        versiones_despues = version_por_id(conn)
        intactos = {i: v for i, v in versiones_antes.items() if i != corregido}
        assert {i: v for i, v in versiones_despues.items() if i != corregido} == intactos

    def test_la_version_vieja_sigue_consultable_con_su_valid_to(self, conn):
        """Append-only: la corrección añade una fila, no sustituye
        ninguna. BDNS sólo enseña el presente, así que estas dos filas son
        el único sitio donde quedará constancia de que el dato cambió."""
        registros = organizaciones(1)
        importe_original = registros[0]["importe"]
        guardar(conn, parsear_todos(registros))
        conn.commit()

        corregidos = organizaciones(1)
        corregidos[0]["importe"] = 1.0
        corregidos[0]["ayudaEquivalente"] = 1.0
        guardar(conn, parsear_todos(corregidos))
        conn.commit()

        vieja, nueva = filas_de_concesion(conn, registros[0]["id"])
        assert vieja["importe"] == Decimal(str(importe_original))
        assert vieja["valid_to"] >= vieja["valid_from"]
        assert nueva["valid_from"] >= vieja["valid_to"]


# --- lápidas -----------------------------------------------------------------


@pytest.mark.db
class TestLapidas:
    """Una desaparición es una lápida (`valid_to`), nunca un `DELETE`
    (constraint global 4)."""

    def test_la_lapida_no_borra_la_fila(self, conn, monkeypatch):
        registros = organizaciones(3)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        desaparecido = registros[2]["id"]

        espia = EspiaSQL(monkeypatch)
        reparto = guardar(conn, parsear_todos(organizaciones(2)))
        conn.commit()

        assert reparto["lapidas"] == 1
        assert espia.de_tipo("DELETE") == []
        assert len(filas_de_concesion(conn)) == 3
        (fila,) = filas_de_concesion(conn, desaparecido)
        assert fila["valid_to"] is not None
        assert fila["valid_to"] >= fila["valid_from"]

    def test_una_lapida_no_alcanza_a_otra_ventana(self, conn):
        """El paso de lápidas se limita a `fecha_concesion = ventana`: un
        registro de otro día no está "ausente" de esta ventana, es que no
        es de esta ventana."""
        registros = organizaciones(3)
        guardar(conn, parsear_todos(registros))
        conn.commit()

        de_otro_dia = organizaciones(1)
        de_otro_dia[0]["id"] = 999_000_001
        de_otro_dia[0]["fechaConcesion"] = OTRA_VENTANA
        guardar(conn, parsear_todos(de_otro_dia), ventana=OTRA_VENTANA)
        conn.commit()

        reparto = guardar(conn, parsear_todos(organizaciones(3)))
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=3)
        assert len(vigentes(conn, ventana=OTRA_VENTANA)) == 1

    def test_un_registro_que_vuelve_abre_una_version_nueva(self, conn):
        """Y no resucita la cerrada: append-only también aquí."""
        registros = organizaciones(2)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        guardar(conn, parsear_todos(organizaciones(1)))
        conn.commit()

        reparto = guardar(conn, parsear_todos(organizaciones(2)))
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=1, nuevas=1)
        filas = filas_de_concesion(conn, registros[1]["id"])
        assert len(filas) == 2
        assert filas[0]["valid_to"] is not None
        assert filas[1]["valid_to"] is None


@pytest.mark.db
class TestLosIdsCuarentenadosNoRecibenLapida:
    """`ids_cuarentenados` es la otra mitad del paso de lápidas: un `id` que
    el parser apartó en esta pasada sigue publicado, y su versión vigente no
    se entierra. Hasta la revisión de tests del 2026-10-13 (§1.10) ningún test
    pasaba un `ids_cuarentenados` no vacío, y `VentanaMenguada` sólo se probaba
    desde el conductor (`tests/comandos/test_proyeccion.py`)."""

    def test_un_id_apartado_conserva_su_version_vigente(self, conn):
        """El hueco que `VentanaMenguada` no cubre: seis vigentes y uno
        apartado. Sin nombrarlo sobrevivirían cinco de seis, por encima de
        `UMBRAL_MERMA`, y la lápida falsa caería en silencio."""
        n = MINIMO_PARA_JUZGAR_MERMA + 1
        registros = organizaciones(n)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        apartado = registros[-1]["id"]
        assert n - 1 >= UMBRAL_MERMA * n, "el caso tiene que quedar por encima del umbral"

        reparto = guardar(conn, parsear_todos(organizaciones(n - 1)), ids_cuarentenados={apartado})
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=n - 1)
        (fila,) = filas_de_concesion(conn, apartado)
        assert fila["valid_to"] is None

    def test_una_ventana_casi_entera_apartada_no_es_una_ventana_menguada(self, conn):
        n = MINIMO_PARA_JUZGAR_MERMA + 1
        registros = organizaciones(n)
        guardar(conn, parsear_todos(registros))
        conn.commit()

        reparto = guardar(
            conn,
            parsear_todos(organizaciones(1)),
            ids_cuarentenados={r["id"] for r in registros[1:]},
        )
        conn.commit()

        assert reparto == reparto_esperado(sin_cambios=1)
        assert len(vigentes(conn, ventana=VENTANA)) == n

    def test_sin_nombrarlos_la_misma_ventana_es_menguada_y_no_deja_lapidas(self, conn):
        """El control del anterior: la misma entrada sin `ids_cuarentenados`
        salta, así que lo que la deja pasar allí es la lista y no el umbral."""
        n = MINIMO_PARA_JUZGAR_MERMA + 1
        registros = organizaciones(n)
        guardar(conn, parsear_todos(registros))
        conn.commit()

        with pytest.raises(VentanaMenguada, match=f"lápida a {n - 1} de las {n}"):
            guardar(conn, parsear_todos(organizaciones(1)))
        conn.rollback()

        assert len(vigentes(conn, ventana=VENTANA)) == n


# --- las tres guardas --------------------------------------------------------


@pytest.mark.db
class TestLoteVacio:
    """Constraint global 6, y el defecto de `06-validation.md` ("Why the
    empty-result invariant exists") un nivel más abajo: un lote vacío
    creído habría puesto lápida a un día entero, la vista de vigentes se
    habría quedado a cero, y la siguiente pasada lo habría reinsertado todo
    fabricando un historial de correcciones que nunca ocurrió.

    **Mutación obligatoria**: quitar la guarda. El primer test se pone
    rojo, y sin ella el día entero queda con lápida."""

    def test_un_lote_vacio_sobre_una_ventana_poblada_lanza(self, conn, monkeypatch):
        guardar(conn, parsear_todos(organizaciones(5)))
        conn.commit()
        antes = filas_de_concesion(conn)

        espia = EspiaSQL(monkeypatch)
        with pytest.raises(LoteVacio):
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=[],
                procedencia_por_id={},
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        # Sin `rollback()` -- y eso es el test (revisión, N-1). La guarda
        # lanza antes de tocar la base, así que la transacción no queda
        # abortada y se puede confirmar. Con el `rollback()` que había
        # aquí, estas tres aserciones no podían fallar aunque la función
        # hubiera enterrado el día entero antes de lanzar: el revisor lo
        # demostró moviendo la excepción detrás de las escrituras.
        conn.commit()

        # Y ninguna sentencia de escritura emitida: comparar filas no ve una
        # escritura que deja los mismos valores (`SET valid_to = valid_to`),
        # el espía sí (poda del 2026-10-13: era un test aparte).
        assert espia.escrituras() == []
        assert filas_de_concesion(conn) == antes
        assert all(f["valid_to"] is None for f in filas_de_concesion(conn))
        assert len(vigentes(conn, ventana=VENTANA)) == 5

    def test_un_lote_vacio_sobre_una_ventana_vacia_no_es_un_error(self, conn):
        """No hay nada que destruir: el reparto vuelve a cero y no se
        escribe nada. "No hay registros" y "no se ha proyectado" son cosas
        distintas, pero ninguna de las dos es esta."""
        reparto = guardar_concesiones(
            conn,
            ventana=VENTANA,
            concesiones=[],
            procedencia_por_id={},
            cuarentenar=Recolector(),
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()

        assert reparto == REPARTO_CERO
        assert filas_de_concesion(conn) == []

    def test_un_lote_vacio_sobre_una_ventana_cuyas_filas_ya_estan_cerradas(self, conn):
        """La guarda mira las versiones **vigentes**, no las filas que
        haya. Una ventana enterrada del todo ya no sostiene nada, así que
        un lote vacío sobre ella no destruye nada -- y volver a lanzar
        `LoteVacio` para siempre dejaría ese día sin poder reproyectarse
        nunca."""
        guardar(conn, parsear_todos(organizaciones(2)))
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("UPDATE concesion SET valid_to = now()")
        conn.commit()

        reparto = guardar_concesiones(
            conn,
            ventana=VENTANA,
            concesiones=[],
            procedencia_por_id={},
            cuarentenar=Recolector(),
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()

        assert reparto == REPARTO_CERO
        assert len(filas_de_concesion(conn)) == 2

    def test_una_ventana_vacia_no_entierra_otra_ventana(self, conn):
        """La guarda tiene que mirar la ventana pedida, no la tabla
        entera: si mirase `EXISTS (SELECT 1 FROM concesion ...)` sin
        filtrar por `fecha_concesion`, un día genuinamente vacío lanzaría
        `LoteVacio` en cuanto cualquier otro día estuviera proyectado."""
        guardar(conn, parsear_todos(organizaciones(3)))
        conn.commit()

        reparto = guardar_concesiones(
            conn,
            ventana=OTRA_VENTANA,
            concesiones=[],
            procedencia_por_id={},
            cuarentenar=Recolector(),
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()

        assert reparto == REPARTO_CERO
        assert len(vigentes(conn, ventana=VENTANA)) == 3


@pytest.mark.db
class TestMermaConfirmada:
    """`lapidas_consentidas` (diseño B6 §2.2): la cota del conductor, recibida como
    un valor, que deja pasar las lápidas de un día que mengua o de un lote vacío
    mientras no pasen de los registros menos que la fuente declaró. Con 0 (o con
    más versiones que enterrar) las dos guardas se comportan como siempre."""

    def test_una_merma_confirmada_pone_las_lapidas_que_antes_rechazaba(self, conn):
        guardar(conn, parsear_todos(organizaciones(10)))
        conn.commit()

        reparto = guardar(
            conn, parsear_todos(organizaciones(1)), lapidas_consentidas=9
        )
        conn.commit()

        assert reparto["lapidas"] == 9
        assert len(vigentes(conn, ventana=VENTANA)) == 1

    @pytest.mark.parametrize("cota", [pytest.param(0, id="sin_confirmar"), 8])
    def test_una_cota_por_debajo_de_las_lapidas_lanza_y_dice_cuanto_admite(self, conn, cota):
        """Una merma de 9: las lápidas que pide el lote no las explica lo que la
        fuente declaró, y la guarda salta con su mensaje."""
        guardar(conn, parsear_todos(organizaciones(10)))
        conn.commit()

        with pytest.raises(VentanaMenguada) as excinfo:
            guardar(conn, parsear_todos(organizaciones(1)), lapidas_consentidas=cota)
        conn.rollback()

        assert f"la cota de la merma admite {cota} lápida(s)" in str(excinfo.value)
        assert "diseño B6 §2.2" in str(excinfo.value)
        assert len(vigentes(conn, ventana=VENTANA)) == 10

    def test_un_lote_vacio_confirmado_pone_lapida_a_todo_lo_vigente(self, conn):
        guardar(conn, parsear_todos(organizaciones(5)))
        conn.commit()

        reparto = guardar(conn, [], lapidas_consentidas=5)
        conn.commit()

        assert reparto["lapidas"] == 5
        assert vigentes(conn, ventana=VENTANA) == []
        assert len(filas_de_concesion(conn)) == 5  # lápidas, nunca un DELETE

    @pytest.mark.parametrize("cota", [pytest.param(0, id="sin_confirmar"), 4])
    def test_un_lote_vacio_con_una_cota_por_debajo_de_lo_vigente_lanza(self, conn, cota):
        """La cota se compara con las 5 versiones vigentes que el lote vacío
        enterraría."""
        guardar(conn, parsear_todos(organizaciones(5)))
        conn.commit()

        with pytest.raises(LoteVacio) as excinfo:
            guardar(conn, [], lapidas_consentidas=cota)
        conn.commit()

        assert f"la cota de la merma admite {cota} lápida(s)" in str(excinfo.value)
        assert "diseño B6 §2.2" in str(excinfo.value)
        assert len(vigentes(conn, ventana=VENTANA)) == 5

    def test_una_cota_negativa_es_un_valueerror_y_no_toca_la_tabla(self, conn):
        guardar(conn, parsear_todos(organizaciones(3)))
        conn.commit()

        with pytest.raises(ValueError, match="lapidas_consentidas"):
            guardar(conn, [], lapidas_consentidas=-1)
        conn.commit()

        assert len(vigentes(conn, ventana=VENTANA)) == 3

    def test_un_lote_vacio_confirmado_sobre_una_ventana_vacia_no_escribe_nada(self, conn):
        reparto = guardar(conn, [], lapidas_consentidas=5)
        conn.commit()

        assert reparto == REPARTO_CERO
        assert filas_de_concesion(conn) == []

    def test_los_ids_cuarentenados_siguen_vivos_con_el_lote_vacio_confirmado(self, conn):
        """Confirmar una merma no entierra lo que la fuente sigue publicando: un
        `id` apartado por el parser entra en `vistos` también por esta puerta."""
        registros = organizaciones(5)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        apartado = registros[0]["id"]

        reparto = guardar(
            conn, [], ids_cuarentenados={apartado}, lapidas_consentidas=5
        )
        conn.commit()

        assert reparto["lapidas"] == 4
        (fila,) = filas_de_concesion(conn, apartado)
        assert fila["valid_to"] is None


@pytest.mark.db
class TestDesplazadas:
    """Diseño B6 §2.4 (RV-3): una concesión que L0 sostiene bajo dos días la
    guarda L1 bajo el de la observación más nueva, y proyectar el día viejo no
    la mueve hacia atrás.

    `X` es un mismo `id` con el crudo de cada día (otra `fechaConcesion`, así que
    otro `content_hash`). `A` es el día más viejo (`VENTANA`) y `B` el otro
    (`OTRA_VENTANA`). Los instantes salen de `l0_paginas`, como los pasa el
    conductor: lo que cuenta es cuál se **observó** después, no cuál es el día."""

    A = VENTANA
    B = OTRA_VENTANA
    C = "2026-09-05"

    def _x(self, ventana: str) -> dict:
        return {**organizaciones(1)[0], "fechaConcesion": ventana}

    def _otro(self, ventana: str, id_: int) -> dict:
        return {**organizaciones(2)[1], "fechaConcesion": ventana, "id": id_}

    def _l0(self, conn, ventana: str, registros: list[dict], *, total: int | None = None) -> None:
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=200,
            pagina=0,
            total_elements=len(registros) if total is None else total,
            registros=registros,
            descartados=0,
            source_url=SOURCE_URL,
        )
        conn.commit()

    def _proyectar(self, conn, ventana: str, *, observado_en: dict | None = None) -> dict:
        """Lo que hace el conductor, sin el conductor: lee la ventana de L0, la
        parsea y la guarda con el instante de cada registro."""
        registros = paginas_redactadas.leer_ventana(conn, ventana=ventana)
        concesiones = parsear_todos([r.registro for r in registros])
        reparto = guardar(
            conn,
            concesiones,
            ventana=ventana,
            procedencia_por_id={
                c.id: ProcedenciaL0(
                    SOURCE_URL, r.fetched_at if observado_en is None else observado_en[c.id]
                )
                for c, r in zip(concesiones, registros, strict=True)
            },
        )
        conn.commit()
        return reparto

    def _instante(self, conn, ventana: str) -> datetime:
        with conn.cursor() as cur:
            cur.execute("SELECT max(fetched_at) FROM l0_paginas WHERE ventana = %s", (ventana,))
            (instante,) = cur.fetchone()
        return instante

    def _fecha_vigente(self, conn, id_: int) -> date:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fecha_concesion FROM concesion WHERE id = %s AND valid_to IS NULL",
                (id_,),
            )
            (fecha,) = cur.fetchone()
        return fecha

    def _con_x_bajo_dos_dias(self, conn, *, mas_nueva: str) -> int:
        """L0 con X en A y en B, la copia de `mas_nueva` escrita la última.
        Devuelve el `id` de X."""
        orden = [self.B, self.A] if mas_nueva == self.A else [self.A, self.B]
        for ventana in orden:
            self._l0(conn, ventana, [self._x(ventana)])
        return self._x(self.A)["id"]

    def test_la_copia_vieja_de_un_dia_ya_movido_no_lo_trae_de_vuelta(self, conn, monkeypatch):
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)
        antes = filas_de_concesion(conn, id_x)

        espia = EspiaSQL(monkeypatch)
        reparto = self._proyectar(conn, self.A)

        assert reparto["desplazadas"] == 1
        assert reparto["corregidas"] == 0
        assert reparto["nuevas"] == 0
        assert reparto["lapidas"] == 0
        assert espia.de_tipo("INSERT") + espia.de_tipo("UPDATE") == []
        assert filas_de_concesion(conn, id_x) == antes
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)

    def test_la_copia_mas_nueva_de_un_dia_viejo_si_mueve_la_concesion(self, conn):
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.A)
        self._proyectar(conn, self.B)

        reparto = self._proyectar(conn, self.A)

        assert reparto["corregidas"] == 1
        assert reparto["desplazadas"] == 0
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.A)

    def test_con_el_mismo_instante_manda_lo_que_L1_ya_tiene(self, conn):
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)
        el_de_b = self._instante(conn, self.B)

        reparto = self._proyectar(conn, self.A, observado_en={id_x: el_de_b})

        assert reparto["desplazadas"] == 1
        assert reparto["corregidas"] == 0
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)

    def test_un_dia_ajeno_cuyo_recorte_no_cuadra_no_deja_proyectar_la_ventana(
        self, conn, monkeypatch
    ):
        """B guarda X más nuevo que A, pero una observación posterior de su única
        página declara un total que no suma: `observaciones_de` devuelve `None`.
        No se sabe qué copia es más nueva, así que la ventana no se confirma:
        `DiaAjenoIlegible` antes de escribir nada, con L1 como estaba (diseño B6
        §2.4). Dar la copia por `desplazada` perdía la concesión si B se enterraba
        después y nadie volvía a proyectarlo."""
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)
        self._l0(conn, self.B, [self._x(self.B)], total=5)
        antes = filas_de_concesion(conn, id_x)

        espia = EspiaSQL(monkeypatch)
        with pytest.raises(DiaAjenoIlegible) as excinfo:
            self._proyectar(conn, self.A)
        conn.rollback()

        assert espia.de_tipo("INSERT") + espia.de_tipo("UPDATE") == []
        assert filas_de_concesion(conn, id_x) == antes
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)
        mensaje = str(excinfo.value)
        assert self.A in mensaje and self.B in mensaje and "1 id(s)" in mensaje

    def test_un_dia_ajeno_sin_observaciones_tampoco_deja_proyectar_la_ventana(self, conn):
        """La vigente de X está fechada en B y L0 no tiene ni una observación de
        B: tampoco se sabe qué copia es más nueva, y la ventana espera."""
        (x,) = parsear_todos([self._x(self.B)])
        guardar(conn, [x], ventana=self.B)
        conn.commit()
        self._l0(conn, self.A, [self._x(self.A)])

        with pytest.raises(DiaAjenoIlegible):
            self._proyectar(conn, self.A)
        conn.rollback()

        assert self._fecha_vigente(conn, x.id) == date.fromisoformat(self.B)

    def test_el_error_es_transitorio_y_no_escribe_lo_demas_del_lote(self, conn):
        """Ni siquiera lo que no depende del día ajeno: la ventana entera espera.
        Y es un `ErrorIngesta`, así que el conductor lo anota como fallo de esa
        ventana y sigue."""
        assert issubclass(DiaAjenoIlegible, ErrorIngesta)
        (x,) = parsear_todos([self._x(self.B)])
        guardar(conn, [x], ventana=self.B)
        conn.commit()
        self._l0(conn, self.A, [self._x(self.A), self._otro(self.A, 7_000_001)])

        with pytest.raises(DiaAjenoIlegible):
            self._proyectar(conn, self.A)
        conn.rollback()

        assert concesiones_versionadas.vigentes(conn, ventana=self.A) == []

    def test_el_mensaje_nombra_cada_dia_ajeno_ilegible_con_sus_ids(self, conn):
        """B (dos ids) y C (uno), los dos sin observaciones: el mensaje dice
        cuántos ids espera de cada uno."""
        registros_b = [self._x(self.B), self._otro(self.B, 7_000_001)]
        guardar(conn, parsear_todos(registros_b), ventana=self.B)
        guardar(conn, parsear_todos([self._otro(self.C, 7_000_002)]), ventana=self.C)
        conn.commit()
        self._l0(
            conn,
            self.A,
            [self._x(self.A), self._otro(self.A, 7_000_001), self._otro(self.A, 7_000_002)],
        )

        with pytest.raises(DiaAjenoIlegible) as excinfo:
            self._proyectar(conn, self.A)
        conn.rollback()

        mensaje = str(excinfo.value)
        assert f"{self.B} (2 id(s))" in mensaje and f"{self.C} (1 id(s))" in mensaje

    def test_un_dia_ajeno_legible_no_se_ve_afectado(self, conn):
        """El error es sólo del día que no se puede leer: con B legible, A se
        proyecta como siempre."""
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)

        reparto = self._proyectar(conn, self.A)

        assert reparto["desplazadas"] == 1
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)

    def test_proyectar_los_dos_dias_una_y_otra_vez_deja_de_escribir_a_la_segunda_pasada(
        self, conn
    ):
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)

        repartos = [self._proyectar(conn, v) for v in (self.A, self.B, self.A, self.B)]

        assert [
            (r["nuevas"], r["corregidas"], r["desplazadas"], r["sin_cambios"]) for r in repartos
        ] == [
            (1, 0, 0, 0),
            (0, 1, 0, 0),
            (0, 0, 1, 0),
            (0, 0, 0, 1),
        ]
        assert len(filas_de_concesion(conn, id_x)) == 2
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)

    def test_lo_demas_del_lote_se_escribe_con_normalidad(self, conn):
        """Una desplazada no frena a su vecina: Y, que sólo existe en A, entra."""
        id_x = self._x(self.A)["id"]
        self._l0(conn, self.A, [self._x(self.A), self._otro(self.A, 7_000_001)])
        self._l0(conn, self.B, [self._x(self.B)])
        self._proyectar(conn, self.B)

        reparto = self._proyectar(conn, self.A)

        assert (reparto["nuevas"], reparto["desplazadas"], reparto["corregidas"]) == (1, 1, 0)
        assert self._fecha_vigente(conn, id_x) == date.fromisoformat(self.B)
        assert self._fecha_vigente(conn, 7_000_001) == date.fromisoformat(self.A)

    def test_una_desplazada_cuenta_como_vista_en_el_diagnostico_de_merma(self, conn):
        """Sigue en `vistos`: el mensaje de `VentanaMenguada` cuenta los `id` que
        la ventana trajo, y la desplazada es uno de ellos aunque no se escriba."""
        id_x = self._con_x_bajo_dos_dias(conn, mas_nueva=self.B)
        self._proyectar(conn, self.B)
        otros = parsear_todos(organizaciones(11)[1:])
        guardar(conn, otros)
        conn.commit()
        assert id_x not in {c.id for c in otros}

        with pytest.raises(VentanaMenguada) as excinfo:
            self._proyectar(conn, self.A)
        conn.rollback()

        assert "la ventana trajo 1 id(s)" in str(excinfo.value)

    def _espiar_observaciones(self, monkeypatch) -> list[str]:
        llamadas: list[str] = []
        original = paginas_redactadas.observaciones_de

        def espiada(conn, *, ventana, **kwargs):
            llamadas.append(ventana)
            return original(conn, ventana=ventana, **kwargs)

        monkeypatch.setattr(paginas_redactadas, "observaciones_de", espiada)
        return llamadas

    def test_sin_una_vigente_de_otro_dia_no_se_pregunta_a_L0(self, conn, monkeypatch):
        """Ni una consulta de más en el camino ordinario: sin ninguna versión
        vigente fechada en otro día no hay a quién preguntar."""
        self._l0(conn, self.A, [self._x(self.A)])
        self._proyectar(conn, self.A)
        llamadas = self._espiar_observaciones(monkeypatch)

        reparto = self._proyectar(conn, self.A)

        assert reparto["sin_cambios"] == 1
        assert llamadas == []

    def test_se_pregunta_una_vez_por_cada_dia_ajeno(self, conn, monkeypatch):
        """Dos concesiones cuyo vigente es de B y una cuyo vigente es de C: dos
        consultas, B y C, y no tres."""
        self._l0(conn, self.B, [self._x(self.B), self._otro(self.B, 7_000_001)])
        self._l0(conn, self.C, [self._otro(self.C, 7_000_002)])
        self._proyectar(conn, self.B)
        self._proyectar(conn, self.C)
        self._l0(
            conn,
            self.A,
            [self._x(self.A), self._otro(self.A, 7_000_001), self._otro(self.A, 7_000_002)],
        )
        llamadas = self._espiar_observaciones(monkeypatch)

        reparto = self._proyectar(conn, self.A)

        assert sorted(llamadas) == [self.B, self.C]
        assert reparto["desplazadas"] == 0  # A es la copia más nueva de las tres
        assert reparto["corregidas"] == 3

    def test_falta_el_instante_de_una_fila_escribible_es_un_valueerror(self, conn):
        concesiones = parsear_todos(organizaciones(3))
        with pytest.raises(ValueError) as excinfo:
            guardar(
                conn,
                concesiones,
                procedencia_por_id={concesiones[0].id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0)},
            )
        conn.rollback()
        assert "procedencia_por_id" in str(excinfo.value)
        assert str(concesiones[1].id) in str(excinfo.value)
        assert filas_de_concesion(conn) == []


@pytest.mark.db
class TestVentanaAjena:
    """Sin esta guarda, un registro de otro día metido en la ventana
    equivocada haría que el paso de lápidas considerase "ausentes" a los
    registros reales del día y los enterrase a todos. `LoteVacio` no lo ve,
    porque el lote no está vacío.

    **Mutación obligatoria**: quitar la guarda -> el primer test en rojo."""

    def test_un_registro_de_otro_dia_lanza_y_no_deja_ninguna_lapida(
        self, conn, monkeypatch
    ):
        guardar(conn, parsear_todos(organizaciones(5)))
        conn.commit()

        ajeno = organizaciones(1)
        ajeno[0]["id"] = 999_000_002
        ajeno[0]["fechaConcesion"] = OTRA_VENTANA

        espia = EspiaSQL(monkeypatch)
        with pytest.raises(VentanaAjena):
            guardar(conn, parsear_todos(ajeno))
        # Sin `rollback()`: ver `TestLoteVacio` y la revisión, N-1. Es la
        # mitad que el brief pide expresamente ("comprobando además que no
        # quedó ninguna lápida puesta") y la que el `rollback()` volvía
        # incapaz de fallar.
        conn.commit()

        # Ninguna sentencia de escritura, tampoco una que deje los mismos
        # valores: ver `TestLoteVacio`.
        assert espia.escrituras() == []
        filas = filas_de_concesion(conn)
        assert len(filas) == 5
        assert [f["valid_to"] for f in filas] == [None] * 5
        assert len(vigentes(conn, ventana=VENTANA)) == 5

    def test_basta_un_registro_ajeno_entre_muchos_propios(self, conn):
        """El caso que de verdad se dará: la ventana entera bien y uno
        colado. Si la guarda mirase sólo el primero, o parase de mirar al
        primer acierto, no lo vería."""
        registros = organizaciones(5)
        registros[4]["fechaConcesion"] = OTRA_VENTANA

        with pytest.raises(VentanaAjena) as excinfo:
            guardar(conn, parsear_todos(registros))
        conn.commit()  # sin rollback: revisión, N-1

        assert str(registros[4]["id"]) in str(excinfo.value)
        assert filas_de_concesion(conn) == []

    def test_una_ventana_que_no_es_iso_es_un_error_de_uso(self, conn):
        """No es `VentanaAjena`: la ventana la fabrica nuestro propio
        código (aritmética de fechas del barrido), así que un
        'dd/mm/aaaa' colado aquí es un bug nuestro y no un fallo esperado
        de ingesta -- mismo criterio que `conteos_dia_ventana_es_iso`."""
        with pytest.raises(ValueError):
            guardar(conn, parsear_todos(organizaciones(1)), ventana="03/09/2026")


@pytest.mark.db
class TestElDestinoDeLosRechazosEsObligatorio:
    """Re-revisión ronda 2, punto 1. La ronda anterior devolvía los
    rechazos en `reparto['rechazos']` y nada obligaba al conductor a
    mirarlos: un registro podía quedar **contado y no registrado**, en
    silencio. Mi propio report lo decía como preocupación y daba una razón
    para no arreglarlo (que pasar las coordenadas cambiaría demasiado la
    firma) que el revisor refutó — `source_url_por_id` ya es exactamente
    esa forma.

    La salida no es pasar coordenadas, que metería la cuarentena dentro de
    `guardar_concesiones`: es hacer del **destino** un argumento
    obligatorio. Una clave de un `dict` que el llamante puede no leer es
    el contrato más débil que existe; un parámetro obligatorio que falta
    es un `TypeError` antes de que corra nada."""

    def test_olvidarse_del_destino_es_un_typeerror(self, conn):
        """La propiedad entera en una línea: no se puede llamar a esto sin
        decir a dónde van las filas que no caben.

        `ids_cuarentenados` se pasa explícito para que el `TypeError` sea
        inequívocamente por `cuarentenar` y no por los dos a la vez -- ese
        otro parámetro tiene su propio test en
        `TestIdsCuarentenadosEsObligatorio`."""
        concesiones = parsear_todos(organizaciones(1))
        with pytest.raises(TypeError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                procedencia_por_id={c.id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0) for c in concesiones},
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        assert "cuarentenar" in str(excinfo.value)
        assert filas_de_concesion(conn) == []

    def test_cada_rechazo_llega_al_destino_exactamente_una_vez(self, conn):
        concesiones = parsear_todos(organizaciones(4))
        concesiones[1] = concesiones[1]._replace(
            beneficiario_raw=ORG_CON_ASTERISCO
        )
        concesiones[3] = concesiones[3]._replace(convocatoria="A\x00B")
        recolector = Recolector()

        reparto = guardar(conn, concesiones, cuarentenar=recolector)
        conn.commit()

        assert len(recolector.recibidos) == 2
        assert recolector.recibidos == reparto["rechazos"]
        assert {r.id for r in recolector.recibidos} == {
            concesiones[1].id,
            concesiones[3].id,
        }

    def test_sin_rechazos_no_se_llama(self, conn):
        recolector = Recolector()
        guardar(conn, parsear_todos(organizaciones(3)), cuarentenar=recolector)
        conn.commit()
        assert recolector.recibidos == []

    def test_el_destino_se_llama_con_el_lote_ya_escrito(self, conn):
        """Va al final a propósito: si fallara antes, la transacción
        quedaría abortada y todo el SQL posterior reventaría con un
        `InFailedSqlTransaction` que no dice nada de lo que pasó."""
        vistas = []
        concesiones = parsear_todos(organizaciones(3))
        concesiones[0] = concesiones[0]._replace(
            beneficiario_raw=ORG_CON_ASTERISCO
        )

        guardar(
            conn,
            concesiones,
            cuarentenar=lambda r: vistas.append(len(vigentes(conn, ventana=VENTANA))),
        )
        conn.commit()

        assert vistas == [2]

    def test_lo_que_lance_el_destino_sube_tal_cual(self, conn):
        """Un registro que no se puede escribir en `concesion` **ni**
        poner en cuarentena no tiene dónde quedar: tragarse ese fallo y
        seguir sería perderlo en silencio."""

        def explota(rechazo):
            raise RuntimeError("la cuarentena tampoco se pudo escribir")

        concesiones = parsear_todos(organizaciones(2))
        concesiones[0] = concesiones[0]._replace(
            beneficiario_raw=ORG_CON_ASTERISCO
        )

        with pytest.raises(RuntimeError):
            guardar(conn, concesiones, cuarentenar=explota)
        conn.rollback()


@pytest.mark.db
class TestIdsCuarentenadosEsObligatorio:
    """Revisión de rama completa, Critical 1, y el cierre de esta unidad.

    `ids_cuarentenados` fue opcional (`()` por defecto) desde la ronda de
    costuras hasta este cierre. La justificación que quedó escrita
    entonces en el docstring de `guardar_concesiones` -- que un llamante
    con `Concesion` ya hechas "no tiene nada que pasar, y obligarlo a
    escribir `()` no compra ninguna protección" -- era una racionalización
    de que `tests/bdd/test_proyeccion.py` (que llama a esta función
    directamente) estaba fuera de alcance en esa ronda, no la decisión que
    se habría tomado libre. Con el fichero ya dentro de alcance, el
    argumento de "imposible de olvidar" que sostiene a `cuarentenar` como
    obligatorio aplica exactamente igual aquí: olvidarlo cuando lo
    olvidado son uno o dos ids sueltos queda por debajo de
    `UMBRAL_MERMA` y `VentanaMenguada` no tiene de qué protegerse -- el
    hueco es silencioso, no un `TypeError` en el sitio de la llamada."""

    def test_olvidarse_de_ids_cuarentenados_es_un_typeerror(self, conn):
        """`cuarentenar` se pasa explícito para que el `TypeError` sea
        inequívocamente por `ids_cuarentenados`."""
        concesiones = parsear_todos(organizaciones(1))
        with pytest.raises(TypeError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                procedencia_por_id={c.id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0) for c in concesiones},
                cuarentenar=Recolector(),
                lapidas_consentidas=0,
            )
        assert "ids_cuarentenados" in str(excinfo.value)
        assert filas_de_concesion(conn) == []

    def test_olvidarse_de_lapidas_consentidas_es_un_typeerror(self, conn):
        """Lo que enterrar un día pide saber no tiene un valor por defecto que
        nadie haya elegido (diseño B6 §2.2)."""
        concesiones = parsear_todos(organizaciones(1))
        with pytest.raises(TypeError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                procedencia_por_id={c.id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0) for c in concesiones},
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
            )
        assert "lapidas_consentidas" in str(excinfo.value)
        assert filas_de_concesion(conn) == []

    def test_olvidarse_de_procedencia_por_id_es_un_typeerror(self, conn):
        """Qué copia es más nueva no tiene un valor por defecto que nadie haya
        elegido: sin el instante de L0 de cada registro, una concesión vista
        bajo dos días se decidiría a ciegas (diseño B6 §2.4)."""
        concesiones = parsear_todos(organizaciones(1))
        with pytest.raises(TypeError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        assert "procedencia_por_id" in str(excinfo.value)
        assert filas_de_concesion(conn) == []


@pytest.mark.db
class TestIdRepetidoEnElLote:
    """Extensión sobre el brief. **Es una guarda de diagnóstico, no de
    seguridad**, porque medirlo cambió la justificación: quitando la
    guarda, el `id` repetido se rechaza igual (lo para
    `concesion_id_actual_idx`, cero filas escritas), pero el mensaje culpa
    al parser y al esquema en vez de decir que la ventana trajo el mismo
    registro dos veces. Que el índice rechaza dos vigentes del mismo `id`
    lo prueba `test_concesiones_versionadas_esquema.py::TestConcesionIndiceUnicoParcial`.
    Ver el comentario de la guarda para el detalle y para lo que en esto es
    inferencia y no medición."""

    def test_el_mismo_id_dos_veces_lanza_nombrando_el_id_repetido(self, conn):
        """La afirmación es sobre el DIAGNÓSTICO: que el mensaje diga
        "repetidos" y nombre el `id`. Un test que sólo comprobara
        `pytest.raises(FilaIncoherente)` pasaría también sin la guarda --
        medido -- y no probaría nada de lo que esta guarda aporta."""
        (concesion,) = parsear_todos(organizaciones(1))
        otra = concesion._replace(convocatoria="OTRA COSA")

        with pytest.raises(IdRepetido) as excinfo:
            guardar(conn, [concesion, otra])
        conn.commit()  # sin rollback: revisión, N-1

        assert "repetidos" in str(excinfo.value)
        assert str(concesion.id) in str(excinfo.value)
        assert filas_de_concesion(conn) == []

    def test_el_mismo_id_repetido_sobre_una_version_ya_vigente_tampoco_pasa(
        self, conn
    ):
        """El otro orden: el `id` ya existe en L1 y el lote lo trae dos
        veces. Sin guarda, los dos ejemplares se clasifican contra el
        mismo `SELECT` inicial, los dos cierran la misma versión y los dos
        se insertan."""
        (concesion,) = parsear_todos(organizaciones(1))
        guardar(conn, [concesion])
        conn.commit()

        movida = rehashear_fila(concesion._replace(nivel2="Y"))
        with pytest.raises(IdRepetido) as excinfo:
            guardar(conn, [movida, movida])
        conn.commit()  # sin rollback: revisión, N-1

        assert "repetidos" in str(excinfo.value)
        assert len(filas_de_concesion(conn)) == 1
        assert filas_de_concesion(conn)[0]["valid_to"] is None


@pytest.mark.db
class TestElOrdenDeLasGuardasDeLote:
    """`storage/05-versionado.md`, «The guards of `guardar_concesiones`»,
    dice que `VentanaAjena`,
    `IdRepetido` y el espejo de `_revisar_escribible` se comprueban **en ese
    orden**, y hasta aquí ningún test lo sostenía: cada guarda se probaba
    sola, con un lote que sólo disparaba a ella. Un lote que dispare dos a
    la vez es lo único que puede decir cuál gana, y es lo que un reparto de
    las guardas en funciones separadas puede reordenar sin que nada se
    ponga rojo.

    **Mutación obligatoria**: intercambiar dos guardas -> el test que las
    enfrenta, en rojo.

    Son tres parejas adyacentes y hacen falta las tres: la revisión de
    2026-09-17 señaló que las dos primeras estaban y la tercera --el espejo
    contra `source_url`-- no, así que ese intercambio concreto seguía siendo
    invisible."""

    def test_una_ajena_se_diagnostica_antes_que_un_id_repetido(self, conn):
        (propia, otra) = parsear_todos(organizaciones(2))
        ajeno = organizaciones(1)
        ajeno[0]["id"] = 999_000_004
        ajeno[0]["fechaConcesion"] = OTRA_VENTANA
        (ajena,) = parsear_todos(ajeno)

        with pytest.raises(VentanaAjena):
            guardar(conn, [propia, ajena, otra, otra])
        conn.commit()  # sin rollback: revisión, N-1

        assert filas_de_concesion(conn) == []

    def test_un_id_repetido_se_diagnostica_antes_que_el_espejo(self, conn):
        """Las dos copias llevan además la máscara inicial, que en el
        espejo es `PersonaFisicaEnL1`: es la única fila que el espejo no
        aparta sino que **lanza**, y por eso la única que puede decir qué
        guarda corrió primero (un asterisco no inicial da un `Rechazo` que
        no aborta, y `IdRepetido` saltaría igual después). Gana la guarda
        de lote, como documenta `storage/05-versionado.md`, «The guards of
        `guardar_concesiones`»; ninguna de las dos persiste
        nada, así que la Global Constraint 1 queda igual de sostenida."""
        (concesion,) = parsear_todos(organizaciones(1))
        enmascarada = concesion._replace(beneficiario_raw=PERSONA_ENMASCARADA)
        recolector = Recolector()

        with pytest.raises(IdRepetido):
            guardar(conn, [enmascarada, enmascarada], cuarentenar=recolector)
        conn.commit()  # sin rollback: revisión, N-1

        assert recolector.recibidos == []
        assert filas_de_concesion(conn) == []

    def test_el_espejo_se_diagnostica_antes_que_un_source_url_que_falta(self, conn):
        """La tercera pareja, y la que menos se nota si se invierte.

        Las dos salidas rechazan el lote entero y ninguna escribe, así que
        la Global Constraint 1 aguanta en los dos órdenes. Lo que cambia es
        el diagnóstico: con el espejo detrás, un lote que trae una persona
        física **y** un `source_url` que falta vuelve como `ValueError` --un
        error de uso de la API interna-- en vez de como `PersonaFisicaEnL1`,
        que es el invariante más duro del proyecto. Degradar en silencio la
        etiqueta del peor hallazgo es justo lo que esta clase existe para
        impedir."""
        (concesion,) = parsear_todos(organizaciones(1))
        enmascarada = concesion._replace(beneficiario_raw=PERSONA_ENMASCARADA)

        with pytest.raises(PersonaFisicaEnL1):
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=[enmascarada],
                procedencia_por_id={},  # el otro defecto del mismo lote
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        conn.commit()  # sin rollback: revisión, N-1

        assert filas_de_concesion(conn) == []


@pytest.mark.db
class TestUsoDeLaApi:
    """Errores de uso de la API interna: `ValueError`, fuera de
    `ErrorIngesta` -- no son algo de lo que informar, son algo que
    arreglar (docstring de `ErrorIngesta`)."""

    def test_autocommit_true_se_rechaza(self, conn):
        conn.commit()
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                guardar(conn, parsear_todos(organizaciones(1)))
        finally:
            conn.autocommit = False

    def test_un_source_url_que_falta_se_rechaza_antes_de_escribir(self, conn):
        concesiones = parsear_todos(organizaciones(3))
        with pytest.raises(ValueError) as excinfo:
            guardar_concesiones(
                conn,
                ventana=VENTANA,
                concesiones=concesiones,
                procedencia_por_id={
                    concesiones[0].id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0),
                    concesiones[1].id: ProcedenciaL0("", INSTANTE_L0),
                },
                cuarentenar=Recolector(),
                ids_cuarentenados=(),
                lapidas_consentidas=0,
            )
        conn.rollback()

        assert str(concesiones[1].id) in str(excinfo.value)
        assert filas_de_concesion(conn) == []


# --- la vista de vigentes ----------------------------------------------------


@pytest.mark.db
class TestVigentes:
    def test_devuelve_una_fila_por_registro_con_todas_sus_columnas(self, conn):
        registros = organizaciones(3)
        guardar(conn, parsear_todos(registros))
        conn.commit()

        filas = vigentes(conn, ventana=VENTANA)

        assert len(filas) == 3
        assert set(filas[0]) == set(concesiones_versionadas.COLUMNAS_VERSION)
        assert all(f["valid_to"] is None for f in filas)
        assert all(f["source_url"] == SOURCE_URL for f in filas)
        assert all(f["parser_version"] == PARSER_VERSION for f in filas)

    def test_columnas_version_es_exactamente_la_tabla(self, conn):
        """`COLUMNAS_VERSION` se deriva de `Concesion._fields` más las
        columnas de linaje. Si la migración y el `NamedTuple` divergieran,
        el INSERT de este módulo nombraría columnas que no existen o
        dejaría fuera columnas que sí -- aquí se ata contra el catálogo de
        la base, no contra el texto de la migración."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = to_regclass('concesion') AND attnum > 0 "
                "AND NOT attisdropped"
            )
            columnas = {fila[0] for fila in cur.fetchall()}

        assert set(concesiones_versionadas.COLUMNAS_VERSION) == columnas

    def test_una_ventana_sin_nada_devuelve_la_lista_vacia(self, conn):
        assert vigentes(conn, ventana=VENTANA) == []

    def test_tras_una_correccion_solo_se_ve_la_version_nueva(self, conn):
        registros = organizaciones(2)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        corregidos = organizaciones(2)
        corregidos[0]["importe"] = 3.0
        corregidos[0]["ayudaEquivalente"] = 3.0
        guardar(conn, parsear_todos(corregidos))
        conn.commit()

        filas = {f["id"]: f for f in vigentes(conn, ventana=VENTANA)}

        assert len(filas) == 2
        assert filas[registros[0]["id"]]["importe"] == Decimal("3.0")


@pytest.mark.db
class TestContarVigentes:
    """`contar_vigentes`: lo que la aceptación de una persona usa como cota
    (diseño B6 §2.3), sin traer las filas."""

    def test_una_ventana_sin_nada_cuenta_cero(self, conn):
        assert concesiones_versionadas.contar_vigentes(conn, ventana=VENTANA) == 0

    def test_cuenta_las_vigentes_de_su_ventana_y_no_las_de_otra(self, conn):
        guardar(conn, parsear_todos(organizaciones(3)))
        de_otro_dia = organizaciones(2)
        for posicion, r in enumerate(de_otro_dia):
            r["id"] = 999_000_001 + posicion
            r["fechaConcesion"] = OTRA_VENTANA
        guardar(conn, parsear_todos(de_otro_dia), ventana=OTRA_VENTANA)
        conn.commit()

        assert concesiones_versionadas.contar_vigentes(conn, ventana=VENTANA) == 3
        assert concesiones_versionadas.contar_vigentes(conn, ventana=OTRA_VENTANA) == 2

    def test_una_version_cerrada_no_cuenta_y_agrega_la_nueva_una_sola_vez(self, conn):
        registros = organizaciones(2)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        corregidos = organizaciones(2)
        corregidos[0]["importe"] = 3.0
        corregidos[0]["ayudaEquivalente"] = 3.0
        guardar(conn, parsear_todos(corregidos))
        conn.commit()

        assert concesiones_versionadas.contar_vigentes(conn, ventana=VENTANA) == 2
        assert concesiones_versionadas.contar_vigentes(conn, ventana=VENTANA) == len(
            vigentes(conn, ventana=VENTANA)
        )
