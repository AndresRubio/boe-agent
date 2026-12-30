"""The packaged demo passes `web` what `commands.web` reads, and names the model of today's prompt
fingerprint. The files are read as text, since the project has no YAML reader."""

import re
from pathlib import Path

from boe_agent.commands import web
from boe_agent.chat import instructions

DEPLOY_DIR = Path(__file__).parents[2] / "deploy"
COMPOSE = DEPLOY_DIR / "docker-compose.demo.yml"
README = DEPLOY_DIR / "README.md"

#: The chat's limits. All are optional: empty, `commands.web` uses its default.
LIMITS = ("BOE_DEMO_MAX_COST", "BOE_DEMO_QUESTIONS_PER_MINUTE",
          "BOE_DEMO_QUESTIONS_PER_DAY", "BOE_DEMO_IP_HEADER")


def service_environment(text: str, service: str) -> dict[str, str]:
    """The keys and values of `environment:` in `service`, with the indentation of
    `docker-compose.demo.yml` (two spaces per level)."""
    lines = text.splitlines()
    start = lines.index(f"  {service}:")
    environment: dict[str, str] = {}
    inside = False
    for line in lines[start + 1:]:
        if line.strip() == "" or line.lstrip().startswith("#"):
            continue
        indentation = len(line) - len(line.lstrip(" "))
        if indentation <= 2:
            break                       # the next service or the end of `services`
        if indentation == 4:
            inside = line.strip() == "environment:"
            continue
        if inside and indentation == 6:
            key, value = line.strip().split(": ", 1)
            environment[key] = value
    return environment


def test_the_compose_reader_sees_each_services_environment():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "POSTGRES_DB" in service_environment(text, "db")
    assert "POSTGRES_DB" not in service_environment(text, "web")
    assert "BOE_DEMO_CHAT_DSN" in service_environment(text, "web")


def test_web_receives_every_variable_commands_web_reads():
    """A variable compose does not pass never reaches the container, even if it is set in the shell."""
    source = Path(web.__file__).read_text(encoding="utf-8")
    read_by_web = set(re.findall(r'"(BOE_DEMO_[A-Z_]+)"', source))
    assert set(LIMITS) <= read_by_web
    environment = service_environment(COMPOSE.read_text(encoding="utf-8"), "web")
    assert read_by_web - set(environment) == set()


def test_limits_pass_empty_when_not_set():
    environment = service_environment(COMPOSE.read_text(encoding="utf-8"), "web")
    assert {v: environment.get(v) for v in LIMITS} == {v: "${" + v + ":-}" for v in LIMITS}
    empty = dict.fromkeys(LIMITS, "")
    assert web.environment_limits(empty) == web.environment_limits({})


def test_the_default_model_is_that_of_todays_fingerprint():
    environment = service_environment(COMPOSE.read_text(encoding="utf-8"), "web")
    assert environment["BOE_DEMO_MODEL"] == (
        "${BOE_DEMO_MODEL:-" + instructions.baked_name("gemma4:latest", instructions.FINGERPRINT)
        + "}")


def test_the_readme_bakes_and_names_todays_fingerprint_model():
    text = README.read_text(encoding="utf-8")
    model = instructions.baked_name("gemma4:latest", instructions.FINGERPRINT)
    (create,) = [line for line in text.splitlines() if line.startswith("ollama create ")]
    assert create.split()[2] == model
    assert set(re.findall(r"boe-demo-gemma4:[0-9a-f]{12}", text)) == {model}
