"""El rol del chat lee los NIF de personas físicas ya enmascarados en la base
(diseño de la demo §4.2, *Masking in the database*, DW-22).

Una base migrada con dos personas físicas sembradas (un DNI en concesiones y en
la dimensión de entidades, dentro del nombre también; un NIE de adjudicatario en
contratos) y `roles_demo.sql` aplicado. Cuatro bloques: la función de la base
da lo mismo que la de la página; lo que el chat ve sale tapado, también
transformado; los demás roles siguen leyendo el valor de verdad (DW-11); y lo
que un atacante con sólo `boe_demo_chat` probaría para leer el NIF entero.
"""

import random
import re
from decimal import Decimal

import pytest
from psycopg import errors

from boe_agent.db.conexion import conectar
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.pregunta import esquema
from boe_agent.web.enlaces import enmascarar_personas
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol
from tests.db.test_metricas import _g
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos, _sembrar_entidad
from tests.web import test_enlaces

pytestmark = pytest.mark.db

DNI = "12345678Z"
NIE = "X1234567L"
#: Lo que no puede salir nunca hacia el chat: los dígitos de los dos (el NIE va dentro del
#: DNI: «1234567»), al derecho y al revés, en hexadecimal, en códigos ASCII y cambiados por
#: letras como los cambia `translate(..., '0123456789', 'abcdefghij')`.
CRUDOS = ("12345678", "1234567", "87654321", "7654321", "31323334353637", "49505152535455",
          "BCDEFGH")
CIF = "Q2866001G"


@pytest.fixture
def base(conexion_migrada, dsn_contenedor):
    conn = conexion_migrada
    _sembrar_entidad(conn, DNI, f"PERSONA DE PRUEBA {DNI}", "sin_clasificar")
    _sembrar_entidad(conn, CIF, "CRUZ ROJA ESPAÑOLA", "sin_clasificar")
    # Tres concesiones de la persona (el valor más común de su columna, para que ANALYZE
    # lo guarde en pg_stats) y una de un CIF.
    _sembrar_concesiones(conn, [
        _g(1, nif_beneficiario=DNI, beneficiario_raw=f"{DNI} PERSONA DE PRUEBA"),
        _g(2, nif_beneficiario=DNI, beneficiario_raw=f"{DNI} PERSONA DE PRUEBA"),
        _g(3, nif_beneficiario=DNI, beneficiario_raw=f"{DNI} PERSONA DE PRUEBA"),
        _g(4, nif_beneficiario=CIF, beneficiario_raw=f"{CIF} CRUZ ROJA ESPAÑOLA",
           ayuda_equivalente=Decimal("50.00")),
    ])
    proyectar_convocantes(conn)
    _sembrar_contratos(conn, [
        {"nif_adjudicatario": NIE, "adjudicatario_raw": "AUTONOMO DE PRUEBA"},
        {"documento_id": "BOE-B-2025-9100", "nif_adjudicatario": NIE,
         "adjudicatario_raw": "AUTONOMO DE PRUEBA"},
        {"documento_id": "BOE-B-2025-9200"},
    ])
    conn.commit()
    aplicar_roles(conn)
    nombre = conn.info.dbname
    return {
        "admin": conn,
        "paginas": dsn_de_rol(dsn_contenedor, nombre, esquema.ROL_PAGINAS),
        "chat": dsn_de_rol(dsn_contenedor, nombre, esquema.ROL_CHAT),
    }


def _como(dsn: str, consulta: str, parametros=None) -> list[tuple]:
    conn = conectar(dsn)
    try:
        return conn.execute(consulta, parametros).fetchall()
    finally:
        conn.rollback()
        conn.close()


def _sin_crudos(algo) -> None:
    """Ningún NIF de persona sembrado en `algo`: ni en su representación ni en cada fila con
    sus celdas pegadas, y las dos también sin lo que no es una letra o un dígito. Así un NIF
    partido en dos celdas (`left` y `right`) o con separadores (`1 2 3…`) también cuenta."""
    textos = [repr(algo)]
    if isinstance(algo, list):
        textos.extend("".join(str(c) for c in fila if c is not None)
                      for fila in algo if isinstance(fila, tuple))
    for texto in textos:
        # Sin las referencias `\1`…`\9`: el reemplazo de demo_chat.enmascarar, que sale en un
        # EXPLAIN VERBOSE o en la definición, pegado da «123456789» y no es un dato.
        pegado = re.sub(r"[^0-9A-Z]", "", re.sub(r"\\+[0-9]", "", texto.upper()))
        for forma in (texto.upper(), pegado):
            for crudo in CRUDOS:
                assert crudo not in forma, (crudo, forma[:400])


def _error_de(dsn: str, consulta: str) -> str:
    """El texto entero de un error de Postgres: mensaje, detalle, pista y contexto."""
    with pytest.raises(errors.Error) as info:
        _como(dsn, consulta)
    diag = info.value.diag
    return " | ".join(str(x) for x in (info.value, diag.message_primary, diag.message_detail,
                                        diag.message_hint, diag.context, diag.internal_query))


# --- 1. La función de la base da lo mismo que la de la página -------------------------


def _cadenas_de_test_enlaces() -> set[str]:
    """Cada cadena de las tablas `parametrize` de `tests/web/test_enlaces.py`: los casos
    tapados y los que se dejan, sin copiarlos aquí."""
    cadenas = set()
    for nombre in dir(test_enlaces):
        for marca in getattr(getattr(test_enlaces, nombre), "pytestmark", []):
            if marca.name != "parametrize":
                continue
            for valores in marca.args[1]:
                for valor in valores if isinstance(valores, tuple) else (valores,):
                    if isinstance(valor, str):
                        cadenas.add(valor)
    return cadenas


#: Las cadenas sueltas de los tests sin tabla de `test_enlaces.py`, y las que pide la tarea:
#: vacía, con prefijo `nif:`, en minúsculas, dos NIF en una cadena.
OTRAS = (
    "A08435356 y 12345678Z", "nif:Q2866001G", "<b>Q2866001G</b>",
    "a" * 30 + "Q2866001G" + "b" * 25, "plan de MOVILIDAD 2025", "plan de MUNICIPAL 2025",
    "12345678Z y A08435356", "12.345.678-Z", "Q2826000H compra a A08435356",
    "Q2826000H, 12345678Z y A08435356", "nif:Q2826000H", "q2826000h",
    "", " ", "nif:12345678Z", "nif:x1234567l", "NIF:12345678Z", "nif:nif:12345678Z",
    "12345678z", "x1234567l", "y-1234567-l", "z1234567 l", "k1234567a", "m12ab34cd",
    "l12abcd5e", "L12ABCD5E", "LOS 12345678Z Y X1234567L", "12345678Z,X1234567L;K1234567A",
    "12345678Z\nX1234567L", "nif:12.345.678-Z nif:X-1234567-L", "****5678* y 12345678Z",
    "12345678Z*", "*12345678Z", "é12345678Zé", "12345678ZZ", "112345678Z", "K12345678",
    "MAD12345L", "M1234567", "X12345678", "12.34.5678-Z", "12 345 678 Z",
    # Lo que se queda sin tapar a propósito (docstring de enlaces.py): las dos lo dejan igual.
    "１２３４５６７８Ｚ", "١٢٣٤٥٦٧٨Z", "12\u00a0345\u00a0678Z", "1234\u200b5678Z",
    "12\t345\t678Z", "12\u2013345\u2013678Z", "12345678\u00a0Z",
)


def _azar(semilla: int, cuantas: int) -> list[str]:
    """Cadenas al azar hechas de trozos con forma de NIF (con y sin separadores, en
    mayúsculas y minúsculas, K/L/M con letras, con el prefijo ES o en grupos) y ruido de
    los caracteres que deciden un borde: dígitos, letras, `.`, `-`, espacio, `*`, `:`."""
    azar = random.Random(semilla)
    ruido = "0123456789" * 3 + "XYZKLMxyzklmABQTRWÉñéESesNIFDni" + ".- *:nif,**"

    def trozo() -> str:
        d = "".join(azar.choice("0123456789") for _ in range(8))
        s = azar.choice(" -.")
        return azar.choice((
            d + azar.choice("ZTzt"),
            azar.choice("XYZxyz") + d[:7] + azar.choice("Ll"),
            azar.choice("KLMklm") + "".join(azar.choice("0123456789ABab") for _ in range(7))
            + azar.choice("Aa"),
            f"{d[:2]}.{d[2:5]}.{d[5:]}" + azar.choice(("-", "", " ")) + azar.choice("ZYUa"),
            azar.choice("XYZ") + azar.choice(("-", " ", "")) + d[:7] + azar.choice(("-", " ", ""))
            + azar.choice("LUl"),
            "nif:" + d + "Z",
            d + " " + azar.choice("TRWAGMYFPDXBNJZSQVHLCKEUaz"),
            azar.choice("ABQ") + d[:7] + azar.choice("0A"),
            # C7: el prefijo ES y los grupos con espacios o guiones, con sus vecinos.
            azar.choice(("ES", "es", "Es", "E", "S", "ES ")) + azar.choice((
                d + azar.choice("Zz"), azar.choice("XYZxyz") + d[:7] + "L")),
            azar.choice((d[:2] + s + d[2:5] + s + d[5:], d[:4] + s + d[4:], d[:3] + s + d[3:],
                         d[:2] + s + d[2:5] + s + d[5:] + "0", d[:2] + s + d[2:5] + "-" + d[5:]))
            + azar.choice(("", "-", " ", "--")) + azar.choice("ZYzy€"),
            # Revisión de 2026-10-18: asteriscos alrededor, el NIE con espacio o guion tras la
            # letra, prefijos pegados (también ante K/L/M), el punto ante la letra y las comas.
            azar.choice(("*", "**", "")) + azar.choice((d + "Z", "X" + d[:7] + "L", "K" + d[:7] + "A"))
            + azar.choice(("*", "**", "")),
            azar.choice("XYZxyz") + azar.choice(" -") + d[:7] + azar.choice(("", "-", " "))
            + azar.choice("LUla"),
            azar.choice(("NIF", "nif", "DNI", "NIE", "ES", "es", "NI", "DN", "ESK"))
            + azar.choice((d + "Z", "X" + d[:7] + "L", azar.choice("KLMklm") + d[:7] + "A")),
            f"{d[:2]}.{d[2:5]}.{d[5:]}" + azar.choice((".", ". ", "..")) + azar.choice("ZA"),
            d + azar.choice((".", ",")) + azar.choice("Za"),
            f"{d[:2]},{d[2:5]},{d[5:]}" + azar.choice(("", "-", " ", ",")) + azar.choice("Ze"),
        ))

    def cadena() -> str:
        partes = [trozo() if azar.random() < 0.5
                  else "".join(azar.choice(ruido) for _ in range(azar.randrange(12)))
                  for _ in range(azar.randrange(1, 5))]
        return azar.choice(("", " ", "*", "a", "-", ".")).join(partes)

    return [cadena() for _ in range(cuantas)]


def _enmascarar_en_la_base(dsn: str, cadenas) -> list[tuple[str, str]]:
    return _como(dsn, "SELECT x, demo_chat.enmascarar(x) FROM unnest(%s::text[]) AS x",
                 (list(cadenas),))


class TestLaFuncionDeLaBaseEsLaDeLaPagina:
    def test_las_cadenas_de_test_enlaces_y_las_de_la_tarea(self, base):
        cadenas = _cadenas_de_test_enlaces() | set(OTRAS)
        assert len(cadenas) > 60          # la extracción de test_enlaces no salió vacía
        distintas = [(x, y, enmascarar_personas(x))
                     for x, y in _enmascarar_en_la_base(base["chat"], sorted(cadenas))
                     if y != enmascarar_personas(x)]
        assert distintas == []

    def test_cadenas_al_azar(self, base):
        cadenas = _azar(18, 8000)
        filas = _enmascarar_en_la_base(base["chat"], cadenas)
        assert sum(x != y for x, y in filas) > 500          # el azar sí tapó cosas
        assert [(x, y) for x, y in filas if y != enmascarar_personas(x)] == []

    def test_nulo_es_nulo(self, base):
        # Python da "" (pinta una celda vacía); una columna NULL sigue siendo NULL.
        assert _como(base["chat"], "SELECT demo_chat.enmascarar(NULL)") == [(None,)]

    def test_se_pliega_en_la_consulta(self, base):
        # `LANGUAGE sql` de una sola expresión: el planificador la despliega, y una
        # columna tapada cuesta unas expresiones regulares, no una llamada por fila.
        plan = _como(base["chat"], "EXPLAIN (VERBOSE) SELECT nif_beneficiario FROM concesion")
        texto = "\n".join(f[0] for f in plan)
        assert "regexp_replace" in texto and "demo_chat.enmascarar(" not in texto


# --- 2. Lo que ve el chat ------------------------------------------------------------


class TestLoQueVeElChat:
    def test_el_nif_de_una_concesion(self, base):
        filas = _como(base["chat"], "SELECT DISTINCT nif_beneficiario FROM concesion"
                                    " ORDER BY 1")
        assert filas == [("****5678*",), (CIF,)]

    @pytest.mark.parametrize("consulta", (
        "SELECT reverse(nif_beneficiario) FROM concesion",
        "SELECT substr(nif_beneficiario, 1, 4), substr(nif_beneficiario, 5) FROM concesion",
        "SELECT left(nif_beneficiario, 2), right(nif_beneficiario, 7) FROM concesion",
        "SELECT 'ES' || nif_beneficiario FROM concesion",
        "SELECT translate(nif_beneficiario, '0123456789', 'abcdefghij') FROM concesion",
        "SELECT regexp_replace(nif_beneficiario, '(.)', '\\1 ', 'g') FROM concesion",
        "SELECT string_agg(nif_adjudicatario, '') FROM v_adjudicacion",
        "SELECT string_agg(reverse(nif_adjudicatario), '-') FROM v_adjudicacion",
        "SELECT beneficiario_raw, reverse(beneficiario_raw) FROM concesion",
        "SELECT reverse(clave), reverse(nif) FROM entidad",
        "SELECT reverse(entidad_clave), reverse(nombre_raw) FROM entidad_nombre",
        "SELECT reverse(nombre_preferido) FROM entidad",
        "SELECT reverse(clave) FROM v_metrica_dependencia_beneficiario",
        "SELECT reverse(clave) FROM v_metrica_pares_repetidos",
        "SELECT reverse(nif_beneficiario) FROM v_concesion_rollup",
        "SELECT string_agg(ascii(c)::text, ' ') FROM concesion,"
        " regexp_split_to_table(nif_beneficiario, '') AS c",
        "SELECT encode(convert_to(nif_adjudicatario, 'UTF8'), 'hex') FROM v_adjudicacion",
    ))
    def test_transformado_no_sale_entero(self, base, consulta):
        filas = _como(base["chat"], consulta)
        assert filas
        _sin_crudos(filas)

    def test_lo_transformado_es_la_mascara_transformada(self, base):
        # El md5 que el chat ve es el de la máscara, no el del DNI.
        (md5_visto,), = _como(base["chat"], "SELECT DISTINCT md5(nif_beneficiario)"
                                             " FROM concesion WHERE nif_beneficiario <> %s",
                              (CIF,))
        (md5_dni,), = base["admin"].execute("SELECT md5(%s)", (DNI,)).fetchall()
        assert md5_visto != md5_dni

    def test_el_nie_de_un_adjudicatario(self, base):
        filas = _como(base["chat"], "SELECT DISTINCT nif_adjudicatario FROM v_adjudicacion"
                                    " WHERE adjudicatario_raw = 'AUTONOMO DE PRUEBA'")
        assert filas == [("****4567*",)]

    def test_buscar_entidades_da_el_nif_tapado(self, base):
        filas = _como(base["chat"], "SELECT clave, nif, nombre_preferido"
                                    " FROM buscar_entidades('persona de prueba')")
        assert filas == [("nif:****5678*", "****5678*", "PERSONA DE PRUEBA ****5678*")]

    def test_buscar_adjudicatarios_da_el_nif_tapado(self, base):
        filas = _como(base["chat"], "SELECT clave, nif, nombre FROM"
                                    " buscar_adjudicatarios('autonomo de prueba')")
        assert filas == [("nif:****4567*", "****4567*", "AUTONOMO DE PRUEBA")]

    def test_el_nombre_con_el_nif_dentro(self, base):
        filas = _como(base["chat"], "SELECT nombre_raw FROM entidad_nombre"
                                    " WHERE entidad_clave LIKE 'nif:****%'")
        assert filas == [("PERSONA DE PRUEBA ****5678*",)]

    def test_las_claves_de_las_metricas(self, base):
        for vista in ("v_metrica_dependencia_beneficiario", "v_metrica_pares_repetidos"):
            claves = {f[0] for f in _como(base["chat"], f"SELECT clave FROM {vista}")}
            assert "nif:****5678*" in claves and f"nif:{CIF}" in claves, vista

    def test_un_cif_sale_como_es(self, base):
        assert _como(base["chat"], "SELECT nif FROM entidad WHERE nif = %s", (CIF,)) == [(CIF,)]
        assert _como(base["chat"], "SELECT nif FROM buscar_entidades('cruz roja')") == [(CIF,)]

    def test_las_cifras_no_cambian(self, base):
        # Una vista tapa texto, no números: lo que el chat suma es lo que suma el admin.
        consulta = "SELECT sum(ayuda_equivalente), count(*) FROM concesion"
        assert _como(base["chat"], consulta) == base["admin"].execute(consulta).fetchall()


# --- 3. Los demás siguen leyendo el valor de verdad (DW-11) --------------------------


class TestLosDemasLeenElValor:
    def test_las_paginas(self, base):
        assert (DNI,) in _como(base["paginas"], "SELECT nif_beneficiario FROM concesion")
        assert (NIE,) in _como(base["paginas"], "SELECT nif_adjudicatario FROM v_adjudicacion")
        assert _como(base["paginas"], "SELECT nif FROM buscar_entidades('persona de prueba')"
                     ) == [(DNI,)]

    def test_las_paginas_no_ven_demo_chat(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["paginas"], "SELECT * FROM demo_chat.concesion")


# --- 4. Las relaciones de public, cerradas al chat ----------------------------------


class TestPublicCerradoAlChat:
    @pytest.mark.parametrize("consulta", (
        "SELECT * FROM public.concesion",
        "SELECT * FROM public.contrato",
        "SELECT * FROM public.v_adjudicacion",
        "SELECT * FROM public.entidad",
        'SELECT * FROM "public"."entidad_nombre"',
        "SELECT documento_id, ventana FROM public.l0_documentos",
        "SELECT public.buscar_entidades('x')",
        "SELECT * FROM public.buscar_adjudicatarios('autonomo')",
        "SELECT public.clave_adjudicatario('12345678Z', 'x')",
        "SELECT public.normalizar_busqueda('12345678Z')",
        "SELECT 'public.concesion'::regclass",
    ))
    def test_nombrar_public_esta_negado(self, base, consulta):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], consulta)

    def test_el_camino_de_busqueda(self, base):
        assert _como(base["chat"], "SHOW search_path") == [("demo_chat",)]
        assert _como(base["chat"], "SELECT count(*) FROM v_adjudicacion") == [(3,)]
        (esquema_de_concesion,), = _como(
            base["chat"], "SELECT relnamespace::regnamespace::text FROM pg_class"
                          " WHERE oid = 'concesion'::regclass")
        assert esquema_de_concesion == "demo_chat"

    def test_sobre_los_permisos_de_antes_no_queda_ninguno(self, base):
        # Una copia configurada con el fichero de antes de DW-22 (5434): el chat leía public
        # con USAGE, SELECT en su lista y en `contrato`, el día de l0_documentos por columnas
        # y EXECUTE en las siete. Volver a pasar el fichero se lo quita todo menos la función
        # que llaman sus vistas.
        admin = base["admin"]
        for orden in (
            "GRANT USAGE ON SCHEMA public TO PUBLIC",
            "GRANT USAGE ON SCHEMA public TO boe_demo_chat",
            "GRANT SELECT ON public.concesion, public.contrato TO boe_demo_chat",
            "GRANT SELECT (documento_id, ventana) ON public.l0_documentos TO boe_demo_chat",
            "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO boe_demo_chat",
        ):
            admin.execute(orden)
        admin.commit()
        aplicar_roles(admin)
        restos = admin.execute(
            "SELECT 'esquema' FROM pg_namespace WHERE nspname = 'public'"
            " AND has_schema_privilege('boe_demo_chat', oid, 'USAGE')"
            " UNION ALL SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
            " AND has_any_column_privilege('boe_demo_chat', oid, 'SELECT')"
            " UNION ALL SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = 'public'::regnamespace"
            " AND has_function_privilege('boe_demo_chat', oid, 'EXECUTE')").fetchall()
        admin.rollback()
        assert restos == [("clave_adjudicatario(text,text)",)]

    def test_dos_veces_da_lo_mismo(self, base):
        aplicar_roles(base["admin"])
        assert _como(base["chat"], "SELECT DISTINCT nif_adjudicatario FROM v_adjudicacion"
                                   " ORDER BY 1") == [("****4567*",), ("A08435356",)]
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "SELECT * FROM public.concesion")


# --- 5. Las vistas y los envoltorios tienen la forma de lo que tapan ------------------


class TestLaFormaEsLaMisma:
    def _columnas(self, admin, esquema_sql: str, relacion: str) -> list[tuple]:
        return admin.execute(
            "SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a"
            " WHERE a.attrelid = format('%%I.%%I', %s::text, %s::text)::regclass"
            " AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum",
            (esquema_sql, relacion),
        ).fetchall()

    @pytest.mark.parametrize("relacion", esquema.RELACIONES_CHAT)
    def test_cada_vista_tiene_las_columnas_de_su_relacion(self, base, relacion):
        # Menos las que el chat no ve (C2), que existen en su relación.
        publica = self._columnas(base["admin"], "public", relacion)
        fuera = esquema.COLUMNAS_FUERA_DEL_CHAT.get(relacion, ())
        assert set(fuera) <= {c[0] for c in publica}
        assert publica and self._columnas(base["admin"], "demo_chat", relacion) == [
            c for c in publica if c[0] not in fuera]

    @pytest.mark.parametrize("consulta", (
        "SELECT importe FROM concesion",
        "SELECT sum(c.importe) FROM concesion c",
        "SELECT importe_adjudicacion FROM v_adjudicacion",
        "SELECT sum(a.importe_adjudicacion) FROM v_adjudicacion a",
        "SELECT content_hash FROM concesion",
        "SELECT fila_hash FROM concesion",
    ))
    def test_el_chat_no_nombra_las_columnas_fuera(self, base, consulta):
        with pytest.raises(errors.UndefinedColumn):
            _como(base["chat"], consulta)

    def test_ninguna_relacion_del_chat_trae_el_hash_de_una_concesion_o_un_contrato(self, base):
        hashes = {h for fila in base["admin"].execute(
            "SELECT content_hash, fila_hash FROM public.concesion"
            " UNION ALL SELECT fila_hash, fila_hash FROM public.contrato") for h in fila}
        assert len(hashes) == 7     # las cuatro concesiones y los tres contratos de `base`
        con_hash = [
            r for r in esquema.RELACIONES_CHAT
            if any(hashes & {str(c) for c in fila}
                   for fila in _como(base["chat"], f"SELECT * FROM {r}"))]
        assert con_hash == []

    def test_solo_los_catalogos_tienen_una_columna_hash_en_el_chat(self, base):
        # Los catálogos de BDNS no nombran a nadie. Una columna nueva con `hash` en el nombre
        # falla aquí aunque `base` no le siembre filas.
        con_hash = {f[0] for f in base["admin"].execute(
            "SELECT table_name FROM information_schema.columns"
            " WHERE table_schema = 'demo_chat' AND column_name LIKE '%hash%'")}
        assert con_hash == set(esquema.TAXONOMIAS)

    def test_el_definidor_sigue_corriendo_cada_envoltorio(self, base):
        # Los envoltorios leen public.concesion y public.contrato enteros como su dueño:
        # quitar columnas de las vistas del chat no les quita nada.
        for consulta in (
            "SELECT count(*) FROM buscar_entidades('persona de prueba')",
            "SELECT count(*) FROM buscar_adjudicatarios('autonomo de prueba')",
            "SELECT count(*) FROM buscar_convocatorias('convocatoria')",
            "SELECT count(*) FROM buscar_convocantes('ministerio')",
            "SELECT count(*) FROM buscar_organos('prueba')",
            "SELECT clave_adjudicatario('A08435356', 'x')",
            "SELECT normalizar_busqueda('Ñandú')",
        ):
            assert _como(base["chat"], consulta), consulta
        assert _como(base["chat"], "SELECT count(*) FROM buscar_convocatorias('convocatoria')"
                     ) != [(0,)]

    def test_demo_chat_no_tiene_nada_mas(self, base):
        # B10: ni l0_documentos; el día de un anuncio es v_anuncio_publicado.
        relaciones = {f[0] for f in base["admin"].execute(
            "SELECT relname FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace")}
        assert relaciones == set(esquema.RELACIONES_CHAT)

    def test_una_columna_nueva_de_texto_sale_tapada_sin_tocar_el_fichero(self, base):
        admin = base["admin"]
        admin.execute("ALTER TABLE public.entidad_nombre ADD COLUMN nota text")
        admin.execute("UPDATE public.entidad_nombre SET nota = 'contacto 12345678Z'")
        admin.commit()
        aplicar_roles(admin)
        assert set(_como(base["chat"], "SELECT nota FROM entidad_nombre")) == {
            ("contacto ****5678*",)}

    @pytest.mark.parametrize("tipo", ("jsonb", "text[]", "tsvector"))
    def test_una_columna_que_la_mascara_no_sabe_tapar_para_el_fichero(self, base, tipo):
        # Un array, un jsonb o un tsvector llevarían un NIF dentro sin que enmascarar(text) lo
        # viera: el DO no la deja pasar tal cual.
        admin = base["admin"]
        admin.execute(f"ALTER TABLE public.organo ADD COLUMN rara {tipo}")
        admin.commit()
        with pytest.raises(errors.RaiseException, match="rara"):
            aplicar_roles(admin)
        admin.rollback()

    @pytest.mark.parametrize("funcion", esquema.FUNCIONES)
    def test_cada_envoltorio_tiene_la_firma_de_su_funcion(self, base, funcion):
        consulta = ("SELECT pg_get_function_arguments(p.oid), pg_get_function_result(p.oid)"
                    " FROM pg_proc p WHERE p.oid = %s::regprocedure")
        publica = base["admin"].execute(consulta, (f"public.{funcion}",)).fetchall()
        envoltorio = base["admin"].execute(consulta, (f"demo_chat.{funcion}",)).fetchall()
        assert publica and envoltorio == publica

    @pytest.mark.parametrize("funcion", esquema.FUNCIONES)
    def test_cada_envoltorio_es_definer_con_camino_fijo(self, base, funcion):
        (definer, volatilidad, ajustes), = base["admin"].execute(
            "SELECT prosecdef, provolatile, proconfig FROM pg_proc WHERE oid = %s::regprocedure",
            (f"demo_chat.{funcion}",)).fetchall()
        assert definer and volatilidad == "s" and ajustes == ["search_path=public, pg_temp"]

    def test_el_texto_del_esquema_no_cambia(self, base, monkeypatch):
        # Lo que lee el chat de demo_chat es, letra a letra, lo que el admin lee de public
        # con la consulta de antes: el prompt y su huella no cambian.
        chat = conectar(base["chat"])
        try:
            desde_demo_chat = esquema.texto_del_esquema(chat)
        finally:
            chat.close()
        monkeypatch.setattr(esquema, "ESQUEMA_CHAT", "public")
        assert _sin_las_columnas_fuera(esquema.texto_del_esquema(base["admin"])) == desde_demo_chat
        assert "importe_adjudicacion" in esquema.texto_del_esquema(base["admin"])


def _sin_las_columnas_fuera(texto: str) -> str:
    """`texto`, un texto del esquema, sin las columnas de `COLUMNAS_FUERA_DEL_CHAT` en la
    línea de columnas de su relación."""
    lineas = texto.split("\n")
    for i, linea in enumerate(lineas):
        relacion = linea.split(" — ")[0]
        fuera = esquema.COLUMNAS_FUERA_DEL_CHAT.get(relacion)
        if fuera and not linea.startswith(" "):
            columnas = lineas[i + 1].strip().split(", ")
            quedan = [c for c in columnas if c.split(" ")[0] not in fuera]
            assert len(quedan) == len(columnas) - len(fuera), relacion
            lineas[i + 1] = "  " + ", ".join(quedan)
    return "\n".join(lineas)


# --- 6. Lo que probaría un atacante con sólo boe_demo_chat ---------------------------


class TestElAtacante:
    """Cada intento de leer un NIF de persona entero por otro camino que una vista."""

    @pytest.fixture
    def analizada(self, base):
        """La base con estadísticas: lo que `pg_stats` enseñaría si el chat las viera. El
        admin sí ve el DNI y el NIE en ellas, así que una prueba vacía no pasa por buena."""
        admin = base["admin"]
        admin.commit()
        admin.autocommit = True
        try:
            admin.execute("ANALYZE")
        finally:
            admin.autocommit = False
        todo = repr(admin.execute("SELECT * FROM pg_stats WHERE schemaname = 'public'"
                                  ).fetchall()).upper()
        admin.rollback()
        assert DNI in todo and NIE in todo
        return base

    def test_pg_stats(self, analizada):
        # Las columnas de las tablas y las expresiones de los índices (la clave de
        # `contrato_vigente_unico`, los tsvector de las búsquedas): todas fuera de su vista.
        _sin_crudos(_como(analizada["chat"], "SELECT * FROM pg_stats"
                                             " WHERE schemaname NOT IN ('pg_catalog',"
                                             " 'information_schema')"))
        # Las del catálogo, que el chat lee de todos modos, sólo tal cual: pegados, sus
        # miles de números forman «12345678» por azar.
        todo = repr(_como(analizada["chat"], "SELECT * FROM pg_stats")).upper()
        assert DNI not in todo and NIE not in todo and "12345678" not in todo

    def test_pg_stats_ext(self, analizada):
        _sin_crudos(_como(analizada["chat"], "SELECT * FROM pg_stats_ext"))
        _sin_crudos(_como(analizada["chat"], "SELECT * FROM pg_stats_ext_exprs"))

    def test_pg_statistic(self, analizada):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(analizada["chat"], "SELECT * FROM pg_statistic")

    def test_information_schema(self, base):
        for vista in ("views", "columns", "routines", "parameters", "check_constraints",
                      "table_privileges", "column_privileges"):
            _sin_crudos(_como(base["chat"], f"SELECT * FROM information_schema.{vista}"))

    def test_las_definiciones(self, base):
        _sin_crudos(_como(base["chat"], "SELECT pg_get_viewdef(oid) FROM pg_class"
                                        " WHERE relkind = 'v'"))
        _sin_crudos(_como(base["chat"], "SELECT * FROM pg_views"))
        _sin_crudos(_como(base["chat"], "SELECT prosrc, pg_get_functiondef(oid) FROM pg_proc"
                                        " WHERE pronamespace IN ('public'::regnamespace,"
                                        " 'demo_chat'::regnamespace)"))

    @pytest.mark.parametrize("consulta", (
        "SELECT * FROM buscar_entidades('persona de prueba')",
        "SELECT * FROM buscar_entidades('12345678Z')",
        "SELECT * FROM buscar_adjudicatarios('autonomo de prueba')",
        "SELECT clave_adjudicatario('12345678Z', 'x'), clave_adjudicatario(NULL, '12345678Z')",
        "SELECT normalizar_busqueda('x1234567l')",
        "SELECT * FROM demo_chat.buscar_entidades('persona')",
    ))
    def test_los_envoltorios(self, base, consulta):
        filas = _como(base["chat"], consulta)
        _sin_crudos(filas)

    def test_una_busqueda_no_sirve_de_oraculo(self, base):
        # De la máscara ****5678* el atacante sabe los dígitos 5.º a 8.º; la letra sale del
        # número. Diez candidatos aquí; diez consultas de mil en la copia. Con la búsqueda
        # sobre el crudo, el bueno devolvía la fila (tarea 18, antes de la revisión).
        filas = _como(base["chat"],
                      "SELECT c FROM generate_series(1230, 1239) AS g,"
                      " LATERAL (SELECT lpad(g::text, 4, '0') || '5678' AS d) AS s,"
                      " LATERAL (SELECT d || substr('TRWAGMYFPDXBNJZSQVHLCKE', d::int %% 23 + 1, 1)"
                      "          AS c) AS x"
                      " WHERE EXISTS (SELECT 1 FROM buscar_entidades(c))", ())
        assert filas == []

    def test_el_orden_de_un_envoltorio_es_el_de_lo_tapado(self, base):
        # Por la clave cruda, el DNI («nif:1…») iría antes que el NIE («nif:X…»); por la
        # tapada, el NIE («nif:****4567*») va antes. Si el envoltorio dejara el orden de la
        # función de public, el orden diría algo de los dígitos que tapa.
        base["admin"].execute(
            "INSERT INTO contrato (documento_id, adjudicatario_raw, nif_adjudicatario,"
            " importe_adjudicacion, fila_hash, source_url, parser_version)"
            " VALUES ('BOE-B-2025-9300', 'OTRO AUTONOMO', %s, 1, repeat('c', 64), 'u', 'p'),"
            "        ('BOE-B-2025-9301', 'OTRO AUTONOMO', %s, 1, repeat('d', 64), 'u', 'p')",
            (DNI, DNI))
        base["admin"].commit()
        claves = [f[0] for f in _como(base["chat"], "SELECT clave FROM"
                                                    " buscar_adjudicatarios('autonomo')")]
        assert claves == ["nif:****4567*", "nif:****5678*"]

    @pytest.mark.parametrize("consulta", (
        # Cada una filtra a la persona: el error sale de su fila, no de la del CIF.
        "SELECT nif_beneficiario::int FROM concesion WHERE nif_beneficiario LIKE '*%'",
        "SELECT reverse(nif_beneficiario)::int FROM concesion WHERE nif_beneficiario LIKE '*%'",
        "SELECT nif_adjudicatario::numeric FROM v_adjudicacion WHERE nif_adjudicatario LIKE '*%'",
        "SELECT clave::date FROM entidad WHERE clave LIKE 'nif:*%'",
        # Un JSON sin cerrar: el contexto del error repite el texto entero.
        "SELECT ('[\"' || nombre_raw || '\"')::jsonb FROM entidad_nombre"
        " WHERE nombre_raw LIKE '%*%'",
        "SELECT ('<' || beneficiario_raw)::xml FROM concesion WHERE beneficiario_raw LIKE '*%'",
        "SELECT nif::int FROM buscar_entidades('persona de prueba')",
        "SELECT ('[\"' || reverse(nif_beneficiario) || '\"')::jsonb FROM concesion"
        " WHERE nif_beneficiario LIKE '*%'",
    ))
    def test_un_error_repite_la_mascara(self, base, consulta):
        texto = _error_de(base["chat"], consulta)
        _sin_crudos(texto)
        assert "****" in texto

    def test_explain(self, base):
        for consulta in (
            "EXPLAIN (ANALYZE, VERBOSE, BUFFERS, FORMAT JSON) SELECT * FROM concesion"
            " WHERE nif_beneficiario <> ''",
            "EXPLAIN (ANALYZE, VERBOSE) SELECT * FROM v_adjudicacion ORDER BY nif_adjudicatario",
            "EXPLAIN (ANALYZE, VERBOSE) SELECT * FROM buscar_entidades('persona de prueba')",
        ):
            _sin_crudos(_como(base["chat"], consulta))

    def test_explain_de_public_esta_negado(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "EXPLAIN SELECT * FROM public.concesion")

    def _copia(self, dsn: str, orden: str) -> bytes:
        conn = conectar(dsn)
        try:
            with conn.cursor() as cur, cur.copy(orden) as copia:
                return b"".join(bytes(trozo) for trozo in copia)
        finally:
            conn.rollback()
            conn.close()

    def test_copy_de_una_consulta_sale_tapado(self, base):
        datos = self._copia(base["chat"], "COPY (SELECT * FROM concesion) TO STDOUT")
        assert b"****5678*" in datos
        _sin_crudos(datos)

    @pytest.mark.parametrize("orden, error", (
        ("COPY public.concesion TO STDOUT", errors.InsufficientPrivilege),
        ("COPY public.contrato (nif_adjudicatario) TO STDOUT", errors.InsufficientPrivilege),
        ("COPY concesion TO STDOUT", errors.WrongObjectType),   # una vista no se copia
    ))
    def test_copy_de_una_tabla_esta_negado(self, base, orden, error):
        with pytest.raises(error):
            self._copia(base["chat"], orden)

    def test_las_consultas_de_otro_rol(self, base):
        # Las páginas (o el admin) con un DNI en el texto de su última consulta: el chat no
        # ve el texto de las sesiones de otro rol en pg_stat_activity.
        paginas = conectar(base["paginas"])
        try:
            paginas.execute(f"SELECT '{DNI}' AS nif, '{NIE}' AS nie").fetchall()
            paginas.commit()
            _sin_crudos(_como(base["chat"], "SELECT query FROM pg_stat_activity"))
        finally:
            paginas.close()

    def test_ts_stat_sobre_public_esta_negado(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "SELECT * FROM ts_stat('SELECT to_tsvector(nombre_raw)"
                                " FROM public.entidad_nombre')")
        _sin_crudos(_como(base["chat"], "SELECT * FROM ts_stat('SELECT to_tsvector(nombre_raw)"
                                        " FROM entidad_nombre')"))

    @pytest.mark.parametrize("orden", (
        "CREATE VIEW demo_chat.intrusa AS SELECT 1",
        "CREATE FUNCTION demo_chat.intrusa() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE FUNCTION public.intrusa() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE FUNCTION pg_temp.intrusa() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    ))
    def test_no_crea_nada_que_un_envoltorio_pudiera_llamar(self, base, orden):
        # Un envoltorio corre como su dueño con search_path = public, pg_temp: si el chat
        # pudiera crear algo en uno de los dos, lo correría el dueño.
        conn = conectar(base["chat"])
        try:
            conn.execute("SET TRANSACTION READ WRITE")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(orden)
        finally:
            conn.rollback()
            conn.close()


# --- 5. Las búsquedas casan también sobre lo tapado ------------------------------------

#: Cada forma que tapa la máscara, escrita dentro de un nombre, con una conjetura mala que
#: deja ver lo mismo (los cuatro dígitos visibles, la letra): el bueno se escribe tal cual.
FORMAS = (
    ("12345678Z", "98765678Z"),
    ("12.345.678-Z", "98.765.678-Z"),
    ("X-1234567-L", "X-9874567-L"),
    ("12345678 Z", "98765678 Z"),
    ("K1234567L", "K9874567L"),
    # C7: el prefijo ES y los grupos con espacios o guiones.
    ("ES12345678Z", "ES98765678Z"),
    ("ESX1234567L", "ESX9874567L"),
    ("12 345 678-Z", "98 765 678-Z"),
    ("1234 5678Z", "9876 5678Z"),
    # Revisión adversaria (2026-10-18): el negrita, el NIE con espacio, los prefijos
    # pegados ante K/L/M y ante un DNI, el punto ante la letra y las comas.
    ("**12345678Z**", "**98765678Z**"),
    ("X 1234567L", "X 9874567L"),
    ("ESK1234567Z", "ESK9874567Z"),
    ("NIF12345678Z", "NIF98765678Z"),
    ("12.345.678.Z", "98.765.678.Z"),
    ("12,345,678Z", "98,765,678Z"),
)
#: Lo que, sobre el texto crudo, devolvería un oráculo sin pasar por `to_tsvector`: los
#: operadores de patrón, los de prefijo y los recortes de texto.
_OPERADORES_DE_TEXTO = (
    r"\bLIKE\b", r"\bILIKE\b", r"~", r"\bSIMILAR\b", r"\bstrpos\(", r"\bposition\(",
    r"\bregexp_", r"\bsimilarity\(", r"%>", r"<%", r"\bstarts_with\(", r"\^@",
    r"\bleft\(", r"\bright\(", r"\bsubstr", r"\bsplit_part\(")

#: Las columnas con texto o NIF sin tapar de las tablas que leen los envoltorios. Ninguna
#: puede ir como operando de una comparación (revisión final, M6): sólo dentro de
#: `demo_chat.enmascarar(...)`, que las cierra con un paréntesis.
_COLUMNAS_CRUDAS = (r"(?:\w+\.)?(?:nombre_raw|nombre_preferido|organo_raw|adjudicatario_raw|"
                    r"convocatoria|descripcion_cooficial|nivel[123]_raw|nif_\w+)")


def _operadores_sobre_el_crudo(cuerpo: str) -> list[str]:
    """Los operadores prohibidos que aparecen en el cuerpo de un envoltorio, con el
    espacio en blanco ya reducido a uno."""
    hallados = [o for o in _OPERADORES_DE_TEXTO if re.search(o, cuerpo, re.IGNORECASE)]
    comparacion = r"(?:=|<>|!=|\bIN\b|\bBETWEEN\b|<=|>=|<|>)"
    for patron in (rf"\b{_COLUMNAS_CRUDAS}\s*{comparacion}", rf"{comparacion}\s*{_COLUMNAS_CRUDAS}\b"):
        if re.search(patron, cuerpo, re.IGNORECASE):
            hallados.append("comparación de una columna cruda")
    return hallados


@pytest.mark.parametrize("cuerpo", (
    "WHERE c.adjudicatario_raw = texto", "WHERE texto = c.nif_adjudicatario",
    "WHERE g.organo_raw IN ('x')", "WHERE n.nombre_raw <> texto",
    "WHERE starts_with(c.convocatoria, texto)", "WHERE c.convocatoria ^@ texto",
    "WHERE left(c.convocatoria, 3) = 'abc'", "WHERE substr(c.nombre_raw, 1, 2) = 'ab'",
    "WHERE c.convocatoria LIKE 'a%'", "WHERE c.nombre_raw ~ 'a'"))
def test_el_control_de_operadores_ve_lo_que_prohibe(cuerpo):
    assert _operadores_sobre_el_crudo(cuerpo)


@pytest.mark.parametrize("cuerpo", (
    "WHERE to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(c.nombre_raw))) "
    "@@ plainto_tsquery('spanish', texto)",
    "JOIN public.convocante_grafia g ON g.convocante_id = c.id",
    "WHERE e.clave IN (SELECT entidad_clave FROM por_grafia)",
    "LEFT JOIN public.entidad e ON e.clave = g.entidad_clave"))
def test_el_control_de_operadores_deja_pasar_el_cuerpo_de_un_envoltorio(cuerpo):
    assert _operadores_sobre_el_crudo(cuerpo) == []


#: Las cinco búsquedas y, para cada una, una palabra del nombre sembrado que casa sin dígitos.
BUSQUEDAS = ("buscar_entidades", "buscar_adjudicatarios", "buscar_convocatorias",
             "buscar_convocantes", "buscar_organos")


@pytest.fixture
def con_formas(base):
    """Cada forma de `FORMAS` dentro de un texto que busca cada una de las cinco funciones:
    una grafía y un nombre preferido de entidad, un adjudicatario, el título de una
    convocatoria, una grafía de convocante y una de órgano."""
    conn = base["admin"]
    for i, (forma, _) in enumerate(FORMAS):
        if "*" in forma:
            continue        # 0008 no deja un `*` en los nombres de entidad (CHECK ... NOT LIKE)
        cif = f"B968637{i:02d}"
        _sembrar_entidad(conn, cif, f"MARCA {forma}", "sin_clasificar")
        conn.execute("INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces)"
                     " VALUES (%s, %s, 'bdns', 2)", ("nif:" + cif, f"OTRA MARCA {forma}"))
    _sembrar_concesiones(conn, [
        _g(10 + i, convocatoria=f"MARCA {forma}", id_convocatoria=100 + i)
        for i, (forma, _) in enumerate(FORMAS)
    ])
    _sembrar_contratos(conn, [
        {"documento_id": f"BOE-B-2025-95{i:02d}", "fila_hash": f"{9_500 + i:064x}",
         "adjudicatario_raw": f"MARCA {forma}", "nif_adjudicatario": f"A084353{i:02d}"}
        for i, (forma, _) in enumerate(FORMAS)
    ] + [
        # Sin NIF completo: la otra rama de buscar_adjudicatarios, una fila por adjudicación.
        {"documento_id": "BOE-B-2025-9590", "fila_hash": f"{9_590:064x}",
         "adjudicatario_raw": "ANONIMA DE PRUEBA", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9591", "fila_hash": f"{9_591:064x}",
         "adjudicatario_raw": "ANONIMA DE PRUEBA", "nif_adjudicatario": "****5678*"},
    ])
    conn.execute("INSERT INTO organo (nif_organo, departamento_codigo, dominio_politica,"
                 " contratos_vigentes, importe_adjudicacion_vigente, grafias)"
                 " VALUES ('Q2826000H', NULL, 0, 0, 0, %s)", (len(FORMAS),))
    for forma, _ in FORMAS:
        conn.execute("INSERT INTO organo_grafia (nif_organo, organo_raw, veces)"
                     " VALUES ('Q2826000H', %s, 1)", (f"MARCA {forma}",))
        conn.execute("INSERT INTO convocante_grafia (convocante_id, nivel1_raw, nivel2_raw,"
                     " veces) SELECT min(id), 'ESTADO', %s, 1 FROM convocante",
                     (f"MARCA {forma}",))
    conn.commit()
    return base


def _filas(dsn_o_conn, funcion: str, texto: str) -> list[tuple]:
    consulta = f"SELECT * FROM {funcion}(%s)"
    if isinstance(dsn_o_conn, str):
        return _como(dsn_o_conn, consulta, (texto,))
    return dsn_o_conn.execute(consulta, (texto,)).fetchall()


def _tapadas(filas: list[tuple]) -> list[tuple]:
    return [tuple(enmascarar_personas(c) if isinstance(c, str) else c for c in f)
            for f in filas]


#: Cada búsqueda con cada forma que se puede guardar donde busca: un `*` no cabe en los
#: nombres de entidad (`0008`), así que `buscar_entidades` no lleva el negrita.
CONJETURAS = [(funcion, forma, mala) for forma, mala in FORMAS for funcion in BUSQUEDAS
              if not ("*" in forma and funcion == "buscar_entidades")]


class TestLasBusquedasCasanSobreLoTapado:
    @pytest.mark.parametrize(("funcion", "forma", "mala"), CONJETURAS)
    def test_la_conjetura_buena_y_la_mala_dan_lo_mismo(self, con_formas, funcion, forma, mala):
        # Sobre el crudo, la buena casa y la mala no: sin el texto tapado, el envoltorio
        # sería un oráculo para esta forma en esta búsqueda.
        admin = con_formas["admin"]
        assert _filas(admin, f"public.{funcion}", f"marca {forma}")
        assert not _filas(admin, f"public.{funcion}", f"marca {mala}")
        buena = _filas(con_formas["chat"], funcion, f"marca {forma}")
        assert buena == _filas(con_formas["chat"], funcion, f"marca {mala}")
        assert buena == []

    @pytest.mark.parametrize("funcion", BUSQUEDAS)
    def test_no_casa_nunca_con_el_crudo(self, base, funcion):
        # Casar primero con el crudo y comprobar después sobre lo tapado no deja oráculo en
        # las filas, pero sí en el tiempo: sólo la conjetura buena hace la comprobación, y
        # clock_timestamp() la ve (revisión de la tarea 18). Cada to_tsvector del cuerpo va
        # sobre demo_chat.enmascarar(...): ni lo que vuelve ni lo que cuesta dependen del crudo.
        cuerpo = base["admin"].execute(
            "SELECT prosrc FROM pg_proc WHERE oid = %s::regprocedure",
            (f"demo_chat.{funcion}(text)",)).fetchone()[0]
        cuerpo = re.sub(r"\s+", " ", cuerpo)
        llamadas = re.findall(r"to_tsvector\(([^,]*), ([^(]*)\(([^(]*)\(", cuerpo)
        assert llamadas
        assert set(llamadas) == {("'spanish'", "public.normalizar_busqueda", "demo_chat.enmascarar")}

    @pytest.mark.parametrize("funcion", BUSQUEDAS)
    def test_no_compara_el_crudo_con_ningun_otro_operador(self, base, funcion):
        # La prueba de arriba sólo mira to_tsvector: un ILIKE, un ~ o un strpos sobre el
        # texto crudo devolvería el oráculo sin tocarla. Cada @@ del cuerpo es uno de los
        # to_tsvector tapados, y no hay ningún otro operador de texto. La única excepción es
        # `nif_adjudicatario NOT LIKE '%*%'` de buscar_adjudicatarios (0024): dice si el BOE
        # ya publicó el NIF tapado, una propiedad de la forma y no de los dígitos ocultos, y
        # sólo se calcula sobre las filas que ya casaron con lo tapado.
        cuerpo = base["admin"].execute(
            "SELECT prosrc FROM pg_proc WHERE oid = %s::regprocedure",
            (f"demo_chat.{funcion}(text)",)).fetchone()[0]
        cuerpo = re.sub(r"\s+", " ", cuerpo).replace("c.nif_adjudicatario NOT LIKE '%*%'", "")
        assert cuerpo.count("@@") == cuerpo.count("to_tsvector(")
        assert _operadores_sobre_el_crudo(cuerpo) == []

    @pytest.mark.parametrize(("tabla", "indice", "expresion", "condicion"), (
        ("entidad_nombre", "entidad_nombre_busqueda_tapada_idx", "nombre_raw", ""),
        ("entidad", "entidad_busqueda_tapada_idx", "nombre_preferido", ""),
        ("convocante_grafia", "convocante_grafia_busqueda_tapada_idx",
         "nivel1_raw || ' ' || coalesce(nivel2_raw, '') || ' ' || coalesce(nivel3_raw, '')", ""),
        ("organo_grafia", "organo_grafia_busqueda_tapada_idx", "organo_raw", ""),
        ("concesion", "concesion_busqueda_tapada_idx",
         "convocatoria || ' ' || coalesce(descripcion_cooficial, '')", "valid_to IS NULL AND "),
        ("contrato", "contrato_busqueda_tapada_idx", "adjudicatario_raw", "valid_to IS NULL AND "),
    ))
    def test_cada_indice_tapado_sirve_a_su_busqueda(self, base, tabla, indice, expresion,
                                                    condicion):
        # Si la expresión de un índice y la de su envoltorio divergen, la búsqueda recorre la
        # tabla entera: más lenta, no menos segura. Con el recorrido secuencial apagado, el
        # plan de la condición del envoltorio usa el índice tapado de su tabla.
        admin = base["admin"]
        try:
            # En tablas de prueba de pocas filas el planificador prefiere recorrer entera
            # una btree parcial de las vigentes (`contrato_vigente_unico`) y filtrar. Los
            # demás índices de la tabla se dan por no válidos dentro de esta transacción,
            # que se deshace: así la pregunta es sólo si la GIN tapada sirve.
            admin.execute("SET LOCAL enable_seqscan = off")
            admin.execute(
                "UPDATE pg_index SET indisvalid = false"
                " WHERE indrelid = %s::regclass AND indexrelid <> %s::regclass",
                (f"public.{tabla}", f"public.{indice}"))
            plan = "\n".join(f[0] for f in admin.execute(
                f"EXPLAIN SELECT 1 FROM public.{tabla} WHERE {condicion}"
                f"to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar({expresion})))"
                " @@ plainto_tsquery('spanish', public.normalizar_busqueda('marca'))"))
        finally:
            admin.rollback()
        assert indice in plan, plan

    @pytest.mark.parametrize(("funcion", "texto"), (
        ("buscar_entidades", "marca"), ("buscar_entidades", "persona de prueba"),
        ("buscar_entidades", "cruz roja"),
        ("buscar_adjudicatarios", "marca"), ("buscar_adjudicatarios", "autonomo"),
        ("buscar_adjudicatarios", "suministros"), ("buscar_adjudicatarios", "anonima"),
        ("buscar_convocatorias", "marca"), ("buscar_convocatorias", "convocatoria"),
        ("buscar_convocantes", "marca"), ("buscar_convocantes", "ministerio"),
        ("buscar_organos", "marca"),
    ))
    def test_sin_digitos_en_la_busqueda_es_la_de_public_tapada(self, con_formas, funcion,
                                                                texto):
        # Las cinco copian el cuerpo de su función de public (0018, 0024): si una migración
        # nueva la cambia, esto lo ve. Lo de public, tapado en Python, es lo del chat.
        publica = _tapadas(_filas(con_formas["admin"], f"public.{funcion}", texto))
        assert publica
        chat = _filas(con_formas["chat"], funcion, texto)
        assert sorted(chat, key=repr) == sorted(publica, key=repr)
