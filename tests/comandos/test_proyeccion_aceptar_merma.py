"""`--aceptar-merma`: la merma que acepta una persona, desde los argumentos hasta
la proyección que la aplica."""

from datetime import date, datetime, timedelta, timezone

import pytest

from boe_agent.comandos import proyeccion, proyeccion_de_corrida
from boe_agent.comandos.proyeccion import aceptacion_cubre_el_recorte, proyectar_ventana
from boe_agent.db import concesiones_versionadas, conteos, mermas, paginas_redactadas
from boe_agent.db.mermas import RecorteProyectado
from boe_agent.db.paginas_redactadas import Declaracion
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import TaxonomiaInstrumentosVacia

from tests.apoyo import servidor_concesiones
from tests.apoyo.conexiones import abrir_sin_cerrojo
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
from tests.apoyo.espia_sql import EspiaSQL


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


class TestAceptacionCubreElRecorte:
    """La parte pura de la aceptación de una persona (diseño B6 §2.3): sólo la del
    total del recorte cubre la merma entera."""

    T0 = datetime(2026, 9, 4, 8, tzinfo=timezone.utc)

    def _declaracion(self, total: int) -> Declaracion:
        return Declaracion(total, self.T0, None)

    def _aceptada(self, total: int) -> mermas.MermaAceptada:
        return mermas.MermaAceptada(total, self.T0 + timedelta(hours=1), "visto")

    def test_cubre_cuando_el_total_es_el_del_recorte(self):
        assert aceptacion_cubre_el_recorte(self._aceptada(4), self._declaracion(4), None)

    def test_no_cubre_otro_total_ni_sin_aceptacion_ni_sin_recorte(self):
        assert not aceptacion_cubre_el_recorte(self._aceptada(5), self._declaracion(4), None)
        assert not aceptacion_cubre_el_recorte(None, self._declaracion(4), None)
        assert not aceptacion_cubre_el_recorte(self._aceptada(4), None, None)

    def test_una_aceptacion_ya_gastada_no_cubre(self):
        """La proyección que aplicó la aceptación anotó su recorte con el mismo
        instante: desde ahí manda otra vez la regla automática."""
        aceptada = self._aceptada(4)
        assert not aceptacion_cubre_el_recorte(
            aceptada, self._declaracion(4), aceptada.aceptada_en
        )
        assert aceptacion_cubre_el_recorte(
            aceptada, self._declaracion(4), aceptada.aceptada_en - timedelta(seconds=1)
        )

    def test_una_aceptacion_de_cero_no_cubre_un_recorte_con_registros(self):
        """El día vacío no pasa por aquí: proyecta sin leer el recorte."""
        assert not aceptacion_cubre_el_recorte(self._aceptada(0), self._declaracion(4), None)


class TestAceptarMermaArgumentos:
    """`--aceptar-merma` valida sus argumentos **antes** de conectar: con el doble
    de `abrir` que falla, un uso incorrecto no toca ninguna base."""

    @pytest.mark.parametrize(
        "argumentos",
        [
            pytest.param(["--aceptar-merma"], id="solo_el_flag"),
            pytest.param(["--aceptar-merma", "2026-09-04", "4"], id="sin_motivo"),
            pytest.param(
                ["--aceptar-merma", "2026-09-04", "4", "visto", "de_mas"], id="argumento_de_mas"
            ),
            pytest.param(["--aceptar-merma", "2026-13-04", "4", "visto"], id="dia_imposible"),
            pytest.param(["--aceptar-merma", "ayer", "4", "visto"], id="dia_no_es_fecha"),
            pytest.param(
                ["--aceptar-merma", "2026-09-04", "cuatro", "visto"], id="total_no_numerico"
            ),
            pytest.param(["--aceptar-merma", "2026-09-04", "-3", "visto"], id="total_negativo"),
            pytest.param(["--aceptar-merma", "2026-09-04", "4.5", "visto"], id="total_decimal"),
            pytest.param(["--aceptar-merma", "2026-09-04", "4", "   "], id="motivo_en_blanco"),
        ],
    )
    def test_un_uso_incorrecto_sale_sin_conectar(self, monkeypatch, argumentos):
        def no_conectar():
            raise AssertionError("no debería haber conectado")

        monkeypatch.setattr(proyeccion, "abrir", no_conectar)
        monkeypatch.setattr("sys.argv", ["proyeccion", *argumentos])

        with pytest.raises(SystemExit) as excinfo:
            proyeccion._main()

        assert excinfo.value.code not in (0, None)

    def test_un_uso_correcto_se_lee_entero(self):
        assert proyeccion._argumentos_de_aceptar_merma(
            ["--aceptar-merma", "2026-09-04", "4", "  lo vi en la web  "]
        ) == ("2026-09-04", 4, "lo vi en la web")
        assert proyeccion._argumentos_de_aceptar_merma(
            ["--aceptar-merma", "2026-09-04", "0", "vacío"]
        ) == ("2026-09-04", 0, "vacío")

    def test_otra_orden_no_es_suya(self):
        assert proyeccion._argumentos_de_aceptar_merma(["2026-09-01", "2026-09-12"]) is None
        assert proyeccion._argumentos_de_aceptar_merma(["--reprocesar-cuarentena"]) is None
        assert proyeccion._argumentos_de_aceptar_merma([]) is None


def _cargar_ids_en_l0(conn, *, ventana: str, posiciones: list[int]) -> list[int]:
    """Una observación nueva de la única página de `ventana` con los registros de
    organización del fixture que están en `posiciones` (su `fechaConcesion`
    reescrita a `ventana`): a diferencia de `cargar_dia_pequeno_en_l0`, deja
    elegir qué `id` entran, así que un día puede perder unos y ganar otros."""
    organizaciones = [
        {**r, "fechaConcesion": ventana}
        for r in servidor_concesiones.registros_del_dia()
        if not es_persona_fisica(r)
    ]
    registros = [organizaciones[i] for i in posiciones]
    paginas_redactadas.guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=ventana,
        page_size=PAGE_SIZE,
        pagina=0,
        total_elements=len(registros),
        registros=registros,
        descartados=0,
        source_url=SOURCE_URL_BASE.format(pagina=0),
    )
    conn.commit()
    return [r["id"] for r in registros]


def _filas_de(conn, tabla: str, ventana: str = VENTANA_PEQUENA) -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {tabla} WHERE ventana = %s", (ventana,))
        (cuantas,) = cur.fetchone()
    conn.rollback()
    return cuantas


def _filas_de_versiones(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM concesion")
        (cuantas,) = cur.fetchone()
    conn.rollback()
    return cuantas


@pytest.mark.db
class TestAceptarMerma:
    """Diseño B6 §2.3: lo que la regla automática no aplica solo lo aplica una
    persona, con `aceptar_merma_y_proyectar` -- la fila de `merma_aceptada` y la
    proyección en una transacción."""

    def _un_dia_de_diez_que_pierde_seis_y_gana_dos(self, conn) -> list[int]:
        """L1 con los diez primeros registros. Luego la fuente publica cuatro: dos
        de los de antes y dos que no estaban. Con el ancla en 10, una merma de seis
        registros declarados no cubre las ocho lápidas que pide el lote."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        return _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 10, 11])

    def _confirmar_la_merma(self, conn, *, total: int) -> None:
        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=total,
            error_accion=None,
            observado_en=ultima_pagina_de(conn, VENTANA_PEQUENA) + timedelta(hours=13),
        )
        conn.commit()

    def _el_libro_dice(
        self,
        conn,
        *,
        accion: str,
        total: int | None = None,
        error: str | None = None,
        error_accion: str | None = None,
        despues_de_la_pagina: timedelta = timedelta(minutes=1),
    ) -> None:
        """Una fila del libro de VENTANA_PEQUENA observada `despues_de_la_pagina`
        de la última página de L0 (en negativo, antes)."""
        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=accion,
            total_elements=total,
            error=error,
            error_accion=error_accion,
            observado_en=ultima_pagina_de(conn, VENTANA_PEQUENA) + despues_de_la_pagina,
        )
        conn.commit()

    def _la_fuente_dio_cero(self, conn) -> None:
        """Lo que anota el barrido cuando la sonda declara 0 sobre un día que L0
        ya guarda: un `fallo` sin total cuyo error es `VentanaVacia`."""
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_FALLO,
            error=f"{bdns.VentanaVacia.__name__}: la fuente declara 0 registros",
        )

    def _un_dia_de_diez_proyectado(self, conn) -> None:
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

    def test_una_merma_por_encima_de_su_cota_no_se_aplica_sin_aceptacion(self, conn):
        """Hasta una merma confirmada por la regla (cota 6) deja fuera las ocho
        lápidas: mezcla bajas con altas, y espera a una persona."""
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        self._confirmar_la_merma(conn, total=4)

        with pytest.raises(concesiones_versionadas.VentanaMenguada) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert "admite 6 lápida(s)" in str(excinfo.value)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10
        assert _filas_de(conn, "merma_aceptada") == 0

    def test_aceptada_en_el_total_del_recorte_se_proyecta_con_sus_lapidas(self, conn):
        ids = self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        self._confirmar_la_merma(conn, total=4)
        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="lo vi en la web"
        )

        assert (resultado.lapidas, resultado.nuevas, resultado.sin_cambios) == (8, 2, 2)
        assert {f["id"] for f in concesiones_versionadas.vigentes(
            conn, ventana=VENTANA_PEQUENA
        )} == set(ids)
        aceptada = mermas.ultima_merma_aceptada(conn, ventana=VENTANA_PEQUENA)
        assert (aceptada.total_elements, aceptada.motivo) == (4, "lo vi en la web")
        # El ancla pasa a ser el recorte que leyó la proyección.
        assert mermas.ultimo_recorte_proyectado(
            conn, ventana=VENTANA_PEQUENA
        ) == RecorteProyectado(4, ultima_pagina_de(conn, VENTANA_PEQUENA))

    def test_la_aceptacion_se_gasta_y_un_entierro_posterior_vuelve_a_lanzar(self, conn):
        """Tras la proyección aceptada, L0 no cambia y aparecen bajo el día cinco
        versiones vigentes de otros `id` (un entierro de nuestro lado). La
        aceptación ya se gastó: la cota vuelve a ser la automática, 0, y
        `VentanaMenguada` para el entierro (diseño B6 §2.3)."""
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto"
        )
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
                c.id: concesiones_versionadas.ProcedenciaL0("https://fixture/manual", INSTANTE_L0)
                for c in ajenas
            },
            cuarentenar=rechazo_inesperado,
            ids_cuarentenados=(),
            # La siembra entierra las cuatro de verdad: L1 queda con cinco ajenas,
            # y la proyección siguiente tiene que enterrar las cinco para poner
            # las cuatro de L0.
            lapidas_consentidas=4,
        )
        conn.commit()

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 5

    def test_un_recorte_que_ya_es_el_ancla_no_se_acepta(self, conn):
        """Nada que aceptar: L1 ya refleja el recorte vigente, y la aceptación no se
        gastaría nunca porque la proyección no anotaría nada nuevo."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        with pytest.raises(proyeccion.AceptacionInvalida, match="no hay merma que aceptar"):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=10, motivo="visto"
            )

        assert _filas_de(conn, "merma_aceptada") == 0

    def test_la_tuberia_vuelve_a_proyectar_un_cero_que_caduco(self, conn):
        """Revisión de puerta de B6, SF-2: la fuente dice 0, una persona lo acepta y
        el día se entierra. La fuente vuelve con los mismos diez: la sonda coincide
        con el recorte viejo de L0 y anota `sin_cambios` sin recorrer, así que L0
        no se mueve y el 0 caduca por el libro. La proyección de la tubería tiene
        que elegir el día igualmente (`mermas.ventanas_con_cero_caducado`) y las
        diez vuelven como `nuevas` (diseño B6 §2.3)."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        conteos.registrar_observacion(
            conn, ventana=VENTANA_PEQUENA, accion=conteos.ACCION_FALLO,
            error="VentanaVacia: la fuente declara 0 registros",
            observado_en=ultima_pagina_de(conn, VENTANA_PEQUENA) + timedelta(hours=1),
        )
        conn.commit()
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="la web lo da vacío"
        )
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA) == []
        aceptada = mermas.ultima_merma_aceptada(conn, ventana=VENTANA_PEQUENA)
        conteos.registrar_observacion(
            conn, ventana=VENTANA_PEQUENA, accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=10, observado_en=aceptada.aceptada_en + timedelta(hours=24),
        )
        conn.commit()
        assert mermas.ventanas_con_cero_caducado(conn) == [VENTANA_PEQUENA]
        conn.rollback()

        hecha = proyeccion_de_corrida.proyectar_fuente(
            conn, "bdns", empezada_en=aceptada.aceptada_en + timedelta(hours=25)
        )

        assert VENTANA_PEQUENA not in hecha.sin_proyectar
        assert hecha.cuentas.get("nuevas") == 10
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10
        # Y sale de la lista: el ancla ya es el recorte que se leyó.
        assert mermas.ventanas_con_cero_caducado(conn) == []

    def test_un_cero_que_sigue_valiendo_no_se_vuelve_a_proyectar(self, conn):
        """Mientras el 0 vale, la tubería no lo elige por esta vía."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        conteos.registrar_observacion(
            conn, ventana=VENTANA_PEQUENA, accion=conteos.ACCION_VACIA,
            error="VentanaVacia: la fuente declara 0 registros",
            observado_en=ultima_pagina_de(conn, VENTANA_PEQUENA) + timedelta(hours=1),
        )
        conn.commit()
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="la web lo da vacío"
        )

        assert mermas.ventanas_con_cero_caducado(conn) == []

    def test_proyectar_lee_la_aceptacion_y_nunca_la_escribe(self, conn):
        """Una proyección corriente después del comando sigue sin escribir nada y
        no añade filas a `merma_aceptada`."""
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto"
        )

        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert _filas_de(conn, "merma_aceptada") == 1

    def test_una_aceptacion_mas_vieja_que_la_ultima_pagina_de_l0_no_se_aplica(self, conn):
        """La persona vio el 4; después la fuente sirvió otro contenido para el día.
        Lo que no vio no se acepta: vuelve a hablar el recorte y lanza como antes."""
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        mermas.aceptar_merma(conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto")
        conn.commit()
        _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 10, 12])

        with pytest.raises(concesiones_versionadas.VentanaMenguada):
            proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_dia_aceptado_vacio_entierra_todo_aunque_l0_guarde_registros(self, conn):
        self._un_dia_de_diez_proyectado(conn)
        self._la_fuente_dio_cero(conn)

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="la web lo da vacío"
        )

        assert (resultado.lapidas, resultado.leidos) == (10, 0)
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA) == []
        assert paginas_redactadas.leer_ventana(conn, ventana=VENTANA_PEQUENA), (
            "la premisa: L0 sigue guardando el día viejo"
        )
        # El ancla es el día vacío, con el instante de la aceptación.
        ancla = mermas.ultimo_recorte_proyectado(conn, ventana=VENTANA_PEQUENA)
        assert ancla == RecorteProyectado(
            0, mermas.ultima_merma_aceptada(conn, ventana=VENTANA_PEQUENA).aceptada_en
        )

    def test_un_dia_aceptado_vacio_no_se_vuelve_a_escribir_al_reproyectar(
        self, conn, monkeypatch
    ):
        self._un_dia_de_diez_proyectado(conn)
        self._la_fuente_dio_cero(conn)
        proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="vacío"
        )
        versiones = _filas_de_versiones(conn)
        espia = EspiaSQL(monkeypatch)

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert (resultado.lapidas, resultado.nuevas, resultado.corregidas) == (0, 0, 0)
        assert espia.escrituras() == []
        assert _filas_de_versiones(conn) == versiones
        assert _filas_de(conn, "recorte_proyectado") == 2  # el 10 de antes y el 0 aceptado

    def test_un_cero_aceptado_caduca_cuando_la_fuente_vuelve_con_los_mismos_registros(
        self, conn
    ):
        """BDNS falla y declara 0 un día que L0 guarda; una persona lo mira durante el
        fallo y acepta el 0. BDNS se recupera con los mismos diez registros: la sonda
        coincide con el recorte viejo de L0, el barrido anota `sin_cambios` y no
        escribe ninguna página. La aceptación tiene que caducar con esa observación:
        proyectar otra vez trae los diez de vuelta (diseño B6 §2.3)."""
        self._un_dia_de_diez_proyectado(conn)
        self._la_fuente_dio_cero(conn)
        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="la web lo da vacío"
        )
        assert resultado.lapidas == 10
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA) == []

        conteos.registrar_observacion(
            conn,
            ventana=VENTANA_PEQUENA,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total_elements=10,
            observado_en=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        conn.commit()
        assert mermas.aceptacion_vigente(conn, ventana=VENTANA_PEQUENA) is None
        conn.rollback()

        vuelta = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert (vuelta.leidos, vuelta.nuevas) == (10, 10)
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_cero_no_se_acepta_en_un_dia_cuya_fuente_nunca_dijo_cero(self, conn):
        """En un día sano (el libro sólo dice `sin_cambios` con diez) un `0` enterraría
        el día entero por un error de dedo: se rechaza sin escribir nada."""
        self._un_dia_de_diez_proyectado(conn)
        self._el_libro_dice(conn, accion=conteos.ACCION_SIN_CAMBIOS, total=10)

        with pytest.raises(proyeccion.AceptacionInvalida, match="no declaró 0"):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="me equivoqué de día"
            )

        assert _filas_de(conn, "merma_aceptada") == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    @pytest.mark.parametrize(
        "ultima_fila",
        [
            pytest.param(None, id="el_libro_no_dice_nada_del_dia"),
            pytest.param(
                dict(accion=conteos.ACCION_FALLO, error="PaginacionIncompleta: faltan"),
                id="un_fallo_que_no_es_un_cero",
            ),
            pytest.param(
                dict(accion=conteos.ACCION_FALLO, total=10, error_accion="Timeout: x"),
                id="un_fallo_posterior_a_la_sonda_con_total",
            ),
            pytest.param(
                dict(
                    accion=conteos.ACCION_FALLO,
                    error=f"{bdns.VentanaVacia.__name__}: 0",
                    despues_de_la_pagina=-timedelta(hours=1),
                ),
                id="un_cero_anterior_a_la_ultima_pagina",
            ),
        ],
    )
    def test_un_cero_se_rechaza_si_la_ultima_fila_del_libro_no_lo_dice(self, conn, ultima_fila):
        self._un_dia_de_diez_proyectado(conn)
        if ultima_fila is not None:
            self._el_libro_dice(conn, **ultima_fila)

        with pytest.raises(proyeccion.AceptacionInvalida):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="visto"
            )

        assert _filas_de(conn, "merma_aceptada") == 0

    def test_manda_la_fila_mas_nueva_del_libro_y_no_un_cero_viejo(self, conn):
        """Un cero del libro seguido de una observación completa con registros: la
        fuente ya no dice 0."""
        self._un_dia_de_diez_proyectado(conn)
        self._la_fuente_dio_cero(conn)
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total=10,
            despues_de_la_pagina=timedelta(minutes=2),
        )

        with pytest.raises(proyeccion.AceptacionInvalida):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="visto"
            )

    def test_un_cero_se_acepta_con_una_sonda_vacia_del_libro(self, conn):
        self._un_dia_de_diez_proyectado(conn)
        self._el_libro_dice(
            conn, accion=conteos.ACCION_VACIA, error=f"{bdns.VentanaVacia.__name__}: 0"
        )

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="vacío"
        )

        assert resultado.lapidas == 10

    def test_un_cero_sin_nada_en_l0_se_acepta_como_hasta_ahora(self, conn):
        """Sin ninguna página de L0 no hay última página con la que comparar el libro:
        la aceptación se escribe, como antes de esta comprobación, y no entierra nada
        porque no hay nada que proyectar."""
        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=0, motivo="vacío"
        )

        assert (resultado.leidos, resultado.lapidas) == (0, 0)
        assert _filas_de(conn, "merma_aceptada") == 1

    def test_no_se_acepta_un_total_que_la_fuente_ya_desmintio(self, conn):
        """L1 guarda diez y un recorrido deja un recorte de cuatro. La sonda siguiente
        vuelve a ver diez y su recorrido falla (`fallo` con total diez, después del
        recorte): la última palabra de la fuente no es cuatro, y aceptarlo enterraría
        seis concesiones que sigue publicando (diseño B6 §2.3)."""
        self._un_dia_de_diez_proyectado(conn)
        _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 2, 3])
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_FALLO,
            total=10,
            error_accion="PaginacionIncompleta: x",
            despues_de_la_pagina=timedelta(hours=24),
        )

        with pytest.raises(proyeccion.AceptacionInvalida, match="declara 10"):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="ayer"
            )

        assert _filas_de(conn, "merma_aceptada") == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_total_que_la_ultima_observacion_con_total_confirma_se_acepta(self, conn):
        """La fila con total más nueva coincide con el recorte, aunque una anterior
        dijera otra cosa; y una posterior sin total (un `fallo` de sonda) no cuenta."""
        self._un_dia_de_diez_proyectado(conn)
        _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 2, 3])
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_FALLO,
            total=10,
            error_accion="Timeout: x",
            despues_de_la_pagina=timedelta(hours=1),
        )
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total=4,
            despues_de_la_pagina=timedelta(hours=2),
        )
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_FALLO,
            error="ErrorDeRed: x",
            despues_de_la_pagina=timedelta(hours=3),
        )

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto"
        )

        assert resultado.lapidas == 6

    def test_una_fila_con_otro_total_anterior_al_recorte_no_desmiente_la_aceptacion(self, conn):
        """La sonda que vio diez es anterior al recorrido que dejó el recorte de
        cuatro: el recorte es lo último que dijo la fuente."""
        self._un_dia_de_diez_proyectado(conn)
        self._el_libro_dice(
            conn,
            accion=conteos.ACCION_SIN_CAMBIOS,
            total=10,
            despues_de_la_pagina=-timedelta(hours=1),
        )
        _cargar_ids_en_l0(conn, ventana=VENTANA_PEQUENA, posiciones=[0, 1, 2, 3])

        resultado = proyeccion.aceptar_merma_y_proyectar(
            conn, ventana=VENTANA_PEQUENA, total_elements=4, motivo="visto"
        )

        assert resultado.lapidas == 6

    def test_un_total_que_no_es_el_del_recorte_ni_cero_se_rechaza_sin_escribir(self, conn):
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)

        with pytest.raises(proyeccion.AceptacionInvalida) as excinfo:
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=5, motivo="visto"
            )

        assert "declara 4" in str(excinfo.value)
        assert _filas_de(conn, "merma_aceptada") == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10

    def test_un_total_sobre_una_ventana_sin_l0_se_rechaza(self, conn):
        with pytest.raises(proyeccion.AceptacionInvalida):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=3, motivo="visto"
            )

        assert _filas_de(conn, "merma_aceptada") == 0

    def test_si_la_proyeccion_falla_la_aceptacion_tampoco_queda(self, conn):
        """Una transacción: aceptar el total del recorte pero que la proyección
        suba (aquí, sin taxonomía de instrumentos) deshace también la fila."""
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)

        with pytest.raises(TaxonomiaInstrumentosVacia):
            proyeccion.aceptar_merma_y_proyectar(
                conn, ventana=VENTANA_PEQUENA, total_elements=10, motivo="visto"
            )

        assert _filas_de(conn, "merma_aceptada") == 0

    def test_el_comando_proyecta_e_imprime_la_linea_de_la_ventana(
        self, conn, monkeypatch, capsys
    ):
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr(
            "sys.argv",
            ["proyeccion", "--aceptar-merma", VENTANA_PEQUENA, "4", "lo vi en la web"],
        )

        proyeccion._main()  # no lanza SystemExit: el código de salida es 0

        salida = capsys.readouterr().out
        assert salida.startswith(f"{VENTANA_PEQUENA}: 4 leídos, 2 nuevas, 2 sin_cambios")
        assert "8 lapidas" in salida
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 4

    def test_el_comando_rechazado_sale_distinto_de_cero_y_no_escribe(
        self, conn, monkeypatch
    ):
        self._un_dia_de_diez_que_pierde_seis_y_gana_dos(conn)
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr(
            "sys.argv", ["proyeccion", "--aceptar-merma", VENTANA_PEQUENA, "5", "visto"]
        )

        with pytest.raises(SystemExit) as excinfo:
            proyeccion._main()

        assert excinfo.value.code not in (0, None)
        assert "no se escribió nada" in str(excinfo.value)
        assert _filas_de(conn, "merma_aceptada") == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_PEQUENA)) == 10
