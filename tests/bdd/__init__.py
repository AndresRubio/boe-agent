"""Las puertas de aceptación en Gherkin, y los `.feature` que atan.

Un fichero por sujeto, no por número de unidad -- el número sigue en el
docstring de cada módulo, que es donde sirve para encontrar su spec:

    test_ingesta_de_un_dia.py   unidad 2: traer un día de BDNS y redactarlo a L0
    test_proyeccion.py          unidad 4: de L0 a L1, versionado y cuarentena
    test_entidades.py           unidad 5: la dimensión de entidades
    test_backfill.py            unidad 6: el relleno de 2025 y sus guardas
    test_invariantes.py         tres de los cuatro invariantes de diseño, transversales
                                (el cuarto, "nada filtra hasta probarlo", es el test
                                `red` tests/fuentes/test_filtros_diferenciales.py)

`features/` cuelga de aquí y no de `tests/` porque `scenarios(...)` resuelve
sus rutas contra el directorio del módulo que lo llama: los `.feature` viven
al lado de quien los ata.

Registro fijo (decisión 3 del diseño): palabras clave en inglés, sustantivos de
dominio en español, verbatim. Los comentarios y docstrings de estos módulos
siguen en español, como el resto de la suite.
"""
