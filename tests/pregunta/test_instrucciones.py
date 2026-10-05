"""El prompt (diseño §5.1, 2 y §5.3) y los ejemplos que lo acompañan."""

import json

import pytest

from boe_agent.pregunta import esquema, instrucciones
from boe_agent.pregunta.guarda import comprobar


def test_los_ejemplos_cargan_y_pasan_la_guarda():
    ejemplos = instrucciones.cargar_ejemplos()
    assert 6 <= len(ejemplos) <= 12
    assert any(e.sql is None for e in ejemplos)       # uno que los datos no contestan
    for e in ejemplos:
        assert e.pregunta.strip() and e.explicacion.strip()
        if e.sql is not None:
            comprobar(e.sql)


def test_los_mensajes():
    ejemplos = instrucciones.cargar_ejemplos()
    m = instrucciones.mensajes("ESQUEMA", ejemplos, "¿pregunta?")
    assert m[0].rol == "system"
    assert "ESQUEMA" in m[0].contenido
    for regla in instrucciones.REGLAS:
        assert regla in m[0].contenido
    assert [x.rol for x in m[1:-1]] == ["user", "assistant"] * len(ejemplos)
    assert json.loads(m[2].contenido) == {"sql": ejemplos[0].sql,
                                          "explicacion": ejemplos[0].explicacion}
    assert (m[-1].rol, m[-1].contenido) == ("user", "¿pregunta?")


def test_las_reglas_del_dinero_y_las_fechas():
    texto = "\n".join(instrucciones.REGLAS)
    for palabra in ("ayuda_equivalente", "importe_propio", "importe_lote", "representa_al_lote",
                    "importe_adjudicacion", "l0_documentos.ventana", "valid_to IS NULL"):
        assert palabra in texto, palabra


def test_la_huella_cambia_con_el_prompt():
    ejemplos = instrucciones.cargar_ejemplos()
    a = instrucciones.huella("ESQUEMA", ejemplos)
    assert len(a) == 12 and a == instrucciones.huella("ESQUEMA", ejemplos)
    assert a != instrucciones.huella("OTRO", ejemplos)
    assert a != instrucciones.huella("ESQUEMA", ejemplos[1:])


def test_el_reintento_lleva_la_salida_y_el_error():
    m = instrucciones.reintento('{"sql": "x"}', "syntax error")
    assert [x.rol for x in m] == ["assistant", "user"]
    assert m[0].contenido == '{"sql": "x"}' and "syntax error" in m[1].contenido


def test_la_fecha_de_un_contrato_se_une_sin_duplicar_descargas():
    union = "(SELECT DISTINCT documento_id, ventana FROM l0_documentos)"
    assert union in " ".join(instrucciones.REGLAS)
    assert union in esquema.DESCRIPCIONES["l0_documentos"]
    ejemplo = next(e for e in instrucciones.cargar_ejemplos() if "semana" in e.pregunta)
    assert union in ejemplo.sql


def test_un_ejemplo_con_campos_de_menos_no_carga(tmp_path):
    ruta = tmp_path / "ejemplos.csv"
    ruta.write_text('pregunta,sql,explicacion\n"¿una?","SELECT 1"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="faltan o sobran"):
        instrucciones.cargar_ejemplos(ruta=ruta)
