"""Claude Code hook: asks the owner before a Bash command that sends requests to BDNS or BOE.

`.claude/settings.json` runs it before each Bash call, with the system's python3. Which commands are
live comes from the tags of docs/commands.md. Any mention of a live one asks, unless the program only
handles text, such as `grep` or `git`. A command the page does not list asks too.

It reads the text of one Bash call. It does not see into a script file, nor notice `curl` or Python
code that reaches the services by itself. Quotes nested three deep can hide a command from it. Python
code that imports a live module asks even if it only wants a helper.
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
from typing import NamedTuple

PAGE = Path(__file__).resolve().parents[1] / "docs" / "commands.md"
LAUNCHD_JOB = "es.boe-agent.pipeline"
#: Less than the timeout in the settings, past which Claude Code runs the command without an answer.
SECONDS = 5.0

#: (module, its subcommand or option, or "") and whether the page tags it live.
Tags = dict[tuple[str, str], bool]

ROW = re.compile(r"^\| `([\w.]+)(?: (--?[a-z][\w-]*|[a-z_]+)(?= |`))?[^`]*` \| ([^|]+) \|", re.MULTILINE)

# The two packages whose modules run as commands. The page leaves out the first one's name.
MODULE = re.compile(r"(?:boe_agent\.commands(?:\.(?P<name>.*))?|(?P<fixture>tests\.fixtures\..+))$")
SCRIPT_PATH = re.compile(r"(?:^|/)(?:boe_agent/commands/(?P<name>[^/]+)|(?P<fixture>tests/fixtures/[^/]+))\.py$")
#: A file of the current folder, which a `cd` may have made one of those two.
BARE_SCRIPT = re.compile(r"(?:\./)?(\w+)\.py")
#: What a command of this project mentions. If the hook cannot read one without it, it says nothing.
OURS = re.compile(r"boe_agent[./]commands|tests[./]|pipeline|py\.?test|\.py\b", re.IGNORECASE)

# Python code: an import, a module's name as a string.
IN_CODE = [re.compile(pattern, re.MULTILINE) for pattern in (
    r"^[ \t]*(?:from|import)\b[^\n;]*?\bboe_agent\.commands\.(\w+)",
    r"^[ \t]*(?:from|import)\b[^\n;]*?\b(tests\.fixtures\.\w+)",
    r"^[ \t]*from[ \t]+(?:boe_agent\.commands|tests\.fixtures)[ \t]+import[ \t]*(\([^)]*\)|[^\n;]+)",
    r"[\"']boe_agent\.commands\.(\w+)[\"']",
    r"[\"'](tests\.fixtures\.\w+)[\"']",
)]
STRING = r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"
#: Python code that starts a program, with its arguments.
PYTHON_CALL = re.compile(r"(?:system|[Pp]open|run|call|output)\(((?:" + STRING + r"|[^)\"'])*)")
#: The same in awk and perl. Without what opens its argument it is a word of the text they edit.
TEXT_CALL = re.compile(r"\b(?:system|exec)\s*(?:[(\"'@${]|qw?\W)")

HEREDOC = re.compile(
    r"<<-?[ \t]*(?P<quote>['\"]?)(?P<end>[\w.-]+)(?P=quote)(?P<rest>[^\n]*)\n"
    r"(?P<body>.*?)^[ \t]*(?P=end)[ \t]*$", re.MULTILINE | re.DOTALL)
# Inside double quotes, both forms of substitution may hold double quotes of their own.
NESTED = r"\$\((?:\\.|(?<=\s)#[^\n]*(?![^\n])|(?<!\s)#|\"(?:\\.|[^\"\\])*\"|'[^']*'|\([^()]*\)|[^()\"'\\#])*\)"
BACKTICKS = r"`(?:\\.|[^`\\])*`"
#: The pieces of a command whose quotes must not be mistaken for the start of another piece.
PIECE = re.compile(
    r"\\.|'[^']*'|(?P<backticks>" + BACKTICKS + r")|(?:^|(?<=[\s;&|(]))(?P<comment>#[^\n]*)"
    r"|\"(?P<double>(?:\\.|" + NESTED + "|" + BACKTICKS + r"|(?!" + NESTED + "|" + BACKTICKS + r")[^\"\\])*)\"",
    re.DOTALL)
ESCAPED_OR_BACKTICKS = re.compile(r"\\.|(?P<backticks>" + BACKTICKS + ")", re.DOTALL)
SUBSTITUTION = re.compile(r"(?<!\\)\$\((.*)\)", re.DOTALL)
#: What makes a quoted word more than a plain argument: as shell text it has parts. Each of these
#: splits the word or loses its quotes, so reading it again always ends.
SYNTAX = re.compile(r"[ \t\n;&|()<>'\"]|`[^`]*`")
#: The container, or the last word of a `docker run` that keeps the image's own command.
PIPELINE_IMAGE = re.compile(r"^\S*pipeline\S*$", re.IGNORECASE)
OPERATORS = ";&|()<>\n"
REDIRECT = re.compile(r"&?[<>]+[&|]?")

#: They run the text that follows `-c`.
INTERPRETERS = {"bash", "sh", "zsh", "dash", "ksh"}
#: They run whatever they are given.
RUNNERS = {"ssh", "parallel", "eval"}
SHELLS = INTERPRETERS | RUNNERS
#: Words that may stand before the program of a command.
BEFORE = {"if", "then", "do", "else", "elif", "while", "until", "!", "{", "time", "env", "command",
          "exec", "nohup", "sudo", "timeout", "nice", "caffeinate", "uv", "run", "xargs"}
#: The options of `uv run` that take a value.
VALUED = {
    "-C", "-P", "-f", "-i", "-p", "-w", "--allow-insecure-host", "--cache-dir", "--color", "--config-file",
    "--config-setting", "--config-settings-package", "--default-index", "--directory", "--env-file", "--exclude-newer",
    "--exclude-newer-package", "--extra", "--extra-index-url", "--find-links", "--fork-strategy", "--group", "--index",
    "--index-strategy", "--index-url", "--keyring-provider", "--link-mode", "--no-binary-package",
    "--no-build-isolation-package", "--no-build-package", "--no-editable-package", "--no-extra", "--no-group",
    "--no-sources-package", "--only-group", "--package", "--prerelease", "--prerelease-package", "--project", "--python",
    "--python-platform", "--refresh-package", "--reinstall-package", "--resolution", "--upgrade-group",
    "--upgrade-package", "--with", "--with-editable", "--with-requirements",
}
#: They print, search, edit or move text and files. What they are given is hardly ever a program to run.
TEXT_PROGRAMS = {
    "[", "ag", "awk", "bat", "cat", "chmod", "cp", "cut", "diff", "echo", "egrep", "fgrep", "file", "find", "gh",
    "git", "grep", "head", "jq", "less", "ls", "mkdir", "more", "mv", "mypy", "nl", "open", "perl", "printf", "rg", "rm",
    "ruff", "sed", "shasum", "shellcheck", "sort", "stat", "tail", "tee", "touch", "tr", "ugrep", "uniq", "wc",
}
#: What stands before a command to launch, after the word that gives it that meaning.
LAUNCHES = {"find": re.compile(r"-(?:exec|ok)(?:dir)?"), "bisect": re.compile(r"run"), "submodule": re.compile(r"foreach"),
            "rebase": re.compile(r"(?:-[a-zA-Z]*x|--exec=?)(?P<command>.*)", re.DOTALL)}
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


def _live_parts(text: str, tags: Tags, is_script: bool = True) -> Iterator[str]:
    """`is_script` says that a shell is sure to run `text`. If not, it may be an argument like any other."""
    # A line that ends in a backslash goes on in the next one, unless it is a comment.
    text = re.sub(r"(^[ \t]*#[^\n]*)|\\\n", lambda m: m[1] or "", text, flags=re.MULTILINE)
    for heredoc in HEREDOC.finditer(text):
        yield from _in_heredoc(text[:heredoc.start()], heredoc, text[heredoc.end():], tags)
    text = HEREDOC.sub(lambda m: m["rest"], text)
    text = _without_backticks(text)
    text = PIECE.sub(lambda m: "" if m["comment"] else m[0], text)
    for quoted in PIECE.finditer(text):
        for inner in SUBSTITUTION.findall(quoted["double"] or ""):
            yield from _live_parts(inner, tags, is_script=False)
    text = PIECE.sub(_in_one_word, text)
    try:
        pipelines = _pipelines(text, is_script)
    except ValueError:  # a quote that never closes
        if OURS.search(text):
            yield "a command the hook cannot read"
        return
    # A loop or a group can feed the pipe, so one that ends in a shell takes the exemption from all.
    runs_text = any(_runs_its_input(command.words) for pipeline in pipelines for command in pipeline[1:])
    for command in itertools.chain.from_iterable(pipelines):
        for words in (command.words, *_launched(command.words)):
            if runs_text or command.is_output_run or _program(words) not in TEXT_PROGRAMS:
                yield from _in_words(words, tags)


def _without_backticks(text: str) -> str:
    """With `$(...)` in their place, which nests and can hold quotes."""
    while (replaced := PIECE.sub(_with_dollars, text)) != text:
        text = replaced
    return text


def _with_dollars(piece: re.Match[str]) -> str:
    if piece["backticks"]:
        inside = re.sub(r"\\([$`\\])", r"\1", piece["backticks"][1:-1])
        # The line break ends a comment that would take the bracket with it.
        return f"$({inside}\n)" if "#" in inside else f"$({inside})"
    if piece.groupdict().get("double"):
        return f'"{ESCAPED_OR_BACKTICKS.sub(_with_dollars, piece["double"])}"'
    return piece[0]


def _in_one_word(quoted: re.Match[str]) -> str:
    """A double-quoted word as the shell reads it. `shlex` ends `"$(echo "x")"` early and keeps the \\ of `\\$`."""
    inside = quoted["double"]
    if inside is None:
        return quoted[0]
    has_quotes_of_its_own = re.search(r'(?<!\\)"', inside)
    return shlex.quote(inside if has_quotes_of_its_own else re.sub(r'\\([$`"\\])', r"\1", inside))


def _launched(words: list[str]) -> Iterator[list[str]]:
    """The commands that a text program is told to launch."""
    runs_code = _program(words) in ("awk", "perl")
    for i, word in enumerate(words):
        for name, option in LAUNCHES.items():
            if (match := option.fullmatch(word)) and name in map(_name, words[:i]):
                glued = match.groupdict().get("command")
                yield [glued, *words[i + 1:]] if glued else words[i + 1:]
        if runs_code and TEXT_CALL.search(word):
            yield [word]
            if "ARGV" in word:
                yield words[i + 1:]


def _runs_its_input(words: list[str]) -> bool:
    if _program(words) in TEXT_PROGRAMS:
        return False
    return any(_name(word) in SHELLS for word in words) or (
        any(map(_is_python, words)) and (words[-1] == "-" or _is_python(words[-1])))


class Command(NamedTuple):
    words: list[str]
    #: It stands in an unquoted `$(...)` whose output is run.
    is_output_run: bool


def _pipelines(text: str, is_script: bool) -> list[list[Command]]:
    """The simple commands, grouped by the pipe that joins them."""
    # Without this the 2 of `2>&1` would count as an argument.
    text = re.sub(r"(?<!\S)\d+(?=[<>])", "", text)
    # A pipe at the end of a line goes on in the next one.
    text = re.sub(r"(\|&?)\s*\n\s*", r"\1 ", text)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=OPERATORS)
    lexer.whitespace, lexer.commenters, lexer.whitespace_split = " \t\r", "", True
    pipelines = [[Command([], False)]]
    # For each bracket still open, whether the output of what it holds is run.
    brackets: list[bool] = []
    redirect = ""
    for word in lexer:
        words = pipelines[-1][-1].words
        if REDIRECT.fullmatch(word):
            redirect = word
        elif word in ("|", "|&"):
            pipelines[-1].append(Command([], brackets[-1:] == [True]))
        elif word and not word.strip(OPERATORS):
            for sign in word:
                if sign == "(":
                    brackets.append(brackets[-1:] == [True] or _runs_output(words, is_script or bool(brackets)))
                elif sign == ")" and brackets:
                    brackets.pop()
            pipelines.append([Command([], brackets[-1:] == [True])])
        elif redirect:
            # A here-string is the program's input, as good as `-c`. The rest are file names.
            words += ["-c", word] if redirect == "<<<" else []
            redirect = ""
        else:
            words.append(word)
    return pipelines


def _runs_output(words: list[str], is_script: bool) -> bool:
    """Whether the `$(` that ends `words` gives its output to a shell."""
    return words[-1:] == ["$"] and any(
        _program(command) not in TEXT_PROGRAMS and _takes_shell_text(command[:-1], is_script)
        for command in (words, *_launched(words)))


def _takes_shell_text(before: list[str], is_script: bool) -> bool:
    """Whether a shell is sure to run the word that comes after `before`."""
    if not _program(before):
        return is_script
    names = {_name(word) for word in before}
    return bool(names & RUNNERS) or (bool(names & INTERPRETERS) and re.fullmatch(r"-\w*c", before[-1]) is not None)


def _program(words: list[str]) -> str:
    is_uv = is_value = False
    for word in words:
        if is_value or (is_uv and word in VALUED):
            is_value = not is_value
        elif not (_name(word) in BEFORE or word.startswith("-") or re.match(r"\w+=|\d+[smh]?$", word)):
            return _name(word)
        is_uv = is_uv or _name(word) == "uv"
    return ""


def _in_heredoc(before: str, heredoc: re.Match[str], after: str, tags: Tags) -> Iterator[str]:
    fed = re.split(r"[;&|(\n]", before)[-1].split()
    rest = heredoc["rest"] + (after.lstrip() if heredoc["rest"].rstrip().endswith("|") else "")
    piped_to = re.split(r"[\s|]+", rest.partition("\n")[0])
    # In `bash -c "$(cat <<'E'` the program that reads it stands before the substitution.
    around = re.split(r"[;&|(\n]", before.rpartition("$(")[0])[-1].split()
    reaches_a_shell = any(_name(word) in SHELLS for word in piped_to + around)
    if any(_is_python(word) for word in fed + piped_to):
        yield from _in_code(heredoc["body"], tags)
    elif reaches_a_shell or any(_program(words) not in TEXT_PROGRAMS for words in (fed, *_launched(fed))):
        # An escape may belong to quotes around the whole heredoc, which are gone when its text runs.
        yield from _live_parts(re.sub(r"\\([$`])", r"\1", heredoc["body"]), tags)
    elif any(map(_is_python, around)):
        yield from _in_code(heredoc["body"], tags)
    if not heredoc["quote"]:
        for inner in SUBSTITUTION.findall(ESCAPED_OR_BACKTICKS.sub(_with_dollars, heredoc["body"]).replace("\\$", "$")):
            yield from _live_parts(inner, tags)


def _in_words(words: list[str], tags: Tags) -> Iterator[str]:
    for i, word in enumerate(words):
        if SYNTAX.search(word):
            if re.fullmatch(r"-\w*c", words[i - 1]) and any(map(_is_python, words[:i])):
                yield from _in_code(word, tags)
            else:
                yield from _live_parts(word, tags, _takes_shell_text(words[:i], True))
        if re.search(r"\s", word):
            continue
        if module := MODULE.search(word):
            yield from _if_live(module["fixture"] or module["name"] or "", words[i + 1:], tags)
        elif (name := _script_name(word, tags)) and _is_launched(words[:i]):
            yield from _if_live(name, words[i + 1:], tags)
    yield from _in_pytest(words)
    yield from _in_scheduled_run(words)


def _script_name(word: str, tags: Tags) -> str:
    """The module that the file `word` holds, or "" when it is none of ours."""
    if script := SCRIPT_PATH.search(word):
        return script["name"] or script["fixture"].replace("/", ".")
    if bare := BARE_SCRIPT.fullmatch(word):
        return next((module for module, _ in tags if module.rpartition(".")[2] == bare[1]), "")
    return ""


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
    for arguments in PYTHON_CALL.findall(code):
        # A list of strings is one command, a word in each.
        yield from _live_parts(" ".join(map(_unquoted, re.findall(STRING, arguments))), tags)
    code = code.replace(";", "\n")
    for pattern in IN_CODE:
        for name in re.findall(r"[\w.]+", " ".join(pattern.findall(code))):
            if any(is_live for (module, _), is_live in tags.items() if module in (name, f"tests.fixtures.{name}")):
                yield f"`{name}`, from Python code"


def _unquoted(string: str) -> str:
    """What a Python string holds."""
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], string[1:-1])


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
    names = {_name(word) for word in words if not SYNTAX.search(word)}
    images = words if {"start", "restart"} & names else words[-1:] if "run" in names else []
    if "docker" in names and any(map(PIPELINE_IMAGE.search, images)):
        yield "the scheduled pipeline, in its container"
    is_only_parsed = re.search(r"(?:^|[ /])(?:%s)(?: -\w+)* -\w*n" % "|".join(INTERPRETERS), " ".join(words))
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
