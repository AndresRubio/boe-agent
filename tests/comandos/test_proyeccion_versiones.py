"""Las versiones que escribe el conductor cuando un registro cambia de día, de
página o de parser."""

from datetime import date

import pytest

from boe_agent.comandos import proyeccion
from boe_agent.comandos.proyeccion import (
    ResultadoVentana,
    proyectar,
    proyectar_ventana,
    reprocesar_cuarentena,
)
from boe_agent.db import concesiones_versionadas, cuarentena, paginas_redactadas
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import es_persona_fisica

from tests.apoyo import servidor_concesiones
from tests.apoyo.dia_en_l0 import (
    SOURCE_URL_BASE,
    VENTANA,
    cargar_dia_pequeno_en_l0,
    cargar_fixture_en_l0,
    cargar_taxonomia_instrumentos,
    exigir_sustituida,
)
from tests.apoyo.registro import capturado


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


class TestDesplazadasEnElConductor:
    """RV-3 por el camino de verdad (diseño B6 §2.4 y §2.6): el mismo `id` en L0
    bajo dos días, el viejo observado antes, y una proyección a mano de todo el
    rango, dos veces. Antes de la unidad, cada pasada del rango escribía dos
    `corregida` por concesión (el día viejo la devolvía atrás y el nuevo la
    volvía a traer), según la lectura del código del diseño B6 §1.3: ninguna
    prueba fijó aquel comportamiento."""

    DIA_VIEJO = date(2026, 9, 4)
    DIA_NUEVO = date(2026, 9, 5)

    def _l0_con_la_misma_concesion_bajo_dos_dias(self, conn) -> int:
        (id_x,) = cargar_dia_pequeno_en_l0(conn, ventana=self.DIA_VIEJO.isoformat(), cuantos=1)
        cargar_dia_pequeno_en_l0(conn, ventana=self.DIA_NUEVO.isoformat(), cuantos=1)
        cargar_taxonomia_instrumentos(conn)
        return id_x

    def _versiones(self, conn) -> int:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM concesion")
            (cuantas,) = cur.fetchone()
        return cuantas

    @pytest.mark.db
    def test_una_segunda_proyeccion_a_mano_del_rango_no_escribe_nada(self, conn):
        id_x = self._l0_con_la_misma_concesion_bajo_dos_dias(conn)

        primera = proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)
        assert (primera["nuevas"], primera["corregidas"], primera["desplazadas"]) == (1, 1, 0)
        versiones = self._versiones(conn)
        assert versiones == 2

        por_ventana: list[ResultadoVentana] = []
        segunda = proyectar(
            conn, self.DIA_VIEJO, self.DIA_NUEVO, al_completar=por_ventana.append
        )

        assert segunda["corregidas"] == 0
        assert segunda["desplazadas"] == 1
        assert segunda["sin_cambios"] == 1
        assert segunda["nuevas"] == 0
        assert segunda["lapidas"] == 0
        assert self._versiones(conn) == versiones
        (vigente,) = concesiones_versionadas.vigentes(conn, ventana=self.DIA_NUEVO.isoformat())
        assert vigente["id"] == id_x
        assert concesiones_versionadas.vigentes(conn, ventana=self.DIA_VIEJO.isoformat()) == []
        for resultado in por_ventana:
            assert resultado.leidos == (
                resultado.nuevas
                + resultado.sin_cambios
                + resultado.corregidas
                + resultado.reparseadas
                + resultado.desplazadas
                + resultado.cuarentenados
            )
        assert [(r.ventana, r.desplazadas) for r in por_ventana] == [
            (self.DIA_VIEJO.isoformat(), 1),
            (self.DIA_NUEVO.isoformat(), 0),
        ]

    @pytest.mark.db
    @pytest.mark.parametrize(
        "parser_version",
        ["concesiones/0", proyeccion.PARSER_VERSION],
        ids=["de_otro_parser", "del_parser_de_hoy"],
    )
    def test_la_cuarentena_pendiente_de_una_copia_desplazada_se_cierra_sustituida(
        self, conn, parser_version
    ):
        """Una fila de cuarentena abierta sobre la copia vieja, de otro parser o
        del de hoy sobre la misma observación (una taxonomía cargada después y el
        día viejo reproyectado): la pasada que la da por `desplazada` no la
        escribe, así que la fila se cierra **sustituida** y no admitida (diseño
        B6 §2.4). Admitirla diría que el registro está en `concesion` desde esa
        observación, y no lo está; y la observación y el parser de hoy no la
        sustituyen por sí solos."""
        id_x = self._l0_con_la_misma_concesion_bajo_dos_dias(conn)
        proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)
        (copia_vieja,) = paginas_redactadas.leer_ventana(
            conn, ventana=self.DIA_VIEJO.isoformat()
        )
        cuarentena.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=self.DIA_VIEJO.isoformat(),
            page_size=copia_vieja.page_size,
            pagina=copia_vieja.pagina,
            fetched_at=copia_vieja.fetched_at,
            posicion=copia_vieja.posicion,
            id_origen=id_x,
            invariante="valor_fuera_de_rango",
            detalle="sintetico",
            parcial=None,
            parser_version=parser_version,
        )
        conn.commit()
        (pendiente,) = cuarentena.cuarentena_pendiente(
            conn, ventana=self.DIA_VIEJO.isoformat()
        )

        resultado = proyectar_ventana(conn, ventana=self.DIA_VIEJO.isoformat())

        assert resultado.desplazadas == 1
        assert resultado.sustituidas == 1
        exigir_sustituida(conn, pendiente.id)

    @pytest.mark.db
    def test_reprocesar_cuenta_la_fila_de_una_copia_desplazada_aparte(self, conn):
        """Revisión de B6, S5: la reproyección cierra sustituida la fila pendiente
        de la copia vieja, así que el reproceso la cuenta en `desplazadas` (y en
        `sustituidas`, que es lo que la reproyección cerró), no en
        `siguen_en_cuarentena` (diseño B6 §2.4)."""
        id_x = self._l0_con_la_misma_concesion_bajo_dos_dias(conn)
        proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)
        (copia_vieja,) = paginas_redactadas.leer_ventana(
            conn, ventana=self.DIA_VIEJO.isoformat()
        )
        cuarentena.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=self.DIA_VIEJO.isoformat(),
            page_size=copia_vieja.page_size,
            pagina=copia_vieja.pagina,
            fetched_at=copia_vieja.fetched_at,
            posicion=copia_vieja.posicion,
            id_origen=id_x,
            invariante="valor_fuera_de_rango",
            detalle="sintetico",
            parcial=None,
            parser_version=proyeccion.PARSER_VERSION,
        )
        conn.commit()

        resumen = reprocesar_cuarentena(conn, ventana=self.DIA_VIEJO.isoformat())

        assert resumen["desplazadas"] == 1
        assert resumen["siguen_en_cuarentena"] == 0
        assert resumen["sustituidas"] == 1
        assert cuarentena.cuarentena_pendiente(
            conn, ventana=self.DIA_VIEJO.isoformat()
        ) == []

    @pytest.mark.db
    def test_los_eventos_del_conductor_llevan_las_desplazadas(self, conn):
        self._l0_con_la_misma_concesion_bajo_dos_dias(conn)
        proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)

        with capturado() as eventos:
            proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)

        assert [(e["ventana"], e["desplazadas"]) for e in eventos.de("proyeccion.ventana")] == [
            (self.DIA_VIEJO.isoformat(), 1),
            (self.DIA_NUEVO.isoformat(), 0),
        ]
        (rango,) = eventos.de("proyeccion.rango")
        assert rango["desplazadas"] == 1

    def _pagina_de_l0(self, conn, *, ventana, page_size, pagina, total, registros) -> None:
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=page_size,
            pagina=pagina,
            total_elements=total,
            registros=registros,
            descartados=0,
            source_url=SOURCE_URL_BASE.format(pagina=pagina),
        )
        conn.commit()

    def _fecha_vigente(self, conn, id_: int) -> date | None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fecha_concesion FROM concesion WHERE id = %s AND valid_to IS NULL", (id_,)
            )
            fila = cur.fetchone()
        conn.rollback()
        return None if fila is None else fila[0]

    @pytest.mark.db
    def test_una_concesion_que_cambia_de_dia_no_se_pierde_si_el_dia_viejo_se_lee_tarde(
        self, conn
    ):
        """Revisión de B6, r2. G pasa del día A al B. El recorrido de A se queda a medias
        (su recorte no cuadra) mientras el de B ya trae G. Proyectar B con A ilegible no
        puede dar G por `desplazada`: A acabaría enterrándola después, B no volvería a
        tocarse y G se quedaría sin versión vigente mientras el recorte de B la guarda.
        B espera (`DiaAjenoIlegible`, que el conductor anota como fallo de esa ventana);
        cuando A se lee y se proyecta, B se proyecta otra vez y G queda bajo B (diseño B6
        §2.4)."""
        a, b = self.DIA_VIEJO.isoformat(), self.DIA_NUEVO.isoformat()
        organizaciones = [
            r for r in servidor_concesiones.registros_del_dia() if not es_persona_fisica(r)
        ]
        de_a = [{**r, "fechaConcesion": a} for r in organizaciones[:6]]
        de_b = [{**organizaciones[0], "fechaConcesion": b}] + [
            {**r, "fechaConcesion": b} for r in organizaciones[6:8]
        ]
        g = de_a[0]["id"]
        cargar_taxonomia_instrumentos(conn)

        self._pagina_de_l0(conn, ventana=a, page_size=3, pagina=0, total=6, registros=de_a[:3])
        self._pagina_de_l0(conn, ventana=a, page_size=3, pagina=1, total=6, registros=de_a[3:])
        assert proyectar_ventana(conn, ventana=a).nuevas == 6

        # G se va a B. A pierde a G (total 5) y su recorrido se detiene tras la página 0.
        self._pagina_de_l0(conn, ventana=a, page_size=3, pagina=0, total=5, registros=de_a[1:4])
        self._pagina_de_l0(conn, ventana=b, page_size=3, pagina=0, total=3, registros=de_b)

        resumen = proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)

        assert resumen["ventanas_con_fallo"] == [a, b]
        assert resumen["motivos_de_fallo"][b].startswith("DiaAjenoIlegible")
        assert self._fecha_vigente(conn, g) == self.DIA_VIEJO  # L1 sigue como estaba

        # La fuente termina el recorrido de A: sin G.
        self._pagina_de_l0(conn, ventana=a, page_size=3, pagina=1, total=5, registros=de_a[4:])
        resumen = proyectar(conn, self.DIA_VIEJO, self.DIA_NUEVO)

        assert resumen["ventanas_con_fallo"] == []
        assert self._fecha_vigente(conn, g) == self.DIA_NUEVO

    def test_el_resumen_del_rango_suma_las_desplazadas(self, monkeypatch):
        def falso_proyectar_ventana(conn, *, ventana):
            return ResultadoVentana(
                ventana=ventana, leidos=10, nuevas=0, sin_cambios=0, corregidas=0,
                reparseadas=0, desplazadas=int(ventana[-1]), lapidas=0, cuarentenados=0,
                reabiertas=0, sustituidas=0,
            )

        monkeypatch.setattr(proyeccion, "proyectar_ventana", falso_proyectar_ventana)
        resumen = proyectar(object(), date(2025, 1, 2), date(2025, 1, 4))

        assert resumen["desplazadas"] == 2 + 3 + 4

    def test_la_linea_de_la_ventana_dice_cuantas_desplazo(self, capsys):
        proyeccion._informar(
            ResultadoVentana(
                ventana=VENTANA, leidos=11, nuevas=0, sin_cambios=7, corregidas=0,
                reparseadas=0, desplazadas=4, lapidas=0, cuarentenados=0, reabiertas=0,
                sustituidas=0,
            )
        )
        linea = capsys.readouterr().out.strip()
        assert "4 desplazadas" in linea, linea


@pytest.mark.db
class TestUnaRepaginacionNoFabricaCorrecciones:
    """Revisión de rama completa, **Minor 10**: `source_url` no entra en
    `content_hash` ni en `fila_hash`. Eso se queda como está, y esta
    clase es la decisión escrita en forma de test en vez de en forma de
    comentario -- porque medida tiene las dos caras.

    La cara buena, que es la que decide: si `source_url` entrase en
    cualquiera de los dos hashes, una re-paginación de L0 -- que
    `paginas_redactadas.ingerir_dia` hace en cualquier barrido con otro `page_size`, sin
    que la fuente haya cambiado ni un dato -- produciría una versión
    nueva de cada registro del día. 291 `corregidas` (o 291
    `reparseadas`) que nunca ocurrieron, en un almacén cuya única
    aportación sobre la fuente es no fabricar historial.

    La cara mala, declarada y no disimulada: el `source_url` que queda en
    la fila es el de la página que ya no contiene ese registro. El linaje
    queda desfasado. Arreglarlo **sin** fabricar versiones exigiría
    moverlo por fuera del versionado -- un UPDATE de una columna de
    linaje sobre la fila vigente --, que es exactamente lo que "cero SQL
    en el camino sin cambios" prohíbe, porque `ingested_at` se movería
    con él. Las dos cosas no caben a la vez en `0007`."""

    @staticmethod
    def _cargar_con_url_por_page_size(conn, *, page_size: int) -> None:
        todos = servidor_concesiones.registros_del_dia()
        for pagina, inicio in enumerate(range(0, len(todos), page_size)):
            trozo = todos[inicio : inicio + page_size]
            supervivientes = [r for r in trozo if not es_persona_fisica(r)]
            paginas_redactadas.guardar_pagina(
                conn,
                fuente=paginas_redactadas.FUENTE_BDNS,
                endpoint=bdns.ENDPOINT_CONCESIONES,
                ventana=VENTANA,
                page_size=page_size,
                pagina=pagina,
                total_elements=len(todos),
                registros=supervivientes,
                descartados=len(trozo) - len(supervivientes),
                source_url=(
                    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/"
                    f"busqueda?page={pagina}&pageSize={page_size}"
                    "&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
                ),
            )
        conn.commit()

    def test_repaginar_deja_las_291_sin_cambios_y_el_source_url_viejo(self, conn):
        self._cargar_con_url_por_page_size(conn, page_size=200)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        urls_antes = {f["id"]: f["source_url"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert {u.split("pageSize=")[1][:3] for u in urls_antes.values()} == {"200"}

        self._cargar_con_url_por_page_size(conn, page_size=100)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sin_cambios == 291
        assert resultado.corregidas == 0
        assert resultado.reparseadas == 0
        # Y el precio, dicho: el linaje se queda apuntando a la
        # paginación vieja. Es un hecho declarado, no una sorpresa.
        urls_despues = {f["id"]: f["source_url"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert urls_despues == urls_antes

    def test_la_repaginacion_de_verdad_cambia_la_url_de_los_registros(self, conn):
        """El canario: si las dos paginaciones produjeran la misma URL
        para cada registro, el test de arriba pasaría sin probar nada."""
        self._cargar_con_url_por_page_size(conn, page_size=200)
        urls_200 = {r.registro["id"]: r.source_url for r in paginas_redactadas.leer_ventana(conn, ventana=VENTANA)}

        self._cargar_con_url_por_page_size(conn, page_size=100)
        urls_100 = {r.registro["id"]: r.source_url for r in paginas_redactadas.leer_ventana(conn, ventana=VENTANA)}

        assert urls_200.keys() == urls_100.keys()
        assert all(urls_200[id_] != urls_100[id_] for id_ in urls_200)


@pytest.mark.db
class TestReparseadaDePuntaAPunta:
    """Revisión de rama completa, **Important 5**. `reparseada` es la
    decisión portante de la unidad -- los DOS hashes, no uno -- y estaba
    verificada en una capa de las tres: las únicas tres pruebas que la
    mutación ponía en rojo viven en `test_l1.py` y parten de `Concesion`
    construidas con `_replace` sobre un `fila_hash`. En el conductor,
    todas las aserciones sobre `reparseadas` eran `== 0`.

    Aquí va el caso real: **el parser cambia y el crudo no se mueve**. Se
    proyecta el día con un parser al que le falta la extracción de NIF
    (un bug plausible: `_extraer_nif` mira sólo el primer token y no
    valida el dígito de control, así que una versión anterior que
    devolviera `None` siempre no es una invención), y luego con el parser
    de verdad. L0 no recibe ni una escritura entre las dos pasadas:
    `content_hash` no puede haberse movido, y aun así las 291 filas
    tienen que reescribirse -- que es lo único que impide que un arreglo
    del parser se despliegue sin arreglar nada mientras todas las guardas
    dicen que todo está bien."""

    @staticmethod
    def _parser_sin_nif(monkeypatch) -> None:
        """El parser 'de antes': el mismo, salvo que no sabe extraer el
        NIF del beneficiario. Se sustituye la función en su módulo, que
        es donde `parsear` la resuelve en cada llamada; el resto del
        parseo -- y `content_hash`, que se calcula sobre el registro
        crudo entero -- queda intacto."""
        monkeypatch.setattr(
            "boe_agent.parseo.concesiones._extraer_nif", lambda beneficiario: None
        )

    def test_un_arreglo_del_parser_reescribe_las_291_como_reparseadas(
        self, conn, monkeypatch
    ):
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        with monkeypatch.context() as parser_viejo:
            self._parser_sin_nif(parser_viejo)
            primera = proyectar_ventana(conn, ventana=VENTANA)
        assert primera.nuevas == 291
        vigentes_antes = {f["id"]: f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert all(f["nif_beneficiario"] is None for f in vigentes_antes.values())

        # Ni una escritura en L0 entre las dos pasadas: lo único que ha
        # cambiado es el parser.
        segunda = proyectar_ventana(conn, ventana=VENTANA)

        assert segunda.reparseadas == 291
        assert segunda.corregidas == 0
        assert segunda.sin_cambios == 0
        assert segunda.nuevas == 0
        assert segunda.lapidas == 0

        vigentes_despues = {f["id"]: f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert len(vigentes_despues) == 291
        assert all(f["nif_beneficiario"] is not None for f in vigentes_despues.values())
        # Los dos hashes, cada uno diciendo lo suyo: el crudo no se ha
        # movido (la fuente no ha cambiado) y los valores sí.
        for id_, fila in vigentes_despues.items():
            assert fila["content_hash"] == vigentes_antes[id_]["content_hash"]
            assert fila["fila_hash"] != vigentes_antes[id_]["fila_hash"]

    def test_y_deja_dos_versiones_de_cada_id_sin_perder_la_anterior(
        self, conn, monkeypatch
    ):
        """Append-only atravesando el conductor: la versión mal parseada
        no se pisa, se cierra."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        with monkeypatch.context() as parser_viejo:
            self._parser_sin_nif(parser_viejo)
            proyectar_ventana(conn, ventana=VENTANA)

        proyectar_ventana(conn, ventana=VENTANA)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*), count(*) FILTER (WHERE valid_to IS NULL) "
                "FROM concesion WHERE fecha_concesion = %s",
                (VENTANA,),
            )
            versiones, vigentes_ahora = cur.fetchone()
        assert versiones == 582
        assert vigentes_ahora == 291

    def test_el_tercer_replay_ya_no_reescribe_nada(self, conn, monkeypatch):
        """El canario: si `reparseadas` saliera de algo que no son los
        hashes, saldría 291 otra vez en la tercera pasada."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        with monkeypatch.context() as parser_viejo:
            self._parser_sin_nif(parser_viejo)
            proyectar_ventana(conn, ventana=VENTANA)
        proyectar_ventana(conn, ventana=VENTANA)

        tercera = proyectar_ventana(conn, ventana=VENTANA)

        assert tercera.sin_cambios == 291
        assert tercera.reparseadas == 0
