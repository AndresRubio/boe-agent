"""La merma de una ventana: cuándo se confirma, desde dónde se mide y cuántas
lápidas deja pasar el conductor (`comandos/proyeccion.py`)."""

from datetime import date, datetime, timedelta, timezone

import pytest

from boe_agent.comandos import proyeccion
from boe_agent.comandos.proyeccion import (
    ESPERA_PARA_CONFIRMAR,
    ancla_de_la_merma,
    lapidas_consentidas,
    merma_confirmada,
    proyectar_ventana,
)
from boe_agent.db import concesiones_versionadas, conteos, mermas, paginas_redactadas
from boe_agent.db.concesiones_versionadas import ProcedenciaL0
from boe_agent.db.conteos import TotalObservado
from boe_agent.db.mermas import RecorteProyectado
from boe_agent.db.paginas_redactadas import Declaracion
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica

from tests.apoyo import servidor_concesiones
from tests.apoyo.dia_en_l0 import (
    INSTANTE_L0,
    PAGE_SIZE,
    SOURCE_URL_BASE,
    VENTANA_PEQUENA,
    cargar_dia_pequeno_en_l0,
    cargar_taxonomia_instrumentos,
    concesion_de_prueba,
    rechazo_inesperado,
    ultima_pagina_de,
)


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


class TestMermaConfirmada:
    """`merma_confirmada` (diseño B6 §2.2), la regla pura: una observación
    completa del libro declara el total del recorte `ESPERA_PARA_CONFIRMAR` o más
    después de su página más nueva."""

    T0 = datetime(2026, 11, 14, 8, 0, tzinfo=timezone.utc)
    DECLARACION = Declaracion(total_elements=1, observada_en=T0, total_anterior=10)

    def _fila(self, despues: timedelta, total: int | None, accion: str = conteos.ACCION_SIN_CAMBIOS):
        return TotalObservado(self.T0 + despues, total, accion)

    def test_la_espera_son_doce_horas(self):
        """La cifra del diseño (DB6-3): 24 h perdería a un re-barrido diario que
        arranca unos minutos antes que el de ayer."""
        assert ESPERA_PARA_CONFIRMAR == timedelta(hours=12)

    def test_una_sonda_con_el_mismo_total_doce_horas_despues_confirma(self):
        assert merma_confirmada(self.DECLARACION, [self._fila(timedelta(hours=13), 1)])

    def test_justo_a_las_doce_horas_confirma_y_un_segundo_antes_no(self):
        justo = self._fila(ESPERA_PARA_CONFIRMAR, 1)
        antes = self._fila(ESPERA_PARA_CONFIRMAR - timedelta(seconds=1), 1)
        assert merma_confirmada(self.DECLARACION, [justo])
        assert not merma_confirmada(self.DECLARACION, [antes])

    def test_la_unica_sonda_posterior_demasiado_pronto_no_confirma(self):
        assert not merma_confirmada(self.DECLARACION, [self._fila(timedelta(minutes=1), 1)])

    def test_confirman_las_tres_acciones_completas_y_no_el_fallo(self):
        """DB6-13: sólo una observación completa confirma. Un `fallo` con el
        mismo total no basta: su recorrido no escribió nada o no terminó."""
        for accion in (conteos.ACCION_SIN_CAMBIOS, conteos.ACCION_REPAGINADA, conteos.ACCION_INGERIDA):
            assert merma_confirmada(self.DECLARACION, [self._fila(timedelta(hours=13), 1, accion)])
        fallo = self._fila(timedelta(hours=13), 1, conteos.ACCION_FALLO)
        assert not merma_confirmada(self.DECLARACION, [fallo])

    def test_el_conjunto_de_acciones_que_confirman_es_el_del_libro(self):
        """Una sola definición (`conteos.ACCIONES_COMPLETAS`), también para lo que
        caduca un 0 aceptado (`db/mermas.py`): no dos conjuntos que puedan divergir."""
        assert proyeccion.ACCIONES_QUE_CONFIRMAN is conteos.ACCIONES_COMPLETAS
        assert conteos.ACCIONES_COMPLETAS == {
            conteos.ACCION_SIN_CAMBIOS, conteos.ACCION_REPAGINADA, conteos.ACCION_INGERIDA
        }

    def test_una_fila_con_otro_total_no_bloquea(self):
        """El parpadeo que la revisión encontró (S-1): una fila con otro total no
        impide que una posterior confirme."""
        filas = [
            self._fila(timedelta(hours=1), 3, conteos.ACCION_FALLO),
            self._fila(timedelta(hours=13), 5),
            self._fila(timedelta(hours=25), 1),
        ]
        assert merma_confirmada(self.DECLARACION, filas)
        assert not merma_confirmada(self.DECLARACION, filas[:2])

    def test_una_fila_sin_total_no_cuenta(self):
        fallida = self._fila(timedelta(hours=13), None, conteos.ACCION_FALLO)
        buena = self._fila(timedelta(hours=14), 1)
        assert not merma_confirmada(self.DECLARACION, [fallida])
        assert merma_confirmada(self.DECLARACION, [fallida, buena])

    def test_sin_declaracion_o_sin_filas_no_confirma(self):
        assert not merma_confirmada(None, [self._fila(timedelta(hours=13), 1)])
        assert not merma_confirmada(self.DECLARACION, [])


class TestAnclaDeLaMerma:
    """`ancla_de_la_merma` (diseño B6 §2.2, DB6-11): el recorte que leyó la última
    proyección confirmada y, sin él, el total anterior de L0."""

    T0 = TestMermaConfirmada.T0

    def test_manda_el_ultimo_recorte_proyectado(self):
        declaracion = Declaracion(total_elements=1, observada_en=self.T0, total_anterior=10)
        assert ancla_de_la_merma(RecorteProyectado(200, self.T0), declaracion) == 200

    def test_sin_recorte_proyectado_es_el_total_anterior(self):
        declaracion = Declaracion(total_elements=1, observada_en=self.T0, total_anterior=10)
        assert ancla_de_la_merma(None, declaracion) == 10
        sin_anterior = declaracion._replace(total_anterior=None)
        assert ancla_de_la_merma(None, sin_anterior) is None
        assert ancla_de_la_merma(None, None) is None


class TestLapidasConsentidas:
    """`lapidas_consentidas` (diseño B6 §2.2), la cota pura: el ancla menos el total
    del recorte cuando la merma está confirmada y el ancla es mayor, y 0 si no."""

    T0 = TestMermaConfirmada.T0

    def _sonda(self, total: int) -> list[TotalObservado]:
        return [TotalObservado(self.T0 + timedelta(hours=13), total, conteos.ACCION_SIN_CAMBIOS)]

    def _declaracion(self, total: int) -> Declaracion:
        return Declaracion(total_elements=total, observada_en=self.T0, total_anterior=None)

    def test_las_secuencias_del_diseno(self):
        """10, 3 y 5 antes de confirmar da 5; 100, 10 y 8 da 92; 300, 100 y 200
        aplicados y después 190 da 10: el ancla es lo último que se proyectó."""
        assert lapidas_consentidas(self._declaracion(5), 10, self._sonda(5)) == 5
        assert lapidas_consentidas(self._declaracion(8), 100, self._sonda(8)) == 92
        assert lapidas_consentidas(self._declaracion(190), 200, self._sonda(190)) == 10

    def test_sin_confirmar_es_cero(self):
        declaracion = self._declaracion(1)
        assert lapidas_consentidas(declaracion, 10, []) == 0
        pronto = [TotalObservado(self.T0 + timedelta(minutes=1), 1, conteos.ACCION_SIN_CAMBIOS)]
        assert lapidas_consentidas(declaracion, 10, pronto) == 0
        assert lapidas_consentidas(declaracion, 10, self._sonda(5)) == 0

    def test_sin_ancla_o_sin_bajada_es_cero(self):
        """Una ventana cuyo total no bajó desde la última proyección conserva sus
        dos guardas por muchas sondas que coincidan."""
        assert lapidas_consentidas(None, 10, self._sonda(1)) == 0
        for ancla in (None, 1, 0):
            assert lapidas_consentidas(self._declaracion(1), ancla, self._sonda(1)) == 0, ancla
        assert lapidas_consentidas(self._declaracion(1), 2, self._sonda(1)) == 1


@pytest.mark.db
class TestVentanaMenguada:
    """La red que acompaña al arreglo de Critical 1, hermana de
    `taxonomias.LoteMenguado`: `ids_cuarentenados` cierra **el mecanismo
    que se midió**, y esto cierra el tamaño del daño venga por donde
    venga. Es la diferencia entre arreglar el caso conocido y vigilar la
    propiedad."""

    def test_un_dia_que_pierde_casi_todo_no_se_entierra(self, conn):
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)

        with pytest.raises(concesiones_versionadas.VentanaMenguada) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "9 de las 10" in str(excinfo.value)
        # Y no se escribe nada: la ventana se queda como estaba, con sus
        # diez vigentes, no con una.
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def _sondar(
        self,
        conn,
        *,
        visto: datetime,
        despues: timedelta,
        total: int,
        accion: str = conteos.ACCION_SIN_CAMBIOS,
        error_accion: str | None = None,
    ) -> None:
        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=accion,
            total_elements=total,
            error_accion=error_accion,
            observado_en=visto + despues,
        )
        conn.commit()

    def test_una_merma_confirmada_pone_sus_lapidas(self, conn):
        """Diseño B6 §2.2: el recorrido propio es la primera observación y una
        sonda 13 h después que declara lo mismo, la segunda."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        visto = ultima_pagina_de(conn, VENTANA_PEQUENA)
        self._sondar(conn, visto=visto, despues=timedelta(minutes=1), total=1)
        self._sondar(conn, visto=visto, despues=timedelta(hours=13), total=1)

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 9
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 1

    @pytest.mark.parametrize(
        ("cuantos", "horas", "lapidas"),
        [
            pytest.param(1, 13, 9, id="encoge_otra_vez"),
            pytest.param(5, 25, 5, id="se_recupera_en_parte"),
        ],
    )
    def test_un_dia_que_cambia_antes_de_confirmar_se_mide_desde_lo_proyectado(
        self, conn, cuantos, horas, lapidas
    ):
        """10, luego 3 sin confirmar, luego `cuantos` antes de que se confirmase
        el 3. La observación anterior sólo dice 3, pero el ancla es lo que leyó
        la última proyección (10), así que las lápidas que L1 necesita entran y
        el día no se queda atascado (diseño B6 §2.2)."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=3)
        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=cuantos)
        self._sondar(
            conn,
            visto=ultima_pagina_de(conn, VENTANA_PEQUENA),
            despues=timedelta(hours=horas),
            total=cuantos,
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == lapidas
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == cuantos

    def test_una_fila_fallida_con_otro_total_no_bloquea_la_confirmacion(self, conn):
        """Revisión de B6, S-1: 10 a 1. Una hora después la fuente parpadea a 3 y
        el recorrido de ese 3 falla en su primera petición, así que L0 no cambia y
        el libro guarda un `fallo` con 3. La fuente vuelve a 1. Sólo las
        observaciones completas confirman (diseño B6 §2.2, DB6-13): el `fallo` ni
        confirma ni bloquea, y la sonda de 25 h confirma la merma."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        visto = ultima_pagina_de(conn, VENTANA_PEQUENA)
        self._sondar(
            conn, visto=visto, despues=timedelta(minutes=1), total=1,
            accion=conteos.ACCION_REPAGINADA,
        )
        self._sondar(
            conn, visto=visto, despues=timedelta(hours=1), total=3,
            accion=conteos.ACCION_FALLO, error_accion="ClienteParado: tope",
        )
        self._sondar(conn, visto=visto, despues=timedelta(hours=25), total=1)

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 9
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 1

    def test_una_sonda_posterior_con_otro_total_frena_la_confirmacion(self, conn):
        """Revisión de puerta de B6, SF-1: 10 a 4. Una sonda 13 h después confirma
        el 4, pero a las 20 h la fuente vuelve a declarar 10 y su recorrido falla,
        así que L0 no cambia y el libro guarda un `fallo` con 10. Lo último que dijo
        la fuente es 10: la merma no se aplica (diseño B6 §2.2). Cuando una
        observación completa más nueva vuelve a decir 4, sí."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=4)
        visto = ultima_pagina_de(conn, VENTANA_PEQUENA)
        self._sondar(conn, visto=visto, despues=timedelta(hours=13), total=4)
        self._sondar(
            conn, visto=visto, despues=timedelta(hours=20), total=10,
            accion=conteos.ACCION_FALLO, error_accion="ClienteParado: tope",
        )

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

        self._sondar(conn, visto=visto, despues=timedelta(hours=37), total=4)
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).lapidas == 6

    def test_tras_una_merma_aplicada_un_entierro_de_nuestro_lado_vuelve_a_lanzar(
        self, conn
    ):
        """Revisión de B6, S-3: 10 a 1, confirmada y aplicada. Un mes después, con
        L0 igual, L1 sostiene cinco versiones de otros `id` bajo ese día (un
        entierro que viene de nuestro lado). La proyección que aplicó la merma
        dejó el ancla en 1, así que la cota vuelve a 0 y `VentanaMenguada` salta
        (diseño B6 §2.2)."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        visto = ultima_pagina_de(conn, VENTANA_PEQUENA)
        self._sondar(conn, visto=visto, despues=timedelta(hours=13), total=1)
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).lapidas == 9
        ajenas = [
            concesion_de_prueba(
                id_=900_000_000 + i, fecha_concesion=date.fromisoformat(VENTANA_PEQUENA)
            )
            for i in range(5)
        ]
        concesiones_versionadas.guardar_concesiones(
            conn,
            ventana=VENTANA_PEQUENA,
            concesiones=ajenas,
            procedencia_por_id={
                c.id: ProcedenciaL0("https://fixture/manual", INSTANTE_L0) for c in ajenas
            },
            cuarentenar=rechazo_inesperado,
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()
        self._sondar(conn, visto=visto, despues=timedelta(days=30), total=1)

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert {f["id"] for f in concesiones_versionadas.vigentes(
            conn, ventana=VENTANA_PEQUENA
        )} == {c.id for c in ajenas}

    def test_la_cota_parte_de_lo_ultimo_proyectado_y_no_del_mayor_dia_visto(self, conn):
        """Diseño B6 §2.2: 10, luego 2 (confirmada y aplicada), luego 9 (crece y se
        proyecta), luego ninguna organización y una persona física (total 1). El
        ancla es 9, lo que leyó la última proyección, así que la cota es 8 y el
        lote vacío sobre nueve vigentes se rechaza. El mayor día visto, 10, habría
        dado 9 y lo habría enterrado todo."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=2)
        self._sondar(
            conn, visto=ultima_pagina_de(conn, VENTANA_PEQUENA), despues=timedelta(hours=13), total=2
        )
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).lapidas == 8
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=9)
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).nuevas == 7
        self._guardar_pagina_sin_organizaciones(conn, descartados=1)
        self._sondar(
            conn, visto=ultima_pagina_de(conn, VENTANA_PEQUENA), despues=timedelta(hours=13), total=1
        )

        with pytest.raises(concesiones_versionadas.LoteVacio) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "admite 8 lápida(s)" in str(excinfo.value)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 9

    def _recortes_anotados(self, conn) -> list[tuple[int, datetime]]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT total_elements, observada_en FROM recorte_proyectado "
                "WHERE ventana = %s ORDER BY id",
                (VENTANA_PEQUENA,),
            )
            filas = cur.fetchall()
        conn.rollback()
        return filas

    def test_cada_proyeccion_confirmada_anota_su_recorte_una_vez(self, conn):
        """Diseño B6 §2.2: la proyección anota el recorte que leyó, y proyectar el
        mismo L0 otra vez no escribe otra fila."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        primera = ultima_pagina_de(conn, VENTANA_PEQUENA)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert self._recortes_anotados(conn) == [(10, primera)]

        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=9)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        segunda = ultima_pagina_de(conn, VENTANA_PEQUENA)
        assert self._recortes_anotados(conn) == [(10, primera), (9, segunda)]
        assert mermas.ultimo_recorte_proyectado(
            conn, ventana=VENTANA_PEQUENA
        ) == RecorteProyectado(9, segunda)

    def test_una_proyeccion_que_no_se_confirma_no_anota_su_recorte(self, conn):
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert [total for total, _ in self._recortes_anotados(conn)] == [10]

    def test_un_recorte_sin_organizaciones_tambien_se_anota(self, conn):
        """El camino del lote vacío anota su recorte igual que el otro: una
        ventana sólo de personas físicas sobre una L1 vacía."""
        self._guardar_pagina_sin_organizaciones(conn, descartados=3)

        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert [total for total, _ in self._recortes_anotados(conn)] == [3]

    def test_una_merma_de_uno_confirmada_no_apaga_la_guarda_ante_un_entierro_mayor(
        self, conn
    ):
        """El defecto que la cota cierra (revisión final de B6): el día encogió en
        UN registro (11 a 10) y la sonda lo confirmó, pero L1 sostiene doce
        versiones de otros `id` que el lote no trae. Ninguna proyección ha anotado
        el recorte, así que el ancla es el total anterior de L0 (11) y la cota es
        una lápida: enterrarlas sigue siendo `VentanaMenguada` (diseño B6 §2.2)."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=11)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        ajenas = [
            concesion_de_prueba(
                id_=900_000_000 + i, fecha_concesion=date.fromisoformat(VENTANA_PEQUENA)
            )
            for i in range(12)
        ]
        concesiones_versionadas.guardar_concesiones(
            conn,
            ventana=VENTANA_PEQUENA,
            concesiones=ajenas,
            procedencia_por_id={
                c.id: ProcedenciaL0("https://fixture/manual", INSTANTE_L0) for c in ajenas
            },
            cuarentenar=rechazo_inesperado,
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()
        self._sondar(
            conn,
            visto=ultima_pagina_de(conn, VENTANA_PEQUENA),
            despues=timedelta(hours=13),
            total=10,
        )

        with pytest.raises(concesiones_versionadas.VentanaMenguada) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "admite 1 lápida(s)" in str(excinfo.value)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 12

    def test_una_merma_vista_una_vez_no_entierra(self, conn):
        """Sólo la sonda de un minuto después: no hay segunda observación."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        visto = ultima_pagina_de(conn, VENTANA_PEQUENA)
        self._sondar(conn, visto=visto, despues=timedelta(minutes=1), total=1)

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_una_ventana_estable_con_una_sonda_tardia_sigue_sin_enterrarse(self, conn):
        """Sin ancla no hay merma (diseño B6 §2.2): L0 de la ventana tiene una sola
        observación y ninguna proyección ha anotado su recorte, así que una sonda
        13 h después que coincide no confirma nada, y el entierro que viene de
        nuestro lado (doce versiones vigentes de otros `id`) sigue parado."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        ajenas = [
            concesion_de_prueba(
                id_=900_000_000 + i, fecha_concesion=date.fromisoformat(VENTANA_PEQUENA)
            )
            for i in range(12)
        ]
        concesiones_versionadas.guardar_concesiones(
            conn,
            ventana=VENTANA_PEQUENA,
            concesiones=ajenas,
            procedencia_por_id={
                c.id: ProcedenciaL0("https://fixture/manual", INSTANTE_L0) for c in ajenas
            },
            cuarentenar=rechazo_inesperado,
            ids_cuarentenados=(),
            lapidas_consentidas=0,
        )
        conn.commit()
        self._sondar(
            conn,
            visto=ultima_pagina_de(conn, VENTANA_PEQUENA),
            despues=timedelta(hours=13),
            total=10,
        )

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 12

    def _dejar_la_ventana_con_solo_personas_fisicas(
        self, conn, *, descartados: int, antes: int = 0
    ) -> None:
        """L1 con diez vigentes y después una observación más nueva de L0 sin
        ningún registro de organización: `descartados` personas físicas, el total
        cuadra y el recorte se lee como una lista vacía. `antes` son las personas
        físicas que la observación anterior declaraba además de las diez
        organizaciones: de ellas depende cuántos registros menos declaró la fuente."""
        cargar_dia_pequeno_en_l0(
            conn, ventana=VENTANA_PEQUENA, cuantos=10, descartados=antes
        )
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        self._guardar_pagina_sin_organizaciones(conn, descartados=descartados)

    def _guardar_pagina_sin_organizaciones(self, conn, *, descartados: int) -> None:
        """Una observación nueva de la única página de la ventana con sólo
        `descartados` personas físicas: el recorte cuadra y se lee vacío."""
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_PEQUENA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=descartados,
            registros=[],
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )
        conn.commit()

    def test_un_dia_que_se_queda_sin_organizaciones_y_se_confirma_pone_todas_sus_lapidas(
        self, conn
    ):
        # De 13 registros declarados (diez organizaciones y tres personas) a 3:
        # la fuente declaró diez menos, tantas como lápidas pide el lote vacío.
        self._dejar_la_ventana_con_solo_personas_fisicas(
            conn, descartados=3, antes=3
        )
        self._sondar(
            conn,
            visto=ultima_pagina_de(conn, VENTANA_PEQUENA),
            despues=timedelta(hours=13),
            total=3,
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 10
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA) == []

    def test_un_dia_que_se_queda_sin_organizaciones_con_altas_a_la_vez_sigue_lanzando(
        self, conn
    ):
        """La merma confirmada es de 7 (de 10 a 3 registros declarados) y el lote
        vacío enterraría las diez versiones vigentes: una merma mezclada con
        altas no cabe en la cota y espera a una persona."""
        self._dejar_la_ventana_con_solo_personas_fisicas(conn, descartados=3)
        self._sondar(
            conn,
            visto=ultima_pagina_de(conn, VENTANA_PEQUENA),
            despues=timedelta(hours=13),
            total=3,
        )

        with pytest.raises(concesiones_versionadas.LoteVacio) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "admite 7 lápida(s)" in str(excinfo.value)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_dia_que_se_queda_sin_organizaciones_sin_confirmar_lanza_lote_vacio(
        self, conn
    ):
        self._dejar_la_ventana_con_solo_personas_fisicas(conn, descartados=3)

        with pytest.raises(concesiones_versionadas.LoteVacio):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_una_desaparicion_ordinaria_sigue_poniendo_su_lapida(self, conn):
        """La otra mitad, sin la cual la guarda sería inútil por
        estridente: un registro que la fuente deja de publicar es el caso
        ORDINARIO de esta unidad y tiene que seguir enterrándose."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=9)
        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.lapidas == 1
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 9

    def test_el_suelo_esta_derivado_del_umbral_y_no_elegido(self):
        """`MINIMO_PARA_JUZGAR_MERMA` no es un número redondo puesto a
        ojo: por debajo de él, UNA sola lápida -- el caso ordinario de
        arriba -- ya incumpliría el umbral, y la guarda rechazaría el
        funcionamiento normal en vez de una anomalía. Si alguien mueve
        `UMBRAL_MERMA` sin mover el suelo, esto se pone rojo."""
        suelo = concesiones_versionadas.MINIMO_PARA_JUZGAR_MERMA
        # La aritmética es la de la guarda, tal cual (`supervivientes >=
        # UMBRAL * vigentes`), y no una reescritura algebraica: con
        # `1 - 0.8` de por medio, la reescritura da 0,9999... y diría que
        # no en el caso justo, que es el que aquí se está fijando.
        assert (suelo - 1) >= concesiones_versionadas.UMBRAL_MERMA * suelo, (
            "en el suelo, una sola lápida tiene que pasar la guarda"
        )
        assert not ((suelo - 1) - 1 >= concesiones_versionadas.UMBRAL_MERMA * (suelo - 1)), (
            "un escalón por debajo del suelo, una sola lápida ya la "
            "incumpliría: por eso el suelo está donde está"
        )


@pytest.mark.db
class TestUnDiaQueEncogeYRegresaAlTotalViejo:
    """Diseño B6 §2.1, la revisión de puerta (N-2). Un día de seis registros a
    `page_size=3` (a, b, c | d, e, f) encoge a tres y la merma se confirma: d, e
    y f quedan con lápida. Vuelve a seis con otros registros (x, y, z en la
    página 1) y el recorrido se corta tras la página 0. El recorte sería la
    página 0 nueva y la 1 de antes del encogimiento, que declara también seis y
    cuadra: d, e y f volverían como nuevas y x, y y z no se leerían nunca. La
    sonda siguiente declara seis, coincide con el recorte y no vuelve a pedir la
    página 1. El recorte se niega hasta que un recorrido completo escribe la 1."""

    def _organizaciones(self) -> list[dict]:
        return [
            {**r, "fechaConcesion": VENTANA_PEQUENA}
            for r in servidor_concesiones.registros_del_dia()
            if not es_persona_fisica(r)
        ]

    def _pagina(self, conn, *, pagina: int, total: int, registros: list[dict]) -> str:
        estado = paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_PEQUENA,
            page_size=3,
            pagina=pagina,
            total_elements=total,
            registros=registros,
            descartados=0,
            source_url=SOURCE_URL_BASE.format(pagina=pagina),
        )
        conn.commit()
        return estado

    def _vigente(self, conn, id_: int) -> bool:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM concesion WHERE id = %s AND valid_to IS NULL", (id_,)
            )
            (cuantas,) = cur.fetchone()
        conn.rollback()
        return cuantas == 1

    def _dia_encogido_y_confirmado(self, conn):
        """Seis proyectados; el día encoge a tres, una sonda 13 h después lo
        confirma y d, e y f se entierran. Devuelve `(abc, def, xyz)`."""
        orgs = self._organizaciones()
        abc, def_, xyz = orgs[0:3], orgs[3:6], orgs[6:9]
        cargar_taxonomia_instrumentos(conn)
        self._pagina(conn, pagina=0, total=6, registros=abc)
        self._pagina(conn, pagina=1, total=6, registros=def_)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        self._pagina(conn, pagina=0, total=3, registros=abc)
        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=3,
            error_accion=None,
            observado_en=ultima_pagina_de(conn, VENTANA_PEQUENA) + timedelta(hours=13),
        )
        conn.commit()
        assert proyectar_ventana(conn, ventana=VENTANA_PEQUENA).lapidas == 3
        assert not any(self._vigente(conn, r["id"]) for r in def_)
        return abc, def_, xyz

    def test_un_regreso_parcial_no_resucita_lo_retirado(self, conn):
        abc, def_, xyz = self._dia_encogido_y_confirmado(conn)

        self._pagina(conn, pagina=0, total=6, registros=abc)

        with pytest.raises(paginas_redactadas.CoberturaIrreconciliable):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert not any(self._vigente(conn, r["id"]) for r in def_)
        assert not any(self._vigente(conn, r["id"]) for r in xyz)
        assert all(self._vigente(conn, r["id"]) for r in abc)

    def test_el_recorrido_completo_lee_x_y_z_y_deja_d_e_f_con_su_lapida(self, conn):
        abc, def_, xyz = self._dia_encogido_y_confirmado(conn)
        self._pagina(conn, pagina=0, total=6, registros=abc)
        self._pagina(conn, pagina=1, total=6, registros=xyz)

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.nuevas == 3
        assert resultado.lapidas == 0
        assert all(self._vigente(conn, r["id"]) for r in abc + xyz)
        assert not any(self._vigente(conn, r["id"]) for r in def_)

    def test_si_vuelven_los_mismos_registros_el_recorrido_completo_los_devuelve(self, conn):
        """Si d, e y f vuelven de verdad (la página 1 idéntica a la de antes), el
        recorrido completo la re-observa (`redeclarada`, no `sin_cambios`) y la
        proyección los pone como nuevos: la regla no deja el día negado para
        siempre."""
        abc, def_, _ = self._dia_encogido_y_confirmado(conn)
        self._pagina(conn, pagina=0, total=6, registros=abc)
        assert self._pagina(conn, pagina=1, total=6, registros=def_) == "redeclarada"

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert resultado.nuevas == 3
        assert all(self._vigente(conn, r["id"]) for r in abc + def_)
