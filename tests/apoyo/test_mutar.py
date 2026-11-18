"""El ayudante de mutación (`tests.apoyo.mutar`): atrapa, sobrevive o no prueba
nada, y deja el fichero como estaba. Cada prueba monta un proyecto diminuto en
`tmp_path` y corre el pytest de verdad; sin base ni red."""

import os
from pathlib import Path
import py_compile
import subprocess
import sys

import pytest

from tests.apoyo import mutar as modulo_mutar
from tests.apoyo.mutar import mutar

SUMA = """\
def suma(a, b):
    return a + b


def suma3(a, b, c):
    return a + b + c


def doble(a):
    return a * 2
"""

PRUEBAS = """\
from suma import suma, suma3


def test_dos_mas_uno():
    assert suma(1, 2) == 3


def test_uno_mas_dos_mas_tres():
    assert suma3(1, 2, 3) == 6
"""


def proyecto(tmp_path: Path) -> Path:
    """Un módulo `suma.py` y su `test_suma.py`; devuelve el módulo."""
    (tmp_path / "test_suma.py").write_text(PRUEBAS)
    modulo = tmp_path / "suma.py"
    modulo.write_text(SUMA)
    return modulo


def pytest_de(tmp_path: Path, *extra: str) -> list[str]:
    """Los argumentos del pytest interno: sin caché y con la raíz en `tmp_path`,
    para que no lea la configuración ni el conftest del repo."""
    return ["-p", "no:cacheprovider", "--rootdir", str(tmp_path), "-q", *extra, "test_suma.py"]


def test_una_mutacion_que_rompe_una_prueba_queda_atrapada(tmp_path):
    modulo = proyecto(tmp_path)
    resultado = mutar(
        modulo, "return a + b\n", "return a - b\n",
        argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path,
    )
    assert resultado.veredicto == "atrapada"
    assert resultado.codigo_de_salida == 0
    assert any("test_dos_mas_uno" in t for t in resultado.fallidas)


def test_una_mutacion_que_ninguna_prueba_toca_sobrevive(tmp_path):
    modulo = proyecto(tmp_path)
    resultado = mutar(
        modulo, "return a * 2", "return a * 3",
        argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path,
    )
    assert resultado.veredicto == "sobrevive"
    assert resultado.codigo_de_salida == 1
    assert resultado.fallidas == ()


def test_un_filtro_k_que_no_selecciona_nada_no_prueba_nada(tmp_path):
    modulo = proyecto(tmp_path)
    resultado = mutar(
        modulo, "return a + b\n", "return a - b\n",
        argumentos_pytest=pytest_de(tmp_path, "-k", "no_existe"), raiz=tmp_path,
    )
    assert resultado.veredicto == "no_prueba_nada"
    assert resultado.codigo_de_salida == 2
    assert "ninguna prueba" in resultado.motivo


def test_un_objetivo_que_no_esta_entre_las_pruebas_elegidas_no_prueba_nada(tmp_path):
    modulo = proyecto(tmp_path)
    resultado = mutar(
        modulo, "return a + b\n", "return a - b\n", objetivo="mas_tres",
        argumentos_pytest=pytest_de(tmp_path, "-k", "dos_mas_uno"),
        raiz=tmp_path,
    )
    assert resultado.veredicto == "no_prueba_nada"
    assert "mas_tres" in resultado.motivo
    assert "dos_mas_uno" in resultado.salida    # para ver qué pruebas sí corrieron


@pytest.mark.parametrize("filtro", ((), ("-k", "mas_tres")), ids=("con_otras", "sola"))
def test_un_objetivo_saltado_no_prueba_nada(tmp_path, filtro):
    # Una prueba saltada no corrió: ni sola ni junto a otras en verde dice nada.
    modulo = proyecto(tmp_path)
    saltada = PRUEBAS.replace("def test_uno", "import pytest\n\n\n@pytest.mark.skip\ndef test_uno")
    (tmp_path / "test_suma.py").write_text(saltada)
    resultado = mutar(
        modulo, "a + b", "a - b", ocurrencia=2, objetivo="mas_tres",
        argumentos_pytest=pytest_de(tmp_path, *filtro), raiz=tmp_path,
    )
    assert resultado.veredicto == "no_prueba_nada"
    assert "mas_tres" in resultado.motivo or "ninguna prueba" in resultado.motivo


def test_un_objetivo_en_rojo_atrapa_y_uno_en_verde_sobrevive(tmp_path):
    modulo = proyecto(tmp_path)
    # `a + b` en `suma3` (segunda aparición) sólo rompe `test_suma3`.
    comun = dict(ocurrencia=2, argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path)
    atrapada = mutar(modulo, "a + b", "a - b", objetivo="mas_tres", **comun)
    verde = mutar(modulo, "a + b", "a - b", objetivo="dos_mas_uno", **comun)
    assert atrapada.veredicto == "atrapada"
    assert verde.veredicto == "sobrevive"
    assert "dos_mas_uno" in verde.motivo and "uno_mas_dos_mas_tres" in verde.motivo


def test_una_mutacion_que_rompe_la_importacion_no_prueba_nada(tmp_path):
    modulo = proyecto(tmp_path)
    resultado = mutar(
        modulo, "return a * 2", "return a * (",
        argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path,
    )
    assert resultado.veredicto == "no_prueba_nada"
    assert resultado.codigo_de_salida == 2
    assert "recogida" in resultado.motivo


def test_un_pytest_que_no_llega_a_correr_no_prueba_nada(tmp_path, monkeypatch):
    # Un entorno sin pytest: `python -m pytest` sale con 1, el mismo código que
    # una prueba en rojo, y no deja informe. Nada corrió, así que nada pasó.
    modulo = proyecto(tmp_path)
    sin_pytest = [sys.executable, "-c", "import sys; sys.exit('No module named pytest')"]
    monkeypatch.setattr(modulo_mutar, "orden_de_pytest", lambda carpeta, raiz: sin_pytest)
    resultado = mutar(
        modulo, "return a + b\n", "return a - b\n",
        argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path,
    )
    assert resultado.veredicto == "no_prueba_nada"
    assert "ningún caso" in resultado.motivo
    assert "No module named pytest" in resultado.salida


def instantanea(modulo: Path) -> tuple[bytes, int]:
    return modulo.read_bytes(), modulo.stat().st_mtime_ns


def test_un_texto_repetido_sin_ocurrencia_se_rechaza_sin_tocar_el_fichero(tmp_path):
    modulo = proyecto(tmp_path)
    antes = instantanea(modulo)
    resultado = mutar(
        modulo, "a + b", "a - b", argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path
    )
    assert resultado.veredicto == "no_prueba_nada"
    assert "2 veces" in resultado.motivo
    assert instantanea(modulo) == antes


def test_una_ocurrencia_que_no_existe_se_rechaza(tmp_path):
    modulo = proyecto(tmp_path)
    antes = instantanea(modulo)
    resultado = mutar(
        modulo, "a + b", "a - b", ocurrencia=3,
        argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path,
    )
    assert resultado.veredicto == "no_prueba_nada"
    assert "2 veces" in resultado.motivo
    assert instantanea(modulo) == antes


def test_ocurrencia_2_cambia_solo_la_segunda(tmp_path):
    modulo = proyecto(tmp_path)
    resultado = mutar(
        modulo, "a + b", "a - b", ocurrencia=2,
        argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path,
    )
    assert resultado.veredicto == "atrapada"
    assert [i.split("::")[-1] for i in resultado.fallidas] == ["test_uno_mas_dos_mas_tres"]


def test_tras_cada_corrida_el_fichero_queda_con_sus_bytes_y_su_mtime(tmp_path):
    modulo = proyecto(tmp_path)
    os.utime(modulo, ns=(1_000_000_000_000_000_000, 1_000_000_000_123_456_789))
    antes = instantanea(modulo)
    for viejo, nuevo in [
        ("return a * 2", "return a * 3"),  # sobrevive
        ("return a + b\n", "return a - b\n"),  # atrapada
        ("return a * 2", "return a * ("),  # pytest ni recoge
    ]:
        mutar(modulo, viejo, nuevo, argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path)
        assert instantanea(modulo) == antes


def test_una_interrupcion_tambien_restaura(tmp_path, monkeypatch):
    modulo = proyecto(tmp_path)
    antes = instantanea(modulo)

    def interrumpe(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(modulo_mutar.subprocess, "run", interrumpe)
    with pytest.raises(KeyboardInterrupt):
        mutar(
            modulo, "return a * 2", "return a * 3",
            argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path,
        )
    assert instantanea(modulo) == antes


def test_un_bytecode_del_original_no_enmascara_una_mutacion_del_mismo_tamano(tmp_path):
    modulo = proyecto(tmp_path)
    os.utime(modulo)  # mtime = ahora: la mutación cae en el mismo segundo
    py_compile.compile(str(modulo), doraise=True)  # deja el .pyc del original en __pycache__
    resultado = mutar(
        modulo, "return a + b\n", "return a - b\n",
        argumentos_pytest=pytest_de(tmp_path), raiz=tmp_path,
    )
    assert resultado.veredicto == "atrapada"


def test_la_orden_de_consola_devuelve_el_codigo_del_veredicto(tmp_path):
    proyecto(tmp_path)

    def corre(viejo: str, nuevo: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable, "-m", "tests.apoyo.mutar", "suma.py", viejo, nuevo,
                "--raiz", str(tmp_path), "--", *pytest_de(tmp_path),
            ],
            cwd=modulo_mutar.RAIZ, capture_output=True, text=True,
        )

    atrapada = corre("return a + b\n", "return a - b\n")
    sobrevive = corre("return a * 2", "return a * 3")
    nada = corre("no sale", "x")
    assert (atrapada.returncode, sobrevive.returncode, nada.returncode) == (0, 1, 2)
    assert "atrapada" in atrapada.stdout and "test_dos_mas_uno" in atrapada.stdout
    assert "sobrevive" in sobrevive.stdout and "no_prueba_nada" in nada.stdout


def test_el_veredicto_es_la_ultima_linea(tmp_path):
    # Quien lee la salida con `tail` se queda con el veredicto, haya ids o salida de pytest.
    proyecto(tmp_path)

    def ultima(viejo: str, nuevo: str, *extra: str) -> str:
        salida = subprocess.run(
            [
                sys.executable, "-m", "tests.apoyo.mutar", "suma.py", viejo, nuevo,
                "--raiz", str(tmp_path), "--", *pytest_de(tmp_path, *extra),
            ],
            cwd=modulo_mutar.RAIZ, capture_output=True, text=True,
        ).stdout
        return salida.splitlines()[-1]

    assert ultima("return a + b\n", "return a - b\n") == "atrapada: 1 prueba(s) en rojo"
    assert ultima("return a + b\n", "return a - b\n", "-k", "no_existe").startswith(
        "no_prueba_nada: ")


def test_un_fichero_de_un_subproyecto_corre_pytest_en_su_carpeta(tmp_path, monkeypatch):
    # Como `despliegue/aws`: su propio pyproject.toml, y las rutas de pytest son las de allí.
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "pyproject.toml").write_text('[project]\nname = "sub"\nversion = "0"\n')
    proyecto(sub)
    vistos = []

    def orden(carpeta: Path, raiz: Path) -> list[str]:
        vistos.append(carpeta)
        return [sys.executable, "-m", "pytest"]

    monkeypatch.setattr(modulo_mutar, "orden_de_pytest", orden)
    resultado = mutar(
        "sub/suma.py", "return a + b\n", "return a - b\n",
        argumentos_pytest=pytest_de(sub), raiz=tmp_path,
    )
    assert resultado.veredicto == "atrapada", resultado.salida
    assert vistos == [sub.resolve()]


def test_el_subproyecto_de_aws_corre_con_su_propio_entorno():
    raiz = modulo_mutar.RAIZ
    aws = raiz / "despliegue" / "aws"
    assert modulo_mutar.proyecto_de(aws / "demo.sh", raiz) == aws
    assert modulo_mutar.proyecto_de(raiz / "src" / "boe_agent" / "pregunta" / "guarda.py", raiz) == raiz
    assert modulo_mutar.orden_de_pytest(aws, raiz) == [
        "uv", "--directory", str(aws), "run", "--frozen", "python", "-m", "pytest"]
    assert modulo_mutar.orden_de_pytest(raiz, raiz) == [sys.executable, "-m", "pytest"]


def lote_de(tmp_path: Path, contenido: str, *extra: str) -> subprocess.CompletedProcess[str]:
    """Corre `--lote` sobre un fichero con `contenido`, contra el proyecto de `tmp_path`."""
    fichero = tmp_path / "lote.txt"
    fichero.write_text(contenido)
    return subprocess.run(
        [
            sys.executable, "-m", "tests.apoyo.mutar", "--lote", str(fichero),
            "--raiz", str(tmp_path), *extra, "--", *pytest_de(tmp_path),
        ],
        cwd=modulo_mutar.RAIZ, capture_output=True, text=True,
    )


def test_un_lote_que_atrapa_todo_solo_imprime_el_resumen_y_sale_con_0(tmp_path):
    proyecto(tmp_path)
    lote = '''[
    {"fichero": "suma.py", "viejo": "return a + b\\n", "nuevo": "return a - b\\n"},
    {"fichero": "suma.py", "viejo": "a + b", "nuevo": "a - b", "ocurrencia": 2,
     "objetivo": "mas_tres"},
]'''
    corrida = lote_de(tmp_path, lote)
    assert corrida.returncode == 0, corrida.stdout + corrida.stderr
    assert corrida.stdout.splitlines() == ["lote: 2 atrapadas, 0 sobreviven, 0 no prueban nada"]


def test_un_lote_nombra_solo_las_entradas_que_no_se_atraparon(tmp_path):
    modulo = proyecto(tmp_path)
    antes = instantanea(modulo)
    lote = '''[
    {"fichero": "suma.py", "viejo": "return a + b\\n", "nuevo": "return a - b\\n"},
    {"fichero": "suma.py", "viejo": "return a * 2", "nuevo": "return a * 3", "objetivo": "dos_mas_uno"},
]'''
    corrida = lote_de(tmp_path, lote)
    lineas = corrida.stdout.splitlines()
    assert corrida.returncode == 1
    assert len(lineas) == 2
    assert lineas[0].startswith("2 suma.py dos_mas_uno: sobrevive")
    assert lineas[1] == "lote: 1 atrapadas, 1 sobreviven, 0 no prueban nada"
    assert instantanea(modulo) == antes


def test_un_lote_con_una_entrada_que_no_prueba_nada_sale_con_2_aunque_otra_sobreviva(tmp_path):
    proyecto(tmp_path)
    lote = '''[
    {"fichero": "suma.py", "viejo": "return a * 2", "nuevo": "return a * 3"},
    {"fichero": "suma.py", "viejo": "no sale", "nuevo": "x"},
]'''
    corrida = lote_de(tmp_path, lote)
    lineas = corrida.stdout.splitlines()
    assert corrida.returncode == 2
    assert lineas[0].startswith("1 suma.py -: sobrevive")
    assert lineas[1].startswith("2 suma.py") and "no_prueba_nada" in lineas[1]
    assert lineas[-1] == "lote: 0 atrapadas, 1 sobreviven, 1 no prueban nada"


def test_un_lote_acepta_cadenas_crudas_y_triples_comillas(tmp_path):
    modulo = proyecto(tmp_path)
    lote = 'espacio = None\n[{"fichero": "suma.py", "viejo": r"""return a + b\n""", "nuevo": r"""return a - b\n"""}]'
    # Dos sentencias no son un literal: se rechaza antes de mutar.
    assert lote_de(tmp_path, lote).returncode == 2
    bueno = '[{"fichero": "suma.py", "viejo": r"""return a + b\n""", "nuevo": """return a - b\n"""}]'
    corrida = lote_de(tmp_path, bueno)
    assert corrida.returncode == 0, corrida.stdout
    assert modulo.read_text() == SUMA


@pytest.mark.parametrize(
    "contenido",
    (
        "esto no es python (",
        "{'fichero': 'suma.py'}",
        "['suma.py']",
        "[{'fichero': 'suma.py', 'viejo': 'a'}]",
        "[{'fichero': 'suma.py', 'viejo': 'a', 'nuevo': 'b', 'sobra': 1}]",
        "[{'fichero': 'suma.py', 'viejo': 'return a * 2', 'nuevo': 'return a * 3'}, 7]",
        "[{'fichero': 'suma.py', 'viejo': 1, 'nuevo': 'b'}]",
        "[{'fichero': 'suma.py', 'viejo': 'a', 'nuevo': 'b', 'ocurrencia': 'x'}]",
        "[]",
        "__import__('os').system('true')",
        "5",
        "[{'fichero': 'suma.py', 'viejo': 'a', 'nuevo': 'b', 'objetivo': 1}]",
        "[{'fichero': 'suma.py', 'viejo': 'a', 'nuevo': 'b', 'ocurrencia': True}]",
    ),
)
def test_un_fichero_de_lote_malo_sale_con_2_antes_de_mutar(tmp_path, contenido):
    modulo = proyecto(tmp_path)
    antes = instantanea(modulo)
    corrida = lote_de(tmp_path, contenido)
    assert corrida.returncode == 2
    assert "lote:" in corrida.stderr    # exit 2 solo no distingue un fichero malo de una entrada que no probó nada
    assert "atrapadas" not in corrida.stdout
    assert instantanea(modulo) == antes


def test_un_lote_junto_a_una_mutacion_suelta_es_un_error(tmp_path):
    proyecto(tmp_path)
    fichero = tmp_path / "lote.txt"
    fichero.write_text("[]")
    corrida = subprocess.run(
        [
            sys.executable, "-m", "tests.apoyo.mutar", "suma.py", "a", "b",
            "--lote", str(fichero), "--raiz", str(tmp_path), "--", *pytest_de(tmp_path),
        ],
        cwd=modulo_mutar.RAIZ, capture_output=True, text=True,
    )
    assert corrida.returncode == 2
    assert "--lote" in corrida.stderr


def test_sin_lote_ni_mutacion_es_un_error_de_uso(tmp_path):
    corrida = subprocess.run(
        [sys.executable, "-m", "tests.apoyo.mutar", "suma.py"],
        cwd=modulo_mutar.RAIZ, capture_output=True, text=True,
    )
    assert corrida.returncode == 2


def test_un_fichero_de_lote_que_no_existe_sale_con_2_y_el_mensaje(tmp_path):
    proyecto(tmp_path)
    corrida = subprocess.run(
        [
            sys.executable, "-m", "tests.apoyo.mutar", "--lote", str(tmp_path / "no_hay.txt"),
            "--raiz", str(tmp_path), "--", *pytest_de(tmp_path),
        ],
        cwd=modulo_mutar.RAIZ, capture_output=True, text=True,
    )
    assert corrida.returncode == 2
    assert "lote:" in corrida.stderr and "Traceback" not in corrida.stderr


def test_el_objetivo_de_una_entrada_llega_a_mutar(tmp_path):
    proyecto(tmp_path)
    # La mutación rompe una prueba, pero la entrada nombra otra que no existe.
    lote = '[{"fichero": "suma.py", "viejo": "return a + b\\n", "nuevo": "return a - b\\n", "objetivo": "no_existe"}]'
    corrida = lote_de(tmp_path, lote)
    assert corrida.returncode == 2
    assert "no_prueba_nada" in corrida.stdout and "no_existe" in corrida.stdout


@pytest.mark.parametrize("opcion", (("--ocurrencia", "1"), ("--objetivo", "x")))
def test_lote_junto_a_una_opcion_suelta_es_un_error_de_uso(tmp_path, opcion):
    proyecto(tmp_path)
    corrida = lote_de(tmp_path, "[]", *opcion)
    assert corrida.returncode == 2
    assert "--lote no se combina" in corrida.stderr


def test_un_lote_con_texto_no_ascii_se_lee_como_utf8(tmp_path):
    (tmp_path / "test_suma.py").write_text(
        'from tel import telefono\n\n\ndef test_telefono():\n    assert telefono() == "teléfono"\n',
        encoding="utf-8",
    )
    (tmp_path / "tel.py").write_text('def telefono():\n    return "teléfono"\n', encoding="utf-8")
    fichero = tmp_path / "lote.txt"
    fichero.write_text(
        '[{"fichero": "tel.py", "viejo": "teléfono", "nuevo": "teléfono2"}]', encoding="utf-8"
    )
    corrida = subprocess.run(
        [
            sys.executable, "-m", "tests.apoyo.mutar", "--lote", str(fichero),
            "--raiz", str(tmp_path), "--", *pytest_de(tmp_path),
        ],
        cwd=modulo_mutar.RAIZ, capture_output=True, text=True,
        env={**os.environ, "PYTHONUTF8": "0", "LC_ALL": "C", "LANG": "C"},
    )
    assert corrida.returncode == 0, corrida.stdout + corrida.stderr
