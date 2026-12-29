"""Los totales de un ejercicio en L1 y lo que retiene la cuarentena
(`boe_agent.db.totales_anuales`), contra una Postgres real."""

from datetime import date
from decimal import Decimal

import pytest

from boe_agent.db.totales_anuales import (
    nombre_de_la_poblacion_retenida,
    retencion_de_cuarentena,
    totales_de_l1,
)

from tests.apoyo.concesiones import F_UTE, concesiones_de, sembrar
from tests.apoyo.retencion import (
    Q_FETCHED_AT,
    Q_FETCHED_AT_NUEVA,
    Q_VENTANA,
    cuarentenar_posicion,
    cuarentenar_registro,
    registro_l0,
    sembrar_l0,
    sembrar_observacion,
    vigente_de,
)



@pytest.fixture
def bd(conexion_migrada):
    return conexion_migrada


@pytest.mark.db
class TestTotalesDeL1:
    def test_suma_ayuda_equivalente_y_no_importe(self, bd):
        """**La decisión que el criterio nombra.** `ayudaETotal` casa al
        céntimo con la suma de `ayudaEquivalente` en 19 de 19 celdas
        medidas, y con la de `importe` sólo en 17 de 19. Las dos fixturas
        de concesiones tienen `importe == ayudaEquivalente` en todos sus
        años, así que aquí se separan a mano: sin separarlas, sumar la
        columna equivocada pasaría en verde."""
        base = concesiones_de(F_UTE)[0]
        conc = base._replace(
            importe=Decimal("999.99"), ayuda_equivalente=Decimal("100.00")
        )
        sembrar(bd, [conc])
        totales = totales_de_l1(bd, ejercicio=conc.fecha_concesion.year)
        assert totales.por_nif[conc.nif_beneficiario].ayuda_equivalente == Decimal(
            "100.00"
        )

    def test_una_lapida_no_suma(self, bd):
        """`concesion` es versionada y el estado vigente es
        `valid_to IS NULL`. Sumar las versiones cerradas contaría el mismo
        euro dos veces por cada corrección de la fuente."""
        base = concesiones_de(F_UTE)[0]
        vieja = base._replace(ayuda_equivalente=Decimal("1000.00"))
        sembrar(bd, [vieja])
        with bd.cursor() as cur:
            cur.execute("UPDATE concesion SET valid_to = now()")
        nueva = base._replace(ayuda_equivalente=Decimal("7.00"))
        sembrar(bd, [nueva])
        totales = totales_de_l1(bd, ejercicio=base.fecha_concesion.year)
        assert totales.por_nif[base.nif_beneficiario].ayuda_equivalente == Decimal(
            "7.00"
        )

    def test_el_ejercicio_es_el_ano_de_fecha_concesion_y_los_bordes_entran(self, bd):
        """Medido: `ejercicio` de `grandesbeneficiarios` **es** el año de
        `fechaConcesion`, 19 de 19 celdas. Los dos bordes del año se
        prueban porque un `>` en vez de un `>=` sólo se ve en el 1 de
        enero, y un `<=` en vez de un `<` sólo el 31 de diciembre."""
        base = concesiones_de(F_UTE)[0]
        filas = [
            base._replace(
                id=90001,
                cod_concesion="SINT90001",
                fecha_concesion=date(2024, 12, 31),
                ayuda_equivalente=Decimal("1.00"),
            ),
            base._replace(
                id=90002,
                cod_concesion="SINT90002",
                fecha_concesion=date(2025, 1, 1),
                ayuda_equivalente=Decimal("2.00"),
            ),
            base._replace(
                id=90003,
                cod_concesion="SINT90003",
                fecha_concesion=date(2025, 12, 31),
                ayuda_equivalente=Decimal("4.00"),
            ),
            base._replace(
                id=90004,
                cod_concesion="SINT90004",
                fecha_concesion=date(2026, 1, 1),
                ayuda_equivalente=Decimal("8.00"),
            ),
        ]
        sembrar(bd, filas)
        totales = totales_de_l1(bd, ejercicio=2025)
        assert totales.por_nif[base.nif_beneficiario].ayuda_equivalente == Decimal(
            "6.00"
        )

    def test_lleva_los_id_persona_de_cada_nif(self, bd):
        base = concesiones_de(F_UTE)[0]
        sembrar(bd, [base])
        totales = totales_de_l1(bd, ejercicio=base.fecha_concesion.year)
        assert totales.por_nif[base.nif_beneficiario].ids_persona == (base.id_persona,)
        assert base.id_persona in totales.por_id_persona


@pytest.mark.db
class TestLaRetencionSeLeeDeL0PorLasCoordenadasDeCuarentena:
    """`cuarentena` no guarda ni el NIF ni el dinero -- guarda la
    referencia a la observación de L0 y nada más, y esa decisión está
    argumentada en `0007`. Así que los euros retenidos por entidad **no
    son una columna, son una consulta**: las seis coordenadas resuelven a
    una única fila de `l0_paginas` y `posicion` al registro dentro de su
    `contenido`.

    Lo que sale de esa consulta es un NIF y un importe. **El nombre no
    sale**: se lee para extraer el primer token y no se conserva, no se
    imprime y no se escribe en ninguna parte (restricción 1)."""

    def test_lee_el_nif_y_el_dinero_del_registro_crudo(self, bd):
        sembrar_l0(
            bd,
            [
                registro_l0("G11111111 ENTIDAD FABRICADA * UNO", 195.64, 700001),
                registro_l0("A22222222 ENTIDAD FABRICADA DOS", 10.0, 700002),
            ],
        )
        cuarentenar_posicion(bd, posicion=0)
        retencion = retencion_de_cuarentena(bd, ejercicio=2025)
        assert retencion.filas == 1
        (celda,) = retencion.celdas
        assert celda.nif == "G11111111"
        assert celda.id_persona == 700001
        assert celda.ayuda_equivalente == Decimal("195.64")
        assert celda.ventana == Q_VENTANA
        assert retencion.por_nif == {"G11111111": Decimal("195.64")}

    def test_el_nombre_no_sale_de_la_consulta(self, bd):
        """El beneficiario de las 150 filas de D6-9 lleva un asterisco no
        inicial. Se lee para sacarle el primer token y ahí acaba: ni viaja
        en la celda, ni aparece en el parte."""
        sembrar_l0(bd, [registro_l0("G11111111 NOMBRE QUE NO DEBE SALIR *", 1.0, 700001)])
        cuarentenar_posicion(bd, posicion=0)
        retencion = retencion_de_cuarentena(bd, ejercicio=2025)
        assert "NOMBRE QUE NO DEBE SALIR" not in repr(retencion)
        assert not any(
            "NOMBRE" in str(v) for celda in retencion.celdas for v in celda
        )

    def test_una_fila_ya_resuelta_no_retiene_nada(self, bd):
        """`resuelta_en IS NOT NULL` significa que el registro se
        reprocesó y está en L1: contarlo otra vez restaría dos veces el
        mismo euro del mismo hueco."""
        sembrar_l0(bd, [registro_l0("G11111111 ENTIDAD FABRICADA", 50.0, 700001)])
        cuarentenar_posicion(bd, posicion=0, resuelta="2027-01-01T00:00:00+00:00")
        assert retencion_de_cuarentena(bd, ejercicio=2025).filas == 0

    def test_la_ventana_de_otro_ejercicio_no_entra(self, bd):
        """`ventana` **es** la `fecha_concesion` del registro, no una
        etiqueta aproximada: `concesiones_versionadas.guardar_concesiones` rechaza el lote
        entero si alguna concesión trae otra fecha. Por eso el ejercicio de
        la retención se puede filtrar por la ventana, que siempre está y
        siempre es ISO, sin depender de que el registro roto tenga una
        `fechaConcesion` legible."""
        for ventana in ("2024-11-03", "2026-11-03"):
            sembrar_l0(
                bd,
                [registro_l0("G11111111 ENTIDAD FABRICADA", 50.0, 700001)],
                ventana=ventana,
            )
            cuarentenar_posicion(bd, posicion=0, ventana=ventana)
        # Los dos bordes, no sólo el de abajo: con una sola ventana
        # anterior, un límite superior que no limitara pasaría en verde.
        assert retencion_de_cuarentena(bd, ejercicio=2025).filas == 0
        assert retencion_de_cuarentena(bd, ejercicio=2024).filas == 1
        assert retencion_de_cuarentena(bd, ejercicio=2026).filas == 1

    def test_un_registro_sin_importe_legible_cuenta_en_el_denominador(self, bd):
        """Una fila de cuarentena es, por definición, un registro que no se
        pudo normalizar: puede no traer importe. Eso **no** es cero euros
        retenidos, es un euro que no sabemos contar -- y la cuota lo
        publica en vez de redondearlo."""
        sembrar_l0(
            bd,
            [
                registro_l0("G11111111 ENTIDAD FABRICADA", None, 700001),
                registro_l0("A22222222 ENTIDAD FABRICADA", 20.0, 700002),
            ],
        )
        cuarentenar_posicion(bd, posicion=0)
        cuarentenar_posicion(bd, posicion=1)
        retencion = retencion_de_cuarentena(bd, ejercicio=2025)
        assert retencion.filas == 2
        assert retencion.dinero == Decimal("20.0")
        assert retencion.cuota_con_importe_legible.numerador == 1
        assert retencion.cuota_con_importe_legible.denominador == 2

    @pytest.mark.parametrize("campo, valor", [
        ("convocatoria", "UN TÍTULO CON UN NUL \x00 DENTRO"),
        ("convocatoria", "UN TÍTULO CON UN SUSTITUTO \ud800 DENTRO"),
        ("importe", float("nan")),
        ("importe", float("-inf")),
    ])
    def test_una_pagina_que_jsonb_no_admite_se_lee(self, bd, campo, valor):
        """`contenido` es `text`: L0 guarda páginas que un `::jsonb` rechaza.
        El valor va en otro registro de la página, porque el cast la lee entera."""
        vecino = {**registro_l0("A22222222 ENTIDAD FABRICADA", 20.0, 700002), campo: valor}
        sembrar_l0(bd, [vecino, registro_l0("G11111111 ENTIDAD FABRICADA", 195.64, 700001)])
        cuarentenar_posicion(bd, posicion=0)
        cuarentenar_posicion(bd, posicion=1)
        assert retencion_de_cuarentena(bd, ejercicio=2025).por_nif == {
            "A22222222": Decimal("20.0"), "G11111111": Decimal("195.64"),
        }

    @pytest.mark.parametrize("ayuda", [float("nan"), "NaN", "-Infinity", True, "mucho", [1.0]])
    def test_una_ayuda_que_no_es_una_cifra_es_ilegible(self, bd, ayuda):
        """Un `NaN` sumado dejaría en `NaN` los euros de todo el ejercicio."""
        sembrar_l0(bd, [registro_l0("G11111111 ENTIDAD FABRICADA", ayuda, 700001),
                         registro_l0("A22222222 ENTIDAD FABRICADA", 20.0, 700002)])
        cuarentenar_posicion(bd, posicion=0)
        cuarentenar_posicion(bd, posicion=1)
        retencion = retencion_de_cuarentena(bd, ejercicio=2025)
        assert retencion.dinero == Decimal("20.0")
        assert retencion.cuota_con_importe_legible.numerador == 1
        assert retencion.filas == 2

    @pytest.mark.parametrize("id_persona", [None, True, 7.5, [700001], "siete"])
    def test_un_id_persona_que_no_es_un_entero_no_es_ninguno(self, bd, id_persona):
        registro = {**registro_l0("ENTIDAD SIN NIF", 20.0, 700001), "idPersona": id_persona}
        sembrar_l0(bd, [registro])
        cuarentenar_posicion(bd, posicion=0)
        (celda,) = retencion_de_cuarentena(bd, ejercicio=2025).celdas
        assert celda.id_persona is None and celda.ayuda_equivalente == Decimal("20.0")

    def test_dos_paginas_dan_cada_una_lo_suyo(self, bd):
        """El mismo índice en dos páginas son dos registros."""
        for ventana, nif, ayuda in (("2025-11-03", "G11111111", 1.0), ("2025-11-04", "A22222222", 2.0)):
            sembrar_l0(bd, [registro_l0(f"{nif} ENTIDAD FABRICADA", ayuda, 700001)], ventana=ventana)
            cuarentenar_posicion(bd, posicion=0, ventana=ventana)
        assert retencion_de_cuarentena(bd, ejercicio=2025).por_nif == {
            "G11111111": Decimal("1.0"), "A22222222": Decimal("2.0"),
        }

    def test_una_posicion_fuera_de_su_pagina_cuenta_y_no_se_imputa(self, bd):
        sembrar_l0(bd, [registro_l0("G11111111 ENTIDAD FABRICADA", 1.0, 700001)])
        cuarentenar_posicion(bd, posicion=1)
        retencion = retencion_de_cuarentena(bd, ejercicio=2025)
        (celda,) = retencion.celdas
        assert (celda.nif, celda.id_persona, celda.ayuda_equivalente) == (None, None, None)

    def test_la_transaccion_es_del_llamante(self, bd):
        with pytest.raises(RuntimeError):
            bd.autocommit = True
            try:
                retencion_de_cuarentena(bd, ejercicio=2025)
            finally:
                bd.autocommit = False


@pytest.mark.db
class TestLaRetencionCuentaCadaRegistroUnaVez:
    """B3 (diseño `2026-10-15-revision-correcciones-design.md`, DR-5): la
    retención es por REGISTRO, no por fila. Un registro con varias filas
    abiertas -- una por observación o por parser, lo que la base de antes de
    B3 acumulaba -- retiene sus euros una vez, los de su fila más reciente; y
    un registro cuyo `id` tiene concesión vigente no retiene nada: sus euros ya
    están en el total de L1 (los de la versión anterior), y sumarle los de la
    observación cuarentenada lo contaría dos veces."""

    def test_un_registro_con_dos_filas_abiertas_retiene_una_vez_lo_mas_reciente(self, bd):
        vieja = registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        nueva = {**vieja, "ayudaEquivalente": 150.0}
        sembrar_observacion(bd, [vieja], fetched_at=Q_FETCHED_AT)
        sembrar_observacion(bd, [nueva], fetched_at=Q_FETCHED_AT_NUEVA)
        cuarentenar_registro(bd, 0, id_origen=vieja["id"], fetched_at=Q_FETCHED_AT)
        cuarentenar_registro(bd, 0, id_origen=vieja["id"], fetched_at=Q_FETCHED_AT_NUEVA)

        retencion = retencion_de_cuarentena(bd, ejercicio=2025)

        assert retencion.filas == 1
        assert retencion.dinero == Decimal("150.0")
        assert retencion.por_nif == {"G11111111": Decimal("150.0")}

    def test_un_registro_con_concesion_vigente_en_su_celda_no_retiene_nada(self, bd):
        """Su versión vigente está en la misma celda de la conciliación --mismo
        NIF, mismo ejercicio--, así que sus euros ya están en el total de L1.
        Con su control: un registro sin versión vigente sí retiene, en la misma
        página y con el mismo invariante."""
        con_vigente = registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        sin_vigente = registro_l0("A22222222 ENTIDAD FABRICADA", 20.0, 700002)
        sembrar_observacion(bd, [con_vigente, sin_vigente], fetched_at=Q_FETCHED_AT)
        cuarentenar_registro(bd, 0, id_origen=con_vigente["id"])
        cuarentenar_registro(bd, 1, id_origen=sin_vigente["id"])
        sembrar(bd, [vigente_de(con_vigente)])

        retencion = retencion_de_cuarentena(bd, ejercicio=2025)

        assert retencion.filas == 1
        assert retencion.por_nif == {"A22222222": Decimal("20.0")}

    def test_una_vigente_con_otro_nif_no_saca_al_registro(self, bd):
        """La fuente corrigió el beneficiario: los euros de la versión vigente
        están en la celda del NIF viejo, y los del registro en cuarentena no
        están en ninguna de L1. Sacarlo los dejaría fuera de las dos."""
        registro = registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        sembrar_observacion(bd, [registro], fetched_at=Q_FETCHED_AT)
        cuarentenar_registro(bd, 0, id_origen=registro["id"])
        sembrar(bd, [vigente_de(registro, nif_beneficiario="B33333333",
                                  beneficiario_raw="B33333333 ENTIDAD FABRICADA")])

        assert retencion_de_cuarentena(bd, ejercicio=2025).por_nif == {
            "G11111111": Decimal("100.0")
        }

    def test_una_vigente_de_otro_ejercicio_no_saca_al_registro(self, bd):
        """La versión vigente es de otro año: está en el total de L1 de ese
        ejercicio, no en el de éste."""
        registro = registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        sembrar_observacion(bd, [registro], fetched_at=Q_FETCHED_AT)
        cuarentenar_registro(bd, 0, id_origen=registro["id"])
        sembrar(bd, [vigente_de(registro, fecha_concesion=date(2024, 12, 31),
                                  fecha_alta=date(2024, 12, 31))])

        assert retencion_de_cuarentena(bd, ejercicio=2025).por_nif == {
            "G11111111": Decimal("100.0")
        }

    def test_sin_nif_la_celda_es_el_id_persona(self, bd):
        """Un registro sin NIF extraíble se imputa por `idPersona`: sale si su
        versión vigente lleva el mismo, y se queda si lleva otro."""
        mismo = registro_l0("ENTIDAD FABRICADA SIN NIF", 30.0, 700003)
        otro = registro_l0("OTRA ENTIDAD FABRICADA SIN NIF", 40.0, 700004)
        sembrar_observacion(bd, [mismo, otro], fetched_at=Q_FETCHED_AT)
        cuarentenar_registro(bd, 0, id_origen=mismo["id"])
        cuarentenar_registro(bd, 1, id_origen=otro["id"])
        sembrar(bd, [
            vigente_de(mismo, cod_concesion="SINTETICO-3"),
            vigente_de(otro, cod_concesion="SINTETICO-4", id_persona=799999),
        ])

        retencion = retencion_de_cuarentena(bd, ejercicio=2025)

        assert retencion.filas == 1
        assert retencion.por_id_persona == {700004: Decimal("40.0")}

    def test_una_version_cerrada_no_saca_al_registro(self, bd):
        """Sólo una concesión VIGENTE: una lápida no pone los euros en L1."""
        registro = registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        sembrar_observacion(bd, [registro], fetched_at=Q_FETCHED_AT)
        cuarentenar_registro(bd, 0, id_origen=registro["id"])
        sembrar(bd, [concesiones_de(F_UTE)[0]._replace(id=registro["id"])])
        bd.execute("UPDATE concesion SET valid_to = valid_from WHERE id = %s", (registro["id"],))

        assert retencion_de_cuarentena(bd, ejercicio=2025).filas == 1

    def test_la_poblacion_dice_que_cuenta_registros(self, bd):
        poblacion = retencion_de_cuarentena(bd, ejercicio=2025).poblacion
        assert poblacion == nombre_de_la_poblacion_retenida(2025)
        assert "la mas reciente de cada registro" in poblacion
        assert "sin los que tienen concesion vigente en su misma celda" in poblacion
