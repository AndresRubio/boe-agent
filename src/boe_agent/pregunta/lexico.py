"""Las formas en que PostgreSQL escribe una cadena, un identificador entre
comillas y un comentario, como trozos de expresión regular.

Se usan con `re.S` y sin `re.I`, porque la etiqueta de `$A$…$A$` distingue
mayúsculas. Dos formas no se siguen: un comentario dentro de otro, que aquí
acaba en el primer `*/`, y una cadena `E'…'` que continúa entre comillas en la
línea siguiente.

Diseño: `docs/superpowers/specs/2026-10-01-demo-web-design.md` §5.1.
"""

#: `E'…'`, donde la barra escapa la comilla; `$etiqueta$…$etiqueta$`; y `'…'`,
#: donde sólo la escapa doblarla. Tras una letra, una cifra o un `$`, ni la `E` ni
#: el `$` abren nada: son parte de un nombre (`a$b$`).
CADENA = (
    r"(?<![\w$])[eE]'(?:[^'\\]|\\.|'')*'"
    r"|(?<![\w$])\$(?P<etiqueta>(?:[^\W\d]\w*)?)\$.*?\$(?P=etiqueta)\$"
    r"|'(?:[^']|'')*'"
)
#: `"a""b"` sale como dos seguidos, que tapan o nombran lo mismo que uno.
ENTRE_COMILLAS = r'"[^"]*"'
COMENTARIO = r"--[^\n\r]*|/\*.*?\*/"
