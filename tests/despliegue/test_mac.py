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
import stat
import subprocess
import time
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

_DOCKER = (
    "#!/bin/bash\nNOMBRE=docker\n"
    + _APUNTAR
    + r"""
apuntar "$@"
case "${1:-}" in
    info)
        n=$(cat "$STUB_LLAMADAS/n_info" 2>/dev/null || echo 0)
        echo $((n + 1)) > "$STUB_LLAMADAS/n_info"
        [ "$n" -lt "${STUB_INFO_FALLOS:-0}" ] && exit 1
        exit 0
        ;;
    inspect)
        echo "${STUB_SALUD:-healthy}"
        exit 0
        ;;
    run)
        montaje=""
        anterior=""
        for argumento in "$@"; do
            [ "$anterior" = "-v" ] && montaje=$argumento
            anterior=$argumento
        done
        if [ "${STUB_AVISO+x}" = "x" ]; then
            printf '%s' "$STUB_AVISO" > "${montaje%%:*}/aviso.txt"
        fi
        echo "salida del contenedor"
        echo "error del contenedor" >&2
        exit "${STUB_CODIGO:-0}"
        ;;
esac
exit 0
"""
)

_CAFFEINATE = "#!/bin/bash\nNOMBRE=caffeinate\n" + _APUNTAR + 'apuntar "$@"\nshift\nexec "$@"\n'

_OSASCRIPT = (
    "#!/bin/bash\nNOMBRE=osascript\n" + _APUNTAR + 'apuntar "$@"\nexit "${STUB_OSASCRIPT_CODIGO:-0}"\n'
)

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

    def __init__(self, tmp_path: Path) -> None:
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
        self.casa = tmp_path / "casa"
        self.casa.mkdir()

    def correr(
        self, ruta: str | None = None, **extra: str
    ) -> subprocess.CompletedProcess[str]:
        """Corre el envoltorio; `ruta` sustituye al PATH, que por omisión lleva los programas falsos primero."""
        entorno = {
            **os.environ,
            "PATH": ruta if ruta is not None else f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.casa),
            "TMPDIR": str(self.temporal),
            "BOE_TUBERIA_FICHERO_ENTORNO": str(self.entorno),
            "BOE_TUBERIA_REGISTROS": str(self.registros),
            "BOE_TUBERIA_ESPERA": "1",
            "STUB_LLAMADAS": str(self.llamadas),
            **extra,
        }
        return subprocess.run(
            [str(BASH), str(self.script)], env=entorno, capture_output=True, text=True, timeout=60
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


@pytest.fixture
def montaje(tmp_path: Path) -> Montaje:
    return Montaje(tmp_path)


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
    resultado = montaje.correr(STUB_INFO_FALLOS="1", STUB_AVISO="", BOE_TUBERIA_ESPERA="2")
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


@pytest.mark.parametrize("espera", ["abc", "5s", "-1", "1.5"])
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


def test_el_plist_de_launchd_arranca_a_las_nueve_y_al_entrar() -> None:
    with PLIST.open("rb") as fichero:
        datos = plistlib.load(fichero)
    assert datos["Label"] == "es.boe-agent.tuberia"
    assert datos["StartCalendarInterval"] == {"Hour": 9, "Minute": 0}
    assert datos["RunAtLoad"] is True
    assert datos["ProgramArguments"] == ["/bin/bash", "@REPOSITORIO@/despliegue/mac/tuberia.sh"]
    assert datos["StandardOutPath"] == "@REGISTROS@/launchd.log"
    assert datos["StandardErrorPath"] == "@REGISTROS@/launchd.log"
    assert "EnvironmentVariables" not in datos
