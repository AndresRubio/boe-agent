"""La cuarentena vista desde el conductor: qué fila queda abierta por registro, qué
cuentan `v_cobertura` y el reproceso, y qué pasa al volver a romperse."""

from datetime import date
from decimal import Decimal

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
    ID_INSTRUMENTO_SUBVENCION,
    PAGE_SIZE,
    SOURCE_URL_BASE,
    VENTANA,
    VENTANA_PEQUENA,
    cargar_dia_pequeno_en_l0,
    cargar_fixture_en_l0,
    cargar_fixture_en_l0_con_convocatoria_nul,
    cargar_taxonomia_instrumentos,
    exigir_admitida,
    exigir_sustituida,
)
from tests.apoyo.registro import capturado


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


@pytest.mark.db
class TestCuarentenaYReproceso:
    """Criterio 4, y el criterio de aceptación de la unidad: reprocesar
    desde L0 sin ninguna llamada de red."""

    def test_taxonomia_incompleta_pone_en_cuarentena_y_reprocesar_los_admite(self, conn):
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        primero = proyectar_ventana(conn, ventana=VENTANA)

        assert primero.leidos == 291
        assert primero.nuevas == 2  # las dos GARANTÍA -- ver el módulo docstring
        assert primero.cuarentenados == 289
        pendientes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 289
        assert {f.invariante for f in pendientes} == {"instrumento_desconocido"}
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 2

        cargar_taxonomia_instrumentos(conn)  # taxonomía completa

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 289
        assert resumen["siguen_en_cuarentena"] == 0
        assert cuarentena.cuarentena_pendiente(conn) == []
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_proyectar_ventana_cierra_las_cuarentenas_que_ha_escrito(self, conn):
        """Revisión de rama completa, Minor 7. Un barrido diario normal
        llama a `proyectar_ventana`, no a `reprocesar_cuarentena`: si
        sólo la segunda resolviera, arreglar la taxonomía y reproyectar
        dejaría el día con sus 291 vigentes y 289 filas de cuarentena
        todavía pendientes sobre registros perfectamente escritos."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)
        assert len(cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

        cargar_taxonomia_instrumentos(conn)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.nuevas == 289
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291
        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA) == []

    def test_una_cuarentena_que_sigue_rota_no_se_cierra_al_reproyectar(self, conn):
        """El canario de lo anterior: cerrar "lo que esta pasada ha
        escrito" no puede degenerar en cerrar todo lo pendiente de la
        ventana. Aquí la taxonomía NO se arregla, así que los 289 siguen
        rotos y sus filas tienen que seguir abiertas."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)

        proyectar_ventana(conn, ventana=VENTANA)

        assert len(cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

    def test_las_marcas_de_resuelta_viajan_con_la_proyeccion_que_las_justifica(
        self, conn, monkeypatch
    ):
        """Revisión de rama completa, Minor 9. Las marcas se confirman
        con la MISMA transacción que la escritura que las justifica: si
        la ventana no llega a confirmarse, no quedan marcas de una
        proyección que no ocurrió. Se fuerza el fallo en el `commit` de
        `proyectar_ventana`, que es lo último que pasa."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)
        cargar_taxonomia_instrumentos(conn)

        commit_real = type(conn).commit
        monkeypatch.setattr(
            type(conn),
            "commit",
            lambda self: (_ for _ in ()).throw(RuntimeError("se cayó el commit")),
        )
        with pytest.raises(RuntimeError):
            proyectar_ventana(conn, ventana=VENTANA)
        monkeypatch.setattr(type(conn), "commit", commit_real)
        conn.rollback()

        # Ni la proyección ni las marcas: las dos cosas o ninguna.
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 2
        assert len(cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

    def test_reprocesar_sin_pendientes_no_hace_nada(self, conn):
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)

        resumen = reprocesar_cuarentena(conn)

        assert resumen == {
            "ventanas": 0,
            "admitidas": 0,
            "siguen_en_cuarentena": 0,
            "sin_id_origen": 0,
            "sin_observacion_vigente": 0,
            "desplazadas": 0,
            "reabiertas": 0,
            "sustituidas": 0,
            "fallos": 0,
        }
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_un_rechazo_del_almacen_sobre_un_id_ya_vigente_no_se_marca_resuelto(self, conn):
        """Revisión, C-1: `reprocesar_cuarentena` no puede decidir "resuelto"
        mirando si el `id` está vigente -- un `id` puede seguir vigente con
        su versión ANTERIOR precisamente porque `guardar_concesiones` deja
        fuera del paso de lápidas a todo lo que rechaza
        (`docs/superpowers/specs/storage/05-versionado.md`, «The arguments of
        `guardar_concesiones`»: un id rechazado queda fuera del paso de
        lápidas). El caso: un registro ya vigente recibe una
        observación nueva con un NUL en `convocatoria` (que el parser no
        comprueba) y el importe corregido. El parser lo deja pasar; el
        almacén lo aparta como `Rechazo`; la versión vigente ANTERIOR
        sobrevive intacta, con el importe viejo. Reprocesar esa cuarentena
        no puede cerrarla: no se ha resuelto nada, la corrección se ha
        perdido, y el resumen no puede decir `admitidas` de esa fila."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        assert cuarentena.cuarentena_pendiente(conn) == []

        trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        id_afectado = supervivientes[0]["id"]
        importe_viejo = Decimal(str(supervivientes[0]["ayudaEquivalente"]))
        contaminados = [
            {**r, "convocatoria": r["convocatoria"] + "\x00", "importe": r["importe"] + 7}
            if r["id"] == id_afectado
            else r
            for r in supervivientes
        ]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=contaminados,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        proyectar_ventana(conn, ventana=VENTANA)  # crea la fila de cuarentena
        pendientes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 1
        assert pendientes[0].id_origen == id_afectado
        vigente_antes = next(f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA) if f["id"] == id_afectado)
        assert vigente_antes["ayuda_equivalente"] == importe_viejo

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 0
        pendientes_despues = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes_despues) == 1
        assert pendientes_despues[0].id_origen == id_afectado
        vigente_despues = next(f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA) if f["id"] == id_afectado)
        assert vigente_despues["ayuda_equivalente"] == importe_viejo
        assert vigente_despues["version_id"] == vigente_antes["version_id"]

    def test_reordenar_dentro_de_la_pagina_no_admite_por_error_la_fila_vieja(self, conn):
        """Re-revisión, N-1: comparar sólo `(pagina, posicion)` -- la
        primera versión del arreglo de C-1 -- confunde "qué hay en esta
        posición hoy" con "qué había cuando se cuarentenó". Aquí se
        reordena el contenido de la página 0 (misma `page_size`, un
        `fetched_at` nuevo: es una observación distinta, no la misma):
        la posición que tenía el registro roto pasa a tener otro,
        siempre bueno. Sin comparar también `page_size`/`fetched_at`, ese
        otro registro -- que esta pasada sí escribe -- haría que la fila
        de cuarentena vieja (que apuntaba a esa posición) se marcase
        resuelta por error, mientras el registro que de verdad seguía roto
        -- ahora en otra posición -- generaría una fila nueva. El
        registro nunca se pierde (`db/concesiones_versionadas.py` sigue sosteniendo su versión
        vieja), pero `resuelta_en` y `admitidas` mentirían."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        assert cuarentena.cuarentena_pendiente(conn) == []

        trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        id_roto = supervivientes[0]["id"]
        contaminados = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == id_roto else r
            for r in supervivientes
        ]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=contaminados,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )
        proyectar_ventana(conn, ventana=VENTANA)  # crea la fila de cuarentena, en posición 0
        pendientes_antes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes_antes) == 1
        assert pendientes_antes[0].posicion == 0
        id_fila_vieja = pendientes_antes[0].id

        # Nueva observación de la misma página: los dos primeros
        # supervivientes intercambiados. El registro roto sigue roto --
        # sólo cambia de posición -- y el que ahora ocupa la posición 0
        # siempre fue válido.
        reordenados = [contaminados[1], contaminados[0], *contaminados[2:]]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=reordenados,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 0
        assert resumen["sin_observacion_vigente"] == 1
        # La que este modo cuenta sin observación vigente la cierra su propia
        # reproyección como sustituida, y el resumen lo dice (revisión
        # adversaria del 2026-10-15).
        assert resumen["sustituidas"] == 1
        pendientes_despues = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        # B3 (2026-10-15): la fila vieja ya no queda abierta para siempre. La
        # reproyección ha vuelto a juzgar el registro en su nueva posición, así
        # que la vieja se cierra como SUSTITUIDA -- no como admitida, que es lo
        # que N-1 prohíbe -- y el registro roto queda con una sola fila
        # abierta, la de la observación vigente.
        assert [(f.id_origen, f.posicion) for f in pendientes_despues] == [(id_roto, 1)]
        exigir_sustituida(conn, id_fila_vieja)
        vigente = next(f for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA) if f["id"] == id_roto)
        assert vigente is not None  # sigue vigente con su versión anterior, no perdido

    def test_repaginar_a_otro_page_size_no_admite_por_error_la_fila_vieja(self, conn):
        """Re-revisión, N-1, segunda vía: re-paginar la ventana entera a
        otro `page_size` -- lo que hace `paginas_redactadas.ingerir_dia`/`barrido` en
        cualquier barrido posterior, no un caso de laboratorio -- deja de
        existir la `pagina` que una fila de cuarentena señaló, o la
        reasigna a otra cosa. Aquí el día entero se re-observa en una
        sola página (`page_size` = el total del día): el registro que
        seguía roto sigue en `pagina=0`, pero con un `page_size` que ya no
        es el que la fila de cuarentena guardó."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        assert cuarentena.cuarentena_pendiente(conn) == []

        trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        id_roto = supervivientes[0]["id"]
        contaminados = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == id_roto else r
            for r in supervivientes
        ]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=contaminados,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )
        proyectar_ventana(conn, ventana=VENTANA)  # crea la fila de cuarentena
        pendientes_antes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes_antes) == 1
        id_fila_vieja = pendientes_antes[0].id

        # Re-paginado del día entero en una sola página, con el registro
        # roto todavía roto.
        todos = servidor_concesiones.registros_del_dia()
        todos_contaminados = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == id_roto else r
            for r in todos
        ]
        supervivientes_dia = [r for r in todos_contaminados if not es_persona_fisica(r)]
        descartados_dia = len(todos_contaminados) - len(supervivientes_dia)
        page_size_nuevo = servidor_concesiones.TOTAL
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=page_size_nuevo,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL,
            registros=supervivientes_dia,
            descartados=descartados_dia,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 0
        assert resumen["sin_observacion_vigente"] == 1
        # La que este modo cuenta sin observación vigente la cierra su propia
        # reproyección como sustituida, y el resumen lo dice (revisión
        # adversaria del 2026-10-15).
        assert resumen["sustituidas"] == 1
        pendientes_despues = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        # B3 (2026-10-15): una sola fila abierta, la del `page_size` nuevo; la
        # vieja, cerrada como sustituida y no como admitida.
        assert [(f.id_origen, f.page_size) for f in pendientes_despues] == [
            (id_roto, page_size_nuevo)
        ]
        exigir_sustituida(conn, id_fila_vieja)

    def test_el_detalle_distingue_id_ausente_de_id_desbordado(self, conn):
        """Re-revisión: dos vías distintas dejan `id_origen IS NULL`, y
        `detalle` es lo único que las distingue -- nada más lo comprobaba.

        - "No había id": el crudo no trae `id` en absoluto. El parser lo
          detecta primero (`INVARIANTE_CAMPO_AUSENTE`, detalle="id") y
          `id_de_concesion` ve `None`: `poner_en_cuarentena` no toca el
          `detalle`, así que llega tal cual.
        - "El id no cabía": un `id` que SÍ es un entero de verdad, pero
          por encima de `2**63-1` -- el parser sólo comprueba el tipo
          (`isinstance(valor, int)`), así que la fila llega hasta
          `concesiones_versionadas._revisar_escribible`, que la aparta como `Rechazo`
          (`valor_fuera_de_rango`). `poner_en_cuarentena` recibe ese `id`
          como `id_origen`, lo encuentra fuera de rango, lo anula y
          **añade** una nota al `detalle` que ya traía."""
        registros = servidor_concesiones.registros_del_dia()
        ids_organizaciones = [r["id"] for r in registros if not es_persona_fisica(r)]
        id_sin_id, id_desbordado = ids_organizaciones[0], ids_organizaciones[1]

        def _mutar(r):
            if r["id"] == id_sin_id:
                return {k: v for k, v in r.items() if k != "id"}
            if r["id"] == id_desbordado:
                return {**r, "id": 10**19}  # por encima de 2**63-1
            return r

        modificados = [_mutar(r) for r in registros]
        total = len(modificados)
        pagina = 0
        inicio = 0
        while inicio < total:
            trozo = modificados[inicio : inicio + PAGE_SIZE]
            supervivientes = [r for r in trozo if not es_persona_fisica(r)]
            descartados = len(trozo) - len(supervivientes)
            paginas_redactadas.guardar_pagina(
                conn,
                fuente=paginas_redactadas.FUENTE_BDNS,
                endpoint=bdns.ENDPOINT_CONCESIONES,
                ventana=VENTANA,
                page_size=PAGE_SIZE,
                pagina=pagina,
                total_elements=total,
                registros=supervivientes,
                descartados=descartados,
                source_url=SOURCE_URL_BASE.format(pagina=pagina),
            )
            inicio += PAGE_SIZE
            pagina += 1
        cargar_taxonomia_instrumentos(conn)

        proyectar_ventana(conn, ventana=VENTANA)

        pendientes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        sin_id_pendientes = [f for f in pendientes if f.invariante == "campo_obligatorio_ausente"]
        desbordados_pendientes = [
            f for f in pendientes if f.invariante == "valor_fuera_de_rango" and f.id_origen is None
        ]
        assert len(sin_id_pendientes) == 1
        assert len(desbordados_pendientes) == 1
        sin_id_fila, desbordado_fila = sin_id_pendientes[0], desbordados_pendientes[0]

        assert sin_id_fila.id_origen is None
        assert desbordado_fila.id_origen is None
        assert sin_id_fila.detalle == "id"
        assert "[id_origen omitido:" in desbordado_fila.detalle
        assert sin_id_fila.detalle != desbordado_fila.detalle

    def test_una_cuarentena_con_id_origen_null_que_sigue_rota_cuenta_como_sin_id_origen(self, conn):
        """Revisión, I-2/re-revisión: una fila sin `id_origen` (el `id` no
        cabía en su columna, o ni siquiera se pudo leer -- ver
        `cuarentena.poner_en_cuarentena`) que sigue sin resolverse esta pasada se
        cuenta aparte de `siguen_en_cuarentena`: no hay `id` con el que un
        operador pueda ir a mirarla.

        Re-revisión: el nombre es `sin_id_origen`, no `irreconciliables`
        -- ver el otro test de esta clase, que demuestra que una fila así
        SÍ se reconcilia en cuanto esta pasada la escribe. `sin_id_origen`
        describe un hecho de esta pasada, no una promesa sobre el futuro
        de la fila."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        pendientes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 289
        fila_falseada = pendientes[0]
        with conn.cursor() as cur:
            cur.execute("UPDATE cuarentena SET id_origen = NULL WHERE id = %s", (fila_falseada.id,))
        conn.commit()

        # La taxonomía se deja incompleta a propósito: lo que se comprueba
        # es el reparto del contador cuando nada se resuelve, no que esta
        # fila en concreto llegue a admitirse.
        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 0
        assert resumen["sin_id_origen"] == 1
        assert resumen["siguen_en_cuarentena"] == 288

    def test_una_cuarentena_con_id_origen_null_que_se_resuelve_cuenta_como_admitida(self, conn):
        """Re-revisión: `sin_id_origen` no puede prometer "nunca se
        cerrará" -- si esta pasada SÍ escribe el registro, la fila se
        marca resuelta igual que cualquier otra, `id_origen` ausente o no.
        Medido por el revisor sobre la entrega anterior: con la taxonomía
        ya arreglada, una fila con `id_origen` falseado a `NULL` entraba
        igual en las 289 `admitidas`. Se fija aquí como test permanente."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        pendientes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 289
        fila_falseada = pendientes[0]
        with conn.cursor() as cur:
            cur.execute("UPDATE cuarentena SET id_origen = NULL WHERE id = %s", (fila_falseada.id,))
        conn.commit()

        cargar_taxonomia_instrumentos(conn)  # taxonomía completa: ahora sí se resuelve

        resumen = reprocesar_cuarentena(conn)

        assert resumen["admitidas"] == 289
        assert resumen["sin_id_origen"] == 0
        assert resumen["siguen_en_cuarentena"] == 0
        assert cuarentena.cuarentena_pendiente(conn) == []

    def test_una_ventana_cuya_reproyeccion_falla_se_anota_como_fallo_y_no_toca_sus_pendientes(
        self, conn
    ):
        """Revisión, I-3: el camino `fallos` de `reprocesar_cuarentena` no
        tenía ningún test -- mutado a `raise AssertionError(...)`, la tanda
        entera seguía en verde. Aquí se provoca un `ErrorIngesta` genuino
        (no de `_BUGS_QUE_NO_SE_ANOTAN`) durante la reproyección: dos
        observaciones vigentes de la misma ventana declarando dos
        `total_elements` distintos hacen que `paginas_redactadas.leer_ventana` -- y por
        tanto `proyectar_ventana`, dentro de `reprocesar_cuarentena` --
        lance `CoberturaIrreconciliable`."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        pendientes_antes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes_antes) == 289

        cargar_taxonomia_instrumentos(conn)  # se arreglaría bien de no ser por lo de abajo

        # Página 0 declara un total_elements distinto al de las páginas
        # 1 y 2: `paginas_redactadas._recorte_vigente` deja de poder cuadrar la ventana.
        trozo = servidor_concesiones.registros_del_dia()[:PAGE_SIZE]
        supervivientes = [r for r in trozo if not es_persona_fisica(r)]
        descartados = len(trozo) - len(supervivientes)
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=servidor_concesiones.TOTAL + 1,
            registros=supervivientes,
            descartados=descartados,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        with capturado() as eventos:
            resumen = reprocesar_cuarentena(conn)

        assert resumen["fallos"] == 1
        # La clase queda en el registro; el mensaje de la excepción no (T2d).
        [fallida] = eventos.de("proyeccion.ventana_fallida")
        assert fallida["ventana"] == VENTANA and fallida["reprocesando"] is True
        assert fallida["level"] == "ERROR" and fallida["motivo"]
        assert "error" not in fallida
        assert resumen["ventanas"] == 0
        assert resumen["admitidas"] == 0
        assert resumen["siguen_en_cuarentena"] == 0
        assert resumen["sin_id_origen"] == 0
        assert resumen["sin_observacion_vigente"] == 0
        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA) == pendientes_antes


@pytest.mark.db
class TestUnaFilaAbiertaPorRegistro:
    """B3 (diseño `2026-10-15-revision-correcciones-design.md`, DR-3): el grano
    de `cuarentena` lleva la observación de L0 y el parser, así que re-paginar
    una ventana, o reproyectarla con otro parser, le daba a un registro que
    sigue roto una fila NUEVA y dejaba la vieja abierta para siempre -- y
    `v_cobertura` y la retención contaban el registro una vez por fila.

    Ahora cada proyección cierra lo que ha sustituido: tras ella, cada registro
    tiene un solo juicio vivo -- escrito (su fila se cierra admitida),
    cuarentenado otra vez (una fila con el grano de hoy) o ausente de la fuente."""

    def test_una_ventana_repaginada_deja_una_fila_abierta_por_registro(self, conn):
        cargar_taxonomia_instrumentos(conn)
        id_roto = cargar_fixture_en_l0_con_convocatoria_nul(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        (vieja,) = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)

        # El día entero re-paginado a una sola página, con el registro roto
        # todavía roto: la fila vieja apunta a un `page_size` que ya no es el
        # del recorte vigente.
        cargar_fixture_en_l0_con_convocatoria_nul(conn, page_size=servidor_concesiones.TOTAL)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sustituidas == 1
        abiertas = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert [(f.id_origen, f.page_size) for f in abiertas] == [
            (id_roto, servidor_concesiones.TOTAL)
        ]
        exigir_sustituida(conn, vieja.id)
        # `v_cobertura` (`0032`) lo cuenta una vez en cada término. Este par
        # sólo se movería con las dos mitades rotas a la vez -- la vista que
        # cuenta filas lo ve `tests/db/test_vistas.py`, con las dos filas
        # abiertas que dejaba la base de antes de B3 --; aquí se lee el
        # escenario entero, de la proyección a la cifra.
        assert _cobertura_de_concesiones(conn, "cuarentena") == _registros_intentados(conn) == (
            1, 291,
        )
        # Y la reproyección siguiente, sobre la misma observación, ya no
        # sustituye nada: la fila de hoy es su propio juicio.
        assert proyectar_ventana(conn, ventana=VENTANA).sustituidas == 0
        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA) == abiertas

    def test_un_parser_nuevo_deja_una_fila_abierta_por_registro(self, conn, monkeypatch):
        cargar_taxonomia_instrumentos(conn)
        id_roto = cargar_fixture_en_l0_con_convocatoria_nul(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        (vieja,) = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)

        # La misma observación, otro parser: el registro sigue sin escribirse.
        nuevo = f"{vieja.parser_version}+b3"
        monkeypatch.setattr(proyeccion, "PARSER_VERSION", nuevo)
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sustituidas == 1
        (abierta,) = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert (abierta.id_origen, abierta.parser_version) == (id_roto, nuevo)
        assert (abierta.page_size, abierta.pagina, abierta.fetched_at, abierta.posicion) == (
            vieja.page_size, vieja.pagina, vieja.fetched_at, vieja.posicion,
        )
        exigir_sustituida(conn, vieja.id)

    def test_lo_escrito_se_cierra_admitido_aunque_su_fila_sea_de_otro_parser(
        self, conn, monkeypatch
    ):
        """Lo admitido gana: el registro está en `concesion`, y su fila de un
        parser viejo se cierra como resuelta, no como sustituida. Comprobar el
        parser antes que `escritas` las daría por sustituidas a las 289."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        viejas = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(viejas) == 289

        cargar_taxonomia_instrumentos(conn)
        monkeypatch.setattr(proyeccion, "PARSER_VERSION", f"{viejas[0].parser_version}+b3")
        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert (resultado.nuevas, resultado.cuarentenados, resultado.sustituidas) == (289, 0, 0)
        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA) == []
        for fila in viejas:
            exigir_admitida(conn, fila.id)

    def test_una_ventana_que_se_queda_sin_registros_cierra_lo_sustituido(self, conn):
        """El camino de la ventana sin registros también juzga: su observación
        vigente ya no trae el registro, así que la fila que apuntaba a la
        anterior está sustituida. Se llega aquí con una ventana sin concesión
        vigente -- con alguna, `LoteVacio` -- y una fila abierta de una
        observación anterior; el estado se escribe por los caminos de L0 y del
        almacén, no con SQL a mano."""
        (id_registro,) = cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=1)
        (registro_l0,) = paginas_redactadas.leer_ventana(conn, ventana=VENTANA_PEQUENA)
        cuarentena.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_PEQUENA,
            page_size=registro_l0.page_size,
            pagina=registro_l0.pagina,
            fetched_at=registro_l0.fetched_at,
            posicion=registro_l0.posicion,
            id_origen=id_registro,
            invariante="valor_fuera_de_rango",
            detalle="sintetico",
            parcial=None,
            parser_version=proyeccion.PARSER_VERSION,
        )
        conn.commit()
        (vieja,) = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA_PEQUENA)
        # Una observación nueva de la página sin ninguna organización.
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_PEQUENA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=1,
            registros=[],
            descartados=1,
            source_url=SOURCE_URL_BASE.format(pagina=0),
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA_PEQUENA)

        assert (resultado.leidos, resultado.sustituidas) == (0, 1)
        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA_PEQUENA) == []
        exigir_sustituida(conn, vieja.id)

    def test_la_fila_de_otro_endpoint_no_es_de_esta_proyeccion(self, conn):
        """Esta proyección sólo juzga lo que lee: `bdns` y
        `ENDPOINT_CONCESIONES`. Una fila de la misma ventana que apunte a otra
        página de L0 no la ha sustituido nadie, aunque su página no esté en el
        recorte que se acaba de leer."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        otro_endpoint = bdns.ENDPOINT_GRANDES_BENEFICIARIOS
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=otro_endpoint,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            total_elements=1,
            registros=[{"id": 1, "beneficiario": "G11111111 ENTIDAD FABRICADA"}],
            descartados=0,
            source_url="https://fixture/otro-endpoint",
        )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fetched_at FROM l0_paginas WHERE endpoint = %s", (otro_endpoint,)
            )
            (fetched_at,) = cur.fetchone()
        cuarentena.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=otro_endpoint,
            ventana=VENTANA,
            page_size=PAGE_SIZE,
            pagina=0,
            fetched_at=fetched_at,
            posicion=0,
            id_origen=1,
            invariante="valor_fuera_de_rango",
            detalle="sintetico",
            parcial=None,
            parser_version="otro/1",
        )
        conn.commit()
        (ajena,) = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.sustituidas == 0
        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA) == [ajena]

    def test_la_linea_de_la_ventana_dice_cuantas_sustituyo(self, capsys):
        proyeccion._informar(
            ResultadoVentana(
                ventana=VENTANA, leidos=11, nuevas=8, sin_cambios=0, corregidas=0,
                reparseadas=0, desplazadas=0, lapidas=0, cuarentenados=3, reabiertas=1,
                sustituidas=7,
            )
        )
        linea = capsys.readouterr().out.strip()
        assert "3 cuarentenados" in linea and "7 sustituidas" in linea, linea

    def test_el_resumen_del_rango_suma_las_sustituidas(self, conn, monkeypatch):
        def falso_proyectar_ventana(conn, *, ventana):
            return ResultadoVentana(
                ventana=ventana, leidos=10, nuevas=10, sin_cambios=0, corregidas=0,
                reparseadas=0, desplazadas=0, lapidas=0, cuarentenados=0,
                reabiertas=0, sustituidas=int(ventana[-1]),
            )

        monkeypatch.setattr(proyeccion, "proyectar_ventana", falso_proyectar_ventana)
        resumen = proyectar(conn, date(2025, 1, 2), date(2025, 1, 4))

        assert resumen["sustituidas"] == 2 + 3 + 4


def _cobertura_de_concesiones(conn, figura: str) -> tuple:
    """`(numerador, denominador)` de una fila sin ventana de `v_cobertura`."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = %s AND ventana IS NULL",
            (figura,),
        )
        return cur.fetchone()


def _registros_intentados(conn) -> tuple[int, int]:
    """El par de `concesiones / cuarentena` contado en Python: los registros
    con cuarentena abierta, y los de la unión con los que tienen concesión
    vigente. Un registro es su `id` (aquí todos lo tienen) en su ventana."""
    abiertos = {
        (f.ventana, f.id_origen) for f in cuarentena.cuarentena_pendiente(conn)
    }
    with conn.cursor() as cur:
        cur.execute("SELECT fecha_concesion, id FROM concesion WHERE valid_to IS NULL")
        vigentes = {(fecha.isoformat(), id_) for fecha, id_ in cur.fetchall()}
    return len(abiertos), len(abiertos | vigentes)


@pytest.mark.db
class TestLaCoberturaCuentaCadaRegistroUnaVez:
    """B3 de punta a punta, del conductor a la cifra: un registro con su
    versión anterior vigente y la observación nueva en cuarentena es UN
    registro intentado (`0032`). El re-paginado de punta a punta está en
    `TestUnaFilaAbiertaPorRegistro`."""

    def test_un_registro_con_su_version_anterior_vigente_cuenta_una_vez(self, conn):
        """El caso de `ids_cuarentenados`: escrito limpio en una pasada, roto en
        la observación siguiente; la versión anterior sigue vigente y el
        registro es UNO intentado, en cuarentena y con concesión vigente."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        id_roto = cargar_fixture_en_l0_con_convocatoria_nul(conn)
        proyectar_ventana(conn, ventana=VENTANA)

        assert id_roto in {f["id"] for f in concesiones_versionadas.vigentes(conn, ventana=VENTANA)}
        assert _cobertura_de_concesiones(conn, "cuarentena") == _registros_intentados(conn) == (1, 291)
        assert _cobertura_de_concesiones(conn, "cuarentena con concesion vigente") == (1, 1)


def _reflejo(conn) -> tuple:
    return _cobertura_de_concesiones(conn, "ventanas de L0 sin reflejo en L1")


def _reflejo_contado(conn) -> tuple[int, int]:
    """La misma fila contada en Python: por cada ventana con páginas en L0, lo
    que su recorte vigente sostiene (`paginas_redactadas.cobertura`, la regla
    que lee la proyección) frente a lo que L1 sostiene de ella (concesión
    vigente o cuarentena abierta, cada registro una vez)."""
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT ventana FROM l0_paginas")
        ventanas = [v for (v,) in cur.fetchall()]
        cur.execute("SELECT fecha_concesion, id FROM concesion WHERE valid_to IS NULL")
        en_l1 = {(fecha.isoformat(), id_) for fecha, id_ in cur.fetchall()}
    en_l1 |= {(f.ventana, f.id_origen) for f in cuarentena.cuarentena_pendiente(conn)}
    sin_reflejo = [
        v
        for v in ventanas
        if paginas_redactadas.cobertura(conn, ventana=v)["registros"]
        != sum(1 for ventana, _ in en_l1 if ventana == v)
    ]
    return len(sin_reflejo), len(ventanas)


@pytest.mark.db
class TestElReflejoDeL0EnL1:
    """B4 de punta a punta (`0032`, `ventanas de L0 sin reflejo en L1`): una
    ventana recogida y sin proyectar se ve; proyectada, deja de verse; y una
    observación nueva de L0 que cambia la cuenta la vuelve a ver hasta que se
    reproyecta. Lo que S9b sólo vio por un código de salida."""

    def test_recogida_proyectada_y_re_observada(self, conn):
        cargar_taxonomia_instrumentos(conn)
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=10)
        assert _reflejo(conn) == _reflejo_contado(conn) == (1, 1)

        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert _reflejo(conn) == _reflejo_contado(conn) == (0, 1)

        # La fuente publica uno menos: L0 lo sabe y L1 todavía no.
        cargar_dia_pequeno_en_l0(conn, ventana=VENTANA_PEQUENA, cuantos=9)
        assert _reflejo(conn) == _reflejo_contado(conn) == (1, 1)

        proyectar_ventana(conn, ventana=VENTANA_PEQUENA)
        assert _reflejo(conn) == _reflejo_contado(conn) == (0, 1)

    def test_lo_que_sigue_en_cuarentena_tambien_es_reflejo(self, conn):
        """Un registro que no se pudo escribir está en L1 como cuarentena: la
        ventana proyectada con uno roto no es una ventana sin reflejo."""
        cargar_taxonomia_instrumentos(conn)
        cargar_fixture_en_l0_con_convocatoria_nul(conn)
        proyectar_ventana(conn, ventana=VENTANA)

        assert len(cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)) == 1
        assert _reflejo(conn) == _reflejo_contado(conn) == (0, 1)


@pytest.mark.db
class TestUnaRoturaSobreUnaFilaYaResuelta:
    """Revisión de rama completa, **Critical 2**. `cuarentena_grano` no
    incluye `resuelta_en`, así que una rotura nueva sobre una fila ya
    resuelta colisionaba con ella y el `ON CONFLICT DO NOTHING` se la
    tragaba entera; y los dos llamantes tiraban el valor de retorno que
    `poner_en_cuarentena` devuelve precisamente para poder decir "no he
    dejado constancia". Medido entonces: `cuarentenados=289` con
    `cuarentena_pendiente=0` y los 289 registros en ninguna de las dos
    tablas de L1.

    El ciclo completo -- romper, arreglar, reprocesar (que RESUELVE las
    filas), y volver a romper -- es la única forma de llegar a ese
    estado, y por eso este escenario no cabía en `test_l1.py`: hace falta
    el conductor entero y `reprocesar_cuarentena`."""

    def _romper_arreglar_y_reprocesar(self, conn) -> None:
        """Deja la ventana del fixture con sus 291 vigentes y con las 289
        filas de cuarentena **resueltas**, que es la precondición del
        hallazgo."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)
        cargar_taxonomia_instrumentos(conn)
        resumen = reprocesar_cuarentena(conn)
        assert resumen["admitidas"] == 289
        assert cuarentena.cuarentena_pendiente(conn) == []
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_la_rotura_siguiente_deja_constancia_y_se_cuenta_como_reabierta(self, conn):
        self._romper_arreglar_y_reprocesar(conn)

        # La taxonomía retrocede: los mismos 289 se rompen otra vez, en
        # la misma observación de L0 y con el mismo parser -- el grano
        # exacto de las filas que acaban de resolverse.
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )

        resultado = proyectar_ventana(conn, ventana=VENTANA)

        assert resultado.cuarentenados == 289
        assert resultado.reabiertas == 289
        # LA aserción del hallazgo: el contador cuadrado contra la BASE,
        # no contra otro contador. Antes valía 0 aquí.
        assert resultado.cuarentenados == len(
            cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        )
        # Y, con Critical 1 arreglado, siguen vigentes con sus valores
        # anteriores en vez de enterradas.
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_y_el_reproceso_los_vuelve_a_recuperar(self, conn):
        """El daño real era que `reprocesar_cuarentena` -- la herramienta
        que existe para recuperarlos -- devolvía un parte impecable
        (`{'ventanas': 0, 'fallos': 0}`) sobre 289 registros que ya sólo
        existían en L0, y no volvía a mirar ese día nunca porque no tenía
        pendientes que lo motivaran."""
        self._romper_arreglar_y_reprocesar(conn)
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        proyectar_ventana(conn, ventana=VENTANA)

        cargar_taxonomia_instrumentos(conn)
        resumen = reprocesar_cuarentena(conn)

        assert resumen["ventanas"] == 1
        assert resumen["admitidas"] == 289
        assert cuarentena.cuarentena_pendiente(conn) == []
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_reabrir_no_borra_en_silencio_que_estuvo_resuelta(self, conn):
        """Reabrir pisa `resuelta_en`, que es un hecho. No se puede
        guardar en una columna -- el grano y el esquema son de `0007` y
        no se tocan --, así que se queda en el `detalle`, fechado."""
        self._romper_arreglar_y_reprocesar(conn)
        # El `resuelta_en` de cada fila antes de reabrirla, como texto y
        # formateado por Postgres en esta misma sesión: es exactamente lo
        # que la nota de reapertura concatena al `detalle`.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, resuelta_en::text FROM cuarentena WHERE ventana = %s",
                (VENTANA,),
            )
            resuelta_en_anterior = dict(cur.fetchall())
        assert len(resuelta_en_anterior) == 289
        assert None not in resuelta_en_anterior.values()
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )

        proyectar_ventana(conn, ventana=VENTANA)

        pendientes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)
        assert len(pendientes) == 289
        assert all("reabierta" in f.detalle for f in pendientes)
        assert all(f.invariante == "instrumento_desconocido" for f in pendientes)
        # La marca de la resolución anterior de ESA fila, entera, y no una
        # etiqueta vacía que diga "reabierta" y nada más. Se compara con
        # la marca leída arriba y no con el año de la fixture: el único
        # timestamp del `detalle` es un `now()`, y el año de la fixture
        # sólo coincidía con él en 2026.
        for fila in pendientes:
            assert fila.detalle.endswith(
                f"resuelta_en anterior: {resuelta_en_anterior[fila.id]}]"
            ), fila.detalle

    def test_un_replay_ordinario_no_cuenta_como_reabierta(self, conn):
        """El canario: si `reabiertas` contara cualquier colisión de
        grano, contaría 289 en cada replay normal y no significaría
        nada."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
            conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION})
        )
        primera = proyectar_ventana(conn, ventana=VENTANA)
        assert primera.cuarentenados == 289
        assert primera.reabiertas == 0

        segunda = proyectar_ventana(conn, ventana=VENTANA)

        assert segunda.cuarentenados == 289
        assert segunda.reabiertas == 0
        assert len(cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

    def test_el_conductor_no_se_traga_un_desenlace_que_no_conoce(self, monkeypatch):
        """La otra mitad de "atiende el valor de retorno": un desenlace
        nuevo que nadie haya enseñado a contar no se cuenta como cero.
        Sin esta puerta, añadir un cuarto caso a `poner_en_cuarentena` lo
        dejaría sumando a `cuarentenados` sin que nada lo mirase, que es
        exactamente la forma del hallazgo."""
        with pytest.raises(AssertionError) as excinfo:
            proyeccion._contar_reabierta("un_desenlace_que_no_existe")

        assert "no sabe tratar" in str(excinfo.value)
        assert proyeccion._contar_reabierta(cuarentena.CUARENTENA_INSERTADA) == 0
        assert proyeccion._contar_reabierta(cuarentena.CUARENTENA_REPLAY) == 0
        assert proyeccion._contar_reabierta(cuarentena.CUARENTENA_REABIERTA) == 1
