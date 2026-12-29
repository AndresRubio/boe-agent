"""Los límites de la cuarentena: la taxonomía vacía, el umbral de una ventana y la
cuota de un rango, sueltos y con población real."""

import itertools
from datetime import date, timedelta

import pytest

from boe_agent.comandos import proyeccion
from boe_agent.comandos.proyeccion import proyectar, proyectar_ventana
from boe_agent.db import concesiones_versionadas, cuarentena, paginas_redactadas
from boe_agent.fuentes import bdns
from boe_agent.parseo.concesiones import TaxonomiaInstrumentosVacia

from tests.apoyo.concesiones import cargar
from tests.apoyo.conexiones import abrir_sin_cerrojo
from tests.apoyo.dia_en_l0 import (
    ID_INSTRUMENTO_SUBVENCION,
    VENTANA,
    cargar_fixture_en_l0,
    cargar_taxonomia_instrumentos,
    ultimo_valor_de_la_secuencia,
)
from tests.apoyo.plan_de_ventanas import ENERO, NOCHEVIEJA, parte_impreso, plan_de_ventanas


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


#: El id de "GARANTÍA" en `tests/fixtures/instrumentos.json`. Con este y
#: `ID_INSTRUMENTO_SUBVENCION` fuera, la taxonomía sigue teniendo filas
#: (PRÉSTAMO, VENTAJA FISCAL, ...) pero ninguna que empareje con el día:
#: es la forma de montar una ventana que se va **entera** a cuarentena sin
#: vaciar la taxonomía, que es lo que distingue esta guarda de la otra.
ID_INSTRUMENTO_GARANTIA = 4


@pytest.mark.db
class TestTaxonomiaDeInstrumentosVacia:
    """Unidad 6, C-42, primera mitad: **proyectar contra una taxonomía de
    instrumentos vacía tiene que ser imposible, no silencioso.**

    Sin esta guarda, `_leer_instrumentos_vigentes` devolvía `[]`,
    `indice_de_instrumentos([])` devolvía `{}`, y con el índice vacío
    **todo** registro salía `INVARIANTE_INSTRUMENTO`. Sobre una tabla
    virgen -- que es donde vive un backfill -- ni `LoteVacio` (no hay
    vigentes que proteger) ni `VentanaMenguada` (no hay lápidas) saltan,
    así que la ventana se confirmaba con cero escrituras en `concesion` y
    un día entero en `cuarentena`, y la corrida salía con código 0.

    El control positivo -- la misma ventana con la taxonomía cargada no
    lanza, sin el cual una guarda que lanzara SIEMPRE pasaría los dos
    tests de aquí -- es `TestExtremoAExtremo`.

    Que la guarda **aborta la corrida entera** en vez de anotarse como el
    fallo de cada ventana vive desde la Decisión B (2026-10-14) sólo en el
    primer escenario de unidad-6-el-backfill-vacio-no-es-silencioso.feature,
    que proyecta tres ventanas y además exige que no salga ningún resumen y
    que `concesion` y `cuarentena` sigan vacías."""

    def test_proyectar_una_ventana_sin_la_taxonomia_cargada_aborta(self, conn):
        cargar_fixture_en_l0(conn)
        # La taxonomía NO se carga: es exactamente el olvido de operación
        # que la guarda nombra.

        with pytest.raises(TaxonomiaInstrumentosVacia) as excinfo:
            proyectar_ventana(conn, ventana=VENTANA)

        mensaje = str(excinfo.value)
        assert "instrumentos" in mensaje
        # El mensaje dice el ARREGLO, no sólo el síntoma: es un error de
        # operación y quien lo lee tiene que saber qué correr.
        assert "taxonomias" in mensaje

    def test_no_se_cuarentena_ni_un_registro_antes_de_abortar(self, conn):
        """Lo que separa esta guarda de "la ventana acaba fallando de
        todos modos": aborta **antes** del primer registro, así que no
        deja ni una fila de cuarentena ni una de `concesion`."""
        cargar_fixture_en_l0(conn)

        with pytest.raises(TaxonomiaInstrumentosVacia):
            proyectar_ventana(conn, ventana=VENTANA)

        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA) == []
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA) == []
        assert ultimo_valor_de_la_secuencia(conn) == 1


class TestElUmbralDeCuarentenaEstaDerivado:
    """Unidad 6, C-42, segunda mitad, en aritmética pura: el umbral y sus
    bordes, sin base de datos. Los tres números son los tres medidos sobre
    la misma población -- las 291 organizaciones del día de la fixture.

    **Y desde la ronda A de arreglos, también sobre los dos mega-días.**
    Hasta entonces toda la población de `leidos` en esta clase era
    `{0, 1, 291}`: la cara 4 del defecto de la casa -- la rama a la escala
    en la que esta guarda va a correr de verdad no existía para los tests.
    Lo que 291 no puede ver, medido: `UMBRAL_CUARENTENA = 0.9954` se
    comporta a 291 exactamente igual que 0,995 (pasa 289, rechaza 290, y el
    mensaje sigue diciendo 99,5 %) y a 4.596 deja perder una fila más."""

    #: Los dos mega-días que la unidad 6 recorrió enteros, con el techo que
    #: `UMBRAL_CUARENTENA` les deja: `(leidos, pasa_hasta, rechaza_desde)`.
    #: 4.291 es 2025-12-01 y 4.596 es 2025-11-03 -- las dos cifras están
    #: medidas y escritas en `db/paginas_redactadas.py:979` y `db/concesiones_versionadas.py:185`, no elegidas
    #: aquí. El techo es `⌊0,995·n⌋`, calculado a mano a propósito: un
    #: esperado derivado de la misma fórmula que la guarda no comprueba
    #: nada.
    MEGA_DIAS = ((4291, 4269, 4270), (4596, 4573, 4574))

    def test_el_escenario_de_aceptacion_de_la_unidad_4_queda_por_debajo(self):
        """289 de 291 = 99,312 % es un estado que este repositorio
        **sostiene a propósito** (criterio de aceptación de la unidad 4:
        cuarentena y reproceso desde L0 sin red). El umbral tiene que
        dejarlo pasar o habría que desactivarlo para trabajar.

        Y por eso esta guarda no necesita suelo, al revés que
        `concesiones_versionadas.MINIMO_PARA_JUZGAR_MERMA`: un umbral que
        deja pasar 289 de 291 está por encima de 1/2, así que una
        cuarentena suelta sólo lo supera en una ventana de un registro."""
        proyeccion._verificar_tasa_de_cuarentena(ventana=VENTANA, leidos=291, cuarentenados=289)

    def test_un_registro_mas_ya_lo_supera(self):
        """Y justo por encima, rechaza: el umbral no es decorativo."""
        with pytest.raises(proyeccion.CuarentenaExcesiva):
            proyeccion._verificar_tasa_de_cuarentena(
                ventana=VENTANA, leidos=291, cuarentenados=290
            )

    def test_el_cero_por_vacio_no_se_juzga_y_el_cero_por_roto_si(self):
        """La restricción 6 de la unidad, en dos líneas: una ventana que
        no trajo nada no es asunto de esta guarda (ese cero es de
        `LoteVacio` y de `conteos_dia.accion = 'vacia'`); una que trajo
        uno y no escribió ninguno sí."""
        proyeccion._verificar_tasa_de_cuarentena(ventana=VENTANA, leidos=0, cuarentenados=0)
        with pytest.raises(proyeccion.CuarentenaExcesiva):
            proyeccion._verificar_tasa_de_cuarentena(ventana=VENTANA, leidos=1, cuarentenados=1)

    def test_el_techo_del_mega_dia_esta_en_filas_y_no_solo_en_porcentaje(self):
        """**Cara 4 del defecto de la casa, cerrada.** La consecuencia que
        el comentario de `UMBRAL_CUARENTENA` publica --"una ventana puede
        perder hasta el 99,4 %"-- es el techo de una ventana de 291 filas:
        289 concesiones. Sobre el mayor día real del año son **4.573**, y
        esa magnitud no aparecía en ningún sitio del código.

        Qué otra cosa podría satisfacer estas aserciones: cualquier guarda
        que aceptase `techo` y rechazase `uno_mas` para los dos mega-días.
        Eso es exactamente la propiedad, no una coincidencia -- el par
        (pasa, rechaza) en el borde es lo único que fija un umbral. Lo que
        NO afirman, y hace falta decirlo: que 0,995 sea el valor correcto.
        Afirman qué precio tiene, con su denominador."""
        for leidos, techo, uno_mas in self.MEGA_DIAS:
            proyeccion._verificar_tasa_de_cuarentena(
                ventana=VENTANA, leidos=leidos, cuarentenados=techo
            )
            with pytest.raises(proyeccion.CuarentenaExcesiva):
                proyeccion._verificar_tasa_de_cuarentena(
                    ventana=VENTANA, leidos=leidos, cuarentenados=uno_mas
                )

    def test_el_mensaje_del_mega_dia_lleva_su_denominador_real_y_no_el_de_291(self):
        """Restricción 5 a escala de mega-día. Un mensaje probado sólo
        sobre 291 no acredita que el denominador sea el de la ventana en
        vez de una constante: aquí el denominador es 4.596."""
        with pytest.raises(proyeccion.CuarentenaExcesiva) as excinfo:
            proyeccion._verificar_tasa_de_cuarentena(
                ventana=VENTANA, leidos=4596, cuarentenados=4574
            )

        mensaje = str(excinfo.value)
        assert "4596" in mensaje
        assert "4574" in mensaje
        assert proyeccion.POBLACION_CUARENTENA in mensaje

    def test_el_mensaje_lleva_denominador_y_nombre_de_poblacion(self):
        """Restricción 5 de la unidad: toda cifra publicada lleva su
        denominador y el nombre de su población. Una tasa a secas no dice
        sobre qué se ha medido."""
        with pytest.raises(proyeccion.CuarentenaExcesiva) as excinfo:
            proyeccion._verificar_tasa_de_cuarentena(
                ventana=VENTANA, leidos=291, cuarentenados=291
            )

        mensaje = str(excinfo.value)
        assert "291" in mensaje
        assert proyeccion.POBLACION_CUARENTENA in mensaje
        assert "99,5" in mensaje or "99.5" in mensaje


@pytest.mark.db
class TestTasaDeCuarentenaSobreLaVentana:
    """La misma guarda atravesando el conductor entero, con población de
    verdad: las 291 organizaciones del fixture contra una taxonomía que
    tiene filas pero ninguna que empareje.

    El control positivo -- 289 de 291, el escenario de aceptación de la
    unidad 4, se confirma -- atraviesa el conductor en
    `TestUnaRoturaSobreUnaFilaYaResuelta::test_un_replay_ordinario_no_cuenta_como_reabierta`
    y en `TestLaCuotaDeRangoSobrePoblacionReal`; el mensaje con su
    denominador y su población, en `TestElUmbralDeCuarentenaEstaDerivado`."""

    def test_no_queda_escrita_ni_una_fila_de_las_291_cuarentenas(self, conn):
        """La guarda salta con las 291 filas de cuarentena ya insertadas
        en la transacción: lo que prueba que la ventana no se confirma es
        que después no quede ninguna."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
            conn,
            excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION, ID_INSTRUMENTO_GARANTIA}),
        )

        with pytest.raises(proyeccion.CuarentenaExcesiva):
            proyectar_ventana(conn, ventana=VENTANA)

        assert cuarentena.cuarentena_pendiente(conn, ventana=VENTANA) == []
        assert concesiones_versionadas.vigentes(conn, ventana=VENTANA) == []

    def test_la_ventana_cuenta_como_fallo_y_el_barrido_sigue(self, conn):
        """A diferencia de la taxonomía vacía, una tasa alta puede ser de
        un día concreto (la fuente publicó un instrumento que la taxonomía
        todavía no tiene), así que se anota y el rango continúa -- pero la
        corrida no sale limpia."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(
            conn,
            excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION, ID_INSTRUMENTO_GARANTIA}),
        )

        resumen = proyectar(conn, date(2026, 9, 3), date(2026, 9, 4))

        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == [VENTANA]
        assert resumen["ventanas"] == 1  # el 2026-09-04, que L0 no sostiene
        assert list(resumen["motivos_de_fallo"]) == [VENTANA]
        assert resumen["motivos_de_fallo"][VENTANA].startswith("CuarentenaExcesiva: ")


#: **Las cinco tasas de cuarentena que este repositorio ha medido sobre
#: datos reales**, `(ventana, leidos, cuarentenados)`, y la población de
#: la que sale `UMBRAL_CUARENTENA_RANGO`. Las cuatro primeras cifras de
#: `leidos` son organizaciones que L0 sostuvo de verdad; la quinta
#: columna de cuarentena que no es cero son las 150 filas de D6-9.
#:
#: | ventana | leídos | cuarentenados |
#: |---|---|---|
#: | 2026-09-03 | 291 | 0 |
#: | 2025-01-01 | 1.585 | 0 |
#: | 2025-06-30 | 5.186 | 0 |
#: | 2025-11-03 | 4.596 | **150** |
#: | 2025-12-01 | 4.291 | 0 |
#:
#: **La procedencia de cada fila, con su cobertura L0 y su fecha de
#: medición, está en `docs/superpowers/specs/ingestion/08-measurements.md`
#: §"Projection L0 -> L1"** -- versionada desde la ronda D, porque hasta
#: entonces vivía en notas de sesión ignoradas por git y en un directorio
#: temporal que se borra.
#:
#: El 2025-06-30 **no** estaba en el encargo del arreglo de la ronda C,
#: que enumeraba cuatro: se añadió porque la población manda sobre la
#: premisa.
CUARENTENA_MEDIDA = (
    ("2026-09-03", 291, 0),
    ("2025-01-01", 1585, 0),
    ("2025-06-30", 5186, 0),
    ("2025-11-03", 4596, 150),
    ("2025-12-01", 4291, 0),
)

#: El agregado de la tabla de arriba: 150 de 15.949 = 0,9405 %. Es la
#: única "tasa de rango" que este repositorio ha medido nunca.
LEIDOS_MEDIDOS = sum(leidos for _, leidos, _ in CUARENTENA_MEDIDA)
CUARENTENADOS_MEDIDOS = sum(c for _, _, c in CUARENTENA_MEDIDA)


def _verificar_rango(
    *,
    leidos,
    cuarentenados,
    proyectadas=("2025-01-01", "2025-01-02"),
    sin_intentar=(),
    con_fallo=(),
):
    """Llamada corta a la guarda pura, con los dos números delante. Las
    tres listas tienen valor por defecto porque los tests del umbral y del
    suelo de denominador hablan de la aritmética, no de qué ventana se
    proyectó -- **dos** ventanas por defecto, que es el otro suelo:
    `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO`, probado aparte."""
    proyeccion._verificar_cuota_de_cuarentena_del_rango(
        leidos=leidos,
        cuarentenados=cuarentenados,
        proyectadas=tuple(proyectadas),
        sin_intentar=tuple(sin_intentar),
        con_fallo=tuple(con_fallo),
    )


class TestLaCuotaDeCuarentenaDeRangoEstaDerivada:
    """La cuota de RANGO, en aritmética pura y sin base de datos: el
    hueco que `UMBRAL_CUARENTENA` dice de sí mismo que no cubre --
    *"juzga cada ventana por separado, así que 365 días al 99 % pasan uno
    a uno"*.

    Toda la población de estos tests está medida: las cinco ventanas de
    `CUARENTENA_MEDIDA` y las dos escalas que separan este umbral de sus
    vecinos. La cara 4 del defecto de la casa se cierra por construcción
    -- `leidos` va de 1 a 365.000 y no de `{0, 1, 291}`."""

    def test_la_poblacion_medida_entera_pasa_en_cualquier_orden(self):
        """**El control positivo que manda.** Las cinco ventanas medidas,
        acumuladas prefijo a prefijo en las 120 ordenaciones posibles:
        ninguna dispara la cuota. Si la disparase, el arreglo estaría
        rechazando lo único que este repositorio ha visto de verdad --
        que es la forma exacta de guarda que hay que desactivar para
        trabajar.

        Las 120 ordenaciones y no sólo la cronológica porque la cuota se
        evalúa **después de cada ventana**: lo que se juzga es cada
        prefijo, y el peor prefijo juzgable es el mega-día de D6-9 con la
        ventana más pequeña detrás (150 de 4.887 = 3,069 %); el 3,2637 %
        del mega-día solo es la cota que fija el umbral, aunque ese
        prefijo de una ventana no llegue a juzgarse."""
        for orden in itertools.permutations(CUARENTENA_MEDIDA):
            leidos = cuarentenados = 0
            for indice, (_ventana, l_ventana, c_ventana) in enumerate(orden):
                leidos += l_ventana
                cuarentenados += c_ventana
                _verificar_rango(
                    leidos=leidos,
                    cuarentenados=cuarentenados,
                    proyectadas=[v for v, _, _ in orden[: indice + 1]],
                    sin_intentar=[v for v, _, _ in orden[indice + 1 :]],
                )

    def test_el_techo_del_rango_esta_en_filas_y_no_solo_en_porcentaje(self):
        """Restricción 5 aplicada al precio: sobre el mayor día real,
        `UMBRAL_CUARENTENA_RANGO` deja perder **229 filas** de 4.596
        antes de parar la corrida (`⌊0,05·4.596⌋ = 229`, calculado a mano:
        un esperado derivado de la fórmula de la guarda no comprueba
        nada). La ventana sola dejaba perder 4.573.

        **El denominador son 4.596 acumulados sobre DOS ventanas o más**
        -- las que `_verificar_rango` pone por defecto --, no un día
        corrido como su propio rango: ahí esta cuota no juzga y el precio
        es otro. Lo mide el test de abajo; esta cifra no se publica sin
        él."""
        _verificar_rango(leidos=4596, cuarentenados=229)
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            _verificar_rango(leidos=4596, cuarentenados=230)

    def test_las_229_filas_no_son_el_precio_de_un_dia_corrido_solo(self):
        """**El sesgo de la cifra de arriba, aplicado en vez de sabido**
        (C-47 es exactamente este defecto: una medición con denominador y
        población correctos cuyo sesgo conocido nunca se aplica).

        `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2` sale del mismo commit
        que el umbral, así que el mayor día real corrido como su propio
        rango **no llega nunca a esta cuota**: no pierde 229 de 4.596,
        puede perder los 4.596 menos los 23 que la guarda de ventana
        confirma. Las 229 son el precio de un rango de dos ventanas o más
        cuyo acumulado sea 4.596."""
        # Un día solo, a la tasa que la guarda de ventana confirma a
        # propósito: esta cuota no dice nada.
        _verificar_rango(leidos=4596, cuarentenados=4573, proyectadas=["2025-11-03"])
        # Y tampoco a 230, que es donde sí para en cuanto hay dos ventanas.
        _verificar_rango(leidos=4596, cuarentenados=230, proyectadas=["2025-11-03"])
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            _verificar_rango(
                leidos=4596, cuarentenados=230, proyectadas=["2025-11-03", "2025-11-04"]
            )

    def test_el_suelo_esta_derivado_del_umbral_y_no_elegido(self):
        """`MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO` es el denominador a partir
        del cual **una cuarentena suelta** -- el caso ordinario, y medido:
        las 150 de D6-9 existen en producción -- deja de superar la cuota.
        Por debajo la superaría, y la guarda rechazaría el funcionamiento
        normal en vez de una anomalía.

        Escrito como la propiedad y no como la fórmula: `1 / 19 = 5,26 %`
        está por encima del 5 % y `1 / 20 = 5 %` no."""
        suelo = proyeccion.MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO
        assert 1 > proyeccion.UMBRAL_CUARENTENA_RANGO * (suelo - 1)
        assert 1 <= proyeccion.UMBRAL_CUARENTENA_RANGO * suelo
        for leidos in range(suelo, 6000):
            _verificar_rango(leidos=leidos, cuarentenados=1)

    def test_en_el_suelo_la_cuota_ya_juzga(self):
        """Y el otro lado del suelo, que es lo que impide que sea una
        puerta abierta: en cuanto el rango acumula el denominador del
        suelo, una ventana que se va entera a cuarentena para la corrida."""
        suelo = proyeccion.MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO
        _verificar_rango(leidos=suelo - 1, cuarentenados=suelo - 1)
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            _verificar_rango(leidos=suelo, cuarentenados=suelo)

    def test_el_hueco_entre_los_dos_suelos_esta_medido_y_no_supuesto(self):
        """**El hueco que ninguna de las dos guardas ve**, escrito como
        test porque un hueco declarado es lo más barato de verificar y lo
        más fácil de olvidar.

        El comentario de `MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO` dice que lo
        que el suelo deja pasar lo tapa `UMBRAL_CUARENTENA`, *"que juzga
        esa ventana entera y a 1/1 lanza"*. Es cierto a 1/1 y falso en
        medio: tres ventanas de 6 registros con 2 en cuarentena cada una
        son **6 de 18 = 33,33 %** perdido, y no lo ve ninguna de las dos --
        el rango no llega al suelo de denominador (18 < 20) y cada ventana
        está en el 33 %, lejísimos del 99,5 %.

        No es alcanzable con la población real medida (el día más pequeño
        que este repositorio ha proyectado trae 291 organizaciones), y por
        eso el hueco se declara en vez de cerrarse. Si alguien mueve
        cualquiera de los dos suelos, este test dice qué deja de ser
        cierto."""
        _verificar_rango(
            leidos=18, cuarentenados=6, proyectadas=["2025-01-01", "2025-01-02", "2025-01-03"]
        )
        for _ in range(3):
            proyeccion._verificar_tasa_de_cuarentena(
                ventana="2025-01-01", leidos=6, cuarentenados=2
            )

    def test_un_rango_de_una_sola_ventana_no_es_un_rango(self):
        """**El segundo suelo, y lo midió la tanda.** Con una sola ventana
        confirmada, `leidos` y `cuarentenados` del rango SON los de la
        ventana: las dos guardas juzgarían el mismo número con dos
        umbrales. Y ese número tiene decisión del propietario detrás --
        289 de 291 es el escenario de aceptación de la unidad 4, un día
        que se confirma a propósito. La cuota de rango sólo habla de la
        COMPOSICIÓN de ventanas, que es lo que la de ventana no ve.

        En cuanto hay dos, habla."""
        _verificar_rango(leidos=291, cuarentenados=289, proyectadas=["2026-09-03"])
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            _verificar_rango(
                leidos=291, cuarentenados=289, proyectadas=["2026-09-03", "2026-09-04"]
            )

    def test_el_mensaje_lleva_numerador_denominador_porcentaje_umbral_y_poblacion(self):
        """Restricción 5 de la unidad 6, en el sitio donde se lee. Y la
        población es **otra** que la de la ventana: el denominador de
        rango sólo suma las ventanas que se llegaron a proyectar."""
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _verificar_rango(
                leidos=4596,
                cuarentenados=460,
                proyectadas=["2025-11-03", "2025-11-04"],
                sin_intentar=["2025-11-05", "2025-11-06"],
            )

        mensaje = str(excinfo.value)
        assert "460" in mensaje
        assert "4596" in mensaje
        assert "10.009%" in mensaje  # 460/4596, con tres decimales
        assert f"{proyeccion.UMBRAL_CUARENTENA_RANGO:.1%}" in mensaje
        # La población lleva dentro cuántas ventanas aportaron el
        # denominador, así que se nombra con su cifra. **Esta afirmación no
        # vale por sí sola** -- compara la constante consigo misma, que es
        # como la ronda C dejó pasar un nombre falso --; quien comprueba
        # que el nombre dice la verdad es
        # `TestElParteDeUnaCorridaParada::test_el_nombre_de_la_poblacion_se_comprueba_contra_la_aritmetica`,
        # que escribe el texto a mano contra la aritmética.
        assert proyeccion.POBLACION_CUARENTENA_RANGO.format(ventanas=2) in mensaje

    def test_el_mensaje_dice_lo_proyectado_lo_fallido_y_lo_que_no_se_intento(self):
        """Lo que un operador necesita para reanudar sin volver a
        proyectar lo que ya está: qué se intentó, qué falló y **desde
        dónde** sigue pendiente. Y que no se pueda leer como "rango
        completo"."""
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _verificar_rango(
                leidos=1000,
                cuarentenados=500,
                proyectadas=["2025-01-01", "2025-01-03"],
                sin_intentar=["2025-01-04", "2025-01-05", "2025-01-06"],
                con_fallo=["2025-01-02"],
            )

        error = excinfo.value
        assert error.proyectadas == ("2025-01-01", "2025-01-03")
        assert error.sin_intentar == ("2025-01-04", "2025-01-05", "2025-01-06")
        assert error.con_fallo == ("2025-01-02",)
        mensaje = str(error)
        assert "2025-01-02" in mensaje  # la que falló, por su nombre
        assert "2025-01-04" in mensaje and "2025-01-06" in mensaje  # lo pendiente
        assert "no se" in mensaje.lower()


class TestElBordeDeLaUltimaVentanaDelRango:
    """Cuando la cuota salta en la **última** ventana (`sin_intentar`
    vacío) no queda nada por intentar: el rango se intentó entero y
    terminó por encima de la cuota. **No es lo mismo que una corrida
    parada a mitad**, y el operador tiene que hacer una cosa distinta
    --mirar la tasa, no reanudar--, así que el parte tiene que decir una
    cosa distinta.

    Es, además, el desenlace **más probable** de un backfill real: la tasa
    acumulada se cruza tarde, no en la ventana 2.

    Hasta la ronda D esta rama no tenía un solo test encima y el mensaje
    decía a la vez *"no queda ninguna ventana por intentar"* y *"Mírala
    antes de reanudar por la primera ventana que no se intentó"* -- una
    instrucción que no se puede seguir."""

    def test_sin_ventanas_pendientes_el_parte_no_promete_una_para_reanudar(self):
        """500 de 9.192 (5,44 %) en un rango de dos ventanas, las dos
        confirmadas. La cuota salta y no hay ninguna ventana pendiente."""
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _verificar_rango(
                leidos=9192,
                cuarentenados=500,
                proyectadas=["2025-01-01", "2025-01-02"],
                sin_intentar=[],
            )

        error = excinfo.value
        mensaje = str(error)
        assert error.sin_intentar == ()
        assert error.rango_intentado_entero is True
        # Lo que no se puede prometer: una ventana que no existe.
        assert "reanudar por la primera ventana que no se intentó" not in mensaje
        # Ni llamar "parada" a una corrida que llegó al final del rango.
        assert "la corrida se para en" not in mensaje
        # Lo que sí es cierto, y es lo único que era cierto antes.
        assert "no queda ninguna ventana por intentar" in mensaje
        assert "El rango se intentó entero" in mensaje

    def test_con_ventanas_pendientes_el_parte_sigue_diciendo_por_donde_reanudar(self):
        """**Control positivo, y es el que hace que el de arriba
        signifique algo**: el caso de la corrida parada a mitad no cambia.
        Un mensaje que dejase de decir por dónde reanudar pasaría el test
        de arriba y rompería éste."""
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _verificar_rango(
                leidos=9192,
                cuarentenados=500,
                proyectadas=["2025-01-01", "2025-01-02"],
                sin_intentar=["2025-01-03", "2025-01-04"],
            )

        error = excinfo.value
        mensaje = str(error)
        assert error.rango_intentado_entero is False
        assert "la corrida se para en '2025-01-02'" in mensaje
        assert "reanudar por la primera ventana que no se intentó" in mensaje
        assert "2 ventana(s) NO se han intentado (2025-01-03..2025-01-04)" in mensaje
        assert "El rango se intentó entero" not in mensaje
DIAS_DE_2025 = 365


class TestLaCuotaDeRangoAEscalaDeAnio:
    """El conductor de rango con **365 ventanas**, no tres. Los tamaños de
    `leidos` son los medidos (`CUARENTENA_MEDIDA`), y las dos escalas que
    pide la cara 4 están las dos: la que la cuota tiene que dejar pasar
    (un año como el medido) y la que tiene que rechazar (el año al 99 %
    que `UMBRAL_CUARENTENA` deja pasar ventana a ventana)."""

    def _tamano_medido(self, ventana: str) -> tuple[int, int]:
        """El tamaño de una de las cinco ventanas medidas, rotando. Un año
        de días de 291 registros no sería un año de este backfill."""
        dia = date.fromisoformat(ventana)
        _, leidos, cuarentenados = CUARENTENA_MEDIDA[dia.toordinal() % len(CUARENTENA_MEDIDA)]
        return leidos, cuarentenados

    def test_un_anio_como_el_medido_se_proyecta_entero(self, monkeypatch):
        """**Control positivo a escala de año.** 365 ventanas con los
        tamaños y las cuarentenas medidos -- incluidos los días con las
        150 filas de D6-9 -- y la corrida llega a Nochevieja. Un umbral
        que parase aquí sería un umbral que hay que desactivar para
        hacer el backfill."""
        intentadas = plan_de_ventanas(monkeypatch, self._tamano_medido)

        resumen = proyectar(object(), ENERO, NOCHEVIEJA)

        assert len(intentadas) == DIAS_DE_2025
        assert resumen["ventanas"] == DIAS_DE_2025
        assert resumen["fallos"] == 0
        assert resumen["leidos"] > 1_000_000  # población de rango de verdad
        assert resumen["cuarentenados"] / resumen["leidos"] < proyeccion.UMBRAL_CUARENTENA_RANGO

    def test_el_anio_al_99_por_ciento_que_la_ventana_deja_pasar_se_para_en_el_dia_2(
        self, monkeypatch
    ):
        """**El hueco, cerrado.** 4.573 de 4.596 (99,4996 %) es la tasa
        medida que `UMBRAL_CUARENTENA` confirma ventana a ventana (lo fija
        `TestElUmbralDeCuarentenaEstaDerivado::test_el_techo_del_mega_dia_esta_en_filas_y_no_solo_en_porcentaje`,
        sin lo cual esto no sería el hueco sino un duplicado): 23
        filas escritas de un mega-día y la corrida saliendo con 0. A 365
        días eso son 365 ventanas "procesadas", 1.669.145 filas retenidas
        y 8.395 escritas -- medido, no supuesto.

        Para en la **segunda**, que es donde empieza a haber rango
        (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO`): 9.192 leídos en vez
        de 1.677.540."""
        intentadas = plan_de_ventanas(monkeypatch, lambda _v: (4596, 4573))

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyectar(object(), ENERO, NOCHEVIEJA)

        error = excinfo.value
        assert intentadas == ["2025-01-01", "2025-01-02"]
        assert error.proyectadas == ("2025-01-01", "2025-01-02")
        assert error.leidos == 2 * 4596
        assert len(error.sin_intentar) == DIAS_DE_2025 - 2
        assert error.sin_intentar[0] == "2025-01-03"
        assert error.sin_intentar[-1] == "2025-12-31"

    def test_un_anio_al_4_5_por_ciento_pasa_y_uno_al_5_5_se_para(self, monkeypatch):
        """La población que separa 0,05 de los dos vecinos que la
        derivación consideró -- 4 % y 6,5 % --, a escala de año y
        atravesando el conductor: 365 ventanas de 10.000 al 4,5 % llegan a
        Nochevieja (a 4 % se pararían); al 5,5 % la corrida para (a 6,5 %
        seguiría)."""
        intentadas = plan_de_ventanas(monkeypatch, lambda _v: (10000, 450))
        resumen = proyectar(object(), ENERO, NOCHEVIEJA)
        assert resumen["ventanas"] == DIAS_DE_2025
        assert len(intentadas) == DIAS_DE_2025

        plan_de_ventanas(monkeypatch, lambda _v: (10000, 550))
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            proyectar(object(), ENERO, NOCHEVIEJA)

    def test_las_ventanas_que_fallan_no_entran_en_el_denominador(self, monkeypatch):
        """La población de esta cuota tiene nombre propio porque su
        denominador **no** es el rango: una ventana que falló no escribió
        nada y no aporta `leidos`. Aquí la mitad del rango falla y el
        denominador es exactamente el de la otra mitad."""

        fallidas = ("2025-01-01", "2025-01-02", "2025-01-03")

        def plan(ventana):
            if ventana in fallidas:
                return concesiones_versionadas.LoteVacio(f"{ventana}: L1 sostiene lo que L0 ya no trae")
            return (1000, 100)

        plan_de_ventanas(monkeypatch, plan)

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyectar(object(), ENERO, NOCHEVIEJA)

        error = excinfo.value
        # Tres ventanas fallidas delante y el denominador sigue siendo el
        # de las dos que se proyectaron: 200/2.000, no 200/5.000.
        assert error.con_fallo == fallidas
        assert error.proyectadas == ("2025-01-04", "2025-01-05")
        assert error.leidos == 2000
        assert error.cuarentenados == 200

    def test_la_cuota_se_evalua_por_prefijos_y_eso_es_la_decision(self, monkeypatch):
        """**Dónde se evalúa, pinchado como propiedad.** Evaluar después
        de cada ventana es evaluar cada PREFIJO, y el final del rango es
        uno de ellos: detecta todo lo que detectaría una evaluación al
        final, y además para antes de escribir el resto.

        El precio, que se dice en voz alta: un mismo conjunto de ventanas
        da un veredicto distinto según el orden. Diez ventanas al 90 % al
        principio paran la corrida en la primera; las mismas diez al final
        quedan diluidas por los 355 días limpios (9.000 de 365.000 =
        2,47 %) y no la paran. La cuota juzga el prefijo tal y como es, no
        como habría acabado."""
        rotas_al_principio = {(ENERO + timedelta(days=n)).isoformat() for n in range(10)}
        intentadas_al_principio = plan_de_ventanas(
            monkeypatch,
            lambda v: (1000, 900) if v in rotas_al_principio else (1000, 0),
        )
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyectar(object(), ENERO, NOCHEVIEJA)
        assert excinfo.value.proyectadas == ("2025-01-01", "2025-01-02")
        assert len(intentadas_al_principio) == 2  # 363 días sin escribir nada

        rotas_al_final = {(NOCHEVIEJA - timedelta(days=n)).isoformat() for n in range(10)}
        intentadas = plan_de_ventanas(
            monkeypatch,
            lambda v: (1000, 900) if v in rotas_al_final else (1000, 0),
        )
        resumen = proyectar(object(), ENERO, NOCHEVIEJA)
        assert len(intentadas) == DIAS_DE_2025
        assert resumen["cuarentenados"] == 9000
        assert resumen["cuarentenados"] / resumen["leidos"] < proyeccion.UMBRAL_CUARENTENA_RANGO

    def test_al_completar_ve_la_ventana_que_dispara_la_cuota(self, monkeypatch):
        """El parte por ventana se emite antes de que la cuota pare: quien
        lee la salida ve la ventana que la disparó, no un corte a
        oscuras."""
        plan_de_ventanas(monkeypatch, lambda _v: (4596, 4573))
        vistas: list[str] = []

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            proyectar(object(), ENERO, NOCHEVIEJA, al_completar=lambda r: vistas.append(r.ventana))

        assert vistas == ["2025-01-01", "2025-01-02"]


#: Las 2.739 organizaciones reales del 2025-11-20 (`organizaciones_2025-11-20.json`),
#: repartidas en las tres páginas con las que se capturaron. Medido con el
#: parser real: con la taxonomía completa, **0 de 2.739** caen en
#: cuarentena; sin `SUBVENCIÓN Y ENTREGA DINERARIA...` (id 1), **2.438 de
#: 2.739 = 89,01 %** -- por debajo de `UMBRAL_CUARENTENA`, así que la
#: ventana se confirma, que es justo lo que hace falta para probar la
#: cuota de rango con población real.
F_DIA_REAL_2025 = "organizaciones_2025-11-20"
VENTANA_REAL_2025 = "2025-11-20"
CUARENTENA_REAL_SIN_SUBVENCION = 2438
ORGANIZACIONES_REALES_2025 = 2739


def _cargar_dia_real_de_2025_en_l0(conn) -> None:
    """Carga el día real de 2.739 organizaciones en L0 con la misma
    estructura de páginas con la que se capturó (`paginas_capturadas`):
    tres páginas de `pageSize=10000` con 867, 532 y 1.340 supervivientes y
    sus descartes de persona física. No se fabrica nada y no se
    subsamplea: el denominador de los tests de abajo es el real."""
    fixture = cargar(f"{F_DIA_REAL_2025}.json")
    registros = fixture["registros"]
    inicio = 0
    for pagina in fixture["paginas_capturadas"]:
        supervivientes = pagina["recibidos"] - pagina["descartados"]
        paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=VENTANA_REAL_2025,
            page_size=fixture["page_size_capturado"],
            pagina=pagina["numero"],
            total_elements=fixture["total_elements"],
            registros=registros[inicio : inicio + supervivientes],
            descartados=pagina["descartados"],
            source_url=f"{fixture['url_pagina_0']}&_pagina={pagina['numero']}",
        )
        inicio += supervivientes
    assert inicio == len(registros) == ORGANIZACIONES_REALES_2025


@pytest.mark.db
class TestLaCuotaDeRangoSobrePoblacionReal:
    """La cuota de rango atravesando el conductor entero, con las 2.739
    organizaciones verbatim del 2025-11-20 y una taxonomía a la que le
    falta el instrumento dominante -- la causa real y medida de una
    cuarentena masiva (la revisión de la unidad 4 la disparó cambiando
    una palabra de una descripción).

    89,01 % es el número que hace falta: por debajo de
    `UMBRAL_CUARENTENA`, así que la ventana **se confirma** y el hueco
    que esta guarda cierra queda a la vista."""

    def test_para_la_corrida_nombrando_las_dos_cifras_reales(self, conn):
        _cargar_dia_real_de_2025_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyectar(conn, date(2025, 11, 20), date(2025, 11, 30))

        error = excinfo.value
        assert error.leidos == ORGANIZACIONES_REALES_2025
        assert error.cuarentenados == CUARENTENA_REAL_SIN_SUBVENCION
        # Dos ventanas confirmadas -- el día real y el 21, que L0 no
        # sostiene -- porque con una sola la cuota de rango no juzga
        # (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO`). Un día vacío suma
        # ventana y no suma denominador, que es exactamente lo que dice el
        # nombre de la población.
        assert error.proyectadas == (VENTANA_REAL_2025, "2025-11-21")
        assert len(error.sin_intentar) == 9
        assert error.sin_intentar[0] == "2025-11-22"
        mensaje = str(error)
        assert str(CUARENTENA_REAL_SIN_SUBVENCION) in mensaje
        assert str(ORGANIZACIONES_REALES_2025) in mensaje
        # Sobre población real, el texto entero: las 2.739 organizaciones
        # salieron de UNA ventana, pero el denominador lo aportan las dos
        # que se llegaron a proyectar -- la del día real y el día vacío del
        # 21, que suma ventana y no suma denominador. El nombre de la
        # población lo dice con su cifra.
        assert (
            f"{CUARENTENA_REAL_SIN_SUBVENCION} de los {ORGANIZACIONES_REALES_2025} "
            "registros de organización que L0 sostuvo para las 2 ventana(s) del "
            "rango que se llegaron a proyectar en cuarentena"
        ) in mensaje

    def test_lo_ya_confirmado_sigue_escrito_porque_la_cuota_no_deshace(self, conn):
        """Lo que esta guarda **no** puede hacer, medido en vez de
        prometido: la ventana ya hizo su `commit` antes de que la cuota
        mirase, así que las 301 concesiones y las 2.438 cuarentenas siguen
        ahí. Parar la corrida es dejar de escribir más, no deshacer -- y
        el camino de vuelta desde L0 sigue intacto."""
        _cargar_dia_real_de_2025_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            proyectar(conn, date(2025, 11, 20), date(2025, 11, 30))

        vigentes = concesiones_versionadas.vigentes(conn, ventana=VENTANA_REAL_2025)
        pendientes = cuarentena.cuarentena_pendiente(conn, ventana=VENTANA_REAL_2025)
        assert len(vigentes) == ORGANIZACIONES_REALES_2025 - CUARENTENA_REAL_SIN_SUBVENCION
        assert len(pendientes) == CUARENTENA_REAL_SIN_SUBVENCION

    def test_el_dia_de_aceptacion_de_la_unidad_4_corrido_como_rango_sigue_saliendo_limpio(
        self, conn
    ):
        """**El control positivo que midió el segundo suelo.** 289 de 291
        a cuarentena es el escenario de aceptación de la unidad 4, y
        `unidad-6-el-volumen-de-l1-se-mide-con-denominador.feature` lo
        corría como rango de un día (retirado por la decisión B,
        2026-10-15: este test es ahora quien lo fija). Con la cuota juzgando desde la primera
        ventana, esa corrida se paraba: dos guardas sobre el mismo número,
        y una de ellas contra una decisión del propietario.

        Aquí queda pinchado en la tanda de este módulo para que no vuelva
        a colarse: el día se confirma, la corrida sale limpia y las 289
        filas de cuarentena -- el camino de vuelta desde L0 -- siguen
        ahí."""
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        resumen = proyectar(conn, date(2026, 9, 3), date(2026, 9, 3))

        assert resumen["ventanas"] == 1
        assert resumen["fallos"] == 0
        assert resumen["leidos"] == 291
        assert resumen["cuarentenados"] == 289
        assert len(cuarentena.cuarentena_pendiente(conn, ventana=VENTANA)) == 289

    def test_una_llamada_de_un_dia_no_alcanza_la_cuota_de_rango(self, conn):
        """Diseño T1 §1.11 y §2.10: la proyección programada de T2 proyecta un
        día por llamada, y con un solo día la cuota de rango no puede
        dispararse (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2`).

        La población es la misma que para el rango de arriba, que sí lanza
        `CuotaDeCuarentenaDeRangoExcedida` sobre estos mismos días: el día real
        al 89,01 %, por debajo de `UMBRAL_CUARENTENA`. Llamado solo, el día
        se confirma, el resumen sale sin fallos y sus filas quedan escritas."""
        _cargar_dia_real_de_2025_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))

        resumen = proyectar(conn, date(2025, 11, 20), date(2025, 11, 20))

        assert resumen["fallos"] == 0
        assert resumen["ventanas"] == 1
        assert resumen["cuarentenados"] == CUARENTENA_REAL_SIN_SUBVENCION
        vigentes = concesiones_versionadas.vigentes(conn, ventana=VENTANA_REAL_2025)
        assert len(vigentes) == ORGANIZACIONES_REALES_2025 - CUARENTENA_REAL_SIN_SUBVENCION

    def test_control_positivo_el_mismo_dia_con_la_taxonomia_completa_entra_entero(self, conn):
        """**Cara 2.** La misma población, el mismo rango, la taxonomía
        completa: 2.739 de 2.739 entran y la corrida llega al final. Sin
        esto, una cuota que parase siempre pasaría los tests de arriba que
        esperan la parada."""
        _cargar_dia_real_de_2025_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)

        resumen = proyectar(conn, date(2025, 11, 20), date(2025, 11, 30))

        assert resumen["ventanas"] == 11
        assert resumen["leidos"] == ORGANIZACIONES_REALES_2025
        assert resumen["cuarentenados"] == 0
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA_REAL_2025)) == ORGANIZACIONES_REALES_2025

    def test_main_sale_con_codigo_no_cero_y_el_parte_no_dice_rango_completo(
        self, conn, monkeypatch, capsys
    ):
        """La mitad operativa, sobre la base real: `_main` no puede salir
        con 0 ni imprimir un resumen que se lea como una corrida entera.

        **Las dos afirmaciones que este test tenía no lo comprobaban.**
        `"PARCIAL" in salida` lo pone la cadena literal del `print`, y
        `VENTANA_REAL_2025 in salida` se satisface con la línea que
        `_informar` imprime por cada ventana -- `"2025-11-20"` es a la vez
        el primer día del rango, una línea del informe por ventana y
        contenido del parte. Con el traslado del parte borrado, las dos
        seguían verdes mientras lo que se imprimía era la palabra `None`.
        Ahora el parte se lee como diccionario y se afirma sobre
        `ventanas`/`nuevas`, que **sólo** puede haber puesto el parte."""
        _cargar_dia_real_de_2025_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        conn.commit()
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr("sys.argv", ["proyeccion", "2025-11-20", "2025-11-30"])

        with pytest.raises(SystemExit) as excinfo:
            proyeccion._main()

        assert excinfo.value.code != 0
        salida = capsys.readouterr().out
        parte = parte_impreso(salida, "resumen PARCIAL")
        assert parte["ventanas"] == 2  # el día real y el 21, que L0 no sostiene
        assert parte["leidos"] == ORGANIZACIONES_REALES_2025
        assert parte["cuarentenados"] == CUARENTENA_REAL_SIN_SUBVENCION
        assert parte["nuevas"] == ORGANIZACIONES_REALES_2025 - CUARENTENA_REAL_SIN_SUBVENCION
        assert parte["fallos"] == 0
