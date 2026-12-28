"""El script del primer arranque (diseño 2026-10-13-demo-aws §4, §9)."""

import json
import re
import subprocess
import sys

import pytest

import infra

VALORES = {"bucket": "boe-demo-x", "region": "eu-west-1", "modelo": infra.MODELO,
           "modelo_base": infra.MODELO_BASE, "revision": "abc123",
           "base": "base-prueba.x", "id_base": "base-prueba", "secreto": "arn:prueba:secreto"}


def test_no_queda_ninguna_marca_y_bash_lo_acepta(tmp_path):
    script = infra.renderizar_arranque(**VALORES)
    assert "@@" not in script
    # Cada valor en su variable: dos marcas cruzadas también dejarían el texto sin `@@`.
    lineas = script.splitlines()
    for linea in ('BUCKET="boe-demo-x"', 'REGION="eu-west-1"', f'MODELO="{infra.MODELO}"',
                  f'MODELO_BASE="{infra.MODELO_BASE}"', "# Revisión del código: abc123",
                  'BASE="base-prueba.x"', 'ID_BASE="base-prueba"', 'SECRETO="arn:prueba:secreto"'):
        assert linea in lineas, linea
    fichero = tmp_path / "arranque.sh"
    fichero.write_text(script)
    subprocess.run(["bash", "-n", str(fichero)], check=True)


def test_una_marca_sin_rellenar_es_un_error(monkeypatch, tmp_path):
    plantilla = tmp_path / "p.sh"
    plantilla.write_text(infra.PLANTILLA.read_text() + "\n# @@OTRA@@\n")
    monkeypatch.setattr(infra, "PLANTILLA", plantilla)
    with pytest.raises(ValueError, match="marca"):
        infra.renderizar_arranque(**VALORES)


def test_ninguna_clave_viaja_en_el_script():
    script = infra.renderizar_arranque(**VALORES)
    # Las dos de la web salen de openssl en la instancia; ningún valor fijo las precede.
    for clave in ("BOE_DEMO_CLAVE_PAGINAS", "BOE_DEMO_CLAVE_CHAT"):
        assert re.findall(rf"{clave}=(\S+)", script) == ["$(openssl"]
    # La del administrador no se genera ni se guarda: se lee del secreto de RDS.
    assert "BOE_DEMO_CLAVE_ADMIN" not in script
    assert re.findall(r"PGPASSWORD=(\S+)", script) == ["$(printf"]


def test_la_clave_sale_del_json_del_secreto_con_el_python_de_verdad():
    # El arnés de Ubuntu cambia python3 por uno de mentira: aquí corre el código tal cual.
    script = infra.renderizar_arranque(**VALORES)
    codigos = re.findall(r"python3 -c '([^']*)'", script)
    assert len(codigos) == 1
    secreto = json.dumps({"username": "boe", "password": "a$b!c#d%e"})
    salida = subprocess.run([sys.executable, "-c", codigos[0]], input=secreto,
                            capture_output=True, text=True, check=True).stdout
    assert salida == "a$b!c#d%e\n"


def test_la_base_esta_lista_antes_que_la_web_y_la_huella_va_al_final():
    script = infra.renderizar_arranque(**VALORES)
    orden = [script.index(paso) for paso in (
        "if ! base_disponible; then", "pg_restore --exit-on-error", "roles_demo.sh",
        "funciones de pg_catalog que PUBLIC", "COMMENT ON DATABASE boe",
        "up -d --wait --wait-timeout 900 ollama", "ollama pull", "run --rm --no-deps -T web",
        "ollama create", "up -d --no-deps web", 'touch "$RAIZ/LISTO"')]
    assert orden == sorted(orden)


def test_la_copia_con_vistas_sin_llenar_se_rechaza_antes_del_vacuum():
    script = infra.renderizar_arranque(**VALORES)
    orden = [script.index(paso) for paso in (
        "pg_restore --exit-on-error", "FROM pg_matviews WHERE schemaname = 'public'"
        " AND NOT ispopulated) THEN RAISE EXCEPTION", "-c 'VACUUM (ANALYZE)'")]
    assert orden == sorted(orden)


def test_compose_nunca_arranca_db():
    script = infra.renderizar_arranque(**VALORES)
    assert not re.search(r"\bup\b[^\n]*\bdb\b", script)


def test_para_si_el_prompt_cambio():
    script = infra.renderizar_arranque(**VALORES)
    assert 'if [ "$NOMBRE" != "$MODELO" ]; then' in script


def test_aws_esta_en_el_path_antes_de_usarlo():
    # cloud-init puede no traer /snap/bin en el PATH, y `aws` viene de un snap.
    script = infra.renderizar_arranque(**VALORES)
    assert script.index('export PATH="$PATH:/snap/bin"') < script.index("command -v aws")


def test_reintenta_lo_que_sale_a_la_red():
    script = infra.renderizar_arranque(**VALORES)
    lineas = [linea.strip() for linea in script.splitlines()]
    for orden in ("aws s3 cp", "ollama pull", "apt-get update", "apt-get -o", "snap install",
                  "build web", "curl -fsS", "aws secretsmanager"):
        usos = [linea for linea in lineas if orden in linea and not linea.startswith("#")]
        # `reintentar` al principio de la línea o de un `NOMBRE=$(…)`, y la orden en esa
        # misma llamada: sin `;`, `|` ni `&` que la separen.
        reintentada = re.compile(rf"(?:[A-Z_]+=\$\()?reintentar [^;|&]*{re.escape(orden)}")
        assert usos and all(reintentada.match(linea) for linea in usos), orden
    assert sum("aws s3 cp" in linea for linea in lineas) == 2


def test_ninguna_tuberia_acaba_en_grep():
    # `cmd | grep -q` sale al primer acierto: SIGPIPE en cmd y, con pipefail, un `if` falso.
    script = infra.renderizar_arranque(**VALORES)
    assert not re.search(r"\|\s*grep\b", script)


@pytest.mark.parametrize(("aciertos_en", "rc", "fallos"), [(3, 0, 2), (None, 1, 5)])
def test_reintentar_repite_y_se_rinde_bajo_set_e(tmp_path, aciertos_en, rc, fallos):
    script = infra.renderizar_arranque(**VALORES)
    funcion = re.search(r"^reintentar\(\) \{\n.*?^\}\n", script, re.S | re.M).group(0)
    contador = tmp_path / "intentos"
    orden = tmp_path / "orden.sh"
    # Una orden de fuera (no una función de bash): acierta al intento `aciertos_en`.
    orden.write_text(f'n=$(( $(cat {contador} 2>/dev/null || echo 0) + 1 )); echo $n >{contador}\n'
                     f'[ "$n" -ge {aciertos_en or 99} ]\n')
    prueba = tmp_path / "prueba.sh"
    prueba.write_text("set -euo pipefail\nsleep() { :; }\n" + funcion
                      + f"reintentar bash {orden}\necho SIGUE\n")
    r = subprocess.run(["bash", str(prueba)], capture_output=True, text=True)
    assert r.returncode == rc
    assert r.stderr.count("falló (") == fallos
    assert ("SIGUE" in r.stdout) == (rc == 0)


def test_toda_orden_de_compose_pasa_por_compose_sh():
    # Un `up` con otros ficheros recrearía la web con otro registro (diseño
    # 2026-10-29-registro-cloudwatch §5). Sólo queda la comprobación de la instalación.
    script = infra.renderizar_arranque(**VALORES)
    assert [linea.strip() for linea in script.splitlines() if "docker compose" in linea] == [
        "if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1 \\"]
    assert 'C="$REPO/despliegue/aws/compose.sh"' in script.splitlines()


def test_el_interruptor_se_escribe_antes_de_la_primera_orden_de_compose():
    script = infra.renderizar_arranque(**VALORES)
    assert script.index('if [ ! -f "$RAIZ/cloudwatch" ]; then') < script.index('"$C" build web')
