"""`scripts/check.sh` guarda la salida de cada corrida en un fichero suyo, y una que falla dice cuál.

El script se copia a un repositorio de `tmp_path`, porque se sitúa por su propia ruta y apunta en
el directorio de git de ese repositorio, y corre contra un `uv` falso delante en el PATH. Ese `uv`
apunta cada llamada, falla en el paso que contiene `UV_FALSO_FALLA`, espera en el que contiene
`UV_FALSO_ESPERA` hasta que el test crea `sigue` y con Ctrl-C sale con 130, como uv (medido el
2026-11-19: `uv run python -c 'import time; time.sleep(5)'` y SIGINT a su grupo).

check-gate, el plugin de Claude Code que no deja hacer commit hasta que este script pasa, lo corre
de fondo, lo para con SIGTERM cuando lo sustituye por otra corrida y lee como un paso cada línea
que empieza por `==> ` (`register.tsx` y `logic.ts` del plugin).
"""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None or shutil.which("git") is None,
                                reason="hacen falta bash y git")

UV_FALSO = """#!/bin/sh
trap 'exit 130' INT
echo "$*" >>"$UV_FALSO_LLAMADAS"
case "$*" in
  *"${UV_FALSO_ESPERA:-ningún paso espera}"*)
    : >"$UV_FALSO_LISTO"
    i=0
    while [ ! -e "$UV_FALSO_SIGUE" ] && [ "$i" -lt 1200 ]; do sleep 0.05; i=$((i + 1)); done ;;
esac
case "$*" in
  *"${UV_FALSO_FALLA:-ningún paso falla}"*)
    echo "FAILED tests/x/test_y.py::test_z - assert 1 == 2"
    exit 1 ;;
esac
echo "uv falso: $*"
echo "uv falso por stderr: $*" >&2
"""

RUFF = "run --locked --extra dev ruff check"


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(RAIZ / "scripts" / "check.sh", repo / "scripts" / "check.sh")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    # Sin índice el script no puede calcular el árbol y no deja sello.
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    uv = tmp_path / "bin" / "uv"
    uv.parent.mkdir()
    uv.write_text(UV_FALSO, encoding="utf-8")
    uv.chmod(0o755)
    return repo


def orden(repo: Path, falla: str | None = None, espera: str | None = None,
          forzar: bool = True) -> tuple[list[str], dict[str, str]]:
    # Sin las `GIT_*` de fuera: dentro de un gancho de git apuntarían al repositorio de verdad.
    entorno = {k: v for k, v in os.environ.items()
               if not k.startswith(("GIT_", "UV_FALSO_"))}
    entorno["PATH"] = f"{repo.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    entorno["UV_FALSO_LLAMADAS"] = str(repo.parent / "llamadas")
    entorno["UV_FALSO_LISTO"] = str(repo.parent / "listo")
    entorno["UV_FALSO_SIGUE"] = str(repo.parent / "sigue")
    if falla:
        entorno["UV_FALSO_FALLA"] = falla
    if espera:
        entorno["UV_FALSO_ESPERA"] = espera
    assert BASH is not None
    return [BASH, str(repo / "scripts" / "check.sh")] + (["--force"] if forzar else []), entorno


def correr(repo: Path, falla: str | None, forzar: bool = True) -> subprocess.CompletedProcess[str]:
    argv, entorno = orden(repo, falla, forzar=forzar)
    return subprocess.run(argv, env=entorno, capture_output=True, text=True, timeout=60)


def lanzar(repo: Path, espera: str, falla: str | None = None) -> subprocess.Popen[str]:
    """Una corrida que se queda en el paso `espera` hasta que el test crea `sigue`."""
    argv, entorno = orden(repo, falla, espera)
    # En un grupo propio, para que un Ctrl-C al grupo no llegue a pytest.
    proc = subprocess.Popen(argv, env=entorno, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    limite = time.monotonic() + 30
    while not (repo.parent / "listo").exists():
        assert time.monotonic() < limite and proc.poll() is None, "el paso no llegó a esperar"
        time.sleep(0.02)
    return proc


def soltar(repo: Path) -> None:
    (repo.parent / "sigue").touch()


def ruta_de(salida: str) -> Path:
    ultima = salida.splitlines()[-1]
    assert ultima.startswith("full output: ")
    return Path(ultima.removeprefix("full output: ")).resolve()


def registros(repo: Path) -> list[Path]:
    carpeta = repo / ".git" / "boe-agent-check-logs"
    return sorted(p.resolve() for p in carpeta.iterdir()) if carpeta.exists() else []


def llamadas(repo: Path) -> list[str]:
    return (repo.parent / "llamadas").read_text(encoding="utf-8").splitlines()


def sellos(repo: Path) -> list[Path]:
    carpeta = repo / ".git" / "boe-agent-checked"
    return list(carpeta.iterdir()) if carpeta.exists() else []


def test_una_corrida_que_falla_dice_al_final_donde_esta_su_salida(repo):
    r = correr(repo, falla="pytest")
    assert r.returncode == 1
    ruta = ruta_de(r.stdout)
    assert registros(repo) == [ruta]
    texto = ruta.read_text(encoding="utf-8")
    assert texto.startswith("==> tree ")
    assert "FAILED tests/x/test_y.py::test_z" in texto
    assert "==> failed:" in texto


def test_la_ultima_linea_no_es_un_paso_para_check_gate(repo):
    r = correr(repo, falla="pytest")
    assert not r.stdout.splitlines()[-1].startswith("==> ")


def test_tras_un_paso_que_falla_corren_los_demas(repo):
    r = correr(repo, falla="mypy")
    assert r.returncode == 1
    assert "uv falso: run --locked --extra dev pytest" in ruta_de(r.stdout).read_text(encoding="utf-8")


def test_una_corrida_que_pasa_deja_su_salida_y_su_sello(repo):
    r = correr(repo, falla=None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "full output" not in r.stdout
    [registro] = registros(repo)
    texto = registro.read_text(encoding="utf-8")
    assert "uv falso: run --locked --extra dev mypy" in texto
    assert "uv falso por stderr: run --locked --extra dev mypy" in texto
    assert "==> all checks passed" in texto
    assert len(sellos(repo)) == 1


def test_un_arbol_que_ya_paso_no_vuelve_a_correr(repo):
    correr(repo, falla=None)
    r = correr(repo, falla="pytest", forzar=False)
    assert r.returncode == 0
    assert r.stdout.startswith("==> already checked")
    assert len(registros(repo)) == 1


def test_una_corrida_forzada_que_falla_retira_el_sello(repo):
    correr(repo, falla=None)
    assert len(sellos(repo)) == 1
    assert correr(repo, falla="pytest").returncode == 1
    assert sellos(repo) == []


def test_una_corrida_que_pasa_no_borra_la_salida_de_una_que_fallo(repo):
    ruta = ruta_de(correr(repo, falla="pytest").stdout)
    assert correr(repo, falla=None).returncode == 0
    assert "FAILED tests/x/test_y.py::test_z" in ruta.read_text(encoding="utf-8")
    assert len(registros(repo)) == 2


def test_dos_corridas_a_la_vez_no_mezclan_su_salida(repo):
    """Una a mano mientras check-gate corre otra de fondo."""
    lenta = lanzar(repo, espera="ruff", falla="pytest")
    rapida = correr(repo, falla=None)
    soltar(repo)
    salida, _ = lenta.communicate(timeout=60)
    assert (lenta.returncode, rapida.returncode) == (1, 0)
    suya = ruta_de(salida)
    [otra] = [r for r in registros(repo) if r != suya]
    texto = suya.read_text(encoding="utf-8")
    assert texto.count("==> tree ") == 1
    assert "FAILED" in texto and "all checks passed" not in texto
    assert texto.count(f"uv falso: {RUFF}") == 1
    texto = otra.read_text(encoding="utf-8")
    assert "all checks passed" in texto and "FAILED" not in texto


def test_una_corrida_parada_no_empieza_otro_paso(repo):
    """El paso en curso sigue hasta acabar, y `communicate` espera a todo lo que escribe en
    la salida, así que un paso que empezara después ya habría apuntado su llamada."""
    proc = lanzar(repo, espera="ruff")
    proc.send_signal(signal.SIGTERM)
    proc.wait(timeout=10)
    soltar(repo)
    proc.communicate(timeout=60)
    assert proc.returncode == -signal.SIGTERM
    assert llamadas(repo) == [RUFF]


def test_ctrl_c_para_la_corrida(repo):
    """Ctrl-C llega a todo el grupo de procesos de la terminal."""
    proc = lanzar(repo, espera="ruff")
    os.killpg(proc.pid, signal.SIGINT)
    proc.communicate(timeout=60)
    assert proc.returncode == 130
    assert llamadas(repo) == [RUFF]


def test_quedan_las_veinte_corridas_mas_nuevas(repo):
    carpeta = repo / ".git" / "boe-agent-check-logs"
    carpeta.mkdir()
    viejas = [carpeta / f"20000101-0000{i:02d}-aaaaaa" for i in range(25)]
    for vieja in viejas:
        vieja.write_text("vieja", encoding="utf-8")
    nueva = ruta_de(correr(repo, falla="pytest").stdout)
    assert registros(repo) == [v.resolve() for v in viejas[6:]] + [nueva]
