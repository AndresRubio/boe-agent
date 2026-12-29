"""The ways PostgreSQL writes a string, a quoted identifier and a comment, as pieces of a
regular expression.

Used with `re.S` and without `re.I`, because the tag of `$A$…$A$` is case sensitive. Two
forms are not followed: a nested comment, which ends here at the first `*/`, and an `E'…'`
string continued in quotes on the next line.
"""

#: `E'…'`, where a backslash escapes the quote; `$label$…$label$`; and `'…'`, where only
#: doubling does. After a letter, digit or `$`, neither `E` nor `$` opens anything: they are
#: part of a name (`a$b$`).
STRING = (
    r"(?<![\w$])[eE]'(?:[^'\\]|\\.|'')*'"
    r"|(?<![\w$])\$(?P<label>(?:[^\W\d]\w*)?)\$.*?\$(?P=label)\$"
    r"|'(?:[^']|'')*'"
)
#: `"a""b"` comes out as two in a row, which mask or name the same as one.
BETWEEN_QUOTES = r'"[^"]*"'
COMMENT_PATTERN = r"--[^\n\r]*|/\*.*?\*/"
