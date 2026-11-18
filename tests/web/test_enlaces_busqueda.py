"""La negativa de `/buscar` y `/ficha?q=` a lo que podría casar con el NIF de una
persona física (DEM-1, el remedio provisional que el dueño eligió el 2026-11-17).

Fuera de `test_enlaces.py` a propósito: aquel fichero alimenta la paridad con
`demo_chat.enmascarar`, y esta negativa no tiene gemela en SQL. Las formas que
casan en la base, una a una, están en `test_app_busqueda.py`."""

import pytest

from boe_agent.web.enlaces import _REEMPLAZO_A_ASCII, _pliegue, es_busqueda_de_persona


@pytest.mark.parametrize("texto", (
    # Un NIF con su letra, el lexema entero: en cualquier caja, entre otras palabras
    # y entre signos que la búsqueda trata como bordes.
    "12345678Z", "12345678z", "X1234567L", "x1234567l", "K1234567L", "M12345A6Z",
    "marca 12345678Z", "MARCA,12345678Z", "(12345678Z)", "12345678Z.", "**12345678Z**",
    "talleres_12345678Z", "¿12345678Z?",
    # Con prefijo, como lo tapa la máscara.
    "ES12345678Z", "esx1234567l", "nif:12345678Z", "dni12345678z", "NIE X1234567L",
    # Con separadores dentro.
    "12.345.678-Z", "12345678-Z", "12345678.Z", "12345678 Z", "12 345 678Z",
    "12-345-678-Z", "1234 5678Z", "12,345,678Z", "X-1234567-L", "X 1234567 L",
    # Entera, como la clasifica `/ficha`: también las formas que la máscara deja.
    "12 345 678 Z", "1234 5678 Z",
    # El cuerpo sin la letra, que la base guarda como lexema cuando la letra va aparte.
    "12345678", "12.345.678", "obras 12345678", "X1234567", "x-1234567", "1234567",
    "-1234567", "ES12345678", "nif:12345678",
    # Lo que la base guarda de un NIE con un guion o un espacio tras la `X` y la letra
    # pegada (`1234567l`), con puntos (`1.234.567`, `-12.34567`) o con un guion entre
    # las cifras (`-2345678` de `1-2345678Z`); y el `K` con su letra aparte (`k1234567`).
    "1234567L", "academia 1234567l", "7654321H", "1.234.567", "estudio 1.234.567",
    "-12.34567", "12.34567", "1.2.3.4.5.6.7", "-2345678", "1-2345678Z", "K1234567",
    "X.1234567.L",
    # Una palabra con letras y guiones, que la base guarda entera (`k1234-567l`).
    "k1234-567l", "x1234-567l",
    # Lo que la base guarda como un host, un correo o un número con puntos (la segunda
    # revisión de DEM-1): las siete cifras con lo que las rodea en un solo lexema.
    "1234567l.domicilio", "1234567L.com", "1234567l.es/a", "1234567l.1", "1234567l.a",
    "sra.12345678", "1.12345678", "1.12.345.678", "1.1234.5678", "a.12345678",
    "www.12345678", "i.23456789", "dni.34567890", "f.45678901z", "MARCA12345678Z",
    # Dos caracteres que `normalizar_busqueda` cambia por una `É`, que luego es `E`.
    "marca K1234Ã‰67L", "12345678Ã‰",
    # Caracteres que la base pliega a una letra ASCII (medido: `_pliegue`).
    "12345678á", "12345678É", "12345678ſ", "12345678ı", "12345678İ", "\u212a1234567L",
    # Una letra que se pliega dentro y un borde dudoso fuera: el cuerpo queda suelto.
    "\ua7f212345678ſ",
))
def test_rechaza_lo_que_podria_casar_con_un_nif_de_persona(texto):
    assert es_busqueda_de_persona(texto)


@pytest.mark.parametrize("texto", (
    "cruz roja", "CRUZ ROJA ESPAÑOLA", "B84840685", "b84840685", "MARCA B84840685",
    "A08435356", "Q2866001G", "lanzarote", "MOVILIDAD", "MUNICIPAL", "hepatitis b",
    "vitamina c", "jose m garcia", "2025", "curso 2024", "12345", "123456", "28001",
    "cp 28001", "convocatoria 845123", "****5678*", "",
))
def test_deja_buscar_lo_demas(texto):
    assert not es_busqueda_de_persona(texto)


@pytest.mark.parametrize("texto", (
    "612345678", "2024-2025", "curso 2024-2025", "01-01-2025", "01/01/2025", "2024/2025",
    "01.01.2025", "1.500.000", "1.234.567,89", "ES9121000418450200051332",
    "expediente 2025000123", "nif:Q2866001G", "B-84840685", "Q-2866001G"))
def test_rechaza_de_mas_lo_que_tiene_siete_cifras_seguidas(texto):
    """Lo que la negativa rechaza aunque no sea de una persona: todo trozo con siete
    cifras seguidas, quitado lo que no es letra ni cifra, salvo el que es justo un NIF
    de organización. Teléfonos, cursos, fechas, millones, IBAN, referencias largas, y
    un NIF de organización con prefijo o con guion. PROGRESS §112."""
    assert es_busqueda_de_persona(texto)


@pytest.mark.parametrize("texto", ("1234", "5678z", "234.567", "345"))
def test_deja_pasar_los_lexemas_de_menos_de_siete_cifras(texto):
    """DEM-3, que el dueño aceptó el 2026-11-17: un NIF guardado de modo que ningún
    lexema lleve siete de sus cifras (`1234 5678Z` da `1234` y `5678z`; `a-X1.234.567L`
    da `234.567`) confirma las cifras de esos trozos. Rechazarlos sería rechazar años
    y números cortos."""
    assert not es_busqueda_de_persona(texto)


def test_none_no_es_una_busqueda_de_persona():
    assert not es_busqueda_de_persona(None)


@pytest.mark.parametrize("caracter, plegado", (
    ("a", "a"), ("Z", "Z"), ("-", "-"), (" ", " "),
    ("á", "A"), ("Ü", "U"), ("ı", "I"), ("İ", "I"), ("ſ", "S"), ("\u212a", "K"),
    ("ñ", "N"), ("\u212b", "A"),
    # Lo que la base no pliega a ASCII, o parte (la letra de modificador en Alpine).
    ("Ｚ", " "), ("１", " "), ("\ua7f2", " "), ("ß", " "), ("①", " "),
    ("\u0301", " "), ("\u200b", " "), ("¿", " "), ("€", " "),
))
def test_el_pliegue_de_un_caracter(caracter, plegado):
    assert _pliegue(caracter) == plegado


@pytest.mark.db
def test_el_pliegue_cubre_lo_que_la_base_pliega_y_no_une_lo_que_separa(conexion_migrada):
    """Cada carácter del plano básico, entre dos cifras y entre dos letras, por
    `normalizar_busqueda` (0018) y `to_tsvector('spanish', …)`, como lo casan las
    búsquedas. Si la base lo deja en un lexema convertido en una letra o cifra ASCII,
    `_pliegue` da esa misma; si la base parte por él, `_pliegue` no da una letra ni
    una cifra ASCII. Lo que no cumpla esto es un carácter con el que la cifra buena
    casaría y la negativa no la vería.

    Corre contra la imagen de las pruebas, Alpine. Con `BOE_AGENT_TEST_IMAGE=postgres:16`,
    de Debian como la copia de la demo, también pasa, con los mismos dieciséis
    caracteres plegados a ASCII (2026-11-17, PROGRESS §112)."""
    filas = conexion_migrada.execute(
        "SELECT c, b,"
        " array(SELECT lexeme FROM unnest(to_tsvector('spanish',"
        "       normalizar_busqueda(b || chr(c) || b))))"
        " FROM generate_series(1, 65535) AS c, (VALUES ('7'), ('Q')) AS bordes(b)"
        " WHERE c NOT BETWEEN 55296 AND 57343"
    ).fetchall()
    assert len(filas) == 2 * (65535 - 2048)
    malos = []
    a_ascii = set()
    for c, borde, lexemas in filas:
        caracter, borde = chr(c), borde.lower()
        plegado = _pliegue(caracter)
        unido = (len(lexemas) == 1 and len(lexemas[0]) >= 2
                 and lexemas[0][0] == borde and lexemas[0][-1] == borde)
        if unido:
            medio = lexemas[0][1:-1]
            if len(medio) == 1 and medio.isascii() and medio.isalnum():
                a_ascii.add(c)
                if plegado.lower() != medio:
                    malos.append((hex(c), borde, lexemas, plegado))
            elif medio == "" or (medio.isascii() and medio.isalnum()):
                malos.append((hex(c), borde, lexemas, plegado))
        elif plegado.isascii() and plegado.isalnum():
            malos.append((hex(c), borde, lexemas, plegado))
    assert malos == []
    assert {c for c in a_ascii if c > 127} == {
        0xC1, 0xC9, 0xCD, 0xD3, 0xDA, 0xDC, 0xE1, 0xE9, 0xED, 0xF3, 0xFA, 0xFC,
        0x130, 0x131, 0x17F, 0x212A}


#: Lo que `normalizar_busqueda` (0018) reemplaza antes de `upper` y `translate`, como
#: está escrito allí: seis secuencias y el `¿` entre dos letras (`a¿b`).
_REEMPLAZOS_DE_0018 = ("&XD1", "Ã‘", "Ã¿", "Ã?", "Ã‰", "Ð", "a¿b")


@pytest.mark.db
def test_de_los_reemplazos_de_0018_solo_uno_acaba_en_ascii(conexion_migrada):
    """Cada reemplazo de `normalizar_busqueda`, en la base. Los que dan una `Ñ` unen lo
    que tocan en un lexema que ningún NIF tiene; el único que da una letra ASCII es el
    que `es_busqueda_de_persona` rehace antes de plegar (`_REEMPLAZO_A_ASCII`). Si 0018
    cambiara, o alguien añadiera un reemplazo, esto lo diría. Y el lexema que un
    visitante obtiene tecleando `Ã‰` en un NIF de `K` es el del NIF."""
    filas = conexion_migrada.execute(
        "SELECT s, normalizar_busqueda(s) FROM unnest(%s::text[]) AS s",
        (list(_REEMPLAZOS_DE_0018),),
    ).fetchall()
    assert dict(filas) == {
        "&XD1": "Ñ", "Ã‘": "Ñ", "Ã¿": "Ñ", "Ã?": "Ñ", "Ã‰": "E", "Ð": "Ñ", "a¿b": "AÑB"}
    assert [s for s, n in filas if "Ñ" not in n] == [_REEMPLAZO_A_ASCII[0]]
    lexemas = conexion_migrada.execute(
        "SELECT array(SELECT lexeme FROM unnest(to_tsvector('spanish',"
        " normalizar_busqueda(%s))))", ("marca K1234Ã‰67L",)).fetchone()[0]
    assert "k1234e67l" in lexemas
    assert es_busqueda_de_persona("marca K1234Ã‰67L")
