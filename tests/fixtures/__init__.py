"""Datos capturados de la API real, y los scripts que los capturan.

Era la última carpeta de `tests/` que no era paquete, y por eso la única en
la que los módulos se importaban por el azar de que pytest mete en
`sys.path` el directorio de un test cuando ese directorio **no** es paquete.
Cuatro ficheros se importaban así, cada uno con su propio
`sys.path.insert`.

**La duplicación que eso permitía no es hipotética, y el test que la caza ya
existe.** `guarda_persona_fisica` lo importan el test de poblaciones y los
dos scripts de captura. Importado una vez como módulo de primer nivel
(`import guarda_persona_fisica`) y otra por su ruta de paquete
(`tests.fixtures.guarda_persona_fisica`), Python construye **dos objetos de
módulo distintos**: dos guardas, con el mismo comportamiento, libres de
divergir. `TestUnaSolaGuarda` fija con `is` que son la misma, que es
exactamente la razón por la que la conversión a paquete tuvo que hacerse de
golpe en los cuatro llamantes y no de uno en uno.

Los dos scripts de captura pasan a invocarse como módulos:

    uv run python -m tests.fixtures.capturar_unidad_5 capturar /tmp/crudo

y no como ficheros sueltos, porque un fichero suelto pone su propio
directorio en `sys.path` y vuelve a abrir la puerta al primer import.
"""
