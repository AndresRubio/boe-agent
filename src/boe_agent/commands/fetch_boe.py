"""Collects one BOE day: summary, then section 5A identifiers, then one XML per notice, into L0.

    python -m boe_agent.commands.fetch_boe 2025-03-12
    python -m boe_agent.commands.fetch_boe --re-observe 2025-03-12

It applies the pending migrations and exits 1 only if a declared notice is missing. "No edition"
(a 404 on a Sunday) and "no 5A" are two facts and both exit 0. The summary is always asked, and
stored before it is read. A stored notice is not asked again, because a BOE correction comes out
as a new document; `--re-observe` asks anyway. BOE keeps its exact bytes, with no filter on
natural persons: in an official gazette the awardee is part of the published act.
"""

import json
import sys
from datetime import date
from typing import NamedTuple

from boe_agent.commands.arguments import read_day
from boe_agent.db import verbatim_documents as docs
from boe_agent.db.writing import open_for_writing
from boe_agent.sources import boe
from boe_agent.network.client import ExpectedAbsence, Client, InvalidResponse


class Result(NamedTuple):
    """What is known about the day after collecting it.

    `without_edition` says BOE did not publish; `without_5a`, that it published with no
    contracting. `skipped` counts the declared notices already on disk, which tells a re-run
    from a full collection. `summary_id` is what the ledger row needs, and `None` only when
    there was no edition."""

    declared: int
    stored: int
    missing: list[str]
    without_edition: bool
    without_5a: bool
    skipped: int = 0
    summary_id: str | None = None


def fetch_day(
    conn, client: Client, day: date, *, reobserve: bool = False
) -> Result:
    """Collects a day. With `reobserve`, asks again for every declared notice.

    Raises `InvalidResponse` if the summary is not JSON and `boe.UnreadableSummary` if its shape
    is unknown. Transaction: one commit per document, none open while downloading."""
    day_window = day.isoformat()

    # Always asked: closing Sundays by the calendar would never see a special Sunday edition.
    try:
        text, url = client.get_text_with_url(boe.summary_url(day))
    except ExpectedAbsence:
        if boe.is_missing_edition(day):
            return Result(0, 0, [], without_edition=True, without_5a=False)
        # On a weekday a 404 is an anomaly: taking any 404 as an absence would turn an outage
        # into a silent empty day.
        raise

    try:
        summary_doc = json.loads(text)
    except ValueError as exc:
        # A malformed response. Unwrapped, the `ValueError` would cross `_observe_day` and
        # bring the process down.
        raise InvalidResponse(
            f"the BOE summary of {day_window} is not JSON: {exc}"
        ) from exc

    # With no identifier there is no key to file the summary under, so failing here is right.
    summary_identifier = boe.identifier_of_summary(summary_doc)

    # Stored before reading it and before the notices: a partial day then describes itself, and
    # a day with no 5A keeps its proof.
    docs.save_document(
        conn, source=docs.SOURCE_BOE, endpoint=docs.SUMMARY_ENDPOINT,
        day_window=day_window, document_id=summary_identifier,
        content=text, source_url=url,
    )

    # `NoSection5A` and `UnreadableSummary` are siblings, so this does not catch the latter.
    try:
        declared = boe.identifiers_5a(summary_doc)
    except boe.NoSection5A:
        return Result(
            0, 0, [], without_edition=False, without_5a=True,
            summary_id=summary_identifier,
        )

    # Taken before downloading, or a day already collected would cost N+1 requests again.
    already_on_disk = docs.documents_of(conn, day_window)
    conn.rollback()  # the read is closed before downloading anything
    pending = (
        list(declared) if reobserve
        else [i for i in declared if i not in already_on_disk]
    )
    skipped = len(declared) - len(pending)

    # One commit per document: a crash leaves a partial day that a re-run completes.
    for identifier in pending:
        try:
            body, doc_url = client.get_text_with_url(boe.notice_url(identifier))
        except ExpectedAbsence:
            # A notice the summary declares and BOE lacks is missing, never an expected absence.
            continue
        boe.require_document(body, identifier)
        docs.save_document(
            conn, source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
            day_window=day_window, document_id=identifier,
            content=body, source_url=doc_url,
        )

    # Coverage is read from the table, not from what this run thinks it did.
    stored = docs.documents_of(conn, day_window)
    missing = [i for i in declared if i not in stored]
    return Result(
        len(declared), len(stored), missing,
        without_edition=False, without_5a=False, skipped=skipped,
        summary_id=summary_identifier,
    )


USAGE = (
    "usage: python -m boe_agent.commands.fetch_boe YYYY-MM-DD\n"
    "       python -m boe_agent.commands.fetch_boe --re-observe"
    " YYYY-MM-DD\n"
    "  (--re-observe asks BOE again for the notices already"
    " on disk;"
    " export BOE_AGENT_DSN: there is no default, and the"
    " development database listens on 5433)"
)


def _main() -> None:
    """Entry point against `BOE_AGENT_DSN`: applies the pending migrations under the run lock
    (exit 3 if held) and collects one day. The date is checked before connecting, and
    `--re-observe` is compared whole."""
    reobserve = len(sys.argv) == 3 and sys.argv[1] == "--re-observe"
    if not reobserve and len(sys.argv) != 2:
        raise SystemExit(USAGE)
    day = read_day(sys.argv[-1], USAGE)

    conn = open_for_writing()
    try:
        with Client() as client:
            r = fetch_day(conn, client, day, reobserve=reobserve)
    finally:
        conn.close()

    if r.without_edition:
        print(f"{day}: no edition (404 observed, not assumed)")
        raise SystemExit(0)

    if r.without_5a:
        # The stored summary is the proof of the zero.
        print(
            f"{day}: edition published without section 5A: 0 contracting "
            f"notices declared (the summary is stored)"
        )
        raise SystemExit(0)

    # Saying how many were skipped tells a re-run from a full collection.
    fragment = f"{day}: {r.stored} of {r.declared} declared notices stored"
    if r.skipped:
        fragment += (
            f" ({r.skipped} were already on disk and were not asked again;"
            f" {r.declared - r.skipped} asked of BOE)"
        )
    print(fragment)
    if r.missing:
        print(
            f"missing {len(r.missing)} of {r.declared}: {', '.join(r.missing)}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("fetch_boe", _main, usage=USAGE, arguments=sys.argv[1:])
