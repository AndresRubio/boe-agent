"""The text door shares the ladder of the JSON one."""

import httpx
import pytest

from boe_agent.network.client import (
    ExpectedAbsence,
    WAFBlock,
    Client,
    InvalidResponse,
)

XML = b'<?xml version="1.0" encoding="UTF-8"?>\n<documento><metadatos/></documento>'


def _client(handler) -> Client:
    """A client over a mock transport, which does not go to the source and so waits no pause."""
    return Client(transport=httpx.MockTransport(handler))


class TestTheTextDoorReturnsTheBody:
    def test_returns_the_decoded_text(self):
        with _client(lambda _: httpx.Response(200, content=XML)) as client:
            assert client.get_text("https://example.test/a") == XML.decode("utf-8")

    def test_returns_the_effective_url_too(self):
        with _client(lambda _: httpx.Response(200, content=XML)) as client:
            text, url = client.get_text_with_url(
                "https://example.test/a", params={"id": "BOE-B-2025-8957"}
            )
            assert text == XML.decode("utf-8")
            # The provenance is what was really sent, parameters included.
            assert "id=BOE-B-2025-8957" in url


class TestTheLadderIsStillTheSame:
    @pytest.mark.parametrize("status", [200, 404])
    def test_shape_before_status_html_is_a_block_never_absence(self, status):
        """With a 404 the WAF rung has to win in this door too.

        `WAFBlock` must not be an `ExpectedAbsence`, or the Sunday `except` of `fetch_day` would read a block as a day
        without edition."""
        with _client(lambda _: httpx.Response(status, content=b"<html>Pagina Rechazada")) as client:
            with pytest.raises(WAFBlock) as excinfo:
                client.get_text("https://example.test/a")
        assert not isinstance(excinfo.value, ExpectedAbsence)

    def test_a_404_is_an_expected_absence(self):
        with _client(lambda _: httpx.Response(404, content=b"<response/>")) as client:
            with pytest.raises(ExpectedAbsence):
                client.get_text("https://example.test/a")

    @pytest.mark.parametrize(
        ("status", "body"),
        # Success bodies are UTF-8: falling back to latin-1 would hash text made up from broken bytes.
        [(200, b"   "), (500, b"boom"), (200, b"\xff\xfe no es utf-8")],
        ids=["empty body", "500", "not utf-8"],
    )
    def test_an_unusable_answer_is_an_invalid_response(self, status, body):
        with _client(lambda _: httpx.Response(status, content=body)) as client:
            with pytest.raises(InvalidResponse):
                client.get_text("https://example.test/a")


class TestASingleClock:
    def test_the_text_door_waits_its_turn_like_the_json_one(self):
        # The pace lives in the function that goes to the network; bypassing it would double the real rate.
        calls = []
        client = Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=XML))
        )
        original = client._wait_for_turn
        client._wait_for_turn = lambda: (calls.append(1), original())[1]
        with client:
            client.get_text("https://example.test/a")
        assert calls == [1]
