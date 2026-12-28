"""Qué lee cada rol de la demo y qué ve el modelo: una sola lista para las dos
cosas (diseño de la demo §3, §5.2).

Sólo dos funciones leen la base: `texto_del_esquema`, que lee sólo su
catálogo, y `listas_cerradas`, que lee los valores de unas columnas de las
vistas del chat. `roles_demo.sql` lleva entre `MARCA_INICIO` y `MARCA_FIN` lo
que genera `bloque_de_permisos`, y un test exige que sea igual: la lista que ve
el modelo y la que concede el rol no pueden divergir.

El chat no lee `public`: lee `ESQUEMA_CHAT`, una vista por relación de
`RELACIONES_CHAT` que tapa los NIF de personas físicas y un envoltorio por
función de `FUNCIONES`. Las vistas las crea un `DO` de `roles_demo.sql` con la
lista que el bloque generado le pasa.
"""

from collections import defaultdict

from psycopg import errors
from psycopg.sql import SQL, Identifier, Literal

from boe_agent.db import cifras_guardadas, corridas
from boe_agent.db.migraciones import EsquemaIncompleto

ROL_PAGINAS = "boe_demo_paginas"
ROL_CHAT = "boe_demo_chat"
#: El dueño de las vistas y funciones de `demo_chat`: no entra, lee lo que leen
#: las páginas. Una vista corre con los derechos de su dueño y un `SECURITY
#: DEFINER` con los del suyo; sin él serían los del superusuario.
ROL_DEFINIDOR = "boe_demo_definidor"

VISTAS = (
    "v_adjudicacion",
    # El día en que el BOE publicó un anuncio (`0033`), en lugar de `l0_documentos`.
    "v_anuncio_publicado",
    "v_cobertura",
    "v_concesion_rollup",
    "v_metrica_composicion",
    "v_metrica_concentracion_convocante",
    "v_metrica_concentracion_organo",
    "v_metrica_dependencia_beneficiario",
    "v_metrica_fin_de_mes",
    "v_metrica_pares_repetidos",
    "v_metrica_procedimiento",
    "v_metrica_ruta",
    "v_metrica_solapamiento",
    "v_retraso_publicacion",
    "v_ruta_convocatoria",
    "v_ventanas_barridas",
)

TAXONOMIAS = (
    "actividades",
    "beneficiarios",
    "finalidades",
    "instrumentos",
    "objetivos",
    "regiones",
    "reglamentos",
    "sectores",
)

#: Las tablas base que el modelo ve. `contrato` no: `v_adjudicacion` lleva
#: sus columnas útiles y la regla del lote, sin `importe_adjudicacion`
#: (`COLUMNAS_FUERA_DEL_CHAT`). Eso no quita la trampa de los lotes: el dinero
#: de un lote se repite en cada adjudicatario y sólo cuenta una vez con la regla.
TABLAS_DEL_CHAT = (
    "concesion",
    "entidad",
    "entidad_nombre",
    "convocante",
    "convocante_grafia",
    "organo",
    "organo_grafia",
    "ruta_convocatoria",
    *TAXONOMIAS,
)

RELACIONES_CHAT = VISTAS + TABLAS_DEL_CHAT

#: El esquema que lee el rol del chat: sus vistas y envoltorios tapan los NIF
#: de personas físicas. `contrato` no tiene vista: `buscar_adjudicatarios`,
#: que la lee, corre como su dueño (`SECURITY DEFINER`).
ESQUEMA_CHAT = "demo_chat"

#: Las columnas de una relación del chat que su vista de `ESQUEMA_CHAT` no lleva:
#: el importe facial de una concesión, que sumado sobreestima el dinero en las
#: garantías, y el importe de una adjudicación, que se repite en cada
#: adjudicatario del lote. Las páginas y `ficha` siguen leyéndolas en `public`,
#: y el definidor lee las dos relaciones enteras: los `buscar_*` leen
#: `public.concesion` como él.
#:
#: Tampoco lleva los dos hashes de una concesión. Se calculan sobre el registro
#: sin tapar, y quien los lee puede comprobar con ellos un NIF tapado.
#:
#: Esconder los dos importes evita que el modelo los sume. No evita la misma
#: trampa por otra columna: `importe_lote` también se repite en cada
#: adjudicatario del lote, y sumarlo sin `FILTER (WHERE representa_al_lote)` da
#: 10.466.508.482,06 € contra los 2.029.756.308,06 € de la regla del lote en la
#: copia de puntuación (5,2 veces; medido en la revisión adversaria del
#: 2026-10-18, PROGRESS §62). p11 falló así en la corrida de desarrollo de 6e4150687978 y en
#: la de control del prompt viejo. Sólo lo frenan la regla del prompt y la
#: descripción de `v_adjudicacion`, que lo dicen.
COLUMNAS_FUERA_DEL_CHAT = {
    "concesion": ("content_hash", "fila_hash", "importe"),
    "v_adjudicacion": ("importe_adjudicacion",),
}

#: La unión de los `TABLAS_EXIGIDAS` de `cobertura`, `retrasos`, `buscar`,
#: `metricas` y `ficha` (las páginas corren su código, nunca SQL del modelo).
#: Con `RELACIONES_PAGINAS_GUARDADAS` suma también los `TABLAS_EXIGIDAS_GUARDADAS`,
#: y un test de `tests/web/` lo exige. Las tres métricas de `0035`,
#: `v_retraso_convocante` (`0038`, la lee `/retrasos`) y `v_metrica_cpv`,
#: `v_metrica_pyme` y `v_cobertura_paginas` (`0039`, las lee `/metricas`) están
#: aquí y no en `VISTAS`: las páginas las leen, el chat no, y así su huella no
#: cambia.
RELACIONES_PAGINAS = (
    "cola_de_trabajo", "concesion", "contrato", "contrato_cuarentena", "convocante",
    "convocante_grafia", "cuarentena", "entidad", "entidad_nombre", "l0_paginas",
    "observaciones_boe", "organo", "organo_grafia", "ruta_convocatoria", "v_adjudicacion",
    "v_adjudicacion_pyme", "v_cobertura", "v_cobertura_paginas", "v_cpv_anuncio",
    "v_metrica_composicion",
    "v_metrica_concentracion_convocante",
    "v_metrica_concentracion_organo", "v_metrica_concentracion_organo_top3",
    "v_metrica_dependencia_adjudicatario", "v_metrica_dependencia_beneficiario",
    "v_metrica_fin_de_mes", "v_metrica_pares_organo_adjudicatario",
    "v_metrica_pares_repetidos", "v_metrica_procedimiento", "v_metrica_cpv",
    "v_metrica_pyme", "v_metrica_ruta", "v_metrica_solapamiento", "v_retraso_convocante",
    "v_retraso_publicacion",
    "v_ruta_convocatoria", "v_ventanas_barridas",
)

#: Las `mv_` de `0047`, que las páginas leen sin periodo. Su `GRANT` es
#: condicional: `roles_demo.sql` corre también sobre copias sin `0047`.
RELACIONES_PAGINAS_GUARDADAS = cifras_guardadas.RELACIONES_GUARDADAS

#: Las tablas de las que las páginas leen sólo unas columnas, con esas columnas.
#: `corrida` guarda `avisos` y `cuentas`, que la web no enseña. El `GRANT` es
#: condicional (`bloque_de_permisos`): `roles_demo.sql` corre también sobre
#: copias sin `0042`, y un `GRANT` a una tabla que no existe pararía el fichero.
COLUMNAS_PAGINAS = {"corrida": corridas.COLUMNAS_DE_LA_WEB}

#: Las funciones que las vistas permitidas y las páginas llaman. Un test las
#: compara con lo que `pg_depend` dice que llaman las vistas.
FUNCIONES = (
    "buscar_adjudicatarios(text)",
    "buscar_convocantes(text)",
    "buscar_convocatorias(text)",
    "buscar_entidades(text)",
    "buscar_organos(text)",
    "clave_adjudicatario(text,text)",
    "normalizar_busqueda(text)",
)

#: Las funciones de `public` que llaman las vistas de `RELACIONES_CHAT`: PostgreSQL
#: comprueba EXECUTE de una función de una vista como quien la consulta, no como su
#: dueño: el chat las ejecuta aunque no lea nada de `public`, y sin USAGE en
#: `public` no puede nombrarlas. Un test las saca de `pg_depend`.
FUNCIONES_DE_LAS_VISTAS_DEL_CHAT = ("clave_adjudicatario(text,text)",)

#: El ajuste de sesión con el que el bloque generado pasa al `DO` de
#: `roles_demo.sql` la lista de vistas que crear en `ESQUEMA_CHAT`.
AJUSTE_RELACIONES_CHAT = "boe_demo.relaciones_del_chat"

MARCA_INICIO = "-- inicio del bloque que genera pregunta/esquema.py: no se edita a mano"
MARCA_FIN = "-- fin del bloque generado"

#: Qué es una fila de cada relación que ve el modelo, en una línea.
DESCRIPCIONES = {
    "v_adjudicacion": (
        "contrato vigente (anuncio, lote, adjudicatario): importe_propio por adjudicatario; "
        "por lotes, importe_lote donde representa_al_lote"
    ),
    "v_anuncio_publicado": (
        "un anuncio descargado del BOE y su día de publicación (fecha), tenga o no contrato "
        "vigente; al contar contratos o anuncios con contrato, únelo a v_adjudicacion"
    ),
    "v_cobertura": (
        "una cifra de cobertura (libro, figura, ventana): numerador sobre denominador "
        "y la población que mide; nunca un porcentaje"
    ),
    "v_concesion_rollup": (
        "una concesión vigente de BDNS con su convocante_id; el dinero es "
        "ayuda_equivalente, sin el importe facial"
    ),
    "v_metrica_composicion": (
        "un valor de un eje de un libro: concesiones por instrumento, nivel1 o tipo_entidad, "
        "contratos por dominio_politica; filtra libro y eje, no sumes ejes ni libros"
    ),
    "v_metrica_concentracion_convocante": (
        "un convocante de concesiones, sólo por convocante_id (el nombre está en "
        "convocante): beneficiarios, euros, euros del mayor y de los tres mayores, HHI"
    ),
    "v_metrica_concentracion_organo": (
        "un órgano comprador de contratos: adjudicatarios, euros, euros sin clave y "
        "compartidos, euros del mayor e índice HHI"
    ),
    "v_metrica_dependencia_beneficiario": (
        "un beneficiario (clave): convocantes que le pagan, euros y los del "
        "convocante principal"
    ),
    "v_metrica_fin_de_mes": (
        "un mes de concesiones: euros del mes, del último día y de los últimos 3 días"
    ),
    "v_metrica_pares_repetidos": (
        "un par (convocante, beneficiario): concesiones, meses distintos y euros"
    ),
    "v_metrica_procedimiento": (
        "un procedimiento de contratación (procedimientos_raw, en plural: 'Abierto', "
        "'Restringido'…): anuncios, lotes y euros una vez por lote, y euros sin clave"
    ),
    "v_metrica_ruta": (
        "una (versión del clasificador, nivel1): convocatorias y euros por clase de "
        "ruta de concesión, en horquilla; nunca una cuota"
    ),
    "v_metrica_solapamiento": (
        "un NIF que es beneficiario de concesiones y adjudicatario de contratos: "
        "cifras de cada libro por separado, nunca sumadas"
    ),
    "v_retraso_publicacion": (
        "un mes de concesión: concesiones y retraso de publicación (mín, p50, p90, "
        "máx, en días) con su horizonte de observación"
    ),
    "v_ruta_convocatoria": (
        "una (convocatoria, nivel1) con concesiones vigentes: concesiones, euros y su "
        "clase de ruta (regex-v1); clase nula si no está clasificada"
    ),
    "v_ventanas_barridas": (
        "un mes de ventanas de concesiones recogidas: ventanas barridas, días del mes "
        "y horizonte de observación en días"
    ),
    "concesion": (
        "una versión de una concesión de BDNS (vigente si valid_to es nulo); el "
        "dinero es ayuda_equivalente"
    ),
    "entidad": (
        "una entidad beneficiaria de BDNS (clave 'nif:…' o 'idp:…'), con su NIF o "
        "id_persona y su tipo"
    ),
    "entidad_nombre": (
        "una grafía del nombre de una entidad tal como la fuente la publicó "
        "(nombre_raw), con las veces vista"
    ),
    "convocante": (
        "un convocante (pagador) de BDNS, por sus tres niveles normalizados nivel1, "
        "nivel2 y nivel3"
    ),
    "convocante_grafia": (
        "un triple de niveles crudo (nivel1_raw, nivel2_raw, nivel3_raw) de BDNS, con "
        "las veces vista y su convocante_id"
    ),
    "organo": (
        "un órgano comprador del BOE por nif_organo, con su dominio_politica y sus "
        "contratos vigentes; importe_adjudicacion_vigente ya cuenta cada lote una vez"
    ),
    "organo_grafia": (
        "una grafía cruda (nombre, nuts, departamento) bajo un nif_organo del BOE, "
        "con las veces vista"
    ),
    "ruta_convocatoria": (
        "la clase de ruta de una convocatoria según una versión del clasificador "
        "(id_convocatoria, version): clase, regla y método"
    ),
    "actividades": (
        "una versión de una entrada del catálogo de actividades (secciones CNAE) de "
        "BDNS (id, descripcion); la vigente tiene valid_to nulo"
    ),
    "beneficiarios": (
        "una versión de una entrada del catálogo de tipos de beneficiario de BDNS "
        "(id, descripcion); la vigente tiene valid_to nulo"
    ),
    "finalidades": (
        "una versión de una entrada del catálogo de finalidades de BDNS (id, "
        "descripcion); la vigente tiene valid_to nulo"
    ),
    "instrumentos": (
        "una versión de una entrada del catálogo de instrumentos de ayuda de BDNS "
        "(id, descripcion); la vigente tiene valid_to nulo"
    ),
    "objetivos": (
        "una versión de una entrada del catálogo de objetivos de BDNS (id, "
        "descripcion); la vigente tiene valid_to nulo"
    ),
    "regiones": (
        "una versión de una región del catálogo de BDNS (id, descripcion, id_padre, "
        "nivel); la vigente tiene valid_to nulo"
    ),
    "reglamentos": (
        "una versión de una entrada del catálogo de reglamentos de BDNS (id, "
        "descripcion); la vigente tiene valid_to nulo"
    ),
    "sectores": (
        "una versión de una entrada del catálogo de sectores de BDNS (id, "
        "descripcion); la vigente tiene valid_to nulo"
    ),
}


CONSULTA_COLUMNAS = (
    "SELECT table_name, column_name, data_type FROM information_schema.columns"
    " WHERE table_schema = %s AND table_name = ANY(%s)"
    " ORDER BY table_name, ordinal_position"
)


def bloque_de_permisos() -> str:
    """Las líneas `GRANT` de las páginas, las de las funciones que llaman las
    vistas del chat y, en un `SET` de `AJUSTE_RELACIONES_CHAT`, la lista del
    chat: una relación por línea, con cada columna de `COLUMNAS_FUERA_DEL_CHAT`
    tras un `-` (`v_adjudicacion -importe_adjudicacion`). En orden fijo,
    terminadas en `\\n`. Pura.

    Se genera para que la lista que el modelo ve (`RELACIONES_CHAT`) sea la que
    el rol concede: escrita dos veces, un día una tabla aparecería en el
    esquema del prompt y el rol la negaría, o al revés. Va en un `SET` porque un
    `DO` no recibe argumentos, y así lee la lista sin que nadie la copie."""
    lineas = [f"GRANT SELECT ON public.{r} TO {ROL_PAGINAS};"
              for r in sorted(RELACIONES_PAGINAS)]
    lineas.extend(
        f"DO $$ BEGIN IF to_regclass('public.{t}') IS NOT NULL THEN"
        f" GRANT SELECT ({', '.join(c)}) ON public.{t} TO {ROL_PAGINAS}; END IF; END $$;"
        for t, c in sorted(COLUMNAS_PAGINAS.items()))
    lineas.extend(
        f"DO $$ BEGIN IF to_regclass('public.{r}') IS NOT NULL THEN"
        f" GRANT SELECT ON public.{r} TO {ROL_PAGINAS}; END IF; END $$;"
        for r in sorted(RELACIONES_PAGINAS_GUARDADAS))
    lineas.extend(f"GRANT EXECUTE ON FUNCTION public.{f} TO {ROL_PAGINAS};"
                  for f in FUNCIONES)
    lineas.extend(f"GRANT EXECUTE ON FUNCTION public.{f} TO {ROL_CHAT};"
                  for f in FUNCIONES_DE_LAS_VISTAS_DEL_CHAT)
    # El dueño de los envoltorios de `demo_chat` llama a las funciones de `public`
    # con sus propios derechos: justo éstas, y nada más de `public` que lo que
    # sus vistas leen (concedido en el bucle de `roles_demo.sql`).
    lineas.extend(f"GRANT EXECUTE ON FUNCTION public.{f} TO {ROL_DEFINIDOR};"
                  for f in FUNCIONES)
    lineas.append(f"SET {AJUSTE_RELACIONES_CHAT} = '")
    lineas.extend(" ".join((r, *(f"-{c}" for c in COLUMNAS_FUERA_DEL_CHAT.get(r, ()))))
                  for r in sorted(RELACIONES_CHAT))
    lineas.append("';")
    return "".join(f"{linea}\n" for linea in lineas)


#: Las columnas de lista cerrada que la revisión del SQL comprueba, y las
#: relaciones del chat de las que se leen sus valores. `nivel1` está también en
#: `v_ruta_convocatoria` y `v_metrica_ruta`, con los valores de `concesion`:
#: leerlas costaría 0,3 y 0,8 s más al arrancar por nada nuevo (medido en la
#: copia con enero–junio, 2026-10-25).
LISTAS_CERRADAS = {
    "nivel1": ("concesion", "v_concesion_rollup", "convocante"),
    "procedimiento_raw": ("v_adjudicacion",),
    "procedimientos_raw": ("v_metrica_procedimiento",),
    "tipo_contrato_raw": ("v_adjudicacion",),
}
CONSULTA_LISTA = SQL("SELECT DISTINCT {c} FROM {e}.{r} WHERE {c} IS NOT NULL")
#: El `statement_timeout` de cada lectura de `listas_cerradas`, sólo dentro de su transacción.
#: Unas 2,5 veces lo que tardó la más lenta con la caché fría a 11 MiB/s y 1 GiB, cerca de lo
#: peor de un `db.t4g.micro` (`hechos-medidos.md`), y las dos que recorren `concesion` caben
#: en los 20 min que `demo.sh` espera a la web.
LIMITE_LISTAS = "5min"


def listas_cerradas(conn) -> dict[str, dict[str, frozenset[str]]]:
    """Los valores distintos y no nulos de cada columna de `LISTAS_CERRADAS` en
    cada una de sus relaciones, leídos de `ESQUEMA_CHAT` como los lee el rol del
    chat, en el orden de `LISTAS_CERRADAS`, con `LIMITE_LISTAS` en vez del límite
    del rol. Deshace, y con ello el límite. Lanza `EsquemaIncompleto` si falta
    una relación o su columna.

    Los valores se leen de la copia y no se escriben aquí: `convocante` guarda
    `nivel1` en minúsculas y `concesion` en mayúsculas, y un mes nuevo puede
    traer un tipo de contrato más. Lo que el modelo compara es lo que hay.

    El límite es propio porque los 10 s del rol son para el SQL del modelo,
    y esta lectura es nuestra y fija: con la caché fría recorre `concesion`
    entera. `SET LOCAL` muere con el `rollback`, como en
    `ejecucion.cobertura_de`, y quien llama abre otra conexión para el SQL del
    modelo."""
    listas: dict[str, dict[str, frozenset[str]]] = {}
    try:
        conn.execute(SQL("SET LOCAL statement_timeout = {}").format(Literal(LIMITE_LISTAS)))
        for columna, relaciones in LISTAS_CERRADAS.items():
            listas[columna] = {}
            for relacion in relaciones:
                consulta = CONSULTA_LISTA.format(
                    c=Identifier(columna), e=Identifier(ESQUEMA_CHAT), r=Identifier(relacion))
                try:
                    filas = conn.execute(consulta).fetchall()
                except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege) as exc:
                    raise EsquemaIncompleto(f"el chat no ve {relacion}.{columna}") from exc
                listas[columna][relacion] = frozenset(str(v) for (v,) in filas)
    finally:
        conn.rollback()
    return listas


def texto_del_esquema(conn) -> str:
    """Cada relación que ve el modelo, en el orden de `RELACIONES_CHAT`:
    `nombre — descripción` y debajo sus columnas con su tipo, tal y como las
    ve la conexión en `ESQUEMA_CHAT` (con el rol del chat, sólo las de sus
    vistas). Lanza `EsquemaIncompleto` si falta alguna. Deshace.

    Se lee del catálogo para que una columna nueva aparezca sin tocar este
    módulo, y de `ESQUEMA_CHAT` y no de `public` porque es lo que el rol lee:
    sus vistas tienen los nombres, el orden y los tipos de lo que tapan, así
    que el texto, y la huella del prompt, no cambian."""
    relaciones = RELACIONES_CHAT
    try:
        filas = conn.execute(CONSULTA_COLUMNAS, (ESQUEMA_CHAT, list(relaciones))).fetchall()
    finally:
        conn.rollback()
    columnas = defaultdict(list)
    for tabla, columna, tipo in filas:
        columnas[tabla].append(f"{columna} {tipo}")
    faltan = [r for r in relaciones if r not in columnas]
    if faltan:
        raise EsquemaIncompleto(f"el chat no ve: {', '.join(faltan)}")
    return "\n".join(
        f"{r} — {DESCRIPCIONES[r]}\n  {', '.join(columnas[r])}" for r in relaciones
    )
