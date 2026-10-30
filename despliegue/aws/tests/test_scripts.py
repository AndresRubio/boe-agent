"""Los dos scripts del Mac (diseño 2026-10-13-demo-aws §5, §9): sintaxis, el uso
de `demo.sh` sin tocar Pulumi ni AWS, `demo.sh` contra un `pulumi` y un `aws` de
mentira, y `preparar.sh` con un `docker` de mentira. Ninguna llamada sale a la red."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script", ["preparar.sh", "demo.sh"])
def test_bash_acepta_la_sintaxis(script):
    subprocess.run(["bash", "-n", str(AQUI / script)], check=True)


@pytest.mark.parametrize("argumentos", [[], ["volar"]])
def test_demo_sin_orden_valida_dice_el_uso_y_sale_con_2(argumentos):
    r = subprocess.run([str(AQUI / "demo.sh"), *argumentos], capture_output=True, text=True)
    assert r.returncode == 2
    assert r.stderr.startswith("uso: demo.sh encender | apagar | estado | tunel")


def orden(carpeta: Path, nombre: str, cuerpo: str) -> None:
    """Una orden de mentira en `carpeta`: apunta su llamada en `$LLAMADAS` y corre `cuerpo`."""
    fichero = carpeta / nombre
    fichero.write_text(f'#!/bin/bash\necho "{nombre} $*" >>"$LLAMADAS"\n{cuerpo}')
    fichero.chmod(0o755)


#: Lo que da AWS cuando el agente de SSM aún no se ha registrado, y cuando faltan permisos.
SIN_REGISTRAR = ("An error occurred (InvalidInstanceId) when calling the SendCommand operation: "
                 "Instances [[i-0prueba]] not in a valid state for account 123456789012")
DENEGADO = ("An error occurred (AccessDeniedException) when calling the SendCommand operation: "
            "User: arn:aws:sts::123456789012:assumed-role/x is not authorized to perform: "
            "ssm:SendCommand")
PASAJERO = ("An error occurred (Throttling) when calling the DescribeDBInstances operation: "
            "Rate exceeded")


@pytest.fixture
def nube(tmp_path):
    """Un `pulumi` y un `aws` de mentira delante en el PATH; `$SSM` dice qué contesta
    send-command (`bien`, `sin_registrar`, `denegado`, `lento`: sin registrar las dos
    primeras veces y después la instancia contesta `Failed`, o `ejecutar`: corre la orden
    con `sh`, con `demo.instancia` en lugar de `/var/log` y de `/opt/boe-demo/repo`), y
    `sleep` no espera. Cada `aws` apunta en `$LLAMADAS.paginador` el `AWS_PAGER` que ve."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    orden(stubs, "pulumi", 'case "${@: -1}" in idInstancia) echo i-0prueba ;;'
                           ' idBase) echo base-prueba ;; region) echo eu-west-1 ;; esac\n')
    orden(stubs, "aws", f'''echo "[${{AWS_PAGER-sin definir}}]" >>"$LLAMADAS.paginador"
case "$*" in
  *describe-instances*) echo running ;;
  *describe-db-instances*)
    n=$(( $(cat "$LLAMADAS.nbase" 2>/dev/null || echo 0) + 1 )); echo "$n" >"$LLAMADAS.nbase"
    if [ "$n" = "$BASE_FALLA" ]; then echo "{PASAJERO}" >&2; exit 254; fi
    e=$(cat "$LLAMADAS.base" 2>/dev/null || echo "$BASE_ESTADO"); echo "$e"
    case "$e" in starting) echo available >"$LLAMADAS.base" ;;
                 stopping) echo stopped >"$LLAMADAS.base" ;; esac ;;
  *start-db-instance*) echo starting >"$LLAMADAS.base" ;;
  *stop-db-instance*)
    if [ -n "$PARADA_FALLA" ] && [ ! -f "$LLAMADAS.parada" ]; then
      touch "$LLAMADAS.parada"; echo "{PASAJERO}" >&2; exit 254
    fi
    echo stopping >"$LLAMADAS.base" ;;
  *send-command*)
    case "$SSM" in
      sin_registrar) echo "{SIN_REGISTRAR}" >&2; exit 254 ;;
      denegado) echo "{DENEGADO}" >&2; exit 254 ;;
      lento)
        n=$(( $(cat "$LLAMADAS.n" 2>/dev/null || echo 0) + 1 )); echo "$n" >"$LLAMADAS.n"
        if [ "$n" -le 2 ]; then echo "{SIN_REGISTRAR}" >&2; exit 254; fi ;;
      ejecutar)
        while [ "$1" != --parameters ]; do shift; done
        a=$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["commands"][0])' "$2")
        a=$(printf '%s' "$a" | sed "s|/var/log|$INSTANCIA|; s|/opt/boe-demo/repo|$INSTANCIA|")
        sh -c "$a" >"$LLAMADAS.salida" 2>&1 ;;
    esac
    echo cmd-1 ;;
  *get-command-invocation*)
    if [ "$SSM" = lento ]; then printf 'Failed\\t\\n'; exit 0; fi
    if [ "$SSM" = ejecutar ]; then printf 'Success\\t'; cat "$LLAMADAS.salida"; exit 0; fi
    printf 'Success\\tprimer arranque: terminado\\n' ;;
esac
''')
    orden(stubs, "sleep", "")
    orden(stubs, "docker", 'echo "web  | modelo listo"\n')
    llamadas = tmp_path / "llamadas"
    instancia = tmp_path / "instancia"
    instancia.mkdir()

    def demo(*argumentos, ssm="bien", base="available", base_falla="", parada_falla=""):
        entorno = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}",
                   "LLAMADAS": str(llamadas), "SSM": ssm, "INSTANCIA": str(instancia),
                   "BASE_ESTADO": base, "BASE_FALLA": base_falla,
                   "PARADA_FALLA": parada_falla}
        return subprocess.run([str(AQUI / "demo.sh"), *argumentos], capture_output=True,
                              text=True, env=entorno, timeout=60)

    demo.llamadas = llamadas
    demo.instancia = instancia
    return demo


def test_demo_lee_las_salidas_del_stack_demo_y_no_del_seleccionado(nube):
    r = nube("estado")
    assert r.returncode == 0, r.stderr
    assert [linea for linea in nube.llamadas.read_text().splitlines()
            if linea.startswith("pulumi ")] == [
        "pulumi stack output --stack demo idInstancia", "pulumi stack output --stack demo region",
        "pulumi stack output --stack demo idBase"]


def test_estado_con_el_agente_sin_registrar_dice_en_curso(nube):
    r = nube("estado", ssm="sin_registrar")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "instancia i-0prueba: running", "base base-prueba: available",
        "primer arranque: en curso (SSM aún no la ve)"]
    assert r.stderr == ""


def test_estado_con_otro_error_de_aws_lo_dice_y_falla(nube):
    r = nube("estado", ssm="denegado")
    assert r.returncode != 0
    assert DENEGADO in r.stderr
    assert "en curso" not in r.stdout


def test_estado_con_ssm_respondiendo_dice_lo_que_contesta_la_instancia(nube):
    r = nube("estado")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "Success\tprimer arranque: terminado"


def test_encender_cuando_la_web_contesta_dice_lista(nube):
    r = nube("encender")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "lista: demo.sh tunel"
    assert len([linea for linea in nube.llamadas.read_text().splitlines()
                if "send-command" in linea]) == 1


def test_encender_se_rinde_a_los_40_intentos_con_el_ultimo_error_de_aws(nube):
    r = nube("encender", ssm="denegado")
    assert r.returncode == 1
    assert r.stderr.splitlines() == [
        "no contestó en 20 min: demo.sh registro", "el último error de AWS:", DENEGADO]
    assert len([linea for linea in nube.llamadas.read_text().splitlines()
                if "send-command" in linea]) == 40


def test_encender_que_se_rinde_no_dice_un_error_de_aws_ya_pasado(nube):
    # Los primeros intentos, sin registrar; después SSM contesta y la web aún no: al rendirse
    # no hay error de AWS que decir, y el de los primeros no debe salir.
    r = nube("encender", ssm="lento")
    assert r.returncode == 1
    assert r.stderr.splitlines() == ["no contestó en 20 min: demo.sh registro"]


def aws_(nube) -> list[str]:
    return [linea for linea in nube.llamadas.read_text().splitlines() if linea.startswith("aws ")]


def test_encender_arranca_la_base_parada_antes_que_la_instancia(nube):
    r = nube("encender", base="stopped")
    assert r.returncode == 0, r.stderr
    assert "lista" in r.stdout
    llamadas = aws_(nube)
    base = next(i for i, linea in enumerate(llamadas) if "start-db-instance" in linea)
    instancia = next(i for i, linea in enumerate(llamadas) if "start-instances" in linea)
    assert base < instancia


def test_encender_con_la_base_disponible_no_la_arranca(nube):
    r = nube("encender", base="available")
    assert r.returncode == 0, r.stderr
    assert not [linea for linea in aws_(nube) if "start-db-instance" in linea]


def test_encender_deja_parar_la_base_que_se_esta_parando_y_luego_la_arranca(nube):
    r = nube("encender", base="stopping")
    assert r.returncode == 0, r.stderr
    assert len([linea for linea in aws_(nube) if "start-db-instance" in linea]) == 1


def test_apagar_para_la_instancia_y_despues_la_base(nube):
    r = nube("apagar", base="available")
    assert r.returncode == 0, r.stderr
    llamadas = aws_(nube)
    instancia = next(i for i, linea in enumerate(llamadas) if "stop-instances" in linea)
    base = next(i for i, linea in enumerate(llamadas) if "stop-db-instance" in linea)
    assert instancia < base


def test_encender_espera_a_la_base_que_arranca_sin_arrancarla_otra_vez(nube):
    r = nube("encender", base="starting")
    assert r.returncode == 0, r.stderr
    assert not [linea for linea in aws_(nube) if "start-db-instance" in linea]


def test_encender_sigue_si_aws_falla_una_vez_al_mirar_la_base(nube):
    # La primera mirada es la de antes de arrancar la instancia; la segunda, la del bucle.
    r = nube("encender", base="available", base_falla="2")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "lista: demo.sh tunel"


def test_apagar_espera_a_la_base_que_arranca_y_despues_la_para(nube):
    r = nube("apagar", base="starting")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[1:] == [
        "la base está en 'starting': espero a poder pararla (hasta 30 min)",
        "base parándose: sólo se pagan los discos"]
    assert len([linea for linea in aws_(nube) if "stop-db-instance" in linea]) == 1


@pytest.mark.parametrize("base", ["stopped", "stopping"])
def test_apagar_no_toca_una_base_ya_parada(nube, base):
    r = nube("apagar", base=base)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "base parada"
    assert not [linea for linea in aws_(nube) if "stop-db-instance" in linea]


def test_apagar_se_rinde_si_la_base_no_queda_disponible_en_30_min(nube):
    r = nube("apagar", base="modifying")
    assert r.returncode == 1
    assert r.stderr.splitlines() == [
        "la base sigue en 'modifying' tras 30 min: demo.sh apagar otra vez"]
    assert not [linea for linea in aws_(nube) if "stop-db-instance" in linea]


def test_apagar_sigue_si_aws_falla_una_vez_al_mirar_la_base(nube):
    # El error de AWS ya sale en la salida de errores: no se dice que espera a una base
    # en un estado que no existe.
    r = nube("apagar", base="available", base_falla="1")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "instancia parada", "base parándose: sólo se pagan los discos"]
    assert len([linea for linea in aws_(nube) if "stop-db-instance" in linea]) == 1


def test_apagar_vuelve_a_parar_la_base_si_la_primera_orden_falla(nube):
    r = nube("apagar", base="available", parada_falla="1")
    assert r.returncode == 0, r.stderr
    assert PASAJERO in r.stderr
    assert r.stdout.splitlines()[-1] == "base parándose: sólo se pagan los discos"
    assert len([linea for linea in aws_(nube) if "stop-db-instance" in linea]) == 2


def test_estado_dice_el_de_la_base(nube):
    r = nube("estado", base="stopped")
    assert r.returncode == 0, r.stderr
    assert "base base-prueba: stopped" in r.stdout


@pytest.mark.parametrize("puerto", ["0", "abc", "65536", "08080", "-1", "123456"])
def test_tunel_con_un_puerto_que_no_vale_sale_con_2_sin_llamar_a_nadie(nube, puerto):
    r = nube("tunel", puerto)
    assert r.returncode == 2
    assert f"el puerto local va de 1 a 65535, no '{puerto}'" in r.stderr
    assert "uso: demo.sh encender" in r.stderr
    assert not nube.llamadas.exists()


@pytest.mark.parametrize(("argumentos", "puerto"), [((), "8080"), (("1",), "1"),
                                                    (("65535",), "65535")])
def test_tunel_con_un_puerto_valido_abre_el_tunel(nube, argumentos, puerto):
    r = nube("tunel", *argumentos)
    assert r.returncode == 0, r.stderr
    sesion = [linea for linea in nube.llamadas.read_text().splitlines() if "start-session" in linea]
    assert len(sesion) == 1
    assert f'"localPortNumber":["{puerto}"]' in sesion[0]


def test_ninguna_llamada_a_aws_pagina_aunque_el_entorno_pida_less(nube, monkeypatch):
    monkeypatch.setenv("AWS_PAGER", "less")
    r = nube("estado")
    assert r.returncode == 0, r.stderr
    vistos = (nube.llamadas.parent / "llamadas.paginador").read_text().splitlines()
    # describe-instances, describe-db-instances, send-command, wait, get-command-invocation
    assert len(vistos) == 5
    assert set(vistos) == {"[]"}


#: Lo que `ollama pull` deja en `/var/log/boe-demo.log`.
PROGRESO = ["pulling manifest", "pulling 5a3e1f: 100% ▕████████▏ 1.9 GB",
            "verifying sha256 digest", "writing manifest"]


def test_registro_quita_el_progreso_de_ollama_pull_antes_de_las_50_lineas(nube):
    pasos = [f"paso {n}" for n in range(1, 61)]
    (nube.instancia / "boe-demo.log").write_text(
        "\n".join(pasos[:30] + PROGRESO * 30 + pasos[30:] + PROGRESO * 40) + "\n")
    r = nube("registro", ssm="ejecutar")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["Success\tpaso 11", *pasos[11:], "web  | modelo listo"]


def test_registro_con_solo_progreso_no_falla_y_sigue_con_la_web(nube):
    (nube.instancia / "boe-demo.log").write_text("\n".join(PROGRESO) + "\n")
    r = nube("registro", ssm="ejecutar")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["Success\tweb  | modelo listo"]


@pytest.fixture
def repo(tmp_path):
    """Un repositorio mínimo con `preparar.sh` en su sitio, una migración y, como el de
    verdad, `despliegue/datos/` y `despliegue/aws/salida/` fuera de git."""
    raiz = tmp_path / "repo"
    (raiz / "despliegue" / "aws").mkdir(parents=True)
    shutil.copy(AQUI / "preparar.sh", raiz / "despliegue" / "aws" / "preparar.sh")
    (raiz / "migraciones").mkdir()
    (raiz / "migraciones" / "0001_base.sql").write_text("SELECT 1;\n")
    (raiz / ".gitignore").write_text("despliegue/datos/\ndespliegue/aws/salida/\n")
    git = ["git", "-C", str(raiz), "-c", "user.name=prueba", "-c", "user.email=p@example.org",
           "-c", "commit.gpgsign=false"]
    subprocess.run(git[:3] + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "base"], check=True)
    return raiz


def preparar(repo, docker: str | None = None):
    """Corre `preparar.sh`; con `docker`, delante en el PATH va un `docker` de mentira
    que lee el volcado y corre ese cuerpo."""
    entorno = dict(os.environ)
    if docker is not None:
        stubs = repo.parent / "stubs"
        stubs.mkdir()
        orden(stubs, "docker", "cat >/dev/null\n" + docker)
        entorno.update(PATH=f"{stubs}:{entorno['PATH']}", LLAMADAS=str(repo.parent / "llamadas"))
    return subprocess.run(["bash", str(repo / "despliegue" / "aws" / "preparar.sh")],
                          capture_output=True, text=True, env=entorno, timeout=60)


def con_volcado(repo):
    (repo / "despliegue" / "datos").mkdir(parents=True)
    (repo / "despliegue" / "datos" / "boe_demo.dump").write_bytes(b"PGDMP de prueba")
    return repo


def test_preparar_se_niega_con_cambios_sin_confirmar(repo):
    (repo / "migraciones" / "0001_base.sql").write_text("SELECT 2;\n")
    r = preparar(repo)
    assert r.returncode == 2
    assert "sin confirmar" in r.stderr
    assert not (repo / "despliegue" / "aws" / "salida").exists()


def test_preparar_sin_volcado_dice_como_hacerlo(repo):
    r = preparar(repo)
    assert r.returncode == 2
    assert "pg_dump -Fc --exclude-table=chunk" in r.stderr
    assert not (repo / "despliegue" / "aws" / "salida").exists()


def test_preparar_si_docker_no_lee_el_volcado_lo_dice_y_no_lo_llama_viejo(repo):
    r = preparar(con_volcado(repo), docker='echo "Cannot connect to the Docker daemon" >&2\n'
                                           "exit 1\n")
    assert r.returncode == 2
    assert "no pude leer el volcado" in r.stderr
    assert "Cannot connect to the Docker daemon" in r.stderr
    assert "el volcado no tiene" not in r.stderr
    assert not (repo / "despliegue" / "aws" / "salida").exists()


def test_preparar_con_un_volcado_viejo_dice_que_es_anterior_al_codigo(repo):
    r = preparar(con_volcado(repo), docker="printf '0000_anterior\\t2026-01-01\\n'\n")
    assert r.returncode == 2
    assert "el volcado no tiene 0001_base: es anterior al código" in r.stderr
    assert "no pude leer" not in r.stderr
    assert not (repo / "despliegue" / "aws" / "salida").exists()


def test_preparar_con_la_ultima_migracion_deja_bundle_y_revision(repo):
    r = preparar(con_volcado(repo), docker="printf '0001_base\\t2026-10-01\\n'\n")
    assert r.returncode == 0, r.stderr
    salida = repo / "despliegue" / "aws" / "salida"
    cabeza = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                            capture_output=True, text=True).stdout.strip()
    assert (salida / "REVISION").read_text().strip() == cabeza
    subprocess.run(["git", "-C", str(repo), "bundle", "verify", str(salida / "boe-agent.bundle")],
                   check=True, capture_output=True)
    assert r.stdout.strip() == f"listo: bundle de {cabeza}, volcado con 0001_base"
    # La orden que lee el volcado, entera: sin `--pull never` descargaría una imagen.
    assert (repo.parent / "llamadas").read_text().splitlines() == [
        "docker run --rm -i --pull never pgvector/pgvector:pg16 pg_restore --data-only"
        " --table=migracion -f -"]
