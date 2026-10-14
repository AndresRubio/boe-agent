"""Leer una migración como TEXTO, en un solo sitio.

Varios tests atan el código a lo que el esquema dice de verdad leyendo el
`.sql`: `test_mascara.py` compara las `CHECK ... NOT LIKE '%*%'` contra
`boe_agent.dominio.mascara.MASCARA`, `test_nif.py` compara los patrones de
`entidad_nif_es_una_forma_publicada` contra `boe_agent.dominio.nif`, y
`test_parseo_concesiones.py` ata el conjunto de campos de `Concesion` al de
columnas de la tabla real. Los tres necesitan lo mismo: encontrar el
fichero, y recortar el trozo de SQL que les interesa.

**Por qué esto es un módulo y no tres ayudantes parecidos.** Porque ya
pasó. `test_mascara.py` y `test_nif.py` se escribieron en el mismo commit
con la misma función de recorte copiada, se arregló un defecto en una
(los comentarios del `.sql` se contaban como si fueran SQL) y la otra se
quedó atrás -- con la consecuencia exacta de siempre: retirar una forma de
NIF de la CHECK y dejarla **citada en un comentario** dejaba los dos tests
textuales en verde, y al revés, un comentario inocuo que citase un regex
los ponía rojos sin tocar el esquema. Es el mismo defecto que hizo nacer
`boe_agent.dominio.mascara`, un piso más arriba: dos copias de la misma lógica se
comportan igual hasta el día exacto en que divergen.

Sin dependencias fuera de la librería estándar.
"""

from __future__ import annotations

import re
from pathlib import Path

#: Raíz del repositorio, derivada de la posición de este fichero:
#: `tests/apoyo/migracion_texto.py` -> apoyo -> tests -> raíz.
RAIZ = Path(__file__).resolve().parents[2]

#: Lo que `constraints_que_mencionan` devuelve por una guarda escrita EN
#: LÍNEA sobre la columna, sin `CONSTRAINT nombre`. PostgreSQL las acepta y
#: les pone un nombre automático, así que existen y se pueden escribir --
#: pero no hay nombre que declarar en una lista, y por tanto no hay forma
#: de vigilarlas una a una. Sale con este centinela para que quien la
#: escriba se vea obligado a nombrarla.
SIN_NOMBRE = "<guarda sin nombre, en línea sobre la columna>"


def ruta(nombre: str) -> Path | None:
    """La migración `nombre` en `migraciones/` de ESTE repositorio, o
    `None` si no está.

    Un único candidato, a propósito: mirar el árbol de trabajo de otro
    checkout para decidir si una atadura de éste pasa es la clase de
    acoplamiento entre worktrees que el proyecto ya descartó una vez."""
    candidata = RAIZ / "migraciones" / nombre
    return candidata if candidata.is_file() else None


def ultima_que_define(constraint: str) -> Path:
    """La migración de mayor número que declara `CONSTRAINT <constraint>`.

    **Falla si ninguna lo hace**, y ésa es toda su razón de existir
    (revisión de dientes, m-3). Las ataduras que comparan una constante de
    Python contra el texto del esquema colgaban de un `skipif` sobre el
    NOMBRE DEL FICHERO (`ruta("0008_entidades.sql") is None`), así que
    superseder `0008` por un `0009` dejaba cinco de esas ataduras sin
    vigilar y con código de salida 0. Un `skip` es un test que dejó de
    vigilar y que lo dice en la línea de resumen que nadie lee -- y estas
    ataduras existen precisamente porque "una CHECK y su constante se
    separan el día que alguien toque una de las dos".

    Se busca por el nombre de la restricción y no por el del fichero
    porque la restricción es lo que la atadura ata: si un `0009` la
    redefine, lo que hay que comparar es la definición vigente, que es la
    última. Si la restricción desaparece del esquema entero, eso es un
    rojo y no un salto: es lo que convierte la promesa en restricción.

    Los comentarios se quitan antes de buscar: las cabeceras de este
    proyecto citan nombres de restricción al razonar sobre ellos.
    """
    marca = re.compile(rf"\bCONSTRAINT\s+{re.escape(constraint)}\b")
    definidas = [
        sql
        for sql in sorted((RAIZ / "migraciones").glob("*.sql"))
        if marca.search(sin_comentarios(sql.read_text(encoding="utf-8")))
    ]
    assert definidas, (
        f"ninguna migración de migraciones/ declara CONSTRAINT "
        f"{constraint!r}. Esta atadura existe para comparar esa restricción "
        f"contra la constante de Python que dice espejar, así que su "
        f"desaparición es un fallo y no un motivo para saltarse el test"
    )
    return definidas[-1]


def sin_comentarios(sql: str) -> str:
    """`sql` con sus comentarios de línea (`-- ...`) quitados,
    conservando los saltos de línea para que las posiciones sigan
    cuadrando por líneas.

    Hace falta en cuanto un test busca una construcción **dentro** del
    SQL: los comentarios de este proyecto citan patrones a propósito
    -- `0007` explica que la primera versión de su guarda de máscara
    comprobaba `NOT LIKE '*%'`, y `0008` cita los patrones de DNI y NIE
    al razonar por qué NO los rechaza --, así que un barrido sobre el
    texto crudo cuenta esas citas como si fueran esquema.

    El `--` dentro de una cadena literal no abre comentario, así que se
    cuenta cuántas comillas simples van por delante en la misma línea: en
    número impar estamos dentro de una cadena. No maneja comentarios de
    bloque `/* */` ni literales de varias líneas -- ninguna migración los
    usa, y el día que alguna lo haga esto habrá que ampliarlo."""
    limpias = []
    for linea in sql.split("\n"):
        corte = None
        for pos in range(len(linea) - 1):
            if linea[pos : pos + 2] == "--" and linea.count("'", 0, pos) % 2 == 0:
                corte = pos
                break
        limpias.append(linea if corte is None else linea[:corte])
    return "\n".join(limpias)


def cuerpo_de_constraint(sql: str, nombre: str) -> str:
    """El SQL de la restricción `nombre`: desde su nombre hasta la
    siguiente `CONSTRAINT`, sin comentarios.

    Se recorta en la siguiente `CONSTRAINT` y no a un número fijo de
    caracteres porque con una ventana fija una restricción se lleva
    dentro parte de la de al lado -- medido: una CHECK cualquiera con una
    de máscara detrás aparecía como si fuera de máscara.

    Lanza `AssertionError` si la restricción no está en el fichero, nunca
    devuelve vacío en silencio: un test que busca una guarda y no la
    encuentra tiene que ponerse rojo, no pasar."""
    limpio = sin_comentarios(sql)
    marca = f"CONSTRAINT {nombre}"
    assert marca in limpio, (
        f"no hay ninguna {marca!r} en el SQL (fuera de comentarios): la guarda "
        f"que este test vigila no existe, o se ha renombrado"
    )
    inicio = limpio.index(marca) + len(marca)
    resto = limpio[inicio:]
    siguiente = resto.find("CONSTRAINT ")
    return resto if siguiente == -1 else resto[:siguiente]


#: El nombre de un objeto tal como puede escribirse en un `CREATE` o un
#: `DROP`: sin esquema o con `public.`, con comillas o sin ellas. Hoy ninguna
#: migración cualifica ni entrecomilla, pero la revisión adversaria de la
#: ronda 2 de la poda (2026-10-14) escribió una `0032` con
#: `public.v_metrica_composicion` y la búsqueda de la última definición siguió
#: leyendo la anterior.
NOMBRE_DE_OBJETO = r'(?:"?public"?\s*\.\s*)?"?{}"?(?![\w$])'

_MARCA_DE_VISTA = r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:MATERIALIZED\s+)?VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?" + NOMBRE_DE_OBJETO
_BORRADO_DE_VISTA = r"\bDROP\s+(?:MATERIALIZED\s+)?VIEW\s+(?:IF\s+EXISTS\s+)?"


def _fin_de_sentencia(sql: str, desde: int = 0) -> int:
    """La posición del primer `;` desde `desde` que no está dentro de un
    literal `'...'` ni de un cuerpo `$etiqueta$ ... $etiqueta$`, o `len(sql)`.
    `sql` va ya sin comentarios. Un `''` escapado abre y cierra a la vez."""
    pos = desde
    while pos < len(sql):
        caracter = sql[pos]
        if caracter == "'":
            cierre = sql.find("'", pos + 1)
            pos = len(sql) if cierre == -1 else cierre + 1
            continue
        etiqueta = re.match(r"\$\w*\$", sql[pos:]) if caracter == "$" else None
        if etiqueta:
            cierre = sql.find(etiqueta.group(0), pos + len(etiqueta.group(0)))
            pos = len(sql) if cierre == -1 else cierre + len(etiqueta.group(0))
            continue
        if caracter == ";":
            return pos
        pos += 1
    return len(sql)


def _ultima_que_define(marca_de_creacion: str, borrado: str, nombre: str, que: str) -> Path:
    """La migración de mayor número cuya última mención de `nombre` lo CREA.

    Recorre `migraciones/` en orden de aplicación apuntando cada `CREATE` y
    cada `DROP` del objeto; si lo último que le pasa es un `DROP` (en una
    migración posterior, o detrás de su último `CREATE` en la misma), el
    objeto ya no existe y eso es un rojo, como no encontrarlo. Un `DROP ...
    CASCADE` de otro objeto del que dependa no se ve desde el texto: eso sólo
    lo sabe el catálogo (`tests/db/test_definiciones_vigentes.py`)."""
    crea = re.compile(marca_de_creacion.format(re.escape(nombre)), re.IGNORECASE)
    nombrado = re.compile(NOMBRE_DE_OBJETO.format(re.escape(nombre)), re.IGNORECASE)
    sucesos: list[tuple[Path, str]] = []
    for sql in sorted((RAIZ / "migraciones").glob("*.sql")):
        limpio = sin_comentarios(sql.read_text(encoding="utf-8"))
        en_fichero = [(m.start(), "CREATE") for m in crea.finditer(limpio)]
        for m in re.finditer(borrado, limpio, re.IGNORECASE):
            # La lista de un DROP llega hasta su `;`: `DROP VIEW a, b CASCADE`.
            lista = limpio[m.end() : _fin_de_sentencia(limpio, m.end())]
            if any(nombrado.match(item.strip()) for item in lista.split(",")):
                en_fichero.append((m.start(), "DROP"))
        sucesos += [(sql, suceso) for _, suceso in sorted(en_fichero)]
    assert sucesos, (
        f"ninguna migración de migraciones/ declara {que} {nombre!r}. Esta "
        f"atadura existe para comparar su cuerpo contra la constante de "
        f"Python que dice espejar, así que su desaparición es un fallo y no "
        f"un motivo para saltarse el test"
    )
    ultimo_fichero, ultimo_suceso = sucesos[-1]
    assert ultimo_suceso == "CREATE", (
        f"{ultimo_fichero.name} borra {que} {nombre!r} y nada la vuelve a crear: "
        f"lo que esta atadura compara ya no existe en el esquema"
    )
    return ultimo_fichero


def ultima_que_define_vista(vista: str) -> Path:
    """La migración de mayor número que declara la vista `vista`.

    Mismo trato que `ultima_que_define`, y por el mismo motivo: se busca
    por el nombre de la vista y no por el del fichero, y su desaparición
    del esquema -- ninguna migración la crea, o la última que la menciona
    la borra -- es un rojo, no un motivo para saltarse el test."""
    return _ultima_que_define(_MARCA_DE_VISTA, _BORRADO_DE_VISTA, vista, "la vista")


def cuerpo_de_vista(sql: str, vista: str) -> str:
    """El SQL de la vista `vista`: desde su nombre hasta el `;` que la
    cierra, sin comentarios.

    El `;` que cierra es el primero fuera de un literal: un `';'` dentro del
    cuerpo no lo corta. Lanza `AssertionError` si la vista no está: un test
    que busca una guarda y no la encuentra tiene que ponerse rojo, no pasar."""
    limpio = sin_comentarios(sql)
    marca = re.search(_MARCA_DE_VISTA.format(re.escape(vista)), limpio, re.IGNORECASE)
    assert marca is not None, (
        f"no hay ninguna vista {vista!r} en el SQL (fuera de comentarios): la "
        f"guarda que este test vigila no existe, o se ha renombrado"
    )
    return limpio[marca.end() : _fin_de_sentencia(limpio, marca.end())]


_MARCA_DE_FUNCION = r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+" + NOMBRE_DE_OBJETO
_BORRADO_DE_FUNCION = r"\bDROP\s+FUNCTION\s+(?:IF\s+EXISTS\s+)?"


def ultima_que_define_funcion(funcion: str) -> Path:
    """La migración de mayor número que declara la función `funcion`.

    Mismo trato que `ultima_que_define_vista`, y por el mismo motivo: se
    busca por el nombre de la función y no por el del fichero, y su
    desaparición del esquema es un rojo, no un motivo para saltarse el
    test. P3b (2026-09-24), junto con `cuerpo_de_funcion`: la primera
    función que mira la máscara para clasificar una fila en vez de
    rechazarla (CHECK) o marcarla (vista). Un `DROP FUNCTION` de UNA
    sobrecarga cuenta como borrarla: aquí no se distinguen firmas."""
    return _ultima_que_define(_MARCA_DE_FUNCION, _BORRADO_DE_FUNCION, funcion, "la función")


def cuerpo_de_funcion(sql: str, funcion: str) -> str:
    """El SQL DENTRO del `$$ ... $$` de la función `funcion`, sin
    comentarios.

    Se corta en el `$$` que CIERRA el cuerpo y no en el primer `;`, a
    diferencia de `cuerpo_de_vista`: el cuerpo de una función puede llevar
    varios `;` propios (cada sentencia de un `WITH`, cada `SELECT`) antes
    de terminar. Lanza `AssertionError` si la función no está, o si abre
    su cuerpo con `$$` y no lo cierra nunca: un test que la busca y no la
    encuentra tiene que ponerse rojo, no pasar."""
    limpio = sin_comentarios(sql)
    marca = re.search(_MARCA_DE_FUNCION.format(re.escape(funcion)), limpio, re.IGNORECASE)
    assert marca is not None, (
        f"no hay ninguna función {funcion!r} en el SQL (fuera de comentarios): la "
        f"guarda que este test vigila no existe, o se ha renombrado"
    )
    resto = limpio[marca.end() :]
    apertura = resto.find("$$")
    assert apertura != -1, f"la función {funcion!r} no abre su cuerpo con `$$`"
    cierre = resto.find("$$", apertura + 2)
    assert cierre != -1, f"el `$$` que abre el cuerpo de {funcion!r} no se cierra nunca"
    return resto[apertura + 2 : cierre]


def literales_de_constraint(sql: str, nombre: str) -> list[str]:
    """Las cadenas entre comillas simples del cuerpo de esa restricción,
    en orden de aparición."""
    return re.findall(r"'([^']*)'", cuerpo_de_constraint(sql, nombre))


def cuerpo_de_columna_generada(sql: str, columna: str) -> str:
    """El SQL que va dentro del `GENERATED ALWAYS AS ( ... )` de
    `columna`, sin comentarios.

    Existe por la misma razón que `cuerpo_de_constraint`, un escalón al
    lado (integración, I-1): una columna generada también puede llevar
    una **copia** de algo que el código Python define -- `forma_juridica`
    lleva las diecisiete letras de la Orden EHA/451/2008, que
    `boe_agent.dominio.nif.LETRAS_DE_PERSONA_JURIDICA` define --, y la única
    forma de atar las dos copias es leer el `.sql` como texto. Un test de
    comportamiento no puede detectar una duplicación: las dos copias se
    comportan igual hasta el día exacto en que divergen.

    Se cuentan paréntesis desde el de apertura hasta su pareja, así que
    los paréntesis interiores (`left(nif, 1)`, `IN (...)`) no cortan el
    recorte antes de tiempo -- que es el defecto que
    `_columnas_con_nulabilidad` pagó por contarlos sobre el texto crudo.
    Los comentarios se quitan **antes**, así que ni una cita en prosa
    mete un paréntesis de más ni un patrón citado entra como si fuera
    esquema.

    Lanza `AssertionError` si la columna no existe o no es generada;
    nunca devuelve vacío en silencio."""
    limpio = sin_comentarios(sql)
    marca = re.search(
        rf"^\s*{re.escape(columna)}\s+[^\n]*?GENERATED\s+ALWAYS\s+AS\s*\(",
        limpio,
        re.MULTILINE,
    )
    assert marca is not None, (
        f"no hay ninguna columna generada {columna!r} en el SQL (fuera de "
        f"comentarios): la copia que este test vigila no existe, o se ha "
        f"renombrado"
    )
    profundidad = 0
    for pos in range(marca.end() - 1, len(limpio)):
        if limpio[pos] == "(":
            profundidad += 1
        elif limpio[pos] == ")":
            profundidad -= 1
            if profundidad == 0:
                return limpio[marca.end() : pos]
    raise AssertionError(
        f"el `GENERATED ALWAYS AS (` de {columna!r} no se cierra nunca"
    )


def literales_de_columna_generada(sql: str, columna: str) -> list[str]:
    """Las cadenas entre comillas simples de la expresión generada de
    `columna`, en orden de aparición."""
    return re.findall(r"'([^']*)'", cuerpo_de_columna_generada(sql, columna))


def constraints_que_mencionan(sql: str, caracter: str) -> set[str]:
    """Nombres de las restricciones cuyo cuerpo contiene `caracter`
    dentro de una cadena literal.

    Deliberadamente **no** busca `NOT LIKE`: una guarda equivalente
    escrita `CHECK (x !~ '\\*')` o `CHECK (position('*' in x) = 0)` en una
    migración futura viviría fuera de la red si el barrido reconociera
    una sola sintaxis. Lo que define a una guarda de máscara no es el
    operador, es que el carácter de máscara aparezca en ella.

    **Y mira también lo que va ANTES de la primera `CONSTRAINT`** (ronda
    de arreglo 2, Menor 3). La versión anterior partía el SQL por las
    marcas y recorría los trozos *entre* marcas, así que esa región
    quedaba fuera: ahí es donde vive una guarda escrita en línea sobre la
    columna (`nombre text CHECK (nombre NOT LIKE '*%')`), que PostgreSQL
    acepta y bautiza sola. Medido: una así -- con la máscara estrechada,
    el hueco exacto del Critical original -- dejaba el barrido en verde.
    Como no hay nombre que declarar en ninguna lista, sale con el
    centinela `SIN_NOMBRE`, y quien la escriba se encuentra con un rojo
    que le pide que la nombre.

    **Una vista también es una marca.** `CREATE VIEW <nombre>` y
    `CREATE OR REPLACE VIEW <nombre>` cuentan igual que `CONSTRAINT
    <nombre>`: el cuerpo de una vista puede llevar la regla de la máscara
    igual que una CHECK, y sin la marca salía como `SIN_NOMBRE` -- un
    centinela que no se puede declarar por una guarda que sí tiene nombre.
    La región de una vista acaba en su `;`: lo que venga detrás vuelve al
    centinela, para que la marca nueva no absorba una guarda en línea.

    **Y una función también, desde `0024` (P3b, 2026-09-24).**
    `CREATE FUNCTION <nombre>` y `CREATE OR REPLACE FUNCTION <nombre>`
    cuentan igual que una vista: el cuerpo de una función puede MIRAR la
    máscara para clasificar una fila (ni rechazarla ni marcarla -- sólo
    decidir qué forma devolver, como `buscar_adjudicatarios` con
    `nif_adjudicatario NOT LIKE '%*%'`) sin ser una CHECK ni una vista, y
    antes de esta marca ese `'%*%'` cae en la región anterior a la primera
    `CONSTRAINT`/`VIEW` y sale `SIN_NOMBRE` aunque la función tenga
    nombre. La diferencia con una vista es dónde acaba la región: el
    cuerpo de una función va entre `$$ ... $$` y por dentro puede llevar
    sus propios `;` -- cada sentencia de un `WITH`, cada `SELECT` --, así
    que cortar en el primer `;` cortaría a mitad de cuerpo. La región de
    una función acaba en el `$$` que CIERRA su cuerpo seguido de `;`; lo
    que venga detrás vuelve al centinela, igual que con una vista.

    Los comentarios se quitan antes, así que la cabecera de la migración
    -- que cita `'%*%'` varias veces y está toda por delante de la primera
    `CONSTRAINT` -- no produce un falso rojo permanente."""
    limpio = sin_comentarios(sql)
    marcas = list(
        re.finditer(
            r"CONSTRAINT\s+(\w+)"
            r"|CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(\w+)"
            r"|CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(\w+)",
            limpio,
            re.IGNORECASE,
        )
    )
    encontradas = set()

    def _menciona(fragmento: str) -> bool:
        return any(
            caracter in literal for literal in re.findall(r"'([^']*)'", fragmento)
        )

    if _menciona(limpio[: marcas[0].start()] if marcas else limpio):
        encontradas.add(SIN_NOMBRE)
    for i, coincidencia in enumerate(marcas):
        fin = marcas[i + 1].start() if i + 1 < len(marcas) else len(limpio)
        region = limpio[coincidencia.end() : fin]
        if coincidencia.group(2) is not None:
            # Una vista termina en su `;`, y lo que venga después NO es
            # suya: sin este corte, una guarda en línea escrita detrás de
            # una vista saldría con el nombre de la vista en vez de con el
            # centinela.
            corte = region.find(";")
            if corte != -1:
                region, sobrante = region[: corte + 1], region[corte + 1 :]
                if _menciona(sobrante):
                    encontradas.add(SIN_NOMBRE)
        elif coincidencia.group(3) is not None:
            # Una función termina en el primer `;` que va DESPUÉS del `$$`
            # que CIERRA su cuerpo, no en el primer `;` a secas: el cuerpo
            # mismo puede llevar varios. Y no en el literal `$$;` a secas
            # tampoco: `... $$ LANGUAGE sql STABLE;` cierra el cuerpo con
            # `$$` pero el `;` que termina la sentencia va unas palabras
            # más allá, y buscar `$$;` no lo encuentra nunca -- la región
            # se queda sin fin y absorbe lo que venga detrás.
            apertura = region.find("$$")
            cierre = region.find("$$", apertura + 2) if apertura != -1 else -1
            corte = region.find(";", cierre + 2) if cierre != -1 else -1
            if corte != -1:
                region, sobrante = region[: corte + 1], region[corte + 1 :]
                if _menciona(sobrante):
                    encontradas.add(SIN_NOMBRE)
        if _menciona(region):
            encontradas.add(
                coincidencia.group(1) or coincidencia.group(2) or coincidencia.group(3)
            )
    return encontradas

