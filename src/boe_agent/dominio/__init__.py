"""Vocabulario compartido del dominio, sin dependencias fuera de la
librería estándar.

Cada módulo de aquí es la **única** definición de su concepto en todo el
proyecto (`canonico`: la forma canónica y su hash; `mascara`: qué es una
máscara de persona física de BDNS; `nif`: qué es un NIF español y qué se
deriva de él). Se importan, nunca se reescriben: este proyecto ya pagó
una vez el precio de la copia -- ver el docstring de `mascara`.

No dependen de `http`, de `fuentes`, ni de `db`, y nada de aquí puede
adquirir esa dependencia: son las hojas del grafo de imports.
"""
