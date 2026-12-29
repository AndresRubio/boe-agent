"""Fixtures and steps that more than one scenario module uses."""

import socket

import httpx
import pytest
from pytest_bdd import given, parsers, then, when

from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply
from boe_agent.network import client as network_client
from boe_agent.sources import bdns
from tests.support.grants import F_DAY_WITHOUT_NIF, grants_of, load, seed


@pytest.fixture
def context() -> dict:
    """What the steps of one scenario hand to each other."""
    return {}


@pytest.fixture
def conn(db_connection):
    """A connection to a database with every migration applied."""
    apply(db_connection, DEFAULT_DIRECTORY)
    db_connection.commit()  # `apply` ends with a rollback
    return db_connection


@given("any use of the network fails the test")
def _network_disabled(monkeypatch):
    def _refuse(*_args, **_kwargs):
        raise AssertionError("this scenario must not touch the network")

    # The class first: patching only the module attribute leaves
    # `from socket import socket as alias` with a working class.
    socket_class = socket.socket
    monkeypatch.setattr(socket_class, "connect", _refuse)
    monkeypatch.setattr(socket_class, "connect_ex", _refuse)
    monkeypatch.setattr(socket, "socket", _refuse)
    monkeypatch.setattr(httpx.Client, "__init__", _refuse)
    monkeypatch.setattr(network_client.Client, "__init__", _refuse)


@given(parsers.parse("the {count:d} current grants to organisations of {day}"))
def _grants_of_day(conn, count, day):
    grants = grants_of(F_DAY_WITHOUT_NIF)
    assert len(grants) == count
    assert load(F_DAY_WITHOUT_NIF)["dia"] == day
    seed(conn, grants)
    conn.commit()


@given("the live source")
def _live_source():
    """Nothing to set up: the step that counts opens its own client."""


@when("the day is walked")
def _walk_the_day(context):
    """Walks `context["day"]` against `context["handler"]` and keeps the pages."""
    context["pages"] = []
    transport = httpx.MockTransport(context["handler"])
    with network_client.Client(transport=transport, retries=1) as client:
        # Only the refusals the scenarios are about: anything else is a bug and
        # has to fail the test.
        try:
            bdns.walk_day(
                client,
                day=context["day"],
                page_size=context["page_size"],
                on_receive=context["pages"].append,
            )
        except (
            bdns.DateFilterIgnored,
            bdns.EmptyWindow,
            bdns.IncompletePagination,
            bdns.MissingBeneficiary,
        ) as exc:
            context["error"] = exc


@then("no page reaches the store")
def _no_page_stored(context):
    assert context["pages"] == []
