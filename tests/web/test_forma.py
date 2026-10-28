"""`web/forma.py`: cada forma de línea del diseño de la interfaz §2, el
respaldo `texto`, la sangría, el sentido de la barra y la invariante: ninguna
línea se pierde ni cambia, y las partes de cada línea, unidas, son la línea.

Las líneas de las pruebas unitarias son literales cortos al estilo de los
ejemplos del diseño §2; las de las pruebas de propiedad las escriben los
constructores de líneas de los comandos, sobre filas sintéticas (sin base) o
sobre la semilla de `tests/web/conftest.py` (marcadas `db`). Ninguna se copia
de la base de desarrollo.
"""

import random
from datetime import date
from decimal import Decimal

import pytest

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.db import ficha as db_ficha
from boe_agent.dominio.clasificador_ruta import VERSION
from boe_agent.dominio.entrada_ficha import clasificar
from boe_agent.web.forma import Bloque, Parte, formar, libro_de, todas_las_lineas
from tests.comandos.test_retrasos import _enero_con_veintidos
from tests.web.conftest import partido


def _uno(linea: str) -> Bloque:
    bloques = formar([linea])
    assert len(bloques) == 1, bloques
    return bloques[0]


def _papeles(linea) -> list[tuple[str, str]]:
    return [(p.papel, p.texto) for p in linea.partes]


def _comprobar(lineas: list[str]) -> list[Bloque]:
    """La invariante: todas las líneas, en orden, y cada una igual a sus
    partes unidas."""
    bloques = formar(lineas)
    assert todas_las_lineas(bloques) == partido(lineas)
    for bloque in bloques:
        for linea in bloque.lineas:
            assert "".join(p.texto for p in linea.partes) == linea.texto, linea
    return bloques


# --- una prueba por forma -----------------------------------------------------


def test_titulo():
    b = _uno("# nif:Q2866001G  Q2866001G CRUZ ROJA ESPAÑOLA  · tipo sin_animo_lucro")
    assert b.tipo == "titulo"
    assert _papeles(b.lineas[0]) == [
        ("sep", "# "), ("clave", "nif:Q2866001G"), ("sep", "  "),
        ("nombre", "Q2866001G CRUZ ROJA ESPAÑOLA"), ("sep", "  "),
        ("detalle", "· tipo sin_animo_lucro"),
    ]


def test_titulo_sin_fila_en_entidad():
    b = _uno("# nif:A08435356  (sin fila en entidad)")
    assert b.tipo == "titulo"
    assert [p.papel for p in b.lineas[0].partes] == ["sep", "clave", "sep", "nombre"]


@pytest.mark.parametrize("linea, titulo, detalle", (
    ("## concesiones: 26 vigentes · 2010449.44 ayuda_equivalente · 2025-01-02..2025-02-27",
     "concesiones", "26 vigentes · 2010449.44 ayuda_equivalente · 2025-01-02..2025-02-27"),
    ("## v_metrica_concentracion_convocante [concesiones] (763 filas)",
     "v_metrica_concentracion_convocante", " [concesiones] (763 filas)"),
    ("## contratos: nif_adjudicatario = A08435356 · 0 vigentes",
     "contratos", "nif_adjudicatario = A08435356 · 0 vigentes"),
    ("## cobertura", "cobertura", None),
))
def test_seccion(linea, titulo, detalle):
    b = _uno(linea)
    assert b.tipo == "seccion"
    partes = dict((p.papel, p.texto) for p in b.lineas[0].partes)
    assert partes["titulo"] == titulo
    assert partes.get("detalle") == detalle


@pytest.mark.parametrize("linea, pct", (
    ("concesiones/cuarentena: 3/41178 = 0.007%  [concesiones]", 0.007),
    ("contratos/organo sin nif: 0/0 = sin denominador  [contratos]", None),
    ("   top1 sin adjudicatario: -/76047.78 = sin clave  [euros]", None),
    ("   ruta sin clasificar: 12/1648 = 0.728%  [convocatorias]", 0.728),
))
def test_medida(linea, pct):
    b = _uno(linea)
    assert b.tipo == "medida"
    assert b.extra["pct"] == pct


def test_medida_partes():
    b = _uno("concesiones/ventanas del mes barridas/2025-01: 31/31 = 100.000%  [dias]")
    assert _papeles(b.lineas[0]) == [
        ("libro", "concesiones/"), ("etiqueta", "ventanas del mes barridas/2025-01"),
        ("sep", ": "), ("fraccion", "31/31"), ("sep", " = "), ("pct", "100.000%"),
        ("sep", "  ["), ("poblacion", "dias"), ("sep", "]"),
    ]
    assert b.extra["libro"] == "concesiones"
    assert libro_de(b) == "concesiones"


def test_medida_sin_libro():
    b = _uno("   sin clave: 4/26 = 15.385%  [concesiones]")
    assert b.extra["libro"] is None and libro_de(b) is None
    assert b.lineas[0].nivel == 1


def test_libro_de_una_linea_de_cobertura_que_no_es_medida():
    b = _uno("contratos/algo raro: sin cifra")
    assert b.tipo == "texto"
    assert libro_de(b) == "contratos"


@pytest.mark.parametrize("etiqueta", (
    "concesiones/ventanas del mes barridas/2025-01",
    "contratos/completitud del sumario/2025-02",
))
def test_sentido_alto_es_bueno(etiqueta):
    assert _uno(f"{etiqueta}: 28/31 = 90.323%  [dias]").extra["sentido"] == "alto_es_bueno"


@pytest.mark.parametrize("linea", (
    "concesiones/cuarentena: 3/41178 = 0.007%  [concesiones]",
    "   dias en dead_letter: 0/59 = 0.000%  [dias]",
    # `0032` (B3, B4): defectos, aunque compartan «de L0» con `descartes de L0`
    # (neutra) y «ventanas» con `ventanas del mes barridas` (alto es bueno).
    "concesiones/cuarentena con concesion vigente: 1/3 = 33.333%  [registros]",
    "concesiones/ventanas de L0 sin reflejo en L1: 3/59 = 5.085%  [ventanas]",
    "   ventanas de L0 sin reflejo en L1: 3/59 = 5.085%  [ventanas]",
    "contratos/formalizaciones de L0 sin contrato ni cuarentena: 2/1238 = 0.162%  [anuncios]",
))
def test_sentido_bajo_es_bueno(linea):
    assert _uno(linea).extra["sentido"] == "bajo_es_bueno"


@pytest.mark.parametrize("linea", (
    "concesiones/descartes de L0: 3962781/4054597 = 97.736%  [registros recibidos de BDNS]",
    "concesiones/descartes de L0/2025-01-01: 2491/4076 = 61.114%  [registros recibidos de BDNS en la ventana]",
    "   descartes de L0: 3962781/4054597 = 97.736%  [registros recibidos de BDNS]",
))
def test_sentido_neutro_los_descartes_de_l0_y_sus_dias(linea):
    """Descartar lo que BDNS manda de más es la ingesta funcionando, no un
    defecto: la barra no alarma (cobertura, sus días y las compañeras)."""
    assert _uno(linea).extra["sentido"] == "neutro"


def test_sentido_neutro_las_concesiones_de_las_filas_mostradas():
    """A6: cuántas concesiones del mes caben en las filas por convocante
    impresas dice cuánto enseña la tabla, no un defecto: la barra no alarma."""
    _, filas = _enero_con_veintidos()
    lineas = retrasos.lineas_retrasos(retrasos.Lectura(
        [("2025-01", 30, 0, 1, 40, 90, 31, 31, 30, True)], filas, []))
    medidas = [b for b in formar(lineas) if b.tipo == "medida"]
    assert len(medidas) == 1
    assert medidas[0].extra["sentido"] == "neutro"


@pytest.mark.parametrize("linea", (
    "   dinero en lotes compartidos: 705232174.00/2029756308.06 = 34.745%  [euros adjudicados"
    " vigentes, una vez por lote (un lote compartido sin ninguna clave cuenta en dinero sin clave)]",
    "   lote con varios adjudicatarios: 21/1541 = 1.363%  [lotes vigentes]",
    "contratos/dinero en lotes compartidos: 705232174.00/2029756308.06 = 34.745%  [euros]",
    "contratos/lote con varios adjudicatarios: 21/1541 = 1.363%  [lotes vigentes]",
))
def test_sentido_neutro_los_lotes_compartidos(linea):
    """Cómo están hechos los lotes (acuerdos marco con varias empresas), no un
    defecto de los datos: la barra no alarma, en las compañeras ni en cobertura."""
    assert _uno(linea).extra["sentido"] == "neutro"


def test_sentido_neutro_la_marca_pyme_y_el_cpv_ilegible_alarma():
    """A3b (DAb-2): una adjudicación sin la marca PYME es un anuncio que no lo
    dice, no un dato que falte: la barra no alarma. Un lote sin CPV legible sí
    es un defecto del análisis, y alarma."""
    assert _uno("   adjudicatario sin marca PYME: 766/1648 = 46.481%  [contratos vigentes]"
                ).extra["sentido"] == "neutro"
    assert _uno("   lote sin CPV legible: 1/8 = 12.500%  [lotes vigentes]"
                ).extra["sentido"] == "bajo_es_bueno"


def test_los_vecinos_de_los_lotes_compartidos_siguen_alarmando():
    # `dinero sin clave` y `lote sin procedimiento` sí son defectos: no casan por subcadena.
    for linea in ("   dinero sin clave: 305883832.99/2029756308.06 = 15.070%  [euros]",
                  "   lote sin procedimiento: 246/1541 = 15.964%  [lotes vigentes]"):
        assert _uno(linea).extra["sentido"] == "bajo_es_bueno"


def test_tabla_de_ficha_con_leyenda_cabecera_filas_y_pie():
    lineas = [
        "## concesiones: 26 vigentes · 2010449.44 ayuda_equivalente · 2025-01-02..2025-02-27",
        "   por convocatoria (22 filas)",
        "   id_convocatoria · convocatoria · concesiones · ayuda_equivalente",
        "   812345 · AYUDAS 2025: CONVOCATORIA ABIERTA · 3 · 1500.00",
        "   812346 · OTRA · 1 · -",
        "   … y 20 filas más",
        "   compartidos (1 filas)",
        "   documento_id · lote · adjudicatarios · importe_lote",
        "   BOE-B-2025-1 · 2 · 3 · 900.00",
        "   importe_lote es el del lote entero, no suyo; no se suma a importe_propio",
    ]
    bloques = _comprobar(lineas)
    assert [b.tipo for b in bloques] == ["seccion", "tabla", "tabla", "texto"]
    t = bloques[1]
    assert t.extra["leyenda"].texto == lineas[1]
    assert t.extra["cabecera"].texto == lineas[2]
    assert [f.texto for f in t.extra["filas"]] == lineas[3:5]
    assert t.extra["pie"].texto == lineas[5]
    assert [p.texto for p in t.extra["cabecera"].partes if p.papel == "columna"] == [
        "id_convocatoria", "convocatoria", "concesiones", "ayuda_equivalente"]
    # Un `: ` dentro de una celda no saca la fila de su tabla.
    assert [p.texto for p in t.extra["filas"][0].partes if p.papel == "celda"] == [
        "812345", "AYUDAS 2025: CONVOCATORIA ABIERTA", "3", "1500.00"]
    assert {p.texto for p in t.extra["filas"][0].partes if p.papel == "sep"} == {" · "}
    assert [f.texto for f in bloques[2].extra["filas"]] == [lineas[8]]
    assert bloques[2].extra["pie"] is None


def test_tabla_de_metricas_sin_leyenda():
    lineas = [
        "## v_metrica_concentracion_convocante [concesiones] (2 filas)",
        "   convocante_id · concesiones · beneficiarios · euros · top1 = euros_top1/euros"
        " · top3 = euros_top3/euros · hhi",
        "   1234 · 10 · 4 · 28223.34 · top1 = 28223.34/28223.34 = 100.000%"
        " · top3 = 28223.34/28223.34 = 100.000% · 1.0000",
        "   5678 · 2 · 2 · 0.00 · top1 = -/0.00 = sin clave · top3 = 0.00/0.00 = sin denominador · -",
        "compañeras [concesiones]:",
    ]
    bloques = _comprobar(lineas)
    assert [b.tipo for b in bloques] == ["seccion", "tabla", "grupo"]
    t = bloques[1]
    assert t.extra["leyenda"] is None
    assert t.extra["cabecera"].texto == lineas[1]
    celdas = [p.texto for p in t.extra["filas"][0].partes if p.papel == "celda"]
    assert celdas[4] == "top1 = 28223.34/28223.34 = 100.000%"
    assert len(celdas) == 7


def test_tabla_de_metricas_con_aviso_entre_la_seccion_y_la_cabecera():
    lineas = [
        "## v_metrica_composicion [concesiones, contratos] (1 filas)",
        metricas.AVISO_PRIORIDADES,
        "   eje · valor · filas · euros",
        "   tipo_entidad · sin_animo_lucro · 3 · 40.00",
    ]
    bloques = _comprobar(lineas)
    assert [b.tipo for b in bloques] == ["seccion", "aviso", "tabla"]
    assert len(bloques[1].lineas) == 4
    assert bloques[2].extra["cabecera"].texto == lineas[2]


@pytest.mark.parametrize("linea", ("   (sin filas)", "(sin filas)"))
def test_tabla_vacia(linea):
    b = _uno(linea)
    assert b.tipo == "tabla"
    assert b.extra["vacia"] and b.extra["filas"] == () and b.extra["cabecera"] is None


def test_tabla_sin_cabecera_las_candidatas_de_la_ficha():
    lineas = [
        '"cruz": 2 claves coinciden; la ficha necesita una.',
        "   nif:Q2866001G · CRUZ ROJA ESPAÑOLA · concesiones 1 grafías, 3 veces",
        "   nif:G28197564 · CRUZ BLANCA DE PRUEBA · concesiones 1 grafías, 1 veces",
        "   … y 4 más",
        "repite con el NIF: python -m boe_agent.comandos.ficha <NIF>",
    ]
    bloques = _comprobar(lineas)
    assert [b.tipo for b in bloques] == ["texto", "tabla", "texto"]
    t = bloques[1]
    assert t.extra["cabecera"] is None
    assert len(t.extra["filas"]) == 2
    assert t.extra["pie"].texto == lineas[3]


def test_las_lineas_de_la_ruta_no_son_tabla():
    """Decisión del controlador: la horquilla de la ruta y su error medido
    salen como texto con su nivel; llevan ` · `, pero son frases con
    `etiqueta: …`, no filas."""
    lineas = [
        "## v_metrica_ruta [concesiones] (1 filas)",
        "   ruta de concesión según el título (regex-v1), por nivel1, sobre las convocatorias"
        " con ruta clasificada (las que no la tienen, en las compañeras): convocatorias n/N"
        " · euros e/E, lado a lado; nunca una cuota única",
        "   ESTADO: 12 convocatorias · 3456.00 €",
        "      directa (título): 3/12 convocatorias · 100.00/3456.00 €",
        "         de ellas R5, asignaciones fijadas por destinatario: 1/12 convocatorias · 5/3456.00 €",
        "   error medido de regex-v1 en el conjunto de prueba (174 convocatorias de 2025-01"
        " etiquetadas por claude-x; no es la población de arriba):",
        "      ESTADO (40): directa (título) precisión 3/3 · exhaustividad 3/5;"
        " convenio precisión 1/1 · exhaustividad 1/1",
        "      LOCAL: 0 convocatorias en prueba, sin error medido",
    ]
    bloques = _comprobar(lineas)
    assert [b.tipo for b in bloques] == ["seccion"] + ["texto"] * 7
    assert [b.lineas[0].nivel for b in bloques[1:]] == [1, 1, 2, 3, 1, 2, 2]


def test_grupo():
    bloques = _comprobar([
        "entidades:", "compañeras [concesiones]:", "periodo barrido [concesiones]:",
        "convocantes: (ninguna)", "compañeras:",
    ])
    assert [b.tipo for b in bloques] == ["grupo"] * 5
    assert [b.extra["vacio"] for b in bloques] == [False, False, False, True, False]
    assert _papeles(bloques[1].lineas[0]) == [
        ("titulo", "compañeras"), ("sep", " ["), ("libro", "concesiones"), ("sep", "]"),
        ("sep", ":")]


def test_el_bloque_del_periodo_y_las_companeras_con_periodo():
    """A8 (DA8-4, DA8-6): el periodo es una sección con su detalle; las
    compañeras con periodo siguen siendo un grupo con su libro, y lo que
    añaden entre paréntesis es una nota; el mes sin datos, y el tramo de
    meses seguidos sin datos con su cuenta, son texto de su libro, en los dos
    libros."""
    lineas = [
        "## periodo: 2024-11..2025-02 (4 meses pedidos)",
        metricas.LINEA_DE_FECHAS,
        "periodo barrido [concesiones]:",
        "concesiones/ventanas del mes barridas/2024-11..2024-12 (2 meses):"
        " ninguna ventana barrida; no hay ceros, hay datos sin mirar",
        "concesiones/ventanas del mes barridas/2025-01: 31/31 = 100.000%"
        "  [dias del mes de concesion]",
        "concesiones/ventanas del mes barridas/2025-02: ninguna ventana barrida;"
        " no hay ceros, hay datos sin mirar",
        "periodo observado [contratos]: 1 ventanas con sumario, 2025-01-02..2025-01-02",
        "contratos/completitud del sumario/2024-11..2024-12 (2 meses):"
        " ninguna ventana con sumario; no hay ceros, hay datos sin mirar",
        "contratos/completitud del sumario/2025-02: ninguna ventana con sumario;"
        " no hay ceros, hay datos sin mirar",
        "## v_metrica_fin_de_mes [concesiones] (0 filas)",
        "(sin filas)",
        "compañeras [concesiones] (del periodo):",
        "   no atribuidos: 1/2 = 50.000%  [p, del periodo]",
        "compañeras [concesiones] (de todo lo cargado, no tienen fecha):",
        "   beneficiario sin tipo de entidad: 1/2 = 50.000%  [entidades con NIF]",
    ]
    bloques = _comprobar(lineas)
    assert [b.tipo for b in bloques] == [
        "seccion", "texto", "grupo", "texto", "medida", "texto", "texto", "texto", "texto",
        "seccion", "tabla", "grupo", "medida", "grupo", "medida"]
    assert _papeles(bloques[0].lineas[0]) == [
        ("sep", "## "), ("titulo", "periodo"), ("sep", ": "),
        ("detalle", "2024-11..2025-02 (4 meses pedidos)")]
    assert [libro_de(b) for b in bloques[3:9]] == [
        "concesiones", "concesiones", "concesiones", None, "contratos", "contratos"]
    assert _papeles(bloques[11].lineas[0]) == [
        ("titulo", "compañeras"), ("sep", " ["), ("libro", "concesiones"), ("sep", "]"),
        ("sep", " "), ("nota", "(del periodo)"), ("sep", ":")]
    assert not bloques[11].extra["vacio"]
    # A8b (DA8b-6): las que no tienen fecha, otro grupo de su libro con su nota.
    assert _papeles(bloques[13].lineas[0]) == [
        ("titulo", "compañeras"), ("sep", " ["), ("libro", "concesiones"), ("sep", "]"),
        ("sep", " "), ("nota", "(de todo lo cargado, no tienen fecha)"), ("sep", ":")]
    assert not bloques[13].extra["vacio"]


def test_lista_de_cada_corpus_de_buscar():
    lineas = [
        "entidades:",
        "  nif:Q2866001G  Q2866001G CRUZ ROJA ESPAÑOLA  (3/26)",
        "  idp:7777001  ZZZQUIROGA SIN NIF  (1/1)",
        "convocantes:",
        "  E04990101  ESTADO / MINISTERIO DE SANIDAD / -  (2)",
        "órganos:",
        "  Q2826000H  (1)",
        "convocatorias:",
        "  812345  AYUDAS · 2025 A LA CRUZ ROJA  (4)",
        "adjudicatarios:",
        "  nif:A08435356  EMPRESA DE PRUEBA SA  (1/2)",
        "  —  PERSONA SIN NIF  BOE-B-2025-9001 lote 2  sin ficha: sin NIF",
        "  —  OTRA PERSONA  ****5678*  BOE-B-2025-9002  sin ficha: NIF enmascarado",
    ]
    bloques = _comprobar(lineas)
    assert [b.tipo for b in bloques] == [
        "grupo", "lista", "grupo", "lista", "grupo", "lista", "grupo", "lista", "grupo", "lista"]
    assert len(bloques[1].lineas) == 2 and len(bloques[9].lineas) == 3
    assert all(ln.nivel == 1 for b in bloques[1::2] for ln in b.lineas)
    assert _papeles(bloques[1].lineas[0]) == [
        ("sangria", "  "), ("clave", "nif:Q2866001G"), ("sep", "  "),
        ("nombre", "Q2866001G CRUZ ROJA ESPAÑOLA"), ("sep", "  "), ("cuenta", "(3/26)")]
    assert _papeles(bloques[5].lineas[0]) == [
        ("sangria", "  "), ("clave", "Q2826000H"), ("sep", "  "), ("cuenta", "(1)")]
    # Un ` · ` en el nombre no hace de una fila de `buscar` una tabla.
    assert dict(_papeles(bloques[7].lineas[0]))["nombre"] == "AYUDAS · 2025 A LA CRUZ ROJA"
    assert _papeles(bloques[9].lineas[2]) == [
        ("sangria", "  "), ("clave", "—"), ("sep", "  "), ("nombre", "OTRA PERSONA"),
        ("sep", "  "), ("dato", "****5678*"), ("sep", "  "), ("dato", "BOE-B-2025-9002"),
        ("sep", "  "), ("nota", "sin ficha: NIF enmascarado")]


def test_resumen():
    b = _uno('"cruz roja": 1 entidades · 0 convocantes · 2 órganos · 0 convocatorias'
             ' · 1 adjudicatarios')
    assert b.tipo == "resumen"
    assert [p.texto for p in b.lineas[0].partes if p.papel == "contador"] == [
        "1 entidades", "0 convocantes", "2 órganos", "0 convocatorias", "1 adjudicatarios"]
    assert b.lineas[0].partes[0].texto == '"cruz roja"'


def test_resumen_con_comillas_y_puntos_en_lo_buscado():
    b = _uno('"a": b · "c": 0 entidades · 0 convocantes · 0 órganos · 0 convocatorias'
             ' · 0 adjudicatarios')
    assert b.tipo == "resumen"
    assert b.lineas[0].partes[0].texto == '"a": b · "c"'


def test_aviso_de_varias_lineas():
    bloques = _comprobar([ficha.AVISO])
    assert [b.tipo for b in bloques] == ["aviso"]
    assert len(bloques[0].lineas) == 3
    assert bloques[0].lineas[0].partes[0] == Parte("AVISO: ", "etiqueta")


def test_el_aviso_acaba_en_la_siguiente_forma():
    bloques = _comprobar([metricas.AVISO_PRIORIDADES, "(sin filas)", "otra cosa"])
    assert [b.tipo for b in bloques] == ["aviso", "tabla", "texto"]
    bloques = _comprobar(["AVISO: uno", "dos", "", "tres"])
    assert [b.tipo for b in bloques] == ["aviso", "vacio", "texto"]
    assert len(bloques[0].lineas) == 2


def test_fila_de_retrasos():
    b = _uno("2025-01: 41178 concesiones, retraso min 0 · p50 54 · p90 103 · max 391 días;"
             " horizonte 270 días [31/31 ventanas barridas] · p90 CENSURADO")
    assert b.tipo == "fila"
    assert b.lineas[0].partes[0].texto == "2025-01"
    assert [p.texto for p in b.lineas[0].partes if p.papel == "dato"][1:4] == [
        "p50 54", "p90 103", "max 391 días; horizonte 270 días [31/31 ventanas barridas]"]


def test_lineas_en_blanco():
    bloques = _comprobar(["   por anuncio (1 filas)", "   documento_id · lote", "   B · 1",
                          "", "   B · 2"])
    assert [b.tipo for b in bloques] == ["tabla", "vacio", "tabla"]
    assert bloques[1].lineas[0].texto == ""
    assert bloques[2].extra["cabecera"] is None  # el blanco cerró la primera tabla


def test_respaldo_texto():
    for linea in ("no computable: finalidad — `concesion` no tiene esa columna",
                  "ningún libro tiene filas para nif:Q2866001G",
                  "#sin espacio", "algo: 3/4 = mucho"):
        assert _uno(linea).tipo == "texto", linea


def test_sangria_y_nivel():
    bloques = _comprobar(["sin sangría", "   tres", "      seis", "         nueve", "  dos"])
    assert [b.lineas[0].nivel for b in bloques] == [0, 1, 2, 3, 1]
    assert bloques[1].lineas[0].partes[0].texto == "   "


def test_una_linea_con_salto_se_parte_antes():
    bloques = _comprobar(["# a  b\n## c: d"])
    assert [b.tipo for b in bloques] == ["titulo", "seccion"]


# --- la invariante, sobre las líneas de los comandos ---------------------------


def _filas_metricas() -> dict[str, list[tuple]]:
    """Filas sintéticas para cada vista, con más de `MAXIMO_FILAS` en una,
    numeradores `None` (`sin clave`) y denominadores cero."""
    filas: dict[str, list[tuple]] = {}
    for vista, (columnas, _) in metricas.COLUMNAS.items():
        libro = metricas.LIBROS[vista][0]
        n = 23 if vista == "v_metrica_concentracion_convocante" else 2
        filas_vista = []
        for i in range(n):
            valores: list[object] = []
            for c in columnas:
                if c == "version":
                    valores.append(VERSION)
                elif c == "nivel1":
                    valores.append(("ESTADO", "LOCAL")[i % 2])
                elif c in ("euros_top1", "euros_top3") and i == 1:
                    valores.append(None)
                elif c == "euros" and i == 2:
                    valores.append(Decimal("0.00"))
                else:
                    valores.append(Decimal(f"{i + 1}.50") if c.startswith("euros") else i + 1)
            filas_vista.append((libro, *valores))
        filas[vista] = filas_vista
    filas["v_metrica_fin_de_mes"] = []
    return filas


_COMPANERAS = [
    ("concesiones", "cuarentena", 3, 41178, "concesiones"),
    ("concesiones", "sin clave", None, 26, "concesiones"),
    ("contratos", "organo sin nif", 0, 0, "contratos"),
]

_COBERTURA = [
    ("concesiones", "cuarentena", None, 3, 41178, "concesiones"),
    ("concesiones", "ventanas del mes barridas", "2025-01", 31, 31, "dias"),
    ("contratos", "completitud del sumario", "2025-02", 0, 0, "dias"),
]

#: Como las da `v_cobertura` con un periodo (`0036`): las que lo siguieron,
#: con la marca en su población.
_COMPANERAS_CON_MARCA = [
    ("concesiones", "cuarentena", 3, 41178, "concesiones, del periodo"),
    ("concesiones", "sin tipo", 1, 2, "entidades"),
    ("contratos", "organo sin nif", 0, 0, "contratos, del periodo"),
    ("contratos", "sin fecha", 0, 5, "contratos"),
]


def _ficha(*, contratos, vacia_concesiones=False) -> db_ficha.Ficha:
    por_convocatoria = tuple(
        (800000 + i, f"CONVOCATORIA {i}: AYUDAS · {'X' * 120}", i, Decimal(i)) for i in range(22))
    concesiones = (
        db_ficha.BloqueConcesiones(0, Decimal(0), None, None, (), ()) if vacia_concesiones
        else db_ficha.BloqueConcesiones(
            26, Decimal("2010449.44"), date(2025, 1, 2), date(2025, 2, 27),
            (("ESTADO", "MINISTERIO", None, 3, Decimal("10.00")),), por_convocatoria))
    return db_ficha.Ficha(
        cabecera=db_ficha.Cabecera("nif:Q2866001G", "CRUZ ROJA ESPAÑOLA", "sin_animo_lucro"),
        grafias_concesiones=(("CRUZ ROJA ESPAÑOLA", 3), ("CRUZ ROJA", 1)),
        grafias_boe=(),
        concesiones=concesiones,
        contratos=contratos,
        companeras=tuple(_COBERTURA[:1]),
        periodo=tuple(_COBERTURA[1:]),
    )


#: Las dos de `v_cobertura_paginas` (A2b+A3b), una del periodo y otra no.
_COMPANERAS_PAGINAS = [
    ("contratos", "adjudicatario sin marca PYME", 766, 1648, "contratos vigentes"),
    ("contratos", "lote sin CPV legible", 0, 5, "lotes vigentes, del periodo"),
]


def _paginas_sinteticas() -> dict[str, list[str]]:
    contratos = db_ficha.BloqueContratos(
        "Q2866001G", 3, Decimal("900.00"), 2,
        (("Q2826000H", "ÓRGANO", 3, Decimal("900.00")),),
        (("BOE-B-2025-1", 1, Decimal("900.00")),),
        (("BOE-B-2025-2", 2, 3, Decimal("5000.00")),))
    resultados: dict[str, list[tuple]] = {
        "entidades": [("nif:Q2866001G", "Q2866001G", "CRUZ ROJA", 3, 26)] * 22,
        "convocantes": [],
        "órganos": [("Q2826000H", 1)],
        "convocatorias": [(812345, "AYUDAS · 2025", 4)],
        "adjudicatarios": [
            ("nif:A08435356", "A08435356", "EMPRESA", 1, 2, True, None, None),
            (None, None, "PERSONA", None, 1, False, "BOE-B-2025-9001", 2),
            (None, "****5678*", "OTRA", None, 1, False, "BOE-B-2025-9002", None),
        ],
    }
    candidatas = db_ficha.Candidatas(
        filas=(("nif:Q2866001G", "CRUZ ROJA", 1, 3, None, None),
               ("nif:A08435356", "EMPRESA", None, None, 1, 2)),
        total=5, sin_ficha=2)
    return {
        "cobertura": cobertura.lineas(_COBERTURA),
        "metricas": metricas.lineas_informe(
            _filas_metricas(), _COMPANERAS, metricas.medidas(), del_periodo=_COBERTURA[1:],
            companeras_paginas=_COMPANERAS_PAGINAS),
        "metricas_con_periodo": metricas.lineas_informe(
            _filas_metricas(), _COMPANERAS_CON_MARCA, metricas.medidas(),
            del_periodo=_COBERTURA[1:], companeras_paginas=_COMPANERAS_PAGINAS,
            periodo=metricas.leer_periodo(["2025-01", "2025-03"])),
        "cobertura_con_periodo": cobertura.lineas_cobertura(
            _COBERTURA, metricas.leer_periodo(["2025-01"])),
        "companeras": metricas.lineas_companeras("concesiones", _COMPANERAS),
        "retrasos": retrasos.lineas_retrasos(retrasos.Lectura(
            [
                ("2025-01", 41178, 0, 54, 103, 391, 31, 31, 270, True),
                ("2025-02", 100, 0, 1, 2, 3, 0, 28, None, False),
            ],
            # A6: una sección cortada (22 convocantes en enero) y una sin filas.
            [("2025-01", 100 + i, "local", f"ayuntamiento {i}", None, 22 - i, 0, 5, 40, 90,
              270, i == 0) for i in range(22)],
            _COMPANERAS,
        )),
        "buscar": buscar.lineas_busqueda('cruz "roja" · x', resultados),
        "ficha": ficha.lineas_ficha(_ficha(contratos=contratos), aviso_sin_ficha="además casan 2"),
        "ficha_no_aplica": ficha.lineas_ficha(
            _ficha(contratos=db_ficha.NoAplica(), vacia_concesiones=True)),
        "candidatas": ficha.lineas_candidatas("cruz", candidatas),
    }


@pytest.mark.parametrize("pagina", sorted(_paginas_sinteticas()))
def test_ninguna_linea_se_pierde_en_las_lineas_de_los_comandos(pagina):
    _comprobar(_paginas_sinteticas()[pagina])


def test_las_lineas_sinteticas_tienen_todas_las_formas():
    """Que la prueba de arriba recorre de verdad cada forma."""
    tipos = {b.tipo for lineas in _paginas_sinteticas().values() for b in formar(lineas)}
    assert tipos >= {"titulo", "seccion", "medida", "tabla", "grupo", "lista", "resumen",
                     "aviso", "fila", "texto"}


def test_las_tablas_de_metricas_sinteticas_tienen_cabecera_y_pie():
    bloques = formar(_paginas_sinteticas()["metricas"])
    tablas = [b for b in bloques if b.tipo == "tabla" and not b.extra["vacia"]]
    assert tablas and all(t.extra["cabecera"] is not None for t in tablas)
    assert any(t.extra["pie"] is not None for t in tablas)


def test_ninguna_linea_se_pierde_con_lineas_al_azar():
    """Líneas al azar hechas de los trozos que las reglas miran: la forma
    puede ser cualquiera, pero ninguna línea se pierde ni cambia."""
    trozos = ["# ", "## ", "   ", "  ", " · ", ": ", "/", " = ", "%", "  [", "]", "(", ")",
              "sin filas", "sin clave", "sin denominador", "AVISO: ", "… y 3 filas más",
              " (4 filas)", "(ninguna)", "2025-01", " p50 ", '"', "nif:Q2866001G",
              "concesiones/", "contratos/", "12.500", "abc", "\n", " ", "eje", "_"]
    azar = random.Random(20261007)
    for _ in range(300):
        lineas = ["".join(azar.choice(trozos) for _ in range(azar.randint(0, 8)))
                  for _ in range(azar.randint(1, 12))]
        _comprobar(lineas)


# --- la invariante, sobre la semilla de la base ---------------------------------


@pytest.mark.db
def test_ninguna_linea_se_pierde_en_las_paginas_de_la_semilla(demo):
    conn = demo["admin"]
    paginas = {
        "cobertura": cobertura.lineas(cobertura.leer_cobertura(conn)),
        "retrasos": retrasos.lineas_retrasos(retrasos.leer_retrasos(conn)),
    }
    leida = metricas.leer_metricas(conn)
    paginas["metricas"] = metricas.lineas_informe(
        leida.filas, leida.companeras, metricas.medidas(), del_periodo=leida.del_periodo,
        companeras_paginas=leida.companeras_paginas)
    for libro in ("concesiones", "contratos"):
        paginas[f"companeras {libro}"] = metricas.lineas_companeras(libro, leida.companeras)
    for q in ("prueba", "cruz", "persona", "nadie de nada"):
        paginas[f"buscar {q}"] = buscar.lineas_busqueda(q, buscar.leer_busqueda(conn, q))
    for q in ("A08435356", "Q2866001G", "cruz", "nadie de nada"):
        resolucion = db_ficha.resolver(conn, clasificar(q))
        leida = None
        if isinstance(resolucion, db_ficha.Unica):
            leida = db_ficha.leer_ficha(conn, resolucion.clave, tablas=ficha.TABLAS_EXIGIDAS)
        paginas[f"ficha {q}"], _ = ficha.lineas_salida(q, resolucion, leida)
    for nombre, lineas in paginas.items():
        assert lineas, nombre
        _comprobar(lineas)
    tipos = {b.tipo for lineas in paginas.values() for b in formar(lineas)}
    assert tipos >= {"titulo", "seccion", "medida", "tabla", "grupo", "lista", "resumen",
                     "aviso", "texto"}


def test_la_etiqueta_del_recorte_es_la_de_retrasos():
    # RV-6: la copia a mano ("concesiones en las 20 filas") dejaba de ser
    # neutra en la página si `retrasos.MAXIMO_FILAS` cambiara.
    from boe_agent.comandos import retrasos
    from boe_agent.web.forma import ETIQUETAS_NEUTRAS
    assert retrasos.ETIQUETA_RECORTE in ETIQUETAS_NEUTRAS
    assert str(retrasos.MAXIMO_FILAS) in retrasos.ETIQUETA_RECORTE
