Feature: Quarantined records reprocess from L0 with no network calls
  IMPLEMENTATION-ORDER.md §4's second done-criterion: "quarantined records
  reprocess from L0 with no network calls". 'boe_agent.comandos.proyeccion' is the
  conductor that demonstrates it, and the property is structural, not a
  fact about one run: no function in the module takes a 'Cliente', and the
  module itself cannot import one -- reprocessing a taxonomy fix or a
  parser fix means re-reading what L0 already holds, never asking BDNS
  again.

  The structural half no longer lives in this file (Decision B,
  2026-10-14: one copy of each test). It used to be an Outline that fed
  source fragments to the import scanner plus a scenario that ran the
  scanner over this module, and both repeated what other tests already
  check:
  - the scanner's truth table, every form this Outline listed and more,
    is 'tests/apoyo/test_escaner_red.py::TestFormasDetectadas';
  - the scan of 'comandos/proyeccion.py' itself is in the same file,
    'TestFormasPermitidas::test_los_modulos_de_produccion_que_no_deben_hablar_con_la_red_pasan_limpios',
    and 'tests/comandos/test_proyeccion.py::TestPurezaEstructural' imports
    the module in a clean interpreter and requires that neither 'httpx'
    nor 'boe_agent.red.cliente' gets loaded;
  - "no function takes a 'Cliente'" is the exact parameter list in
    'tests/comandos/test_proyeccion.py::TestSinRedEstructural'.
  Each was mutated red before the scenarios went: 'import socket',
  'import httpx' and 'from boe_agent.red import cliente' pasted into the
  module, and the scanner stripped of 'socket', 'http', 'httpx' and its
  network-package rule one at a time.

  What stays is the behavioural half below, which nothing else replaces.

  # The behavioural half, and it is written to fail for the right reason
  # if it ever passed vacuously. Every socket the process could open --
  # the module attribute 'socket.socket' *and* the class's own 'connect'
  # and 'connect_ex' -- plus the HTTP client's constructor are rigged to
  # explode the instant something touches them. The class matters as much
  # as the module attribute: 'from socket import socket as _sock' binds
  # the class at import time, and patching only the module attribute
  # leaves that alias untouched -- the one form of five that escaped the
  # rig when it was measured (acceptance review, C-2).
  #
  # Reprocessing a real quarantine -- 289 of 291 records, quarantined
  # because the 'instrumentos' taxonomy was missing the one id that covers
  # them -- has to complete anyway, because 'reprocesar_cuarentena' never
  # had a client to call in the first place. And "completes" is read back
  # from 'concesion', not from the conductor's own summary: a reprocess
  # that reprojected nothing, wrote nothing and simply marked the 289 rows
  # resolved reported 289 admitted and an empty quarantine while the table
  # held 2 records instead of 291 (acceptance review, C-1).
  @db
  Scenario: Records quarantined for an incomplete taxonomy are admitted on reprocess while every socket and the HTTP client are rigged to explode
    Given the day 2026-09-03 was projected with an incomplete instrumentos taxonomy, leaving 289 records in quarantine
    And every socket and the HTTP client are rigged to explode if touched
    When the taxonomy is completed and the quarantine is reprocessed
    Then the 289 records are admitted and none remain in quarantine
    And L1 holds 291 current versions of the day, read back from concesion
