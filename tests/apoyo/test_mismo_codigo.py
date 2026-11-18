"""`mismo_codigo`: qué cuenta como el mismo código y qué contesta la orden."""

from pathlib import Path
import subprocess

import pytest

from tests.apoyo import mismo_codigo
from tests.apoyo.mismo_codigo import codigo

BASE = 'def f(x):\n    """Doc."""\n    return x + 1  # suma\n'


@pytest.mark.parametrize(
    "nuevo",
    [
        'def f(x):\n    """Otra cosa."""\n    return x + 1\n',
        "def f(x):\n    return x + 1\n",
        '"""Módulo."""\n\n\ndef f(x):\n    # nota\n    "suelta"\n    return x + 1\n',
    ],
    ids=["docstring y comentario reescritos", "docstring quitado", "cadenas sueltas añadidas"],
)
def test_comentarios_y_docstrings_no_son_codigo(nuevo: str) -> None:
    assert codigo(nuevo) == codigo(BASE)


@pytest.mark.parametrize(
    "nuevo",
    [
        'def f(x):\n    """Doc."""\n    return x + 2\n',
        'def f(x):\n    """Doc."""\n    print("Doc.")\n    return x + 1\n',
        'def f(x):\n    """Doc."""\n    f"{x()}"\n    return x + 1\n',
        'def f(x):\n    """Doc."""\n    1\n    return x + 1\n',
    ],
    ids=["literal cambiado", "cadena como argumento", "f-string suelta", "número suelto"],
)
def test_lo_que_se_ejecuta_si_es_codigo(nuevo: str) -> None:
    assert codigo(nuevo) != codigo(BASE)


@pytest.mark.parametrize(
    "nuevo",
    [
        'def f(x):\n    """Doc."""\n    return x+1  # suma\n',
        'def f(x):\n    """Doc."""\n    return (\n        x + 1\n    )\n',
        'def f(x):\n    """Doc."""\n    pass\n    return x + 1\n',
    ],
    ids=["espacios dentro de la línea", "la misma expresión en más líneas", "un pass de más"],
)
def test_el_texto_de_una_linea_de_codigo_cuenta(nuevo: str) -> None:
    assert codigo(nuevo) != codigo(BASE)


def test_un_comentario_dentro_de_una_expresion_no_es_codigo() -> None:
    sin = "x = (\n    a\n    + b\n)\n"
    con = "x = (\n    a  # el primero\n    # y el segundo\n    + b\n)  # fin\n"
    assert codigo(con) == codigo(sin)


def test_una_cadena_de_varias_lineas_que_se_usa_es_codigo() -> None:
    assert codigo('SQL = """\n  SELECT 1\n"""\n') != codigo('SQL = """\n  SELECT 2\n"""\n')
    assert codigo('SQL = """\n  SELECT 1\n"""\n') != codigo('SQL = """\n SELECT 1\n"""\n')


def test_un_separador_que_no_es_salto_de_linea_no_descuadra_las_lineas() -> None:
    con_separadores = 'A = "x\u2028y"  # nota\n\x0c\nB = 2  # otra\n'
    assert codigo(con_separadores) == codigo('A = "x\u2028y"\n\x0c\nB = 2\n')
    assert codigo(con_separadores) != codigo('A = "x\u2028y"\n\x0c\nB = 3\n')


def test_una_clase_con_solo_docstring_no_cambia_al_reescribirlo() -> None:
    assert codigo('class E(Exception):\n    """Por qué existe."""\n') == codigo(
        'class E(Exception):\n    """Otra razón,\n    en dos líneas."""\n'
    )


CON_MARCA = "import os  # noqa: F401 -- se reexporta\nx: int = f()  # type: ignore[assignment]  # f no tiene tipos\n"


def test_el_motivo_de_una_marca_no_es_codigo() -> None:
    otro_motivo = "import os  # noqa: F401 -- otro motivo\nx: int = f()  # type: ignore[assignment]  # otro\n"
    assert codigo(otro_motivo) == codigo(CON_MARCA)


@pytest.mark.parametrize(
    "nuevo",
    [
        "import os\nx: int = f()  # type: ignore[assignment]  # f no tiene tipos\n",
        "import os  # noqa: F401 -- se reexporta\nx: int = f()\n",
        "import os  # noqa: F401, E501 -- se reexporta\nx: int = f()  # type: ignore[assignment]  # f\n",
        "import os  # noqa: F401 -- se reexporta\nx: int = f()  # type: ignore[arg-type]  # f\n",
    ],
    ids=["noqa quitado", "type: ignore quitado", "código de noqa añadido", "código de ignore cambiado"],
)
def test_poner_quitar_o_cambiar_una_marca_si_es_codigo(nuevo: str) -> None:
    assert codigo(nuevo) != codigo(CON_MARCA)


def test_la_palabra_noqa_en_medio_de_un_comentario_no_es_una_marca() -> None:
    assert codigo("x = 1  # sin noqa aquí\n") == codigo("x = 1\n")


@pytest.mark.parametrize(
    ("antes", "despues"),
    [
        ("x = f()\n", "x = f()  # type: Any\n"),
        ("x = f()  # type: list[int]\n", "x = f()  # type: list[str]\n"),
        ("def g(a):\n    return a\n", "def g(a):\n    # type: (int) -> int\n    return a\n"),
    ],
    ids=["puesto", "cambiado", "el de una firma, en su línea"],
)
def test_un_comentario_de_tipo_si_es_codigo(antes: str, despues: str) -> None:
    # mypy lo lee: `# type: Any` calla lo que venga de `x` como lo haría un `type: ignore`.
    assert codigo(antes) != codigo(despues)


def test_un_comentario_de_tipo_cuenta_entero() -> None:
    # Hasta el final, por si el tipo lleva un `#` dentro.
    assert codigo('x = f()  # type: Literal["#", "a"]\n') != codigo('x = f()  # type: Literal["#", "b"]\n')


@pytest.mark.parametrize(
    "comentario",
    [
        "# el type: int de antes",
        "# un comentario de tipo (`# type: Any`), que mypy lee",
        "# un motivo  # type: int",
    ],
    ids=["la palabra en medio", "citado entre comillas", "tras otro comentario"],
)
def test_solo_es_comentario_de_tipo_el_que_empieza_el_comentario(comentario: str) -> None:
    # mypy sólo lee el que abre el comentario; reescribir estos otros es prosa.
    assert codigo(f"x = 1  {comentario}\n") == codigo("x = 1\n")
    assert codigo(f"x = 1  {comentario} y más\n") == codigo("x = 1\n")


def test_dos_marcas_en_una_linea_cuentan_las_dos() -> None:
    dos = "import x  # noqa: F401  # type: ignore[import-untyped]\n"
    assert codigo("import x  # noqa: F401\n") != codigo(dos)


@pytest.mark.parametrize(
    "marca",
    ["# ruff: noqa", "# flake8: noqa", "# ruff: noqa: F401", "# NOQA", "# mypy: ignore-errors", "# type: ignore"],
)
def test_una_marca_para_el_fichero_entero_si_es_codigo(marca: str) -> None:
    assert codigo(f"{marca}\nimport os\n") != codigo("import os\n")


def test_una_declaracion_de_codificacion_es_codigo() -> None:
    assert codigo("# -*- coding: latin-1 -*-\nx = 1\n") != codigo("x = 1\n")
    assert codigo("# -*- coding: latin-1 -*-\nx = 1\n") != codigo("# -*- coding: utf-8 -*-\nx = 1\n")
    assert codigo("#!/usr/bin/env python\n# vim: set fileencoding=latin-1 :\nx = 1\n") != codigo(
        "#!/usr/bin/env python\nx = 1\n"
    )
    # En la tercera línea ya no es una declaración: es un comentario más.
    assert codigo("x = 1\ny = 2\n# coding: latin-1\n") == codigo("x = 1\ny = 2\n")


def test_una_marca_que_cambia_de_linea_si_es_codigo() -> None:
    en_la_primera = "a = f()  # type: ignore[arg-type]  # f\nb = f()\n"
    en_la_segunda = "a = f()\nb = f()  # type: ignore[arg-type]  # f\n"
    assert codigo(en_la_primera) != codigo(en_la_segunda)


def _git(raiz: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(raiz), "-c", "user.name=prueba", "-c", "user.email=prueba@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        env=mismo_codigo.entorno_sin_git(),
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text(BASE, encoding="utf-8")
    (tmp_path / "b.py").write_text("X = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "a.py", "b.py")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _orden(repo: Path, *rutas: str) -> int:
    return mismo_codigo.main(["HEAD", *rutas, "--raiz", str(repo)])


def test_un_cambio_de_solo_comentarios_sale_con_0(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "a.py").write_text('def f(x):\n    return x + 1  # otra nota\n', encoding="utf-8")
    assert _orden(repo) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "mismo código: 1 de 1"


def test_un_cambio_de_codigo_sale_con_1_y_nombra_el_fichero(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "a.py").write_text('def f(x):\n    return x + 1  # otra nota\n', encoding="utf-8")
    (repo / "b.py").write_text("X = 2\n", encoding="utf-8")
    assert _orden(repo) == 1
    assert capsys.readouterr().out.splitlines() == ["difiere: b.py", "mismo código: 1 de 2"]


def test_sin_nada_que_comparar_sale_con_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _orden(repo) == 2
    assert capsys.readouterr().out.splitlines() == ["nada que comparar"]


def test_una_revision_que_no_existe_sale_con_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "b.py").write_text("X = 2\n", encoding="utf-8")
    assert mismo_codigo.main(["no-existe", "--raiz", str(repo)]) == 2
    assert capsys.readouterr().out.splitlines() == ["no existe la revisión no-existe"]


def test_una_ruta_que_no_es_py_sale_con_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "nota.md").write_text("# nota\n", encoding="utf-8")
    assert _orden(repo, "a.py", "nota.md") == 2
    assert capsys.readouterr().out.splitlines() == ["no es un .py: nota.md"]


def test_un_git_dir_heredado_no_cambia_de_repositorio(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_DIR", str(tmp_path_factory.mktemp("otro") / "no-es-un-repo"))
    (repo / "a.py").write_text('def f(x):\n    return x + 1  # otra nota\n', encoding="utf-8")
    assert _orden(repo) == 0


def test_un_fichero_nuevo_es_codigo(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "c.py").write_text('"""Sólo un docstring."""\n', encoding="utf-8")
    assert _orden(repo) == 1
    assert capsys.readouterr().out.splitlines() == ["difiere: c.py", "mismo código: 0 de 1"]


def test_un_fichero_borrado_o_que_no_se_analiza_difiere(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "a.py").unlink()
    (repo / "b.py").write_text("X = (\n", encoding="utf-8")
    assert _orden(repo) == 1
    assert capsys.readouterr().out.splitlines() == ["difiere: a.py", "difiere: b.py", "mismo código: 0 de 2"]


def test_con_rutas_solo_se_miran_esas(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "b.py").write_text("X = 2\n", encoding="utf-8")
    assert _orden(repo, "a.py") == 0
    assert capsys.readouterr().out.splitlines() == ["mismo código: 1 de 1"]
