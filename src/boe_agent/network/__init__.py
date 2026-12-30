"""Fetching and validating an HTTP response, with no knowledge of any source.

`client.py` holds the `Client` and its ladder of checks; `probe.py` asks whether something accepts a TCP
connection. The `SourceError` family is defined in `domain/errors.py`, so that raising or catching it does not
load `httpx`, and `client.py` re-exports it.
"""
