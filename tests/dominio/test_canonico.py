"""Tests de `boe_agent.dominio.canonico`: la serialización canónica de una
página, sobre la que se calcula el hash de contenido de L0 y de L1.

Criterio 6 de la unidad 2. Vivía en `tests/db/test_paginas_redactadas.py`, que
importaba la función a través de la reexportación de `paginas_redactadas`;
desde la poda del 2026-10-13 está junto al módulo que la define. Que lo
guardado son exactamente los bytes hasheados -- espacios de la fuente
incluidos -- lo comprueba contra Postgres
`tests/db/test_paginas_redactadas.py::TestGuardarPagina::test_el_texto_guardado_son_exactamente_los_bytes_hasheados`.
"""

import json

from tests.apoyo import servidor_concesiones

from boe_agent.dominio.canonico import hash_canonico, serializar_canonico

UNA_ORGANIZACION = {"id": 1, "beneficiario": "A28000000 ORG UNO", "importe": 10.5}
OTRA_ORGANIZACION = {"id": 2, "beneficiario": "B28000001 ORG DOS", "importe": 20.0}


class TestSerializarCanonico:
    """Criterio 6: el serializador es determinista. Es de carga ahora que
    el hash es sobre *nuestra* serialización y no sobre los bytes de la
    respuesta: si el mismo contenido produjera bytes distintos, cada
    re-ejecución parecería una corrección y L0 crecería sin límite
    fabricando eventos de cambio que nunca ocurrieron."""

    def test_el_dia_entero_serializa_igual_con_las_claves_barajadas(self):
        """Recorre los 600 registros reales con sus 19 claves invertidas
        una a una: un caso de dos o tres claves podría pasar por
        casualidad."""
        registros = servidor_concesiones.registros_del_dia()
        barajados = [dict(reversed(list(r.items()))) for r in registros]
        assert [list(r) for r in barajados] != [list(r) for r in registros]

        # Se comparan fuera del `assert`: con dos cadenas de ~500 kB, el diff que
        # pytest arma al fallar un `==` se queda colgado en difflib, y la
        # mutación que este test caza (quitar `sort_keys`) colgaba la pasada en
        # vez de ponerla roja.
        uno, otro = serializar_canonico(barajados), serializar_canonico(registros)
        iguales = uno == otro
        primera = next(
            (i for i, (x, y) in enumerate(zip(uno, otro)) if x != y), min(len(uno), len(otro))
        )
        assert iguales, f"difieren desde el carácter {primera}: {uno[primera:primera + 60]!r}"

    def test_el_orden_de_los_registros_si_importa(self):
        """La posición dentro de la página forma parte de lo que se
        almacena: el serializador no debe ordenar los registros. Si los
        ordenara, dos páginas distintas de la misma fuente podrían hashear
        igual y una corrección que solo cambiase el orden se perdería."""
        assert serializar_canonico(
            [UNA_ORGANIZACION, OTRA_ORGANIZACION]
        ) != serializar_canonico([OTRA_ORGANIZACION, UNA_ORGANIZACION])

    def test_no_escapa_los_caracteres_no_ascii(self):
        """`ensure_ascii=False`: lo que se guarda y lo que se hashea son
        los mismos bytes UTF-8. Con el escapado por defecto, "ESPAÑA"
        ocuparía `ESPA\\u00d1A` y el texto almacenado dejaría de parecerse
        al que devolvió la fuente."""
        canonico = serializar_canonico([{"descripcion": "ES - ESPAÑA "}])
        assert "ESPAÑA" in canonico
        assert "\\u" not in canonico

    def test_un_sustituto_solitario_se_escribe_escapado_y_vuelve(self):
        """`json.loads` admite medio par UTF-16 y UTF-8 no: sin escaparlo, la
        página que lo trae no se puede hashear ni guardar. Un carácter de fuera
        del plano básico es un par entero y se queda como está."""
        registros = [{"titulo": "UNO \ud800 DOS \udfff TRES \\\udc00 ESPAÑA 😀"}]
        canonico = serializar_canonico(registros)
        assert "\\ud800 DOS \\udfff TRES \\\\\\udc00 ESPAÑA 😀" in canonico
        assert json.loads(canonico) == registros
        assert len(hash_canonico(canonico)) == 64
