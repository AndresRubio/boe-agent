"""The AWS demo's model carries today's prompt fingerprint, and no live deployment file names a model
with another one. Otherwise the first boot on AWS stops ("the prompt changed").

It is checked here because `deploy/aws` is a separate uv project and the prompt can change without
running its suite. `deploy/aws/model_name.py` is loaded by its path, since `infra.py` imports
`pulumi`, which this suite does not install."""

import importlib.util
import re
from pathlib import Path

import pytest

from boe_agent.chat import instructions

ROOT = Path(__file__).resolve().parents[2]
DEPLOY_DIR = ROOT / "deploy"
AWS_BASE = "qwen2.5-coder:3b"
#: A baked model with its fingerprint: `boe-demo-<base without punctuation>:<12 hex>`.
TAG = re.compile(r"boe-demo-[a-z0-9]+:([0-9a-f]{12})\b")


def load_model_name():
    path = DEPLOY_DIR / "aws" / "model_name.py"
    spec = importlib.util.spec_from_file_location("aws_model_name", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def live_files() -> list[Path]:
    """The READMEs, the code of `deploy/aws` and the compose files. The AWS `tests/` are left out:
    their `OTHER_MODEL` fakes another prompt."""
    aws = DEPLOY_DIR / "aws"
    return sorted({
        aws / "README.md", DEPLOY_DIR / "README.md", *aws.glob("*.py"), *aws.glob("*.sh*"),
        *DEPLOY_DIR.glob("*.yml")})


def foreign_tags(text: str, fingerprint: str) -> list[str]:
    """The `boe-demo-...:<12 hex>` tags in `text` that do not end in `fingerprint`."""
    return [e.group(0) for e in TAG.finditer(text) if e.group(1) != fingerprint]


def test_the_aws_model_is_the_baked_name_of_todays_fingerprint():
    model_name = load_model_name()
    assert model_name.BASE_MODEL == AWS_BASE
    assert model_name.baked_model() == instructions.baked_name(
        AWS_BASE, instructions.FINGERPRINT)


def test_the_fingerprint_aws_reads_is_the_imported_modules():
    assert load_model_name().read_fingerprint() == instructions.FINGERPRINT


def test_no_live_deploy_file_names_a_model_of_another_fingerprint():
    foreign = {f.relative_to(ROOT).as_posix(): foreign_tags(
        f.read_text(encoding="utf-8"), instructions.FINGERPRINT) for f in live_files()}
    assert {file: e for file, e in foreign.items() if e} == {}, (
        f"today's fingerprint is {instructions.FINGERPRINT}: change those tags")


def test_the_search_sees_the_files_and_the_tags():
    names = {f.relative_to(ROOT).as_posix() for f in live_files()}
    assert {"deploy/README.md", "deploy/aws/README.md", "deploy/aws/infra.py",
            "deploy/aws/boot.sh.template", "deploy/aws/demo.sh",
            "deploy/docker-compose.demo.yml", "deploy/compose.aws.yml"} <= names
    assert all(f.is_file() for f in live_files())
    text = (DEPLOY_DIR / "README.md").read_text(encoding="utf-8")
    assert TAG.search(text) is not None


@pytest.mark.parametrize(("text", "foreign"), [
    ("`boe-demo-qwen25coder3b:3ef39f777eb8`", ["boe-demo-qwen25coder3b:3ef39f777eb8"]),
    ("ollama create boe-demo-gemma4:6e4150687978 -f x", ["boe-demo-gemma4:6e4150687978"]),
    ("boe-demo-gemma4:a4e4116658fd", []),                       # the one asked for
    ("the fingerprint became `6e4150687978`", []),              # no prefix
    ("boe-demo-x and boe-demo-gemma4:latest", []),              # no fingerprint
])
def test_the_pattern_sees_only_prefixed_tags(text, foreign):
    assert foreign_tags(text, "a4e4116658fd") == foreign
