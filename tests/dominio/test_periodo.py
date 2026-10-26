"""`dominio.periodo`: los meses salen como `AAAA-MM`, cuatro cifras en todo
año que `leer_periodo` admite, en cualquier sistema. `strftime` de glibc
escribe el año 1 como `1`; el de macOS, como `0001`."""

from __future__ import annotations

import re
from datetime import date

from boe_agent.dominio.periodo import Periodo


def test_un_ano_de_menos_de_cuatro_cifras_lleva_ceros():
    assert Periodo(date(1, 1, 1), date(1, 2, 1)).meses() == ["0001-01", "0001-02"]
    assert Periodo(date(999, 12, 1), date(1000, 1, 1)).meses() == ["0999-12", "1000-01"]


def test_cada_mes_tiene_la_forma_que_leer_periodo_admite():
    meses = Periodo(date(1, 1, 1), date(9998, 12, 1)).meses()
    assert len(meses) == 119_976
    assert all(re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", m) for m in meses)
