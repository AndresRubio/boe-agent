"""Claude Code hook: asks the owner before a Bash command that sends requests to BDNS or BOE.

`.claude/settings.json` runs it before each Bash call, with the system's python3. Which commands are
live comes from the tags of docs/commands.md. Any mention of a live one asks, unless the program only
handles text, such as `grep` or `git`. A command the page does not list asks too.

It reads the text of one Bash call. It does not see into a script file, nor notice `curl` or Python
code that reaches the services by itself. Python code that imports a live module asks even if it only wants a helper.
"""

from __future__ import annotations

import itertools
import json
import re
import shlex
import signal
import sys
from collections.abc import Iterator
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "docs" / "commands.md"
LAUNCHD_JOB = "es.boe-agent.pipeline"
#: Less than the timeout in the settings, past which Claude Code runs the command without an answer.
SECONDS = 5.0

#: (module, its subcommand or option, or "") and whether the page tags it live.
Tags = dict[tuple[str, str], bool]

ROW = re.compile(r"^\| `([\w.]+)(?: (--?[a-z][\w-]*|[a-z_]+)(?= |`))?[^`]*` \| ([^|]+) \|", re.MULTILINE)

# The two packages whose modules run as commands. The page leaves out the first one's name.
MODULE = re.compile(r"(?:boe_agent\.commands(?:\.(?P<name>.*))?|(?P<fixture>tests\.fixtures\..+))$")
SCRIPT_PATH = re.compile(r"(?:^|/)(?:boe_agent/commands/(?P<name>\w+)|(?P<fixture>tests/fixtures/\w+))\.py$")
MENTION = re.compile(r"boe_agent[./]commands|tests[./]fixtures")
#: What a command of this project mentions. If the hook fails on one without it, it says nothing.
OURS = re.compile(r"boe_agent|tests[./]fixtures|pipeline|pytest")

# Python code: an import, a module's name as a string, a command line given to a shell.
IN_CODE = [re.compile(pattern, re.MULTILINE) for pattern in (
    r"^[ \t]*(?:from|import)\b[^\n;]*?\bboe_agent\.commands\.(\w+)",
    r"^[ \t]*(?:from|import)\b[^\n;]*?\b(tests\.fixtures\.\w+)",
    r"^[ \t]*from[ \t]+boe_agent\.commands[ \t]+import[ \t]*(\([^)]*\)|[^\n;]+)",
    r"[\"']boe_agent\.commands\.(\w+)[\"']",
    r"[\"'](tests\.fixtures\.\w+)[\"']",
    r"(?:system|popen|run|call|output)\([^)]{0,200}?\bboe_agent\.commands\.(\w+)",
)]

HEREDOC = re.compile(
    r"<<-?[ \t]*(?P<quote>['\"]?)(?P<end>[\w.-]+)(?P=quote)(?P<rest>[^\n]*)\n"
    r"(?P<body>.*?)^[ \t]*(?P=end)[ \t]*$", re.MULTILINE | re.DOTALL)
# A `$(...)` inside double quotes may hold double quotes of its own.
NESTED = r"\$\((?:\\.|\"[^\"]*\"|'[^']*'|\([^()]*\)|[^()\"'\\])*\)"
QUOTED_OR_COMMENT = re.compile(
    r"\\.|'[^']*'|\"(?P<double>(?:\\.|" + NESTED + r"|(?!" + NESTED + r")[^\"\\])*)\"|(?:^|(?<=[\s;&|(]))(?P<comment>#[^\n]*)",
    re.DOTALL)
SUBSTITUTION = re.compile(r"\$\((.*)\)|(?<!\\)`([^`]*)`", re.DOTALL)
#: The last word of a `docker run` that keeps the image's own command.
PIPELINE_IMAGE = re.compile(r"^\S*pipeline\S*$", re.IGNORECASE)
OPERATORS = ";&|()<>\n"
REDIRECT = re.compile(r"&?[<>]+[&|]?")

#: They run the text they are given.
SHELLS = {"bash", "sh", "zsh", "ssh", "parallel", "eval"}
#: Words that may stand before the program of a command.
BEFORE = {"if", "then", "do", "else", "elif", "while", "until", "!", "{", "time", "env", "command",
          "exec", "nohup", "sudo", "timeout", "uv", "run", "xargs"}
#: Options, before the program, that take a value.
VALUED = {"--with", "-w", "--with-requirements", "--group", "--only-group", "--extra", "--package", "--env-file",
          "--python", "--directory", "--project"}
#: They print, search, edit or move text and files. What they are given is hardly ever a program to run.
TEXT_PROGRAMS = {
    "[", "ag", "awk", "bat", "cat", "chmod", "cp", "cut", "diff", "echo", "egrep", "fgrep", "file", "find", "gh",
    "git", "grep", "head", "jq", "less", "ls", "mkdir", "more", "mv", "mypy", "nl", "open", "perl", "printf", "rg", "rm",
    "ruff", "sed", "shasum", "shellcheck", "sort", "stat", "tail", "tee", "touch", "tr", "ugrep", "uniq", "wc",
}
#: Words that a command to launch follows, each with the word that has to stand before it.
LAUNCHES = {"-exec": "find", "-execdir": "find", "-ok": "find", "-okdir": "find",
            "run": "bisect", "-x": "rebase", "--exec": "rebase", "foreach": "submodule"}
#: They take pytest's options.
PYTEST = {"pytest", "py.test", "tests.support.select_tests", "tests.support.mutate"}
MARKERS = ("network", "db", "model", "image")


def read_tags(page: str) -> Tags:
    tags: Tags = {}
    for module, selector, tag in ROW.findall(page):
        is_live = "live" in re.split(r"[,\s]+", tag)
        tags[module, selector] = tags.get((module, selector), False) or is_live
    return tags


def live_part(command: str, tags: Tags) -> str | None:
    """What in `command` is live, in words for the owner, or None."""
    return next(_live_parts(command, tags), None)


def _live_parts(text: str, tags: Tags) -> Iterator[str]:
    text = text.replace("\\\n", " ")
    for heredoc in HEREDOC.finditer(text):
        yield from _in_heredoc(text[:heredoc.start()], heredoc, tags)
    text = HEREDOC.sub(lambda m: m["rest"], text)
    for quoted in QUOTED_OR_COMMENT.finditer(text):
        for inner in _substitutions(quoted["double"] or ""):
            yield from _live_parts(inner, tags)
    text = QUOTED_OR_COMMENT.sub(lambda m: "" if m["comment"] else m[0], text)
    text = re.sub(r"(?<!\\)`([^`]*)`", r"$(\1)", text)
    try:
        pipelines = _pipelines(text)
    except ValueError:  # a quote that never closes
        if MENTION.search(text) or LAUNCHD_JOB in text:
            yield "a command the hook cannot read"
        return
    # A loop or a group can feed the pipe, so one that ends in a shell takes the exemption from all.
    runs_text = any(_runs_its_input(words) for pipeline in pipelines for words in pipeline[1:])
    is_output_run = False
    for words in itertools.chain.from_iterable(pipelines):
        for command in (words, *_launched(words)):
            if runs_text or is_output_run or _program(command) not in TEXT_PROGRAMS:
                yield from _in_words(command, tags)
        # The split leaves the inside of an unquoted `$(...)` as the next command.
        is_output_run = words[-1:] == ["$"] and (
            len(words) == 1 or _program(words) == "eval" or re.fullmatch(r"-\w*c", words[-2]) is not None)


def _launched(words: list[str]) -> Iterator[list[str]]:
    """The commands that a text program is told to launch."""
    runs_code = _program(words) in ("awk", "perl")
    for i, word in enumerate(words):
        option, _, value = word.partition("=")
        if option in LAUNCHES and LAUNCHES[option] in map(_name, words[:i]):
            yield [value, *words[i + 1:]] if value else words[i + 1:]
        elif runs_code and re.search(r"\b(?:system|exec)\b", word):
            yield [word]
            yield words[i + 1:]


def _runs_its_input(words: list[str]) -> bool:
    if _program(words) in TEXT_PROGRAMS:
        return False
    return any(_name(word) in SHELLS for word in words) or (
        any(map(_is_python, words)) and (words[-1] == "-" or _is_python(words[-1])))


def _pipelines(text: str) -> list[list[list[str]]]:
    """The words of each simple command, grouped by the pipe that joins them."""
    # Without this the 2 of `2>&1` would count as an argument.
    text = re.sub(r"(?<!\S)\d+(?=[<>])", "", text)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=OPERATORS)
    lexer.whitespace, lexer.commenters, lexer.whitespace_split = " \t\r", "", True
    pipelines: list[list[list[str]]] = [[[]]]
    redirect = ""
    for word in lexer:
        if REDIRECT.fullmatch(word):
            redirect = word
        elif word in ("|", "|&"):
            pipelines[-1].append([])
        elif word and not word.strip(OPERATORS):
            pipelines.append([[]])
        elif redirect:
            # A here-string is the program's input, as good as `-c`. The rest are file names.
            pipelines[-1][-1] += ["-c", word] if redirect == "<<<" else []
            redirect = ""
        else:
            pipelines[-1][-1].append(word)
    return pipelines


def _program(words: list[str]) -> str:
    is_value = False
    for word in words:
        if is_value or word in VALUED:
            is_value = not is_value
        elif not (_name(word) in BEFORE or word.startswith("-") or re.match(r"\w+=|\d+[smh]?$", word)):
            return _name(word)
    return ""


def _substitutions(text: str) -> list[str]:
    return [a or b for a, b in SUBSTITUTION.findall(text)]


def _in_heredoc(before: str, heredoc: re.Match[str], tags: Tags) -> Iterator[str]:
    fed = re.split(r"[;&|(\n]", before)[-1].split()
    piped_to = re.split(r"[\s|]+", heredoc["rest"])
    # In `bash -c "$(cat <<'E'` the shell stands before the substitution.
    around = re.split(r"[;&|\n]", before.rpartition("$(")[0])[-1].split()
    reaches_a_shell = any(_name(word) in SHELLS for word in piped_to + around)
    if any(_is_python(word) for word in fed + piped_to):
        yield from _in_code(heredoc["body"], tags)
    elif reaches_a_shell or _program(fed) not in TEXT_PROGRAMS:
        yield from _live_parts(heredoc["body"], tags)
    if not heredoc["quote"]:
        for inner in _substitutions(heredoc["body"]):
            yield from _live_parts(inner, tags)


def _in_words(words: list[str], tags: Tags) -> Iterator[str]:
    for i, word in enumerate(words):
        if re.search(r"\s", word):
            if re.fullmatch(r"-\w*c", words[i - 1]) and any(map(_is_python, words[:i])):
                yield from _in_code(word, tags)
            # A whole `$(...)` is run only as the command itself or by a shell. Elsewhere it is text.
            elif i == 0 or not re.fullmatch(NESTED, word) or any(_name(w) in SHELLS for w in words[:i]):
                yield from _live_parts(word, tags)
        elif module := MODULE.search(word):
            yield from _if_live(module["fixture"] or module["name"] or "", words[i + 1:], tags)
        elif (script := SCRIPT_PATH.search(word)) and _is_launched(words[:i]):
            name = script["name"] or script["fixture"].replace("/", ".")
            yield from _if_live(name, words[i + 1:], tags)
    yield from _in_pytest(words)
    yield from _in_scheduled_run(words)


def _is_launched(before: list[str]) -> bool:
    """Whether only options, and values of options, stand between `python` or `uv run` and the file."""
    for i in range(len(before) - 1, -1, -1):
        if _is_python(before[i]) or before[i] == "run":
            return True
        is_value = before[i - 1].startswith("-") and before[i - 1] != "-m"
        if not before[i].startswith("-") and not is_value:
            return False
    return False


def _in_code(code: str, tags: Tags) -> Iterator[str]:
    code = code.replace(";", "\n")
    for pattern in IN_CODE:
        for name in re.findall(r"[\w.]+", " ".join(pattern.findall(code))):
            if any(is_live for (module, _), is_live in tags.items() if module == name):
                yield f"`{name}`, from Python code"


def _if_live(name: str, arguments: list[str], tags: Tags) -> Iterator[str]:
    # The scripts in tests/fixtures/ do not read `--help`: they would run.
    if len(arguments) == 1 and arguments[0] in ("-h", "--help") and not name.startswith("tests."):
        return
    of_module = [is_live for (module, _), is_live in tags.items() if module == name]
    # Without a row of its own, the call is as live as any row of its module, and an unlisted module is.
    fallback = any(of_module) or not of_module
    if tags.get((name, arguments[0] if arguments else ""), fallback):
        yield f"`{' '.join([name or 'boe_agent.commands', *arguments])}`"


def _in_pytest(words: list[str]) -> Iterator[str]:
    options: list[str] = []
    for word in words:
        if word.startswith("PYTEST_ADDOPTS="):
            options += word.partition("=")[2].split()
    start = next((i for i, word in enumerate(words) if _name(word) in PYTEST), len(words))
    options += words[start + 1:]
    if {"--collect-only", "--co"} & set(options):
        return
    for word, following in itertools.zip_longest(options, options[1:], fillvalue=""):
        mark = re.fullmatch(r"-[a-ln-zA-Z]*m(.*)", word, re.DOTALL)
        if (mark and _selects_network(mark[1] or following)) or re.match(r"(?:-o|--override-ini=)?addopts=", word):
            yield "the tests marked `network`"


def _selects_network(marks: str) -> bool:
    """Whether a test marked `network` can match. A `-m` replaces the default that leaves it out."""
    if not re.fullmatch(r"[\w\s()]+", marks):
        return True
    # A test with other marks as well only matters to an expression that names `network`.
    others = MARKERS[1:] if re.search(r"\bnetwork\b", marks) else ()
    for values in itertools.product([False, True], repeat=len(others)):
        names = dict.fromkeys(re.findall(r"\w+", marks), False)
        names.update(zip(others, values), network=True)
        try:
            if eval(marks, {"__builtins__": {}}, names):
                return True
        except SyntaxError:
            return True
    return False


def _in_scheduled_run(words: list[str]) -> Iterator[str]:
    """The pipeline started through its image, its wrapper or its launchd job."""
    names = {_name(word) for word in words}
    if "docker" in names and {"run", "start", "restart"} & names and PIPELINE_IMAGE.search(words[-1]):
        yield "the scheduled pipeline, in its container"
    is_only_parsed = any(_name(word) in SHELLS and option == "-n" for word, option in zip(words, words[1:]))
    if "pipeline.sh" in names and not is_only_parsed and words[0] != "for":
        yield "the scheduled pipeline, through its wrapper"
    if "launchctl" in names and {"kickstart", "start", "bootstrap", "load"} & names:
        if any(LAUNCHD_JOB in word for word in words):
            yield "the scheduled pipeline, through launchd"


def _name(word: str) -> str:
    return word.rsplit("/", 1)[-1]


def _is_python(word: str) -> bool:
    return re.fullmatch(r"python[\d.]*", _name(word)) is not None


def _answer(command: str) -> str | None:
    signal.signal(signal.SIGALRM, _stop)
    signal.setitimer(signal.ITIMER_REAL, SECONDS)
    try:
        tags = read_tags(PAGE.read_text(encoding="utf-8"))
        return live_part(command, tags)
    except Exception as exc:  # a failed hook lets the command through, so any error asks
        return f"unknown, the hook failed ({exc})" if OURS.search(command) else None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def _stop(*_: object) -> None:
    raise TimeoutError("the command takes too long to read")


def main() -> None:
    try:
        found = _answer(json.load(sys.stdin)["tool_input"]["command"])
    except Exception as exc:  # a call in a shape the hook does not know
        found = f"unknown, the hook could not read the call ({exc!r})"
    if found is None:
        return
    json.dump({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": (
            f"This sends requests to BDNS or BOE: {found}. Only the owner launches a live command "
            "(docs/commands.md). If nobody can answer, leave it and ask the owner in chat."),
    }}, sys.stdout)


if __name__ == "__main__":
    main()
