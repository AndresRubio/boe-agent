"""Los constructores de líneas de los informes de sólo lectura (demo, §4.3).

Cada `lineas*` devuelve exactamente lo que su función de imprimir saca por
stdout, línea a línea: la web pinta esas líneas y nada más, así que si un
día divergieran, una página diría otra cosa que su comando. Sin base: las
filas son tuplas escritas a mano con la forma de cada vista.

Una excepción, a propósito (A9): `metricas._informar` imprime además, al
final, `ETIQUETA_COMPROMISOS`, que no está en `lineas_informe` porque la página
la lleva de `base.html`; sin esa diferencia saldría dos veces en `/metricas`.

Por qué hay líneas literales: la función de imprimir sólo imprime las del
constructor, así que compararlos entre sí no puede fallar. Lo esperado es lo que
imprimían las funciones de `main` (d69827e) antes de la refactorización.
"""

from datetime import date
from decimal import Decimal

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.db import ficha as db_ficha
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS

FILAS_COBERTURA = [
    ("concesiones", "ventanas del mes barridas", "2025-01", Decimal(31), Decimal(31),
     "dias del mes"),
    ("contratos", "cuarentena", None, Decimal(0), Decimal(0), "anuncios"),
]

FILAS_RETRASOS = retrasos.Lectura(
    [
        ("2025-01", 10, 1, 3, 9, 12, 31, 31, 40, False),
        ("2025-02", 5, 0, 2, 7, 7, 28, 28, 7, True),
    ],
    # A6: un convocante en enero; febrero, sin ninguno.
    [("2025-01", 7, "estado", "ministerio uno", None, 10, 1, 3, 9, 12, 40, False)],
    [("concesiones", "retraso negativo", 0, 15, "concesiones vigentes")],
)

RESULTADOS_BUSCAR = {
    "entidades": [("nif:Q2866001G", "Q2866001G", "CRUZ ROJA", 2, 9)],
    "convocantes": [],
    "órganos": [("Q2826000H", 1)],
    "convocatorias": [(7, "AYUDAS", 3)],
    "adjudicatarios": [
        ("nif:A08435356", "A08435356", "SUMINISTROS", 1, 2, True, None, None),
        (None, "****1234*", "PERSONA", None, None, False, "BOE-B-2025-1", "2"),
    ],
}


# Lo que imprimían las funciones de imprimir de `main` (d69827e), antes de que
# imprimir pasara a ser pintar las líneas del constructor: sacado de ellas con estas
# mismas filas. Sin esto cada prueba compararía un constructor consigo mismo.
ESPERADO_COBERTURA = [
    "concesiones/ventanas del mes barridas/2025-01: 31/31 = 100.000%  [dias del mes]",
    "contratos/cuarentena: 0/0 = sin denominador  [anuncios]",
]

ESPERADO_RETRASOS = [
    (
        "2025-01: 10 concesiones, retraso min 1 · p50 3 · p90 9 · max 12 días; horizonte 40 días "
        "[31/31 ventanas barridas]"
    ),
    (
        "2025-02: 5 concesiones, retraso min 0 · p50 2 · p90 7 · max 7 días; horizonte 7 días "
        "[28/28 ventanas barridas] · p90 CENSURADO"
    ),
    (
        "## retraso por convocante, 2025-01: 1 convocante con 10/10 concesiones del mes;"
        " horizonte 40 días [31/31 ventanas barridas]"
    ),
    (
        "   convocante_id · convocante · concesiones · retraso_min · retraso_p50 · retraso_p90"
        " · retraso_max · p90_censurado"
    ),
    "   7 · estado › ministerio uno · 10 · 1 · 3 · 9 · 12 · no",
    (
        "## retraso por convocante, 2025-02: 0 convocantes con 0/5 concesiones del mes;"
        " horizonte 7 días [28/28 ventanas barridas]"
    ),
    "   (sin filas)",
    "compañeras [concesiones]:",
    "   retraso negativo: 0/15 = 0.000%  [concesiones vigentes]",
]

ESPERADO_BUSCAR = [
    '"cruz roja": 1 entidades · 0 convocantes · 1 órganos · 1 convocatorias · 2 adjudicatarios',
    "entidades:",
    "  nif:Q2866001G  CRUZ ROJA  (2/9)",
    "convocantes: (ninguna)",
    "órganos:",
    "  Q2826000H  (1)",
    "convocatorias:",
    "  7  AYUDAS  (3)",
    "adjudicatarios:",
    "  nif:A08435356  SUMINISTROS  (1/2)",
    "  —  PERSONA  ****1234*  BOE-B-2025-1 lote 2  sin ficha: NIF enmascarado",
]

ESPERADO_FICHA = [
    "# nif:Q2866001G  CRUZ ROJA  · tipo fundacion",
    "además…",
    "grafías de concesiones (1): CRUZ ROJA ×3",
    "## concesiones: 2 vigentes · 150.00 ayuda_equivalente · 2025-01-02..2025-01-30",
    "   por convocante (1 filas)",
    "   nivel1 · nivel2 · nivel3 · concesiones · ayuda_equivalente",
    "   ESTADO · MIN · DG · 2 · 150.00",
    "   por convocatoria (1 filas)",
    "   id_convocatoria · convocatoria · concesiones · ayuda_equivalente",
    "   7 · AYUDAS · 2 · 150.00",
    "## contratos: nif_adjudicatario = Q2866001G · 1 vigentes · 10.00 importe_propio · 1 anuncios",
    "   por órgano (1 filas)",
    "   nif_organo · organo · contratos · importe_propio",
    "   Q2826000H · ORGANO · 1 · 10.00",
    "   por anuncio (1 filas)",
    "   documento_id · lote · importe_propio",
    "   BOE-B-2025-9 · - · 10.00",
    "   compartidos (1 filas)",
    "   documento_id · lote · adjudicatarios · importe_lote",
    "   BOE-B-2025-8 · 1 · 2 · 99.00",
    "   importe_lote es el del lote entero, no suyo; no se suma a importe_propio",
    "## cobertura",
    "periodo barrido [concesiones]:",
    "concesiones/ventanas del mes barridas/2025-01: 31/31 = 100.000%  [dias del mes]",
    "periodo observado [contratos]: ninguna ventana con sumario",
    "compañeras:",
    "contratos/cuarentena: 0/0 = sin denominador  [anuncios]",
    "AVISO: concesiones y contratos son dos libros y aquí no se suman nunca.",
    "Las cifras cubren sólo los periodos de arriba: fuera de ellos no hay",
    "\"cero\", hay \"no mirado\".",
]

ESPERADO_CANDIDATAS = [
    "\"cruz\": 3 claves coinciden; la ficha necesita una.",
    "   nif:Q2866001G · CRUZ ROJA · concesiones 1 grafías, 2 veces",
    "   … y 2 más",
    "repite con el NIF: python -m boe_agent.comandos.ficha <NIF>",
]

ESPERADO_METRICAS_SIN_FILAS = [
    # A8: el bloque del periodo, de todo lo cargado, sin filas de periodo.
    "## periodo: todo lo cargado, sin filtro de meses",
    (
        "fechas: una concesión cuenta en el mes de su día de concesión, y un contrato en el"
        " del día en que el BOE publicó su anuncio (dos sucesos distintos)"
    ),
    "periodo barrido [concesiones]:",
    "   ninguno",
    "periodo observado [contratos]: ninguna ventana con sumario",
    "## v_metrica_concentracion_convocante [concesiones] (0 filas)",
    "(sin filas)",
    "compañeras [concesiones]:",
    "   x: 1/2 = 50.000%  [p]",
    "## v_metrica_dependencia_beneficiario [concesiones] (0 filas)",
    "(sin filas)",
    "compañeras [concesiones]:",
    "   x: 1/2 = 50.000%  [p]",
    "## v_metrica_pares_repetidos [concesiones] (0 filas)",
    "(sin filas)",
    "compañeras [concesiones]:",
    "   x: 1/2 = 50.000%  [p]",
    "## v_metrica_composicion [concesiones, contratos] (0 filas)",
    "AVISO: contar registros no es contar euros, y una subvención no es gasto.",
    "Sanidad y defensa se financian por presupuesto y por contratos, no por",
    "subvenciones: un gráfico de prioridades hecho sólo con subvenciones se",
    "equivoca en una dirección conocida, y tiene que decirlo donde se muestre.",
    "(sin filas)",
    "compañeras [concesiones]:",
    "   x: 1/2 = 50.000%  [p]",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    "## v_metrica_fin_de_mes [concesiones] (0 filas)",
    "(sin filas)",
    "compañeras [concesiones]:",
    "   x: 1/2 = 50.000%  [p]",
    "## v_metrica_concentracion_organo [contratos] (0 filas)",
    "(sin filas)",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    "## v_metrica_concentracion_organo_top3 [contratos] (0 filas)",
    "(sin filas)",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    "## v_metrica_dependencia_adjudicatario [contratos] (0 filas)",
    "(sin filas)",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    "## v_metrica_pares_organo_adjudicatario [contratos] (0 filas)",
    "(sin filas)",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    "## v_metrica_solapamiento [contratos] (0 filas)",
    "(sin filas)",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    "## v_metrica_procedimiento [contratos] (0 filas)",
    "(sin filas)",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    # A2b+A3b (`0039`): cada una con su aviso y, tras las de `v_cobertura`, su
    # compañera propia de `v_cobertura_paginas`.
    "## v_metrica_cpv [contratos] (0 filas)",
    "AVISO: un anuncio con varios códigos CPV cuenta en cada uno de ellos, así que anuncios,",
    "lotes y euros no se suman entre filas. Dentro de una fila cada lote cuenta una vez; los",
    "totales, una vez por lote, están en v_metrica_procedimiento.",
    "(sin filas)",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    "   lote sin CPV legible: 0/3 = 0.000%  [lotes vigentes]",
    "## v_metrica_pyme [contratos] (0 filas)",
    "AVISO: pyme cuenta las adjudicaciones cuyo adjudicatario lleva la frase «El adjudicatario es",
    "una PYME.» en el anuncio. El BOE no publica un «no»: sin la marca, el anuncio no lo dice de",
    "ese adjudicatario, lo que no quiere decir que no sea PYME. lotes_pyme y euros_pyme son los",
    "lotes con todos sus adjudicatarios marcados, y mixtos los que tienen unos marcados y otros no.",
    "(sin filas)",
    "compañeras [contratos]:",
    "   y: 0/0 = sin denominador  [q]",
    "   adjudicatario sin marca PYME: 1/4 = 25.000%  [contratos vigentes]",
    "## v_metrica_ruta [concesiones] (0 filas)",
    "(sin filas)",
    "compañeras [concesiones]:",
    "   x: 1/2 = 50.000%  [p]",
    (
        "no computable: finalidad — `concesion` no tiene esa columna (S8 §4.2); llegará cuando se "
        "ingieran convocatorias"
    ),
    (
        "no computable: lotes desiertos — `contrato` sólo guarda lotes adjudicados; los "
        "desiertos y las bajas de la decisión 16 no se almacenan (S8 §4.2)"
    ),
]


def _ficha() -> db_ficha.Ficha:
    return db_ficha.Ficha(
        cabecera=db_ficha.Cabecera("nif:Q2866001G", "CRUZ ROJA", "fundacion"),
        grafias_concesiones=(("CRUZ ROJA", 3),),
        grafias_boe=(),
        concesiones=db_ficha.BloqueConcesiones(
            n=2, ayuda_equivalente=Decimal("150.00"),
            desde=date(2025, 1, 2), hasta=date(2025, 1, 30),
            por_convocante=(("ESTADO", "MIN", "DG", 2, Decimal("150.00")),),
            por_convocatoria=((7, "AYUDAS", 2, Decimal("150.00")),),
        ),
        contratos=db_ficha.BloqueContratos(
            nif="Q2866001G", n=1, importe_propio=Decimal("10.00"), anuncios=1,
            por_organo=(("Q2826000H", "ORGANO", 1, Decimal("10.00")),),
            por_anuncio=(("BOE-B-2025-9", None, Decimal("10.00")),),
            compartidos=(("BOE-B-2025-8", "1", 2, Decimal("99.00")),),
        ),
        companeras=(FILAS_COBERTURA[1],),
        periodo=(FILAS_COBERTURA[0],),
    )


def _impreso(capsys, funcion, *args, **kwargs) -> list[str]:
    funcion(*args, **kwargs)
    return capsys.readouterr().out.splitlines()


def _partido(lineas: list[str]) -> list[str]:
    """Una línea con `\\n` dentro (un aviso de varias líneas) sale como varias."""
    return [trozo for linea in lineas for trozo in linea.split("\n")]


def test_cobertura(capsys):
    assert _partido(cobertura.lineas(FILAS_COBERTURA)) == ESPERADO_COBERTURA
    assert _impreso(capsys, cobertura.informar, FILAS_COBERTURA) == ESPERADO_COBERTURA


def test_retrasos(capsys):
    assert _partido(retrasos.lineas_retrasos(FILAS_RETRASOS)) == ESPERADO_RETRASOS
    assert _impreso(capsys, retrasos._informar, FILAS_RETRASOS) == ESPERADO_RETRASOS


def test_buscar(capsys):
    lineas = buscar.lineas_busqueda("cruz roja", RESULTADOS_BUSCAR)
    assert _partido(lineas) == ESPERADO_BUSCAR
    assert _impreso(capsys, buscar._informar, "cruz roja", RESULTADOS_BUSCAR) == ESPERADO_BUSCAR


def test_ficha(capsys):
    f = _ficha()
    assert _partido(ficha.lineas_ficha(f, aviso_sin_ficha="además…")) == ESPERADO_FICHA
    assert _impreso(capsys, ficha.informar, f, aviso_sin_ficha="además…") == ESPERADO_FICHA


def test_ficha_candidatas(capsys):
    r = db_ficha.Candidatas(
        filas=(("nif:Q2866001G", "CRUZ ROJA", 1, 2, None, None),), total=3, sin_ficha=0
    )
    assert _partido(ficha.lineas_candidatas("cruz", r)) == ESPERADO_CANDIDATAS
    assert _impreso(capsys, ficha._candidatas, "cruz", r) == ESPERADO_CANDIDATAS


def test_salida_de_una_ficha_unica_sale_con_cero():
    f = _ficha()
    lineas, codigo = ficha.lineas_salida("Q2866001G", db_ficha.Unica("nif:Q2866001G"), f)
    assert codigo == 0
    assert lineas == ficha.lineas_ficha(f)


def test_salida_de_ninguna_sale_con_uno_y_dice_los_sin_ficha():
    lineas, codigo = ficha.lineas_salida("zz", db_ficha.Ninguna(sin_ficha=2), None)
    assert codigo == 1
    assert lineas == [
        '"zz": ninguna entidad ni adjudicatario coincide',
        ficha.linea_sin_ficha("zz", 2),
    ]


def test_metricas_sin_filas(capsys):
    """Con todas las vistas vacías el informe sigue teniendo cabeceras,
    aviso, compañeras y las ausencias: basta para comparar línea a línea."""
    filas = {vista: [] for vista in metricas.VISTAS}
    companeras = [("concesiones", "x", Decimal(1), Decimal(2), "p"),
                  ("contratos", "y", Decimal(0), Decimal(0), "q")]
    paginas = [("contratos", "adjudicatario sin marca PYME", Decimal(1), Decimal(4),
                "contratos vigentes"),
               ("contratos", "lote sin CPV legible", Decimal(0), Decimal(3), "lotes vigentes")]
    lineas = metricas.lineas_informe(filas, companeras, (), del_periodo=[],
                                     companeras_paginas=paginas)
    assert _partido(lineas) == ESPERADO_METRICAS_SIN_FILAS
    assert _impreso(capsys, metricas._informar, filas, companeras, (), del_periodo=[],
                    companeras_paginas=paginas) == (
        [*ESPERADO_METRICAS_SIN_FILAS, ETIQUETA_COMPROMISOS]
    )


def test_medida_imposible_dice_el_fichero():
    def falla():
        raise FileNotFoundError("no está")

    try:
        metricas.medir("enero de 2025", "x.csv", falla)
    except metricas.MedidaImposible as exc:
        assert str(exc) == f"no se puede medir el error de {metricas.VERSION} en x.csv: no está"
    else:
        raise AssertionError("medir no lanzó")
