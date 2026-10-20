"""La copia para mypy de `_FilaVigenteSinContenido` no se aparta de la generada.

En ejecución esa clase se genera desde `_FilaVigenteConContenido._fields`
quitando `contenido`; mypy no sabe leer esa forma, así que un bloque
`if TYPE_CHECKING:` la escribe a mano. Nada en ejecución ve esa copia: si
alguien cambia los campos de `_FilaVigenteConContenido` y no la copia, mypy
razonaría sobre una fila que no existe. Este test lee la copia del fuente y la
compara campo a campo, tipo incluido, con la clase que sí se ejecuta.
"""

from __future__ import annotations

import ast
import inspect

from boe_agent.db import paginas_redactadas


def _campos_de_la_copia_para_mypy() -> list[tuple[str, str]]:
    arbol = ast.parse(inspect.getsource(paginas_redactadas))
    for nodo in arbol.body:
        if (
            isinstance(nodo, ast.If)
            and isinstance(nodo.test, ast.Name)
            and nodo.test.id == "TYPE_CHECKING"
        ):
            for hijo in nodo.body:
                if isinstance(hijo, ast.ClassDef) and hijo.name == "_FilaVigenteSinContenido":
                    return [
                        (campo.target.id, ast.unparse(campo.annotation))
                        for campo in hijo.body
                        if isinstance(campo, ast.AnnAssign) and isinstance(campo.target, ast.Name)
                    ]
    raise AssertionError("no hay copia de _FilaVigenteSinContenido bajo TYPE_CHECKING")


def test_la_copia_para_mypy_tiene_los_campos_y_tipos_de_la_generada():
    generada = paginas_redactadas._FilaVigenteSinContenido
    en_ejecucion = [(campo, generada.__annotations__[campo].__name__) for campo in generada._fields]
    assert _campos_de_la_copia_para_mypy() == en_ejecucion
