Feature: The dimensión is derived with no network, and its CLI with it
  Global Constraint 4 of unit 5, and it is worded as a structural property
  on purpose: no function that writes to `entidad` or `entidad_nombre`
  takes a `Cliente`, and the module cannot import one. A behavioural test
  alone proves only "this run did not happen to call the network", which is
  a weaker claim than the one the constraint makes -- and the constraint is
  what lets `postproceso/01-derivadas.md` say a mapping change is a re-run,
  not a re-ingest.

  **The scanner here looks at the first and last segment of whatever name
  an import binds**, so the nine forms below are caught by one rule instead
  of nine patterns that could individually go stale.

  That paragraph used to say something else, and the correction is worth
  keeping rather than quietly deleting. When this feature was written,
  `tests/db/test_entidades.py` held a sibling scanner that prohibited `http`
  and `httpx` by **last segment only**, and it let `import socket`,
  `from socket import socket as _sock` and `import http.client` -- whose
  last segment is `client` -- straight through: all three were pasted into
  `boe_agent/db/entidades.py` and that whole file stayed green at
  `65 passed`. **The sibling was fixed to this same rule in the same
  round**, so the sentence calling it the weak one outlived the weakness
  (branch review, m-4). A stale reason is worse than no reason: it invites
  retiring a scenario for a cause that is no longer true. Today both
  scanners catch all three, and what the Outline is for is calibrating this
  one -- not out-scoring that one.

  Second correction, same policy: "both scanners" above stopped being true
  too, and for a bigger reason than it looks. The unit-5 cleanup task
  counted the copies of this rule in the tree and found **four**, not the
  two this paragraph knew about: this file's own, its fixed sibling in
  `tests/db/test_entidades.py`, a third pasted into `tests/bdd/test_proyeccion.py`
  during unit 4's own acceptance review, and -- still carrying the
  original **last-segment-only** hole this paragraph describes -- the very
  first one, in `tests/comandos/test_proyeccion.py`, which unit 4 found and fixed by
  pasting a second copy elsewhere instead of correcting it. `PROGRESS.md`
  §13 instance #21 names exactly that hole, and it was still open in the
  one file a reader chasing that instance would go look at, two units
  after three other files had independently closed it. All four are now
  one definition (`tests/apoyo/escaner_red.py`), imported here and by the other
  three; there is no sibling left to compare against, fixed or not.

  The alias form is not a hypothetical either: in unit 4 a
  `from socket import socket as _sock` bound at import time walked past the
  rig that existed to make it impossible, because patching a module
  attribute does not replace the class. The Outline feeds source fragments
  to the scanner, so it calibrates the scanner and not one line of
  `boe_agent.db.entidades`; the scenario after it runs the same scanner
  against the real module. Neither half is load-bearing alone, and the
  dependency is measured in both directions: a scanner that compares whole
  dotted names leaves the fragment rows red while the module scenario stays
  green, and a scanner that flags everything does the opposite.

  Scenario Outline: The import scanner detects a network client in any syntactic form
    Given a source fragment that reads "<fragmento>"
    When it is scanned for an import of the network client
    Then a network import is detected

    Examples:
      | fragmento                                    |
      | import httpx                                 |
      | import boe_agent.red.cliente                    |
      | from boe_agent.red import cliente               |
      | from boe_agent.red.cliente import Cliente       |
      | from .http import Cliente                    |
      | from boe_agent.red.cliente import Cliente as _c |
      | import socket                                |
      | from socket import socket as _sock           |
      | import http.client                           |

  Scenario: The source of boe_agent.db.entidades imports no network client
    Given the source of boe_agent.db.entidades
    When it is scanned for an import of the network client
    Then no network import is detected

  # El `_main` vivía dentro de `boe_agent/db/entidades.py` y lo cubría el
  # escenario de arriba de pasada. Al mudarse a `boe_agent/comandos/entidades.py`
  # se llevó consigo los imports de `conexion` y `migraciones` -- y habría
  # salido del alcance del escáner sin que ningún escenario se pusiera rojo,
  # que es exactamente la forma de agujero que esta Feature existe para no
  # tener. El escenario conductual de abajo corre el enganche entero con los
  # sockets amañados, pero eso prueba "esta ejecución no llamó a la red", que
  # es la afirmación más débil: la estructural se dice aquí, por su fichero.
  Scenario: The source of boe_agent.comandos.entidades imports no network client
    Given the source of boe_agent.comandos.entidades
    When it is scanned for an import of the network client
    Then no network import is detected

  # No basta con el import: una función podría recibir un cliente que
  # construyó otro módulo. Se exige la lista completa y exacta de
  # parámetros, así que un parámetro de más rompe aquí aunque se llame
  # `sesion` o `descargador`.
  Scenario: No public function of the dimensión declares anything but its conn
    Given the public functions of boe_agent.db.entidades
    Then each of them declares exactly the parameters it is allowed to declare

  # La mitad conductual, y sobre el enganche entero: `python -m
  # boe_agent.comandos.entidades`. Es el camino que un operador corre de verdad,
  # y el que aplica migraciones y confirma -- si algo de todo eso quisiera
  # hablar con la red, aquí explota. Y lo que se lee al final no es lo que
  # el CLI imprime de sí mismo, sino la tabla.
  #
  # Lo que se le exige a la salida es una PROPIEDAD y no un inventario:
  # cuántas cuotas publica el reparto es una decisión de la proyección y
  # crece cuando la proyección aprende a medir algo más -- la ronda de
  # arreglo añadió tres. Un escenario que contara líneas se pondría rojo
  # ante una mejora, que es la misma clase de error que afirmar un número
  # de grafías: propiedad de la ventana, no de la cosa. Lo que no puede
  # cambiar es que **ninguna cifra salga suelta** (Global Constraint 6) y
  # que una cuota sin denominador se publique como tal y no como un 0 %
  # tranquilizador.
  @db
  Scenario: The whole CLI runs with every socket and the HTTP client rigged to explode
    Given the concesiones of the NIF Q2866001G are current in L1
    And every socket and the HTTP client are rigged to explode if touched
    When the dimensión is recomputed through python -m boe_agent.comandos.entidades
    Then entidad and entidad_nombre hold the dimensión, read back from the tables
    And every cifra it published carries its denominador and the name of its población
    And the cuotas the unit publishes are among them, and no cuota without denominador reads as zero per cent
