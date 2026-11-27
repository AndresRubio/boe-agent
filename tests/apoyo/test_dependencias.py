"""Las aristas que `dependencias` saca de un fichero y el alcance que sigue con ellas.

Cada prueba escribe un árbol pequeño en `tmp_path` o pasa el código como texto, así que
ninguna depende de cómo esté hoy el repositorio."""

from pathlib import Path

from tests.apoyo.dependencias import Aristas, alcance, aristas, grafo

RAICES = frozenset({"src", "docs", "tests", "AGENTS.md"})


def de(codigo: str, ruta: str = "tests/x/test_a.py") -> Aristas:
    return aristas(ruta, codigo, RAICES)


class TestImports:
    def test_un_import_llega_al_modulo_y_a_sus_paquetes(self):
        ficheros = de("from boe_agent.red.cliente import Cliente\n").ficheros
        assert {"src/boe_agent/red/cliente.py", "src/boe_agent/red/__init__.py",
                "src/boe_agent/__init__.py"} <= ficheros

    def test_un_import_dentro_de_una_funcion_cuenta(self):
        assert "src/boe_agent/web/app.py" in de("def f():\n    import boe_agent.web.app\n").ficheros

    def test_un_import_relativo_se_resuelve_contra_el_paquete(self):
        ficheros = de("from ..db import ficha\n", "src/boe_agent/web/app.py").ficheros
        assert "src/boe_agent/db/ficha.py" in ficheros

    def test_un_import_de_tests_llega_al_fichero_de_tests(self):
        assert "tests/apoyo/trozos.py" in de("from tests.apoyo.trozos import pertenece\n").ficheros

    def test_la_estandar_y_las_de_terceros_no_dan_aristas(self):
        assert de("import os\nimport pytest\nfrom psycopg import sql\n").ficheros == de("").ficheros

    def test_un_fichero_llega_a_los_init_de_sus_carpetas(self):
        assert {"tests/x/__init__.py", "tests/__init__.py"} <= de("").ficheros


class TestNombresEnCadenas:
    def test_una_orden_python_m_llega_al_comando(self):
        codigo = 'ORDEN = ["python", "-m", "boe_agent.comandos.web"]\n'
        assert "src/boe_agent/comandos/web.py" in de(codigo).ficheros

    def test_un_destino_de_monkeypatch_llega_a_su_modulo(self):
        codigo = 'def test(m):\n    m.setattr("boe_agent.red.cliente.time.sleep", None)\n'
        assert "src/boe_agent/red/cliente.py" in de(codigo).ficheros

    def test_un_nombre_dentro_de_una_frase_cuenta(self):
        assert "src/boe_agent/comandos/web.py" in de('X = "uv run python -m boe_agent.comandos.web"\n').ficheros

    def test_una_docstring_no_da_aristas(self):
        codigo = '"""Lee boe_agent.db.ficha."""\n\ndef f():\n    """Y boe_agent.db.lectura."""\n'
        assert de(codigo).ficheros == de("").ficheros


class TestRutasEnCadenas:
    def test_una_cadena_de_barras_se_une(self):
        codigo = 'R = RAIZ / "src" / "boe_agent" / "dominio" / "nif.py"\n'
        assert de(codigo).prefijos == {"src/boe_agent/dominio/nif.py"}

    def test_una_cadena_con_barras_dentro_cuenta(self):
        assert de('R = RAIZ / "docs/superpowers/specs/pruebas.md"\n').prefijos == {"docs/superpowers/specs/pruebas.md"}

    def test_una_cadena_suelta_con_barras_cuenta(self):
        assert de('R = Path("docs/a.md")\n').prefijos == {"docs/a.md"}

    def test_una_variable_corta_la_cadena(self):
        assert de('R = RAIZ / "src" / nombre / "x.py"\n').prefijos == {"src"}

    def test_un_fichero_de_la_raiz_cuenta(self):
        assert de('R = RAIZ / "AGENTS.md"\n').prefijos == {"AGENTS.md"}

    def test_lo_que_no_empieza_en_la_raiz_no_cuenta(self):
        assert de('R = AQUI / "plantillas" / "a.html"\nS = "a/b"\n').prefijos == set()

    def test_un_patron_se_corta_en_su_primer_comodin(self):
        assert de('R = RAIZ / "docs" / "boe" / "*.xml"\nS = "docs/a?/b"\n').prefijos == {"docs/boe", "docs"}

    def test_una_docstring_con_rutas_no_cuenta(self):
        assert de('"""Lee docs/a.md."""\n').prefijos == set()


def escribir(raiz: Path, ficheros: dict[str, str]) -> None:
    for ruta, codigo in ficheros.items():
        (raiz / ruta).parent.mkdir(parents=True, exist_ok=True)
        (raiz / ruta).write_text(codigo, encoding="utf-8")


class TestAlcance:
    def test_el_alcance_sigue_los_imports_de_los_ayudantes(self, tmp_path):
        escribir(tmp_path, {
            "tests/web/test_a.py": "from tests.web.ayuda import x\n",
            "tests/web/ayuda.py": "from boe_agent.web import app\n",
            "src/boe_agent/web/app.py": "from ..db import ficha\n",
            "src/boe_agent/db/ficha.py": "",
        })
        assert "src/boe_agent/db/ficha.py" in alcance(grafo(tmp_path), "tests/web/test_a.py").ficheros

    def test_un_conftest_cuenta_para_las_pruebas_de_su_carpeta_y_las_de_debajo(self, tmp_path):
        escribir(tmp_path, {
            "tests/web/conftest.py": "import boe_agent.db.conexion\n",
            "tests/web/sub/test_a.py": "",
            "tests/red/test_b.py": "",
        })
        g = grafo(tmp_path)
        assert "src/boe_agent/db/conexion.py" in alcance(g, "tests/web/sub/test_a.py").ficheros
        assert "src/boe_agent/db/conexion.py" not in alcance(g, "tests/red/test_b.py").ficheros

    def test_los_prefijos_de_un_ayudante_llegan_a_la_prueba(self, tmp_path):
        escribir(tmp_path, {
            "tests/x/test_a.py": "import tests.x.ayuda\n",
            "tests/x/ayuda.py": 'R = RAIZ / "docs" / "a.md"\n',
            "docs/a.md": "",
        })
        assert alcance(grafo(tmp_path), "tests/x/test_a.py").prefijos == {"docs/a.md"}

    def test_un_ciclo_de_imports_termina(self, tmp_path):
        escribir(tmp_path, {
            "tests/x/test_a.py": "import boe_agent.a\n",
            "src/boe_agent/a.py": "import boe_agent.b\n",
            "src/boe_agent/b.py": "import boe_agent.a\n",
        })
        assert "src/boe_agent/b.py" in alcance(grafo(tmp_path), "tests/x/test_a.py").ficheros

    def test_el_grafo_toma_las_raices_del_repositorio(self, tmp_path):
        escribir(tmp_path, {"tests/x/test_a.py": 'R = RAIZ / "LEEME.txt"\n', "LEEME.txt": ""})
        assert alcance(grafo(tmp_path), "tests/x/test_a.py").prefijos == {"LEEME.txt"}
