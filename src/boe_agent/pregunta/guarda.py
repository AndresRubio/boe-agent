"""La comprobación previa del SQL del modelo (diseño de la demo §5.1, 4).

Capa `pregunta/`, pura. Una cortesía que da un mensaje claro, no la guarda:
la guarda es el rol `boe_demo_chat` (§3), y lo que el modelo escribe corre
siempre como sentencia preparada, que no admite dos órdenes. Por eso aquí
no se analiza SQL: un `;` dentro de un literal también se rechaza, y una CTE
que escribe pasa (la para el rol)."""

import re

_COMENTARIO = re.compile(r"\A\s*(?:--[^\n]*(?:\n|\Z)|/\*.*?\*/)", re.S)
_INICIO = re.compile(r"\A(?:(?:select|with)\b|\()", re.I)


class Rechazo(Exception):
    """Una consulta que la comprobación previa no deja pasar; `regla` dice cuál."""

    def __init__(self, regla: str):
        super().__init__(regla)
        self.regla = regla


def comprobar(sql: str) -> str:
    """`sql` sin los comentarios ni espacios del principio y sin un `;`
    final, si es una sola sentencia que empieza por `SELECT`, `WITH` o `(`.
    Si no, lanza `Rechazo`."""
    texto = sql
    while (m := _COMENTARIO.match(texto)):
        texto = texto[m.end():]
    texto = texto.strip()
    if texto.endswith(";"):
        texto = texto[:-1].rstrip()
    if not texto:
        raise Rechazo("la consulta está vacía")
    if ";" in texto:
        raise Rechazo("más de una sentencia")
    if not _INICIO.match(texto):
        raise Rechazo("no empieza por SELECT, WITH ni (")
    return texto
