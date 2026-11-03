"""La máscara de la línea de registro del chat: la de las personas físicas más los
correos, los teléfonos y los IBAN que un visitante teclee (diseño 2026-10-20-registro §2).

Fuera de `test_enlaces.py` a propósito: la paridad con `demo_chat.enmascarar` lee las
tablas de aquel fichero, y esta máscara no tiene gemela en SQL."""

import pytest

from boe_agent.web.enlaces import enmascarar_para_el_registro, enmascarar_personas


@pytest.mark.parametrize("entrada, salida", (
    ("escríbeme a ana.garcia@gmail.com", "escríbeme a [correo]"),
    ("JOSÉ_PÉREZ+demo@correo.example.es", "[correo]"),
    ("ana@sub.dominio.org.", "[correo]."),                 # el punto final no es del correo
    ("WHERE x ILIKE '%ana@x.es%'", "WHERE x ILIKE '%[correo]%'"),   # copiado en el SQL
    ("612345678@gmail.com", "[correo]"),                   # un correo que empieza por cifras
    ("12345678z@gmail.com", "[correo]"),                   # ...o por un DNI: entero también
))
def test_tapa_los_correos(entrada, salida):
    assert enmascarar_para_el_registro(entrada) == salida


@pytest.mark.parametrize("entrada, salida", (
    ("mi móvil es 612345678", "mi móvil es [teléfono]"),
    ("612 345 678", "[teléfono]"),
    ("612-34-56-78", "[teléfono]"),
    ("91 234 56 78", "[teléfono]"),
    ("+34 612345678", "[teléfono]"),
    ("+34612345678", "[teléfono]"),
    ("0034 612 345 678", "[teléfono]"),
    ("(712345678)", "([teléfono])"),
    ("tel:812345678", "tel:[teléfono]"),
))
def test_tapa_los_telefonos(entrada, salida):
    assert enmascarar_para_el_registro(entrada) == salida


@pytest.mark.parametrize("entrada, salida", (
    ("ES9121000418450200051332", "[IBAN]"),
    ("ES91 2100 0418 4502 0005 1332", "[IBAN]"),
    ("es91 2100 0418 4502 0005 1332", "[IBAN]"),
    ("ES91-2100-0418-4502-0005-1332", "[IBAN]"),
    ("GB29 NWBK 6016 1331 9268 19", "[IBAN]"),
    ("IBAN ES91 2100 0418 4502 0005 1332 a nombre de", "IBAN [IBAN] a nombre de"),
    ("ES91 2100 0418 4502 0005 1332 para Ana", "[IBAN] para Ana"),   # no se come la palabra
))
def test_tapa_los_iban(entrada, salida):
    assert enmascarar_para_el_registro(entrada) == salida


def test_tapa_tambien_las_personas_y_todo_en_una_cadena():
    texto = "ana@x.es, 612345678 y ES9121000418450200051332 de 12345678Z"
    assert enmascarar_para_el_registro(texto) == "[correo], [teléfono] y [IBAN] de ****5678*"


@pytest.mark.parametrize("texto", (
    "12345678Z", "X-1234567-L", "nif:K1234567A", "ES12345678Z", "**12345678Z**",
    "A08435356", "MOVILIDAD", "", " "))
def test_las_personas_salen_como_las_tapa_la_pantalla(texto):
    assert enmascarar_para_el_registro(texto) == enmascarar_personas(texto)


@pytest.mark.parametrize("texto", (
    "más de 600.000.000 euros",         # una cifra con puntos es un importe
    "importe 612.345.678,90",
    "612345678,50",                     # con decimales, también
    "612345678.50",
    '"segundos": 1.612345678',          # la parte decimal de un número de la línea
    "6123456789",                       # diez cifras
    "61234567",                         # ocho
    "512345678",                        # un 5 no abre un teléfono
    "cpv 72000000-5",                   # un CPV con su dígito de control
    "puestos 7 8 9 10 11 12",           # cifras sueltas
    "612 345 6789",
    "2025-06-12", "BOE-B-2025-12345", "15/01/2025",
    "id_convocatoria IN (812345, 912345)",
    "SELECT 1 WHERE a @@ to_tsquery('x')", "x @> y", "a@@b",
    "@usuario", "a@b",                  # sin dominio con punto no hay correo
    "boe-demo-gemma4:612345678abc",     # el nombre de un modelo con su huella
    "qwen2.5:3b",
    "ES2025", "ES12345678", "ES91 2100",
    "plan 2025 de 7 municipios",
))
def test_deja_lo_que_no_es_un_contacto(texto):
    assert enmascarar_para_el_registro(texto) == texto


def test_none_es_texto_vacio():
    assert enmascarar_para_el_registro(None) == ""
