"""La conciliación contra `grandesbeneficiarios`, y sobre todo **su
cobertura**.

Criterio 1 de la unidad 6: *los totales por entidad concilian contra
`grandesbeneficiarios` sumando `ayudaEquivalente`, y la conciliación
publica su cobertura con denominador.*

## De dónde sale cada población, y por qué hace falta cada una

| población | de dónde | qué hace falsificable |
|---|---|---|
| `grandesbeneficiarios_2026-09-13.json` | 18 filas verbatim de 4 organizaciones | que los cuatro estados se den a la vez sobre datos reales |
| `concesiones_nif_U02560001.json` | 180 concesiones íntegras de una UTE | **casan al céntimo**, contra una suma real |
| `concesiones_nif_Q2866001G.json` | 1.925 de 5.867 concesiones, adelgazada | **discrepan**, sin haber tocado un dato para que discrepe |
| filas fabricadas, aquí mismo | inventadas en este fichero | el cubo sin NIF y las filas sin ninguna clave, que **no pueden comitearse a una fixtura** |

La última fila de esa tabla es una restricción, no una comodidad. El cubo
sin NIF extraíble de `grandesbeneficiarios` es donde viven las personas
físicas extranjeras que BDNS publica sin máscara, y la decisión O1 del
propietario las conserva **en la base de datos, nunca en el repositorio**
(`_constraints.md` 1). Las filas fabricadas de aquí son inventadas de
cabo a rabo: ni su `idPersona`, ni su identificador, ni su nombre
corresponden a nadie.

## Lo que este fichero existe para impedir

*Una conciliación que informa «casan todas» sobre las entidades que
consiguió cruzar.* Es la cara 5 del defecto de la casa —un barrido roto
devuelve cero y el cero se lee como limpio— en la forma que el PLAN de la
unidad predijo antes de empezar. `TestLaCoberturaVaPegadaAlResultado` es
el bloque que la vigila, y cada uno de sus tests se probó por mutación
**por separado**: la tarea 2 de esta unidad declaró dos mutaciones
supervivientes porque tenía dos anclas de la misma propiedad tapándose la
una a la otra.
"""

import copy
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.comandos.conciliacion import (
    CASA,
    DISCREPA,
    SIN_CLAVE,
    SIN_CONTRAPARTIDA,
    Celda,
    CeldaIncoherente,
    CeldaRetenida,
    PoblacionVacia,
    ResultadoConciliacion,
    RetencionCuarentena,
    TotalesL1,
    TotalL1,
    conciliar,
    nombre_de_la_poblacion,
    nombre_de_la_poblacion_retenida,
    retencion_de_cuarentena,
    totales_de_l1,
)
from boe_agent.db.entidades import Cuota
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS
from boe_agent.dominio.nif import extraer_nif
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    indice_de_instrumentos,
    parsear,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

F_GB = "grandesbeneficiarios_2026-09-13.json"
F_UTE = "concesiones_nif_U02560001.json"
F_CRUZ_ROJA = "concesiones_nif_Q2866001G.json"

#: Las cuatro entidades del fichero de agregado, por el papel que juegan.
#: Escritas aquí **además** de en la cabecera del fichero: si sólo
#: vivieran allí, quien estropeara la fixtura podría ajustar la cabecera y
#: estos tests seguirían verdes sobre una población que ya no existe.
NIF_CASA = "U02560001"
NIF_DISCREPA = "Q2866001G"
NIF_SIN_L1 = ("A85309219", "Q2818002D")
GB_FILAS = 18

SOURCE_URL = "https://fixture/conciliacion"


def _cargar(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


# ------------------------------------------------ filas fabricadas de gb


def _fila(nif_o_token, ejercicio, ayuda, id_persona):
    """Una fila del agregado con la forma exacta de la fuente: cuatro
    campos y el identificador como primer token de `beneficiario`."""
    return {
        "idPersona": id_persona,
        "ejercicio": ejercicio,
        "beneficiario": f"{nif_o_token} ENTIDAD FABRICADA {id_persona}",
        "ayudaETotal": ayuda,
    }


def _totales(por_nif=None, por_id=None, ejercicio=2025) -> TotalesL1:
    return TotalesL1(
        ejercicio=ejercicio,
        por_nif={
            k: v if isinstance(v, TotalL1) else TotalL1(Decimal(v), 1, ())
            for k, v in (por_nif or {}).items()
        },
        por_id_persona={
            k: v if isinstance(v, TotalL1) else TotalL1(Decimal(v), 1, ())
            for k, v in (por_id or {}).items()
        },
    )


def _retencion(retenidas=(), ejercicio=2025) -> RetencionCuarentena:
    """La cuarentena propia del ejercicio, como censo de filas y no como
    cifra: `RetencionCuarentena` guarda una celda por fila pendiente y
    deriva de ahí todo lo que publica, igual que `ResultadoConciliacion`.

    Una retención **vacía** es un estado medido legítimo -- "no tenemos
    nada retenido de ese ejercicio" -- y no un valor por defecto: por eso
    todo test que concilie tiene que pasar una, aunque sea ésta."""
    return RetencionCuarentena(
        ejercicio=ejercicio,
        celdas=tuple(
            CeldaRetenida(
                ventana=f"{ejercicio}-11-03",
                invariante="valor_fuera_de_rango",
                nif=nif,
                id_persona=id_persona,
                ayuda_equivalente=None if ayuda is None else Decimal(ayuda),
            )
            for nif, id_persona, ayuda in retenidas
        ),
    )


class TestLosCuatroEstados:
    """Toda fila cae en exactamente uno, y el estado es **derivado**: una
    celda no puede estar etiquetada de una manera y contener otra."""

    def test_una_fila_que_casa_al_centimo(self):
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales({"G11111111": "1000.55"}), retencion=_retencion())
        assert [c.estado for c in r.celdas] == [CASA]
        assert r.celdas[0].diferencia == Decimal(0)

    def test_un_centimo_de_diferencia_ya_es_discrepancia(self):
        """Al céntimo, no «aproximadamente»: las dos celdas que fallaron
        en la medición lo hicieron por 1.415 € sobre 154 M y por
        264.464,91 € sobre 762 M, y una tolerancia las habría tapado."""
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales({"G11111111": "1000.56"}), retencion=_retencion())
        assert [c.estado for c in r.celdas] == [DISCREPA]
        assert r.celdas[0].diferencia == Decimal("-0.01")

    def test_sin_contrapartida_en_l1_no_es_una_discrepancia_de_cero(self):
        """**La distinción que hace falsificable el criterio entero.**
        L1 no tiene nada de esa entidad: eso no es «discrepa por el total
        completo», es «no se pudo comparar». `l1 is None`, no
        `Decimal(0)`, y `diferencia` es `None`, no la cifra de la fuente
        disfrazada de diferencia."""
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales(), retencion=_retencion())
        assert [c.estado for c in r.celdas] == [SIN_CONTRAPARTIDA]
        assert r.celdas[0].l1 is None
        assert r.celdas[0].diferencia is None
        assert r.discrepancias == ()

    def test_un_cero_de_verdad_en_l1_si_es_una_discrepancia(self):
        """Control positivo del test de arriba: si L1 sostiene cero euros
        para esa entidad y la fuente dice mil, eso **sí** es una
        discrepancia. Sin este test, tratar la ausencia como cero y
        tratar el cero como ausencia darían el mismo verde."""
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales({"G11111111": "0"}), retencion=_retencion())
        assert [c.estado for c in r.celdas] == [DISCREPA]
        assert r.celdas[0].l1 == Decimal(0)

    def test_una_fila_sin_nif_se_rescata_por_id_persona(self):
        """Restricción 2: por NIF extraído **y por `idPersona`**. El
        identificador fabricado tiene la forma que `_medido.md` §4.3 mide
        como la más frecuente del cubo sin NIF (12 dígitos, 162 de 269) y
        no es el de nadie."""
        filas = [_fila("900000011001", 2025, 500.0, 700002)]
        r = conciliar(filas, ejercicio=2025, totales=_totales(por_id={700002: "500.00"}), retencion=_retencion())
        assert [c.estado for c in r.celdas] == [CASA]
        assert r.celdas[0].clave == "id_persona"
        assert r.celdas[0].nif is None

    def test_una_fila_sin_nif_y_sin_id_persona_no_tiene_clave_alguna(self):
        filas = [{"beneficiario": "ZZ99 ENTIDAD FABRICADA", "ejercicio": 2025,
                  "ayudaETotal": 7.0}]
        r = conciliar(filas, ejercicio=2025, totales=_totales(), retencion=_retencion())
        assert [c.estado for c in r.celdas] == [SIN_CLAVE]
        assert r.celdas[0].clave is None

    def test_el_nif_manda_y_el_id_persona_no_reintenta(self):
        """Una fila **con** NIF que L1 no conoce queda sin contrapartida
        aunque su `idPersona` sí esté en L1. Reintentar convertiría «L1 no
        tiene a esta entidad» en «L1 la tiene bajo otra clave» sin
        haberlo comprobado, y las dos claves no son el mismo
        identificador mientras nadie lo mida."""
        filas = [_fila("G11111111", 2025, 1000.0, 700003)]
        r = conciliar(
            filas, ejercicio=2025, totales=_totales(por_id={700003: "1000.00"}),
            retencion=_retencion(),
        )
        assert [c.estado for c in r.celdas] == [SIN_CONTRAPARTIDA]
        assert r.celdas[0].clave == "nif"

    def test_los_cuatro_estados_son_una_particion(self):
        """Exhaustiva y disyunta sobre una población que tiene los cuatro.
        Sin esto, una rama nueva de `estado` podría dejar filas fuera de
        todos los cubos y la cobertura seguiría cuadrando consigo misma."""
        filas = [
            _fila("G11111111", 2025, 100.0, 700001),  # casa
            _fila("A22222222", 2025, 100.0, 700002),  # discrepa
            _fila("P33333333", 2025, 100.0, 700003),  # sin contrapartida
            _fila("900000011001", 2025, 100.0, 700004),  # sin contrapartida (idp)
            {"beneficiario": "ZZ ENTIDAD", "ejercicio": 2025, "ayudaETotal": 100.0},
        ]
        r = conciliar(
            filas,
            ejercicio=2025,
            totales=_totales({"G11111111": "100.00", "A22222222": "99.00"}),
            retencion=_retencion(),
        )
        cubos = (r.casan, r.discrepancias, r.sin_contrapartida, r.sin_clave)
        assert sum(len(c) for c in cubos) == r.filas == 5
        vistas = [id(c) for cubo in cubos for c in cubo]
        assert len(vistas) == len(set(vistas))


class TestLaCoberturaVaPegadaAlResultado:
    """**El bloque que existe para hacer imposible publicar «concilia» sin
    decir sobre qué fracción de qué población.**"""

    def test_el_denominador_de_toda_cuota_es_la_poblacion_entera(self):
        """Una fila casa, cuatro no se pudieron comparar. La cuota
        conciliada es 1 de 5, **no 1 de 1**.

        Éste es el test que pone en rojo la versión defectuosa: la que
        divide entre lo que consiguió cruzar da 100 %, que es exactamente
        lo que el PLAN de la unidad predijo que se escribiría."""
        filas = [
            _fila("G11111111", 2025, 100.0, 700001),
            _fila("A22222222", 2025, 100.0, 700002),
            _fila("P33333333", 2025, 100.0, 700003),
            _fila("B44444444", 2025, 100.0, 700004),
            _fila("Q55555555", 2025, 100.0, 700005),
        ]
        r = conciliar(filas, ejercicio=2025, totales=_totales({"G11111111": "100.00"}), retencion=_retencion())

        assert r.filas == 5
        assert r.cuota_conciliada == Cuota(1, 5, nombre_de_la_poblacion(2025))
        assert r.cuota_conciliada.porcentaje == pytest.approx(20.0)
        assert r.cuota_cubierta == Cuota(1, 5, nombre_de_la_poblacion(2025))
        assert r.cuota_dinero_conciliado.denominador == Decimal("500.0")
        assert r.cuota_dinero_cubierto.denominador == Decimal("500.0")

    def test_sobre_l1_vacio_dice_cobertura_cero_de_la_poblacion_entera(self):
        """**El estado real del proyecto hoy**: el año 2025 no está
        cargado y la decisión O6-2 reserva la corrida al propietario.

        Una conciliación contra L1 vacío tiene cero discrepancias, y ése
        es justamente el aspecto de «todo cuadra». Lo que la distingue es
        que la cobertura es 0 de 5 y que las cinco filas están en el cubo
        de sin contrapartida, con su dinero contado."""
        filas = [_fila(f"G1111111{i}", 2025, 100.0, 700000 + i) for i in range(5)]
        r = conciliar(filas, ejercicio=2025, totales=_totales(), retencion=_retencion())

        assert r.discrepancias == ()
        assert r.filas == 5
        assert len(r.sin_contrapartida) == 5
        assert r.cuota_cubierta == Cuota(0, 5, nombre_de_la_poblacion(2025))
        assert r.cuota_cubierta.porcentaje == 0.0
        assert r.cuota_conciliada.porcentaje == 0.0
        assert r.cuota_dinero_cubierto == Cuota(
            Decimal(0), Decimal("500.0"), nombre_de_la_poblacion(2025)
        )

    def test_el_informe_nombra_la_poblacion_el_denominador_y_lo_no_cubierto(self):
        """El parte que alguien va a leer. Con cobertura cero tiene que
        decirlo en letra, no dejarlo en una lista de discrepancias vacía.

        Se afirma que las tres cosas están **en el mismo texto**: quien
        copie una línea suelta se lleva su denominador con ella."""
        filas = [_fila(f"G1111111{i}", 2025, 100.0, 700000 + i) for i in range(5)]
        informe = conciliar(filas, ejercicio=2025, totales=_totales(), retencion=_retencion()).informe()

        assert nombre_de_la_poblacion(2025) in informe
        assert "0 de 5" in informe
        assert "ayuda_equivalente" in informe
        assert "SIN CONTRAPARTIDA" in informe.upper()

    def test_el_informe_acaba_con_la_etiqueta_de_los_compromisos(self):
        """A9: una conciliación de cifras de dinero, que son compromisos."""
        filas = [_fila(f"G1111111{i}", 2025, 100.0, 700000 + i) for i in range(5)]
        informe = conciliar(filas, ejercicio=2025, totales=_totales(), retencion=_retencion()).informe()

        assert informe.splitlines()[-1] == ETIQUETA_COMPROMISOS
        assert informe.count(ETIQUETA_COMPROMISOS) == 1

    def test_no_hay_ningun_recuento_almacenado_del_que_fiarse(self):
        """La propiedad estructural: el resultado guarda **una celda por
        fila** y deriva todo lo demás. No hay forma de entregarle un
        numerador sin su denominador porque no hay ningún campo que
        aceptar.

        Si algún día alguien añade un `casan: int` al tipo, esto se pone
        rojo, y así tiene que ser: el campo sería el primer sitio donde un
        recuento y su población podrían divergir.

        `retencion` es la excepción que confirma la regla, y no la rompe:
        tampoco es un recuento, es **otro censo** -- una celda por fila de
        nuestra cuarentena -- que deriva sus propias cifras igual que
        éste."""
        assert ResultadoConciliacion._fields == (
            "poblacion",
            "ejercicio",
            "celdas",
            "retencion",
        )
        assert RetencionCuarentena._fields == ("ejercicio", "celdas")

    def test_la_cuota_con_nif_extraible_publica_el_cubo_que_no_cruza(self):
        """Las 269 filas de 2025 sin NIF extraíble se llevan
        387.541.216,28 €, y esa cifra se publica en vez de redondearse a
        «casan todas». Aquí, en pequeño: 2 de 5 filas y 350 de 500 €."""
        filas = [
            _fila("G11111111", 2025, 100.0, 700001),
            _fila("A22222222", 2025, 50.0, 700002),
            _fila("P33333333", 2025, 100.0, 700003),
            _fila("900000011001", 2025, 200.0, 700004),
            _fila("ZZ99", 2025, 50.0, 700005),
        ]
        r = conciliar(filas, ejercicio=2025, totales=_totales(), retencion=_retencion())
        assert r.cuota_con_nif_extraible == Cuota(3, 5, nombre_de_la_poblacion(2025))
        assert r.cuota_dinero_con_nif_extraible == Cuota(
            Decimal("250.0"), Decimal("500.0"), nombre_de_la_poblacion(2025)
        )
        assert r.cuota_cruzada_por_id_persona.numerador == 2

    def test_una_poblacion_vacia_no_es_una_conciliacion_con_cobertura_cero(self):
        """Sin ni una fila del ejercicio, el denominador sería 0 y todas
        las cuotas dirían `None`. Eso no es un resultado con cobertura
        cero, es una conciliación que no se ha hecho -- el gemelo de
        `VentanaVacia` y de `LoteVacio`."""
        with pytest.raises(PoblacionVacia):
            conciliar(
                [_fila("G11111111", 2024, 100.0, 700001)],
                ejercicio=2025,
                totales=_totales(),
                retencion=_retencion(),
            )

    def test_las_filas_de_otros_ejercicios_no_entran_en_el_denominador(self):
        """`ejercicio` se descarta en silencio como parámetro de la API
        (`_medido.md` §4.1), así que el recorrido trae los cinco
        ejercicios y la separación se hace aquí. Si no se hiciera, la
        cobertura de 2025 se mediría contra 148.916 filas en vez de
        32.934."""
        filas = [
            _fila("G11111111", 2025, 100.0, 700001),
            _fila("A22222222", 2024, 100.0, 700002),
            _fila("P33333333", 2026, 100.0, 700003),
        ]
        r = conciliar(filas, ejercicio=2025, totales=_totales(), retencion=_retencion())
        assert r.filas == 1
        assert r.ejercicio == 2025
        assert all(c.ejercicio == 2025 for c in r.celdas)


class TestCoherenciaDeIdPersona:
    """El `idPersona` de `grandesbeneficiarios` y el de
    `concesiones/busqueda` **no están medidos como el mismo
    identificador**. La restricción 2 autoriza la clave; ninguna medición
    la ha comprobado entre los dos endpoints. La cuota mide esa premisa en
    cada corrida, sobre las filas donde las dos claves están a la vez."""

    def test_cuando_coinciden_la_cuota_es_del_cien_por_cien(self):
        filas = [_fila("G11111111", 2025, 100.0, 700001)]
        totales = TotalesL1(
            ejercicio=2025,
            por_nif={"G11111111": TotalL1(Decimal("100.00"), 3, (700001,))},
            por_id_persona={},
        )
        r = conciliar(filas, ejercicio=2025, totales=totales, retencion=_retencion())
        assert r.cuota_coherencia_id_persona == Cuota(
            1, 1, f"filas de {nombre_de_la_poblacion(2025)} cruzadas por NIF "
            f"y con contrapartida"
        )

    def test_cuando_no_coinciden_la_cuota_lo_dice(self):
        """Si esto saliera bajo en una corrida real, el rescate por
        `idPersona` estaría cruzando espacios de nombres distintos y
        produciendo casaciones falsas."""
        filas = [_fila("G11111111", 2025, 100.0, 700001)]
        totales = TotalesL1(
            ejercicio=2025,
            por_nif={"G11111111": TotalL1(Decimal("100.00"), 3, (999999,))},
            por_id_persona={},
        )
        r = conciliar(filas, ejercicio=2025, totales=totales, retencion=_retencion())
        assert r.cuota_coherencia_id_persona.numerador == 0
        assert r.cuota_coherencia_id_persona.denominador == 1

    def test_sin_filas_donde_comprobarlo_no_dice_nada(self):
        """Denominador cero -> `porcentaje is None`, no `0.0`. Una cuota
        sobre una población vacía no es «0 %»."""
        filas = [_fila("G11111111", 2025, 100.0, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales(), retencion=_retencion())
        assert r.cuota_coherencia_id_persona.denominador == 0
        assert r.cuota_coherencia_id_persona.porcentaje is None


class TestNoSePuedePublicarUnaDiscrepanciaSinSepararLaCuarentenaPropia:
    """**La costura crítica de la unidad 6.** `conciliacion.py` no nombraba
    `cuarentena` ni una vez: `totales_de_l1` sumaba sólo `concesion` y
    `_main` ni siquiera exigía que la tabla de cuarentena existiera. Daba
    igual mientras esa rama no tuviera población; la prueba de carga le
    encontró 150 filas con NIF válido en el mayor día de 2025 -- 3,264 %
    de sus organizaciones, 195.964,71 € de 115.056.660,20 € -- rechazadas
    por `CHECK (beneficiario_raw NOT LIKE '%*%')`.

    Sin esto, esas entidades salen `DISCREPA` en el parte del año y no hay
    **ni una línea** que diga que la causa es nuestra tabla y no BDNS: la
    cara 5 del defecto de la casa girada 180º -- aquí el cero no se lee
    como limpio, **el no-cero se lee como culpa de la fuente**."""

    def test_no_se_puede_conciliar_sin_decir_que_hay_en_nuestra_cuarentena(self):
        """La forma de hacerlo imposible, y es la misma que usa
        `ResultadoConciliacion` para el denominador: no es un parámetro con
        valor por defecto que se pueda olvidar, es un argumento sin el cual
        no hay resultado. Una retención vacía es una respuesta; omitirla,
        no."""
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        with pytest.raises(TypeError):
            conciliar(filas, ejercicio=2025, totales=_totales())

    def test_una_discrepancia_dice_cuanto_de_ella_es_cuarentena_nuestra(self):
        """Las tres cifras son distintas a propósito: si la diferencia y lo
        retenido coincidieran, la línea podría estar publicando dos veces
        el mismo número y el test pasaría por coincidencia de cadenas."""
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(
            filas,
            ejercicio=2025,
            totales=_totales({"G11111111": "800.55"}),
            retencion=_retencion([("G11111111", 700001, "120.00")]),
        )
        (celda,) = r.celdas
        assert celda.estado == DISCREPA
        assert celda.diferencia == Decimal("200.00")
        assert celda.retenido == Decimal("120.00")
        assert celda.diferencia_no_retenida == Decimal("80.00")

        linea = _la_linea_de(r.informe(), "G11111111")
        assert "200.00" in linea and "120.00" in linea and "80.00" in linea

    def test_una_entidad_que_L1_no_tiene_porque_la_cuarentenamos_lo_dice(self):
        """El caso que el parte ocultaba peor. Si TODAS las filas de una
        entidad se cuarentenaron, L1 no tiene nada suyo y la celda queda
        *sin contrapartida* -- que se lee como «el backfill nunca la
        trajo», cuando lo que pasó es que la trajimos y la rechazamos
        nosotros."""
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(
            filas,
            ejercicio=2025,
            totales=_totales(),
            retencion=_retencion([("G11111111", 700001, "1000.55")]),
        )
        (celda,) = r.celdas
        assert celda.estado == SIN_CONTRAPARTIDA
        assert celda.diferencia is None
        assert celda.retenido == Decimal("1000.55")
        assert celda.diferencia_no_retenida is None
        assert "1000.55" in _la_linea_de(r.informe(), "G11111111")

    def test_sin_clave_cruzable_no_se_le_puede_atribuir_ninguna_retencion(self):
        """`retenido is None`, no `Decimal(0)`: la misma distinción que
        `l1 is None` frente a `Decimal(0)`. Cero euros retenidos es una
        medición; «no hay clave con la que atribuir nada» es otra cosa."""
        filas = [{"beneficiario": "ZZ ENTIDAD", "ejercicio": 2025, "ayudaETotal": 10.0}]
        r = conciliar(
            filas,
            ejercicio=2025,
            totales=_totales(),
            retencion=_retencion([("G11111111", 700001, "50.00")]),
        )
        (celda,) = r.celdas
        assert celda.estado == SIN_CLAVE
        assert celda.retenido is None

    def test_una_celda_sin_clave_y_con_retencion_es_incoherente(self):
        """Igual que `clave is None` con `l1` puesto: una de las dos cosas
        es falsa, y la comprobación vive en `__new__` para que no haya
        forma de construirla."""
        with pytest.raises(CeldaIncoherente):
            Celda(
                nif=None,
                id_persona=None,
                ejercicio=2025,
                fuente=Decimal("10"),
                l1=None,
                clave=None,
                id_persona_en_l1=None,
                retenido=Decimal("1"),
            )

    def test_una_celda_con_clave_y_sin_retencion_medida_es_incoherente(self):
        """El control positivo del de arriba, y el que impide el atajo: si
        `retenido=None` se aceptara junto a una clave, la retención sería
        opcional otra vez y bastaría no calcularla."""
        with pytest.raises(CeldaIncoherente):
            Celda(
                nif="G11111111",
                id_persona=700001,
                ejercicio=2025,
                fuente=Decimal("10"),
                l1=None,
                clave="nif",
                id_persona_en_l1=None,
                retenido=None,
            )

    def test_la_cuota_de_cuarentena_no_se_normaliza_sobre_lo_que_cruzo(self):
        """**La trampa nombrada antes de empezar.** «La cuarentena explica
        el 100 % de las discrepancias» sobre la única que se consiguió
        cruzar es exactamente el error que `ResultadoConciliacion` existe
        para impedir. El denominador es la población entera del agregado."""
        filas = [
            _fila("G11111111", 2025, 100.0, 700001),  # discrepa, con retención
            _fila("A22222222", 2025, 100.0, 700002),  # sin contrapartida
            _fila("P33333333", 2025, 100.0, 700003),  # sin contrapartida
            _fila("Q44444444", 2025, 100.0, 700004),  # sin contrapartida
        ]
        r = conciliar(
            filas,
            ejercicio=2025,
            totales=_totales({"G11111111": "40.00"}),
            retencion=_retencion([("G11111111", 700001, "60.00")]),
        )
        assert len(r.discrepancias) == 1
        cuota = r.cuota_discrepancias_con_retencion
        assert cuota.numerador == 1
        assert cuota.denominador == r.filas == 4, (
            "normalizada sobre las discrepancias diría 1 de 1 y publicaría "
            "un 100 % que no significa nada"
        )
        assert cuota.poblacion == nombre_de_la_poblacion(2025)

    def test_el_dinero_retenido_se_publica_sobre_el_dinero_de_la_fuente(self):
        filas = [_fila("G11111111", 2025, 400.0, 700001)]
        r = conciliar(
            filas,
            ejercicio=2025,
            totales=_totales({"G11111111": "300.00"}),
            retencion=_retencion([("G11111111", 700001, "100.00")]),
        )
        cuota = r.cuota_dinero_retenido
        assert cuota.numerador == Decimal("100.00")
        assert cuota.denominador == r.dinero_de_la_fuente == Decimal("400.0")

    def test_el_parte_dice_en_voz_alta_que_la_causa_puede_ser_nuestra(self):
        """La línea que el encargo pedía y que no existía: «ni una línea
        que diga que la causa es nuestra tabla y no BDNS». Va **antes** del
        detalle de celdas, para que quien lea el parte de arriba abajo la
        encuentre antes que la primera cifra que podría echarle la culpa a
        la fuente."""
        informe = _informe_vacio().splitlines()
        cabecera = [i for i, l in enumerate(informe) if "NUESTRA CUARENTENA" in l]
        assert len(cabecera) == 1, informe
        assert "por causa nuestra, no de BDNS" in informe[cabecera[0]]
        detalle = [i for i, l in enumerate(informe) if l.startswith("    ")]
        assert all(i > cabecera[0] for i in detalle), informe

    def test_el_modo_de_solo_lectura_exige_las_tres_tablas_que_lee(self):
        """`_main` exigía sólo `concesion`: la conciliación podía correr
        sobre una base sin `cuarentena` y publicar sus discrepancias sin
        haber podido mirar nunca la causa. Las tres tablas son las que se
        leen de verdad, y `exigir_tablas` las comprueba en vez de
        fabricarlas -- este modo no aplica migraciones (O6-1, O6-2)."""
        from boe_agent.comandos import conciliacion as modulo

        assert modulo.TABLAS_EXIGIDAS == ("concesion", "cuarentena", "l0_paginas")
        fuente = (
            Path(__file__).resolve().parents[2]
            / "src/boe_agent/comandos/conciliacion.py"
        ).read_text(encoding="utf-8")
        assert "exigir_tablas(conn, TABLAS_EXIGIDAS)" in fuente

    def test_el_ejercicio_de_la_retencion_tiene_que_ser_el_que_se_concilia(self):
        """Del mismo modo que el de los totales de L1. Conciliar 2025
        restando la cuarentena de 2024 fabricaría explicaciones."""
        filas = [_fila("G11111111", 2025, 100.0, 700001)]
        with pytest.raises(ValueError) as excinfo:
            conciliar(
                filas,
                ejercicio=2025,
                totales=_totales(),
                retencion=_retencion(ejercicio=2024),
            )
        assert "2024" in str(excinfo.value)


class TestLaRetencionPublicaSuPropiaPoblacion:
    """`RetencionCuarentena` es el mismo diseño que `ResultadoConciliacion`
    un nivel más abajo: guarda una celda por fila de cuarentena pendiente y
    no almacena ningún recuento, así que tampoco puede entregar un
    numerador sin su denominador."""

    def test_las_cuotas_van_contra_las_filas_de_cuarentena_no_contra_las_legibles(self):
        retencion = _retencion(
            [
                ("G11111111", 700001, "10.00"),  # atribuible
                (None, 700002, "20.00"),  # atribuible por idPersona
                ("A22222222", 700003, None),  # sin importe legible
                (None, None, None),  # ni clave ni importe
            ]
        )
        assert retencion.filas == 4
        assert retencion.dinero == Decimal("30.00")
        assert retencion.cuota_con_importe_legible == Cuota(
            2, 4, nombre_de_la_poblacion_retenida(2025)
        )
        assert retencion.cuota_atribuible == Cuota(
            2, 4, nombre_de_la_poblacion_retenida(2025)
        )

    def test_sin_filas_en_cuarentena_las_cuotas_dicen_sin_denominador(self):
        """Cero por ciento y «no hay población» no son lo mismo, y el parte
        del año tiene que poder distinguir «no retenemos nada» de «no se ha
        mirado»."""
        retencion = _retencion()
        assert retencion.filas == 0
        assert retencion.cuota_atribuible.porcentaje is None
        informe = _informe_vacio()
        assert "0 filas en 0 días" in informe
        assert "0 de 0 (sin denominador)" in informe

    def test_el_nif_manda_y_el_id_persona_solo_rescata_tambien_aqui(self):
        """La misma regla que `_resolver`, por la misma razón: las dos
        claves no están medidas como el mismo identificador entre los dos
        endpoints."""
        retencion = _retencion([("G11111111", 700001, "10.00")])
        assert retencion.por_nif == {"G11111111": Decimal("10.00")}
        assert retencion.por_id_persona == {700001: Decimal("10.00")}
        # Una celda cruzada por idPersona no ve la retención por NIF de
        # otra entidad.
        assert retencion.retenido_de(nif=None, id_persona=999999) == Decimal(0)


def _la_linea_de(informe: str, aguja: str) -> str:
    lineas = [l for l in informe.splitlines() if aguja in l]
    assert len(lineas) == 1, (aguja, informe)
    return lineas[0]


def _informe_vacio() -> str:
    return conciliar(
        [_fila("G11111111", 2025, 100.0, 700001)],
        ejercicio=2025,
        totales=_totales(),
        retencion=_retencion(),
    ).informe()


class TestNuncaSeEmparejanNombres:
    def test_el_modulo_no_importa_nada_que_empareje_texto(self):
        """Un ancla estructural barata: si alguien mete `difflib` o
        `SequenceMatcher` aquí, el emparejamiento por nombre habrá
        entrado por la puerta de atrás."""
        fuente = (
            Path(__file__).resolve().parents[2]
            / "src/boe_agent/comandos/conciliacion.py"
        ).read_text(encoding="utf-8")
        for prohibido in ("difflib", "SequenceMatcher", "levenshtein", "ILIKE"):
            assert prohibido not in fuente


class TestLaGuardaSobreLaFixturaNueva:
    """`tests/fixtures/test_poblaciones.py::TODAS` es una lista fija, no
    un `glob`, así que la fixtura nueva no entra sola. La guarda se le
    pasa aquí, con la misma función -- no una copia."""

    def test_los_tres_cortes_no_senalan_ninguna_fila(self):
        from tests.fixtures import guarda_persona_fisica

        assert guarda_persona_fisica.revisar(_cargar(F_GB)["registros"]) == []

    def test_la_fixtura_declara_lo_que_trae(self):
        doc = _cargar(F_GB)
        assert len(doc["registros"]) == GB_FILAS
        assert doc["registros_verbatim"] == GB_FILAS
        assert doc["registros_sinteticos"] == 0
        assert sum(e["filas"] for e in doc["entidades"]) == GB_FILAS
        declarados = {e["nif"] for e in doc["entidades"]}
        assert declarados == {NIF_CASA, NIF_DISCREPA, *NIF_SIN_L1}
        # Toda fila trae el NIF de su entidad como primer token: es lo
        # único que demuestra que `nifCif` filtró de verdad al capturar.
        assert {r["beneficiario"].split()[0] for r in doc["registros"]} == declarados
        # Y la procedencia: el guion que la reconstruye existe donde dice.
        assert (FIXTURES.parent.parent / doc["reconstruible_con"]).resolve().exists()


# ---------------------------------------------------------------- con BD

INSTRUMENTOS = indice_de_instrumentos(
    [(t["id"], t["descripcion"]) for t in _cargar("instrumentos.json")]
)
_COLUMNAS = list(Concesion._fields) + ["source_url", "parser_version"]


def _concesiones(nombre: str) -> list[Concesion]:
    concesiones = []
    for registro in copy.deepcopy(_cargar(nombre)["registros"]):
        resultado = parsear(registro, instrumentos=INSTRUMENTOS)
        assert isinstance(resultado, Concesion), resultado
        concesiones.append(resultado)
    return concesiones


def _sembrar(conn, concesiones: list[Concesion]) -> None:
    """Escribe versiones vigentes de `concesion` directamente, igual que
    `tests/db/test_entidades.py`: pasar por `concesiones_versionadas.guardar_concesiones`
    obligaría a trocear cada fixtura en ventanas de un día y mediría la
    conducción de la unidad 4, no esto."""
    marcadores = ", ".join(f"%({c})s" for c in _COLUMNAS)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(_COLUMNAS)}) VALUES ({marcadores})",
            [
                {
                    **c._asdict(),
                    "source_url": SOURCE_URL,
                    "parser_version": PARSER_VERSION,
                }
                for c in concesiones
            ],
        )


@pytest.fixture
def bd(conexion_migrada):
    return conexion_migrada


class ConexionQueNoSeCierra:
    """La conexión que ve `_main`: la usa como gestor de contexto, que al
    salir la cerraría, y el test necesita seguir leyendo la base después."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def close(self):
        pass


@pytest.mark.db
class TestTotalesDeL1:
    def test_suma_ayuda_equivalente_y_no_importe(self, bd):
        """**La decisión que el criterio nombra.** `ayudaETotal` casa al
        céntimo con la suma de `ayudaEquivalente` en 19 de 19 celdas
        medidas, y con la de `importe` sólo en 17 de 19. Las dos fixturas
        de concesiones tienen `importe == ayudaEquivalente` en todos sus
        años, así que aquí se separan a mano: sin separarlas, sumar la
        columna equivocada pasaría en verde."""
        base = _concesiones(F_UTE)[0]
        conc = base._replace(
            importe=Decimal("999.99"), ayuda_equivalente=Decimal("100.00")
        )
        _sembrar(bd, [conc])
        totales = totales_de_l1(bd, ejercicio=conc.fecha_concesion.year)
        assert totales.por_nif[conc.nif_beneficiario].ayuda_equivalente == Decimal(
            "100.00"
        )

    def test_una_lapida_no_suma(self, bd):
        """`concesion` es versionada y el estado vigente es
        `valid_to IS NULL`. Sumar las versiones cerradas contaría el mismo
        euro dos veces por cada corrección de la fuente."""
        base = _concesiones(F_UTE)[0]
        vieja = base._replace(ayuda_equivalente=Decimal("1000.00"))
        _sembrar(bd, [vieja])
        with bd.cursor() as cur:
            cur.execute("UPDATE concesion SET valid_to = now()")
        nueva = base._replace(ayuda_equivalente=Decimal("7.00"))
        _sembrar(bd, [nueva])
        totales = totales_de_l1(bd, ejercicio=base.fecha_concesion.year)
        assert totales.por_nif[base.nif_beneficiario].ayuda_equivalente == Decimal(
            "7.00"
        )

    def test_el_ejercicio_es_el_ano_de_fecha_concesion_y_los_bordes_entran(self, bd):
        """Medido: `ejercicio` de `grandesbeneficiarios` **es** el año de
        `fechaConcesion`, 19 de 19 celdas. Los dos bordes del año se
        prueban porque un `>` en vez de un `>=` sólo se ve en el 1 de
        enero, y un `<=` en vez de un `<` sólo el 31 de diciembre."""
        base = _concesiones(F_UTE)[0]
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
        _sembrar(bd, filas)
        totales = totales_de_l1(bd, ejercicio=2025)
        assert totales.por_nif[base.nif_beneficiario].ayuda_equivalente == Decimal(
            "6.00"
        )

    def test_lleva_los_id_persona_de_cada_nif(self, bd):
        base = _concesiones(F_UTE)[0]
        _sembrar(bd, [base])
        totales = totales_de_l1(bd, ejercicio=base.fecha_concesion.year)
        assert totales.por_nif[base.nif_beneficiario].ids_persona == (base.id_persona,)
        assert base.id_persona in totales.por_id_persona


#: Las coordenadas de L0 a las que apuntan las filas de cuarentena de
#: estos tests. Son las seis del grano de `l0_paginas` desde `0005`.
Q_VENTANA = "2025-11-03"
Q_FETCHED_AT = "2026-09-13T10:00:00+00:00"


def _sembrar_l0(conn, registros: list[dict], *, ventana: str = Q_VENTANA) -> None:
    """Una página de L0 con `registros` dentro, serializada como la
    serializa el proyecto. `cuarentena_l0_paginas_fk` la exige, y la
    retención la lee de aquí: `cuarentena` guarda una **referencia** a la
    observación de L0, nunca una copia del registro."""
    from boe_agent.dominio.canonico import hash_canonico, serializar_canonico

    contenido = serializar_canonico(registros)
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size, pagina, "
        "total_elements, fetched_at, contenido, content_hash, registros, "
        "registros_descartados, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, %s, "
        "%s, 0, %s, 'concesiones_l0/1')",
        (
            ventana,
            len(registros),
            Q_FETCHED_AT,
            contenido,
            hash_canonico(contenido),
            len(registros),
            SOURCE_URL,
        ),
    )


def _cuarentenar(conn, posicion: int, *, ventana: str = Q_VENTANA, resuelta=None):
    conn.execute(
        "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size, pagina, "
        "fetched_at, posicion, id_origen, invariante, detalle, parser_version, "
        "resuelta_en) VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, "
        "%s, NULL, 'valor_fuera_de_rango', 'asterisco no inicial en "
        "beneficiario', 'concesiones/1', %s)",
        (ventana, Q_FETCHED_AT, posicion, resuelta),
    )


def _registro_l0(beneficiario: str, ayuda, id_persona: int) -> dict:
    """Un registro crudo de `concesiones/busqueda` con los tres campos que
    la retención lee. Ninguno es de una persona real."""
    registro = {
        "id": 900000 + id_persona,
        "beneficiario": beneficiario,
        "idPersona": id_persona,
        "fechaConcesion": Q_VENTANA,
    }
    if ayuda is not None:
        registro["ayudaEquivalente"] = ayuda
    return registro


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
        _sembrar_l0(
            bd,
            [
                _registro_l0("G11111111 ENTIDAD FABRICADA * UNO", 195.64, 700001),
                _registro_l0("A22222222 ENTIDAD FABRICADA DOS", 10.0, 700002),
            ],
        )
        _cuarentenar(bd, posicion=0)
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
        _sembrar_l0(bd, [_registro_l0("G11111111 NOMBRE QUE NO DEBE SALIR *", 1.0, 700001)])
        _cuarentenar(bd, posicion=0)
        retencion = retencion_de_cuarentena(bd, ejercicio=2025)
        assert "NOMBRE QUE NO DEBE SALIR" not in repr(retencion)
        assert not any(
            "NOMBRE" in str(v) for celda in retencion.celdas for v in celda
        )

    def test_una_fila_ya_resuelta_no_retiene_nada(self, bd):
        """`resuelta_en IS NOT NULL` significa que el registro se
        reprocesó y está en L1: contarlo otra vez restaría dos veces el
        mismo euro del mismo hueco."""
        _sembrar_l0(bd, [_registro_l0("G11111111 ENTIDAD FABRICADA", 50.0, 700001)])
        _cuarentenar(bd, posicion=0, resuelta="2027-01-01T00:00:00+00:00")
        assert retencion_de_cuarentena(bd, ejercicio=2025).filas == 0

    def test_la_ventana_de_otro_ejercicio_no_entra(self, bd):
        """`ventana` **es** la `fecha_concesion` del registro, no una
        etiqueta aproximada: `concesiones_versionadas.guardar_concesiones` rechaza el lote
        entero si alguna concesión trae otra fecha. Por eso el ejercicio de
        la retención se puede filtrar por la ventana, que siempre está y
        siempre es ISO, sin depender de que el registro roto tenga una
        `fechaConcesion` legible."""
        for ventana in ("2024-11-03", "2026-11-03"):
            _sembrar_l0(
                bd,
                [_registro_l0("G11111111 ENTIDAD FABRICADA", 50.0, 700001)],
                ventana=ventana,
            )
            _cuarentenar(bd, posicion=0, ventana=ventana)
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
        _sembrar_l0(
            bd,
            [
                _registro_l0("G11111111 ENTIDAD FABRICADA", None, 700001),
                _registro_l0("A22222222 ENTIDAD FABRICADA", 20.0, 700002),
            ],
        )
        _cuarentenar(bd, posicion=0)
        _cuarentenar(bd, posicion=1)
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
        vecino = {**_registro_l0("A22222222 ENTIDAD FABRICADA", 20.0, 700002), campo: valor}
        _sembrar_l0(bd, [vecino, _registro_l0("G11111111 ENTIDAD FABRICADA", 195.64, 700001)])
        _cuarentenar(bd, posicion=0)
        _cuarentenar(bd, posicion=1)
        assert retencion_de_cuarentena(bd, ejercicio=2025).por_nif == {
            "A22222222": Decimal("20.0"), "G11111111": Decimal("195.64"),
        }

    @pytest.mark.parametrize("ayuda", [float("nan"), "NaN", "-Infinity", True, "mucho", [1.0]])
    def test_una_ayuda_que_no_es_una_cifra_es_ilegible(self, bd, ayuda):
        """Un `NaN` sumado dejaría en `NaN` los euros de todo el ejercicio."""
        _sembrar_l0(bd, [_registro_l0("G11111111 ENTIDAD FABRICADA", ayuda, 700001),
                         _registro_l0("A22222222 ENTIDAD FABRICADA", 20.0, 700002)])
        _cuarentenar(bd, posicion=0)
        _cuarentenar(bd, posicion=1)
        retencion = retencion_de_cuarentena(bd, ejercicio=2025)
        assert retencion.dinero == Decimal("20.0")
        assert retencion.cuota_con_importe_legible.numerador == 1
        assert retencion.filas == 2

    @pytest.mark.parametrize("id_persona", [None, True, 7.5, [700001], "siete"])
    def test_un_id_persona_que_no_es_un_entero_no_es_ninguno(self, bd, id_persona):
        registro = {**_registro_l0("ENTIDAD SIN NIF", 20.0, 700001), "idPersona": id_persona}
        _sembrar_l0(bd, [registro])
        _cuarentenar(bd, posicion=0)
        (celda,) = retencion_de_cuarentena(bd, ejercicio=2025).celdas
        assert celda.id_persona is None and celda.ayuda_equivalente == Decimal("20.0")

    def test_dos_paginas_dan_cada_una_lo_suyo(self, bd):
        """El mismo índice en dos páginas son dos registros."""
        for ventana, nif, ayuda in (("2025-11-03", "G11111111", 1.0), ("2025-11-04", "A22222222", 2.0)):
            _sembrar_l0(bd, [_registro_l0(f"{nif} ENTIDAD FABRICADA", ayuda, 700001)], ventana=ventana)
            _cuarentenar(bd, posicion=0, ventana=ventana)
        assert retencion_de_cuarentena(bd, ejercicio=2025).por_nif == {
            "G11111111": Decimal("1.0"), "A22222222": Decimal("2.0"),
        }

    def test_una_posicion_fuera_de_su_pagina_cuenta_y_no_se_imputa(self, bd):
        _sembrar_l0(bd, [_registro_l0("G11111111 ENTIDAD FABRICADA", 1.0, 700001)])
        _cuarentenar(bd, posicion=1)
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


#: Dos observaciones de la misma página de L0, para un registro que se
#: cuarentenó en las dos (la base de antes de B3 las dejaba abiertas).
Q_FETCHED_AT_NUEVA = "2026-10-01T10:00:00+00:00"


def _sembrar_observacion(conn, registros: list[dict], *, fetched_at: str) -> None:
    """Como `_sembrar_l0`, con la hora de la observación nombrada."""
    from boe_agent.dominio.canonico import hash_canonico, serializar_canonico

    contenido = serializar_canonico(registros)
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size, pagina, "
        "total_elements, fetched_at, contenido, content_hash, registros, "
        "registros_descartados, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, %s, "
        "%s, 0, %s, 'concesiones_l0/1')",
        (Q_VENTANA, len(registros), fetched_at, contenido, hash_canonico(contenido),
         len(registros), SOURCE_URL),
    )


def _cuarentenar_registro(conn, posicion: int, *, id_origen, fetched_at: str = Q_FETCHED_AT):
    conn.execute(
        "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size, pagina, "
        "fetched_at, posicion, id_origen, invariante, detalle, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, "
        "'valor_fuera_de_rango', 'sintetico', 'concesiones/1')",
        (Q_VENTANA, fetched_at, posicion, id_origen),
    )


def _vigente_de(registro: dict, **cambios) -> Concesion:
    """Una versión vigente del mismo registro (`id`), en su celda de la
    conciliación --su NIF, su `idPersona`, su día-- salvo lo que `cambios`
    mueva. La forma de la fila sale de una concesión real de la fixtura."""
    base = _concesiones(F_UTE)[0]._replace(
        id=registro["id"],
        nif_beneficiario=extraer_nif(registro["beneficiario"]),
        beneficiario_raw=registro["beneficiario"],
        id_persona=registro["idPersona"],
        fecha_concesion=date.fromisoformat(Q_VENTANA),
        fecha_alta=date.fromisoformat(Q_VENTANA),
    )
    return base._replace(**cambios)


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
        vieja = _registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        nueva = {**vieja, "ayudaEquivalente": 150.0}
        _sembrar_observacion(bd, [vieja], fetched_at=Q_FETCHED_AT)
        _sembrar_observacion(bd, [nueva], fetched_at=Q_FETCHED_AT_NUEVA)
        _cuarentenar_registro(bd, 0, id_origen=vieja["id"], fetched_at=Q_FETCHED_AT)
        _cuarentenar_registro(bd, 0, id_origen=vieja["id"], fetched_at=Q_FETCHED_AT_NUEVA)

        retencion = retencion_de_cuarentena(bd, ejercicio=2025)

        assert retencion.filas == 1
        assert retencion.dinero == Decimal("150.0")
        assert retencion.por_nif == {"G11111111": Decimal("150.0")}

    def test_un_registro_con_concesion_vigente_en_su_celda_no_retiene_nada(self, bd):
        """Su versión vigente está en la misma celda de la conciliación --mismo
        NIF, mismo ejercicio--, así que sus euros ya están en el total de L1.
        Con su control: un registro sin versión vigente sí retiene, en la misma
        página y con el mismo invariante."""
        con_vigente = _registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        sin_vigente = _registro_l0("A22222222 ENTIDAD FABRICADA", 20.0, 700002)
        _sembrar_observacion(bd, [con_vigente, sin_vigente], fetched_at=Q_FETCHED_AT)
        _cuarentenar_registro(bd, 0, id_origen=con_vigente["id"])
        _cuarentenar_registro(bd, 1, id_origen=sin_vigente["id"])
        _sembrar(bd, [_vigente_de(con_vigente)])

        retencion = retencion_de_cuarentena(bd, ejercicio=2025)

        assert retencion.filas == 1
        assert retencion.por_nif == {"A22222222": Decimal("20.0")}

    def test_una_vigente_con_otro_nif_no_saca_al_registro(self, bd):
        """La fuente corrigió el beneficiario: los euros de la versión vigente
        están en la celda del NIF viejo, y los del registro en cuarentena no
        están en ninguna de L1. Sacarlo los dejaría fuera de las dos."""
        registro = _registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        _sembrar_observacion(bd, [registro], fetched_at=Q_FETCHED_AT)
        _cuarentenar_registro(bd, 0, id_origen=registro["id"])
        _sembrar(bd, [_vigente_de(registro, nif_beneficiario="B33333333",
                                  beneficiario_raw="B33333333 ENTIDAD FABRICADA")])

        assert retencion_de_cuarentena(bd, ejercicio=2025).por_nif == {
            "G11111111": Decimal("100.0")
        }

    def test_una_vigente_de_otro_ejercicio_no_saca_al_registro(self, bd):
        """La versión vigente es de otro año: está en el total de L1 de ese
        ejercicio, no en el de éste."""
        registro = _registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        _sembrar_observacion(bd, [registro], fetched_at=Q_FETCHED_AT)
        _cuarentenar_registro(bd, 0, id_origen=registro["id"])
        _sembrar(bd, [_vigente_de(registro, fecha_concesion=date(2024, 12, 31),
                                  fecha_alta=date(2024, 12, 31))])

        assert retencion_de_cuarentena(bd, ejercicio=2025).por_nif == {
            "G11111111": Decimal("100.0")
        }

    def test_sin_nif_la_celda_es_el_id_persona(self, bd):
        """Un registro sin NIF extraíble se imputa por `idPersona`: sale si su
        versión vigente lleva el mismo, y se queda si lleva otro."""
        mismo = _registro_l0("ENTIDAD FABRICADA SIN NIF", 30.0, 700003)
        otro = _registro_l0("OTRA ENTIDAD FABRICADA SIN NIF", 40.0, 700004)
        _sembrar_observacion(bd, [mismo, otro], fetched_at=Q_FETCHED_AT)
        _cuarentenar_registro(bd, 0, id_origen=mismo["id"])
        _cuarentenar_registro(bd, 1, id_origen=otro["id"])
        _sembrar(bd, [
            _vigente_de(mismo, cod_concesion="SINTETICO-3"),
            _vigente_de(otro, cod_concesion="SINTETICO-4", id_persona=799999),
        ])

        retencion = retencion_de_cuarentena(bd, ejercicio=2025)

        assert retencion.filas == 1
        assert retencion.por_id_persona == {700004: Decimal("40.0")}

    def test_una_version_cerrada_no_saca_al_registro(self, bd):
        """Sólo una concesión VIGENTE: una lápida no pone los euros en L1."""
        registro = _registro_l0("G11111111 ENTIDAD FABRICADA", 100.0, 700001)
        _sembrar_observacion(bd, [registro], fetched_at=Q_FETCHED_AT)
        _cuarentenar_registro(bd, 0, id_origen=registro["id"])
        _sembrar(bd, [_concesiones(F_UTE)[0]._replace(id=registro["id"])])
        bd.execute("UPDATE concesion SET valid_to = valid_from WHERE id = %s", (registro["id"],))

        assert retencion_de_cuarentena(bd, ejercicio=2025).filas == 1

    def test_la_poblacion_dice_que_cuenta_registros(self, bd):
        poblacion = retencion_de_cuarentena(bd, ejercicio=2025).poblacion
        assert poblacion == nombre_de_la_poblacion_retenida(2025)
        assert "la mas reciente de cada registro" in poblacion
        assert "sin los que tienen concesion vigente en su misma celda" in poblacion


@pytest.mark.db
class TestElParteDelAnioNoLeEchaABdnsLoQueEsNuestro:
    """La costura entera, de punta a punta y sobre Postgres: L1 sembrada a
    medias porque una parte de sus registros está en `cuarentena`, y el
    parte diciendo qué parte de la discrepancia es nuestra."""

    def test_la_discrepancia_se_publica_con_su_parte_retenida(self, bd):
        _sembrar(bd, _concesiones(F_CRUZ_ROJA))
        _sembrar_l0(
            bd,
            [_registro_l0(f"{NIF_DISCREPA} ENTIDAD FABRICADA *", 1234.56, 700009)],
        )
        _cuarentenar(bd, posicion=0)
        totales = totales_de_l1(bd, ejercicio=2025)
        retencion = retencion_de_cuarentena(bd, ejercicio=2025)
        r = conciliar(
            _cargar(F_GB)["registros"],
            ejercicio=2025,
            totales=totales,
            retencion=retencion,
        )
        celda = next(c for c in r.celdas if c.nif == NIF_DISCREPA)
        assert celda.estado == DISCREPA
        assert celda.retenido == Decimal("1234.56")
        assert celda.diferencia_no_retenida == celda.diferencia - Decimal("1234.56")
        informe = r.informe()
        assert "1234.56" in _la_linea_de(informe, NIF_DISCREPA)
        assert r.cuota_discrepancias_con_retencion.numerador == 1
        assert r.cuota_discrepancias_con_retencion.denominador == r.filas

    def test_el_camino_de_produccion_lee_la_cuarentena_sin_que_nadie_lo_pida(self, bd):
        """`conciliar_ejercicio` es lo que corre el punto de entrada, y es
        el sitio donde la retención se podría haber quedado fuera sin que
        ningún test puro lo notara: `conciliar` la exige, pero alguien
        tiene que ir a buscarla a la base.

        El `Cliente` lleva `transport` inyectado, así que no sale a la red
        ni lleva ritmo -- que es exactamente la regla del arreglo del
        ritmo: se apaga inyectando el transporte, y sólo así."""
        import httpx

        from boe_agent.comandos.conciliacion import conciliar_ejercicio
        from boe_agent.red.cliente import Cliente

        _sembrar(bd, _concesiones(F_CRUZ_ROJA))
        _sembrar_l0(
            bd,
            [_registro_l0(f"{NIF_DISCREPA} ENTIDAD FABRICADA *", 1234.56, 700009)],
        )
        _cuarentenar(bd, posicion=0)
        filas = _cargar(F_GB)["registros"]
        sobre = {
            "advertencia": "x",
            "totalElements": len(filas),
            "content": filas,
        }

        def handler(request):
            return httpx.Response(200, json=sobre)

        with Cliente(transport=httpx.MockTransport(handler), reintentos=1) as cliente:
            assert cliente.pausa == 0.0
            r = conciliar_ejercicio(bd, cliente, ejercicio=2025, page_size=10000)
        assert r.retencion.filas == 1
        celda = next(c for c in r.celdas if c.nif == NIF_DISCREPA)
        assert celda.retenido == Decimal("1234.56")

    def test_el_parte_publica_las_discrepancias_y_no_las_publica_nadie_mas(
        self, bd, monkeypatch, capsys
    ):
        """El detalle de discrepancias vivía en `_main`, que las imprimía
        con la diferencia a secas. Publicarlas desde `informe()` es lo que
        hace que no haya un sitio donde se puedan sacar sin la retención al
        lado: lo que el punto de entrada escribe es el parte entero y nada
        más, ni una línea por celda ni una cifra suelta.

        Corre `_main` de verdad sobre Postgres con un agregado de mentira.
        `conectar` y `Cliente` se importan dentro de `_main`, así que se
        parchean en su módulo de origen."""
        import sys

        import httpx

        from boe_agent.comandos import conciliacion
        from boe_agent.db import conexion as modulo_conexion
        from boe_agent.red import cliente as modulo_cliente

        _sembrar(bd, _concesiones(F_CRUZ_ROJA))
        _sembrar_l0(
            bd,
            [_registro_l0(f"{NIF_DISCREPA} ENTIDAD FABRICADA *", 1234.56, 700009)],
        )
        _cuarentenar(bd, posicion=0)
        bd.commit()  # `_main` deshace su transacción al terminar
        filas = _cargar(F_GB)["registros"]
        sobre = {"advertencia": "x", "totalElements": len(filas), "content": filas}
        clase_cliente = modulo_cliente.Cliente

        def cliente(**_opciones):
            return clase_cliente(
                transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=sobre)),
                reintentos=1,
            )

        monkeypatch.setattr(
            modulo_conexion, "conectar", lambda *_a, **_k: ConexionQueNoSeCierra(bd)
        )
        monkeypatch.setattr(modulo_cliente, "Cliente", cliente)
        monkeypatch.setattr(sys, "argv", ["conciliacion", "2025"])

        with pytest.raises(SystemExit) as salida:
            conciliacion._main()
        impreso = capsys.readouterr()

        with cliente() as c:
            esperado = conciliacion.conciliar_ejercicio(bd, c, ejercicio=2025)
        assert esperado.discrepancias, "sin discrepancias no habría nada que vigilar"
        assert impreso.out == esperado.informe() + "\n"
        assert "1234.56" in _la_linea_de(impreso.out, NIF_DISCREPA)
        assert impreso.err == ""
        assert salida.value.code == 1


@pytest.mark.db
class TestDeExtremoAExtremo:
    """El agregado real contra L1 real, con los cuatro estados a la vez.

    Ningún dato se ha tocado para que salga así: `U02560001` casa porque
    su fixtura de concesiones es íntegra, y `Q2866001G` discrepa porque la
    suya está adelgazada a 1.925 de 5.867 registros."""

    def test_los_estados_salen_de_los_datos_y_no_de_una_etiqueta(self, bd):
        _sembrar(bd, _concesiones(F_UTE) + _concesiones(F_CRUZ_ROJA))
        totales = totales_de_l1(bd, ejercicio=2025)
        r = conciliar(_cargar(F_GB)["registros"], ejercicio=2025, totales=totales, retencion=_retencion())

        por_nif = {c.nif: c for c in r.celdas}
        assert r.filas == 4, "una fila de 2025 por cada una de las cuatro entidades"
        assert por_nif[NIF_CASA].estado == CASA
        assert por_nif[NIF_DISCREPA].estado == DISCREPA
        for nif in NIF_SIN_L1:
            assert por_nif[nif].estado == SIN_CONTRAPARTIDA

        assert r.cuota_conciliada == Cuota(1, 4, nombre_de_la_poblacion(2025))
        assert r.cuota_cubierta == Cuota(2, 4, nombre_de_la_poblacion(2025))

    def test_la_ute_casa_al_centimo_en_los_cuatro_ejercicios_que_comparte(self, bd):
        """Cuatro celdas (entidad, año) sobre datos íntegros de las dos
        fuentes, comparadas al céntimo. Es la prueba de concepto del
        mecanismo: si el concepto fuera otro -- «pagado» en vez de
        «concedido», o el año de convocatoria en vez del de concesión --
        fallarían las cuatro.

        2026 no está: la fuente no publica fila de 2026 para esta entidad
        aunque L1 tenga 38.044,91 € ese año. Se dice aquí porque es la
        dirección contraria de la cobertura -- L1 tiene algo que el
        agregado no -- y esta conciliación no la mide."""
        _sembrar(bd, _concesiones(F_UTE))
        filas = _cargar(F_GB)["registros"]
        casadas = 0
        for ejercicio in (2022, 2023, 2024, 2025):
            totales = totales_de_l1(bd, ejercicio=ejercicio)
            r = conciliar(
                filas,
                ejercicio=ejercicio,
                totales=totales,
                retencion=_retencion(ejercicio=ejercicio),
            )
            celda = next(c for c in r.celdas if c.nif == NIF_CASA)
            assert celda.estado == CASA, (ejercicio, celda)
            assert celda.diferencia == Decimal(0)
            casadas += 1
        assert casadas == 4

    def test_con_l1_vacio_la_cobertura_es_cero_y_no_hay_discrepancias(self, bd):
        """El estado del proyecto hoy, sobre datos reales: nada sembrado.
        Cero discrepancias **y** cobertura 0 de 4. La primera cifra sola
        se leería como «todo cuadra».

        Las dos cifras se leen en **su** línea del parte y no en el texto
        entero, que trae «0 de 4» en media docena de líneas: con la línea de
        `discrepan` o la de `COBERTURA` publicando otra cosa, un `in` sobre
        el informe seguía en verde. Y ninguna cuota se normaliza sobre lo
        que se consiguió cruzar: se recorren **todas**, derivadas del tipo y
        no de una lista escrita a mano, para que una cuota nueva con otro
        denominador rompa aquí. Las tres cosas venían del escenario «With
        L1 empty…» de unidad-6-la-conciliacion-publica-su-cobertura.feature,
        que se fue con la Decisión B (2026-10-14); cada una se vio en rojo
        mutando su línea o su denominador."""
        totales = totales_de_l1(bd, ejercicio=2025)
        r = conciliar(_cargar(F_GB)["registros"], ejercicio=2025, totales=totales, retencion=_retencion())
        assert r.discrepancias == ()
        assert r.cuota_cubierta == Cuota(0, 4, nombre_de_la_poblacion(2025))
        assert r.cuota_conciliada.porcentaje == 0.0
        assert len(r.sin_contrapartida) == 4
        informe = r.informe()
        assert _la_linea_de(informe, "discrepan").strip().endswith("0 de 4")
        assert "0 de 4 (0.000 %)" in _la_linea_de(informe, "COBERTURA")
        enteros = {r.filas, r.dinero_de_la_fuente}
        cuotas = [n for n in dir(type(r)) if n.startswith("cuota_")]
        assert cuotas
        for nombre in cuotas:
            cuota = getattr(r, nombre)
            if cuota.denominador == 0:
                assert cuota.porcentaje is None, nombre
            else:
                assert cuota.denominador in enteros, (nombre, cuota)
