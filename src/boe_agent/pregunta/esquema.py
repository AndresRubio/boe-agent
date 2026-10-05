"""Qué lee cada rol de la demo y qué ve el modelo: una sola lista para las dos
cosas (diseño de la demo §3, §5.2).

Capa `pregunta/`, sin red; sólo `texto_del_esquema` (tarea 9) lee la base,
y sólo su catálogo. `roles_demo.sql` lleva entre
`MARCA_INICIO` y `MARCA_FIN` lo que genera `bloque_de_permisos`, y un test
exige que sea igual: la lista que ve el modelo y la que concede el rol no
pueden divergir.
"""

from collections import defaultdict

from boe_agent.db.migraciones import EsquemaIncompleto

ROL_PAGINAS = "boe_demo_paginas"
ROL_CHAT = "boe_demo_chat"

VISTAS = (
    "v_adjudicacion",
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
#: todas sus columnas útiles y la regla del lote (S9c); sumar
#: `contrato.importe_adjudicacion` cuenta 5,2 veces el dinero (diseño §1).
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

#: Lo que el rol del chat lee sin que el modelo lo vea: las cinco `buscar_*`
#: son `SECURITY INVOKER`, y `buscar_adjudicatarios` lee `contrato`.
SOLO_EL_ROL_CHAT = ("contrato",)

#: El día de publicación de un anuncio de contratos, nunca su texto.
COLUMNAS_L0_DOCUMENTOS = ("documento_id", "ventana")

#: La unión de los `TABLAS_EXIGIDAS` de `cobertura`, `retrasos`, `buscar`,
#: `metricas` y `ficha` (las páginas corren su código, nunca SQL del modelo).
#: Un test de `tests/web/` exige que siga siéndolo.
RELACIONES_PAGINAS = (
    "cola_de_trabajo", "concesion", "contrato", "contrato_cuarentena", "convocante",
    "convocante_grafia", "cuarentena", "entidad", "entidad_nombre", "l0_paginas",
    "observaciones_boe", "organo", "organo_grafia", "ruta_convocatoria", "v_adjudicacion",
    "v_cobertura", "v_metrica_composicion", "v_metrica_concentracion_convocante",
    "v_metrica_concentracion_organo", "v_metrica_dependencia_beneficiario",
    "v_metrica_fin_de_mes", "v_metrica_pares_repetidos", "v_metrica_procedimiento",
    "v_metrica_ruta", "v_metrica_solapamiento", "v_retraso_publicacion",
    "v_ruta_convocatoria", "v_ventanas_barridas",
)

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

MARCA_INICIO = "-- inicio del bloque que genera pregunta/esquema.py: no se edita a mano"
MARCA_FIN = "-- fin del bloque generado"

#: Qué es una fila de cada relación que ve el modelo, en una línea.
DESCRIPCIONES = {
    "v_adjudicacion": (
        "contrato vigente (anuncio, lote, adjudicatario): importe_propio por adjudicatario; "
        "por lotes, importe_lote donde representa_al_lote; nunca importe_adjudicacion"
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
        "un valor de un eje (tipo de entidad, nivel1, instrumento, dominio de "
        "política) de un libro: filas y euros"
    ),
    "v_metrica_concentracion_convocante": (
        "un convocante (convocante_id; nombre en convocante): beneficiarios, euros "
        "(su total), euros_top1 y euros_top3 (de su mayor y sus 3 mayores beneficiarios), HHI"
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
        "una versión de una concesión de BDNS (vigente si valid_to es nulo); el dinero es "
        "ayuda_equivalente, no importe; sin convocante_id (está en v_concesion_rollup)"
    ),
    "entidad": (
        "una entidad beneficiaria de BDNS (clave 'nif:…' o 'idp:…'), con su NIF o "
        "id_persona y su tipo; nombre_preferido va en mayúsculas: búscalo con buscar_entidades"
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
        "contratos vigentes"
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
    "l0_documentos": (
        "día de publicación BOE (ventana YYYY-MM-DD): una fila por descarga, "
        "únela por documento_id vía (SELECT DISTINCT documento_id, ventana FROM l0_documentos)"
    ),
}


CONSULTA_COLUMNAS = (
    "SELECT table_name, column_name, data_type FROM information_schema.columns"
    " WHERE table_schema = 'public' AND table_name = ANY(%s)"
    " ORDER BY table_name, ordinal_position"
)


def bloque_de_permisos() -> str:
    """Las líneas `GRANT` de los dos roles, en orden fijo, terminadas en
    `\\n`. Pura.

    Por qué se genera: la lista que el modelo ve (`RELACIONES_CHAT`) es la
    que el rol concede; escrita dos veces, un día una tabla aparecería en el
    esquema del prompt y el rol la negaría, o al revés."""
    lineas = [f"GRANT SELECT ON public.{r} TO {ROL_CHAT};"
              for r in sorted({*RELACIONES_CHAT, *SOLO_EL_ROL_CHAT})]
    columnas = ", ".join(COLUMNAS_L0_DOCUMENTOS)
    lineas.append(f"GRANT SELECT ({columnas}) ON public.l0_documentos TO {ROL_CHAT};")
    lineas.extend(f"GRANT SELECT ON public.{r} TO {ROL_PAGINAS};"
                  for r in sorted(RELACIONES_PAGINAS))
    lineas.extend(f"GRANT EXECUTE ON FUNCTION public.{f} TO {ROL_PAGINAS}, {ROL_CHAT};"
                  for f in FUNCIONES)
    return "".join(f"{linea}\n" for linea in lineas)


def texto_del_esquema(conn) -> str:
    """Cada relación que ve el modelo, en el orden de `RELACIONES_CHAT` y con
    `l0_documentos` al final: `nombre — descripción` y debajo sus columnas
    con su tipo, tal y como las ve la conexión (con el rol del chat, sólo
    las concedidas). Lanza `EsquemaIncompleto` si falta alguna. Deshace.

    Por qué del catálogo: una columna nueva aparece sin tocar este módulo."""
    relaciones = (*RELACIONES_CHAT, "l0_documentos")
    try:
        filas = conn.execute(CONSULTA_COLUMNAS, (list(relaciones),)).fetchall()
    finally:
        conn.rollback()
    columnas = defaultdict(list)
    for tabla, columna, tipo in filas:
        if tabla == "l0_documentos" and columna not in COLUMNAS_L0_DOCUMENTOS:
            continue
        columnas[tabla].append(f"{columna} {tipo}")
    faltan = [r for r in relaciones if r not in columnas]
    if faltan:
        raise EsquemaIncompleto(f"el chat no ve: {', '.join(faltan)}")
    return "\n".join(
        f"{r} — {DESCRIPCIONES[r]}\n  {', '.join(columnas[r])}" for r in relaciones
    )
