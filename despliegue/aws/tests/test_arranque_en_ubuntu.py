"""El script del primer arranque corrido de verdad (diseño 2026-10-13-demo-aws §4, §9):
el script pintado, dentro de la imagen local `ubuntu:latest`, con `--pull never` y
`--network none`, y órdenes de mentira delante en el PATH (`apt-get`, `systemctl`,
`snap`, `aws`, `git`, `openssl`, `docker`, `sleep`) que apuntan cada llamada.

Por qué en un contenedor y no en el Mac: el script es bash 5 sobre Ubuntu, y awk, grep
y SIGPIPE con pipefail se portan como en Linux, no como en macOS. No es la instancia: la
imagen local puede ser otra versión de Ubuntu y otra arquitectura que la AMI (24.04,
amd64); lo que difiera entre ellas no se ve aquí.
Por qué de mentira: ni red ni Docker dentro; lo que se prueba es el script, no AWS."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import infra

IMAGEN = "ubuntu:latest"
OTRO_MODELO = "boe-demo-qwen25coder3b:000000000000"
#: Lo que la orden `modelfile` de mentira escribe en su salida de errores, aparte de
#: la línea `ollama create`: así se ve si el registro lleva el fichero o sólo el aviso.
TEXTO_MODELFILE = "aviso-de-modelfile: la huella sale del prompt congelado"
TEXTO_FALLO = "Traceback-de-prueba: falta BOE_DEMO_DSN_CHAT"

REGISTRO = 'echo "$(basename "$0") $*" >>/tmp/llamadas\n'
STUBS = {
    "apt-get": REGISTRO + 'case " $* " in *" install "*) touch /tmp/apt-instalado ;; esac\n',
    "systemctl": REGISTRO,
    # `snap install aws-cli` deja el `aws` de mentira donde lo dejaría el de verdad.
    "snap": REGISTRO + 'if [ "$1" = install ]; then\n'
            '  mkdir -p /snap/bin && cp /e/extra/aws /snap/bin/aws\nfi\n',
    # El clone deja el repositorio con el compose.sh de verdad: el arranque lo llama.
    "git": REGISTRO + 'case " $* " in *" clone "*)\n'
           '  mkdir -p "${@: -1}/.git" "${@: -1}/despliegue/aws"\n'
           '  cp /e/extra/compose.sh "${@: -1}/despliegue/aws/compose.sh"\n'
           '  chmod 755 "${@: -1}/despliegue/aws/compose.sh" ;;\nesac\n',
    "openssl": 'echo 00112233445566778899aabbccddeeff0011223344556677\n',
    "sleep": "exit 0\n",
    "docker": REGISTRO + r'''case "$*" in
  "compose version") [ -f /tmp/apt-instalado ] ;;
  *" exec -T ollama ollama pull "*)
    n=$(( $(cat /tmp/pull 2>/dev/null || echo 0) + 1 )); echo "$n" >/tmp/pull
    [ "$n" -ge 2 ] ;;
  *" exec -T ollama ollama list")
    echo "NAME ID SIZE MODIFIED"
    if [ -f /tmp/creado ]; then echo "$(cat /tmp/creado) 0123abcd 2.0 GB ayer"; fi ;;
  *" exec -T ollama ollama create "*)
    todo="$*"; nombre=${todo##* create }; echo "${nombre%% *}" >/tmp/creado ;;
  *" run --rm --no-deps -T web "*)
    if [ "$ESCENARIO" = modelfile_falla ]; then echo "$TEXTO_FALLO" >&2; exit 1; fi
    nombre=$MODELO
    if [ "$ESCENARIO" = prompt_cambio ]; then nombre=$OTRO_MODELO; fi
    echo "FROM $MODELO_BASE"
    echo "$TEXTO_MODELFILE" >&2
    echo "ollama create $nombre -f Modelfile" >&2 ;;
  *" build web" | *" up -d --wait --wait-timeout 900 db ollama" | *" up -d web") ;;
  *" cp "*"/Modelfile ollama:/tmp/Modelfile") ;;
  *" logs web")
    echo "web-1  | modelo $MODELO listo"
    # Más de 1 MB después del acierto: quien lea sólo hasta él deja a esta orden sin
    # tubería (SIGPIPE), y con pipefail el `if` del script sería falso.
    if [ "$ESCENARIO" = registro_largo ]; then exec seq 1 300000; fi ;;
  # Por qué fallar con lo desconocido: una orden mal escrita en el script no debe pasar.
  *) echo "docker de mentira: no conozco '$*'" >&2; exit 97 ;;
esac
''',
}
AWS = REGISTRO + ('if [ "$1" = s3 ] && [ "$2" = cp ]; then echo contenido >"${@: -1}"; fi\n')
#: Corre el arranque `VECES` veces seguidas en el mismo contenedor y deja fuera, en
#: /e/salida, la salida de cada vez, sus llamadas, el registro y si quedó LISTO.
CORRER = r'''set -u
export PATH=/e/bin:$PATH
if [ "$ESCENARIO" = horneado ]; then echo "$MODELO" >/tmp/creado; fi
if [ "$ESCENARIO" = interruptor_no ]; then mkdir -p /opt/boe-demo && echo no >/opt/boe-demo/cloudwatch; fi
for i in $(seq 1 "$VECES"); do
  rc=0; bash /e/arranque.sh || rc=$?
  echo "$rc" >/e/salida/rc.$i
  mv /tmp/llamadas /e/salida/llamadas.$i
done
cp /var/log/boe-demo.log /e/salida/registro
cp /opt/boe-demo/cloudwatch /e/salida/cloudwatch
cp /opt/boe-demo/claves.env /e/salida/claves
if [ -f /opt/boe-demo/LISTO ]; then touch /e/salida/LISTO; fi
'''


def _docker_listo() -> str | None:
    """Por qué no correr se dice: sin docker o sin la imagen, se salta, y `-rs` lo cuenta."""
    if shutil.which("docker") is None:
        return "sin docker"
    try:
        if subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode:
            return "docker no contesta"
    except subprocess.TimeoutExpired:
        return "docker no contesta en 20 s"
    try:
        if subprocess.run(["docker", "image", "inspect", IMAGEN], capture_output=True,
                          timeout=20).returncode:
            return f"falta la imagen {IMAGEN} en local (no se descarga: --pull never)"
    except subprocess.TimeoutExpired:
        return "docker no contesta en 20 s"
    return None


MOTIVO = _docker_listo()
pytestmark = pytest.mark.skipif(MOTIVO is not None, reason=MOTIVO or "")


def arrancar(tmp_path: Path, escenario: str, veces: int = 1) -> dict:
    """Corre el arranque pintado en `ubuntu:latest`; devuelve las salidas, las llamadas
    de cada vez, el registro y si quedó LISTO."""
    for carpeta in ("bin", "extra", "salida"):
        (tmp_path / carpeta).mkdir()
    for nombre, cuerpo in STUBS.items():
        (tmp_path / "bin" / nombre).write_text("#!/bin/bash\n" + cuerpo)
    (tmp_path / "extra" / "aws").write_text("#!/bin/bash\n" + AWS)
    shutil.copy(infra.PLANTILLA.with_name("compose.sh"), tmp_path / "extra" / "compose.sh")
    for orden in [*(tmp_path / "bin").iterdir(), tmp_path / "extra" / "aws"]:
        orden.chmod(0o755)
    (tmp_path / "arranque.sh").write_text(infra.renderizar_arranque(
        bucket="boe-demo-x", region="eu-west-1", modelo=infra.MODELO,
        modelo_base=infra.MODELO_BASE, revision="abc123"))
    (tmp_path / "correr.sh").write_text(CORRER)
    entorno = {"ESCENARIO": escenario, "VECES": str(veces), "MODELO": infra.MODELO,
               "MODELO_BASE": infra.MODELO_BASE, "OTRO_MODELO": OTRO_MODELO,
               "TEXTO_MODELFILE": TEXTO_MODELFILE, "TEXTO_FALLO": TEXTO_FALLO}
    variables = [a for clave, valor in entorno.items() for a in ("-e", f"{clave}={valor}")]
    # Por qué limpiar el nombre: pytest deja letras con tilde, y docker no las admite.
    limpio = re.sub(r"[^A-Za-z0-9_.-]", "_", tmp_path.name)
    nombre = f"boe-demo-prueba-arranque-{os.getpid()}-{limpio}"
    try:
        subprocess.run(["docker", "run", "--rm", "--name", nombre, "--pull", "never",
                        "--network", "none", *variables, "-v", f"{tmp_path}:/e", IMAGEN,
                        "bash", "/e/correr.sh"],
                       check=True, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        # Por qué: el plazo mata sólo la orden `docker run`, no el contenedor.
        subprocess.run(["docker", "rm", "-f", nombre], capture_output=True, timeout=60)
        raise
    salida = tmp_path / "salida"
    return {
        "rc": [int((salida / f"rc.{i}").read_text()) for i in range(1, veces + 1)],
        "llamadas": [(salida / f"llamadas.{i}").read_text().splitlines()
                     for i in range(1, veces + 1)],
        "registro": (salida / "registro").read_text(),
        "listo": (salida / "LISTO").exists(),
        "cloudwatch": (salida / "cloudwatch").read_text(),
        "claves": (salida / "claves").read_text(),
    }


def con(llamadas: list[str], texto: str) -> list[str]:
    return [linea for linea in llamadas if texto in linea]


#: Lo que `compose.sh` pasa a docker, sin y con el fichero de CloudWatch.
COMPOSE_DE_LA_DEMO = ("docker compose --env-file /opt/boe-demo/claves.env"
                      " -f despliegue/docker-compose.demo.yml -f despliegue/compose.aws.yml")
CLOUDWATCH = " -f despliegue/compose.cloudwatch.yml"


def de_compose(llamadas: list[str]) -> list[str]:
    """Las llamadas a `docker compose` del arranque, sin la comprobación de la instalación."""
    return [linea for linea in llamadas
            if linea.startswith("docker compose ") and linea != "docker compose version"]


def test_un_arranque_normal_reintenta_el_pull_y_deja_listo(tmp_path):
    r = arrancar(tmp_path, "normal")
    assert r["rc"] == [0]
    assert r["listo"]
    llamadas = r["llamadas"][0]
    assert len(con(llamadas, f"ollama pull {infra.MODELO_BASE}")) == 2
    assert ("falló (1/5): /opt/boe-demo/repo/despliegue/aws/compose.sh exec -T ollama ollama pull" in r["registro"])
    assert "falló (2/5)" not in r["registro"]
    # Lo que instala, lo que baja de S3 y el horneado, una vez cada uno.
    assert len(con(llamadas, "apt-get -o DPkg::Lock::Timeout=600 install")) == 1
    assert con(llamadas, "snap wait system seed.loaded") and con(llamadas, "snap install")
    assert len(con(llamadas, "aws s3 cp")) == 2
    assert len(con(llamadas, f"ollama create {infra.MODELO}")) == 1


def test_con_el_modelo_ya_horneado_no_lo_hornea_otra_vez(tmp_path):
    r = arrancar(tmp_path, "horneado")
    assert r["rc"] == [0]
    assert r["listo"]
    assert not con(r["llamadas"][0], "ollama create")
    assert not con(r["llamadas"][0], "run --rm --no-deps")


def test_si_el_prompt_cambio_para_y_el_registro_dice_por_que(tmp_path):
    r = arrancar(tmp_path, "prompt_cambio")
    assert r["rc"] == [1]
    assert not r["listo"]
    assert f"modelfile da '{OTRO_MODELO}'" in r["registro"]
    assert TEXTO_MODELFILE in r["registro"]
    assert not con(r["llamadas"][0], "ollama create")


def test_si_modelfile_falla_para_y_el_registro_lleva_su_error(tmp_path):
    r = arrancar(tmp_path, "modelfile_falla")
    assert r["rc"] == [1]
    assert not r["listo"]
    assert "comandos.modelfile falló" in r["registro"]
    assert TEXTO_FALLO in r["registro"]


def test_un_registro_de_la_web_de_mas_de_1_mb_tras_listo_no_lo_esconde(tmp_path):
    # La regresión del SIGPIPE: `logs web | grep -q` daba falso con pipefail.
    r = arrancar(tmp_path, "registro_largo")
    assert r["rc"] == [0]
    assert r["listo"]
    assert len(con(r["llamadas"][0], " logs web")) == 1


def test_correrlo_otra_vez_no_baja_ni_clona_lo_que_ya_tiene(tmp_path):
    r = arrancar(tmp_path, "normal", veces=2)
    assert r["rc"] == [0, 0]
    assert r["listo"]
    primera, segunda = r["llamadas"]
    assert len(con(primera, "boe-agent.bundle")) == 2  # la descarga y el clone
    assert not con(segunda, "aws s3 cp")
    assert not con(segunda, " clone ")
    assert not con(segunda, "apt-get")
    assert not con(segunda, "ollama create")


def test_un_arranque_nuevo_enciende_el_interruptor_y_compose_lo_lee(tmp_path):
    r = arrancar(tmp_path, "normal")
    assert r["rc"] == [0]
    assert r["cloudwatch"] == "si\n"
    llamadas = de_compose(r["llamadas"][0])
    assert llamadas and all(linea.startswith(COMPOSE_DE_LA_DEMO + CLOUDWATCH + " ")
                            for linea in llamadas)
    assert "BOE_DEMO_REGION=eu-west-1" in r["claves"].splitlines()


def test_un_interruptor_apagado_se_respeta_y_compose_no_anade_cloudwatch(tmp_path):
    r = arrancar(tmp_path, "interruptor_no")
    assert r["rc"] == [0]
    assert r["listo"]
    assert r["cloudwatch"] == "no\n"
    llamadas = de_compose(r["llamadas"][0])
    assert llamadas and all(linea.startswith(COMPOSE_DE_LA_DEMO + " ")
                            and CLOUDWATCH not in linea for linea in llamadas)
