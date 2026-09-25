"""El bloque de la ruta de `comandos/metricas.py` (unidad P5b, criterio P5b-C7
del diseño `2026-09-25-unidad-p5b-ruta-design.md`), sin base de datos.

- La horquilla: las cuatro clases lado a lado por nivel1, R5 y R6 debajo de
  la directa, pares `n/N` y `e/E`, **ningún `%`**.
- El error medido sale de `evaluar(cargar_prueba())` al ejecutarse: con otro
  clasificador las cifras cambian, así que no están escritas a mano.
- Una versión servida distinta de `VERSION` no imprime ni horquilla ni error.
- Revisión final: una `VERSION` distinta de la del conjunto de prueba
  (`regex-v1`) tampoco: no hereda su error (DP5-5, DP5-9).
- Sin error medible, `_main` sale con 2 antes de conectar: la horquilla
  nunca sale sin su error.
- Ronda 1 de la revisión: la cabecera nombra su población (sólo las
  convocatorias con ruta clasificada); quién etiquetó sale de las filas de
  prueba, y si todos son `claude-*` se dice que es un modelo sin revisar por
  una persona; la línea del suelo dice que se midió en prueba, usa el
  nombre de la horquilla y nombra los estratos medidos cuando falta alguno.
"""

from decimal import Decimal

import pytest

from boe_agent.comandos import metricas
from boe_agent.dominio.clasificador_ruta import VERSION, Clasificacion, evaluar
from boe_agent.dominio.ruta_concesion import cargar_prueba


def _fila(nivel1: str, version: str = VERSION, **valores) -> tuple:
    columnas, _ = metricas.COLUMNAS["v_metrica_ruta"]
    base = dict.fromkeys(columnas, 0)
    base.update(version=version, nivel1=nivel1, **valores)
    return ("concesiones", *(base[c] for c in columnas))


ESTADO = _fila(
    "ESTADO",
    convocatorias=3, euros=Decimal("1180.00"),
    convocatorias_concesion_directa=2, euros_concesion_directa=Decimal("180.00"),
    convocatorias_r5=1, euros_r5=Decimal("30.00"),
    convocatorias_sin_determinar=1, euros_sin_determinar=Decimal("1000.00"),
)


CABECERA = (
    f"   ruta de concesión según el título ({VERSION}), por nivel1, sobre las convocatorias"
    " con ruta clasificada (las que no la tienen, en las compañeras): convocatorias n/N"
    " · euros e/E, lado a lado; nunca una cuota única"
)


@pytest.fixture(scope="module")
def evaluaciones():
    return evaluar(cargar_prueba())


@pytest.fixture(scope="module")
def etiquetadores():
    return metricas._etiquetadores(cargar_prueba())


class TestElError:
    def test_por_estrato_con_n_y_el_nombre_de_la_horquilla(self, evaluaciones, etiquetadores):
        lineas = metricas._lineas_error(evaluaciones, etiquetadores)
        estado = next(l for l in lineas if l.startswith("      ESTADO (54): "))
        assert "directa (título) precisión 3/3 · exhaustividad 3/9" in estado
        todos = next(l for l in lineas if l.startswith("      TODOS (174): "))
        assert "directa (título) precisión 29/29 · exhaustividad 29/43" in todos
        assert "      OTROS: 0 convocatorias en prueba, sin error medido" in lineas
        assert not any("concesion_directa" in l for l in lineas)

    def test_la_directa_es_un_suelo_medido_en_prueba_y_se_dice_estado(
        self, evaluaciones, etiquetadores
    ):
        ultima = metricas._lineas_error(evaluaciones, etiquetadores)[-1]
        assert ultima == (
            "   directa (título) es un suelo para ESTADO, AUTONOMICA y LOCAL: precisión 29/29"
            " (en prueba, todo lo que marcó como directa lo era) y exhaustividad 29/43"
            " (en prueba se le escaparon las demás); en ESTADO, exhaustividad 3/9"
        )

    def test_los_estratos_del_suelo_salen_de_las_evaluaciones(self, evaluaciones, etiquetadores):
        sin_local = tuple(e._replace(filas=0) if e.estrato == "LOCAL" else e for e in evaluaciones)
        ultima = metricas._lineas_error(sin_local, etiquetadores)[-1]
        assert ultima.startswith("   directa (título) es un suelo para ESTADO y AUTONOMICA: ")
        todos_medidos = tuple(e for e in evaluaciones if e.estrato != "OTROS")
        ultima = metricas._lineas_error(todos_medidos, etiquetadores)[-1]
        assert ultima.startswith("   directa (título) es un suelo: precisión 29/29")

    def test_se_calcula_y_no_se_copia(self, etiquetadores):
        nunca_directa = evaluar(
            cargar_prueba(), clasificar=lambda titulo: Clasificacion("sin_determinar", "ninguna")
        )
        ultima = metricas._lineas_error(nunca_directa, etiquetadores)[-1]
        assert ultima.startswith(
            "   directa (título) NO es un suelo para ESTADO, AUTONOMICA y LOCAL: precisión 0/0"
        )
        assert "exhaustividad 0/43" in ultima


class TestQuienEtiqueto:
    """Quién etiquetó sale de las filas de prueba, no de una constante; si
    todos son `claude-*`, se dice que es un modelo y que ninguna persona las
    revisó (el dueño declinó la revisión, PROGRESS §35); si sólo alguno,
    que en parte es un modelo.

    El mes, "enero de 2025", queda escrito: el fichero de prueba no trae la
    fecha de las concesiones (sólo `fecha_etiqueta`, el día en que se
    etiquetó), así que no hay test que lo pueda derivar del fichero."""

    def test_el_fichero_empaquetado_lo_etiqueto_un_modelo(self, evaluaciones, etiquetadores):
        assert etiquetadores == ("claude-opus-5-5",)
        assert metricas._lineas_error(evaluaciones, etiquetadores)[0] == (
            f"   error medido de {VERSION} en el conjunto de prueba (174 convocatorias de enero"
            " de 2025 etiquetadas por claude-opus-5-5, un modelo, sin revisar por una persona;"
            " no es la población de arriba):"
        )

    def test_sale_de_las_filas_y_no_de_una_constante(self):
        filas = cargar_prueba()
        otras = tuple(
            e._replace(etiquetador="ana.perez" if i % 2 else "claude-otro")
            for i, e in enumerate(filas)
        )
        assert metricas._etiquetadores(otras) == ("ana.perez", "claude-otro")

    def test_una_persona_entre_los_etiquetadores_deja_en_parte_un_modelo(self, evaluaciones):
        # Revisión final: una mezcla no borra la advertencia; parte de las
        # etiquetas siguen siendo de un modelo que ninguna persona revisó.
        cabecera = metricas._lineas_error(evaluaciones, ("ana.perez", "claude-opus-5-5"))[0]
        assert (
            "(174 convocatorias de enero de 2025 etiquetadas por ana.perez, claude-opus-5-5,"
            " en parte un modelo, sin revisar por una persona; no es la población de arriba):"
        ) in cabecera

    def test_sin_claude_solo_los_valores(self, evaluaciones):
        cabecera = metricas._lineas_error(evaluaciones, ("ana.perez",))[0]
        assert cabecera.endswith("etiquetadas por ana.perez; no es la población de arriba):")


class TestLaHorquilla:
    def test_cuatro_rutas_r5_y_r6_aparte_y_ningun_porcentaje(self, evaluaciones, etiquetadores):
        lineas = metricas._lineas_ruta([ESTADO], evaluaciones, etiquetadores)
        assert lineas[0] == CABECERA
        assert all(l.startswith("   ") for l in lineas)
        assert not any("%" in l for l in lineas)
        i = lineas.index("   ESTADO: 3 convocatorias · 1180.00 €")
        assert lineas[i + 1:i + 7] == [
            "      directa (título): 2/3 convocatorias · 180.00/1180.00 €",
            "         de ellas R5, asignaciones fijadas por destinatario: 1/3 convocatorias · 30.00/1180.00 €",
            "         de ellas R6, un destinatario nombrado (inferido, no dicho): 0/3 convocatorias · 0/1180.00 €",
            "      concurrencia_competitiva: 0/3 convocatorias · 0/1180.00 €",
            "      convenio: 0/3 convocatorias · 0/1180.00 €",
            "      sin_determinar: 1/3 convocatorias · 1000.00/1180.00 €",
        ]
        error = next(j for j, l in enumerate(lineas) if l.startswith(f"   error medido de {VERSION}"))
        assert error > i + 6
        assert not any("dicha en el título" in l for l in lineas)

    def test_otra_version_ni_horquilla_ni_error(self, evaluaciones, etiquetadores):
        filas = [_fila("ESTADO", version="regex-v0")]
        assert metricas._lineas_ruta(filas, evaluaciones, etiquetadores) == [
            f"   la vista sirve regex-v0 y el clasificador del código es {VERSION}:"
            " su error medido no es el de la vista, y la horquilla no se imprime sin él"
        ]

    def test_una_version_nueva_no_hereda_el_error_de_regex_v1(
        self, monkeypatch, evaluaciones, etiquetadores
    ):
        # DP5-5/DP5-9: el conjunto de prueba empaquetado es la medida de
        # regex-v1; una versión nueva, aunque la vista la sirva, no la reclama,
        # y sin error no hay horquilla.
        monkeypatch.setattr(metricas, "VERSION", "regex-v2")
        filas = [_fila("ESTADO", version="regex-v2")]
        assert metricas._lineas_ruta(filas, evaluaciones, etiquetadores) == [
            "   el clasificador del código es regex-v2 y el conjunto de prueba empaquetado"
            " mide regex-v1: una versión nueva no hereda ese error (su prueba es la de"
            " otros meses), y la horquilla no se imprime sin él"
        ]

    def test_la_ruta_ya_no_es_no_computable(self):
        assert not any("ruta de concesión" in l for l in metricas.NO_COMPUTABLES)


class TestSinErrorNoHayInforme:
    def test_un_fichero_de_prueba_roto_sale_con_2_antes_de_conectar(self, monkeypatch, capsys):
        def _roto():
            raise ValueError("fichero roto adrede")

        def _no_conectes():
            raise AssertionError("metricas no debe conectar sin su error medido")

        monkeypatch.setattr(metricas, "cargar_prueba", _roto)
        monkeypatch.setattr(metricas, "conectar", _no_conectes)
        with pytest.raises(SystemExit) as info:
            metricas._main()
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        assert f"no se puede medir el error de {VERSION}: fichero roto adrede" in captura.err
