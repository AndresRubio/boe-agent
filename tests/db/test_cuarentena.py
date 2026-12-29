"""Tests de la cuarentena de BDNS (`boe_agent.db.cuarentena`) sobre una
Postgres real."""

from datetime import datetime, timedelta, timezone

import pytest

from boe_agent.db import cuarentena
from boe_agent.db.concesiones_versionadas import FilaIncoherente
from boe_agent.db.cuarentena import (
    CUARENTENA_INSERTADA,
    CUARENTENA_REABIERTA,
    CUARENTENA_REPLAY,
    CausaAbierta,
    causas_abiertas,
    cuarentena_pendiente,
    marcar_resuelta,
)
from boe_agent.dominio import mascara
from boe_agent.parseo.concesiones import PARSER_VERSION

from tests.apoyo.almacen_l1 import FETCHED_AT, OTRA_VENTANA, VENTANA, cuarentenar, insertar_l0_pagina
from tests.apoyo.espia_sql import EspiaSQL


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


@pytest.mark.db
class TestCuarentenaConTextoQueLaTablaRechaza:
    """Revisión, C-1 (b). El `detalle` que el parser construye para
    `instrumento_desconocido` es `f"instrumento={instrumento_raw!r}"` e
    incrusta el texto crudo de la fuente; si ese texto lleva un asterisco,
    `cuarentena_detalle_no_enmascarado` rechaza la fila.

    Y aquí no hay "un camino de cuarentena detrás": la fila de cuarentena
    **es** el último recurso, así que perderla deja el registro sin
    ninguna constancia y el día improyectable. La fila se escribe con el
    detalle redactado."""

    DETALLE_SUCIO = "instrumento='SUBVENCION * RARA QUE NO EMPAREJA'"

    def test_un_detalle_con_asterisco_se_redacta_y_la_fila_se_escribe(self, conn):
        insertar_l0_pagina(conn)

        assert cuarentenar(conn, detalle=self.DETALLE_SUCIO) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert "*" not in fila.detalle
        assert "SUBVENCION" not in fila.detalle
        assert "redactado" in fila.detalle
        # Y remite a L0, que es donde sigue el texto original.
        assert "L0" in fila.detalle
        assert VENTANA in fila.detalle

    @pytest.mark.parametrize(
        "parcial",
        [
            pytest.param({"instrumento": "SUBVENCION * RARA"}, id="asterisco"),
            pytest.param({"instrumento": "A\x00B"}, id="nul"),
            pytest.param({"a": {"b": ["X\x00Y"]}}, id="nul_anidado"),
            pytest.param({"a": {"b": ["X * Y"]}}, id="asterisco_anidado"),
            pytest.param({"instru*mento": "limpio"}, id="clave_sucia"),
        ],
    )
    def test_un_parcial_sucio_se_redacta_a_null(self, conn, parcial):
        """`texto_sucio` recorre la estructura y no su `json.dumps`, que escapa
        el NUL y lo esconde: la fila llegaba a `jsonb` y Postgres la rechazaba
        con un `DataError` que se llevaba la corrida."""
        insertar_l0_pagina(conn)

        assert cuarentenar(conn, parcial=parcial) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial is None
        assert "redactado" in fila.detalle

    def test_un_nul_en_el_detalle_tambien_se_redacta(self, conn):
        insertar_l0_pagina(conn)

        assert cuarentenar(conn, detalle="instrumento='A\x00B'") == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert "\x00" not in fila.detalle
        assert "redactado" in fila.detalle

    def test_un_detalle_limpio_no_se_toca(self, conn):
        insertar_l0_pagina(conn)
        limpio = "instrumento='SUBVENCION RARA QUE NO EMPAREJA'"

        cuarentenar(conn, detalle=limpio)
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.detalle == limpio

    def test_un_parcial_limpio_no_se_toca(self, conn):
        insertar_l0_pagina(conn)

        cuarentenar(conn, parcial={"instrumento": "SUBVENCION RARA"})
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial == {"instrumento": "SUBVENCION RARA"}


@pytest.mark.db
class TestCuarentena:
    def test_la_primera_vez_inserta_y_devuelve_true(self, conn):
        insertar_l0_pagina(conn)

        assert cuarentenar(conn) == CUARENTENA_INSERTADA
        conn.commit()

        pendientes = cuarentena_pendiente(conn)
        assert len(pendientes) == 1
        assert pendientes[0].invariante == "instrumento_desconocido"
        assert pendientes[0].id_origen == 156987168
        assert pendientes[0].resuelta_en is None

    def test_reproyectar_con_el_mismo_parser_no_duplica_y_devuelve_false(self, conn):
        insertar_l0_pagina(conn)
        cuarentenar(conn)
        conn.commit()

        assert (
            cuarentenar(conn, detalle="otro detalle, misma observacion")
            == CUARENTENA_REPLAY
        )
        conn.commit()

        assert len(cuarentena_pendiente(conn)) == 1

    def test_con_otro_parser_si_anade_una_fila(self, conn):
        insertar_l0_pagina(conn)
        cuarentenar(conn, parser_version="concesiones_l1/1")
        conn.commit()

        assert cuarentenar(conn, parser_version="concesiones_l1/2") == CUARENTENA_INSERTADA
        conn.commit()

        assert len(cuarentena_pendiente(conn)) == 2

    def test_parcial_viaja_como_jsonb(self, conn):
        insertar_l0_pagina(conn)
        cuarentenar(conn, parcial={"instrumento": "texto libre sin emparejar"})
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.parcial == {"instrumento": "texto libre sin emparejar"}

    def test_filtra_por_ventana(self, conn):
        insertar_l0_pagina(conn)
        cuarentenar(conn)
        conn.commit()

        assert len(cuarentena_pendiente(conn, ventana=VENTANA)) == 1
        assert cuarentena_pendiente(conn, ventana=OTRA_VENTANA) == []

    def test_sin_su_pagina_de_l0_es_una_fila_incoherente(self, conn):
        """La FK de seis columnas contra `l0_paginas_grano`: una fila de
        cuarentena que apunte a una página que no existe sería un puntero
        colgante, y el registro crudo que esta tabla renuncia a copiar
        sería irrecuperable."""
        with pytest.raises(FilaIncoherente) as excinfo:
            cuarentenar(conn)
        conn.rollback()

        assert "cuarentena_l0_paginas_fk" in str(excinfo.value)

    def test_un_invariante_fuera_del_conjunto_cerrado_es_una_fila_incoherente(
        self, conn
    ):
        insertar_l0_pagina(conn)
        with pytest.raises(FilaIncoherente) as excinfo:
            cuarentenar(conn, invariante="persona_fisica")
        conn.rollback()

        assert "cuarentena_invariante_valido" in str(excinfo.value)


@pytest.mark.db
class TestUnaFilaResueltaQueSeVuelveARomper:
    """Revisión de rama completa, Critical 2, del lado del almacén.
    `cuarentena_grano` no incluye `resuelta_en`, así que una rotura nueva
    sobre una fila ya resuelta colisiona con ella. Con `DO NOTHING` eso
    era una fila que desaparecía; ahora la fila **se reabre** y el
    desenlace lo dice. El grano está en `0007`, ya fusionada: el arreglo
    tiene que caber aquí."""

    def test_la_fila_se_reabre_y_el_desenlace_lo_dice(self, conn):
        insertar_l0_pagina(conn)
        assert cuarentenar(conn) == CUARENTENA_INSERTADA
        (fila,) = cuarentena_pendiente(conn)
        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()
        assert cuarentena_pendiente(conn) == []

        assert cuarentenar(conn, detalle="se ha roto otra vez") == CUARENTENA_REABIERTA
        conn.commit()

        pendientes = cuarentena_pendiente(conn)
        assert len(pendientes) == 1
        assert pendientes[0].id == fila.id, "es la misma fila: el grano no admite otra"
        assert pendientes[0].detalle.startswith("se ha roto otra vez")

    def test_el_detalle_conserva_cuando_estuvo_resuelta(self, conn):
        insertar_l0_pagina(conn)
        cuarentenar(conn)
        (fila,) = cuarentena_pendiente(conn)
        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT resuelta_en FROM cuarentena WHERE id = %s", (fila.id,))
            (resuelta_en,) = cur.fetchone()

        cuarentenar(conn, detalle="se ha roto otra vez")
        conn.commit()

        (reabierta,) = cuarentena_pendiente(conn)
        assert "reabierta" in reabierta.detalle
        assert str(resuelta_en.year) in reabierta.detalle
        assert str(resuelta_en.day) in reabierta.detalle
        # Y `detectada_en` NO se mueve: una fila es una fila, y eso es lo
        # que promete `storage/05-versionado.md`, «What `poner_en_cuarentena`
        # records», en vez de fingir que sí.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT detectada_en FROM cuarentena WHERE id = %s", (fila.id,)
            )
            (detectada_en,) = cur.fetchone()
        assert detectada_en <= resuelta_en

    def test_reabrir_dos_veces_no_acumula_notas_en_el_detalle(self, conn):
        """La nota se cuelga del `detalle` de HOY, no del que hubiera: si
        se colgara del anterior, una fila que se rompe y se arregla cada
        semana acabaría con un `detalle` que crece sin fin."""
        insertar_l0_pagina(conn)
        cuarentenar(conn)
        (fila,) = cuarentena_pendiente(conn)
        for _ in range(2):
            marcar_resuelta(conn, id_cuarentena=fila.id)
            conn.commit()
            cuarentenar(conn, detalle="se ha roto otra vez")
            conn.commit()

        (reabierta,) = cuarentena_pendiente(conn)
        assert reabierta.detalle.count("reabierta") == 1

    def test_un_replay_sobre_una_fila_pendiente_no_escribe_nada(self, conn, monkeypatch):
        """Revisión de rama completa, Important 4, en su origen: el
        replay ni emite sentencia de escritura ni consume un valor de
        `cuarentena_id_seq`. Antes emitía un `INSERT ... ON CONFLICT DO
        NOTHING` que quemaba uno en cada pasada."""
        insertar_l0_pagina(conn)
        cuarentenar(conn)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT last_value FROM cuarentena_id_seq")
            (antes,) = cur.fetchone()

        espia = EspiaSQL(monkeypatch)
        cuarentenar(conn)
        conn.commit()

        assert espia.escrituras() == []
        with conn.cursor() as cur:
            cur.execute("SELECT last_value FROM cuarentena_id_seq")
            (despues,) = cur.fetchone()
        assert despues == antes


@pytest.mark.db
class TestMarcarResuelta:
    def test_marca_la_fila_y_deja_de_estar_pendiente(self, conn):
        insertar_l0_pagina(conn)
        cuarentenar(conn)
        conn.commit()
        (fila,) = cuarentena_pendiente(conn)

        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()

        assert cuarentena_pendiente(conn) == []
        with conn.cursor() as cur:
            cur.execute(
                "SELECT resuelta_en, detectada_en FROM cuarentena WHERE id = %s",
                (fila.id,),
            )
            resuelta_en, detectada_en = cur.fetchone()
        assert resuelta_en is not None
        assert resuelta_en >= detectada_en

    def test_volver_a_marcarla_no_mueve_la_marca(self, conn):
        """Reprocesar dos veces no puede reescribir cuándo se resolvió:
        el mismo criterio que el camino `sin_cambios`."""
        insertar_l0_pagina(conn)
        cuarentenar(conn)
        conn.commit()
        (fila,) = cuarentena_pendiente(conn)
        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT resuelta_en FROM cuarentena WHERE id = %s", (fila.id,))
            (antes,) = cur.fetchone()

        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT resuelta_en FROM cuarentena WHERE id = %s", (fila.id,))
            (despues,) = cur.fetchone()
        assert despues == antes

    def test_un_id_que_no_existe_es_un_error_de_uso(self, conn):
        with pytest.raises(ValueError):
            marcar_resuelta(conn, id_cuarentena=424242)
        conn.rollback()


@pytest.mark.db
class TestMarcarSustituida:
    """B3 (diseño `2026-10-15-revision-correcciones-design.md`, DR-3): una
    fila que una proyección posterior de su ventana ha vuelto a juzgar desde
    otra observación de L0, o con otro parser, se cierra -- pero no como
    admitida. `resuelta_en` se pone igual que en `marcar_resuelta`, y el
    `detalle` se queda con la nota que lo distingue, como ya hace una fila
    reabierta."""

    def _una_pendiente(self, conn):
        insertar_l0_pagina(conn)
        cuarentenar(conn)
        conn.commit()
        (fila,) = cuarentena_pendiente(conn)
        return fila

    def _leer(self, conn, id_cuarentena: int):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT resuelta_en, detectada_en, detalle FROM cuarentena WHERE id = %s",
                (id_cuarentena,),
            )
            return cur.fetchone()

    def test_cierra_la_fila_y_le_cuelga_la_nota(self, conn):
        fila = self._una_pendiente(conn)

        cuarentena.marcar_sustituida(conn, id_cuarentena=fila.id)
        conn.commit()

        assert cuarentena_pendiente(conn) == []
        resuelta_en, detectada_en, detalle = self._leer(conn, fila.id)
        assert resuelta_en is not None and resuelta_en >= detectada_en
        # El detalle de antes, entero, y la nota detrás: lo que se supo del
        # registro no se pierde por cerrarlo.
        assert detalle == fila.detalle + cuarentena.NOTA_SUSTITUIDA

    def test_la_nota_dice_que_no_se_admitio_y_la_tabla_la_acepta(self):
        # `cuarentena_detalle_no_enmascarado` rechaza un `*`, y Postgres no
        # guarda un NUL en `text`: la nota no puede llevar ninguno de los dos,
        # o cerrar la fila tiraría la ventana entera.
        nota = cuarentena.NOTA_SUSTITUIDA
        assert mascara.MASCARA not in nota
        assert "\x00" not in nota
        assert "sustituida" in nota and "no se admiti" in nota

    def test_una_fila_ya_resuelta_no_se_toca(self, conn, monkeypatch):
        """Ni `resuelta_en` ni el `detalle` se mueven, y no sale ninguna
        escritura: una fila admitida no pasa a sustituida por una segunda
        marca, y cerrar dos veces no reescribe cuándo se cerró."""
        fila = self._una_pendiente(conn)
        marcar_resuelta(conn, id_cuarentena=fila.id)
        conn.commit()
        antes = self._leer(conn, fila.id)

        espia = EspiaSQL(monkeypatch)
        cuarentena.marcar_sustituida(conn, id_cuarentena=fila.id)
        conn.commit()

        assert espia.escrituras() == []
        assert self._leer(conn, fila.id) == antes

    def test_un_id_que_no_existe_es_un_error_de_uso(self, conn):
        with pytest.raises(ValueError):
            cuarentena.marcar_sustituida(conn, id_cuarentena=424242)
        conn.rollback()

    def test_sin_transaccion_no_escribe(self, conn):
        fila = self._una_pendiente(conn)
        conn.rollback()  # la lectura de arriba dejó una transacción abierta
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                cuarentena.marcar_sustituida(conn, id_cuarentena=fila.id)
        finally:
            conn.autocommit = False
        assert [f.id for f in cuarentena_pendiente(conn)] == [fila.id]


@pytest.mark.db
class TestEnterosDeCuarentenaQueNoCaben:
    """La otra mitad de la ronda 3: si `_RANGOS_ENTEROS` nombra las cuatro
    columnas enteras de `cuarentena`, algo tiene que usarlas -- una lista
    con entradas que ningún camino de código consulta es la misma lista
    que se satisface a sí misma, por el otro lado.

    Y son dos casos distintos, tratados distinto a propósito."""

    def test_una_coordenada_que_no_cabe_es_un_bug_nuestro(self, conn):
        """`page_size`, `pagina` y `posicion` salen de una página de L0,
        donde ya son `integer`: uno fuera de rango sólo puede venir de un
        fallo de este lado."""
        insertar_l0_pagina(conn)
        with pytest.raises(FilaIncoherente) as excinfo:
            cuarentenar(conn, posicion=2**31)
        conn.rollback()

        assert "posicion" in str(excinfo.value)
        assert "bug nuestro" in str(excinfo.value)

    # La tercera, `posicion`, es la del test de arriba.
    @pytest.mark.parametrize("campo", ["page_size", "pagina"])
    def test_las_tres_coordenadas(self, conn, campo):
        insertar_l0_pagina(conn)
        with pytest.raises(FilaIncoherente):
            cuarentenar(conn, **{campo: 2**31})
        conn.rollback()

    def test_un_id_origen_que_no_cabe_no_tira_la_fila(self, conn):
        """`id_origen` viene del registro de la fuente y la columna es
        nullable. Detrás de una fila de cuarentena no hay nada, así que
        perderla por el `id` sería perder el registro entero: se escribe
        con `id_origen = NULL` y el motivo en el `detalle`."""
        insertar_l0_pagina(conn)

        assert cuarentenar(conn, id_origen=2**63) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.id_origen is None
        assert "id_origen omitido" in fila.detalle
        assert "recuperable desde L0" in fila.detalle

    def test_un_id_origen_en_el_limite_se_escribe(self, conn):
        insertar_l0_pagina(conn)

        assert cuarentenar(conn, id_origen=2**63 - 1) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.id_origen == 2**63 - 1

    def test_un_id_origen_nulo_sigue_siendo_legitimo(self, conn):
        """`None` es el valor que el parser pone cuando no pudo leer el
        `id` antes de rendirse: no es un desbordamiento y no lleva nota."""
        insertar_l0_pagina(conn)

        assert cuarentenar(conn, id_origen=None) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn)
        assert fila.id_origen is None
        assert "omitido" not in fila.detalle


@pytest.mark.db
class TestCausasAbiertas:
    def test_causas_abiertas_una_causa_que_vuelve_no_es_nueva(self, conn):
        insertar_l0_pagina(conn)
        t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
        desde = datetime(2026, 6, 1, tzinfo=timezone.utc)
        t1 = datetime(2026, 7, 1, tzinfo=timezone.utc)
        dia = timedelta(days=1)
        filas = [
            ("tipo_invalido", "beneficiario", t0, t0 + dia),
            ("tipo_invalido", "beneficiario", t1, None),
            ("fecha_invalida", "importe", t1, None),
            ("fecha_invalida", "importe", t1 + timedelta(hours=1), None),
            ("tipo_invalido", "otro", t0, t0 + dia),
        ]
        for posicion, (invariante, detalle, detectada, resuelta) in enumerate(filas):
            conn.execute(
                "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size, "
                "pagina, fetched_at, posicion, invariante, detalle, parser_version, "
                "detectada_en, resuelta_en) "
                "VALUES ('bdns', 'concesiones/busqueda', %s, 200, 0, %s, %s, %s, %s, "
                "%s, %s, %s)",
                (VENTANA, FETCHED_AT, posicion, invariante, detalle,
                 PARSER_VERSION, detectada, resuelta),
            )
        conn.commit()

        assert causas_abiertas(conn, desde=desde) == [
            CausaAbierta("fecha_invalida", "importe", 2, t1, True),
            CausaAbierta("tipo_invalido", "beneficiario", 1, t0, False),
        ]
