"""La suite, dispuesta como el paquete que prueba.

`tests/<paquete>/test_<modulo>.py` para cada `boe_agent/<paquete>/<modulo>.py`,
más dos carpetas que no espejan nada porque no prueban un módulo:

    apoyo/     lo que varios ficheros de test comparten y no puede duplicarse
    bdd/       las puertas de aceptación en Gherkin, con sus `.feature`
    guardas/   comprobaciones sobre el árbol entero, no sobre un módulo
    fixtures/  datos capturados de la API real, y los scripts que los capturan

Es un paquete de verdad (`__init__.py` en cada carpeta) y no un montón de
ficheros sueltos, por dos razones concretas:

- **`tests/bdd/test_proyeccion.py` y `tests/comandos/test_proyeccion.py` pueden
  llamarse igual.** Sin paquete, pytest los importa por nombre de fichero y dos
  `test_proyeccion` chocan; con paquete, cada uno es su ruta completa. Eso es lo
  que permite nombrar cada fichero por lo que prueba en vez de por el número de
  la unidad que lo escribió.
- **Los ayudantes de `apoyo/` se importan por su nombre completo**
  (`from tests.apoyo.escaner_red import ...`) en vez de aparecer como módulos de
  primer nivel que sólo existen porque pytest mete `tests/` en `sys.path`.
"""
