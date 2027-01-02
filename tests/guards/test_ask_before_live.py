"""`scripts/ask_before_live.py`, the hook that makes Claude Code ask the owner before a live command.

Its list is the `live` tags of docs/commands.md, so these tests also hold that page to the entry
points that exist. Nothing here runs any of the commands: the hook only reads their text.
"""

import importlib.util
import itertools
import json
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ask_before_live.py"
RUN = "uv run python -m boe_agent.commands."

_spec = importlib.util.spec_from_file_location("ask_before_live", SCRIPT)
assert _spec is not None and _spec.loader is not None
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

TAGS = hook.read_tags((ROOT / "docs" / "commands.md").read_text(encoding="utf-8"))


def _entry_points(folder: str) -> set[str]:
    return {p.stem for p in (ROOT / folder).glob("*.py")
            if re.search(r'^if __name__ == "__main__":$', p.read_text(encoding="utf-8"), re.MULTILINE)}


def test_the_page_tags_exactly_the_entry_points():
    """A renamed or new command with no row here would be unknown to the hook."""
    commands = _entry_points("src/boe_agent/commands")
    fixtures = _entry_points("tests/fixtures")
    assert commands and fixtures
    assert {module for module, _ in TAGS} == commands | {f"tests.fixtures.{name}" for name in fixtures}


def test_the_live_commands_are_these():
    """A tag that loses its `live` by mistake would silence the hook, so the list is written twice."""
    assert {key for key, is_live in TAGS.items() if is_live} == {
        ("taxonomies", ""), ("ingest_day", ""), ("sweep", ""), ("fetch_boe", ""),
        ("fetch_boe", "--re-observe"), ("sweep_boe", ""), ("queue", "process"),
        ("reconcile", ""), ("pipeline", ""), ("tests.fixtures.capture_boe_days", ""),
        ("tests.fixtures.capture_grant_populations", "capture"),
        ("tests.fixtures.capture_large_beneficiaries", "capture"),
        ("tests.fixtures.measure_boe_responses", ""),
    }


def test_one_live_row_is_enough():
    """Two rows can describe the same call. The later one must not hide that the first is live."""
    page = "| `x 2025-01-01` | live, writes | A |\n| `x 2025-01-01 2025-01-31` | writes | B |\n"
    assert hook.read_tags(page) == {("x", ""): True}


@pytest.mark.parametrize("command", [
    RUN + "taxonomies",
    RUN + "ingest_day 2026-09-03",
    RUN + "sweep 2026-09-01 2026-09-12",
    RUN + "sweep_boe 2025-01-01 2025-01-31 --re-observe",
    RUN + "fetch_boe 2025-03-12",
    RUN + "fetch_boe --re-observe 2025-03-12",
    RUN + "queue process bdns --max 31",
    RUN + "reconcile 2025",
    RUN + "pipeline",
    RUN + "sweep --help 2026-09-01",
    # Text programs that launch what they are given.
    "find . -name x -exec " + RUN + "taxonomies \\;",
    "find . -name x -ok sh -c '" + RUN + "taxonomies' \\;",
    "find . -name x -okdir " + RUN + "taxonomies \\;",
    "find . -name x -execdir " + RUN + "taxonomies \\;",
    "git bisect run uv run pytest -m network",
    "git rebase -x 'uv run pytest -m network' main",
    "git rebase --exec '" + RUN + "taxonomies' main",
    "git rebase --exec='uv run pytest -m network' main",
    "git submodule foreach '" + RUN + "taxonomies'",
    "awk 'BEGIN { system(\"" + RUN + "taxonomies\") }'",
    "perl -e 'system(\"" + RUN + "taxonomies\")'",
    "perl -e 'exec \"" + RUN + "taxonomies\"'",
    "perl -e 'alarm shift; exec @ARGV' 60 " + RUN + "taxonomies",
    # The output of a text program, run as a command.
    "eval \"$(echo " + RUN + "taxonomies)\"",
    "eval $(echo " + RUN + "taxonomies)",
    "bash -c \"$(echo " + RUN + "taxonomies)\"",
    "bash -c $(echo " + RUN + "taxonomies)",
    "eval \"`echo " + RUN + "taxonomies`\"",
    "bash -c \"$(cat <<'E'\n" + RUN + "taxonomies\nE\n)\"",
    "docker exec app sh -c \"$(echo " + RUN + "taxonomies)\"",
    "$(echo " + RUN + "taxonomies)",
    "\"$(echo " + RUN + "taxonomies)\"",
    # A command that only starts with a substitution.
    "caffeinate -i bash -c \"$(which uv) run pytest -m network\"",
    "tmux new-session -d -s x \"$(pwd)/.venv/bin/python -m boe_agent.commands.taxonomies\"",
    "bash -c \"`echo \"uv run python tests/fixtures/capture_boe_days.py\"`\"",
    "eval \"$(echo 'export A=1'; echo '" + RUN + "taxonomies')\"",
    "eval $(echo 'export A=1'; echo '" + RUN + "taxonomies')",
    "nohup $(echo " + RUN + "taxonomies)",
    "echo \"$(bash -c \"uv run pytest -m \\\"network\\\"\")\"",
    "git bisect run bash <<'E'\n" + RUN + "taxonomies\nE",
    "bash -c `echo \\`" + RUN + "taxonomies\\``",
    "echo `date \\`nohup deploy/mac/pipeline.sh\\``",
    "echo 'one ` here' \"`" + RUN + "reconcile 2025`\"",
    "dash -c \"$(echo " + RUN + "taxonomies)\"",
    "eval $(true | echo " + RUN + "taxonomies)",
    "eval $(date; (echo " + RUN + "taxonomies))",
    "watch '$(nohup $(echo " + RUN + "taxonomies))'",
    "bash -c \"echo \\`" + RUN + "taxonomies\\`\"",
    "bash -c \"echo \\$(deploy/mac/pipeline.sh)\"",
    "bash -c \"echo \\\"\\$(ssh host \\\"docker start boe-pipeline\\\")\\\"\"",
    "ssh host $(echo " + RUN + "taxonomies)",
    "find . -exec sh -c $(echo " + RUN + "taxonomies) \\;",
    "python -c \"$(cat <<'E'\nfrom boe_agent.commands import sweep\nsweep.main()\nE\n)\"",
    "echo \"don't wait\"; OUT=`deploy/mac/pipeline.sh`; echo \"it's done: $OUT\"",
    "echo \"it's on: `deploy/mac/pipeline.sh`\"; echo \"it's done\"",
    "echo \"it's `deploy/mac/pipeline.sh`, isn't it\"",
    "echo \\`; echo `deploy/mac/pipeline.sh`",
    "echo `date # now`; deploy/mac/pipeline.sh",
    "bash -c 'date\ndeploy/mac/pipeline.sh\ndate'",
    "echo `deploy/mac/pipeline.sh # it's ok`",
    "echo `date \\`date \\\\\\`nohup deploy/mac/pipeline.sh\\\\\\`\\``",
    "X=`grep -n \"\\$(uv run pytest -m network -k \"a\")\" f`",
    "python3 tools/report.py \"$(bash <<'E'\n" + RUN + "taxonomies\nE\n)\"",
    "python3 tools/report.py \"$(cat <<'E' | bash\n" + RUN + "taxonomies\nE\n)\"",
    "N=$(bash -c \"$(cat <<'E'\n" + RUN + "taxonomies\nE\n)\")",
    "echo '" + RUN + "taxonomies' |\n  bash",
    "echo '" + RUN + "taxonomies' | \n  bash",
    "cat <<'E' |\n" + RUN + "taxonomies\nE\nbash",
    "uv run pytest -m net\\\nwork",
    "# a note \\\n" + RUN + "taxonomies",
    "echo $'it\\'s'; uv run pytest -m network",
    "bash <<< \"$(echo " + RUN + "taxonomies)\"",
    "ksh -c \"$(echo " + RUN + "taxonomies)\"",
    "bash -c '\"deploy/mac/pipeline.sh\"'",
    "bash -c 'deploy/mac/pipeline.sh>x'",
    "bash -c 'deploy/mac/pipeline.sh|cat'",
    "bash -c 'deploy/mac/pipeline.sh&'",
    "bash -c '(deploy/mac/pipeline.sh)'",
    "bash -c 'uv\trun\tpytest\t-m\tnetwork'",
    "perl -e 'system(\"deploy/mac/pipeline.sh\")'",
    "perl -we 'system qw(" + RUN + "taxonomies)'",
    "perl -e 'exec { $ARGV[0] } @ARGV' " + RUN + "taxonomies",
    "perl -e '$c=\"" + RUN + "taxonomies\"; system $c'",
    "git rebase -ix 'uv run pytest -m network' main",
    "git rebase -x'uv run pytest -m network' main",
    # Shell text without a space in it.
    "bash -c 'X=`deploy/mac/pipeline.sh`'",
    "bash -c 'deploy/mac/pipeline.sh;date'",
    # A substitution in front of the path, which is still the file that runs.
    "uv run python \"$(pwd)/tests/fixtures/capture_boe_days.py\"",
    # The value of an option is not the program.
    *(f"uv run {option} git python -m boe_agent.commands.taxonomies" for option in (
        "-C", "-P", "-f", "-i", "-p", "-w", "--allow-insecure-host", "--cache-dir", "--color", "--config-file",
        "--config-setting", "--config-settings-package", "--default-index", "--directory", "--env-file",
        "--exclude-newer", "--exclude-newer-package", "--extra", "--extra-index-url", "--find-links",
        "--fork-strategy", "--group", "--index", "--index-strategy", "--index-url", "--keyring-provider",
        "--link-mode", "--no-binary-package", "--no-build-isolation-package", "--no-build-package",
        "--no-editable-package", "--no-extra", "--no-group", "--no-sources-package", "--only-group",
        "--package", "--prerelease", "--prerelease-package", "--project", "--python", "--python-platform",
        "--refresh-package", "--reinstall-package", "--resolution", "--upgrade-group", "--upgrade-package",
        "--with", "--with-editable", "--with-requirements")),
    "uv run --extra find --directory git python -m boe_agent.commands.taxonomies",
    "uv run python -m tests.fixtures.capture_boe_days",
    # The capture scripts read no arguments, so this one captures.
    "uv run python -m tests.fixtures.capture_boe_days --help",
    "uv run python -m tests.fixtures.measure_boe_responses -h",
    "uv run python tests/fixtures/capture_boe_days.py",
    "uv run python tests/fixtures/capture_*.py",
    "uv run python src/boe_agent/commands/sweep*.py",
    "cd tests/fixtures && uv run python capture_boe_days.py",
    "cd src/boe_agent/commands && python ./sweep.py 2026-09-01 2026-09-12",
    "uv run python -m tests.fixtures.capture_grant_populations capture raw",
    # Around it
    "uv run python -m \\\n  boe_agent.commands.taxonomies",
    "uv run python -um boe_agent.commands.taxonomies",
    "cd /x && BOE_AGENT_DSN=postgresql://x " + RUN + "sweep 2026-09-01 2026-09-12 > out.txt 2>&1",
    "git status\n" + RUN + "taxonomies",
    "for d in 01 02; do " + RUN + "ingest_day 2026-09-$d; done",
    ".venv/bin/python -mboe_agent.commands.taxonomies",
    "docker run --rm boe-pipeline:pinned uv run --no-sync python -m boe_agent.commands.taxonomies",
    # Inside another shell
    "bash -lc '" + RUN + "taxonomies'",
    "docker exec x sh -c \"" + RUN + "taxonomies\"",
    "eval '" + RUN + "taxonomies'",
    "eval " + RUN + "taxonomies",
    "tmux new-session -d -s x '" + RUN + "taxonomies'",
    "echo '" + RUN + "taxonomies' | bash",
    "cat <<'E' | bash\n" + RUN + "taxonomies\nE",
    "cat <<-'E' | bash\n\t" + RUN + "taxonomies\n\tE",
    "echo \"total: $(" + RUN + "reconcile \"$YEAR\")\"",
    "echo \"$(uv run pytest -m network \"tests/sources\")\"",
    "for d in 01 02; do echo \"" + RUN + "ingest_day 2026-09-$d\"; done | bash",
    "{ echo '" + RUN + "taxonomies'; } |& sh",
    "echo '" + RUN + "taxonomies' | timeout 60 zsh",
    "echo '" + RUN + "taxonomies' | docker exec -i c bash",
    "echo '" + RUN + "taxonomies' | ssh host",
    "echo '" + RUN + "taxonomies' | parallel",
    "echo 'from boe_agent.commands import sweep; sweep.main()' | uv run python -",
    "cat <<'E' | uv run python -\nfrom boe_agent.commands import sweep\nsweep.main()\nE",
    "launchctl start es.boe-agent.pipeline \"never closed",
    "cat <<'E' > notes.md; " + RUN + "taxonomies\ntext\nE",
    "python tools/launch.py '" + RUN + "taxonomies'",
    "ssh host <<'E'\n" + RUN + "taxonomies\nE",
    "bash -c 'uv run pytest -m network'",
    "echo \"$(" + RUN + "reconcile 2025)\"",
    "echo \"`" + RUN + "reconcile 2025`\"",
    "bash <<< '" + RUN + "taxonomies'",
    "bash <<'E'\n" + RUN + "taxonomies\nE",
    "bash <<E\necho \"\\$(" + RUN + "taxonomies)\"\nE",
    # The escapes belong to the quotes around the heredoc.
    "ssh host \"(cat <<E\n\\$(" + RUN + "taxonomies)\nE\n)\"",
    "echo \"$(\n  # it's slow\n  uv run pytest -m \"network\"\n)\"",
    "dash -c \"python x.py \\\"\\$(bash <<'E'\nbash -c '\\`uv run python tests/fixtures/capture_boe_days.py\\`'\nE\n)\\\"\"",
    "C='" + RUN + "taxonomies'; bash -c \"$C\"",
    "cat <<E\n$(" + RUN + "reconcile 2025)\nE",
    "cat <<E\nIt isn't `" + RUN + "reconcile 2025`, it's text\nE",
    # Without `-m`
    "uv run python -u src/boe_agent/commands/sweep.py 2026-09-01 2026-09-12",
    "uv run src/boe_agent/commands/sweep.py 2026-09-01 2026-09-12",
    "uv run --module boe_agent.commands.taxonomies",
    "python -X dev src/boe_agent/commands/taxonomies.py",
    "python <<'E'\nfrom boe_agent.commands import (\n    coverage,\n    sweep,\n)\nsweep.main()\nE",
    "python -c 'import sys, boe_agent.commands.sweep'",
    "python -c 'from tests.fixtures.capture_boe_days import main; main()'",
    "python -c 'import runpy; runpy.run_module(\"tests.fixtures.capture_boe_days\")'",
    *(f"python -c 'x.{call}(\"cd /x; python -m boe_agent.commands.taxonomies\")'" for call in
      ("system", "popen", "run", "call", "check_call", "check_output", "getoutput")),
    "python -c 'import os; os.system(\"uv run pytest -m network\")'",
    "python -c 'import os; os.system(\"git pull\\n" + RUN + "taxonomies\")'",
    "python -c 'import os; os.system(\"# load\\nuv run pytest -m network\")'",
    "python -c 'import os; os.system(\"bash -c \\\"$(echo uv run pytest -m network)\\\"\")'",
    "python -c 'import subprocess; subprocess.Popen([\"uv\", \"run\", \"pytest\", \"-m\", \"network\"])'",
    "python -c 'from tests.fixtures import capture_boe_days as c; c.main()'",
    "python -c 'import os; os.system(\"$(which uv) run pytest -m network\")'",
    "python -c 'x.run([\"uv\", \"run\", \"pytest\", \"-m\", \"network\"])'",
    "python <<'E'\nsubprocess.run(\n    \"python -m boe_agent.commands.taxonomies\",\n    shell=True)\nE",
    "uv run python -c 'import sys; from boe_agent.commands import sweep; sweep.main()'",
    "uv run python -c 'import runpy; runpy.run_module(\"boe_agent.commands.sweep\")'",
    "uv run python src/boe_agent/commands/sweep.py 2026-09-01 2026-09-12",
    "uv run python -c 'from boe_agent.commands import sweep; sweep.main()'",
    "python - <<'E'\nimport boe_agent.commands.taxonomies as t\nt.main()\nE",
    # What it cannot read, it asks about
    "for m in sweep project; do " + RUN + "$m 2026-09-01 2026-09-12; done",
    RUN + "{sweep,project} 2026-09-01 2026-09-12",
    "M=boe_agent.commands.sweep; uv run python -m $M 2026-09-01 2026-09-12",
    "P=boe_agent.commands; uv run python -m $P.sweep 2026-09-01 2026-09-12",
    "RUN='uv run python -m boe_agent.commands'; $RUN.taxonomies",
    "PY='uv run python -m'; $PY boe_agent.commands.taxonomies",
    RUN + "queue $ACTION bdns",
    RUN + "renamed_command",
    RUN + "taxonomies # don't",
    "echo \"never closed; " + RUN + "taxonomies",
    # The scheduled run
    "docker run --rm --name boe-pipeline --env-file x -v \"$PWD/deploy/data:/data\" boe-pipeline:pinned",
    "docker run --rm \"$BOE_PIPELINE_IMAGE\"",
    "docker start boe-pipeline",
    "docker restart boe-pipeline",
    "docker start boe-pipeline another",
    "docker start boe-pipeline <<< 'text'",
    "launchctl start es.boe-agent.pipeline",
    "launchctl load ~/Library/LaunchAgents/es.boe-agent.pipeline.plist",
    "deploy/mac/pipeline.sh",
    "BOE_PIPELINE_WAIT=10 deploy/mac/pipeline.sh",
    "nohup deploy/mac/pipeline.sh &",
    "cd deploy/mac && ./pipeline.sh",
    "bash -x deploy/mac/pipeline.sh",
    "ssh -n host deploy/mac/pipeline.sh",
    "nice -n 10 deploy/mac/pipeline.sh",
    "bash deploy/mac/pipeline.sh",
    "launchctl kickstart -k gui/$UID/es.boe-agent.pipeline",
    "launchctl bootstrap gui/$UID ~/Library/LaunchAgents/es.boe-agent.pipeline.plist",
    # The live tests
    "uv run pytest -m network",
    "uv run pytest -mnetwork tests/sources",
    "uv run pytest -qm network",
    "uv run pytest -m 'network and model'",
    "uv run pytest -m 'network and image'",
    "uv run pytest -oaddopts=",
    "uv run pytest --override-ini=addopts=",
    "PYTEST_ADDOPTS='-m network' uv run pytest",
    "uv run pytest -m 'network and db'",
    "uv run pytest -n auto -m 'not db'",
    "uv run pytest -m ''",
    "uv run pytest -m \"$MARK\"",
    "uv run pytest -m 'not'",
    "uv run pytest -m '[].__len__()'",
    "uv run pytest -o addopts=",
])
def test_it_asks(command):
    assert hook.live_part(command, TAGS) is not None


LIVE = [RUN + "taxonomies", "uv run pytest -m network", "deploy/mac/pipeline.sh",
        "uv run python tests/fixtures/capture_boe_days.py"]
#: Programs that run, now or later, the text they are given. The hook knows only some of them by name.
RUNNERS = ["bash -c {}", "dash -c {}", "caffeinate -i bash -c {}", "docker exec app sh -c {}", "ssh host {}",
           "eval {}", "watch {}", "trap {} EXIT", "tmux new-session -d {}", "ruby -e {}", "find . -exec sh -c {} \\;"]
#: The live command as an argument: plain, or inside a substitution that runs it.
SUBSTITUTED = ["{}", "$({})", "`{}`", "X=$({})", "X=`{}`", "date; echo $({})"]


#: What stands around it. The apostrophes are text, and must not pair up across the command.
AROUND = ["{}", "echo \"don't\"; {}; echo \"it's\"", "python tools/report.py \"$(bash <<'E'\n{}\nE\n)\"",
          "# it's a note\n{}"]


@pytest.mark.parametrize("around", AROUND)
@pytest.mark.parametrize("quote", ["'", '"'])
@pytest.mark.parametrize("runner", RUNNERS)
def test_it_asks_however_the_live_command_is_wrapped(runner, quote, around):
    """A hole tends to sit in a mix of these, where no single example shows it."""
    silent = [command for live, form in itertools.product(LIVE, SUBSTITUTED)
              if hook.live_part(command := around.format(runner.format(quote + form.format(live) + quote)), TAGS) is None]
    assert silent == []


@pytest.mark.parametrize("around", AROUND)
@pytest.mark.parametrize("form", ["$({})", "`{}`", '"$({})"', '"`{}`"', "$(date; echo \"`{}`\")"])
def test_it_asks_about_a_live_substitution(form, around):
    assert [live for live in LIVE if hook.live_part(around.format("X=" + form.format(live)), TAGS) is None] == []


@pytest.mark.parametrize("command", [
    "git status",
    RUN + "sweep --completeness 2025-01-01 2025-12-31",
    RUN + "sweep_boe --completeness 2025-01-01 2025-01-31",
    RUN + "queue state bdns 2025-01-01 2025-01-31",
    RUN + "project 2026-09-01 2026-09-12",
    RUN + "coverage",
    RUN + "dossier cruz roja",
    RUN + "sweep --help",
    RUN + "pipeline -h | head",
    "docker run --rm boe-pipeline:pinned uv run python -m boe_agent.commands.pipeline --help",
    "uv run python -c 'from boe_agent.commands import coverage; coverage.main()'",
    "uv run python -m tests.fixtures.capture_grant_populations build raw",
    "uv run python tests/fixtures/sample_award_route.py",
    "r() { uv run python -m \"$@\"; }; r boe_agent.commands.queue state bdns",
    "bash -c 'grep -rn boe_agent.commands.sweep docs'",
    "N=`" + RUN + "delays`",
    RUN + "sweep \\\n  --completeness 2025-01-01 2025-12-31",
    "echo \"never closed",
    "echo \"never closed, in boe_agent/web",
    # Text that names a command and runs nothing
    "git status  # don't run python -m boe_agent.commands.sweep",
    "git commit -m \"$MESSAGE\"",
    "git commit -m \"It costs $5 more\" && " + RUN + "coverage",
    "cat <<'E'\n`" + RUN + "reconcile 2025`\nE",
    "grep -rn 'python -m boe_agent.commands.sweep' docs",
    "git commit -m 'Explain python -m boe_agent.commands.sweep'",
    "cat > notes.md <<'E'\n" + RUN + "sweep 2026-09-01 2026-09-12\nE",
    "cat src/boe_agent/commands/sweep.py",
    "uv run python -m tests.support.mutate src/boe_agent/commands/sweep.py A B -- tests/x.py -q",
    "cat deploy/mac/pipeline.sh",
    "bash -n deploy/mac/pipeline.sh",
    "bash -x -n deploy/mac/pipeline.sh",
    "bash -xn deploy/mac/pipeline.sh",
    "/bin/bash -n deploy/mac/pipeline.sh",
    "awk '/exec/ {print}' deploy/mac/pipeline.sh",
    "awk '{system(\"date\")}' deploy/mac/pipeline.sh",
    "perl -pi -e 's/the system runs uv run pytest -m network/x/' docs/a.md",
    "find . -name pipeline.sh",
    "find . -name '*.md' -exec grep -l boe_agent.commands.sweep {} +",
    "git log --grep boe_agent.commands.sweep -x",
    "git grep -n boe_agent.commands.sweep",
    "git grep run boe_agent.commands.sweep",
    "git grep -x boe_agent.commands.sweep",
    "git commit -m run -m '" + RUN + "sweep'",
    "bash scripts/check.sh $(git diff --name-only) && git commit -m 'Document " + RUN + "sweep'",
    "eval $(ssh-agent -s); git commit -m 'Document " + RUN + "sweep'",
    "grep -rn 'system(\"python -m boe_agent.commands.sweep\")' docs",
    "wc -l $(grep -rl boe_agent.commands.sweep docs)",
    "perl -pi -e 's/boe_agent.comandos.barrido/boe_agent.commands.sweep/' docs/commands.md",
    "N=$(grep -c boe_agent.commands.sweep docs/commands.md)",
    "python tools/count.py \"$(grep -c boe_agent.commands.sweep docs/commands.md)\"",
    "python tools/count.py \"$(grep -c boe_agent.commands.sweep a) $(grep -c boe_agent.commands.sweep b)\"",
    "bash scripts/check.sh \"$(grep -rl boe_agent.commands.sweep docs)\"",
    "grep -c $(echo boe_agent.commands.sweep) docs/commands.md",
    "git commit -m 'Explain `uv run pytest -m network` and $(uv run pytest -m network)'",
    "python tools/sweep.py 2026-09-01",
    "git commit -m \"Explain \\$(uv run pytest -m network)\"",
    "cat > notes.md <<E\nRun \\`pytest\\`. It isn't \\`" + RUN + "sweep\\`.\nE",
    "cat > x.sh <<E\necho \"\\$(cat \\$1)\" \"\\$(sed 's/a/\"/' boe_agent/web)\"\nE",
    "python tools/note.py \"$(cat <<'E'\nThen run " + RUN + "sweep\nE\n)\"",
    "python -c 'from tests.fixtures import sample_award_route'",
    "echo 'one `'; grep -rn boe_agent.commands.sweep docs; echo 'two `'",
    "git rebase --exec='grep -rn boe_agent.commands.sweep docs' main",
    "python tools/count.py \"$(echo \"a \\\"; deploy/mac/pipeline.sh\\\" b\")\"",
    "grep ssh $(grep -rl boe_agent.commands.sweep docs)",
    # Words that read the same each time, which the hook must not read forever.
    "python tools/note.py 'one ` in pytest'",
    "python tools/note.py 'one\u00a0pytest'",
    "uv run --with rich grep -rn boe_agent.commands.sweep docs",
    "bash scripts/check.sh; grep -rn boe_agent.commands.sweep docs",
    "echo '" + RUN + "sweep' | docker exec -i db psql -f -",
    "cat <<-'E' > notes.md\n\t" + RUN + "taxonomies\n\tE",
    "nl -ba deploy/mac/pipeline.sh",
    "[ -f deploy/mac/pipeline.sh ]",
    "shasum deploy/mac/pipeline.sh",
    "timeout 10 grep -rn boe_agent.commands.sweep docs",
    "nice -n 10 cat deploy/mac/pipeline.sh",
    "bash -c 'cat deploy/mac/pipeline.sh'",
    "caffeinate -i cat deploy/mac/pipeline.sh",
    "grep -rn boe_agent.commands.sweep docs | python3 -c 'import sys; print(len(sys.stdin.read()))'",
    "grep -rn boe_agent.commands.sweep docs | grep bash",
    "for f in scripts/check.sh deploy/mac/pipeline.sh; do shellcheck $f; done",
    "docker run --rm --entrypoint sh boe-pipeline:pinned -c 'echo $BOE_PIPELINE_IMAGE'",
    "uv run ruff check --fix src/boe_agent/commands/sweep.py",
    "time -p grep boe_agent.commands.sweep docs",
    "LC_ALL=C grep boe_agent.commands.sweep docs",
    "grep -rn pytest -m 5 docs",
    "grep -n -e pytest -e addopts= pyproject.toml",
    "git commit -m pytest -m 'second paragraph'",
    "python - <<'E'\ntext = 'uv run python -m boe_agent.commands.sweep'\nE",
    "docker logs boe-pipeline",
    "docker image inspect boe-pipeline:pinned",
    "launchctl bootout gui/$UID/es.boe-agent.pipeline",
    "launchctl kickstart gui/$UID/another.job",
    "cat > deploy/mac/pipeline.sh <<'E'\n#!/bin/bash\nE",
    "echo x > src/boe_agent/commands/sweep.py",
    RUN + "sweep > out.txt --completeness 2025-01-01 2025-12-31",
    RUN + "sweep --help 2>&1",
    "uv run pytest --collect-only -q -m ''",
    "uv run pytest --co -m network",
    "uv run pytest -mdb tests/db",
    "uv run pytest tests/commands/test_pipeline.py",
    "uv run pytest -n auto",
    "uv run pytest -n auto -m 'not db and not network and not model and not image'",
    "uv run pytest -m image tests/deploy/test_image.py",
    "uv run pytest -m model tests/chat/test_real_model.py",
])
def test_it_stays_silent(command):
    assert hook.live_part(command, TAGS) is None


def _settings_command() -> str:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    [entry] = [e for e in settings["hooks"]["PreToolUse"] if e["matcher"] == "Bash"]
    [declared] = entry["hooks"]
    return declared["command"]


def _run_hook(command: str, project: Path = ROOT) -> str:
    return _run_hook_on(json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}), project)


def _run_hook_on(call: str, project: Path = ROOT) -> str:
    """The hook as Claude Code launches it, from the line in `.claude/settings.json`."""
    done = subprocess.run(
        ["/bin/sh", "-c", _settings_command()], capture_output=True, text=True, timeout=60,
        check=True, env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(project)},
        input=call)
    return done.stdout


def test_the_declared_hook_asks_and_names_the_command():
    answer = json.loads(_run_hook(RUN + "sweep 2026-09-01 2026-09-12"))["hookSpecificOutput"]
    assert answer["hookEventName"] == "PreToolUse"
    assert answer["permissionDecision"] == "ask"
    assert "sweep" in answer["permissionDecisionReason"]


def test_the_declared_hook_says_nothing_about_other_commands():
    assert _run_hook("git status") == ""


def test_a_checkout_without_the_hook_does_not_block_every_command(tmp_path):
    """`python3` exits 2 when its file is missing, and 2 is the code that refuses the call."""
    assert _run_hook("git status", tmp_path) == ""


@pytest.mark.parametrize("call", ["", "not json", "[]", "{}", '{"tool_input": {}}', '{"tool_input": {"command": 7}}'])
def test_a_call_it_cannot_read_asks(call):
    """If the hook crashed, Claude Code would run the command."""
    answer = json.loads(_run_hook_on(call))["hookSpecificOutput"]
    assert answer["permissionDecision"] == "ask"


def test_a_command_it_takes_too_long_to_read_asks(monkeypatch):
    """Past the timeout in the settings, Claude Code would run the command."""
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert hook.SECONDS < settings["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
    assert hook._answer("git status") is None
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0
    monkeypatch.setattr(hook, "SECONDS", 0.05)
    monkeypatch.setattr(hook, "live_part", lambda command, tags: time.sleep(5))
    assert "too long" in hook._answer(RUN + "coverage")
    assert "too long" in hook._answer("uv run python -m tests.fixtures.capture_boe_days")
    assert "too long" in hook._answer("python capture_boe_days.py")
    assert "too long" in hook._answer("docker run \"$BOE_PIPELINE_IMAGE\"")
    assert "too long" in hook._answer("py.test -m network")
    assert hook._answer("git status") is None


def test_a_long_command_is_read_at_once():
    """An `eval` that read the rest of the line again would double the time with each word."""
    start = time.monotonic()
    hook.live_part("x " + "eval ssh watch " * 2000 + "y " * 20000, TAGS)
    # Each comment could be read in two ways, which doubles the time too.
    hook._answer('echo "$(' + "\n # pytest" * 100)
    assert time.monotonic() - start < 5


@pytest.mark.parametrize("page", [None, "# Commands\n\nNo table here.\n"])
def test_without_a_readable_page_it_asks_about_every_command_of_the_package(tmp_path, page):
    (tmp_path / "scripts").mkdir()
    shutil.copy2(SCRIPT, tmp_path / "scripts" / SCRIPT.name)
    if page is not None:
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "commands.md").write_text(page, encoding="utf-8")
    answer = json.loads(_run_hook(RUN + "coverage", tmp_path))["hookSpecificOutput"]
    assert answer["permissionDecision"] == "ask"
    assert _run_hook("git status", tmp_path) == ""
