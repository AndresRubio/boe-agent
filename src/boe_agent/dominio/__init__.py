"""Vocabulario compartido del dominio, sin dependencias fuera de la
librería estándar.

Cada módulo de aquí es la **única** definición de su concepto en todo el
proyecto (`errores`: `ErrorIngesta`, la base de la que deriva todo fallo
esperado; `canonico`: la forma canónica y su hash; `mascara`: qué es una
máscara de persona física de BDNS; `nif`: qué es un NIF español y qué se
deriva de él; `calendario`: qué días tiene un rango y cómo se comprimen en
tramos contiguos). Se importan, nunca se reescriben.

No dependen de `red`, de `fuentes`, ni de `db`, y nada de aquí puede
adquirir esa dependencia: son las hojas del grafo de imports.
"""
