"""Tests de `boe_agent.dominio.ruta_concesion`: el cargador de etiquetas de P4.

Puros, sin marcas -- no abren conexión ni tocan la red. Los CSV de prueba
se escriben en `tmp_path`; el CSV empaquetado se comprueba sólo si existe.
"""

from __future__ import annotations

from datetime import date
from importlib import resources
from pathlib import Path

import pytest

from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.dominio.ruta_concesion import (
    CLASES,
    MINIMO_POR_ESTRATO,
    NIVELES,
    ConjuntoSinEtiquetar,
    Etiqueta,
    Par,
    balance,
    cargar_etiquetas,
    cargar_prueba,
    cargar_prueba_febrero,
    conjunto_evaluable,
)

CABECERA = "id_convocatoria,nivel1,convocatoria,ruta_concesion,etiquetador,fecha_etiqueta,nota"


def _csv(tmp_path: Path, filas: list[str], nombre: str = "e.csv") -> Path:
    ruta = tmp_path / nombre
    ruta.write_text("\n".join([CABECERA, *filas]) + "\n", encoding="utf-8")
    return ruta


def _filas(nivel: str, total: int, etiquetadas: int, base: int) -> list[str]:
    salida = []
    for i in range(total):
        if i < etiquetadas:
            salida.append(f"{base + i},{nivel},Ayudas {base + i},convenio,owner,2026-09-24,")
        else:
            salida.append(f"{base + i},{nivel},Ayudas {base + i},,,,")
    return salida


class TestElCodominioSeEscribeUnaVez:
    def test_las_cuatro_clases(self):
        assert CLASES == frozenset(
            {"concurrencia_competitiva", "concesion_directa", "convenio", "sin_determinar"}
        )

    def test_los_cuatro_niveles(self):
        assert NIVELES == frozenset({"ESTADO", "AUTONOMICA", "LOCAL", "OTROS"})

    def test_el_minimo_es_30(self):
        assert MINIMO_POR_ESTRATO == 30

    def test_conjunto_sin_etiquetar_es_error_de_ingesta(self):
        assert issubclass(ConjuntoSinEtiquetar, ErrorIngesta)


class TestElCargador:
    def test_fila_sin_etiquetar_valida(self, tmp_path):
        ruta = _csv(tmp_path, ["7,ESTADO,Ayudas a la pesca,,,,"])
        assert cargar_etiquetas(ruta=ruta) == (
            Etiqueta(7, "ESTADO", "Ayudas a la pesca", None, None, None, ""),
        )

    def test_fila_etiquetada_valida(self, tmp_path):
        ruta = _csv(tmp_path, ['8,LOCAL,"Becas, 2025",convenio,owner,2026-09-24,vista a mano'])
        assert cargar_etiquetas(ruta=ruta) == (
            Etiqueta(8, "LOCAL", "Becas, 2025", "convenio", "owner", date(2026, 9, 24), "vista a mano"),
        )

    def test_titulo_con_salto_de_linea_dentro_de_comillas_se_conserva(self, tmp_path):
        # IMPORTANT 1: `splitlines()` sobre el texto entero parte un campo
        # entrecomillado que lleva un salto de línea, glueando el título con
        # la fila siguiente. El título debe llegar íntegro, con su "\n".
        ruta = tmp_path / "salto.csv"
        ruta.write_text(
            CABECERA + "\n" + '9,ESTADO,"Ayudas a\nentidades",,,,\n',
            encoding="utf-8",
        )
        assert cargar_etiquetas(ruta=ruta) == (
            Etiqueta(9, "ESTADO", "Ayudas a\nentidades", None, None, None, ""),
        )

    @pytest.mark.parametrize(
        "filas",
        [
            pytest.param(["1,ESTADO,A,,,,", "1,LOCAL,B,,,,"], id="id-repetido"),
            pytest.param(["x1,ESTADO,A,,,,"], id="id-no-entero"),
            pytest.param(["1,PROVINCIAL,A,,,,"], id="nivel-fuera"),
            pytest.param(["1,ESTADO,A,subvencion,owner,2026-09-24,"], id="clase-fuera"),
            pytest.param(["1,ESTADO,A,convenio,,2026-09-24,"], id="etiqueta-sin-etiquetador"),
            pytest.param(["1,ESTADO,A,convenio,owner,,"], id="etiqueta-sin-fecha"),
            pytest.param(["1,ESTADO,A,,owner,,"], id="etiquetador-sin-etiqueta"),
            pytest.param(["1,ESTADO,A,,,2026-09-24,"], id="fecha-sin-etiqueta"),
            pytest.param(["1,ESTADO,A,convenio,owner,24/09/2026,"], id="fecha-no-iso"),
            pytest.param(["1,ESTADO,A,convenio,owner,2026-9-24,"], id="fecha-sin-ceros"),
            pytest.param(["1,ESTADO,,,,,"], id="convocatoria-vacia"),
        ],
    )
    def test_rechaza(self, tmp_path, filas):
        with pytest.raises(ValueError):
            cargar_etiquetas(ruta=_csv(tmp_path, filas))

    def test_cacheado_por_ruta(self, tmp_path):
        ruta = _csv(tmp_path, ["7,ESTADO,A,,,,"])
        assert cargar_etiquetas(ruta=ruta) is cargar_etiquetas(ruta=ruta)
        assert isinstance(cargar_etiquetas(ruta=ruta), tuple)


class TestCargarPrueba:
    def test_valida_igual_que_el_de_desarrollo(self, tmp_path):
        ruta = _csv(tmp_path, ["1,ESTADO,Ayudas 1,convenio,owner,2026-09-24,"])
        assert cargar_prueba(ruta=ruta)[0].ruta_concesion == "convenio"

    def test_el_error_nombra_el_fichero_de_prueba(self, tmp_path, monkeypatch):
        from boe_agent.dominio import ruta_concesion as rc

        monkeypatch.setattr(rc, "_leer", lambda ruta, nombre: "id_convocatoria,nivel1,convocatoria,ruta_concesion,etiquetador,fecha_etiqueta,nota\nx,ESTADO,A,,,,\n")
        rc.cargar_prueba.cache_clear()
        with pytest.raises(ValueError, match="ruta_concesion_prueba.csv"):
            rc.cargar_prueba()
        rc.cargar_prueba.cache_clear()

    def test_el_de_desarrollo_sigue_nombrando_el_suyo(self, tmp_path):
        ruta = _csv(tmp_path, ["x,ESTADO,A,,,,"])
        with pytest.raises(ValueError, match="ruta_concesion_etiquetas.csv"):
            cargar_etiquetas(ruta=ruta)


class TestCargarPruebaFebrero:
    def test_carga_dos_filas_sin_etiquetar(self, tmp_path):
        ruta = _csv(tmp_path, ["1,ESTADO,Ayudas 1,,,,", "2,LOCAL,Ayudas 2,,,,"])
        etiquetas = cargar_prueba_febrero(ruta=ruta)
        assert [e.id_convocatoria for e in etiquetas] == [1, 2]
        assert all(e.ruta_concesion is None for e in etiquetas)
        assert isinstance(etiquetas, tuple)

    def test_valida_igual_que_los_otros_cargadores(self, tmp_path):
        ruta = _csv(tmp_path, ["1,ESTADO,Ayudas 1,convenio,claude-opus-5-5,2026-09-28,"])
        assert cargar_prueba_febrero(ruta=ruta)[0].ruta_concesion == "convenio"

    def test_rechaza_un_nivel1_fuera_de_niveles(self, tmp_path):
        ruta = _csv(tmp_path, ["1,MUNICIPAL,Ayudas 1,,,,"])
        with pytest.raises(ValueError, match="nivel1"):
            cargar_prueba_febrero(ruta=ruta)

    def test_el_error_nombra_el_fichero_de_febrero(self, monkeypatch):
        from boe_agent.dominio import ruta_concesion as rc

        monkeypatch.setattr(rc, "_leer", lambda ruta, nombre: CABECERA + "\nx,ESTADO,A,,,,\n")
        rc.cargar_prueba_febrero.cache_clear()
        try:
            with pytest.raises(ValueError, match="ruta_concesion_prueba_febrero.csv"):
                rc.cargar_prueba_febrero()
        finally:
            rc.cargar_prueba_febrero.cache_clear()

    def test_el_nombre_del_fichero_empaquetado(self):
        from boe_agent.dominio import ruta_concesion as rc

        assert rc._NOMBRE_PRUEBA_FEBRERO == "ruta_concesion_prueba_febrero.csv"


class TestBalance:
    def test_pares_por_estrato_con_poblacion(self, tmp_path):
        ruta = _csv(tmp_path, _filas("ESTADO", 40, 35, 1000) + _filas("LOCAL", 3, 1, 2000))
        b = balance(cargar_etiquetas(ruta=ruta))
        assert list(b) == ["ESTADO", "AUTONOMICA", "LOCAL", "OTROS"]
        assert b["ESTADO"] == Par(35, 40, "convocatorias muestreadas de ESTADO")
        assert b["AUTONOMICA"] == Par(
            0, 0, "convocatorias muestreadas de AUTONOMICA (exento: n < 30 filas)"
        )
        assert b["LOCAL"] == Par(1, 3, "convocatorias muestreadas de LOCAL (exento: n < 30 filas)")
        for par in b.values():
            assert isinstance(par, Par)
            assert not isinstance(par.numerador, float)
            assert not isinstance(par.denominador, float)

    def test_porcentaje_none_sobre_cero(self):
        assert Par(0, 0, "x").porcentaje is None
        assert Par(1, 4, "x").porcentaje == 25.0


class TestConjuntoEvaluable:
    def test_cinco_por_estrato_nombra_los_cortos(self, tmp_path):
        filas = []
        for n, nivel in enumerate(["ESTADO", "AUTONOMICA", "LOCAL"]):
            filas += _filas(nivel, 60, 5, 1000 * (n + 1))
        filas += _filas("OTROS", 20, 5, 9000)
        with pytest.raises(ConjuntoSinEtiquetar) as exc:
            conjunto_evaluable(cargar_etiquetas(ruta=_csv(tmp_path, filas)))
        msg = str(exc.value)
        for nivel in ("ESTADO", "AUTONOMICA", "LOCAL"):
            assert nivel in msg
        assert "OTROS" in msg and "exento" in msg

    def test_treinta_por_estrato_y_otros_entero_devuelve_las_etiquetadas(self, tmp_path):
        filas = []
        for n, nivel in enumerate(["ESTADO", "AUTONOMICA", "LOCAL"]):
            filas += _filas(nivel, 60, 30, 1000 * (n + 1))
        filas += _filas("OTROS", 20, 20, 9000)
        etiquetas = cargar_etiquetas(ruta=_csv(tmp_path, filas))
        evaluable = conjunto_evaluable(etiquetas)
        assert isinstance(evaluable, tuple)
        assert len(evaluable) == 110
        assert evaluable == tuple(e for e in etiquetas if e.ruta_concesion is not None)

    def test_otros_sin_etiquetas_esta_exento(self, tmp_path):
        filas = []
        for n, nivel in enumerate(["ESTADO", "AUTONOMICA", "LOCAL"]):
            filas += _filas(nivel, 60, 30, 1000 * (n + 1))
        filas += _filas("OTROS", 20, 0, 9000)
        evaluable = conjunto_evaluable(cargar_etiquetas(ruta=_csv(tmp_path, filas)))
        assert len(evaluable) == 90
        assert all(e.nivel1 != "OTROS" for e in evaluable)


_EMPAQUETADO = resources.files("boe_agent.datos").joinpath("ruta_concesion_etiquetas.csv")


class TestElFicheroEmpaquetado:
    # Sin `skipif`: si el CSV empaquetado desaparece, la suite tiene que
    # ponerse en rojo, no en verde por omisión.
    def test_el_csv_empaquetado_existe(self):
        assert _EMPAQUETADO.is_file(), _EMPAQUETADO

    def test_200_filas_todas_etiquetadas_y_evaluable(self):
        """Etiquetado el 2026-09-24 por Claude, por encargo del dueño, con la guía
        `docs/superpowers/specs/2026-09-24-p4-guia-de-etiquetado.md`."""
        etiquetas = cargar_etiquetas()
        assert len(etiquetas) == 200
        assert all(e.ruta_concesion is not None for e in etiquetas)
        b = balance(etiquetas)
        assert [(p.numerador, p.denominador) for p in b.values()] == [
            (60, 60), (60, 60), (60, 60), (20, 20)
        ]
        assert len(conjunto_evaluable(etiquetas)) == 200

    @pytest.mark.parametrize("cargar", [cargar_etiquetas, cargar_prueba], ids=["desarrollo", "prueba"])
    def test_el_etiquetador_dice_que_es_un_modelo(self, cargar):
        # Que nadie confunda estas etiquetas con las de una persona (guía §0).
        assert {e.etiquetador for e in cargar()} == {"claude-opus-5-5"}

    @pytest.mark.parametrize("cargar", [cargar_etiquetas, cargar_prueba], ids=["desarrollo", "prueba"])
    def test_cada_etiqueta_es_la_de_la_regla_que_cita_su_nota(self, cargar):
        # Guía §1: la `nota` empieza por `R<n> · <confianza> · `, y la regla
        # decide la clase. Una etiqueta cambiada a mano sin cambiar su regla
        # (o al revés) pone esto en rojo.
        clase_de_regla = {
            "R1": "convenio", "R1+D": "convenio",
            "R2": "concesion_directa", "R5": "concesion_directa", "R6": "concesion_directa",
            "R3": "concurrencia_competitiva", "R4": "concurrencia_competitiva",
            "R7": "concurrencia_competitiva",
            "R8": "sin_determinar",
        }
        assert set(clase_de_regla.values()) == CLASES
        for e in cargar():
            regla, confianza, motivo = e.nota.split(" · ", 2)
            assert clase_de_regla[regla] == e.ruta_concesion, e.id_convocatoria
            assert confianza in {"alta", "media", "baja"}, e.id_convocatoria
            assert motivo.strip(), e.id_convocatoria

    def test_la_prueba_empaquetada_esta_etiquetada_y_es_evaluable(self):
        etiquetas = cargar_prueba()
        assert len(etiquetas) == 174
        assert all(e.ruta_concesion is not None for e in etiquetas)
        assert [(p.numerador, p.denominador) for p in balance(etiquetas).values()] == [
            (54, 54), (60, 60), (60, 60), (0, 0)
        ]
        assert len(conjunto_evaluable(etiquetas)) == 174
