"""The baked model's name carries the fingerprint of `instructions.py`, and `infra.MODEL` is that
name. The root suite compares it with `instructions.baked_name` (`tests/guards/test_aws_model.py`),
because this project does not import `boe_agent`."""

import re
from pathlib import Path

import pytest

import infra
import model_name

TEST_FINGERPRINT = "0123456789ab"


def source_with(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "instructions.py"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_root_comes_from_the_file_location_not_the_current_directory():
    assert model_name.ROOT == Path(__file__).resolve().parents[3]
    assert model_name.FINGERPRINT_SOURCE.is_file()


def test_the_model_name_ends_in_the_fingerprint_the_code_declares():
    text = model_name.FINGERPRINT_SOURCE.read_text(encoding="utf-8")
    (fingerprint,) = re.findall(r'^FINGERPRINT = "([0-9a-f]{12})"$', text, re.MULTILINE)
    assert infra.MODEL == f"boe-demo-qwen25coder3b:{fingerprint}"
    assert infra.BASE_MODEL == "qwen2.5-coder:3b"


def test_it_reads_the_fingerprint_from_the_given_source(tmp_path):
    source = source_with(tmp_path, f'#: the fingerprint\nFINGERPRINT = "{TEST_FINGERPRINT}"\nOTHER = 1\n')
    assert model_name.read_fingerprint(source) == TEST_FINGERPRINT
    assert model_name.baked_model("qwen2.5-coder:3b", source) == (
        f"boe-demo-qwen25coder3b:{TEST_FINGERPRINT}")


@pytest.mark.parametrize("text", [
    "OTHER = 1\n",                                  # no such line
    'FINGERPRINT = "0123456789a"\n',                # 11 characters
    'FINGERPRINT = "0123456789abc"\n',              # 13
    'FINGERPRINT = "0123456789AB"\n',               # upper case
    "FINGERPRINT = '0123456789ab'\n",               # single quotes
    '    FINGERPRINT = "0123456789ab"\n',           # indented
    'FINGERPRINT = "0123456789ab"  # x\n',          # something after it
])
def test_a_line_that_is_not_exactly_the_fingerprint_raises(tmp_path, text):
    with pytest.raises(ValueError, match="FINGERPRINT"):
        model_name.read_fingerprint(source_with(tmp_path, text))


def test_two_fingerprint_lines_raise(tmp_path):
    text = f'FINGERPRINT = "{TEST_FINGERPRINT}"\nFINGERPRINT = "ba9876543210"\n'
    with pytest.raises(ValueError, match="found 2"):
        model_name.read_fingerprint(source_with(tmp_path, text))


def test_a_missing_source_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        model_name.read_fingerprint(tmp_path / "missing.py")


@pytest.mark.parametrize(("base", "expected"), [
    ("qwen2.5-coder:3b", "boe-demo-qwen25coder3b:0123456789ab"),
    ("gemma4:latest", "boe-demo-gemma4:0123456789ab"),
    ("Gemma4", "boe-demo-gemma4:0123456789ab"),
])
def test_the_name_drops_latest_signs_and_capitals(base, expected):
    assert model_name.baked_name(base, TEST_FINGERPRINT) == expected
