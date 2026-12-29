"""Captures the BOE day fixtures, fabricating every natural person.

    uv run python -m tests.fixtures.capture_boe_days

Live: about 50 requests, 1.0 s apart. The three days:
- 2025-03-12, a Wednesday with 46 notices, the ordinary day.
- 2025-03-09, a Sunday: the expected absence, observed.
- 2025-08-15, a holiday with 1 notice, whose 5A department hangs its items from `text` instead of
  `item`, a shape that once lost notices in silence.

`boe_substitution` says what never enters git. The report counts substitutions and shows none.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from boe_agent.network.client import Client, ExpectedAbsence
from boe_agent.sources import boe
from tests.fixtures.boe_substitution import Substituter

TARGET = Path(__file__).parent / "boe"

NORMAL_DAY = date(2025, 3, 12)
SUNDAY = date(2025, 3, 9)
DAY_WITH_TEXT = date(2025, 8, 15)


def _capture_day(client: Client, suspects: Substituter, day: date, manifest: dict) -> None:
    """The summary and all its notices, substituted before they touch the disk."""
    marker = day.strftime("%Y%m%d")
    text, url = client.get_text_with_url(boe.summary_url(day))
    summary_doc = json.loads(text)

    clean = suspects.in_summary(summary_doc)
    (TARGET / f"summary-{marker}.json").write_text(
        json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    identifiers = boe.identifiers_5a(clean)
    print(f"  {day}: summary saved, {len(identifiers)} notices declared")

    saved = []
    for i, ident in enumerate(identifiers, 1):
        body, _ = client.get_text_with_url(boe.notice_url(ident))
        boe.require_document(body, ident)
        (TARGET / "notices" / f"{ident}.xml").write_text(
            suspects.in_notice(body), encoding="utf-8"
        )
        saved.append(ident)
        if i % 10 == 0:
            print(f"    {i}/{len(identifiers)}")

    manifest[day.isoformat()] = {
        "summary": f"summary-{marker}.json",
        "summary_url": url,
        "declared": identifiers,
        "saved": saved,
        "state": "published",
    }


def _capture_sunday(client: Client, day: date, manifest: dict) -> None:
    """Asks for the day and records what comes back."""
    marker = day.strftime("%Y%m%d")
    try:
        text, url = client.get_text_with_url(boe.summary_url(day))
    except ExpectedAbsence as exc:
        # The client raises without the body of the 404. What the fixture pins is that it raises.
        print(f"  {day}: ExpectedAbsence, as expected of a Sunday")
        manifest[day.isoformat()] = {
            "state": "no_edition",
            "exception_raised": type(exc).__name__,
            "is_missing_edition": boe.is_missing_edition(day),
        }
        return
    # The predicate says when a 404 is excused, not that a Sunday never has an edition.
    print(f"  {day}: 200 on a Sunday, saved like any day")
    (TARGET / f"summary-{marker}.json").write_text(text, encoding="utf-8")
    manifest[day.isoformat()] = {"state": "published_on_sunday", "summary_url": url}


if __name__ == "__main__":
    (TARGET / "notices").mkdir(parents=True, exist_ok=True)
    suspects = Substituter()
    manifest: dict = {}
    with Client() as client:
        print("ordinary day:")
        _capture_day(client, suspects, NORMAL_DAY, manifest)
        print("Sunday:")
        _capture_sunday(client, SUNDAY, manifest)
        print("day with `text`:")
        _capture_day(client, suspects, DAY_WITH_TEXT, manifest)

    manifest["_substitutions"] = suspects.tallies
    manifest["_captured"] = date.today().isoformat()
    (TARGET / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print()
    print(suspects.report())
