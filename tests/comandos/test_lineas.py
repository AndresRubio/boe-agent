"""Los constructores de líneas de los informes de sólo lectura (demo, §4.3).

Cada `lineas*` devuelve exactamente lo que su función de imprimir saca por
stdout, línea a línea: la web pinta esas líneas y nada más, así que si un
día divergieran, una página diría otra cosa que su comando. Sin base: las
filas son tuplas escritas a mano con la forma de cada vista.
"""

from datetime import date
from decimal import Decimal

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.db import ficha as db_ficha

FILAS_COBERTURA = [
    ("concesiones", "ventanas del mes barridas", "2025-01", Decimal(31), Decimal(31),
     "dias del mes"),
    ("contratos", "cuarentena", None, Decimal(0), Decimal(0), "anuncios"),
]

FILAS_RETRASOS = [
    ("2025-01", 10, 1, 3, 9, 12, 31, 31, 40, False),
    ("2025-02", 5, 0, 2, 7, 7, 28, 28, 7, True),
]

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
    assert _partido(cobertura.lineas(FILAS_COBERTURA)) == _impreso(
        capsys, cobertura.informar, FILAS_COBERTURA
    )


def test_retrasos(capsys):
    assert _partido(retrasos.lineas_retrasos(FILAS_RETRASOS)) == _impreso(
        capsys, retrasos._informar, FILAS_RETRASOS
    )


def test_buscar(capsys):
    assert _partido(buscar.lineas_busqueda("cruz roja", RESULTADOS_BUSCAR)) == _impreso(
        capsys, buscar._informar, "cruz roja", RESULTADOS_BUSCAR
    )


def test_ficha(capsys):
    f = _ficha()
    assert _partido(ficha.lineas_ficha(f, aviso_sin_ficha="además…")) == _impreso(
        capsys, ficha.informar, f, aviso_sin_ficha="además…"
    )


def test_ficha_candidatas(capsys):
    r = db_ficha.Candidatas(
        filas=(("nif:Q2866001G", "CRUZ ROJA", 1, 2, None, None),), total=3, sin_ficha=0
    )
    assert _partido(ficha.lineas_candidatas("cruz", r)) == _impreso(
        capsys, ficha._candidatas, "cruz", r
    )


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
    assert _partido(metricas.lineas_informe(filas, companeras, ())) == _impreso(
        capsys, metricas._informar, filas, companeras, ()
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
