"""El cupo del chat (G1 §2.3), puro: el minuto deslizante por dirección, el día UTC
y la única plaza, con un reloj inyectado."""

import pytest

from boe_agent.web import cupo


def _reloj(t0=0.0):
    estado = {"t": t0}

    def ahora():
        return estado["t"]
    ahora.estado = estado
    return ahora


def test_por_defecto_seis_por_minuto_y_quinientas_al_dia():
    assert (cupo.POR_MINUTO, cupo.POR_DIA) == (6, 500)


def test_la_septima_en_un_minuto_espera_y_la_de_otra_direccion_no():
    reloj = _reloj()
    c = cupo.Cupo(por_minuto=6, por_dia=500, reloj=reloj)
    for _ in range(6):
        assert c.contar("1.2.3.4") is None
    rechazo = c.contar("1.2.3.4")
    assert rechazo.motivo == "minuto" and rechazo.espera == 60
    assert c.contar("5.6.7.8") is None
    reloj.estado["t"] = 61.0                       # la primera ya no cuenta
    assert c.contar("1.2.3.4") is None


def test_la_espera_es_hasta_que_salga_la_mas_vieja():
    reloj = _reloj()
    c = cupo.Cupo(por_minuto=2, por_dia=500, reloj=reloj)
    c.contar("a")
    reloj.estado["t"] = 40.0
    c.contar("a")
    assert c.contar("a").espera == 20              # 60 - 40, redondeado hacia arriba


def test_el_dia_es_de_todos_y_vuelve_a_medianoche_utc():
    reloj = _reloj(t0=86_400.0 * 3 + 86_000.0)      # 400 s antes de medianoche
    c = cupo.Cupo(por_minuto=1000, por_dia=3, reloj=reloj)
    assert [c.contar(d) for d in ("a", "b", "c")] == [None, None, None]
    rechazo = c.contar("d")
    assert rechazo.motivo == "dia" and rechazo.espera == 400
    reloj.estado["t"] += 400.0
    assert c.contar("d") is None


def test_una_sola_plaza():
    c = cupo.Cupo(por_minuto=6, por_dia=500, reloj=_reloj())
    with c.plaza() as libre:
        assert libre
        with c.plaza() as segunda:
            assert not segunda
    with c.plaza() as otra_vez:
        assert otra_vez


def test_la_plaza_se_suelta_aunque_se_lance():
    c = cupo.Cupo(por_minuto=6, por_dia=500, reloj=_reloj())
    with pytest.raises(RuntimeError):
        with c.plaza():
            raise RuntimeError("algo")
    with c.plaza() as libre:
        assert libre


def test_al_cambiar_el_dia_se_olvidan_las_direcciones_que_no_volvieron():
    reloj = _reloj()
    c = cupo.Cupo(por_minuto=1, por_dia=500, reloj=reloj)
    for d in ("a", "b", "c"):
        c.contar(d)
    reloj.estado["t"] = 86_400.0 + 1.0
    c.contar("d")
    # Lo que se vigila es la memoria: sin la limpieza, las de ayer seguirían dentro.
    assert set(c._por_direccion) == {"d"}
    assert c.contar("a") is None                    # y "a" puede volver a preguntar


def test_una_direccion_que_no_entra_no_gasta_el_dia():
    reloj = _reloj()
    c = cupo.Cupo(por_minuto=1, por_dia=2, reloj=reloj)
    c.contar("a")
    assert c.contar("a").motivo == "minuto"          # rechazada por el minuto
    assert c.contar("b") is None                     # el día sigue teniendo sitio
    assert c.contar("c").motivo == "dia"
