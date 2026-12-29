"""The Mac's compose files publish their ports on 127.0.0.1 only: 5433 and 5434 have superusers whose
passwords are in the repository.

The files are read as text, since the project has no YAML reader. The reader understands a block list
and refuses any other form, so that a port written another way is not skipped."""

from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
LOCAL_COMPOSE_FILES = (ROOT / "docker-compose.yml", ROOT / "deploy" / "docker-compose.demo.yml")


def published_ports(text: str) -> list[str]:
    """Each entry of each `ports:` list, without the dash or the quotes.

    Raises `ValueError` at a `ports:` with something after it on its line, or with no entry
    below."""
    ports: list[str] = []
    ports_indent: int | None = None
    entries = 0

    def close(number: int) -> None:
        if ports_indent is not None and entries == 0:
            raise ValueError(f"line {number}: a `ports:` without block entries")

    for number, line in enumerate(text.splitlines(), start=1):
        content = line.strip()
        if content == "" or content.startswith("#"):
            continue
        indentation = len(line) - len(line.lstrip(" "))
        if content.startswith("ports:"):
            if content != "ports:":
                raise ValueError(f"line {number}: something follows `ports:`: {content!r}")
            ports_indent, entries = indentation, 0
            continue
        if ports_indent is not None and indentation >= ports_indent and content.startswith("- "):
            ports.append(content[2:].strip().strip("\"'"))
            entries += 1
            continue
        close(number)
        ports_indent = None
    close(len(text.splitlines()))
    return ports


def test_the_reader_sees_each_services_ports():
    text = (
        "services:\n  db:\n    ports:\n\n      # note\n      - \"127.0.0.1:1:2\"\n"
        "    environment:\n      A: b\n  web:\n    ports:\n      - 3:4\n"
    )
    assert published_ports(text) == ["127.0.0.1:1:2", "3:4"]


def test_the_reader_sees_the_list_at_the_level_of_ports():
    text = "services:\n  db:\n    ports:\n    - \"5433:5432\"\n    environment:\n      A: b\n"
    assert published_ports(text) == ["5433:5432"]


def test_the_reader_closes_the_list_at_a_less_indented_dash():
    text = "- db:\n    ports:\n      - 1:2\n- web\n"
    assert published_ports(text) == ["1:2"]


@pytest.mark.parametrize("line", ('ports: ["5433:5432"]', "ports:  # note"))
def test_the_reader_refuses_a_ports_with_something_after_it(line):
    text = f"services:\n  db:\n    image: x\n  web:\n    {line}\n      - \"5433:5432\"\n"
    with pytest.raises(ValueError, match="something follows"):
        published_ports(text)


@pytest.mark.parametrize("text", (
    "services:\n  db:\n    ports:\n    environment:\n      A: b\n  web:\n    ports:\n      - 1:2\n",
    "services:\n  web:\n    ports:\n      - 1:2\n  db:\n    ports:\n",
), ids=("in-the-middle", "at-the-end"))
def test_the_reader_refuses_a_ports_without_entries(text):
    with pytest.raises(ValueError, match="without block entries"):
        published_ports(text)


@pytest.mark.parametrize("compose", LOCAL_COMPOSE_FILES, ids=lambda path: path.name)
def test_every_port_is_published_on_localhost_only(compose):
    ports = published_ports(compose.read_text(encoding="utf-8"))
    assert ports, f"{compose.name} publishes no port: the reader no longer understands it"
    assert [p for p in ports if not p.startswith("127.0.0.1:")] == []
