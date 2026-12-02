"""Prueba el envoltorio de la tubería para el Mac y su trabajo de launchd.

El envoltorio `despliegue/mac/tuberia.sh` corre de verdad, bajo `/bin/bash` (el que usa
launchd; el del PATH si no existe), contra programas falsos (`docker`, `caffeinate`, `osascript`) que apuntan lo que
reciben. Nada toca Docker, ni un puerto, ni el Centro de notificaciones.

Por qué se copia el script: el envoltorio halla el repositorio por su propia ruta,
así que cada prueba lo copia a `<tmp>/repo/despliegue/mac/` y su `despliegue/datos`
queda dentro de `tmp_path`.
"""

import os
import plistlib
import shutil
import signal
import stat
import subprocess
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

#: El `bash` que corre el envoltorio: el de launchd (`/bin/bash`, 3.2 en el Mac) si existe,
#: y si no el del PATH.
BASH = "/bin/bash" if Path("/bin/bash").exists() else shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash no está en el PATH")

RAIZ = Path(__file__).resolve().parents[2]
SCRIPT = RAIZ / "despliegue" / "mac" / "tuberia.sh"
PLIST = RAIZ / "despliegue" / "mac" / "es.boe-agent.tuberia.plist"

# Cada programa falso apunta sus argumentos, uno por línea, y cierra la llamada con un
# separador que ningún argumento lleva (`--` sí lo lleva en la llamada a `osascript`).
_APUNTAR = r"""
apuntar() {
    { printf '%s\n' "$@"; echo "<<fin-de-llamada>>"; } >> "$STUB_LLAMADAS/$NOMBRE"
}
"""

# Una llamada que se cuelga apunta su pid y se convierte en `sleep` con `exec`, así el pid es
# el del propio `sleep` y una señal al pid no deja ningún hijo suelto con el tubo abierto.
_COLGAR = r"""
colgar() {
    echo $$ >> "$STUB_LLAMADAS/colgados"
    exec /bin/sleep 600
}
"""

# Los pasos de un segundo que ha dado el envoltorio hasta ahora: las líneas `1` que apunta el
# falso `sleep` (ver `Montaje.contar_pasos`).
_PASOS = r"""
pasos() {
    grep -cx 1 "$STUB_LLAMADAS/sleeps" 2>/dev/null || true
}
"""

_DOCKER = (
    "#!/bin/bash\nNOMBRE=docker\n"
    + _APUNTAR
    + _COLGAR
    + _PASOS
    + r"""
apuntar "$@"
case "${1:-}" in
    info)
        [ -n "${STUB_INFO_CUELGA:-}" ] && colgar
        n=$(cat "$STUB_LLAMADAS/n_info" 2>/dev/null || echo 0)
        echo $((n + 1)) > "$STUB_LLAMADAS/n_info"
        [ "$n" -lt "${STUB_INFO_FALLOS:-0}" ] && exit 1
        exit 0
        ;;
    inspect)
        [ -n "${STUB_INSPECT_CUELGA:-}" ] && colgar
        pasos > "$STUB_LLAMADAS/pasos_al_inspeccionar"
        echo "${STUB_SALUD:-healthy}"
        exit 0
        ;;
    stop)
        pasos > "$STUB_LLAMADAS/pasos_al_parar"
        [ -n "${STUB_STOP_CUELGA:-}" ] && colgar
        [ -f "$STUB_LLAMADAS/pid_run" ] && kill "$(cat "$STUB_LLAMADAS/pid_run")"
        exit 0
        ;;
    run)
        touch "$STUB_LLAMADAS/corriendo"
        montaje=""
        anterior=""
        for argumento in "$@"; do
            [ "$anterior" = "-v" ] && montaje=$argumento
            anterior=$argumento
        done
        if [ "${STUB_AVISO+x}" = "x" ]; then
            printf '%s' "$STUB_AVISO" > "${montaje%%:*}/aviso.txt"
        fi
        if [ -n "${STUB_RUN_CUELGA:-}" ]; then
            echo $$ > "$STUB_LLAMADAS/pid_run"
            colgar
        fi
        if [ -n "${STUB_RUN_HASTA_FIN:-}" ]; then
            echo $$ > "$STUB_LLAMADAS/pid_run"
            while [ ! -f "$STUB_LLAMADAS/fin_de_run" ]; do /bin/sleep 0.05; done
            exit "${STUB_CODIGO:-0}"
        fi
        echo "salida del contenedor"
        echo "error del contenedor" >&2
        exit "${STUB_CODIGO:-0}"
        ;;
esac
exit 0
"""
)

# Como el `caffeinate` real, corre la orden como hijo en lugar de reemplazarse por ella: así una
# prueba ve si el envoltorio mata también a los hijos del cliente de `docker run`.
_CAFFEINATE = (
    "#!/bin/bash\nNOMBRE=caffeinate\n"
    + _APUNTAR
    + 'echo $$ > "$STUB_LLAMADAS/pid_caffeinate"\napuntar "$@"\nshift\n"$@"\nexit $?\n'
)

# Un `date` falso con dos funciones. Una: la primera vez que se le llama con `docker inspect` ya
# hecho (el envoltorio ha terminado de esperar a Docker), apunta los pasos de un segundo dados hasta
# entonces en `pasos_al_pedir_la_hora`: con la corrida lanzada, esa llamada es la que hace el envoltorio
# justo al agotarse el plazo, antes de tocar nada más. Otra: la primera vez que se le llama en ese
# momento con un `gancho_fecha` armado (ver `Montaje.armar_gancho`), hace lo que diga el fichero antes
# de dar la hora de verdad. Es la forma de poner una señal o el fin de la corrida en un hueco que el
# envoltorio no puede esperar. El gancho espera a la condición que necesita (el fichero `corriendo` que
# deja el `docker run` falso) y no a que pase un tiempo.
_DATE = (
    "#!/bin/bash\n"
    + _PASOS
    + r"""
g="$STUB_LLAMADAS"
if [ -f "$g/pasos_al_inspeccionar" ]; then
    [ -f "$g/pasos_al_pedir_la_hora" ] || pasos > "$g/pasos_al_pedir_la_hora"
    if [ -f "$g/gancho_fecha" ]; then
        accion=$(cat "$g/gancho_fecha")
        rm -f "$g/gancho_fecha"
        intentos=0
        while [ ! -f "$g/corriendo" ] && [ "$intentos" -lt 400 ]; do
            /bin/sleep 0.05
            intentos=$((intentos + 1))
        done
        case "$accion" in
            fin_de_la_corrida)
                touch "$g/fin_de_run"
                intentos=0
                while kill -0 "$(cat "$g/pid_caffeinate")" 2> /dev/null && [ "$intentos" -lt 200 ]; do
                    /bin/sleep 0.05
                    intentos=$((intentos + 1))
                done
                ;;
            senal_al_envoltorio)
                kill -TERM "$(cat "$g/pid_envoltorio")"
                ;;
        esac
    fi
fi
exec /bin/date "$@"
"""
)

_OSASCRIPT = (
    "#!/bin/bash\nNOMBRE=osascript\n"
    + _APUNTAR
    + _COLGAR
    + 'apuntar "$@"\n[ -n "${STUB_OSASCRIPT_CUELGA:-}" ] && colgar\nexit "${STUB_OSASCRIPT_CODIGO:-0}"\n'
)

# Un paso de 1 s espera hasta 10 s a que el `osascript` falso acabe o se cuelgue, y si esperó no
# duerme. Con `contar_pasos` apunta sus argumentos. Hay uno por proceso de pytest porque macOS examina
# cada ejecutable nuevo en su primera llamada (unos 0,2 s, `hechos-medidos.md`).
_SLEEP = r"""#!/bin/bash
[ -e "$STUB_LLAMADAS/contar_sleeps" ] && echo "$1" >> "$STUB_LLAMADAS/sleeps"
if [ "$1" = 1 ]; then
    for _ in $(seq 100); do
        pgrep -f "${STUB_LLAMADAS%/*}/bin/osascript" > /dev/null || break
        /bin/sleep 0.1
        esperado=1
    done
    [ -n "${esperado:-}" ] && exit 0
fi
exec /bin/sleep "$@"
"""

# El guion de AppleScript que el envoltorio pasa siempre igual, línea a línea, y el
# argumento `--` que separa el guion del texto, que va el último.
GUION_DEL_AVISO = [
    "-e",
    "on run argv",
    "-e",
    'display notification (item 1 of argv) with title "boe-agent"',
    "-e",
    "end run",
    "--",
]


class Montaje:
    """Un repositorio falso con el envoltorio, los programas falsos y los caminos de la prueba."""

    def __init__(self, tmp_path: Path, comunes: Path) -> None:
        self.raiz = tmp_path / "repo"
        self.datos = self.raiz / "despliegue" / "datos"
        self.script = self.raiz / "despliegue" / "mac" / "tuberia.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, self.script)
        self.script.chmod(0o755)
        self.registros = tmp_path / "registros"
        self.entorno = tmp_path / "tuberia.env"
        self.entorno.write_text("BOE_AGENT_DSN=postgresql://nadie\n")
        self.entorno.chmod(0o600)
        self.llamadas = tmp_path / "llamadas"
        self.llamadas.mkdir()
        self.temporal = tmp_path / "temporal"
        self.temporal.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for nombre, texto in (
            ("docker", _DOCKER),
            ("caffeinate", _CAFFEINATE),
            ("osascript", _OSASCRIPT),
        ):
            programa = self.bin / nombre
            programa.write_text(texto)
            programa.chmod(0o755)
        self.comunes = comunes
        self.casa = tmp_path / "casa"
        self.casa.mkdir()

    def _entorno_del_envoltorio(self, ruta: str | None, **extra: str) -> dict[str, str]:
        """El entorno con que corre el envoltorio: `ruta` sustituye al PATH, que por omisión lleva los
        programas falsos primero, y `extra` pisa lo demás."""
        return {
            **os.environ,
            "PATH": ruta
            if ruta is not None
            else os.pathsep.join([str(self.bin), str(self.comunes), os.environ["PATH"]]),
            "HOME": str(self.casa),
            "TMPDIR": str(self.temporal),
            "BOE_TUBERIA_FICHERO_ENTORNO": str(self.entorno),
            "BOE_TUBERIA_REGISTROS": str(self.registros),
            # Por qué 30 y no 1: el sondeo de Docker tiene ahora el plazo de lo que queda de la
            # espera, y con 1 un stub lento en una máquina cargada se cortaba y salía 69.
            "BOE_TUBERIA_ESPERA": "30",
            "STUB_LLAMADAS": str(self.llamadas),
            **extra,
        }

    def correr(
        self, ruta: str | None = None, **extra: str
    ) -> subprocess.CompletedProcess[str]:
        """Corre el envoltorio y espera a que acabe; `ruta` sustituye al PATH."""
        return subprocess.run(
            [str(BASH), str(self.script)],
            env=self._entorno_del_envoltorio(ruta, **extra),
            capture_output=True,
            text=True,
            timeout=60,
        )

    def llamadas_de(self, programa: str) -> list[list[str]]:
        """Las llamadas que recibió un programa falso, cada una como su lista de argumentos."""
        fichero = self.llamadas / programa
        if not fichero.exists():
            return []
        resultado: list[list[str]] = []
        actual: list[str] = []
        for linea in fichero.read_text().splitlines():
            if linea == "<<fin-de-llamada>>":
                resultado.append(actual)
                actual = []
            else:
                actual.append(linea)
        return resultado

    def avisos(self) -> list[str]:
        """Los textos que llegaron a `osascript`, uno por notificación."""
        return [llamada[-1] for llamada in self.llamadas_de("osascript")]

    def corridas(self) -> list[list[str]]:
        return [llamada for llamada in self.llamadas_de("docker") if llamada[0] == "run"]

    def instalar_date_con_gancho(self) -> None:
        """Pone un `date` falso delante en el PATH que cumple el gancho armado con `armar_gancho` y
        apunta los pasos dados al pedirse la hora tras esperar a Docker."""
        programa = self.bin / "date"
        programa.write_text(_DATE)
        programa.chmod(0o755)

    def armar_gancho(self, accion: str) -> None:
        """La próxima llamada a `date` con la corrida en marcha hace `accion`: `fin_de_la_corrida`
        (la corrida falsa termina y se espera a que se recoja) o `senal_al_envoltorio` (un TERM)."""
        (self.llamadas / "gancho_fecha").write_text(accion)

    def lanzar(self, **extra: str) -> subprocess.Popen[bytes]:
        """Arranca el envoltorio sin esperarlo, con la gracia en 1 s, para mandarle señales."""
        entorno = self._entorno_del_envoltorio(None, **{"BOE_TUBERIA_GRACIA": "1", **extra})
        return subprocess.Popen(
            [str(BASH), str(self.script)], env=entorno, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

    def esperar_fichero(self, nombre: str, segundos: float = 15) -> bool:
        """Espera a que un programa falso deje el fichero `nombre` en el directorio de llamadas."""
        limite = time.monotonic() + segundos
        while not (self.llamadas / nombre).exists() and time.monotonic() < limite:
            time.sleep(0.02)
        return (self.llamadas / nombre).exists()

    def paradas(self) -> list[list[str]]:
        return [llamada for llamada in self.llamadas_de("docker") if llamada[0] == "stop"]

    def contar_pasos(self) -> None:
        """Hace que el `sleep` falso apunte sus argumentos en `sleeps`, para contar pasos."""
        (self.llamadas / "contar_sleeps").touch()

    def esperas(self) -> list[str]:
        """Los argumentos de cada `sleep` del envoltorio, en orden (hace falta `contar_pasos`)."""
        fichero = self.llamadas / "sleeps"
        return fichero.read_text().split() if fichero.exists() else []

    def numero(self, nombre: str) -> int:
        return int((self.llamadas / nombre).read_text().strip() or 0)

    def colgados(self) -> list[int]:
        """Los pids de los programas falsos que se colgaron (cada uno es ya un `sleep`)."""
        fichero = self.llamadas / "colgados"
        return [int(linea) for linea in fichero.read_text().split()] if fichero.exists() else []

    def procesos_vivos(self) -> list[int]:
        vivos = []
        for pid in self.colgados():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            vivos.append(pid)
        return vivos

    def registro(self) -> Path:
        return self.registros / f"tuberia-{datetime.now().strftime('%Y-%m-%d')}.log"


@pytest.fixture(scope="session")
def programas_comunes(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """El directorio con el `sleep` falso, escrito una vez por proceso de pytest (ver `_SLEEP`)."""
    directorio = tmp_path_factory.mktemp("comunes")
    programa = directorio / "sleep"
    programa.write_text(_SLEEP)
    programa.chmod(0o755)
    return directorio


@pytest.fixture
def montaje(tmp_path: Path, programas_comunes: Path) -> Iterator[Montaje]:
    montado = Montaje(tmp_path, programas_comunes)
    yield montado
    # Por si una prueba falla con un programa falso aún dormido: no debe sobrevivirla.
    for pid in montado.procesos_vivos():
        os.kill(pid, signal.SIGKILL)


def test_publica_el_aviso_que_dejo_el_contenedor(montaje: Montaje) -> None:
    texto = "Hay 3 convocantes nuevos sin NIF."
    resultado = montaje.correr(STUB_AVISO=texto, STUB_CODIGO="1")
    assert resultado.returncode == 1
    assert montaje.avisos() == [texto]


def test_corre_el_contenedor_con_el_mandato_del_diseno(montaje: Montaje) -> None:
    resultado = montaje.correr(STUB_AVISO="")
    assert resultado.returncode == 0
    assert montaje.llamadas_de("caffeinate") == [
        [
            "-is",
            "docker",
            "run",
            "--rm",
            "--pull",
            "never",
            "--name",
            "boe-tuberia",
            "--env-file",
            str(montaje.entorno),
            "-v",
            f"{montaje.raiz.resolve()}/despliegue/datos:/datos",
            "boe-tuberia:fijada",
        ]
    ]
    assert montaje.llamadas_de("docker")[1] == [
        "inspect",
        "-f",
        "{{.State.Health.Status}}",
        "boe-agent-db-1",
    ]


def test_sale_con_el_codigo_del_contenedor(montaje: Montaje) -> None:
    for codigo in (0, 1, 2, 3):
        assert montaje.correr(STUB_CODIGO=str(codigo)).returncode == codigo


def test_sin_aviso_y_con_fallo_publica_el_texto_fijo_con_el_codigo(montaje: Montaje) -> None:
    resultado = montaje.correr(STUB_CODIGO="1")
    assert resultado.returncode == 1
    (texto,) = montaje.avisos()
    assert "código 1" in texto
    assert "registro" in texto


def test_el_codigo_2_dice_que_la_corrida_se_nego_a_arrancar(montaje: Montaje) -> None:
    """Un 2 sin `aviso.txt` es una variable ausente o un esquema que la corrida no
    espera: el texto no culpa a Docker y manda al registro."""
    resultado = montaje.correr(STUB_CODIGO="2")
    assert resultado.returncode == 2
    (texto,) = montaje.avisos()
    assert "se negó a arrancar" in texto
    assert "configuración" in texto and "esquema" in texto
    assert "registro" in texto
    assert "Docker" not in texto


def test_el_codigo_3_dice_que_otra_orden_tenia_el_cerrojo(montaje: Montaje) -> None:
    resultado = montaje.correr(STUB_CODIGO="3")
    assert resultado.returncode == 3
    (texto,) = montaje.avisos()
    assert "otra orden" in texto
    assert "cerrojo" in texto


def test_un_aviso_vacio_con_codigo_0_no_publica_nada(montaje: Montaje) -> None:
    resultado = montaje.correr(STUB_AVISO="", STUB_CODIGO="0")
    assert resultado.returncode == 0
    assert montaje.llamadas_de("osascript") == []


def test_sin_aviso_y_con_codigo_0_no_publica_nada(montaje: Montaje) -> None:
    assert montaje.correr(STUB_CODIGO="0").returncode == 0
    assert montaje.llamadas_de("osascript") == []


def test_un_aviso_de_una_corrida_anterior_no_se_publica(montaje: Montaje) -> None:
    montaje.datos.mkdir(parents=True)
    viejo = montaje.datos / "aviso.txt"
    viejo.write_text("aviso de ayer")
    hace_una_hora = time.time() - 3600
    os.utime(viejo, (hace_una_hora, hace_una_hora))
    resultado = montaje.correr(STUB_CODIGO="1")
    assert resultado.returncode == 1
    (texto,) = montaje.avisos()
    assert "aviso de ayer" not in texto
    assert "código 1" in texto


def test_un_aviso_viejo_con_codigo_0_no_publica_nada(montaje: Montaje) -> None:
    montaje.datos.mkdir(parents=True)
    viejo = montaje.datos / "aviso.txt"
    viejo.write_text("aviso de ayer")
    hace_una_hora = time.time() - 3600
    os.utime(viejo, (hace_una_hora, hace_una_hora))
    assert montaje.correr(STUB_CODIGO="0").returncode == 0
    assert montaje.llamadas_de("osascript") == []


def test_sin_docker_avisa_y_no_corre(montaje: Montaje) -> None:
    resultado = montaje.correr(STUB_INFO_FALLOS="1000", BOE_TUBERIA_ESPERA="1")
    assert resultado.returncode == 69
    assert montaje.corridas() == []
    assert montaje.llamadas_de("caffeinate") == []
    (texto,) = montaje.avisos()
    assert "Docker" in texto
    assert "no corrió" in texto


def test_espera_a_que_docker_conteste(montaje: Montaje) -> None:
    # Por qué 8: la primera sonda falla y el bucle duerme 5 s; con 2, en una máquina cargada la
    # sonda con plazo se comía la espera entera antes de la segunda.
    resultado = montaje.correr(STUB_INFO_FALLOS="1", STUB_AVISO="", BOE_TUBERIA_ESPERA="8")
    assert resultado.returncode == 0
    assert len(montaje.corridas()) == 1
    assert [llamada[0] for llamada in montaje.llamadas_de("docker")].count("info") == 2


def test_un_contenedor_de_5433_que_no_esta_sano_avisa_y_no_corre(montaje: Montaje) -> None:
    resultado = montaje.correr(STUB_SALUD="starting", BOE_TUBERIA_ESPERA="1")
    assert resultado.returncode == 69
    assert montaje.corridas() == []
    (texto,) = montaje.avisos()
    assert "boe-agent-db-1" in texto
    assert "no corrió" in texto


def test_rechaza_un_fichero_de_entorno_con_modo_644(montaje: Montaje) -> None:
    montaje.entorno.chmod(0o644)
    resultado = montaje.correr()
    assert resultado.returncode == 69
    assert montaje.llamadas_de("docker") == []
    (texto,) = montaje.avisos()
    assert "600" in texto


@pytest.mark.parametrize(
    "espera", ["abc", "5s", "-1", "1.5", "1234567890", "9223372036854775808"]
)
def test_rechaza_una_espera_que_no_son_digitos(montaje: Montaje, espera: str) -> None:
    resultado = montaje.correr(BOE_TUBERIA_ESPERA=espera)
    assert resultado.returncode == 69
    assert montaje.llamadas_de("docker") == []
    (texto,) = montaje.avisos()
    assert "BOE_TUBERIA_ESPERA" in texto
    assert espera in texto


def test_una_espera_con_cero_a_la_izquierda_se_lee_en_decimal(montaje: Montaje) -> None:
    """Bash lee `08` como octal y la aritmética de la espera falla: el bucle se corta con un
    error y la corrida sigue con Docker caído. La espera se normaliza a decimal, así que
    con Docker caído la corrida se niega tras 8 s."""
    resultado = montaje.correr(BOE_TUBERIA_ESPERA="08", STUB_INFO_FALLOS="1000")
    assert resultado.returncode == 69
    assert montaje.corridas() == []
    (texto,) = montaje.avisos()
    assert "Docker" in texto
    assert "tras 8 s" in texto


def test_rechaza_un_fichero_de_entorno_que_no_existe(montaje: Montaje) -> None:
    montaje.entorno.unlink()
    resultado = montaje.correr()
    assert resultado.returncode == 69
    assert montaje.llamadas_de("docker") == []
    (texto,) = montaje.avisos()
    assert "no existe" in texto


def test_acepta_el_fichero_de_entorno_con_modo_600(montaje: Montaje) -> None:
    assert stat.S_IMODE(montaje.entorno.stat().st_mode) == 0o600
    assert montaje.correr(STUB_AVISO="").returncode == 0
    assert len(montaje.corridas()) == 1


def test_un_texto_con_comillas_y_barra_llega_entero_y_no_corre_nada(montaje: Montaje) -> None:
    texto = "Dijo \"hola\" y 'adiós' \\ \\\" $(touch inyectado) `touch inyectado` ; do shell script"
    resultado = montaje.correr(STUB_AVISO=texto, STUB_CODIGO="1")
    assert resultado.returncode == 1
    (llamada,) = montaje.llamadas_de("osascript")
    assert llamada == [*GUION_DEL_AVISO, texto]
    assert not (Path.cwd() / "inyectado").exists()
    assert not (montaje.datos / "inyectado").exists()


def test_el_titulo_del_aviso_es_fijo(montaje: Montaje) -> None:
    montaje.correr(STUB_CODIGO="1")
    (llamada,) = montaje.llamadas_de("osascript")
    assert 'with title "boe-agent"' in llamada[3]


def test_un_osascript_que_falla_deja_su_codigo_en_el_registro_y_no_cambia_la_salida(
    montaje: Montaje,
) -> None:
    resultado = montaje.correr(STUB_CODIGO="1", STUB_OSASCRIPT_CODIGO="7")
    assert resultado.returncode == 1
    registro = montaje.registros / f"tuberia-{datetime.now().strftime('%Y-%m-%d')}.log"
    assert "No se pudo publicar el aviso: osascript salió con código 7." in registro.read_text()


def test_con_el_path_de_launchd_halla_docker_en_las_rutas_de_docker(
    montaje: Montaje, tmp_path: Path
) -> None:
    # launchd da `/usr/bin:/bin:/usr/sbin:/sbin`; `docker` vive aparte, en una de las rutas de Docker.
    if shutil.which("docker", path="/usr/bin:/bin:/usr/sbin:/sbin") is not None:
        pytest.skip("hay un docker real en el PATH de launchd")
    de_launchd = tmp_path / "de_launchd"
    de_launchd.mkdir()
    rutas_de_docker = tmp_path / "rutas_de_docker"
    rutas_de_docker.mkdir()
    for nombre in ("caffeinate", "osascript"):
        shutil.copy(montaje.bin / nombre, de_launchd / nombre)
    shutil.move(montaje.bin / "docker", rutas_de_docker / "docker")
    resultado = montaje.correr(
        ruta=f"{de_launchd}{os.pathsep}/usr/bin:/bin:/usr/sbin:/sbin",
        BOE_TUBERIA_RUTAS_DOCKER=str(rutas_de_docker),
        STUB_AVISO="",
    )
    assert resultado.returncode == 0
    assert len(montaje.corridas()) == 1


@pytest.mark.skipif(shutil.which("osascript") is None, reason="osascript solo existe en macOS")
def test_osascript_devuelve_intactos_los_bytes_utf8_de_un_texto_con_tildes() -> None:
    """Usa el mismo `on run argv` del envoltorio, con `return` en lugar de publicar nada."""
    texto = "Hay 3 convocantes nuevos: \"Ñandú\" \\ í ó"
    resultado = subprocess.run(
        [
            "osascript",
            "-e",
            "on run argv",
            "-e",
            "return (item 1 of argv)",
            "-e",
            "end run",
            "--",
            texto,
        ],
        capture_output=True,
        timeout=60,
    )
    assert resultado.returncode == 0
    assert resultado.stdout == (texto + "\n").encode("utf-8")


def test_el_registro_del_dia_recibe_cabecera_salida_y_errores(montaje: Montaje) -> None:
    montaje.correr(STUB_AVISO="")
    montaje.correr(STUB_AVISO="")
    registro = montaje.registros / f"tuberia-{datetime.now().strftime('%Y-%m-%d')}.log"
    lineas = registro.read_text().splitlines()
    assert sum(1 for linea in lineas if linea.startswith("== ") and "inicio" in linea) == 2
    assert sum(1 for linea in lineas if linea.startswith("== ") and "con código 0" in linea) == 2
    assert lineas.count("salida del contenedor") == 2
    assert lineas.count("error del contenedor") == 2


def test_no_deja_el_marcador_de_inicio_en_el_directorio_temporal(montaje: Montaje) -> None:
    montaje.correr(STUB_AVISO="")
    montaje.correr(STUB_CODIGO="1")
    assert list(montaje.temporal.iterdir()) == []


# Los plazos: cada orden del envoltorio y la corrida entera tienen límite. Los programas falsos
# se cuelgan con `STUB_*_CUELGA`; después de cada prueba no queda ninguno vivo.


def test_un_docker_info_colgado_se_corta_con_la_espera_y_no_deja_procesos(montaje: Montaje) -> None:
    montaje.contar_pasos()
    resultado = montaje.correr(STUB_INFO_CUELGA="1", BOE_TUBERIA_ESPERA="2")
    # La sonda tiene un plazo de `SONDA_MINIMA` (5) pasos. Tras el TERM puede caer un paso más, y otro
    # en el aviso si el `osascript` falso tarda en arrancar. Ninguna otra espera: sólo sondas de 0,1 s.
    esperas = montaje.esperas()
    assert set(esperas) <= {"0.1", "1"}
    assert 5 <= esperas.count("1") <= 7
    assert resultado.returncode == 69
    assert montaje.corridas() == []
    (texto,) = montaje.avisos()
    assert "Docker no contestó tras 2 s" in texto
    assert montaje.colgados() != []
    assert montaje.procesos_vivos() == []


def test_un_docker_inspect_colgado_se_corta_con_la_espera_y_no_deja_procesos(
    montaje: Montaje,
) -> None:
    resultado = montaje.correr(STUB_INSPECT_CUELGA="1", BOE_TUBERIA_ESPERA="2")
    assert resultado.returncode == 69
    assert montaje.corridas() == []
    (texto,) = montaje.avisos()
    assert "Docker no contestó a docker inspect tras 2 s" in texto
    assert "healthy" not in texto
    assert montaje.colgados() != []
    assert montaje.procesos_vivos() == []


def test_una_corrida_que_pasa_el_plazo_para_el_contenedor_y_sale_con_124(
    montaje: Montaje,
) -> None:
    montaje.contar_pasos()
    montaje.instalar_date_con_gancho()
    resultado = montaje.correr(
        STUB_RUN_CUELGA="1", BOE_TUBERIA_PLAZO="2", BOE_TUBERIA_GRACIA="1"
    )
    assert resultado.returncode == 124
    assert montaje.paradas() == [["stop", "-t", "1", "boe-tuberia"]]
    # Dos pasos de un segundo entre la última orden de antes de la corrida (`docker inspect`) y el
    # momento en que el plazo se agota: ni uno más (`-ge`, no `-gt`) ni uno menos. El segundo extremo
    # lo apunta el `date` falso, que el envoltorio llama al agotarse el plazo y antes de parar nada, y no
    # el `docker stop` falso: éste arranca cuando le toca y, tras cinco sondas de una décima, el
    # envoltorio ya da otro paso, así que su cuenta dependería de lo rápido que arranque. Y se cuenta
    # desde `docker inspect` y no desde el `docker run` falso, que en una máquina cargada llega tarde.
    assert montaje.numero("pasos_al_pedir_la_hora") - montaje.numero("pasos_al_inspeccionar") == 2
    registro = montaje.registro().read_text()
    assert "se agotó el plazo de 2 pasos de un segundo con el Mac despierto; se para el contenedor" in registro
    assert registro.splitlines()[-1].endswith("tubería: fin con código 124")
    (texto,) = montaje.avisos()
    assert "plazo de 2 pasos de un segundo con el Mac despierto" in texto
    assert str(montaje.registro()) in texto
    assert "puede seguir corriendo" not in texto
    assert montaje.procesos_vivos() == []


def test_un_docker_stop_colgado_no_alarga_la_salida_y_el_aviso_dice_que_puede_seguir(
    montaje: Montaje,
) -> None:
    montaje.contar_pasos()
    resultado = montaje.correr(
        STUB_RUN_CUELGA="1",
        STUB_STOP_CUELGA="1",
        BOE_TUBERIA_PLAZO="2",
        BOE_TUBERIA_GRACIA="1",
    )
    # Desde `docker inspect`: plazo 2, `docker stop` 2 por gracia y la espera al cliente 1, cinco pasos.
    # Tras el TERM a `docker stop` puede caer uno más, y otro en el aviso. Se cuenta desde `docker
    # inspect` porque antes `docker info` es la primera llamada al `docker` falso y su examen puede
    # costar un paso. Ninguna otra espera: sólo sondas de 0,1 s.
    esperas = montaje.esperas()
    assert set(esperas) <= {"0.1", "1"}
    assert 5 <= esperas.count("1") - montaje.numero("pasos_al_inspeccionar") <= 7
    assert resultado.returncode == 124
    (texto,) = montaje.avisos()
    assert "boe-tuberia puede seguir corriendo" in texto
    assert montaje.procesos_vivos() == []
    registro = montaje.registro().read_text()
    # El cliente de `docker run` no paró en la gracia: se le mató, y el registro lo dice.
    assert "El cliente de docker run seguía vivo al acabar la gracia (BOE_TUBERIA_GRACIA=1); se le mató con sus hijos." in registro
    assert registro.splitlines()[-1].endswith("tubería: fin con código 124")


def _terminar(proceso: subprocess.Popen[bytes]) -> None:
    """Espera al envoltorio y, si no sale, lo mata para que la prueba no lo deje vivo."""
    try:
        proceso.communicate(timeout=30)
    finally:
        if proceso.poll() is None:
            proceso.kill()
            proceso.wait()


@pytest.mark.parametrize(
    ("senal", "codigo"),
    [(signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)],
)
def test_una_senal_al_envoltorio_para_el_contenedor_y_sale_con_128_mas_su_numero(
    montaje: Montaje, senal: signal.Signals, codigo: int
) -> None:
    proceso = montaje.lanzar(STUB_RUN_CUELGA="1")
    try:
        assert montaje.esperar_fichero("pid_run")
        proceso.send_signal(senal)
    finally:
        _terminar(proceso)
    assert proceso.returncode == codigo
    assert montaje.paradas() == [["stop", "-t", "1", "boe-tuberia"]]
    (texto,) = montaje.avisos()
    assert f"señal {senal.name.removeprefix('SIG')}" in texto
    assert montaje.procesos_vivos() == []
    assert list(montaje.temporal.iterdir()) == []
    assert montaje.registro().read_text().splitlines()[-1].endswith(f"tubería: fin con código {codigo}")


def test_una_segunda_senal_durante_la_parada_no_la_repite(montaje: Montaje) -> None:
    """La parada ya empezó: un INT tras el TERM no manda otro `docker stop` ni otro aviso."""
    proceso = montaje.lanzar(STUB_RUN_CUELGA="1", STUB_STOP_CUELGA="1")
    try:
        assert montaje.esperar_fichero("pid_run")
        proceso.send_signal(signal.SIGTERM)
        assert montaje.esperar_fichero("pasos_al_parar")
        proceso.send_signal(signal.SIGINT)
    finally:
        _terminar(proceso)
    assert proceso.returncode == 143
    assert montaje.paradas() == [["stop", "-t", "1", "boe-tuberia"]]
    assert len(montaje.avisos()) == 1
    assert montaje.procesos_vivos() == []
    assert list(montaje.temporal.iterdir()) == []


def test_una_corrida_que_termina_al_agotarse_el_plazo_no_se_para_y_sale_con_su_codigo(
    montaje: Montaje,
) -> None:
    """El hueco entre el último paso y la parada: la corrida acaba ahí (el `date` falso la termina
    justo en ese hueco). No hay contenedor que parar, ni aviso de que pueda seguir, ni 124."""
    montaje.instalar_date_con_gancho()
    montaje.armar_gancho("fin_de_la_corrida")
    resultado = montaje.correr(
        STUB_RUN_HASTA_FIN="1", STUB_CODIGO="5", BOE_TUBERIA_PLAZO="1", BOE_TUBERIA_GRACIA="5"
    )
    assert resultado.returncode == 5
    assert montaje.paradas() == []
    registro = montaje.registro().read_text()
    assert "la corrida terminó justo al agotarse el plazo; no se para nada" in registro
    assert registro.splitlines()[-1].endswith("tubería: fin con código 5")
    (texto,) = montaje.avisos()
    assert "código 5" in texto
    assert "puede seguir corriendo" not in texto
    assert montaje.procesos_vivos() == []


def test_una_senal_con_la_corrida_ya_terminada_se_anota_y_sale_con_el_codigo_de_la_corrida(
    montaje: Montaje,
) -> None:
    """Llega cuando `wait` ya devolvió (el `date` falso la manda al escribir la línea de fin): el
    envoltorio no para nada, la deja en el registro y sale con el código de la corrida."""
    montaje.instalar_date_con_gancho()
    proceso = montaje.lanzar(STUB_RUN_HASTA_FIN="1", STUB_CODIGO="1")
    try:
        assert montaje.esperar_fichero("corriendo")
        (montaje.llamadas / "pid_envoltorio").write_text(str(proceso.pid))
        montaje.armar_gancho("senal_al_envoltorio")
        (montaje.llamadas / "fin_de_run").touch()
    finally:
        _terminar(proceso)
    assert proceso.returncode == 1
    assert montaje.paradas() == []
    registro = montaje.registro().read_text()
    assert "señal TERM recibida con la corrida ya terminada; no hay contenedor que parar" in registro
    assert "tubería: fin con código 1" in registro
    (texto,) = montaje.avisos()
    assert "código 1" in texto
    assert "puede seguir corriendo" not in texto
    assert list(montaje.temporal.iterdir()) == []


@pytest.mark.parametrize("variable", ["BOE_TUBERIA_PLAZO", "BOE_TUBERIA_GRACIA"])
@pytest.mark.parametrize(
    "valor", ["x", "0", "00", "-1", "1.5", "1234567890", "9223372036854775808"]
)
def test_rechaza_un_plazo_o_una_gracia_que_no_es_un_entero_positivo(
    montaje: Montaje, variable: str, valor: str
) -> None:
    resultado = montaje.correr(**{variable: valor})
    assert resultado.returncode == 69
    assert montaje.llamadas_de("docker") == []
    (texto,) = montaje.avisos()
    assert variable in texto
    assert valor in texto


@pytest.mark.parametrize("variable", ["BOE_TUBERIA_PLAZO", "BOE_TUBERIA_GRACIA"])
def test_un_plazo_o_una_gracia_con_cero_a_la_izquierda_se_lee_en_decimal(
    montaje: Montaje, variable: str
) -> None:
    resultado = montaje.correr(STUB_AVISO="", **{variable: "08"})
    assert resultado.returncode == 0
    assert len(montaje.corridas()) == 1


def test_un_osascript_colgado_se_corta_con_la_gracia_y_deja_su_codigo_en_el_registro(
    montaje: Montaje,
) -> None:
    resultado = montaje.correr(
        STUB_CODIGO="1", STUB_OSASCRIPT_CUELGA="1", BOE_TUBERIA_GRACIA="1"
    )
    assert resultado.returncode == 1
    assert "No se pudo publicar el aviso: osascript salió con código 124." in (
        montaje.registro().read_text()
    )
    assert montaje.colgados() != []
    assert montaje.procesos_vivos() == []


def test_el_plist_de_launchd_arranca_a_las_nueve_y_al_entrar() -> None:
    with PLIST.open("rb") as fichero:
        datos = plistlib.load(fichero)
    assert datos["Label"] == "es.boe-agent.tuberia"
    assert datos["StartCalendarInterval"] == {"Hour": 9, "Minute": 0}
    assert datos["RunAtLoad"] is True
    # launchd mata el grupo 300 s después de su TERM: cubre las cuatro esperas de una parada lenta
    # (4 por la gracia de 60 s, ver la cabecera del envoltorio).
    assert datos["ExitTimeOut"] == 300
    assert datos["ProgramArguments"] == ["/bin/bash", "@REPOSITORIO@/despliegue/mac/tuberia.sh"]
    assert datos["StandardOutPath"] == "@REGISTROS@/launchd.log"
    assert datos["StandardErrorPath"] == "@REGISTROS@/launchd.log"
    assert "EnvironmentVariables" not in datos
