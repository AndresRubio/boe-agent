"""Parseo de registros crudos (L0) a filas normalizadas (L1).

Paquete puro: ningún módulo de aquí importa `httpx` ni recibe un `Cliente`.
Recibe diccionarios (los registros tal y como los guardó L0) y devuelve
objetos de dominio o motivos de cuarentena -- nunca hace red.
"""
