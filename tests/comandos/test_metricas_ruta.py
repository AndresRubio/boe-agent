"""El bloque de la ruta de `comandos/metricas.py` (unidad P5b, criterio P5b-C7
del diseño `2026-09-25-unidad-p5b-ruta-design.md`), sin base de datos.

- La horquilla: las cuatro clases lado a lado por nivel1, R5 y R6 debajo de
  la directa, pares `n/N` y `e/E`, **ningún `%`**.
- El error medido sale de `evaluar(cargar_prueba())` (enero) y de
  `evaluar(cargar_prueba_febrero())` (febrero, P5c) al ejecutarse: con otro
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
- P5c: un bloque de error por mes, enero y luego febrero, cada uno con su mes
  en la cabecera, su etiquetador y su propia línea del suelo; nunca una cifra
  que sume los dos meses; un febrero roto sale con 2 antes de conectar.
"""

from decimal import Decimal

import pytest

from boe_agent.comandos import metricas
from boe_agent.dominio.clasificador_ruta import VERSION, Clasificacion, evaluar
from boe_agent.dominio.ruta_concesion import cargar_prueba, cargar_prueba_febrero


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


@pytest.fixture(scope="module")
def enero(evaluaciones, etiquetadores):
    return metricas.Medida("enero de 2025", evaluaciones, etiquetadores)


@pytest.fixture(scope="module")
def febrero():
    prueba = cargar_prueba_febrero()
    return metricas.Medida("febrero de 2025", evaluar(prueba), metricas._etiquetadores(prueba))


class TestElError:
    def test_por_estrato_con_n_y_el_nombre_de_la_horquilla(self, enero):
        lineas = metricas._lineas_error(enero)
        estado = next(l for l in lineas if l.startswith("      ESTADO (54): "))
        assert "directa (título) precisión 3/3 · exhaustividad 3/9" in estado
        todos = next(l for l in lineas if l.startswith("      TODOS (174): "))
        assert "directa (título) precisión 29/29 · exhaustividad 29/43" in todos
        assert "      OTROS: 0 convocatorias en prueba, sin error medido" in lineas
        assert not any("concesion_directa" in l for l in lineas)

    def test_la_directa_es_un_suelo_medido_en_prueba_y_se_dice_estado(self, enero):
        ultima = metricas._lineas_error(enero)[-1]
        assert ultima == (
            "   directa (título) es un suelo para ESTADO, AUTONOMICA y LOCAL: precisión 29/29"
            " (en prueba, todo lo que marcó como directa lo era) y exhaustividad 29/43"
            " (en prueba se le escaparon las demás); en ESTADO, exhaustividad 3/9"
        )

    def test_los_estratos_del_suelo_salen_de_las_evaluaciones(self, enero):
        sin_local = tuple(
            e._replace(filas=0) if e.estrato == "LOCAL" else e for e in enero.evaluaciones
        )
        ultima = metricas._lineas_error(enero._replace(evaluaciones=sin_local))[-1]
        assert ultima.startswith("   directa (título) es un suelo para ESTADO y AUTONOMICA: ")
        todos_medidos = tuple(e for e in enero.evaluaciones if e.estrato != "OTROS")
        ultima = metricas._lineas_error(enero._replace(evaluaciones=todos_medidos))[-1]
        assert ultima.startswith("   directa (título) es un suelo: precisión 29/29")

    def test_se_calcula_y_no_se_copia(self, enero):
        nunca_directa = evaluar(
            cargar_prueba(), clasificar=lambda titulo: Clasificacion("sin_determinar", "ninguna")
        )
        ultima = metricas._lineas_error(enero._replace(evaluaciones=nunca_directa))[-1]
        assert ultima.startswith(
            "   directa (título) NO es un suelo para ESTADO, AUTONOMICA y LOCAL: precisión 0/0"
        )
        assert "exhaustividad 0/43" in ultima


class TestQuienEtiqueto:
    """Quién etiquetó sale de las filas de prueba, no de una constante; si
    todos son `claude-*`, se dice que es un modelo y que ninguna persona las
    revisó (el dueño declinó la revisión, PROGRESS §35); si sólo alguno,
    que en parte es un modelo.

    El mes viaja en `Medida.mes`: el fichero de prueba no trae la fecha de
    las concesiones (sólo `fecha_etiqueta`, el día en que se etiquetó), así
    que `_main` lo escribe al lado del fichero que carga."""

    def test_el_fichero_empaquetado_lo_etiqueto_un_modelo(self, enero):
        assert enero.etiquetadores == ("claude-opus-5-5",)
        assert metricas._lineas_error(enero)[0] == (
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

    def test_una_persona_entre_los_etiquetadores_deja_en_parte_un_modelo(self, enero):
        # Revisión final: una mezcla no borra la advertencia; parte de las
        # etiquetas siguen siendo de un modelo que ninguna persona revisó.
        mezcla = enero._replace(etiquetadores=("ana.perez", "claude-opus-5-5"))
        cabecera = metricas._lineas_error(mezcla)[0]
        assert (
            "(174 convocatorias de enero de 2025 etiquetadas por ana.perez, claude-opus-5-5,"
            " en parte un modelo, sin revisar por una persona; no es la población de arriba):"
        ) in cabecera

    def test_sin_claude_solo_los_valores(self, enero):
        cabecera = metricas._lineas_error(enero._replace(etiquetadores=("ana.perez",)))[0]
        assert cabecera.endswith("etiquetadas por ana.perez; no es la población de arriba):")


class TestLaHorquilla:
    def test_cuatro_rutas_r5_y_r6_aparte_y_ningun_porcentaje(self, enero, febrero):
        lineas = metricas._lineas_ruta([ESTADO], (enero, febrero))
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

    def test_otra_version_ni_horquilla_ni_error(self, enero, febrero):
        filas = [_fila("ESTADO", version="regex-v0")]
        assert metricas._lineas_ruta(filas, (enero, febrero)) == [
            f"   la vista sirve regex-v0 y el clasificador del código es {VERSION}:"
            " su error medido no es el de la vista, y la horquilla no se imprime sin él"
        ]

    def test_una_version_nueva_no_hereda_el_error_de_regex_v1(self, monkeypatch, enero, febrero):
        # DP5-5/DP5-9: el conjunto de prueba empaquetado es la medida de
        # regex-v1; una versión nueva, aunque la vista la sirva, no la reclama,
        # y sin error no hay horquilla.
        monkeypatch.setattr(metricas, "VERSION", "regex-v2")
        filas = [_fila("ESTADO", version="regex-v2")]
        assert metricas._lineas_ruta(filas, (enero, febrero)) == [
            "   el clasificador del código es regex-v2 y el conjunto de prueba empaquetado"
            " mide regex-v1: una versión nueva no hereda ese error (su prueba es la de"
            " otros meses), y la horquilla no se imprime sin él"
        ]

    def test_la_ruta_ya_no_es_no_computable(self):
        assert not any("ruta de concesión" in l for l in metricas.NO_COMPUTABLES)


class TestUnBloquePorMes:
    """P5c: el error de cada mes sale en su propio bloque, enero y luego
    febrero, y nunca se suman; cada bloque decide su línea del suelo."""

    def test_dos_bloques_enero_primero_cada_uno_con_su_mes_y_su_etiquetador(self, enero, febrero):
        lineas = metricas._lineas_ruta([ESTADO], (enero, febrero))
        cabeceras = [l for l in lineas if l.startswith(f"   error medido de {VERSION}")]
        assert cabeceras == [
            f"   error medido de {VERSION} en el conjunto de prueba (174 convocatorias de enero"
            " de 2025 etiquetadas por claude-opus-5-5, un modelo, sin revisar por una persona;"
            " no es la población de arriba):",
            f"   error medido de {VERSION} en el conjunto de prueba (197 convocatorias de febrero"
            " de 2025 etiquetadas por claude-opus-5-5, un modelo, sin revisar por una persona;"
            " no es la población de arriba):",
        ]
        assert lineas.index(cabeceras[0]) < lineas.index(cabeceras[1])
        # Cada bloque es el que `_lineas_error` da de su medida, seguido, sin nada en medio.
        i = lineas.index(cabeceras[0])
        assert lineas[i:] == metricas._lineas_error(enero) + metricas._lineas_error(febrero)

    def test_las_cifras_de_febrero_salen_de_febrero(self, febrero):
        lineas = metricas._lineas_error(febrero)
        estado = next(l for l in lineas if l.startswith("      ESTADO (60): "))
        assert "directa (título) precisión 10/10 · exhaustividad 10/13" in estado
        todos = next(l for l in lineas if l.startswith("      TODOS (197): "))
        assert "directa (título) precisión 53/53 · exhaustividad 53/76" in todos
        assert next(l for l in lineas if l.startswith("      OTROS (17): "))

    def test_ninguna_linea_suma_los_dos_meses(self, enero, febrero):
        lineas = metricas._lineas_ruta([ESTADO], (enero, febrero))
        todos = [l for l in lineas if l.startswith("      TODOS (")]
        assert [l.split(":")[0] for l in todos] == ["      TODOS (174)", "      TODOS (197)"]
        # Ni la n conjunta (174 + 197), ni el par conjunto (29 + 53 = 82, 43 + 76 = 119).
        texto = "\n".join(lineas)
        assert "371" not in texto
        assert "82/82" not in texto and "82/119" not in texto
        assert sum(l.count("TODOS") for l in lineas) == 2

    @staticmethod
    def _con_directa_3_de_4(medida):
        todos = medida.evaluaciones[-1]
        assert todos.estrato == "TODOS"
        directa = todos.precision["concesion_directa"]._replace(numerador=3, denominador=4)
        bajo = todos._replace(precision={**todos.precision, "concesion_directa": directa})
        return medida._replace(evaluaciones=(*medida.evaluaciones[:-1], bajo))

    def test_cada_bloque_decide_su_linea_del_suelo(self, enero, febrero):
        # Con los datos reales la directa es n/n en los dos meses: el test
        # construye una medida con precisión 3/4 en la directa y comprueba que
        # sólo su bloque dice NO.
        malo = self._con_directa_3_de_4(febrero)
        suelos = [
            l for l in metricas._lineas_ruta([ESTADO], (enero, malo))
            if l.startswith("   directa (título) ")
        ]
        assert len(suelos) == 2
        assert suelos[0].startswith(
            "   directa (título) es un suelo para ESTADO, AUTONOMICA y LOCAL: precisión 29/29"
        )
        assert suelos[1] == (
            "   directa (título) NO es un suelo: precisión 3/4 y exhaustividad 53/76;"
            " en ESTADO, exhaustividad 10/13"
        )
        # Y al revés: el bloque de febrero no lo arrastra el de enero.
        malo = self._con_directa_3_de_4(enero)
        suelos = [
            l for l in metricas._lineas_ruta([ESTADO], (malo, febrero))
            if l.startswith("   directa (título) ")
        ]
        assert suelos[0].startswith(
            "   directa (título) NO es un suelo para ESTADO, AUTONOMICA y LOCAL: precisión 3/4"
        )
        assert suelos[1].startswith("   directa (título) es un suelo: precisión 53/53")

    def test_el_ambito_del_suelo_es_de_cada_mes(self, enero, febrero):
        # Enero no tiene OTROS y febrero sí: el "para ..." es sólo de enero.
        suelos = [
            l
            for l in metricas._lineas_ruta([ESTADO], (enero, febrero))
            if l.startswith("   directa (título) ")
        ]
        assert " para ESTADO, AUTONOMICA y LOCAL:" in suelos[0]
        assert " para " not in suelos[1]

    def test_la_guarda_de_version_no_imprime_ningun_bloque(self, monkeypatch, enero, febrero):
        monkeypatch.setattr(metricas, "VERSION", "regex-v2")
        lineas = metricas._lineas_ruta([_fila("ESTADO", version="regex-v2")], (enero, febrero))
        assert len(lineas) == 1
        lineas = metricas._lineas_ruta([_fila("ESTADO", version="regex-v0")], (enero, febrero))
        assert len(lineas) == 1


class TestSinErrorNoHayInforme:
    def test_un_fichero_de_enero_roto_sale_con_2_antes_de_conectar(self, monkeypatch, capsys):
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
        assert (
            f"no se puede medir el error de {VERSION} en ruta_concesion_prueba.csv:"
            " fichero roto adrede"
        ) in captura.err

    @pytest.mark.parametrize("error", [
        ValueError("febrero roto adrede"),
        FileNotFoundError("febrero ausente adrede"),
    ])
    def test_un_fichero_de_febrero_roto_sale_con_2_antes_de_conectar(
        self, monkeypatch, capsys, error
    ):
        def _roto():
            raise error

        def _no_conectes():
            raise AssertionError("metricas no debe conectar sin el error de febrero")

        monkeypatch.setattr(metricas, "cargar_prueba_febrero", _roto)
        monkeypatch.setattr(metricas, "conectar", _no_conectes)
        with pytest.raises(SystemExit) as info:
            metricas._main()
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        assert (
            f"no se puede medir el error de {VERSION} en ruta_concesion_prueba_febrero.csv:"
            f" {error}"
        ) in captura.err
