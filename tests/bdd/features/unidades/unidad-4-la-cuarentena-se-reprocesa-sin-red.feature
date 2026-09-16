Feature: Quarantined records reprocess from L0 with no network calls
  IMPLEMENTATION-ORDER.md §4's second done-criterion: "quarantined records
  reprocess from L0 with no network calls". 'boe_agent.comandos.proyeccion' is the
  conductor that demonstrates it, and the property is structural, not a
  fact about one run: no function in the module takes a 'Cliente', and the
  module itself cannot import one -- reprocessing a taxonomy fix or a
  parser fix means re-reading what L0 already holds, never asking BDNS
  again.

  Structural, because a behavioural test alone proves only "this run did
  not happen to call the network", which is what the first version of this
  very check got wrong (whole-branch review, C-1): it matched imported
  names literally against ("httpx", "boe_agent.red.cliente") and let
  'from boe_agent.red import cliente' straight through -- the exact idiom this
  project's own sibling modules use for their honest imports
  ('from boe_agent.db import paginas_redactadas, concesiones_versionadas'). The fix walks every import node and
  looks at the **first and last segment** of whatever name it binds, so
  'import httpx', 'import boe_agent.red.cliente', 'from boe_agent.red import cliente',
  'from boe_agent.red.cliente import Cliente', the relative 'from .http import
  Cliente', 'import socket' and 'import http.client' are all caught by the
  same rule instead of seven separate patterns that could individually go
  stale. The last two are the acceptance review's own scope note: the
  first version of the rule prohibited only {http, httpx}, so a raw socket
  and 'http.client' -- whose last segment is 'client' -- walked past the
  scanner while the behavioural scenario below caught them.

  The outline that follows says what it measures: it feeds **source
  fragments** to that scanner, so it exercises the scanner and not a
  single line of 'boe_agent.comandos.proyeccion'. Its previous title claimed the
  projector and delivered a test helper (acceptance review, C-3), which is
  the one thing an acceptance document must not do. It stays because it is
  the calibration of the scanner the next scenario depends on, and the
  dependency is measured in both directions: a scanner that compares the
  whole dotted name instead of its segments (the C-1 regression) leaves
  the two 'from ... import' rows red while the projector scenario stays
  green, and a scanner that flags everything turns the projector scenario
  red while every row here passes. Neither half is load-bearing alone.

  Scenario Outline: The import scanner detects a network client in any syntactic form
    Given a source fragment that reads "<fragmento>"
    When it is scanned for an import of the network client
    Then a network import is detected

    Examples:
      | fragmento                          |
      | import httpx                       |
      | import boe_agent.red.cliente              |
      | from boe_agent.red import cliente         |
      | from boe_agent.red.cliente import Cliente |
      | from .http import Cliente          |
      | import socket                      |
      | import http.client                 |

  # The scenario that watches the projector, with the same scanner run
  # against the real module and not a fragment, so a future 'import httpx'
  # in boe_agent/proyeccion.py breaks this scenario instead of only a unit
  # test nobody is looking at.
  Scenario: The projection module's own source imports no network client
    Given the source of boe_agent.comandos.proyeccion
    When it is scanned for an import of the network client
    Then no network import is detected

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
