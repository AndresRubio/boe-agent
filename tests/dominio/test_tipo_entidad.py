"""Tests de `boe_agent.dominio.tipo_entidad`: el mapeo publicado como dato.

Puros, sin marcas -- no abren conexión ni tocan la red. `cargar_prefijos` y
`cargar_excepciones` leen los CSV empaquetados y `tipo_de` nunca revienta con
`KeyError`.
"""

from __future__ import annotations

import csv
from importlib import resources
from pathlib import Path

import pytest

from tests.apoyo.escaner_red import nombres_de_red_importados
from tests.apoyo.migracion_texto import literales_de_constraint

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO

from boe_agent.dominio.tipo_entidad import (
    SIN_CLASIFICAR,
    TIPOS,
    cargar_excepciones,
    cargar_prefijos,
    organismos_fuera,
    tipo_de,
)

#: El CSV de prefijos entero, fila a fila: cambiar una es cambiar este test,
#: a propósito.
PREFIJOS_PUBLICADOS = {
    "A": "empresa",
    "B": "empresa",
    "C": "empresa",
    "D": "empresa",
    "E": "empresa",
    "F": "empresa",
    "J": "empresa",
    "U": "empresa",
    "G": "sin_animo_lucro",
    "R": "sin_animo_lucro",
    "P": "administracion",
    "S": "administracion",
    "H": "otros",
    "V": "sin_clasificar",
}

#: El CSV de excepciones entero, fila a fila.
EXCEPCIONES_PUBLICADAS = {
    "Q0300549C": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q0300750G": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q0332001G": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q0367002C": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q0367005F": "administracion",  # enero de 2025–noviembre de 2026, umbral de 1 M€
    "Q0373001G": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0400106A": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0618001B": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q0673001D": "otros",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q0700451H": "otros",
    "Q0700535H": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q0700676J": "administracion",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q0718001A": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q0773001C": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q0773002A": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q0801097G": "sin_animo_lucro",  # enero–octubre de 2026, umbral de 1 M€
    "Q0801161A": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0801185J": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0801200G": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0801209H": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0801214H": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0801526E": "administracion",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q0801576J": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q0801897J": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0801970E": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0802216B": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0818001J": "administracion",
    "Q0818002H": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q0818003F": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q0863003J": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q0867012G": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0873001B": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0873004F": "otros",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q0876006H": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q0878003C": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0878004A": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0878007D": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q0921001D": "otros",  # febrero de 2025, umbral de 1 M€
    "Q0968272E": "administracion",
    "Q1073001H": "otros",  # enero de 2025–5 de diciembre de 2026, umbral de 1 M€
    "Q1100561H": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q1100598J": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q1132001G": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q1167006D": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q1173001G": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q1173005H": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q1173007D": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q1200280D": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q1267004H": "otros",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q1267007A": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q1300422A": "administracion",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q1368009E": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q1373001E": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q1418001B": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q1500256A": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q1500322A": "administracion",  # enero de 2025–noviembre de 2026, umbral de 1 M€
    "Q1500336A": "administracion",
    "Q1500378C": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q1500422I": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q1518001A": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q1567003G": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q1567004E": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q1568003F": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q1800620E": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q1800796C": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q1818002F": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2167001C": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2200675C": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q2263001F": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q2273001D": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q2432001B": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2618002F": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2663001B": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2671003H": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q2673001J": "otros",  # 2026-11-10..2026-11-29, umbral de 1 M€
    "Q2801011D": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2801528G": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2801660H": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2801671E": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2802152E": "administracion",
    "Q2803011B": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2813006J": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2818002D": "administracion",
    "Q2818013A": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2818014I": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2818015F": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2818016D": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2818018J": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2818029G": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q2818058F": "administracion",
    "Q2820002J": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2822001J": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2822003F": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2826000H": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2827002C": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2827015E": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2828002B": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q2840001H": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q2861004F": "otros",
    "Q2863002H": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q2863007G": "otros",  # febrero de 2025, umbral de 1 M€
    "Q2866001G": "sin_animo_lucro",
    "Q2867009I": "otros",  # 2026-11-10..2026-11-29, umbral de 1 M€
    "Q2868013J": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q2871007G": "otros",
    "Q2873001H": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q2875019H": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878003I": "sin_animo_lucro",  # marzo–junio de 2025, umbral de 1 M€
    "Q2878004G": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878005D": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878006B": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878007J": "sin_animo_lucro",  # enero–octubre de 2026, umbral de 1 M€
    "Q2878009F": "sin_animo_lucro",
    "Q2878010D": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878012J": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878014F": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878015C": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878017I": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878018G": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878019E": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878020C": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878021A": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878022I": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878023G": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878024E": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878025B": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878026J": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878027H": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878029D": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878030B": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878031J": "sin_animo_lucro",  # enero–octubre de 2026, umbral de 1 M€
    "Q2878033F": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878035A": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878036I": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878037G": "sin_animo_lucro",  # enero–octubre de 2026, umbral de 1 M€
    "Q2878038E": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878039C": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878040A": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878043E": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2878044C": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2900562F": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2900677B": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q2918001E": "administracion",
    "Q2973001G": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q3000227C": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3018001B": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q3150012G": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3150029A": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q3171001E": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q3173001C": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q3300287D": "otros",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q3318001I": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q3363001C": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3363004G": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3367005J": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q3367006H": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3373001A": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3373007H": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3500373J": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3500374H": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q3500385D": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3518001G": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q3563001A": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q3563002I": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3567002E": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q3573002G": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q3600461B": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q3667002D": "administracion",
    "Q3700306H": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q3718001E": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q3800402D": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3800444F": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q3800448G": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q3800480J": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q3811001A": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q3818001D": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q3863001H": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q3863002F": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3863003D": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3873003B": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3900849E": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q3918001C": "administracion",
    "Q3963001G": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q3973001E": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q4100677F": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q4100689A": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q4118001I": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q4167008D": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q4173001A": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q4367035E": "otros",  # enero de 2025–5 de diciembre de 2026, umbral de 1 M€
    "Q4367131B": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q4421002I": "otros",
    "Q4473002F": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q4601122G": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q4601440C": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q4601479A": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q4601572C": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q4618001D": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q4618002B": "administracion",
    "Q4667007A": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q4673002D": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q4700613E": "administracion",  # enero de 2025–noviembre de 2026, umbral de 1 M€
    "Q4700649I": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q4700672A": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q4718001C": "administracion",
    "Q4773002C": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q4818001B": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q4873001D": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5000654C": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q5000823D": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5000838B": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q5018001G": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q5063001A": "otros",  # marzo–junio de 2025, umbral de 1 M€
    "Q5068031C": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5073001I": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5095002A": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5095008H": "administracion",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q5350007J": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q5350015C": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q5450008G": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q5850006G": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5850011G": "administracion",
    "Q5850017D": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q5850030G": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5855012J": "otros",  # febrero de 2025, umbral de 1 M€
    "Q5855022I": "sin_animo_lucro",  # enero de 2025–20 de diciembre de 2026, umbral de 1 M€
    "Q5855029D": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q5855049B": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5855973C": "administracion",  # enero de 2025–noviembre de 2026, umbral de 1 M€
    "Q5856176B": "otros",  # febrero de 2025, umbral de 1 M€
    "Q5856178H": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5856181B": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q5856227C": "sin_animo_lucro",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5856257J": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q5856358F": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q5856375J": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q5856383D": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q6250003H": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q6550005J": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q6550006H": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q6750002E": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q7150008F": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q7350006H": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q7550001G": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q7550005H": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q7555308A": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q7850003J": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q7850058D": "administracion",  # enero de 2025–noviembre de 2026, umbral de 1 M€
    "Q7855055E": "otros",  # febrero de 2025, umbral de 1 M€
    "Q8050008E": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q8050013E": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q8055014H": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q8255003I": "sin_animo_lucro",
    "Q8550002C": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q8555008E": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q8555009C": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q8650002B": "administracion",
    "Q8655030H": "otros",  # enero–octubre de 2026, umbral de 1 M€
    "Q8850004F": "administracion",  # enero–octubre de 2026, umbral de 1 M€
    "Q9150013B": "administracion",  # enero de 2025–noviembre de 2026, umbral de 1 M€
    "Q9150016E": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q9350003A": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q9350012B": "administracion",  # 2026-10-27..2026-11-09, umbral de 1 M€
    "Q9650009E": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q9650012I": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q9650026I": "otros",  # julio–diciembre de 2025, umbral de 1 M€
    "Q9650037F": "administracion",  # enero de 2025–noviembre de 2026, umbral de 1 M€
    "Q9655132J": "administracion",  # julio–diciembre de 2025, umbral de 1 M€
    "Q9655140C": "administracion",  # marzo–junio de 2025, umbral de 1 M€
    "Q9655801J": "otros",  # febrero de 2025, umbral de 1 M€
    "Q9750007H": "otros",  # marzo–junio de 2025, umbral de 1 M€
}


class TestElMapaEsUnDato:
    def test_los_prefijos_se_cargan_del_csv_empaquetado(self):
        assert cargar_prefijos() == PREFIJOS_PUBLICADOS

    def test_las_excepciones_se_cargan_del_csv_empaquetado(self):
        assert cargar_excepciones() == EXCEPCIONES_PUBLICADAS


#: Los `Q` que la consulta del paso 8 de `carga-de-meses.md` devuelve y quedan
#: fuera de la lista curada a propósito, porque su nombre no dice qué clase de
#: entidad son. El fichero es lo que se consulta antes de curar.
FUERA_PUBLICADOS = {
    "Q0801883J",
    "Q1500340C",
    "Q2812008G",
    "Q3500398G",
    "Q3800517I",
    "Q4500488D",
    "Q8855008B",
}


def _filas_fuera() -> list[dict[str, str]]:
    texto = (
        resources.files("boe_agent.datos")
        .joinpath("tipo_entidad_fuera.csv")
        .read_text(encoding="utf-8")
    )
    return list(csv.DictReader(texto.splitlines()))


class TestLosQueQuedanFuera:
    def test_el_fichero_trae_exactamente_los_publicados(self):
        assert organismos_fuera() == frozenset(FUERA_PUBLICADOS)

    def test_organismos_fuera_lee_la_ruta_que_se_le_da(self, tmp_path):
        ruta = tmp_path / "fuera.csv"
        ruta.write_text(
            "nif,nombre_observado,nota\nQ1111111A,UNO,porque\nQ2222222B,DOS,porque\n",
            encoding="utf-8",
        )
        assert organismos_fuera(ruta=ruta) == frozenset({"Q1111111A", "Q2222222B"})

    def test_cada_fila_es_un_q_con_su_motivo(self):
        for fila in _filas_fuera():
            assert fila["nif"].startswith("Q"), fila
            assert fila["nombre_observado"].strip(), fila
            assert fila["nota"].strip(), fila

    def test_ninguno_esta_tambien_en_la_lista_curada(self):
        # Un NIF en los dos ficheros es una curación que contradice una
        # decisión ya tomada (2026-10-27: Q4500488D, tipado y retirado).
        assert FUERA_PUBLICADOS.isdisjoint(cargar_excepciones())
        assert {fila["nif"] for fila in _filas_fuera()}.isdisjoint(cargar_excepciones())


class TestCruzRoja:
    def test_cruz_roja_tipa_como_sin_animo_lucro(self):
        # P1-C1, el done-when de la unidad.
        assert tipo_de("Q2866001G") == "sin_animo_lucro"

    def test_un_q_no_curado_es_sin_clasificar(self):
        assert tipo_de("Q9999999Z") == SIN_CLASIFICAR


class TestElDesconocidoEsExplicito:
    @pytest.mark.parametrize(
        "nif",
        [None, "", "N0085425G", "W0000000A", "Y1920043V", "12345678Z"],
    )
    def test_da_el_centinela_y_no_none_ni_keyerror(self, nif):
        resultado = tipo_de(nif)
        assert resultado == SIN_CLASIFICAR
        assert resultado is not None


class TestElFicheroMalFormadoSeQueja:
    def _prefijos(self, tmp_path, contenido):
        ruta = tmp_path / "tipo_entidad_prefijos.csv"
        ruta.write_text(contenido, encoding="utf-8")
        return ruta

    def _excepciones(self, tmp_path, contenido):
        ruta = tmp_path / "tipo_entidad_excepciones.csv"
        ruta.write_text(contenido, encoding="utf-8")
        return ruta

    def test_un_tipo_desconocido_en_prefijos_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\nA,persona_fisica,x\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_un_prefijo_fuera_de_letras_de_persona_juridica_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\nK,empresa,x\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_una_fila_q_en_prefijos_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\nQ,sin_animo_lucro,x\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_una_fila_repetida_en_prefijos_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\nA,empresa,x\nA,empresa,y\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_una_clave_vacia_en_prefijos_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\n,empresa,x\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_un_tipo_desconocido_en_excepciones_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\nQ1234567A,X,persona_fisica,x\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)

    def test_una_excepcion_que_no_empieza_por_q_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\nB1234567A,X,empresa,x\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)

    def test_una_excepcion_sin_clasificar_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\nQ1234567A,X,sin_clasificar,x\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)

    def test_una_clave_repetida_en_excepciones_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\n"
            "Q1234567A,X,empresa,x\n"
            "Q1234567A,Y,otros,y\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)

    def test_una_clave_vacia_en_excepciones_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\n,X,empresa,x\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)


class TestSinRed:
    def test_el_modulo_no_importa_nada_fuera_de_estandar(self):
        ruta = Path(__file__).resolve().parents[2] / "src" / "boe_agent" / "dominio" / "tipo_entidad.py"
        codigo = ruta.read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo) == []


class TestElCodominioSeEscribeUnaVez:
    def test_la_check_de_0016_lleva_exactamente_los_tipos_del_modulo(self):
        """**P1-C4.** El codominio de `tipo_entidad` está escrito dos
        veces -- `TIPOS` en este módulo y la CHECK
        `entidad_tipo_en_el_conjunto_cerrado` de `0016` -- y la segunda es
        la copia que no se puede evitar (una CHECK no puede llamar a
        Python). Este test las compara como **texto**, no por
        comportamiento: un test de comportamiento no puede detectar una
        duplicación, porque dos copias se comportan igual hasta el día
        exacto en que divergen.

        Es el mismo instrumento que
        `test_las_diecisiete_letras_de_la_orden_se_escriben_una_sola_vez`
        (`tests/dominio/test_nif.py`), aplicado a una CHECK en vez de a una
        columna generada. La longitud se afirma aparte: un literal repetido
        en la CHECK pasaría la igualdad de conjuntos.

        Se le pasa sólo la sentencia que declara la CHECK:
        `cuerpo_de_constraint` recorta hasta la siguiente `CONSTRAINT` o el
        final del fichero, y en `0016` detrás viene `v_cobertura`, cuyos
        literales (`'concesiones'`, `'entidades con NIF'`...) entrarían
        como si fueran del codominio."""
        sql = (DIRECTORIO_POR_DEFECTO / "0016_tipo_entidad.sql").read_text(
            encoding="utf-8"
        )
        nombre = "entidad_tipo_en_el_conjunto_cerrado"
        (sentencia,) = [s for s in sql.split(";") if f"CONSTRAINT {nombre}" in s]
        literales = literales_de_constraint(sentencia, nombre)
        assert set(literales) == TIPOS, (
            f"la CHECK entidad_tipo_en_el_conjunto_cerrado lleva "
            f"{sorted(set(literales))}, pero boe_agent.dominio.tipo_entidad "
            f"define TIPOS={sorted(TIPOS)}: el esquema y la única definición "
            f"del codominio ya no coinciden"
        )
        assert len(literales) == 5
