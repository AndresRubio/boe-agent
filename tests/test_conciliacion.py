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

from boe_agent.conciliacion import (
    CASA,
    DISCREPA,
    SIN_CLAVE,
    SIN_CONTRAPARTIDA,
    PoblacionVacia,
    ResultadoConciliacion,
    TotalesL1,
    TotalL1,
    conciliar,
    nombre_de_la_poblacion,
    totales_de_l1,
)
from boe_agent.db.entidades import Cuota
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    indice_de_instrumentos,
    parsear,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"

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


class TestLosCuatroEstados:
    """Toda fila cae en exactamente uno, y el estado es **derivado**: una
    celda no puede estar etiquetada de una manera y contener otra."""

    def test_una_fila_que_casa_al_centimo(self):
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales({"G11111111": "1000.55"}))
        assert [c.estado for c in r.celdas] == [CASA]
        assert r.celdas[0].diferencia == Decimal(0)

    def test_un_centimo_de_diferencia_ya_es_discrepancia(self):
        """Al céntimo, no «aproximadamente»: las dos celdas que fallaron
        en la medición lo hicieron por 1.415 € sobre 154 M y por
        264.464,91 € sobre 762 M, y una tolerancia las habría tapado."""
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales({"G11111111": "1000.56"}))
        assert [c.estado for c in r.celdas] == [DISCREPA]
        assert r.celdas[0].diferencia == Decimal("-0.01")

    def test_sin_contrapartida_en_l1_no_es_una_discrepancia_de_cero(self):
        """**La distinción que hace falsificable el criterio entero.**
        L1 no tiene nada de esa entidad: eso no es «discrepa por el total
        completo», es «no se pudo comparar». `l1 is None`, no
        `Decimal(0)`, y `diferencia` es `None`, no la cifra de la fuente
        disfrazada de diferencia."""
        filas = [_fila("G11111111", 2025, 1000.55, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales())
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
        r = conciliar(filas, ejercicio=2025, totales=_totales({"G11111111": "0"}))
        assert [c.estado for c in r.celdas] == [DISCREPA]
        assert r.celdas[0].l1 == Decimal(0)

    def test_una_fila_sin_nif_se_rescata_por_id_persona(self):
        """Restricción 2: por NIF extraído **y por `idPersona`**. El
        identificador fabricado tiene la forma que `_medido.md` §4.3 mide
        como la más frecuente del cubo sin NIF (12 dígitos, 162 de 269) y
        no es el de nadie."""
        filas = [_fila("900000011001", 2025, 500.0, 700002)]
        r = conciliar(filas, ejercicio=2025, totales=_totales(por_id={700002: "500.00"}))
        assert [c.estado for c in r.celdas] == [CASA]
        assert r.celdas[0].clave == "id_persona"
        assert r.celdas[0].nif is None

    def test_una_fila_sin_nif_y_sin_id_persona_no_tiene_clave_alguna(self):
        filas = [{"beneficiario": "ZZ99 ENTIDAD FABRICADA", "ejercicio": 2025,
                  "ayudaETotal": 7.0}]
        r = conciliar(filas, ejercicio=2025, totales=_totales())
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
            filas, ejercicio=2025, totales=_totales(por_id={700003: "1000.00"})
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
        r = conciliar(filas, ejercicio=2025, totales=_totales({"G11111111": "100.00"}))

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
        r = conciliar(filas, ejercicio=2025, totales=_totales())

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
        informe = conciliar(filas, ejercicio=2025, totales=_totales()).informe()

        assert nombre_de_la_poblacion(2025) in informe
        assert "0 de 5" in informe
        assert "ayuda_equivalente" in informe
        assert "SIN CONTRAPARTIDA" in informe.upper()

    def test_no_hay_ningun_recuento_almacenado_del_que_fiarse(self):
        """La propiedad estructural: el resultado guarda **una celda por
        fila** y deriva todo lo demás. No hay forma de entregarle un
        numerador sin su denominador porque no hay ningún campo que
        aceptar.

        Si algún día alguien añade un `casan: int` al tipo, esto se pone
        rojo, y así tiene que ser: el campo sería el primer sitio donde un
        recuento y su población podrían divergir."""
        assert ResultadoConciliacion._fields == ("poblacion", "ejercicio", "celdas")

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
        r = conciliar(filas, ejercicio=2025, totales=_totales())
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
        r = conciliar(filas, ejercicio=2025, totales=_totales())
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
        r = conciliar(filas, ejercicio=2025, totales=totales)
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
        r = conciliar(filas, ejercicio=2025, totales=totales)
        assert r.cuota_coherencia_id_persona.numerador == 0
        assert r.cuota_coherencia_id_persona.denominador == 1

    def test_sin_filas_donde_comprobarlo_no_dice_nada(self):
        """Denominador cero -> `porcentaje is None`, no `0.0`. Una cuota
        sobre una población vacía no es «0 %»."""
        filas = [_fila("G11111111", 2025, 100.0, 700001)]
        r = conciliar(filas, ejercicio=2025, totales=_totales())
        assert r.cuota_coherencia_id_persona.denominador == 0
        assert r.cuota_coherencia_id_persona.porcentaje is None


class TestNuncaSeEmparejanNombres:
    def test_dos_grafias_del_mismo_nombre_con_nif_distinto_no_se_cruzan(self):
        """Restricción 2, decisión del propietario: **jamás por nombre**,
        ni siquiera «sólo para los que no casan». Es la tarea del proyecto
        donde la regla es más fácil de violar por comodidad, porque hay
        dos fuentes con el nombre de la misma entidad delante."""
        filas = [_fila("G11111111", 2025, 100.0, 700001)]
        # L1 conoce la MISMA cadena de nombre bajo otro NIF y otro
        # idPersona. Cruzar por nombre daría CASA; no cruzar da SIN
        # CONTRAPARTIDA, que es lo correcto.
        totales = TotalesL1(
            ejercicio=2025,
            por_nif={"A99999999": TotalL1(Decimal("100.00"), 1, (700001,))},
            por_id_persona={},
        )
        r = conciliar(filas, ejercicio=2025, totales=totales)
        assert [c.estado for c in r.celdas] == [SIN_CONTRAPARTIDA]

    def test_el_modulo_no_importa_nada_que_empareje_texto(self):
        """Un ancla estructural barata: si alguien mete `difflib` o
        `SequenceMatcher` aquí, el emparejamiento por nombre habrá
        entrado por la puerta de atrás."""
        fuente = (
            Path(__file__).resolve().parent.parent
            / "src/boe_agent/conciliacion.py"
        ).read_text(encoding="utf-8")
        for prohibido in ("difflib", "SequenceMatcher", "levenshtein", "ILIKE"):
            assert prohibido not in fuente


class TestLaGuardaSobreLaFixturaNueva:
    """`tests/fixtures/test_poblaciones.py::TODAS` es una lista fija, no
    un `glob`, así que la fixtura nueva no entra sola. La guarda se le
    pasa aquí, con la misma función -- no una copia."""

    def test_los_tres_cortes_no_senalan_ninguna_fila(self):
        import sys

        sys.path.insert(0, str(FIXTURES))
        import guarda_persona_fisica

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

    def test_la_procedencia_reproduce_la_captura(self):
        doc = _cargar(F_GB)
        raiz = FIXTURES.parent.parent
        assert (raiz / doc["reconstruible_con"]).resolve().exists()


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
    `tests/test_entidades.py`: pasar por `l1.guardar_concesiones`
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
def bd(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    return conexion_bd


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


@pytest.mark.db
class TestDeExtremoAExtremo:
    """El agregado real contra L1 real, con los cuatro estados a la vez.

    Ningún dato se ha tocado para que salga así: `U02560001` casa porque
    su fixtura de concesiones es íntegra, y `Q2866001G` discrepa porque la
    suya está adelgazada a 1.925 de 5.867 registros."""

    def test_los_estados_salen_de_los_datos_y_no_de_una_etiqueta(self, bd):
        _sembrar(bd, _concesiones(F_UTE) + _concesiones(F_CRUZ_ROJA))
        totales = totales_de_l1(bd, ejercicio=2025)
        r = conciliar(_cargar(F_GB)["registros"], ejercicio=2025, totales=totales)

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
            r = conciliar(filas, ejercicio=ejercicio, totales=totales)
            celda = next(c for c in r.celdas if c.nif == NIF_CASA)
            assert celda.estado == CASA, (ejercicio, celda)
            assert celda.diferencia == Decimal(0)
            casadas += 1
        assert casadas == 4

    def test_con_l1_vacio_la_cobertura_es_cero_y_no_hay_discrepancias(self, bd):
        """El estado del proyecto hoy, sobre datos reales: nada sembrado.
        Cero discrepancias **y** cobertura 0 de 4. La primera cifra sola
        se leería como «todo cuadra»."""
        totales = totales_de_l1(bd, ejercicio=2025)
        r = conciliar(_cargar(F_GB)["registros"], ejercicio=2025, totales=totales)
        assert r.discrepancias == ()
        assert r.cuota_cubierta == Cuota(0, 4, nombre_de_la_poblacion(2025))
        assert r.cuota_conciliada.porcentaje == 0.0
        assert len(r.sin_contrapartida) == 4
        assert "0 de 4" in r.informe()
