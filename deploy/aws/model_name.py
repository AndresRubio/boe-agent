"""The name of the baked model the instance creates on its first boot, equal to
`boe_agent.chat.instructions.baked_name(BASE_MODEL, FINGERPRINT)`.

It reads the text of `instructions.py`, because this uv project does not depend on
`boe_agent`. It does not import `pulumi`, because the root suite loads this file by its path
to compare both names."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FINGERPRINT_SOURCE = ROOT / "src" / "boe_agent" / "chat" / "instructions.py"
BASE_MODEL = "qwen2.5-coder:3b"

_FINGERPRINT_LINE = re.compile(r'^FINGERPRINT = "([0-9a-f]{12})"$', re.MULTILINE)


def read_fingerprint(source: Path = FINGERPRINT_SOURCE) -> str:
    """The fingerprint in the line `FINGERPRINT = "<12 hex>"` of `source`. Raises `ValueError`
    unless that line appears exactly once."""
    matches = _FINGERPRINT_LINE.findall(source.read_text(encoding="utf-8"))
    if len(matches) != 1:
        raise ValueError(f'{source}: expected one line FINGERPRINT = "<12 hex>", found '
                         f"{len(matches)}")
    return matches[0]


def baked_name(base: str, fingerprint: str) -> str:
    """`boe-demo-<base in lower case, without :latest or punctuation>:<fingerprint>`, the same
    rule as `instructions.baked_name`."""
    clean = re.sub(r"[^a-z0-9]", "", base.lower().removesuffix(":latest"))
    return f"boe-demo-{clean}:{fingerprint}"


def baked_model(base: str = BASE_MODEL, source: Path = FINGERPRINT_SOURCE) -> str:
    """The baked name of `base` with the fingerprint `source` declares today."""
    return baked_name(base, read_fingerprint(source))
