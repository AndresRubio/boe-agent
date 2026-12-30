"""HTTP client that validates the shape of the content before the status code. It knows no source.

- Most failures of these APIs answer 200 (WAF page in HTML, ignored parameter, empty 204, maintenance JSON).
- The numbered checks in `_fetch_body` and `_get_json_once` run in that order on purpose.
- A WAF block is not retried: it stops the client, and a stopped client never asks again. So does the cap.

See `docs/sources/bdns.md`."""

from collections.abc import Callable
from dataclasses import dataclass
import json
import logging
import time
from urllib.parse import urlsplit

import httpx

# Defined in `domain/errors.py`, so that importing them does not load `httpx`, and re-exported here where they are
# raised. The redundant alias declares the re-export of `SourceError`.
from boe_agent.domain.errors import (
    ExpectedAbsence,
    WAFBlock,
    StoppedClient,
    SourceError as SourceError,
    InvalidResponse,
)

#: Identifies the project to a public administration's API by its repository, with no email or phone.
#: ASCII only: httpx encodes headers that way and raises `UnicodeEncodeError` on the rest.
USER_AGENT = "boe-agent/0.1 (+https://github.com/AndresRubio/boe-agent; auditoria de gasto publico)"

#: Both sources ask for JSON explicitly; the BOE Sunday 404 was characterised under this header.
ACCEPT = "application/json"

#: Minimum seconds between request starts. The pace of a public service is the owner's constraint, and it lives
#: here because every request of the project goes through this point. 149 requests without pause drew no 429.
DEFAULT_PAUSE = 1.0


#: Transient and shape failures. Never a legitimate absence, a WAF block or a stopped client.
_RETRYABLE = (InvalidResponse, httpx.TransportError)

#: The 4xx codes about the moment and not the request: retried like a 5xx.
_TEMPORARY_REJECTIONS = frozenset({408, 429})

#: Longest `Retry-After` honoured, in seconds. If the source asks for more the request fails: asking sooner
#: would be ignoring it.
MAX_REQUESTED_WAIT = 60.0

#: The two reasons of a `Stop`: a WAF block page, or the request cap.
STOPPED_BY_BLOCK = "blocked"
STOPPED_BY_CAP = "cap"


@dataclass(frozen=True)
class Stop:
    """Why a client stopped and how many requests it had sent, retries included."""

    reason: str
    requests: int


#: Emits the `http.*` events. Without them a retry that ends well leaves no trace of the source's health.
log = logging.getLogger(__name__)


def _where_of(url: str) -> dict[str, str]:
    """Host and path of `url`, without the query, which would make every request its own group."""
    fragments = urlsplit(url)
    return {"host": fragments.hostname or "", "route": fragments.path}


def _pace(pause: float | None, *, goes_to_source: bool) -> float:
    """The minimum interval between requests of a new client.

    Raises `ValueError` if `pause` is negative, or below `DEFAULT_PAUSE` on a client that goes to the real source.
    Only injecting a `transport` turns the pace off; raising it is allowed."""
    if pause is None:
        return DEFAULT_PAUSE if goes_to_source else 0.0
    if pause < 0:
        raise ValueError(f"pause must be >= 0, not {pause}")
    if goes_to_source and pause < DEFAULT_PAUSE:
        raise ValueError(
            f"pause={pause} lowers the pace below the project's "
            f"{DEFAULT_PAUSE} s on a client that goes to the real "
            f"source. The pace is not turned off from here: the source is a "
            f"public service of an administration and the sweep of a year "
            f"asks it for thousands of requests. For a test, inject a "
            f"transport; to go slower, raise the pause"
        )
    return pause


def _requested_wait(response: httpx.Response) -> float | None:
    """The seconds of `Retry-After`, or `None` if absent or not an integer; the date form is not read."""
    requested = response.headers.get("Retry-After", "").strip()
    return float(requested) if requested.isascii() and requested.isdigit() else None


def _wait_before_repeat(exc: Exception, own: float) -> float | None:
    """Seconds to wait before repeating the request that ended in `exc`, or `None` to not repeat it.

    It is `own`, or what the source asked for if that is longer."""
    if not isinstance(exc, InvalidResponse):
        return own
    requested = exc.requested_wait or 0.0
    if not exc.repeatable or requested > MAX_REQUESTED_WAIT:
        return None
    return max(own, requested)


def _pending_wait(pause: float, last: float | None, now: float) -> float:
    """Seconds left of the minimum interval, or 0; the first request never waits.

    It is measured between request starts, so it does not add up with any other wait."""
    if not pause or last is None:
        return 0.0
    return max(0.0, pause - (now - last))


class Client:
    """Read-only HTTP client that validates shape before status.

    It holds the pace towards the source (`DEFAULT_PAUSE`) and the stopped state: after a block page, or on reaching
    `cap` requests, it does not go to the network again (`stop`)."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        retries: int = 3,
        base_wait: float = 0.5,
        timeout: float = 60.0,
        pause: float | None = None,
        cap: int | None = None,
    ) -> None:
        if retries < 1:
            raise ValueError(f"retries must be >= 1, not {retries}")
        if cap is not None and cap < 1:
            raise ValueError(
                f"cap must be None or an integer >= 1, not {cap}: a client "
                f"that can request nothing is of no use"
            )
        self._retries = retries
        self._base_wait = base_wait
        self._pause = _pace(pause, goes_to_source=transport is None)
        #: Maximum requests, or `None`. The caller sets it.
        self._cap = cap
        #: Requests sent, retries included.
        self._requests = 0
        #: `None` while the client may ask.
        self._stop: Stop | None = None
        #: Start of the last request on the monotonic clock, or `None` before the first.
        self._last_request: float | None = None
        #: What the last request waited for the pace, for `http.response`.
        self._turn_wait = 0.0
        self._http = httpx.Client(
            transport=transport,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept": ACCEPT},
        )

    @property
    def pause(self) -> float:
        """Minimum seconds between requests. Read only, so a walk cannot lower its pace."""
        return self._pause

    @property
    def stop(self) -> Stop | None:
        """`None` while the client may ask; the `Stop` since the block or cap. A stopped client is never rearmed."""
        return self._stop

    @property
    def requests(self) -> int:
        """Requests sent by this client, retries included."""
        return self._requests

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Closes the underlying HTTP client."""
        self._http.close()

    def get_json(
        self, url: str, params: dict | None = None, *, requires_caveat: bool = False
    ) -> dict | list:
        data, _effective_url = self.get_json_with_url(
            url, params, requires_caveat=requires_caveat
        )
        return data

    def get_json_with_url(
        self, url: str, params: dict | None = None, *, requires_caveat: bool = False
    ) -> tuple[dict | list, str]:
        """Like `get_json`, plus the URL actually requested, `params` included.

        It is the provenance to store: without its parameters a URL describes another request."""
        return self._with_retries(
            lambda: self._get_json_once(
                url, params, requires_caveat=requires_caveat
            )
        )

    def total_elements(self, url: str, params: dict | None = None) -> int:
        return self._with_retries(lambda: self._total_elements_once(url, params))

    def _with_retries[T](self, attempt: Callable[[], T]) -> T:
        """Runs `attempt`, retrying transient and shape failures. A WAF block and a rejection of the request itself are
        not retried."""
        for attempt_number in range(1, self._retries + 1):
            try:
                return attempt()
            except _RETRYABLE as exc:
                reason = {"reason": type(exc).__name__, "attempt": attempt_number,
                          "retries": self._retries}
                wait = _wait_before_repeat(exc, self._base_wait * (2 ** (attempt_number - 1)))
                if attempt_number == self._retries or wait is None:
                    log.error("http.exhausted", extra={"fields": reason})
                    raise
                log.warning("http.retry", extra={"fields": {**reason, "wait_s": wait}})
                if wait:
                    time.sleep(wait)
        raise AssertionError("unreachable: __init__ requires retries >= 1")

    def _wait_for_turn(self) -> None:
        """Sleeps what is left of the interval and records the start of this request."""
        wait = _pending_wait(
            self._pause, self._last_request, time.monotonic()
        )
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()
        self._turn_wait = wait

    def _stop_run(self, reason: str, url: str) -> None:
        """Stops the client and logs `http.stopped` with the host and path of `url`, without the query."""
        self._stop = Stop(reason, self._requests)
        log.log(
            logging.ERROR if reason == STOPPED_BY_BLOCK else logging.WARNING,
            "http.stopped",
            extra={"fields": {"reason": reason, **_where_of(url),
                              "requests": self._requests}},
        )

    def _total_elements_once(self, url: str, params: dict | None) -> int:
        data, _effective_url = self._get_json_once(
            url, params, requires_caveat=True
        )
        total = data.get("totalElements") if isinstance(data, dict) else None
        if not isinstance(total, int) or isinstance(total, bool):
            raise InvalidResponse(
                f"'totalElements' missing or not an integer in the response of {url}"
            )
        return total

    def _fetch_body(self, url: str, params: dict | None) -> tuple[bytes, httpx.Response]:
        """Checks 0 to 5, the ones that do not look at the format. JSON and text share them."""
        # Before check 0: a stopped client never reaches the network, so a block costs one request and not one per day.
        if self._stop is not None:
            raise StoppedClient(
                f"the client is stopped ({self._stop.reason} after "
                f"{self._stop.requests} requests): not requesting {url}"
            )
        # The cap, counted before sending and here, where retries pass too: request `cap + 1` does not leave.
        if self._cap is not None and self._requests >= self._cap:
            self._stop_run(STOPPED_BY_CAP, url)
            raise StoppedClient(
                f"the client reached its cap of {self._cap} requests: "
                f"not requesting {url}"
            )

        # 0. The pace sits in the only function that reaches the network, so retries are paced too.
        self._wait_for_turn()
        self._requests += 1

        started = time.monotonic()
        try:
            response = self._http.get(url, params=params)
        except httpx.DecodingError as exc:
            # A damaged compressed body is a malformed response; it is no `TransportError`, so it would not be retried.
            raise InvalidResponse(
                f"the body of {url} could not be decompressed: {exc}"
            ) from exc
        content = response.content
        # Logged before the checks, so a rejected response is recorded too. `ms` leaves out the pace wait.
        log.info("http.response", extra={"fields": {
            **_where_of(str(response.request.url)), "status": response.status_code,
            "bytes": len(content), "ms": round((time.monotonic() - started) * 1000),
            "pace_wait_ms": round(self._turn_wait * 1000)}})

        # 2. Shape before status: a WAF block arrives as HTML with status 200. Strip before slicing, or a long run of
        #    spaces would hide the `<html`. The client stops before raising.
        start = content.lstrip()[:16].lower()
        if start.startswith(b"<html") or start.startswith(b"<!doctype html"):
            self._stop_run(STOPPED_BY_BLOCK, url)
            raise WAFBlock(f"the WAF blocked the request to {url}")

        # 3. A legitimate absence (the BOE on a Sunday).
        if response.status_code == 404:
            raise ExpectedAbsence(f"{url} does not exist (404)")

        # 4. Any other HTTP error. A 4xx rejects this request and is not retried, save the two about the moment.
        if response.status_code >= 400:
            raise InvalidResponse(
                f"{url} returned status {response.status_code}",
                repeatable=response.status_code >= 500
                or response.status_code in _TEMPORARY_REJECTIONS,
                requested_wait=_requested_wait(response),
            )

        # 5. Empty body with a success status (`?vpd=ZZZ` on /finalidades: 204, zero bytes), which step 6 would misreport
        #    as invalid JSON. Retried on purpose, like a truncated envelope.
        if not content.strip():
            raise InvalidResponse(
                f"{url} returned status {response.status_code} with an empty body"
            )

        return content, response

    def _get_text_once(self, url: str, params: dict | None) -> tuple[str, str]:
        content, response = self._fetch_body(url, params)

        # Success bodies are UTF-8. No latin-1 fallback: it would invent text from broken bytes and L0 would hash it.
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InvalidResponse(f"the body of {url} is not valid UTF-8: {exc}") from exc

        return text, str(response.request.url)

    def get_text(self, url: str, params: dict | None = None) -> str:
        """The body as text, for sources that do not speak JSON (the BOE: XML)."""
        return self.get_text_with_url(url, params)[0]

    def get_text_with_url(self, url: str, params: dict | None = None) -> tuple[str, str]:
        """The text and the URL actually requested, for provenance."""
        return self._with_retries(lambda: self._get_text_once(url, params))

    def _get_json_once(
        self, url: str, params: dict | None, *, requires_caveat: bool
    ) -> tuple[dict | list, str]:
        content, response = self._fetch_body(url, params)

        # 6. Success bodies are UTF-8, with no latin-1 fallback.
        try:
            data = json.loads(content.decode("utf-8"))
        except ValueError as exc:
            # `UnicodeDecodeError`, `JSONDecodeError` and the plain `ValueError` of an integer over 4,300 digits.
            raise InvalidResponse(
                f"the body of {url} is not valid UTF-8 JSON: {exc}"
            ) from exc

        # 7. Only the paged envelope (dict) and the taxonomy array (list) are understood.
        if not isinstance(data, (dict, list)):
            raise InvalidResponse(f"the body of {url} is neither a JSON object nor an array")

        # 8. The BDNS paged envelope always carries 'advertencia'; bare taxonomy arrays are exempt.
        if isinstance(data, dict) and requires_caveat and "advertencia" not in data:
            raise InvalidResponse(f"'advertencia' is missing from the response of {url}")

        return data, str(response.request.url)
