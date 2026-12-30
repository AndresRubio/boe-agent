"""The demo's compose files on AWS: the base one plus `compose.aws.yml`, with and without
`compose.cloudwatch.yml`. Only `docker compose config`, which starts and downloads nothing."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import infra

DEPLOY_DIR = Path(__file__).resolve().parents[2]
GIB = 1024**3

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="no docker")


#: Docker's rotated log: 5 files of 10 MB per container.
ROTATION = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}
#: What the boot writes to keys.env, less the region, which CloudWatch needs.
KEYS = (f"BOE_DEMO_MODEL={infra.MODEL}\nBOE_DEMO_DB_HOST=database.test\n"
        "BOE_DEMO_PAGES_PASSWORD=cp\nBOE_DEMO_CHAT_PASSWORD=cc\n")


def compose(env_file: Path, *files: str) -> subprocess.CompletedProcess:
    """`docker compose config` over the base file, `compose.aws.yml` and `files`."""
    paths = ["docker-compose.demo.yml", "compose.aws.yml", *files]
    return subprocess.run(
        ["docker", "compose", "--env-file", str(env_file),
         *[a for f in paths for a in ("-f", str(DEPLOY_DIR / f))], "config", "--format", "json"],
        capture_output=True, text=True)


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    env_file = tmp_path_factory.mktemp("compose") / "keys.env"
    env_file.write_text(KEYS + "BOE_DEMO_REGION=eu-west-1\n")
    return env_file


@pytest.fixture(scope="module", params=["without_cloudwatch", "with_cloudwatch"])
def services(request, keys):
    """Both merges the instance runs."""
    extra = ("compose.cloudwatch.yml",) if request.param == "with_cloudwatch" else ()
    r = compose(keys, *extra)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["services"]


def test_there_are_three_services(services):
    assert sorted(services) == ["db", "ollama", "web"]


def test_no_port_leaves_localhost(services):
    for name, service in services.items():
        for port in service.get("ports") or []:
            # `.get`: a short port ("8000:8000") has no host_ip and has to fail with its name.
            assert port.get("host_ip") == "127.0.0.1", name
    assert not services["ollama"].get("ports")


def test_ollama_and_web_restart_on_their_own(services):
    # `db` stays in the base file for the Mac and does not start on AWS.
    assert {n: services[n].get("restart") for n in ("ollama", "web")} == {
        "ollama": "unless-stopped", "web": "unless-stopped"}


def test_what_runs_on_aws_fits_in_7_gib(services):
    limits = {n: int(services[n]["mem_limit"]) for n in ("ollama", "web")}
    assert limits == {"ollama": 4 * GIB, "web": 1 * GIB}
    assert sum(limits.values()) <= 7 * GIB


def test_the_web_talks_to_the_instance_ollama_and_waits_for_it(services):
    web = services["web"]
    assert web["environment"]["BOE_DEMO_MODEL_URL"] == "http://ollama:11434"
    assert web["environment"]["BOE_DEMO_MODEL"] == infra.MODEL
    assert web["depends_on"]["ollama"]["condition"] == "service_healthy"


def test_the_web_talks_to_rds_over_tls_checking_the_certificate(services):
    web = services["web"]
    tls = "sslmode=verify-full&sslrootcert=/certificates/rds-ca.pem"
    assert web["environment"]["BOE_DEMO_PAGES_DSN"] == (
        f"postgresql://boe_demo_pages:cp@database.test:5432/boe?{tls}")
    assert web["environment"]["BOE_DEMO_CHAT_DSN"] == (
        f"postgresql://boe_demo_chat:cc@database.test:5432/boe?{tls}")
    assert [(v["type"], v["source"], v["target"], v.get("read_only")) for v in web["volumes"]] == [
        ("bind", "/opt/boe-demo/rds-ca.pem", "/certificates/rds-ca.pem", True)]


def test_ollama_is_the_measured_version_and_keeps_its_models(services):
    ollama = services["ollama"]
    assert ollama["image"] == "ollama/ollama:0.35.1"
    # A named volume, which survives `up` and `rm`.
    assert [(v["type"], v["source"], v["target"]) for v in ollama["volumes"]] == [
        ("volume", "ollama_models", "/root/.ollama")]


def test_ollama_is_healthy_when_ollama_list_answers(services):
    assert services["ollama"]["healthcheck"]["test"] == ["CMD", "ollama", "list"]


def test_the_readme_never_brings_the_web_up_with_its_database(services):
    # compose.aws.yml cannot remove the web's dependency on `db`, so an `up` of the web without
    # --no-deps would start the database container on the instance.
    assert "db" in services["web"]["depends_on"]
    text = (DEPLOY_DIR / "aws" / "README.md").read_text(encoding="utf-8")
    ups = re.findall(r"\bup\b[^\n`]*\bweb\b", text)
    assert ups
    assert all("--no-deps" in up for up in ups), ups


def test_without_cloudwatch_ollama_and_web_rotate_their_log(keys):
    r = compose(keys)
    assert r.returncode == 0, r.stderr
    services = json.loads(r.stdout)["services"]
    assert {n: services[n].get("logging") for n in ("ollama", "web")} == {
        "ollama": ROTATION, "web": ROTATION}


def test_with_cloudwatch_the_web_writes_to_the_group_and_ollama_rotates(keys):
    r = compose(keys, "compose.cloudwatch.yml")
    assert r.returncode == 0, r.stderr
    services = json.loads(r.stdout)["services"]
    # With another driver, Compose does not merge the options of compose.aws.yml.
    assert services["web"]["logging"] == {"driver": "awslogs", "options": {
        "awslogs-group": infra.LOG_GROUP, "awslogs-region": "eu-west-1",
        "mode": "non-blocking", "max-buffer-size": "1m"}}
    assert services["ollama"]["logging"] == ROTATION


def test_with_cloudwatch_and_no_region_compose_refuses_and_names_it(tmp_path):
    env_file = tmp_path / "keys.env"
    env_file.write_text(KEYS)
    r = compose(env_file, "compose.cloudwatch.yml")
    assert r.returncode != 0
    assert "BOE_DEMO_REGION is missing from keys.env" in r.stderr


def test_without_cloudwatch_the_region_is_not_needed(tmp_path):
    env_file = tmp_path / "keys.env"
    env_file.write_text(KEYS)
    r = compose(env_file)
    assert r.returncode == 0, r.stderr
