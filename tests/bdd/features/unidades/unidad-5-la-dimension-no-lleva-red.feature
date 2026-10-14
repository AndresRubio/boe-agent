Feature: The dimensión is derived with no network, and its CLI with it
  Global Constraint 4 of unit 5, and it is worded as a structural property
  on purpose: no function that writes to `entidad` or `entidad_nombre`
  takes a `Cliente`, and the module cannot import one. A behavioural test
  alone proves only "this run did not happen to call the network", which is
  a weaker claim than the one the constraint makes -- and the constraint is
  what lets `postproceso/01-derivadas.md` say a mapping change is a re-run,
  not a re-ingest.

  Most of the structural half left this file with Decision B (2026-10-14,
  one copy of each test), because each scenario repeated a test that stays:
  - the Outline that fed nine source fragments to the import scanner is
    `tests/apoyo/test_escaner_red.py::TestFormasDetectadas`, which lists
    all nine and one more;
  - the scan of `boe_agent/db/entidades.py` is
    `TestFormasPermitidas::test_los_modulos_de_produccion_que_no_deben_hablar_con_la_red_pasan_limpios`
    in the same file, which walks every module of `db/`;
  - "no public function declares anything but its conn" is
    `tests/db/test_entidades.py::TestSinRedEstructural`, the same rule
    derived from the module and not from a list.
  Each was mutated red before its scenario went: `import socket` and
  `import httpx` pasted into `db/entidades.py`, a `cliente=None` added to
  `cuota_de_utes` and to `_main`, and the scanner stripped of `socket`,
  `http`, `httpx` and its network-package rule one at a time.

  Two scenarios stay. The scan of `boe_agent/comandos/entidades.py`, because
  no other test reads that file: `import socket` pasted into it turned only
  that scenario red. And the behavioural half, the whole CLI with every
  socket rigged, which nothing else replaces.

  # El `_main` vivía dentro de `boe_agent/db/entidades.py` y lo cubría de
  # pasada el escaneo de ese fichero. Al mudarse a `boe_agent/comandos/entidades.py`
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
