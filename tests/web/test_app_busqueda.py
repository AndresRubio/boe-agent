"""`/buscar` y `/ficha?q=` no confirman el NIF de una persona física adivinado
(DEM-1, revisión local del 2026-11-13; el remedio provisional que el dueño eligió
el 2026-11-17, diseño del chat C1 a C8, OD-1).

La página tapa el NIF al pintarlo (`****5678*`), pero la búsqueda casa contra el
texto crudo: sin la negativa, la cifra buena daba una fila y la mala ninguna. Con
ella, la entrada que lleva algo con forma de NIF de persona se rechaza antes de
conectar, igual para la buena que para la mala.

La siembra pone el NIF dentro del texto en las formas que lo parten en lexemas
distintos: pegado a su letra (`12345678Z` o `X1234567L`, un lexema), con un guion ante la
letra (`12345678-Z`: el lexema `12345678` sin letra), con puntos (`12.345.678-Z`: el
lexema `12.345.678`) y un NIE con espacios (`X 1234567 L`: el lexema `1234567`), más un
`K` con una `E` dentro (`K1234E67L`), que se adivina tecleando `Ã‰` en su lugar, y los
NIE de la revisión de 7201286: con un guion o un espacio tras la `X` y la letra pegada
(`X-1234567L`, `Y 7654321H`: el lexema de las siete cifras con su letra) y con puntos
(`X-1.234.567-L`, `X-12.34567L`: `1.234.567`, `-12.34567`), y los de la segunda, que
la base guarda en un lexema con lo que los rodea (`X 1234567L.DOMICILIO`, `D.N.I.23456789 Z`).
Todas salen tapadas en pantalla."""

import pytest

from boe_agent.comandos import buscar
from boe_agent.web.app import MENSAJE_BUSQUEDA_DE_PERSONA, MENSAJE_PERSONA
from boe_agent.web.enlaces import enmascarar_personas
from tests.db.test_vistas import _sembrar_contratos, _sembrar_entidad
from tests.web.conftest import lineas_de

pytestmark = pytest.mark.db


@pytest.fixture
def con_nifs_en_el_texto(demo):
    admin = demo["admin"]
    _sembrar_entidad(admin, "B96863766", "MARCA 12345678Z", "empresa")
    _sembrar_entidad(admin, "B84840685", "MARCA B84840685", "empresa")
    _sembrar_entidad(admin, "B12345674", "SERVICIOS X 1234567 L", "empresa")
    _sembrar_contratos(admin, [
        {"documento_id": "BOE-B-2025-9101", "fila_hash": f"{9_101:064x}",
         "adjudicatario_raw": "TALLERES 12345678Z", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9102", "fila_hash": f"{9_102:064x}",
         "adjudicatario_raw": "OBRAS 12345678-Z", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9103", "fila_hash": f"{9_103:064x}",
         "adjudicatario_raw": "REFORMAS 12.345.678-Z", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9104", "fila_hash": f"{9_104:064x}",
         "adjudicatario_raw": "ACADEMIA X1234567L", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9105", "fila_hash": f"{9_105:064x}",
         "adjudicatario_raw": "ESTUDIO K1234E67L", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9106", "fila_hash": f"{9_106:064x}",
         "adjudicatario_raw": "AUTOESCUELA X-1234567L", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9107", "fila_hash": f"{9_107:064x}",
         "adjudicatario_raw": "CARPINTERIA Y 7654321H", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9108", "fila_hash": f"{9_108:064x}",
         "adjudicatario_raw": "GESTORIA X-1.234.567-L", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9109", "fila_hash": f"{9_109:064x}",
         "adjudicatario_raw": "ASESORIA X-12.34567L", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9110", "fila_hash": f"{9_110:064x}",
         "adjudicatario_raw": "FORMACION CURSO 2024-2025 CP 28001", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9111", "fila_hash": f"{9_111:064x}",
         "adjudicatario_raw": "TINTORERIA NIE X 1234567L.DOMICILIO", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9112", "fila_hash": f"{9_112:064x}",
         "adjudicatario_raw": "TALLER D.N.I.23456789 Z", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9113", "fila_hash": f"{9_113:064x}",
         "adjudicatario_raw": "PELUQUERIA DNI.34567890-Z", "nif_adjudicatario": None},
        {"documento_id": "BOE-B-2025-9114", "fila_hash": f"{9_114:064x}",
         "adjudicatario_raw": "FONTANERIA N.I.F.45678901Z", "nif_adjudicatario": None},
    ])
    admin.commit()
    return demo


#: `(la cifra buena, una mala)`: la mala cambia las cuatro cifras que la máscara
#: oculta y deja las cuatro que enseña (`****5678*`), que es lo que un visitante tantea.
ADIVINANZAS = (
    ("12345678Z", "98765678Z"),
    ("12345678z", "98765678z"),
    ("marca 12345678Z", "marca 98765678Z"),
    ("talleres 12345678Z", "talleres 98765678Z"),
    ("12345678", "98765678"),               # el lexema de `OBRAS 12345678-Z`
    ("obras 12345678-Z", "obras 98765678-Z"),
    ("12.345.678-Z", "98.765.678-Z"),
    ("12.345.678", "98.765.678"),           # el lexema de `REFORMAS 12.345.678-Z`
    ("X1234567L", "X9874567L"),
    ("1234567", "9874567"),                 # el lexema de `X 1234567 L`
    ("servicios x 1234567 l", "servicios x 9874567 l"),
    # `normalizar_busqueda` cambia `Ã‰` por `É` y esta por `E`: el lexema `k1234e67l`.
    ("estudio K1234Ã‰67L", "estudio K9874Ã‰67L"),
    # Un NIE con un guion o un espacio tras la `X` y la letra pegada: el lexema `1234567l`.
    ("1234567L", "9874567L"),
    ("autoescuela 1234567l", "autoescuela 9874567l"),
    ("carpinteria 7654321H", "carpinteria 9994321H"),
    # Con puntos: `1.234.567`, y `-12.34567` con un punto fuera de su sitio.
    ("gestoria 1.234.567", "gestoria 9.874.567"),
    ("asesoria -12.34567", "asesoria -98.74567"),
    # Los de la segunda revisión, que la base guarda como un host o un número con
    # puntos, con lo que rodea a las cifras.
    ("1234567l.domicilio", "9874567l.domicilio"),
    ("d.n.i.23456789", "d.n.i.98756789"),
    ("dni.34567890-z", "dni.98767890-z"),
    ("n.i.f.45678901z", "n.i.f.98778901z"),
)


@pytest.mark.parametrize("buena, mala", ADIVINANZAS)
def test_buscar_da_lo_mismo_con_la_cifra_buena_y_con_la_mala(con_nifs_en_el_texto, buena, mala):
    cliente = con_nifs_en_el_texto["cliente"]
    r_buena = cliente.get("/buscar", params={"q": buena})
    r_mala = cliente.get("/buscar", params={"q": mala})
    assert (r_buena.status_code, lineas_de(r_buena.text)) == (
        r_mala.status_code, lineas_de(r_mala.text))
    assert lineas_de(r_buena.text) == [MENSAJE_BUSQUEDA_DE_PERSONA]


@pytest.mark.parametrize("buena, mala", ADIVINANZAS)
def test_ficha_da_lo_mismo_con_la_cifra_buena_y_con_la_mala(con_nifs_en_el_texto, buena, mala):
    cliente = con_nifs_en_el_texto["cliente"]
    r_buena = cliente.get("/ficha", params={"q": buena})
    r_mala = cliente.get("/ficha", params={"q": mala})
    assert (r_buena.status_code, lineas_de(r_buena.text)) == (
        r_mala.status_code, lineas_de(r_mala.text))
    assert (r_buena.status_code, lineas_de(r_buena.text)) == (200, [MENSAJE_PERSONA])


def test_sin_la_negativa_la_busqueda_confirmaria_cada_forma(con_nifs_en_el_texto):
    """Lo que la negativa tapa existe: como el comando (texto crudo), cada forma de
    `ADIVINANZAS` casa con la cifra buena y no con la mala. Si una forma dejara de
    casar, su fila de arriba ya no probaría nada."""
    admin = con_nifs_en_el_texto["admin"]

    def encontradas(texto):
        return sum(len(filas) for filas in buscar.leer_busqueda(admin, texto).values())

    for buena, mala in ADIVINANZAS:
        assert (encontradas(buena) > 0, encontradas(mala)) == (True, 0), buena


def test_un_nif_pegado_a_otra_palabra_no_casa_con_nada(con_nifs_en_el_texto):
    """`marca12345678Z` es un lexema distinto de `12345678z`: la búsqueda no lo
    encuentra, así que no hace falta rechazarlo (y la negativa no lo hace)."""
    admin = con_nifs_en_el_texto["admin"]
    resultados = buscar.leer_busqueda(admin, "marca12345678Z")
    assert all(filas == [] for filas in resultados.values())


@pytest.mark.parametrize("texto", (
    "B84840685", "marca", "talleres", "servicios", "curso 2024", "28001"))
def test_un_nif_de_organizacion_y_un_nombre_se_buscan_como_siempre(con_nifs_en_el_texto, texto):
    admin = con_nifs_en_el_texto["admin"]
    resultados = buscar.leer_busqueda(admin, texto)
    assert any(resultados.values()), "la siembra ha de dar algo que buscar"
    respuesta = con_nifs_en_el_texto["cliente"].get("/buscar", params={"q": texto})
    assert respuesta.status_code == 200
    esperadas = [enmascarar_personas(linea) for linea in buscar.lineas_busqueda(texto, resultados)]
    assert lineas_de(respuesta.text) == esperadas


def test_la_ficha_de_una_organizacion_con_un_nif_en_su_nombre_se_busca_por_su_nif(
        con_nifs_en_el_texto):
    respuesta = con_nifs_en_el_texto["cliente"].get("/ficha", params={"q": "marca b84840685"})
    assert respuesta.status_code == 200
    assert MENSAJE_PERSONA not in lineas_de(respuesta.text)
