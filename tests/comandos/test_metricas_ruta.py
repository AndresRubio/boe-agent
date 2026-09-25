"""El bloque de la ruta de `comandos/metricas.py` (unidad P5b, criterio P5b-C7
del diseño `2026-09-25-unidad-p5b-ruta-design.md`), sin base de datos.

- La horquilla: las cuatro clases lado a lado por nivel1, R5 y R6 debajo de
  la directa, pares `n/N` y `e/E`, **ningún `%`**.
- El error medido sale de `evaluar(cargar_prueba())` al ejecutarse: con otro
  clasificador las cifras cambian, así que no están escritas a mano.
- Una versión servida distinta de `VERSION` no imprime ni horquilla ni error.
- Sin error medible, `_main` sale con 2 antes de conectar: la horquilla
  nunca sale sin su error.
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


@pytest.fixture(scope="module")
def evaluaciones():
    return evaluar(cargar_prueba())


class TestElError:
    def test_por_estrato_con_n(self, evaluaciones):
        lineas = metricas._lineas_error(evaluaciones)
        estado = next(l for l in lineas if l.startswith("      ESTADO (54): "))
        assert "concesion_directa precisión 3/3 · exhaustividad 3/9" in estado
        todos = next(l for l in lineas if l.startswith("      TODOS (174): "))
        assert "concesion_directa precisión 29/29 · exhaustividad 29/43" in todos
        assert "      OTROS: 0 convocatorias en prueba, sin error medido" in lineas

    def test_la_directa_es_un_suelo_y_se_dice_estado(self, evaluaciones):
        ultima = metricas._lineas_error(evaluaciones)[-1]
        assert ultima.startswith("   concesion_directa es un suelo: precisión 29/29")
        assert "exhaustividad 29/43" in ultima
        assert ultima.endswith("en ESTADO, exhaustividad 3/9")

    def test_se_calcula_y_no_se_copia(self):
        nunca_directa = evaluar(
            cargar_prueba(), clasificar=lambda titulo: Clasificacion("sin_determinar", "ninguna")
        )
        ultima = metricas._lineas_error(nunca_directa)[-1]
        assert ultima.startswith("   concesion_directa NO es un suelo: precisión 0/0")
        assert "exhaustividad 0/43" in ultima


class TestLaHorquilla:
    def test_cuatro_rutas_r5_y_r6_aparte_y_ningun_porcentaje(self, evaluaciones):
        lineas = metricas._lineas_ruta([ESTADO], evaluaciones)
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

    def test_otra_version_ni_horquilla_ni_error(self, evaluaciones):
        assert metricas._lineas_ruta([_fila("ESTADO", version="regex-v0")], evaluaciones) == [
            f"   la vista sirve regex-v0 y el clasificador del código es {VERSION}:"
            " su error medido no es el de la vista, y la horquilla no se imprime sin él"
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
