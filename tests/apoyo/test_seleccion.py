"""Qué pruebas elige `seleccion` para un cambio, y de dónde saca el cambio.

`decidir` corre sobre un árbol pequeño en `tmp_path`, y una vez sobre el árbol real; `cambios`,
sobre un repositorio de git de usar y tirar. La lista de la suite entera se compara con la
frase de `pruebas.md` que la da a las personas."""

import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest

from tests.apoyo.dependencias import alcance, grafo
from tests.apoyo.seleccion import TODA_LA_SUITE, Seleccion, cambios, decidir, elegir, main, orden_de_pytest

RAIZ = Path(__file__).resolve().parents[2]

ARBOL = {
    "src/boe_agent/__init__.py": "",
    "src/boe_agent/red/__init__.py": "",
    "src/boe_agent/red/cliente.py": "",
    "src/boe_agent/web/__init__.py": "",
    "src/boe_agent/web/app.py": "from ..red import cliente\n",
    "src/boe_agent/web/plantillas/base.html": "",
    "tests/__init__.py": "",
    "tests/guardas/test_capas.py": "",
    "tests/apoyo/test_puntos_de_entrada.py": "",
    "tests/red/test_cliente.py": "from boe_agent.red import cliente\n",
    "tests/web/test_app.py": "from boe_agent.web import app\n",
    "tests/web/test_otra.py": "import boe_agent.web\n",
    "tests/web/test_importa_otra.py": "from tests.red.test_cliente import algo\n",
    "tests/dominio/test_nif.py": "",
    "tests/dominio/test_rutas.py": 'R = RAIZ / "src" / "boe_agent"\n',
    "tests/dominio/test_docs.py": 'R = RAIZ / "docs" / "pruebas.md"\n',
    "tests/bdd/test_flujo.py": "",
    "tests/dominio/test_migraciones.py": 'R = RAIZ / "migraciones"\n',
    "tests/dominio/test_mac.py": 'R = RAIZ / "despliegue" / "mac"\n',
    "tests/red/test_datos.py": 'PAQUETE = "boe_agent.datos"\n',
    "src/boe_agent/datos/__init__.py": "",
    "tests/bdd/features/flujo.feature": "",
    "docs/pruebas.md": "",
    "migraciones/0001_x.sql": "",
    "despliegue/mac/x.sh": "",
}

GUARDAS = ("tests/apoyo/test_puntos_de_entrada.py", "tests/guardas/test_capas.py")


@pytest.fixture
def g(tmp_path):
    for ruta, texto in ARBOL.items():
        (tmp_path / ruta).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / ruta).write_text(texto, encoding="utf-8")
    return grafo(tmp_path)


def elegidos(g, *cambiados: str) -> set[str]:
    seleccion = decidir(list(cambiados), g)
    assert seleccion.ficheros is not None, seleccion.motivo
    return set(seleccion.ficheros)


class TestTodaLaSuite:
    @pytest.mark.parametrize("cambiado", ["pyproject.toml", "uv.lock", "tests/fixtures/boe/a.xml"])
    def test_lo_que_el_grafo_no_ve_corre_todo(self, g, cambiado):
        seleccion = decidir(["docs/a.md", cambiado], g)
        assert seleccion.ficheros is None
        assert cambiado in seleccion.motivo

    @pytest.mark.parametrize("cambiado", ["docker-compose.yml", "scripts/otro.sh", "tests/raro.txt"])
    def test_un_fichero_de_zona_desconocida_corre_todo(self, g, cambiado):
        assert decidir([cambiado], g).ficheros is None


class TestAlgunosFicheros:
    @pytest.mark.parametrize("cambiado", ["AGENTS.md", "docs/superpowers/plans/x.md", ".github/workflows/c.yml",
                                          ".githooks/pre-commit", ".python-version", "LICENSE"])
    def test_la_prosa_y_lo_que_fija_comprobaciones_corren_las_guardas(self, g, cambiado):
        assert elegidos(g, cambiado) == set(GUARDAS)

    def test_sin_cambios_corren_las_guardas(self, g):
        assert elegidos(g) == set(GUARDAS)

    def test_un_modulo_elige_a_quien_lo_alcanza(self, g):
        assert elegidos(g, "src/boe_agent/red/cliente.py") == {
            *GUARDAS, "tests/red/test_cliente.py", "tests/web/test_app.py", "tests/dominio/test_rutas.py",
            "tests/web/test_importa_otra.py"}

    def test_un_fichero_de_pruebas_cambiado_se_elige(self, g):
        assert elegidos(g, "tests/dominio/test_nif.py") == {*GUARDAS, "tests/dominio/test_nif.py"}

    def test_un_fichero_de_pruebas_cambiado_elige_a_quien_lo_importa(self, g):
        assert "tests/web/test_importa_otra.py" in elegidos(g, "tests/red/test_cliente.py")

    def test_un_fichero_que_no_se_lee_corre_todo(self, g, tmp_path):
        (tmp_path / "src" / "boe_agent" / "roto.py").write_text("def (:\n")
        seleccion = elegir(tmp_path, ["src/boe_agent/roto.py"])
        assert seleccion.ficheros is None
        assert "src/boe_agent/roto.py" in seleccion.motivo

    def test_un_fichero_de_pruebas_borrado_no_se_elige(self, g):
        assert elegidos(g, "tests/dominio/test_viejo.py") == set(GUARDAS)

    def test_un_modulo_borrado_elige_a_quien_lo_importaba(self, g):
        assert "tests/red/test_cliente.py" in elegidos(g, "src/boe_agent/red/cliente.py")
        (g_sin := dict(g)).pop("src/boe_agent/red/cliente.py")
        assert "tests/red/test_cliente.py" in elegidos(g_sin, "src/boe_agent/red/cliente.py")

    def test_una_plantilla_elige_a_quien_importa_su_paquete(self, g):
        assert elegidos(g, "src/boe_agent/web/plantillas/base.html") == {
            *GUARDAS, "tests/web/test_app.py", "tests/web/test_otra.py", "tests/dominio/test_rutas.py"}

    def test_un_feature_elige_su_carpeta_de_pruebas(self, g):
        assert elegidos(g, "tests/bdd/features/flujo.feature") == {*GUARDAS, "tests/bdd/test_flujo.py"}

    def test_una_ruta_escrita_elige_a_quien_la_lee(self, g):
        assert elegidos(g, "docs/pruebas.md") == {*GUARDAS, "tests/dominio/test_docs.py"}

    def test_lo_demas_de_la_lista_de_pruebas_md_va_por_el_grafo(self, g):
        assert elegidos(g, "tests/conftest.py") == set(g) - {r for r in g if "test_" not in r}
        assert elegidos(g, "migraciones/0047_x.sql") == {*GUARDAS, "tests/dominio/test_migraciones.py"}
        assert elegidos(g, "src/boe_agent/datos/a.csv") == {
            *GUARDAS, "tests/red/test_datos.py", "tests/dominio/test_rutas.py"}
        assert elegidos(g, "despliegue/mac/x.sh") == {*GUARDAS, "tests/dominio/test_mac.py"}

    def test_despliegue_aws_recuerda_su_propia_suite(self, g):
        assert "despliegue/aws run pytest" in decidir(["despliegue/aws/infra.py"], g).motivo
        assert "despliegue/aws" not in decidir(["despliegue/mac/x.sh"], g).motivo

    def test_el_motivo_cuenta_los_elegidos(self, g):
        assert decidir(["tests/dominio/test_nif.py"], g).motivo == "3 de 13 ficheros de pruebas"


def test_en_el_arbol_real_un_cambio_elige_cada_prueba_que_lo_alcanza():
    """Cambiar un fichero que una prueba alcanza, o una ruta bajo un prefijo que alcanza, la
    elige, salvo que el cambio corra la suite entera."""
    g_real = grafo(RAIZ)
    quien_lo_alcanza: dict[str, set[str]] = defaultdict(set)
    for prueba in (r for r in g_real if Path(r).name.startswith("test_")):
        llega = alcance(g_real, prueba)
        for fichero in llega.ficheros.intersection(g_real):
            quien_lo_alcanza[fichero].add(prueba)
        for prefijo in llega.prefijos:
            quien_lo_alcanza[prefijo].add(prueba)
            if (RAIZ / prefijo).is_dir():
                quien_lo_alcanza[f"{prefijo}/nuevo"].add(prueba)
    perdidas = {}
    for cambiado, pruebas in quien_lo_alcanza.items():
        elegidas = decidir([cambiado], g_real).ficheros
        if elegidas is not None and pruebas - set(elegidas):
            perdidas[cambiado] = sorted(pruebas - set(elegidas))
    assert perdidas == {}


#: Lo que `pruebas.md` manda a la suite entera y la herramienta sigue por el grafo.
VISTO_POR_EL_GRAFO = {"tests/conftest.py", "tests/apoyo/", "migraciones/", "src/boe_agent/datos/", "despliegue/"}


def test_la_lista_de_la_suite_entera_sale_de_la_de_pruebas_md():
    """Si `pruebas.md` añade una entrada, esta prueba obliga a decidir en qué lado va."""
    texto = (RAIZ / "docs" / "superpowers" / "specs" / "pruebas.md").read_text(encoding="utf-8")
    [frase] = [f for f in re.split(r"(?<=\.)\s", " ".join(texto.split()))
               if "skips the ladder and runs the full suite" in f]
    assert set(re.findall(r"`([^`]+)`", frase)) == set(TODA_LA_SUITE) | VISTO_POR_EL_GRAFO


class TestOrden:
    def test_la_suite_entera_no_nombra_ficheros(self):
        assert orden_de_pytest(Seleccion(None, "x"), ["-n", "auto"])[3:] == ["-n", "auto"]

    def test_algunos_ficheros_van_antes_que_los_argumentos(self):
        orden = orden_de_pytest(Seleccion(("tests/a.py",), "x"), ["-q"])
        assert orden == [sys.executable, "-m", "pytest", "tests/a.py", "-q"]


def git(repo: Path, *argumentos: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *argumentos],
                   check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    for nombre in ("a", "b", "c", "e"):
        (tmp_path / nombre).write_text("1")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "rama")
    (tmp_path / "a").write_text("2")
    git(tmp_path, "commit", "-q", "-am", "a")
    git(tmp_path, "checkout", "-q", "main")
    (tmp_path / "solo_en_main").write_text("1")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "main avanza")
    git(tmp_path, "checkout", "-q", "rama")
    (tmp_path / "b").write_text("2")
    git(tmp_path, "add", "b")
    (tmp_path / "c").write_text("2")
    (tmp_path / "d").write_text("1")
    (tmp_path / "e").unlink()
    return tmp_path


class TestCambios:
    def test_junta_la_rama_el_indice_el_arbol_los_nuevos_y_los_borrados(self, repo):
        assert cambios(repo, "main") == ["a", "b", "c", "d", "e"]

    def test_una_base_que_no_existe_lanza(self, repo):
        with pytest.raises(ValueError, match="no_existe"):
            cambios(repo, "no_existe")


class TestLista:
    def test_escribe_los_elegidos_y_no_corre_nada(self, tmp_path, capsys):
        for ruta in ("tests/guardas/test_x.py", "tests/red/test_y.py", "tests/red/test_z.py"):
            (tmp_path / ruta).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / ruta).write_text("")
        git(tmp_path, "init", "-q", "-b", "main")
        git(tmp_path, "add", ".")
        git(tmp_path, "commit", "-q", "-m", "base")
        (tmp_path / "tests" / "red" / "test_y.py").write_text("x = 1\n")
        assert main(["main", "--lista", "--raiz", str(tmp_path)]) == 0
        salida = capsys.readouterr()
        assert salida.out.split() == ["tests/guardas/test_x.py", "tests/red/test_y.py"]
        assert "2 de 3" in salida.err

    def test_la_suite_entera_se_escribe_como_tests(self, repo, capsys):
        assert main(["main", "--lista", "--raiz", str(repo)]) == 0
        salida = capsys.readouterr()
        assert salida.out.split() == ["tests"]
        assert "toda la suite" in salida.err
